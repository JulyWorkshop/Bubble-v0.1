"""历史广度表：从本地 ``stock data/*.csv`` 派生每日上涨 / 跌停家数。

口径（spec §9.2）：
  - 输出列恰为 ``BREADTH_COLUMNS``，``date`` 为 ``datetime64[ns]``，按日期升序。
  - 文件名取 6 位代码（``sh600000.csv`` -> ``600000``，``sz000150.csv`` -> ``000150``）；
    代码以 ``30`` 或 ``68`` 开头按 20% 跌停阈值，其余按 9.7%（见
    ``LIMIT_DOWN_THRESHOLDS``）。
  - ``成交量 <= 0`` 或 NaN 视为停牌：该行不计入任何计数与 ``total``。
  - ``up_count``：``close > prev_close`` 的家数（含 ST）。
  - ``limit_down_count``：``close <= prev_close * (1 - 阈值)`` 的家数；用阈值近似
    排除 ST（主板 ST 的 -5% 达不到 9.7% 阈值，自然不计）。
  - ``total``：当日有成交（``成交量 > 0``）的股票数。
  - 某文件缺所需列 -> ``ValueError`` 点名文件与缺失列；``data_dir`` 不存在 /
    不是目录 / 无 CSV -> ``ValueError`` 点名路径。

本地 CSV 解码按 ``utf-8-sig`` -> ``gb18030`` 回退（实测本地文件为 GBK/GB18030）。
命令行用法::

    python -m bubble.breadth build --data-dir "stock data" --out data/derived/breadth.csv
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

import pandas as pd

__all__ = [
    "PROJECT_ROOT",
    "DEFAULT_DATA_DIR",
    "DEFAULT_OUT_PATH",
    "BREADTH_COLUMNS",
    "LIMIT_DOWN_THRESHOLDS",
    "build_breadth",
    "load_breadth",
    "build_parser",
    "run",
    "main",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "stock data"
DEFAULT_OUT_PATH = PROJECT_ROOT / "data" / "derived" / "breadth.csv"

BREADTH_COLUMNS = ("date", "up_count", "limit_down_count", "total")
LIMIT_DOWN_THRESHOLDS = {"main": 0.097, "创业板": 0.20, "科创板": 0.20}

# 本地 CSV 列名 -> 内部列名（只取广度计算所需的四列）
_LOCAL_COLUMN_MAP = {
    "交易日期": "date",
    "收盘价": "close",
    "前收盘价": "prev_close",
    "成交量": "volume",
}
_REQUIRED_RAW_COLUMNS = tuple(_LOCAL_COLUMN_MAP)
_ENCODINGS = ("utf-8-sig", "gb18030")
_CODE_PREFIXES = ("sh", "sz", "bj")


def _code_from_filename(path: Path) -> str:
    """从文件名取 6 位股票代码：``sh600000.csv`` -> ``600000``。"""
    stem = path.stem.strip()
    if len(stem) > 6 and stem[:2].lower() in _CODE_PREFIXES:
        code = stem[2:]
    else:
        code = stem
    if not (len(code) == 6 and code.isascii() and code.isdigit()):
        raise ValueError(f"无法从文件名取 6 位股票代码：{path.name}（文件：{path}）")
    return code


def _limit_down_threshold(code: str) -> float:
    """代码以 30 开头（创业板）或 68 开头（科创板）-> 20%，其余主板 9.7%。"""
    if code.startswith("30"):
        return LIMIT_DOWN_THRESHOLDS["创业板"]
    if code.startswith("68"):
        return LIMIT_DOWN_THRESHOLDS["科创板"]
    return LIMIT_DOWN_THRESHOLDS["main"]


def _read_raw(path: Path) -> pd.DataFrame:
    """按 ``utf-8-sig`` -> ``gb18030`` 读取四个所需列；缺列点名文件与缺失列。"""
    decode_errors: list[str] = []
    missing_seen: list[str] | None = None
    for encoding in _ENCODINGS:
        try:
            header = pd.read_csv(path, encoding=encoding, nrows=0)
        except UnicodeDecodeError as exc:
            decode_errors.append(f"{encoding}: {exc}")
            continue
        except pd.errors.EmptyDataError as exc:
            raise ValueError(f"{path.name} 为空文件（文件：{path}）") from exc
        missing = [col for col in _REQUIRED_RAW_COLUMNS if col not in header.columns]
        if missing:
            missing_seen = missing
            continue
        try:
            return pd.read_csv(
                path, encoding=encoding, usecols=list(_REQUIRED_RAW_COLUMNS)
            )
        except UnicodeDecodeError as exc:
            decode_errors.append(f"{encoding}: {exc}")
            continue
    if missing_seen is not None:
        raise ValueError(
            f"{path.name} 缺少所需列：{missing_seen}（文件：{path}）"
        )
    raise ValueError(
        f"无法解码 {path.name}（已尝试 utf-8-sig/gb18030）：{'; '.join(decode_errors)}"
    )


def _aggregate_file(path: Path) -> pd.DataFrame:
    """读取单个股票的本地 CSV，按交易日聚合出该股票的计数贡献。"""
    code = _code_from_filename(path)
    threshold = _limit_down_threshold(code)
    raw = _read_raw(path).rename(columns=_LOCAL_COLUMN_MAP)

    dates = pd.to_datetime(raw["date"]).astype("datetime64[ns]")
    close = pd.to_numeric(raw["close"], errors="raise")
    prev_close = pd.to_numeric(raw["prev_close"], errors="raise")
    volume = pd.to_numeric(raw["volume"], errors="raise")

    # 成交量 <= 0 或 NaN 视为停牌；NaN > 0 为 False，自然被剔除
    traded = volume > 0
    counts = pd.DataFrame({
        "date": dates.loc[traded],
        "up_count": (close.loc[traded] > prev_close.loc[traded]).astype("int64"),
        "limit_down_count": (
            close.loc[traded] <= prev_close.loc[traded] * (1.0 - threshold)
        ).astype("int64"),
        "total": pd.Series(1, index=dates.loc[traded].index, dtype="int64"),
    })
    return (
        counts.groupby("date", as_index=False, sort=True)[
            ["up_count", "limit_down_count", "total"]
        ]
        .sum()
        .astype({"date": "datetime64[ns]"})
    )


def _empty_breadth() -> pd.DataFrame:
    return pd.DataFrame({
        "date": pd.Series([], dtype="datetime64[ns]"),
        "up_count": pd.Series([], dtype="int64"),
        "limit_down_count": pd.Series([], dtype="int64"),
        "total": pd.Series([], dtype="int64"),
    })


def build_breadth(
    data_dir: str | Path, out_path: str | Path | None = None
) -> pd.DataFrame:
    """聚合 ``data_dir`` 下全部 CSV 为每日广度表，写出 CSV 并返回 DataFrame。

    ``out_path=None`` 时写到 ``DEFAULT_OUT_PATH``；自动创建父目录。
    """
    data_path = Path(data_dir)
    if not data_path.exists():
        raise ValueError(f"数据目录不存在：{data_path}")
    if not data_path.is_dir():
        raise ValueError(f"数据路径不是目录：{data_path}")
    csv_files = sorted(
        p for p in data_path.iterdir() if p.is_file() and p.suffix.lower() == ".csv"
    )
    if not csv_files:
        raise ValueError(f"数据目录中没有 CSV 文件：{data_path}")

    parts = [_aggregate_file(path) for path in csv_files]
    combined = pd.concat(parts, ignore_index=True)
    if combined.empty:
        result = _empty_breadth()
    else:
        result = (
            combined.groupby("date", as_index=False, sort=True)[
                ["up_count", "limit_down_count", "total"]
            ]
            .sum()
            .astype({
                "date": "datetime64[ns]",
                "up_count": "int64",
                "limit_down_count": "int64",
                "total": "int64",
            })
            .sort_values("date", kind="mergesort")
            .reset_index(drop=True)
        )
    result = result.loc[:, list(BREADTH_COLUMNS)]

    target = Path(out_path) if out_path is not None else Path(DEFAULT_OUT_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(target, index=False)
    return result


def load_breadth(path: str | Path | None = None) -> pd.DataFrame:
    """读取广度表 CSV（默认 ``DEFAULT_OUT_PATH``），校验列、转日期并升序排序。"""
    source = Path(path) if path is not None else Path(DEFAULT_OUT_PATH)
    if not source.is_file():
        raise ValueError(f"广度表文件不存在：{source}")
    try:
        raw = pd.read_csv(source, encoding="utf-8-sig")
    except pd.errors.EmptyDataError as exc:
        raise ValueError(f"广度表文件为空：{source}") from exc

    missing = [col for col in BREADTH_COLUMNS if col not in raw.columns]
    if missing:
        raise ValueError(f"广度表缺少所需列：{missing}（文件：{source}）")

    out = raw.loc[:, list(BREADTH_COLUMNS)].copy()
    out["date"] = pd.to_datetime(out["date"]).astype("datetime64[ns]")
    for column in ("up_count", "limit_down_count", "total"):
        out[column] = pd.to_numeric(out[column], errors="raise").astype("int64")
    return out.sort_values("date", kind="mergesort").reset_index(drop=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bubble.breadth",
        description="从本地 stock data/*.csv 派生每日历史广度表（上涨 / 跌停家数）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    build_cmd = subparsers.add_parser("build", help="构建并写出广度表 CSV")
    build_cmd.add_argument(
        "--data-dir",
        default=str(DEFAULT_DATA_DIR),
        help="本地日线 CSV 目录，默认 <项目>/stock data",
    )
    build_cmd.add_argument(
        "--out",
        default=None,
        help=f"输出 CSV 路径，默认 {DEFAULT_OUT_PATH}",
    )
    return parser


def run(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "build":  # pragma: no cover - argparse 已限定子命令
        raise ValueError(f"未知子命令：{args.command}")
    out_path = Path(args.out) if args.out is not None else None
    df = build_breadth(args.data_dir, out_path)
    target = out_path if out_path is not None else Path(DEFAULT_OUT_PATH)
    if df.empty:
        span = "空表"
    else:
        span = f"{df['date'].iloc[0]:%Y-%m-%d} ~ {df['date'].iloc[-1]:%Y-%m-%d}"
    print(f"广度表已写出：{target}（{len(df)} 个交易日，{span}）")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return run(argv)
    except (ValueError, OSError, pd.errors.ParserError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
