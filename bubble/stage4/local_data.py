"""Stage 4 本地行情数据层。

职责（设计 §8）：
- 严格读取本地股票 CSV（GB18030，25 列，带 UTF-8-SIG 回退），逐行校验，错误点名代码/行/原因；
- 用本地 ``前收盘价 / 前一日收盘价`` 链式还原前复权（qfq），末日锚定原始价；
- 逐行 ``股票名称`` 判定 ST / 退市整理（名称含 ``退``），按日期/板块给出涨跌停阈值；
- 本地全市场交易日并集作为日历，与可选指数、广度数据对齐/覆盖校验；不联网、不自动补数据；
- 读取已前复权的 ETF 缓存（不再复权）。

关键口径（详见 task-3-report.md）：
- ``build_qfq_frame`` / ``LocalMarket.load_stock`` 丢弃 ``volume == 0`` 的停牌行；复权链仍在全部原始行上计算，
  ``prev_close`` 为「qfq 化的前收盘参考」：``raw_prev_close[t] * cum[t]``（t>=1 时等价于上一原始交易日 qfq 收盘，
  首行使用原始前收盘 × cum[0]；原始首行前收为空时首行 prev_close 为 NaN）。
- ``volume == 0`` 的停牌行若存在公司行动，下一可交易行的 ``prev_close`` 是停牌日对应的 qfq 参考价（不是被丢弃后上一根 bar 的收盘）。
- 首行 ``prev_close`` 保留数值（``raw_prev_close[0] * cum[0]``；仅原始首行前收为空时 NaN），供模拟器首根 bar 做涨跌停拦截：
  Lead 裁定为对设计 §7.2 的已批准修订；``expr`` 的 lookback=1 语义不变（条件表达式引用 ``prev_close`` 时首行不 ready）。
- 日历始终取 ``data_dir`` 全部股票文件日期的并集（即使 ``codes`` 只选子集）；``require_*`` 为 False 时对应文件完全不读取。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd

__all__ = [
    "STOCK_DATA_DIR",
    "DEFAULT_INDEX_PATH",
    "DEFAULT_BREADTH_PATH",
    "ETF_CACHE_DIR",
    "LocalMarket",
    "normalize_code",
    "build_qfq_frame",
    "limit_thresholds",
    "load_local_market",
    "load_etf_frame",
]

# ---------------------------------------------------------------------------
# 路径常量（按仓库布局解析；不随 CWD 变化）
# ---------------------------------------------------------------------------

_WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
STOCK_DATA_DIR: Path = _WORKSPACE_ROOT / "stock data"
DEFAULT_INDEX_PATH: Path = _WORKSPACE_ROOT / "data" / "cache" / "index" / "sh000001.csv"
DEFAULT_BREADTH_PATH: Path = _WORKSPACE_ROOT / "data" / "derived" / "breadth.csv"
ETF_CACHE_DIR: Path = _WORKSPACE_ROOT / "data" / "cache" / "etf_bs"

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

_QFQ_COLUMNS = [
    "date",
    "open",
    "high",
    "low",
    "close",
    "prev_close",
    "volume",
    "amount",
    "name",
    "code",
    "limit_threshold",
    "delisting",
]

_RAW_REQUIRED_COLUMNS = [
    "股票代码",
    "股票名称",
    "交易日期",
    "开盘价",
    "最高价",
    "最低价",
    "收盘价",
    "前收盘价",
    "成交量",
]
_RAW_AMOUNT_COLUMN = "成交额"

_RAW_TO_INTERNAL = {
    "股票代码": "code",
    "股票名称": "name",
    "交易日期": "date",
    "开盘价": "open",
    "最高价": "high",
    "最低价": "low",
    "收盘价": "close",
    "前收盘价": "prev_close",
    "成交量": "volume",
    "成交额": "amount",
}

# 日期只接受 YYYY-MM-DD 与 CLI 设计示例里的 YYYYMMDD 两种无歧义写法。
_DATE_FORMATS: tuple[tuple[str, str], ...] = (
    ("%Y-%m-%d", r"\d{4}-\d{2}-\d{2}"),
    ("%Y%m%d", r"\d{8}"),
)
# 可选数值列允许的「缺失」字面值（仅 amount 与 ETF 可选列使用）。
_MISSING_TOKENS = frozenset({"", "NAN", "NA", "N/A", "NONE", "NULL", "<NA>"})

_MAIN_LIMIT = 0.097
_MAIN_ST_LIMIT = 0.05
_STAR_LIMIT = 0.20
_BJ_LIMIT = 0.30
_CHINEXT_PRE_REFORM_LIMIT = 0.097
_CHINEXT_POST_REFORM_LIMIT = 0.20
_CHINEXT_REFORM_DATE = pd.Timestamp("2020-08-24")

_CODE_PREFIX_RE = re.compile(r"^(sh|sz|bj)[._-]?(\d{6})$")
_CODE_SUFFIX_RE = re.compile(r"^(\d{6})[._-]?(sh|sz|bj)$")
_CODE_BARE_RE = re.compile(r"^(\d{6})$")


# ---------------------------------------------------------------------------
# 代码归一化
# ---------------------------------------------------------------------------


def _infer_exchange(digits: str) -> str | None:
    """由 6 位数字推断交易所：6/5→sh，0/1/2/3→sz，4/8/9→bj；7 等无法推断。"""
    first = digits[0]
    if first in "56":
        return "sh"
    if first in "0123":
        return "sz"
    if first in "489":
        return "bj"
    return None


def normalize_code(value: str) -> str:
    """归一化股票/ETF 代码为 ``sh600000`` / ``sz000001`` / ``bj430047``。

    接受：``sh600000``、``SH600000``、``sh.600000``、``600000``、``600000.SH``、
    ``bj.430047`` 等；显式前缀始终保留（如 ``sh000001`` 指数、``bj`` 北交所）；
    仅 6 位裸代码按首位推断交易所。非法输入抛 ``ValueError``（消息含原值与原因）。
    """
    if not isinstance(value, str):
        raise ValueError(f"股票代码无法识别：{value!r}（必须是非空字符串，如 sh600000 / 600000）")
    text = value.strip().lower()
    if not text:
        raise ValueError(f"股票代码无法识别：{value!r}（必须是非空字符串，如 sh600000 / 600000）")

    match = _CODE_PREFIX_RE.fullmatch(text)
    if match:
        return match.group(1) + match.group(2)
    match = _CODE_SUFFIX_RE.fullmatch(text)
    if match:
        return match.group(2) + match.group(1)
    match = _CODE_BARE_RE.fullmatch(text)
    if match:
        digits = match.group(1)
        exchange = _infer_exchange(digits)
        if exchange is None:
            raise ValueError(
                f"股票代码无法识别：{value!r}（6 位裸代码无法推断交易所；请显式使用 sh/sz/bj 前缀）"
            )
        return exchange + digits
    raise ValueError(
        f"股票代码无法识别：{value!r}（支持 sh600000 / SH600000 / sh.600000 / 600000 / 600000.SH 等形式）"
    )


# ---------------------------------------------------------------------------
# 通用错误/日期/数值工具
# ---------------------------------------------------------------------------


def _data_row_error(label: str, row_index: int, reason: str) -> ValueError:
    """统一错误：label 如 ``股票 sh600000`` / ``ETF sh518880`` / ``指数`` / ``广度``；行号为数据行 1 起。"""
    return ValueError(f"{label} 数据第 {row_index + 1} 行：{reason}")


def _is_missing_value(value: Any) -> bool:
    """判断标量是否为空/缺失（None、NaN、NA、空白或 NAN 等缺失字面值）。"""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().upper() in _MISSING_TOKENS
    if value is pd.NA or value is pd.NaT:
        return True
    if isinstance(value, (float, np.floating)):
        return bool(np.isnan(value))
    try:
        missing = pd.isna(value)
    except (TypeError, ValueError):
        return False
    if isinstance(missing, (bool, np.bool_)):
        return bool(missing)
    return False


def _parse_date_series(values: Any) -> pd.Series:
    """把一列日期解析为 ``datetime64[ns]``（未归一化前允许 NaT）；支持 ISO/紧凑格式与 datetime 对象。"""
    series = values if isinstance(values, pd.Series) else pd.Series(values)
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        parsed = pd.to_datetime(series, errors="coerce")
        out = pd.Series(np.asarray(parsed, dtype="datetime64[ns]"), index=series.index)
        return out.dt.normalize()

    text = series.astype("string").str.strip()
    # 快路径：本地数据几乎全是 YYYY-MM-DD；不匹配的再尝试 YYYYMMDD 与 datetime 对象。
    iso = pd.to_datetime(text, format="%Y-%m-%d", errors="coerce")
    out = pd.Series(np.asarray(iso, dtype="datetime64[ns]"), index=series.index)
    remaining = (out.isna() & text.notna() & (text != "")).fillna(False).to_numpy(dtype=bool)
    if remaining.any():
        compact = pd.to_datetime(text.iloc[np.flatnonzero(remaining)], format="%Y%m%d", errors="coerce")
        out.iloc[np.flatnonzero(remaining)] = np.asarray(compact, dtype="datetime64[ns]")
    # 允许调用方直接传入 Timestamp/date/datetime 对象（含与字符串混用）。
    unresolved = out.isna() & series.notna()
    if bool(unresolved.any()):
        for position in np.flatnonzero(unresolved.to_numpy()):
            value = series.iloc[int(position)]
            if isinstance(value, (pd.Timestamp, datetime, date, np.datetime64)):
                try:
                    timestamp = pd.Timestamp(value)
                except (TypeError, ValueError):
                    continue
                if timestamp.tzinfo is not None:
                    timestamp = timestamp.tz_localize(None)
                out.iloc[int(position)] = timestamp.normalize()
    return out


def _parse_bound(value: Any, name: str) -> pd.Timestamp:
    """解析 start/end 边界（YYYY-MM-DD、YYYYMMDD、date/Timestamp）；失败抛 ValueError。"""
    if isinstance(value, (pd.Timestamp, datetime, date, np.datetime64)):
        try:
            timestamp = pd.Timestamp(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} 不是有效日期：{value!r}（支持 YYYY-MM-DD 或 YYYYMMDD）") from exc
    else:
        text = "" if value is None else str(value).strip()
        timestamp = None
        for fmt, pattern in _DATE_FORMATS:
            if re.fullmatch(pattern, text):
                try:
                    timestamp = pd.Timestamp(datetime.strptime(text, fmt))
                except ValueError:
                    timestamp = None
                break
        if timestamp is None:
            raise ValueError(f"{name} 不是有效日期：{value!r}（支持 YYYY-MM-DD 或 YYYYMMDD）")
    if pd.isna(timestamp):
        raise ValueError(f"{name} 不是有效日期：{value!r}（支持 YYYY-MM-DD 或 YYYYMMDD）")
    if timestamp.tzinfo is not None:
        timestamp = timestamp.tz_localize(None)
    return timestamp.normalize()


def _validate_date_column(series: pd.Series, *, label: str) -> pd.Series:
    """校验一列交易日期：可解析、无重复、严格升序；返回 ``datetime64[ns]``。"""
    dates = _parse_date_series(series)
    bad = np.asarray(pd.isna(dates), dtype=bool)
    if bad.any():
        row = int(np.flatnonzero(bad)[0])
        raise _data_row_error(
            label,
            row,
            f"交易日期无法解析：{series.iloc[row]!r}（支持 YYYY-MM-DD 或 YYYYMMDD）",
        )
    duplicated = dates.duplicated(keep=False).to_numpy()
    if duplicated.any():
        row = int(np.flatnonzero(duplicated)[0])
        raise _data_row_error(
            label,
            row,
            f"交易日期重复：{dates.iloc[row].date()}（同一日期出现多次）",
        )
    if len(dates) > 1 and not dates.is_monotonic_increasing:
        decreasing = (dates.diff() < pd.Timedelta(0)).to_numpy()
        row = int(np.flatnonzero(decreasing)[0])
        raise _data_row_error(
            label,
            row,
            f"交易日期未按升序排列：{dates.iloc[row].date()} 早于上一行 {dates.iloc[row - 1].date()}",
        )
    return dates.astype("datetime64[ns]")


def _coerce_numeric(series: pd.Series) -> np.ndarray:
    """尽力转 float64（非法/空 -> NaN）；调用方负责给出缺失/非法处理与行号。"""
    return pd.to_numeric(series, errors="coerce").astype("float64").to_numpy(copy=True)


def _read_csv_with_fallback(path: Path, *, label: str, **kwargs: Any) -> pd.DataFrame:
    """读取 CSV 文本：优先 UTF-8-SIG，回退 GB18030；保留空串（不自动当 NaN）。

    ``dtype=str`` 保证数字、日期先按原样读取，再由各自校验逻辑点名行号与原因。
    """
    path = Path(path)
    if not path.exists():
        raise ValueError(f"{label}文件不存在：{path}")
    if not path.is_file():
        raise ValueError(f"{label}路径不是文件：{path}")
    if path.stat().st_size == 0:
        raise ValueError(f"{label}文件为空：{path}")
    decode_errors: list[str] = []
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return pd.read_csv(
                path,
                encoding=encoding,
                dtype=str,
                keep_default_na=False,
                **kwargs,
            )
        except UnicodeDecodeError:
            decode_errors.append(f"{encoding} 无法解码")
            continue
        except pd.errors.EmptyDataError as exc:
            raise ValueError(f"{label}文件为空或没有表头：{path}") from exc
        except pd.errors.ParserError as exc:
            raise ValueError(f"{label} CSV 解析失败：{path}：{exc}") from exc
    raise ValueError(f"{label}编码无法识别（已尝试 UTF-8-SIG 与 GB18030）：{path}；{'；'.join(decode_errors)}")


# ---------------------------------------------------------------------------
# 涨跌停阈值（设计 §8.4）
# ---------------------------------------------------------------------------


def limit_thresholds(
    code: str,
    dates: Sequence[pd.Timestamp] | np.ndarray,
    names: Sequence[str],
) -> np.ndarray:
    """逐行返回涨跌停阈值（float64 数组；含边界视为涨/跌停）。

    口径：
    - 北交所（显式 ``bj`` 或代码首位 4/8/9）：30%；
    - 科创板（688 开头）：20%；
    - 创业板（30 开头，含 300/301/302…）：交易日 ``< 2020-08-24`` 为 9.7%，``>=`` 为 20%；
      ST 行不套用 5%，仍按板块/日期阈值；
    - 主板其余：当行名称含 ``ST``（含 ``*ST``）为 5%，否则 9.7%；
    - 当行名称含 ``退``（退市整理）：按所属板块阈值（主板 9.7%，不套用 ST 5%）；
    - 日期按自然日归一化后比较，2020-08-24 当天即 20%。
    """
    normalized = normalize_code(code)
    if isinstance(dates, (str, bytes)) or isinstance(names, (str, bytes)):
        raise ValueError(f"limit_thresholds 参数错误（股票 {normalized}）：dates/names 必须是序列，不能是字符串")
    try:
        date_list = list(dates)
        name_list = list(names)
    except TypeError as exc:
        raise ValueError(f"limit_thresholds 参数错误（股票 {normalized}）：dates/names 必须是可迭代序列") from exc
    if len(date_list) != len(name_list):
        raise ValueError(
            f"limit_thresholds 参数长度不一致（股票 {normalized}）："
            f"dates {len(date_list)} 个，names {len(name_list)} 个"
        )
    count = len(date_list)
    if count == 0:
        return np.empty(0, dtype=np.float64)
    try:
        parsed = pd.to_datetime(pd.Series(date_list, dtype="object"), format="mixed", errors="coerce")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"limit_thresholds 日期无法解析（股票 {normalized}）：{exc}") from exc
    bad_mask = np.asarray(pd.isna(parsed), dtype=bool)
    if bad_mask.any():
        position = int(np.flatnonzero(bad_mask)[0])
        raise ValueError(
            f"limit_thresholds 日期无法解析（股票 {normalized}）：第 {position + 1} 个日期 {date_list[position]!r}"
        )
    index = pd.DatetimeIndex(parsed)
    if index.tz is not None:
        index = index.tz_localize(None)
    index = index.normalize().astype("datetime64[ns]")

    exchange, digits = normalized[:2], normalized[2:]
    is_bj = exchange == "bj" or digits[0] in "489"
    out = np.empty(count, dtype=np.float64)
    if is_bj:
        out.fill(_BJ_LIMIT)
        return out
    if digits.startswith("688"):
        out.fill(_STAR_LIMIT)
        return out
    if digits.startswith("30"):
        out[:] = np.where(index < _CHINEXT_REFORM_DATE, _CHINEXT_PRE_REFORM_LIMIT, _CHINEXT_POST_REFORM_LIMIT)
        return out

    # 主板：逐行名称判定 ST 与退市整理；含退优先按板块 9.7%，不套用 ST 5%。
    name_series = pd.Series(name_list, dtype="object").astype("string").fillna("")
    st_mask = name_series.str.upper().str.contains("ST", regex=False).fillna(False).to_numpy(dtype=bool)
    delisting_mask = name_series.str.contains("退", regex=False).fillna(False).to_numpy(dtype=bool)
    out[:] = np.where(st_mask & ~delisting_mask, _MAIN_ST_LIMIT, _MAIN_LIMIT)
    return out


# ---------------------------------------------------------------------------
# 复权与股票行情帧
# ---------------------------------------------------------------------------


def build_qfq_frame(raw: pd.DataFrame, *, code: str) -> pd.DataFrame:
    """把已映射英文列的原始行情做本地链式前复权，返回交易 bar（丢弃 volume==0 停牌行）。

    ``raw`` 必需列：``date, open, high, low, close, prev_close, volume, name``；``amount`` 可选（缺失 -> NaN）。
    公式（按原始行升序，t>=1）：``factor[t] = prev_close_raw[t] / close_raw[t-1]``；
    ``cum[t] = Π_{u=t+1..last} factor[u]``；``qfq_*[t] = raw_*[t] * cum[t]``；最后一行 qfq == 原始价。
    复权链在全部原始行（含 volume==0）上计算；随后丢弃停牌行。
    ``prev_close``（qfq）= ``raw_prev_close[t] * cum[t]``：t>=1 等于上一原始交易日 qfq 收盘；首行用原始前收 × cum[0]。
    Lead 裁定（已批准修订设计 §7.2）：首行 ``prev_close`` 保留数值，不置 NaN；模拟器首根 bar 即可做涨跌停拦截
    （``expr`` 仍按 lookback=1，条件引用 ``prev_close`` 时第 0 行不 ready）。
    ``limit_threshold`` / ``delisting`` 按返回行的逐行名称与日期计算。
    """
    normalized = normalize_code(code)
    if not isinstance(raw, pd.DataFrame):
        raise ValueError(f"股票 {normalized}：原始行情必须是 pandas.DataFrame，实际为 {type(raw).__name__}")
    if raw.empty:
        raise ValueError(f"股票 {normalized}：原始行情为空（至少需要 1 行数据）")
    required = ["date", "open", "high", "low", "close", "prev_close", "volume", "name"]
    missing = [column for column in required if column not in raw.columns]
    if missing:
        raise ValueError(
            f"股票 {normalized}：原始行情缺少必需列：{', '.join(missing)}"
            "（需 date/open/high/low/close/prev_close/volume/name；amount 可选）"
        )

    work = raw.reset_index(drop=True).copy()
    count = len(work)

    dates = _validate_date_column(work["date"], label=f"股票 {normalized}")

    # 1) OHLC 有限且 > 0
    price_arrays: dict[str, np.ndarray] = {}
    for column, label in (
        ("open", "开盘价（open）"),
        ("high", "最高价（high）"),
        ("low", "最低价（low）"),
        ("close", "收盘价（close）"),
    ):
        array = _coerce_numeric(work[column])
        bad = ~np.isfinite(array) | (array <= 0.0)
        if bad.any():
            row = int(np.flatnonzero(bad)[0])
            raise _data_row_error(
                f"股票 {normalized}",
                row,
                f"{label}必须为有限正数，实际值 {work[column].iloc[row]!r}",
            )
        price_arrays[column] = array
    open_raw = price_arrays["open"]
    high_raw = price_arrays["high"]
    low_raw = price_arrays["low"]
    close_raw = price_arrays["close"]

    # 2) OHLC 关系：high >= max(open, close, low)；low <= min(open, close)
    tolerance = 1e-9 * np.maximum(1.0, np.abs(high_raw))
    bad_high = high_raw + tolerance < np.maximum.reduce([open_raw, close_raw, low_raw])
    bad_low = low_raw - tolerance > np.minimum.reduce([open_raw, close_raw])
    bad_ohlc = bad_high | bad_low
    if bad_ohlc.any():
        row = int(np.flatnonzero(bad_ohlc)[0])
        raise _data_row_error(
            f"股票 {normalized}",
            row,
            "OHLC 关系非法："
            f"open={open_raw[row]:g}, high={high_raw[row]:g}, low={low_raw[row]:g}, close={close_raw[row]:g}"
            "（要求 high >= max(open, close, low) 且 low <= min(open, close)）",
        )

    # 3) 成交量有限且 >= 0
    volume = _coerce_numeric(work["volume"])
    bad_volume = ~np.isfinite(volume) | (volume < 0.0)
    if bad_volume.any():
        row = int(np.flatnonzero(bad_volume)[0])
        raise _data_row_error(
            f"股票 {normalized}",
            row,
            f"成交量（volume）必须为有限且 >= 0 的数值，实际值 {work['volume'].iloc[row]!r}",
        )

    # 4) 前收盘价：首行可为空；其余行必须有限且 > 0（因子/前收依赖）
    prev_close_raw = _coerce_numeric(work["prev_close"])
    first_value = work["prev_close"].iloc[0]
    if not _is_missing_value(first_value):
        if not np.isfinite(prev_close_raw[0]) or prev_close_raw[0] <= 0.0:
            raise _data_row_error(
                f"股票 {normalized}",
                0,
                f"前收盘价（prev_close）必须为有限正数（仅首行允许为空），实际值 {first_value!r}",
            )
    else:
        prev_close_raw[0] = np.nan
    if count > 1:
        bad_prev = ~np.isfinite(prev_close_raw[1:]) | (prev_close_raw[1:] <= 0.0)
        if bad_prev.any():
            row = 1 + int(np.flatnonzero(bad_prev)[0])
            raise _data_row_error(
                f"股票 {normalized}",
                row,
                f"前收盘价（prev_close）必须为有限正数（仅首行允许为空），实际值 {work['prev_close'].iloc[row]!r}",
            )

    # 5) 成交额可选：缺失允许（-> NaN）；非空必须有限且 >= 0
    if "amount" in work.columns:
        raw_amount = work["amount"]
        amount = _coerce_numeric(raw_amount)
        amount_text = raw_amount.astype("string").str.strip().str.upper()
        missing_amount = (
            raw_amount.isna().to_numpy()
            | amount_text.isin(_MISSING_TOKENS).fillna(False).to_numpy(dtype=bool)
        )
        amount[missing_amount] = np.nan
        invalid_amount = ~missing_amount & (~np.isfinite(amount) | (amount < 0.0))
        if invalid_amount.any():
            row = int(np.flatnonzero(invalid_amount)[0])
            raise _data_row_error(
                f"股票 {normalized}",
                row,
                f"成交额（amount）必须为有限且 >= 0 的数值（缺失可为空），实际值 {raw_amount.iloc[row]!r}",
            )
    else:
        amount = np.full(count, np.nan, dtype=np.float64)

    # 6) 逐行名称：ST/退市判断依赖，不能为空
    raw_name = work["name"]
    name_text = raw_name.astype("string").str.strip()
    bad_name = (
        raw_name.isna().to_numpy()
        | name_text.isna().to_numpy()
        | (name_text == "").fillna(True).to_numpy(dtype=bool)
    )
    if bad_name.any():
        row = int(np.flatnonzero(bad_name)[0])
        raise _data_row_error(
            f"股票 {normalized}",
            row,
            "股票名称（name）为空；ST/退市整理判断依赖逐行名称，不能缺失",
        )
    names = [str(value) for value in raw_name.tolist()]

    # 7) 复权因子与累计乘积（全部原始行，含停牌行）
    factor = np.ones(count, dtype=np.float64)
    if count > 1:
        with np.errstate(divide="ignore", invalid="ignore"):
            factor[1:] = prev_close_raw[1:] / close_raw[:-1]
        bad_factor = ~np.isfinite(factor[1:]) | (factor[1:] <= 0.0)
        if bad_factor.any():
            row = 1 + int(np.flatnonzero(bad_factor)[0])
            raise _data_row_error(
                f"股票 {normalized}",
                row,
                "复权因子非法（factor = 前收 / 前一日收盘）："
                f"prev_close={prev_close_raw[row]!r}, 前一日 close={close_raw[row - 1]!r}",
            )
    cumulative = np.ones(count, dtype=np.float64)
    for position in range(count - 2, -1, -1):
        cumulative[position] = cumulative[position + 1] * factor[position + 1]

    qfq_open = open_raw * cumulative
    qfq_high = high_raw * cumulative
    qfq_low = low_raw * cumulative
    qfq_close = close_raw * cumulative
    # qfq 前收参考 = 原始前收 × cum；t>=1 时等于上一原始交易日 qfq 收盘（含停牌日）。
    qfq_prev_close = prev_close_raw * cumulative
    for column, array in (
        ("open", qfq_open),
        ("high", qfq_high),
        ("low", qfq_low),
        ("close", qfq_close),
    ):
        bad_qfq = ~np.isfinite(array)
        if bad_qfq.any():
            row = int(np.flatnonzero(bad_qfq)[0])
            raise _data_row_error(f"股票 {normalized}", row, f"复权后 {column} 非有限值（cum={cumulative[row]!r}）")

    # 8) 丢弃停牌（volume == 0）行；复权链与 prev_close 已在全量原始行上算好。
    keep = volume > 0.0
    kept = np.flatnonzero(keep)
    output_names = [names[int(position)] for position in kept]
    kept_count = len(kept)

    out = pd.DataFrame(
        {
            "date": dates.to_numpy()[kept],
            "open": qfq_open[kept],
            "high": qfq_high[kept],
            "low": qfq_low[kept],
            "close": qfq_close[kept],
            "prev_close": qfq_prev_close[kept],
            "volume": volume[kept],
            "amount": amount[kept],
            "name": pd.Series(output_names, dtype="object"),
            "code": pd.Series([normalized] * kept_count, dtype="object"),
        }
    )
    out["date"] = pd.to_datetime(out["date"]).astype("datetime64[ns]")
    out["delisting"] = np.fromiter(("退" in name for name in output_names), dtype=bool, count=kept_count)
    out["limit_threshold"] = limit_thresholds(
        normalized,
        out["date"].tolist(),
        output_names,
    ).astype(np.float64)
    # 固定列顺序。
    return out[_QFQ_COLUMNS].reset_index(drop=True)


# ---------------------------------------------------------------------------
# 股票 CSV 读取 + LocalMarket
# ---------------------------------------------------------------------------


def _read_stock_frame(path: Path, code: str) -> pd.DataFrame:
    """读取一只股票 CSV -> 原始校验 -> build_qfq_frame。"""
    path = Path(path)
    label = f"股票 {code}"
    try:
        frame = _read_csv_with_fallback(path, label=label)
    except ValueError as exc:
        raise ValueError(f"股票 {code}（{path}）：{exc}") from exc
    if frame.empty:
        raise ValueError(f"股票 {code}（{path}）：CSV 没有数据行（文件为空或仅有表头）")
    missing = [column for column in _RAW_REQUIRED_COLUMNS if column not in frame.columns]
    if missing:
        raise ValueError(f"股票 {code}（{path}）：缺少必需列：{', '.join(missing)}")

    # 股票代码列：空值容忍；非空必须能归一化且与文件代码一致（避免代码串行）。
    # 正常文件整列同一代码：只校验不同取值（首次出现行），避免逐行重复归一化。
    raw_codes = frame["股票代码"].astype("string").str.strip()
    first_seen: dict[str, int] = {}
    for row, raw_code in enumerate(raw_codes.tolist()):
        if raw_code is None or pd.isna(raw_code) or str(raw_code) == "":
            continue
        text = str(raw_code)
        if text in first_seen:
            continue
        first_seen[text] = row
        try:
            normalized = normalize_code(text)
        except ValueError as exc:
            raise _data_row_error(f"股票 {code}", row, f"股票代码无法识别：{raw_code!r}（{exc}）") from exc
        if normalized != code:
            raise _data_row_error(
                f"股票 {code}",
                row,
                f"股票代码与文件名代码不一致：CSV 中为 {raw_code!r}（归一化 {normalized}）",
            )

    mapped = pd.DataFrame(
        {
            "date": frame["交易日期"].to_numpy(),
            "open": frame["开盘价"].to_numpy(),
            "high": frame["最高价"].to_numpy(),
            "low": frame["最低价"].to_numpy(),
            "close": frame["收盘价"].to_numpy(),
            "prev_close": frame["前收盘价"].to_numpy(),
            "volume": frame["成交量"].to_numpy(),
            "name": frame["股票名称"].to_numpy(),
        }
    )
    if _RAW_AMOUNT_COLUMN in frame.columns:
        mapped["amount"] = frame[_RAW_AMOUNT_COLUMN].to_numpy()
    return build_qfq_frame(mapped, code=code)


@dataclass
class LocalMarket:
    """本地市场数据视图。

    - ``codes``：本次运行的股票代码（全部或 ``--codes`` 子集，归一化且去重；子集保留调用方顺序）；
    - ``calendar``：``[start, end]`` 内实际交易日（本地全市场并集；即使 codes 为子集也用全部文件）；
    - ``index``：仅 ``require_index=True`` 时加载，列为 ``date, market_close``，与 calendar 对齐；
    - ``breadth``：仅 ``require_breadth=True`` 时加载，列为 ``date, up_count, limit_down_count``，与 calendar 对齐；
    - ``load_stock(code)``：按需读取该股全历史 qfq 帧（不受 start/end 截断，供预热；每次返回新对象）。
    """

    data_dir: Path
    codes: tuple[str, ...]
    calendar: pd.DatetimeIndex
    index: pd.DataFrame | None
    breadth: pd.DataFrame | None

    def load_stock(self, code: str) -> pd.DataFrame:
        normalized = normalize_code(code)
        data_dir = Path(self.data_dir)
        if normalized not in self.codes:
            raise ValueError(
                f"股票 {normalized} 不在本次市场代码集合内（codes 子集未包含它；"
                f"目录 {data_dir} 中即使存在该文件也不会加载）"
            )
        path = data_dir / f"{normalized}.csv"
        if not path.is_file():
            # 兼容文件名未带归一化前缀的合法 CSV（如 600000.csv）；只做兜底查找。
            for candidate in sorted(data_dir.iterdir()):
                if not candidate.is_file() or candidate.suffix.lower() != ".csv":
                    continue
                try:
                    candidate_code = normalize_code(candidate.stem)
                except ValueError:
                    continue
                if candidate_code == normalized:
                    path = candidate
                    break
        if not path.is_file():
            raise ValueError(f"股票 {normalized} 的文件不存在：{data_dir / (normalized + '.csv')}")
        return _read_stock_frame(path, normalized)


# ---------------------------------------------------------------------------
# 指数 / 广度
# ---------------------------------------------------------------------------


def _load_index_frame(path: str | Path, calendar: pd.DatetimeIndex) -> pd.DataFrame:
    path = Path(path)
    label = "指数"
    try:
        frame = _read_csv_with_fallback(path, label=label)
    except ValueError as exc:
        raise ValueError(f"指数数据读取失败：{exc}") from exc
    if frame.empty:
        raise ValueError(f"指数数据为空或没有数据行（文件为空或仅有表头）：{path}")
    if "date" not in frame.columns:
        raise ValueError(f"指数数据缺少必需列：date（文件：{path}）")
    close_column = "market_close" if "market_close" in frame.columns else ("close" if "close" in frame.columns else None)
    if close_column is None:
        raise ValueError(f"指数数据缺少必需列：close 或 market_close（文件：{path}）")

    dates = _validate_date_column(frame["date"], label=label)
    close = _coerce_numeric(frame[close_column])
    bad = ~np.isfinite(close) | (close <= 0.0)
    if bad.any():
        row = int(np.flatnonzero(bad)[0])
        raise ValueError(
            f"指数 数据第 {row + 1} 行：market_close 必须为有限正数，实际值 {frame[close_column].iloc[row]!r}"
            f"（列 {close_column}；文件：{path}）"
        )

    index_dates = pd.DatetimeIndex(dates).astype("datetime64[ns]")
    missing = calendar.difference(index_dates)
    if len(missing):
        sample = ", ".join(str(day.date()) for day in missing[:5])
        raise ValueError(
            f"指数数据未覆盖所需交易日：缺少 {len(missing)} 个交易日（如 {sample}；文件：{path}）"
        )
    values = pd.Series(close, index=index_dates)
    aligned = values.reindex(calendar)
    if bool(aligned.isna().any()):  # 防御：理论上由上面的覆盖检查兜住
        sample = ", ".join(str(day.date()) for day in aligned[aligned.isna()].index[:5])
        raise ValueError(f"指数数据未覆盖所需交易日（如 {sample}；文件：{path}）")
    return pd.DataFrame({"date": calendar, "market_close": aligned.to_numpy(dtype=np.float64)})


def _load_breadth_frame(
    path: str | Path,
    calendar: pd.DatetimeIndex,
    *,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> pd.DataFrame:
    path = Path(path)
    label = "广度"
    try:
        frame = _read_csv_with_fallback(path, label=label)
    except ValueError as exc:
        raise ValueError(f"广度数据读取失败：{exc}") from exc
    if frame.empty:
        raise ValueError(f"广度数据为空或没有数据行（文件为空或仅有表头）：{path}")
    required = ["date", "up_count", "limit_down_count"]
    missing_columns = [column for column in required if column not in frame.columns]
    if missing_columns:
        raise ValueError(f"广度数据缺少必需列：{', '.join(missing_columns)}（文件：{path}）")

    dates = _validate_date_column(frame["date"], label=label)
    counts: dict[str, np.ndarray] = {}
    for column in ("up_count", "limit_down_count"):
        values = _coerce_numeric(frame[column])
        bad = ~np.isfinite(values) | (values < 0.0) | (values != np.floor(values))
        if bad.any():
            row = int(np.flatnonzero(bad)[0])
            raise ValueError(
                f"广度 数据第 {row + 1} 行：{column} 必须为非负整数，实际值 {frame[column].iloc[row]!r}"
                f"（文件：{path}）"
            )
        counts[column] = values.astype(np.int64)

    index_dates = pd.DatetimeIndex(dates).astype("datetime64[ns]")
    in_range = index_dates[(index_dates >= start) & (index_dates <= end)]
    calendar_set = set(calendar)
    breadth_set = set(in_range)
    missing_days = [day for day in calendar if day not in breadth_set]
    if missing_days:
        sample = ", ".join(str(day.date()) for day in missing_days[:5])
        raise ValueError(
            f"广度数据未覆盖所需交易日：缺少 {len(missing_days)} 个交易日（如 {sample}；文件：{path}）"
        )
    extra_days = sorted(breadth_set - calendar_set)
    if extra_days:
        sample = ", ".join(str(day.date()) for day in extra_days[:5])
        raise ValueError(
            f"广度数据与本地交易日历不一致：请求区间内多出 {len(extra_days)} 个交易日"
            f"（如 {sample}）；文件：{path}"
        )

    aligned: dict[str, np.ndarray] = {}
    for column, values in counts.items():
        aligned[column] = (
            pd.Series(values, index=index_dates).reindex(calendar).to_numpy(dtype=np.int64)
        )
    return pd.DataFrame(
        {
            "date": calendar,
            "up_count": aligned["up_count"],
            "limit_down_count": aligned["limit_down_count"],
        }
    )


# ---------------------------------------------------------------------------
# 市场装配
# ---------------------------------------------------------------------------


def load_local_market(
    *,
    start: str,
    end: str,
    data_dir: str | Path = STOCK_DATA_DIR,
    codes: Sequence[str] | None = None,
    index_path: str | Path = DEFAULT_INDEX_PATH,
    breadth_path: str | Path = DEFAULT_BREADTH_PATH,
    require_index: bool = False,
    require_breadth: bool = False,
) -> LocalMarket:
    """装配本地市场：校验区间、扫描全市场交易日并集、按需加载并对齐指数/广度。

    约定/边界：
    - ``start``/``end`` 含端点；接受 ``YYYY-MM-DD`` 或 ``YYYYMMDD``。**边界必须落在本地全市场日历覆盖
      ``[full_calendar[0], full_calendar[-1]]`` 内**；``start`` 早于覆盖起点或 ``end`` 晚于覆盖终点 ->
      ValueError（点名请求区间与实际覆盖，不静默缩短/截断）。覆盖内的非交易日（周末/节假日）不报错：
      实际日历为 ``[start, end]`` 内的本地市场交易日；区间内没有任何交易日 -> ValueError。
    - 日历 = ``data_dir`` 全部 ``*.csv`` 的日期并集（与 ``codes`` 无关）；要求 ``codes`` 子集时，
      仅显式指定的股票参与模拟，但日历/指数/广度仍是全市场口径。
    - ``require_index=False`` 时完全不读取/不要求指数；``True`` 时要求覆盖 ``calendar`` 每个交易日且
      ``market_close`` 有限 >0（文件支持 ``close`` 或 ``market_close`` 列；额外日期忽略）。
    - ``require_breadth=False`` 时完全不读取/不要求广度；``True`` 时要求区间内广度日期集合与 ``calendar``
      完全一致（缺日/多日均硬失败），数值为非负整数；``total`` 列不需要且不返回。
    - 不联网、不自动补数据、不修改 ``data_dir``。
    """
    start_ts = _parse_bound(start, "start")
    end_ts = _parse_bound(end, "end")
    if start_ts > end_ts:
        raise ValueError(f"start（{start_ts.date()}）不能晚于 end（{end_ts.date()}）")

    data_dir = Path(data_dir)
    if not data_dir.exists():
        raise ValueError(f"本地股票数据目录不存在：{data_dir}")
    if not data_dir.is_dir():
        raise ValueError(f"本地股票数据路径不是目录：{data_dir}")

    paths = sorted(
        (candidate for candidate in data_dir.iterdir() if candidate.is_file() and candidate.suffix.lower() == ".csv"),
        key=lambda candidate: candidate.name,
    )
    if not paths:
        raise ValueError(f"本地股票数据目录中没有 CSV 文件：{data_dir}")

    code_by_path: dict[Path, str] = {}
    path_by_code: dict[str, Path] = {}
    for path in paths:
        try:
            stock_code = normalize_code(path.stem)
        except ValueError as exc:
            raise ValueError(f"股票文件名无法识别：{path.name}（{exc}）") from exc
        if stock_code in path_by_code:
            raise ValueError(
                f"股票代码 {stock_code} 存在多个文件：{path_by_code[stock_code].name} 与 {path.name}"
            )
        code_by_path[path] = stock_code
        path_by_code[stock_code] = path

    if codes is None:
        selected = tuple(code_by_path[path] for path in paths)
    else:
        if isinstance(codes, (str, bytes)):
            raise ValueError("codes 必须是代码序列（如 ['600000', '000001']），不能是单个字符串")
        selected_list: list[str] = []
        seen: set[str] = set()
        for raw_code in codes:
            stock_code = normalize_code(raw_code)
            if stock_code not in path_by_code:
                raise ValueError(
                    f"股票 {stock_code} 的文件不存在：{data_dir / (stock_code + '.csv')}（data_dir={data_dir}）"
                )
            if stock_code not in seen:
                seen.add(stock_code)
                selected_list.append(stock_code)
        if not selected_list:
            raise ValueError("codes 为空：至少需要 1 只股票；不传 codes 表示全市场")
        selected = tuple(selected_list)

    # --- 日历：全部本地 CSV 的交易日并集（只读日期列；不在此做完整逐行校验，load_stock 时严格校验） ---
    selected_set = set(selected)
    subset_requested = codes is not None
    raw_date_strings: set[str] = set()
    for path in paths:
        stock_code = code_by_path[path]
        try:
            date_frame = _read_csv_with_fallback(path, label=f"股票 {stock_code}", usecols=["交易日期"])
        except ValueError as exc:
            # --codes 子集调试：未选中的损坏文件不妨碍本次子集运行。
            if subset_requested and stock_code not in selected_set:
                continue
            raise ValueError(f"股票 {stock_code}（{path}）：无法读取交易日期列：{exc}") from exc
        if date_frame.empty:
            continue
        date_text = date_frame["交易日期"].astype("string").str.strip()
        raw_date_strings.update(str(value) for value in date_text.tolist() if not pd.isna(value))

    if not raw_date_strings:
        raise ValueError(
            f"本地股票数据没有可用交易日期（{data_dir}；所有 CSV 为空或仅有表头）"
        )

    sorted_raw_dates = sorted(raw_date_strings)
    parsed_union = _parse_date_series(pd.Series(sorted_raw_dates, dtype="object"))
    bad_union = np.asarray(pd.isna(parsed_union), dtype=bool)
    if bad_union.any():
        bad_value = sorted_raw_dates[int(np.flatnonzero(bad_union)[0])]
        culprit: tuple[str, Path] | None = None
        for path in paths:
            stock_code = code_by_path[path]
            try:
                date_frame = _read_csv_with_fallback(path, label=f"股票 {stock_code}", usecols=["交易日期"])
            except ValueError:
                continue
            if not date_frame.empty and (
                date_frame["交易日期"].astype("string").str.strip() == bad_value
            ).any():
                culprit = (stock_code, path)
                break
        where = f"股票 {culprit[0]}（{culprit[1]}）" if culprit is not None else f"数据目录 {data_dir}"
        raise ValueError(f"{where}：交易日期无法解析：{bad_value!r}（支持 YYYY-MM-DD 或 YYYYMMDD）")

    union_dates = sorted(set(parsed_union.dropna().tolist()))
    full_calendar = pd.DatetimeIndex(union_dates).astype("datetime64[ns]")
    coverage_start = full_calendar[0]
    coverage_end = full_calendar[-1]
    # 设计 §6.1：所需数据必须覆盖请求区间；请求边界超出本地覆盖 -> 硬失败，不静默缩短/截断。
    # 注意：只比较边界日期，覆盖内的非交易日（周末/节假日）仍允许，稍后解析为区间内实际交易日。
    if start_ts < coverage_start or end_ts > coverage_end:
        problems: list[str] = []
        if start_ts < coverage_start:
            problems.append(f"start={start_ts.date()} 早于覆盖起点 {coverage_start.date()}")
        if end_ts > coverage_end:
            problems.append(f"end={end_ts.date()} 晚于覆盖终点 {coverage_end.date()}")
        raise ValueError(
            f"请求区间 {start_ts.date()} ~ {end_ts.date()} 超出本地股票数据覆盖范围 "
            f"{coverage_start.date()} ~ {coverage_end.date()}（共 {len(full_calendar)} 个交易日）："
            + "；".join(problems)
        )
    calendar = full_calendar[(full_calendar >= start_ts) & (full_calendar <= end_ts)]
    if len(calendar) == 0:
        raise ValueError(
            f"请求区间 {start_ts.date()} ~ {end_ts.date()} 内没有本地股票交易日"
            f"（本地数据覆盖 {coverage_start.date()} ~ {coverage_end.date()}，"
            f"共 {len(full_calendar)} 个交易日；覆盖内的非交易日不报错）"
        )
    calendar = pd.DatetimeIndex(calendar).astype("datetime64[ns]")

    index_frame: pd.DataFrame | None = None
    breadth_frame: pd.DataFrame | None = None
    if require_index:
        index_frame = _load_index_frame(index_path, calendar)
    if require_breadth:
        breadth_frame = _load_breadth_frame(breadth_path, calendar, start=start_ts, end=end_ts)

    return LocalMarket(
        data_dir=data_dir,
        codes=selected,
        calendar=calendar,
        index=index_frame,
        breadth=breadth_frame,
    )


# ---------------------------------------------------------------------------
# ETF（已前复权缓存，不再复权）
# ---------------------------------------------------------------------------

_ETF_COLUMNS = ["date", "open", "high", "low", "close", "volume", "amount", "prev_close"]


def _optional_etf_numeric(
    frame: pd.DataFrame,
    column: str,
    *,
    label: str,
    positive: bool = False,
    nonnegative: bool = False,
) -> np.ndarray:
    """ETF 可选数值列：缺失允许（-> NaN）；非空必须有限且满足正/非负约束。"""
    if column not in frame.columns:
        return np.full(len(frame), np.nan, dtype=np.float64)
    values = _coerce_numeric(frame[column])
    raw_values = frame[column].tolist()
    for row, raw_value in enumerate(raw_values):
        if _is_missing_value(raw_value):
            values[row] = np.nan
            continue
        value = values[row]
        if not np.isfinite(value):
            raise _data_row_error(
                label,
                row,
                f"{_ETF_LABELS[column]} 必须为有限数值（缺失可为空），实际值 {raw_value!r}",
            )
        if positive and value <= 0.0:
            raise _data_row_error(
                label,
                row,
                f"{_ETF_LABELS[column]} 必须为有限正数（缺失可为空），实际值 {raw_value!r}",
            )
        if nonnegative and value < 0.0:
            raise _data_row_error(
                label,
                row,
                f"{_ETF_LABELS[column]} 必须为有限且 >= 0 的数值（缺失可为空），实际值 {raw_value!r}",
            )
    return values


_ETF_LABELS = {
    "open": "开盘价（open）",
    "high": "最高价（high）",
    "low": "最低价（low）",
    "close": "收盘价（close）",
    "volume": "成交量（volume）",
    "amount": "成交额（amount）",
    "prev_close": "前收盘价（prev_close）",
}


def load_etf_frame(code: str, *, cache_dir: str | Path = ETF_CACHE_DIR) -> pd.DataFrame:
    """读取 ``<cache_dir>/<exchange><digits>.csv`` 的 ETF 行情（已是前复权，直接返回、不再复权）。

    返回列：``date, open, high, low, close, volume, amount, prev_close``，按日期升序、唯一。
    必需列：``date, close``；其余列可选（缺失 -> NaN，真实缓存全部有）。
    校验：日期可解析且严格升序/唯一；``close`` 有限 >0；存在的可选列非空值必须有限并满足
    OHLC/成交量/成交额/前收约束；OHLC 关系非法硬失败。只返回缓存全部行（不按区间过滤）。
    """
    normalized = normalize_code(code)
    cache_dir = Path(cache_dir)
    path = cache_dir / f"{normalized}.csv"
    label = f"ETF {normalized}"
    try:
        frame = _read_csv_with_fallback(path, label=label)
    except ValueError as exc:
        raise ValueError(f"{label}（{path}）：{exc}") from exc
    if frame.empty:
        raise ValueError(f"{label}（{path}）：CSV 没有数据行（文件为空或仅有表头）")
    missing_columns = [column for column in ("date", "close") if column not in frame.columns]
    if missing_columns:
        raise ValueError(f"{label}（{path}）：缺少必需列：{', '.join(missing_columns)}")

    dates = _validate_date_column(frame["date"], label=label)
    close = _coerce_numeric(frame["close"])
    bad_close = ~np.isfinite(close) | (close <= 0.0)
    if bad_close.any():
        row = int(np.flatnonzero(bad_close)[0])
        raise _data_row_error(
            label,
            row,
            f"收盘价（close）必须为有限正数，实际值 {frame['close'].iloc[row]!r}",
        )

    open_ = _optional_etf_numeric(frame, "open", label=label, positive=True)
    high = _optional_etf_numeric(frame, "high", label=label, positive=True)
    low = _optional_etf_numeric(frame, "low", label=label, positive=True)
    volume = _optional_etf_numeric(frame, "volume", label=label, nonnegative=True)
    amount = _optional_etf_numeric(frame, "amount", label=label, nonnegative=True)
    prev_close = _optional_etf_numeric(frame, "prev_close", label=label, positive=True)

    # OHLC 关系（仅在 open/high/low 均非空的行可判定；真实缓存均完整）。
    tolerance = 1e-9 * np.maximum(1.0, np.abs(high))
    comparable = np.isfinite(open_) & np.isfinite(high) & np.isfinite(low)
    with np.errstate(invalid="ignore"):
        bad_high = comparable & (high + tolerance < np.maximum(open_, close))
        bad_low = comparable & (low - tolerance > np.minimum(open_, close))
    bad_ohlc = bad_high | bad_low
    if bad_ohlc.any():
        row = int(np.flatnonzero(bad_ohlc)[0])
        raise _data_row_error(
            label,
            row,
            "OHLC 关系非法："
            f"open={open_[row]:g}, high={high[row]:g}, low={low[row]:g}, close={close[row]:g}"
            "（要求 high >= max(open, close) 且 low <= min(open, close)）",
        )

    out = pd.DataFrame(
        {
            "date": dates.to_numpy(),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "amount": amount,
            "prev_close": prev_close,
        }
    )
    out["date"] = pd.to_datetime(out["date"]).astype("datetime64[ns]")
    return out[_ETF_COLUMNS].reset_index(drop=True)
