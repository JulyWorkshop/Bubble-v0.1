"""数据读取与标准化（Bubble 回测引擎入口层）。

统一输出列 ``UNIFIED_COLUMNS``：
    date, open, high, low, close, volume, prev_close,
    source, snapshot_date, adjust_available

口径：
  - 本地 CSV（stock data/*.csv）：无涨跌幅/adjust_price_f，
    ``adjust_available=False``，只用于尾盘信号，不用于前复权定价；
    ``snapshot_date`` 取文件修改日期（快照日期）。
  - akshare ``stock_zh_a_hist(adjust="qfq")``：``adjust_available=True``，
    ``snapshot_date`` 为抓取当天（数据快照日期）。
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path

import pandas as pd

UNIFIED_COLUMNS = [
    "date", "open", "high", "low", "close", "volume", "prev_close",
    "source", "snapshot_date", "adjust_available",
]

# 本地 CSV 列名 -> 统一列名
_LOCAL_COLUMN_MAP = {
    "交易日期": "date",
    "开盘价": "open",
    "最高价": "high",
    "最低价": "low",
    "收盘价": "close",
    "前收盘价": "prev_close",
    "成交量": "volume",
}

# akshare stock_zh_a_hist 列名 -> 统一列名（prev_close 由 close.shift(1) 派生）
_AKSHARE_COLUMN_MAP = {
    "日期": "date",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
}

_LOCAL_DATA_DIR = Path(__file__).resolve().parent.parent / "stock data"


def _today() -> _dt.date:
    """返回抓取当天；单独抽出便于测试固定快照日期。"""
    return _dt.date.today()


def _import_akshare():
    """惰性导入 akshare；测试可 monkeypatch 本函数注入假实现。"""
    import akshare  # noqa: PLC0415 -- 惰性导入是有意的

    return akshare


def _to_akshare_symbol(code: str) -> str:
    """sh600000 / sz000001 / 600000 -> 600000 / 000001。"""
    code = str(code).strip()
    if len(code) > 6 and code[:2].lower() in ("sh", "sz", "bj"):
        return code[2:]
    return code


def _finalize(
    df: pd.DataFrame,
    *,
    source: str,
    snapshot_date: _dt.date,
    adjust_available: bool,
) -> pd.DataFrame:
    """统一列顺序与 dtype，返回新对象（避免 SettingWithCopy 警告）。"""
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"])
    out["source"] = source
    out["snapshot_date"] = pd.Timestamp(snapshot_date)
    out["adjust_available"] = bool(adjust_available)
    return out.loc[:, UNIFIED_COLUMNS]


def _read_local_csv(path: Path) -> pd.DataFrame:
    """按 UTF-8-sig -> GB18030 顺序尝试解码（brief 写 UTF-8-sig，实测本地文件为 GBK）。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return pd.read_csv(path, encoding=encoding, usecols=list(_LOCAL_COLUMN_MAP))
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError(
        "utf-8-sig/gb18030", b"", 0, 1, f"无法解码 {path.name}（已尝试两种编码）"
    )


def load_local_csv(code: str) -> pd.DataFrame:
    """读取 ``stock data/<code>.csv``（UTF-8-sig / GBK），返回统一列。"""
    path = _LOCAL_DATA_DIR / f"{code}.csv"
    raw = _read_local_csv(path)
    df = raw.rename(columns=_LOCAL_COLUMN_MAP)
    snapshot = _dt.date.fromtimestamp(path.stat().st_mtime)
    return _finalize(df, source="local", snapshot_date=snapshot, adjust_available=False)


# 覆盖校验容差（自然日）：请求日落在周末/节假日时，首个/末个交易日自然晚于/早于
# 请求边界。7 天可覆盖常规周末与长假，超出则视为数据源缺区间，绝不静默缩短。
COVERAGE_TOLERANCE_DAYS = 7


def validate_coverage(
    df: pd.DataFrame, start: str, end: str
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """校验日线是否覆盖请求区间，返回 ``(实际首日, 实际末日)``。

    数据空 / 缺 ``date`` 列 / 请求区间倒置 / 首尾超出容差，一律显式 ``ValueError``；
    调用方（CLI）据此拒绝输出"区间被悄悄缩短"的报告。
    """
    if df.empty or "date" not in df.columns:
        raise ValueError("数据为空或缺少 date 列，无法校验区间覆盖")
    dates = pd.to_datetime(df["date"])
    first, last = dates.min(), dates.max()
    req_start, req_end = pd.Timestamp(start), pd.Timestamp(end)
    if req_start > req_end:
        raise ValueError(f"请求区间起点晚于终点：{start} > {end}")
    tolerance = pd.Timedelta(days=COVERAGE_TOLERANCE_DAYS)
    if first > req_start + tolerance or last < req_end - tolerance:
        raise ValueError(
            f"数据未覆盖请求区间：请求 {req_start.date()} ~ {req_end.date()}，"
            f"实际 {first.date()} ~ {last.date()}；拒绝静默缩短区间"
        )
    return first, last


def fetch_qfq(code: str, start: str, end: str) -> pd.DataFrame:
    """用 akshare 前复权接口抓取日线，返回统一列。"""
    akshare = _import_akshare()
    raw = akshare.stock_zh_a_hist(
        symbol=_to_akshare_symbol(code),
        period="daily",
        start_date=str(start),
        end_date=str(end),
        adjust="qfq",
    )
    df = pd.DataFrame(raw).rename(columns=_AKSHARE_COLUMN_MAP)
    df = df.loc[:, list(_AKSHARE_COLUMN_MAP.values())].copy()
    df["prev_close"] = df["close"].shift(1)
    return _finalize(df, source="akshare", snapshot_date=_today(), adjust_available=True)
