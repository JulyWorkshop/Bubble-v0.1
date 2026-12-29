"""Market data adapters for Bubble v0.1.

Free-source only (Tencent snapshot / K-line; no broker, no TuShare).  The
adapter deliberately fails loudly: incomplete snapshots or malformed quotes
raise :class:`DataError` so the simulation never trades on stale/partial data.
"""

from __future__ import annotations

import concurrent.futures as _futures
import math
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import pandas as pd
import requests

__all__ = [
    "DataError",
    "Quote",
    "MarketSnapshot",
    "Breadth",
    "parse_tencent_quote",
    "parse_tencent_snapshot",
    "compute_breadth",
    "fetch_market_snapshot",
    "parse_tencent_kline",
    "fetch_tencent_klines",
    "fetch_snapshot_and_history",
]


class DataError(RuntimeError):
    """Raised when market data is missing, malformed or incomplete."""


@dataclass(frozen=True)
class Quote:
    code: str
    name: str
    close: float
    prev_close: float
    open: float
    high: float
    low: float
    volume: float
    amount: float
    limit_up: float
    limit_down: float
    date: str
    as_of: str


@dataclass(frozen=True)
class MarketSnapshot:
    date: str
    as_of: str
    quotes: dict[str, Quote]
    source: str = "tencent"


@dataclass(frozen=True)
class Breadth:
    date: str
    up_count: int
    limit_down_count: int
    total: int
    source: str = "tencent"


_QUOTE_RE = re.compile(r'v_([a-z]{2}\d{6})="([^"]*)"')


def _float_field(fields: Sequence[str], idx: int, code: str, name: str) -> float:
    try:
        value = float(fields[idx])
    except (IndexError, TypeError, ValueError) as exc:
        raise DataError(f"{code}: 字段 {name}（index={idx}）不是有效数字") from exc
    if not math.isfinite(value):
        raise DataError(f"{code}: 字段 {name} 非有限值")
    return value


def parse_tencent_quote(line: str) -> Quote:
    """Parse one ``v_sh600000="..."`` Tencent snapshot payload."""
    if not isinstance(line, str):
        raise DataError("quote line 必须是字符串")
    match = _QUOTE_RE.search(line.strip())
    if not match:
        raise DataError("无法识别的腾讯行情行")
    code = match.group(1)
    fields = match.group(2).split("~")
    if len(fields) < 49:
        raise DataError(f"{code}: 行情字段不足（{len(fields)}）")
    name = fields[1].strip()
    ts = fields[30].strip()
    if len(ts) < 8 or not ts[:8].isdigit():
        raise DataError(f"{code}: 行情时间戳无效：{ts!r}")
    date = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
    as_of = f"{date} {ts[8:10]}:{ts[10:12]}:{ts[12:14]}"
    close = _float_field(fields, 3, code, "close")
    prev_close = _float_field(fields, 4, code, "prev_close")
    if close <= 0 or prev_close <= 0:
        raise DataError(f"{code}: 价格必须为正（close={close}, prev_close={prev_close}）")
    return Quote(
        code=code,
        name=name,
        close=close,
        prev_close=prev_close,
        open=_float_field(fields, 5, code, "open"),
        high=_float_field(fields, 33, code, "high"),
        low=_float_field(fields, 34, code, "low"),
        volume=_float_field(fields, 6, code, "volume") * 100.0,  # 手 -> 股
        amount=_float_field(fields, 37, code, "amount") * 10_000.0,  # 万元 -> 元
        limit_up=_float_field(fields, 47, code, "limit_up"),
        limit_down=_float_field(fields, 48, code, "limit_down"),
        date=date,
        as_of=as_of,
    )


def parse_tencent_snapshot(
    text: str, *, expected_codes: Sequence[str] | None = None
) -> MarketSnapshot:
    if not isinstance(text, str) or not text.strip():
        raise DataError("腾讯快照为空")
    quotes: dict[str, Quote] = {}
    for match in _QUOTE_RE.finditer(text):
        q = parse_tencent_quote(match.group(0))
        quotes[q.code] = q
    if not quotes:
        raise DataError("腾讯快照中没有可解析的行情")
    if expected_codes is not None:
        missing = [c for c in expected_codes if c not in quotes]
        if missing:
            raise DataError(f"腾讯快照缺少 {len(missing)} 只股票，例如 {missing[:5]}")
    dates = {q.date for q in quotes.values()}
    if len(dates) != 1:
        raise DataError(f"腾讯快照日期不一致：{sorted(dates)}")
    date = next(iter(dates))
    as_of = max(q.as_of for q in quotes.values())
    return MarketSnapshot(date=date, as_of=as_of, quotes=quotes, source="tencent")


