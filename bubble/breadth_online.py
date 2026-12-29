"""每日增量广度：模拟盘 / 纸面账本阶段的在线广度记录与历史合并。

口径（阶段 2，B/C 均按 15:00 收盘口径，本模块只负责存取与校验数值）：
  - 列固定为 ``BREADTH_COLUMNS``：``date, up_count, limit_down_count, total``；
    ``date`` 为 ``datetime64[ns]`` 零点，三个计数为 ``int64``。
  - ``append_breadth_row``：按日期严格升序追加单日记录；文件不存在（或无父目录）时
    自动建表头写一行；同日期且三项计数完全相同 -> 幂等返回原帧且不重写文件；
    同日期不同值 / 日期早于已有最大日期 -> ``ValueError``。写出用同目录临时文件 +
    ``os.replace`` 原子替换，UTF-8（无 BOM）、LF 换行，日期写为 ``YYYY-MM-DD``。
  - ``load_combined_breadth``：历史表用 ``bubble.breadth.load_breadth`` 读取；在线
    文件不存在或为空表时只返回历史副本；在线文件严格校验四列齐全（不允许多余列）、
    日期唯一且升序、三计数为非负整数且满足 ``total >= 1`` 与
    ``up_count + limit_down_count <= total``；与历史有重叠日期 -> ``ValueError``
    点名首个重叠日；合并结果按 ``date`` 升序、``reset_index(drop=True)``。

命令行用法::

    python -m bubble.breadth_online add --date 20241220 --up-count 2500 \
        --limit-down-count 8 --total 5100 [--path data/derived/breadth_online.csv]
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Sequence

import numpy as np
import pandas as pd

from bubble.breadth import BREADTH_COLUMNS, PROJECT_ROOT, load_breadth

__all__ = [
    "PROJECT_ROOT",
    "DEFAULT_ONLINE_PATH",
    "BREADTH_COLUMNS",
    "append_breadth_row",
    "load_combined_breadth",
    "build_parser",
    "run",
    "main",
]

DEFAULT_ONLINE_PATH = PROJECT_ROOT / "data" / "derived" / "breadth_online.csv"

_COUNT_COLUMNS = ("up_count", "limit_down_count", "total")
_INT64_MAX = int(np.iinfo(np.int64).max)
_DATE_PATTERN = re.compile(r"(?:\d{8}|\d{4}-\d{2}-\d{2})", re.ASCII)
_DATE_FORMATS = ((8, "%Y%m%d"), (10, "%Y-%m-%d"))


# ---------------------------------------------------------------------------
# 校验助手
# ---------------------------------------------------------------------------


def _parse_date(value: object) -> pd.Timestamp:
    """把 ``YYYYMMDD`` / ``YYYY-MM-DD`` 字符串解析为 ``datetime64[ns]`` 零点时间戳。"""
    if not isinstance(value, str):
        raise ValueError(
            f"date 必须是 YYYYMMDD 或 YYYY-MM-DD 字符串，收到 {value!r}"
            f"（{type(value).__name__}）"
        )
    if _DATE_PATTERN.fullmatch(value) is None:
        raise ValueError(
            f"date 格式非法：{value!r}（只接受 YYYYMMDD 或 YYYY-MM-DD）"
        )
    fmt = dict(_DATE_FORMATS)[len(value)]
    try:
        parsed = dt.datetime.strptime(value, fmt)
    except ValueError as exc:
        raise ValueError(
            f"date 不是合法日期：{value!r}（需要 YYYYMMDD 或 YYYY-MM-DD）"
        ) from exc
    return pd.Timestamp(parsed)


def _validate_count(name: str, value: object) -> int:
    """校验单个计数为非负整数；拒绝 bool、float（即使 1.0）、字符串等。"""
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} 必须是整数，不接受 bool：{value!r}")
    if not isinstance(value, (int, np.integer)):
        raise ValueError(
            f"{name} 必须是整数，收到 {value!r}（{type(value).__name__}）"
        )
    number = int(value)
    if number < 0:
        raise ValueError(f"{name} 不能为负数：{number}")
    if number > _INT64_MAX:
        raise ValueError(
            f"{name} 超出 int64 可表示范围（最大 {_INT64_MAX}）：{number}"
        )
    return number


def _validate_counts(
    up_count: object, limit_down_count: object, total: object
) -> tuple[int, int, int]:
    """校验三计数并返回 Python int 三元组。"""
    up = _validate_count("up_count", up_count)
    down = _validate_count("limit_down_count", limit_down_count)
    tot = _validate_count("total", total)
    if tot < 1:
        raise ValueError(f"total 必须 >= 1，收到 {tot}")
    if up + down > tot:
        raise ValueError(
            "up_count + limit_down_count 不能超过 total："
            f"{up} + {down} = {up + down} > {tot}"
        )
    return up, down, tot


def _empty_frame() -> pd.DataFrame:
    return pd.DataFrame({
        "date": pd.Series([], dtype="datetime64[ns]"),
        "up_count": pd.Series([], dtype="int64"),
        "limit_down_count": pd.Series([], dtype="int64"),
        "total": pd.Series([], dtype="int64"),
    })


# ---------------------------------------------------------------------------
# 在线文件读取（严格校验，错误一律点名路径）
# ---------------------------------------------------------------------------


def _load_online_frame(path: Path) -> pd.DataFrame:
    """读取在线广度 CSV 并严格校验；任何问题抛 ``ValueError`` 点名 ``path``。"""
    try:
        raw = pd.read_csv(path, encoding="utf-8-sig")
    except pd.errors.EmptyDataError as exc:
        raise ValueError(f"在线广度文件为空：{path}") from exc
    except (pd.errors.ParserError, UnicodeDecodeError, OSError) as exc:
        raise ValueError(
            f"在线广度文件无法读取：{path}（{type(exc).__name__}: {exc}）"
        ) from exc

    actual = list(raw.columns)
    missing = [col for col in BREADTH_COLUMNS if col not in actual]
    extra = [col for col in actual if col not in BREADTH_COLUMNS]
    if missing or extra:
        details: list[str] = []
        if missing:
            details.append(f"缺少列 {missing}")
        if extra:
            details.append(f"多余列 {extra}")
        raise ValueError(
            f"在线广度文件列不符合要求（应为 {list(BREADTH_COLUMNS)}）："
            f"{'；'.join(details)}（文件：{path}）"
        )

    if raw.empty:
        return _empty_frame()

    # ---- date 列：可解析、无空值、零点、唯一、升序 ----
    raw_dates = raw["date"]
    if pd.api.types.is_numeric_dtype(raw_dates) or pd.api.types.is_bool_dtype(raw_dates):
        raise ValueError(
            f"在线广度文件 date 列必须是 YYYY-MM-DD 日期字符串：{path}"
        )
    try:
        parsed_dates = pd.to_datetime(raw_dates, errors="raise")
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(
            f"在线广度文件 date 列无法解析：{path}（{exc}）"
        ) from exc
    if isinstance(parsed_dates.dtype, pd.DatetimeTZDtype):
        raise ValueError(f"在线广度文件 date 列不应带时区：{path}")
    ns_min, ns_max = pd.Timestamp.min, pd.Timestamp.max
    out_of_ns_range = (parsed_dates < ns_min) | (parsed_dates > ns_max)
    if out_of_ns_range.any():
        idx = int(np.flatnonzero(out_of_ns_range.to_numpy())[0])
        bad_date = raw_dates.iloc[idx]
        raise ValueError(
            "在线广度文件 date 超出 datetime64[ns] 可表示范围"
            f"（约 {ns_min:%Y-%m-%d} ~ {ns_max:%Y-%m-%d}）：{bad_date!r}"
            f"（文件：{path}）"
        )
    try:
        dates = pd.Series(
            parsed_dates.to_numpy(dtype="datetime64[ns]"), name="date"
        )
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(
            f"在线广度文件 date 列无法转换到 datetime64[ns]：{path}（{exc}）"
        ) from exc

    if dates.isna().any():
        bad_value = raw_dates.iloc[int(np.flatnonzero(dates.isna().to_numpy())[0])]
        raise ValueError(
            f"在线广度文件 date 列存在空值或无效日期：{bad_value!r}（文件：{path}）"
        )
    normalized = dates.dt.normalize()
    if not (dates == normalized).all():
        bad_date = dates.iloc[
            int(np.flatnonzero((dates != normalized).to_numpy())[0])
        ]
        raise ValueError(
            f"在线广度文件 date 必须为零点日期（YYYY-MM-DD）：{bad_date}（文件：{path}）"
        )
    if not dates.is_unique:
        dup_date = dates[dates.duplicated(keep="first")].min()
        raise ValueError(
            f"在线广度文件存在重复日期：{dup_date:%Y-%m-%d}（文件：{path}）"
        )
    if not dates.is_monotonic_increasing:
        first_out_of_order = dates[dates.diff() < pd.Timedelta(0)].iloc[0]
        raise ValueError(
            f"在线广度文件日期必须严格升序：{first_out_of_order:%Y-%m-%d} "
            f"早于前一条记录（文件：{path}）"
        )

    # ---- 三计数：数值有效、非负整数、满足不变量 ----
    int_columns: dict[str, pd.Series] = {}
    for column in _COUNT_COLUMNS:
        series = raw[column]
        if pd.api.types.is_bool_dtype(series):
            raise ValueError(f"在线广度文件 {column} 列不能是布尔值：{path}")
        try:
            numeric = pd.to_numeric(series, errors="raise")
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"在线广度文件 {column} 列不是有效数值：{path}（{exc}）"
            ) from exc
        if pd.api.types.is_bool_dtype(numeric) or pd.api.types.is_complex_dtype(numeric):
            raise ValueError(f"在线广度文件 {column} 列必须是整数：{path}")
        if numeric.isna().any():
            raise ValueError(
                f"在线广度文件 {column} 列存在空值或非有限值：{path}"
            )
        if pd.api.types.is_integer_dtype(numeric):
            if pd.api.types.is_unsigned_integer_dtype(numeric):
                if (numeric > np.iinfo(np.int64).max).any():
                    raise ValueError(
                        f"在线广度文件 {column} 列超出 int64 范围：{path}"
                    )
            values = pd.Series(
                numeric.to_numpy(dtype="int64"), dtype="int64", name=column
            )
        elif pd.api.types.is_float_dtype(numeric):
            arr = numeric.to_numpy(dtype="float64")
            if not np.isfinite(arr).all():
                raise ValueError(
                    f"在线广度文件 {column} 列存在空值或非有限值：{path}"
                )
            fractional = arr != np.floor(arr)
            if fractional.any():
                idx = int(np.flatnonzero(fractional)[0])
                raise ValueError(
                    f"在线广度文件 {column} 列必须为整数，收到 "
                    f"{float(arr[idx])!r}（文件：{path}）"
                )
            if (arr < -(2**63)) or (arr >= 2**63):
                raise ValueError(
                    f"在线广度文件 {column} 列超出 int64 范围：{path}"
                )
            values = pd.Series(arr.astype("int64"), dtype="int64", name=column)
        else:
            raise ValueError(f"在线广度文件 {column} 列必须是整数：{path}")
        int_columns[column] = values.reset_index(drop=True)

    ups = int_columns["up_count"]
    downs = int_columns["limit_down_count"]
    totals = int_columns["total"]
    for i in range(len(dates)):
        try:
            _validate_counts(int(ups.iloc[i]), int(downs.iloc[i]), int(totals.iloc[i]))
        except ValueError as exc:
            raise ValueError(
                f"在线广度文件 {dates.iloc[i]:%Y-%m-%d} 行数据非法：{exc}"
                f"（文件：{path}）"
            ) from exc

    out = pd.DataFrame({
        "date": pd.Series(
            dates.to_numpy(dtype="datetime64[ns]"), dtype="datetime64[ns]"
        ),
        "up_count": ups,
        "limit_down_count": downs,
        "total": totals,
    })
    return out.loc[:, list(BREADTH_COLUMNS)].reset_index(drop=True)


# ---------------------------------------------------------------------------
# 原子写
# ---------------------------------------------------------------------------


def _atomic_write_csv(df: pd.DataFrame, target: Path) -> None:
    """同目录临时文件 + ``os.replace`` 原子写出（UTF-8 无 BOM、LF、日期 YYYY-MM-DD）。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            df.to_csv(
                handle,
                index=False,
                lineterminator="\n",
                date_format="%Y-%m-%d",
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    except BaseException:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------


def append_breadth_row(
    path: str | Path,
    *,
    date: str,
    up_count: int,
    limit_down_count: int,
    total: int,
) -> pd.DataFrame:
    """向在线广度 CSV 追加单个交易日记录，返回追加后的完整 DataFrame。

    - ``date`` 接受 ``YYYYMMDD`` 或 ``YYYY-MM-DD``，统一为零点 ``datetime64[ns]``。
    - 三计数必须为非负整数（拒绝 bool、float、字符串），``total >= 1`` 且
      ``up_count + limit_down_count <= total``。
    - 文件不存在（含父目录不存在）时创建表头并写一行；已有文件严格校验。
    - 新日期必须严格大于已有最大日期；等于最大日期时：计数完全相同 -> 幂等
      返回原帧且不重写文件，不同 -> ``ValueError``。
    """
    new_date = _parse_date(date)
    up, down, tot = _validate_counts(up_count, limit_down_count, total)
    target = Path(path)
    date_text = f"{new_date:%Y-%m-%d}"

    if target.exists():
        if not target.is_file():
            raise ValueError(f"在线广度路径不是文件：{target}")
        existing = _load_online_frame(target)
    else:
        existing = _empty_frame()

    if not existing.empty:
        max_date = existing["date"].iloc[-1]
        if new_date < max_date:
            raise ValueError(
                f"追加日期 {date_text} 早于已有最大日期 {max_date:%Y-%m-%d}，"
                f"在线广度只允许按日期顺序追加（文件：{target}）"
            )
        if new_date == max_date:
            last_row = existing.iloc[-1]
            old = (
                int(last_row["up_count"]),
                int(last_row["limit_down_count"]),
                int(last_row["total"]),
            )
            if old == (up, down, tot):
                return existing.copy()
            raise ValueError(
                f"日期 {date_text} 已有不同记录：现有 up_count={old[0]}, "
                f"limit_down_count={old[1]}, total={old[2]}；新值 up_count={up}, "
                f"limit_down_count={down}, total={tot}（文件：{target}）"
            )

    new_row = pd.DataFrame({
        "date": pd.Series([new_date], dtype="datetime64[ns]"),
        "up_count": pd.Series([up], dtype="int64"),
        "limit_down_count": pd.Series([down], dtype="int64"),
        "total": pd.Series([tot], dtype="int64"),
    })
    if existing.empty:
        result = new_row
    else:
        result = pd.concat([existing, new_row], ignore_index=True)
        result = result.sort_values("date", kind="mergesort").reset_index(drop=True)
    result = result.loc[:, list(BREADTH_COLUMNS)].copy()
    result["date"] = pd.Series(
        result["date"].to_numpy(dtype="datetime64[ns]"), dtype="datetime64[ns]"
    )
    for column in _COUNT_COLUMNS:
        result[column] = result[column].astype("int64")

    _atomic_write_csv(result, target)
    return result


def load_combined_breadth(
    history_path: str | Path, online_path: str | Path | None = None
) -> pd.DataFrame:
    """合并历史广度与在线增量广度。

    历史表经 ``load_breadth`` 读取；``online_path`` 为 None、文件不存在或为空表时
    只返回历史副本。在线文件严格校验且与历史日期不得重叠（``ValueError`` 点名首个
    重叠日）。结果按 ``date`` 升序、``reset_index(drop=True)``、列为
    ``BREADTH_COLUMNS``。
    """
    history = load_breadth(history_path)
    if online_path is None:
        return history.copy()
    online_file = Path(online_path)
    if not online_file.exists():
        return history.copy()
    if not online_file.is_file():
        raise ValueError(f"在线广度路径不是文件：{online_file}")

    online = _load_online_frame(online_file)
    if online.empty:
        return history.copy()

    overlap = history.loc[history["date"].isin(online["date"]), "date"]
    if not overlap.empty:
        first_overlap = overlap.min()
        raise ValueError(
            f"历史广度与在线广度存在重叠日期：{first_overlap:%Y-%m-%d}"
            f"（历史：{Path(history_path)}；在线：{online_file}）"
        )

    combined = pd.concat([history, online], ignore_index=True)
    combined = combined.loc[:, list(BREADTH_COLUMNS)]
    combined = combined.sort_values("date", kind="mergesort").reset_index(drop=True)
    combined["date"] = pd.Series(
        combined["date"].to_numpy(dtype="datetime64[ns]"), dtype="datetime64[ns]"
    )
    for column in _COUNT_COLUMNS:
        combined[column] = combined[column].astype("int64")
    return combined


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bubble.breadth_online",
        description="记录每日增量广度（上涨 / 跌停家数，15:00 收盘口径）并合并历史广度表",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    add_cmd = subparsers.add_parser(
        "add", help="追加某一交易日的在线广度记录（同日期同值幂等）"
    )
    add_cmd.add_argument(
        "--date", required=True, help="交易日，接受 YYYYMMDD 或 YYYY-MM-DD"
    )
    add_cmd.add_argument(
        "--up-count", required=True, type=int, help="上涨家数（非负整数）"
    )
    add_cmd.add_argument(
        "--limit-down-count", required=True, type=int, help="跌停家数（非负整数）"
    )
    add_cmd.add_argument(
        "--total", required=True, type=int, help="当日有成交股票总数（>= 1）"
    )
    add_cmd.add_argument(
        "--path",
        default=str(DEFAULT_ONLINE_PATH),
        help=f"在线广度 CSV 路径，默认 {DEFAULT_ONLINE_PATH}",
    )
    return parser


def run(argv: Sequence[str] | None = None) -> int:
    """执行 CLI：成功打印摘要返回 0；数据/参数错误打印 ``错误：...`` 到 stderr 返回 2。"""
    args = build_parser().parse_args(argv)
    if args.command != "add":  # pragma: no cover - argparse 已限定子命令
        raise ValueError(f"未知子命令：{args.command}")
    target = Path(args.path)
    try:
        new_date = _parse_date(args.date)
        df = append_breadth_row(
            target,
            date=args.date,
            up_count=args.up_count,
            limit_down_count=args.limit_down_count,
            total=args.total,
        )
    except (ValueError, OSError, pd.errors.ParserError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(
        f"在线广度已记录：{target}（{new_date:%Y-%m-%d}：上涨 {args.up_count}，"
        f"跌停 {args.limit_down_count}，总数 {args.total}；共 {len(df)} 条）"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