def compute_breadth(quotes: Mapping[str, Quote]) -> Breadth:
    if not quotes:
        raise DataError("Breadth 需要至少一条行情")
    dates = {q.date for q in quotes.values()}
    if len(dates) != 1:
        raise DataError(f"Breadth 行情日期不一致：{sorted(dates)}")
    up = 0
    limit_down = 0
    total = 0
    for q in quotes.values():
        if not (math.isfinite(q.close) and math.isfinite(q.prev_close)):
            raise DataError(f"{q.code}: 行情非有限")
        # 停牌/未交易/已退市代码（零成交量或零高低价）不是可交易行情，不能
        # 计入上涨家数/跌停家数，也不能作为买入候选。
        if q.volume <= 0 or q.high <= 0 or q.low <= 0:
            continue
        total += 1
        if q.close > q.prev_close:
            up += 1
        # 全市场自然跌停家数（含 ST，按行情自带跌停价；腾讯回退口径）。
        # 同花顺官方源会用官方跌停池总数替代这里的结果（含北交所/ST）。
        if q.limit_down > 0 and q.close <= q.limit_down + 1e-9 and q.prev_close > q.limit_down:
            limit_down += 1
    return Breadth(
        date=next(iter(dates)), up_count=up, limit_down_count=limit_down,
        total=total, source="tencent",
    )


def _response_text(resp: Any) -> str:
    try:
        if hasattr(resp, "encoding"):
            resp.encoding = "gbk"
        return resp.text
    except Exception as exc:  # pragma: no cover - requests object contract
        raise DataError(f"读取腾讯响应失败：{exc}") from exc


def fetch_market_snapshot(
    codes: Sequence[str], *, session: Any = None, batch_size: int = 80,
    timeout: float = 15.0, strict: bool = True,
) -> MarketSnapshot:
    """Fetch a full snapshot synchronously; any missing code is a hard failure."""
    codes = list(dict.fromkeys(codes))
    if not codes:
        raise DataError("codes 不能为空")
    if batch_size < 1:
        raise DataError("batch_size 必须 >= 1")
    if session is None:
        session = requests.Session()
    text_parts: list[str] = []
    for i in range(0, len(codes), batch_size):
        batch = codes[i:i + batch_size]
        url = "https://qt.gtimg.cn/q=" + ",".join(batch)
        try:
            resp = session.get(url, timeout=timeout)
            resp.raise_for_status()
        except Exception as exc:
            raise DataError(f"腾讯快照请求失败：{exc}") from exc
        text_parts.append(_response_text(resp))
    return parse_tencent_snapshot("\n".join(text_parts), expected_codes=codes if strict else None)


def parse_tencent_kline(payload: Mapping[str, Any], code: str) -> pd.DataFrame:
    """Parse Tencent ``fqkline`` data for one code (qfq daily bars)."""
    data = payload.get("data", {}).get(code, {}) if isinstance(payload, Mapping) else {}
    rows = data.get("qfqday") or data.get("day") or []
    records: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        try:
            date = str(row[0])
            open_, close, high, low, volume = (float(row[i]) for i in range(1, 6))
            if not all(math.isfinite(x) for x in (open_, close, high, low, volume)):
                continue
        except (TypeError, ValueError):
            continue
        volume_shares = volume * 100.0
        records.append({
            "date": date, "open": open_, "high": high, "low": low,
            "close": close, "volume": volume_shares,
            "amount": close * volume_shares,
        })
    if not records:
        raise DataError(f"{code}: 腾讯 K 线为空或格式错误")
    frame = pd.DataFrame.from_records(records)
    frame = frame.drop_duplicates(subset=["date"], keep="last").sort_values("date").reset_index(drop=True)
    return frame


def _fetch_one_kline(code: str, days: int, timeout: float) -> pd.DataFrame:
    # NB: web.ifzq.gtimg.cn / ifzq.gtimg.cn sit behind Tencent WAF and start
    # returning 501 after a full-market scan.  The proxy.finance.qq.com
    # endpoint serves the same qfq/day rows without the WAF block.
    url = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            resp = requests.get(url, params={"param": f"{code},day,,,{days},qfq"}, timeout=timeout)
            resp.raise_for_status()
            return parse_tencent_kline(resp.json(), code)
        except Exception as exc:  # noqa: BLE001 - aggregated into DataError below
            last_error = exc
    raise DataError(f"{code}: 获取 K 线失败：{last_error}")


def fetch_tencent_klines(
    codes: Sequence[str], *, days: int = 60, workers: int = 16, timeout: float = 12.0,
    strict: bool = True,
) -> dict[str, pd.DataFrame]:
    codes = list(dict.fromkeys(codes))
    if not codes:
        raise DataError("codes 不能为空")
    if days < 2:
        raise DataError("days 必须 >= 2")
    out: dict[str, pd.DataFrame] = {}
    errors: list[str] = []
    with _futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(_fetch_one_kline, c, days, timeout): c for c in codes}
        for fut in _futures.as_completed(futures):
            code = futures[fut]
            try:
                out[code] = fut.result()
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))
    if errors and strict:
        raise DataError(f"K 线获取不完整（{len(errors)}/{len(codes)}）：{errors[:3]}")
    return out


def fetch_snapshot_and_history(
    codes: Sequence[str], *, days: int = 60, workers: int = 16
) -> tuple[MarketSnapshot, dict[str, pd.DataFrame]]:
    snap = fetch_market_snapshot(codes)
    hist = fetch_tencent_klines(codes, days=days, workers=workers)
    return snap, hist
