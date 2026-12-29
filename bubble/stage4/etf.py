"""Stage 4 ETF 单标的买入持有回测（设计 §9；不套 stage、不做择时/信号）。

口径
----
- 数据：``load_etf_frame(code, cache_dir=...)`` 读取已前复权 ETF 缓存（不再复权）；
- 区间：请求 ``[start, end]``（含端点，支持 ``YYYY-MM-DD`` / ``YYYYMMDD``）必须被缓存
  覆盖：``start >= 缓存首日`` 且 ``end <= 缓存末日``，否则 ``ValueError``（**不静默缩短**
  或夹取区间）。区间内取 ``start <= date <= end`` 的全部缓存行；非交易日边界自然落到
  区间内首/尾交易日；区间内 0 行或仅 1 行 → ``ValueError``（买入持有至少需要 2 个交易日）；
- 买入：区间首个交易日**收盘价**；股数 = 能负担的最大 100 股整手，成本含
  ``bubble.cost.DEFAULT_PARAMS`` 买入费用（佣金/过户费/滑点；买入无印花税），
  即 ``price * shares + buy_cost <= initial_capital``；现金不为负、不融资、不买零股；
  一手都买不起 → ``ValueError``（点名 code、资金、首日价与一手成本）；
- 持有：不中途加减仓；现金（buy 后余钱）恒定；每日
  ``market_value = shares * close``，``equity = cash + market_value``；
- ``metrics`` = ``performance_metrics(daily, initial_capital)``：买入费用已扣、**不计**
  尚未发生的卖出费用；回撤 running peak 以 initial_capital 为起始基线（首日买入费用
  进入首日收益、波动率与 MDD）；
- ``net_after_sell``：最后收盘价卖出全部份额，扣卖出费用（含印花税）后的净口径：
  ``final_equity = 最后一日 equity - sell_cost``，``total_return = final_equity /
  initial_capital - 1``，年化用同一 365 自然日公式（``calendar_days =
  (last_date - first_date).days + 1``）；
- ``trades``：仅 1 行买入记录（``date, code, side, price, shares, cost, reason``），
  ``side="buy"``、``reason="buy_and_hold"``；**不写卖出成交行**（未发生真实卖出，
  净卖出结果在 ``net_after_sell`` 中单独列示）；
- 多只 ETF：按请求顺序逐一独立回测（每只均以相同的 ``initial_capital`` 起算），
  代码经 ``normalize_code`` 归一化并保序去重；任一代码失败即整体 ``ValueError``
  （不返回部分结果）。

``EtfResult.summary`` 字段（稳定 schema，供 report/CLI 消费）::

    code, requested_start, requested_end,          # 归一化代码；请求区间 ISO 日期
    start_date, end_date,                          # 实际首/尾交易日 ISO 日期
    initial_capital,
    buy_date, buy_price, shares, buy_amount, buy_cost, leftover_cash,
    final_close, final_equity,                     # 期末权益（未扣卖出费用，= metrics）
    sell_cost, final_equity_after_sell,
    total_return, annualized_return,               # 未扣卖出费用（= metrics）
    net_total_return, net_annualized_return,       # 扣卖出费用（= net_after_sell）
    trading_days, calendar_days,
    net_after_sell,                                # dict，同 EtfResult.net_after_sell
    yearly                                         # list[dict]，yearly_performance(...)

``net_after_sell`` 字段::

    sell_date, sell_price, sell_shares, sell_amount, sell_cost,
    final_equity, final_equity_after_sell,         # 均为扣卖出费用后的净期末权益
    total_return, annualized_return

日期一律 ``YYYY-MM-DD`` 字符串；全部输出严格 JSON 安全（有限 float / None）。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd

from bubble.cost import DEFAULT_PARAMS, trade_cost
from bubble.stage4.local_data import ETF_CACHE_DIR, load_etf_frame, normalize_code
from bubble.stage4.metrics import (
    _annualize_return,
    _validate_initial_capital,
    performance_metrics,
    yearly_performance,
)

__all__ = ["EtfResult", "BUY_REASON", "run_etf_buy_hold"]

BUY_REASON = "buy_and_hold"
_LOT_SIZE = 100
_TRADE_COLUMNS = ["date", "code", "side", "price", "shares", "cost", "reason"]
_DAILY_COLUMNS = ["date", "cash", "market_value", "equity"]
_DATE_FORMATS: tuple[tuple[str, str], ...] = (
    ("%Y-%m-%d", r"\d{4}-\d{2}-\d{2}"),
    ("%Y%m%d", r"\d{8}"),
)


@dataclass(frozen=True)
class EtfResult:
    """单只 ETF 买入持有结果（不可变 dataclass）。

    Attributes:
        code: 归一化代码（如 ``sh510300``）。
        summary: 摘要 dict（schema 见模块文档）。
        metrics: ``performance_metrics(daily, initial_capital)``（买入费用已扣、
            不计尚未发生的卖出费用）。
        net_after_sell: 期末按最后收盘价卖出并扣卖出费用后的净口径 dict。
        daily: ``date, cash, market_value, equity``（每个交易一行）。
        trades: 仅含 1 行买入记录（``date, code, side, price, shares, cost,
            reason``）；不包含卖出成交行。
    """

    code: str
    summary: dict[str, Any]
    metrics: dict[str, Any]
    net_after_sell: dict[str, Any]
    daily: pd.DataFrame
    trades: pd.DataFrame


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _iso(day: pd.Timestamp) -> str:
    """Timestamp → ``YYYY-MM-DD``。"""
    return f"{int(day.year):04d}-{int(day.month):02d}-{int(day.day):02d}"


def _parse_bound(value: Any, name: str) -> pd.Timestamp:
    """解析 start/end 边界（YYYY-MM-DD、YYYYMMDD、date/Timestamp）；失败抛 ValueError。"""
    if isinstance(value, (pd.Timestamp, datetime, date, np.datetime64)):
        try:
            timestamp = pd.Timestamp(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{name} 不是有效日期：{value!r}（支持 YYYY-MM-DD 或 YYYYMMDD）"
            ) from exc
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
    if timestamp.tzinfo is not None:
        timestamp = timestamp.tz_localize(None)
    return timestamp.normalize()


def _normalize_codes(codes: Sequence[str]) -> list[str]:
    """校验并归一化 ETF 代码序列：保序去重；空/字符串/非序列 → ValueError。"""
    if isinstance(codes, (str, bytes)):
        raise ValueError("codes 必须是 ETF 代码序列（如 ['510300', '518880']），不能是单个字符串")
    try:
        raw_codes = list(codes)
    except TypeError:
        raise ValueError(
            f"codes 必须是 ETF 代码序列（如 ['510300', '518880']），实际为 {type(codes).__name__}"
        ) from None
    if not raw_codes:
        raise ValueError("codes 为空：至少需要 1 只 ETF 代码")
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in raw_codes:
        code = normalize_code(raw)
        if code not in seen:
            seen.add(code)
            normalized.append(code)
    return normalized


def _buy_cost(price: float, shares: int) -> float:
    """买入费用（DEFAULT_PARAMS；佣金最低 5 元 + 过户费 + 滑点；无印花税）。"""
    return float(
        trade_cost({"side": "buy", "price": price, "shares": shares}, DEFAULT_PARAMS)["total"]
    )


def _sell_cost(price: float, shares: int) -> float:
    """卖出费用（DEFAULT_PARAMS；佣金 + 印花税 + 过户费 + 滑点）。"""
    return float(
        trade_cost({"side": "sell", "price": price, "shares": shares}, DEFAULT_PARAMS)["total"]
    )


def _choose_buy(price: float, capital: float, code: str) -> tuple[int, float]:
    """选最大整手股数使 ``price*shares + 买入费用 <= capital``；返回 (shares, 买入费用)。

    一手都买不起 → ``ValueError``（含 code、资金、首日价、一手成本）。
    """
    if not math.isfinite(price) or price <= 0.0:
        raise ValueError(f"ETF {code}：首日收盘价必须为有限正数，实际值 {price!r}")
    tolerance = 1e-9 * max(1.0, capital)
    lots = int(math.floor(capital / (price * _LOT_SIZE)))
    while lots > 0:
        shares = lots * _LOT_SIZE
        cost = _buy_cost(price, shares)
        if price * shares + cost <= capital + tolerance:
            break
        lots -= 1
    # 浮点除法可能把恰好可负担的整手数向下少算 1 手；仅在含费用真实可负担时补回。
    while (
        price * ((lots + 1) * _LOT_SIZE) + _buy_cost(price, (lots + 1) * _LOT_SIZE)
        <= capital + tolerance
    ):
        lots += 1
    if lots <= 0:
        one_lot_cost = _buy_cost(price, _LOT_SIZE)
        one_lot_total = price * _LOT_SIZE + one_lot_cost
        raise ValueError(
            f"ETF {code}：可用资金 {capital:.2f} 元不足以买入 1 手（100 股 × 首日收盘价 "
            f"{price:g} 元 + 买入费用 {one_lot_cost:.2f} 元 = {one_lot_total:.2f} 元；"
            "不融资、不买零股）"
        )
    shares = lots * _LOT_SIZE
    cost = _buy_cost(price, shares)
    return shares, cost


# ---------------------------------------------------------------------------
# 单只 ETF
# ---------------------------------------------------------------------------


def _run_single(
    code: str,
    *,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    capital: float,
    cache_dir: Path,
) -> EtfResult:
    """单只 ETF 买入持有（调用方已完成 code 归一化、区间与资金校验）。"""
    path = cache_dir / f"{code}.csv"
    try:
        frame = load_etf_frame(code, cache_dir=cache_dir)
    except ValueError as exc:
        # 数据层行级错误只带 ETF 代码，这里补上缓存文件路径，便于定位。
        raise ValueError(f"ETF {code} 缓存读取失败（{path}）：{exc}") from exc
    first_available = pd.Timestamp(frame["date"].iloc[0])
    last_available = pd.Timestamp(frame["date"].iloc[-1])
    start_iso = _iso(start_ts)
    end_iso = _iso(end_ts)
    first_iso = _iso(first_available)
    last_iso = _iso(last_available)

    if start_ts < first_available or end_ts > last_available:
        if start_ts < first_available:
            reason = f"请求 start {start_iso} 早于缓存首日 {first_iso}"
        else:
            reason = f"请求 end {end_iso} 晚于缓存末日 {last_iso}"
        raise ValueError(
            f"ETF {code} 请求区间 {start_iso} ~ {end_iso} 超出缓存覆盖 {first_iso} ~ {last_iso}："
            f"{reason}（不静默缩短区间；cache_dir={cache_dir}）"
        )

    dates = frame["date"]
    rows = frame.loc[(dates >= start_ts) & (dates <= end_ts)].reset_index(drop=True)
    if rows.empty:
        raise ValueError(
            f"ETF {code} 在请求区间 {start_iso} ~ {end_iso} 内没有交易日（0 个交易日；"
            f"缓存覆盖 {first_iso} ~ {last_iso}；不静默延长区间）"
        )
    if len(rows) < 2:
        raise ValueError(
            f"ETF {code} 在请求区间 {start_iso} ~ {end_iso} 内仅 {len(rows)} 个交易日；"
            f"买入持有至少需要 2 个交易日（不静默延长区间；缓存覆盖 {first_iso} ~ {last_iso}）"
        )

    closes = rows["close"].to_numpy(dtype="float64")
    buy_price = float(closes[0])
    shares, buy_cost = _choose_buy(buy_price, capital, code)
    buy_amount = buy_price * shares
    tolerance = 1e-9 * max(1.0, capital)
    leftover = capital - buy_amount - buy_cost
    if leftover < 0.0:
        if leftover < -tolerance:  # pragma: no cover - _choose_buy 已保证预算
            raise ValueError(
                f"ETF {code}：内部资金校验失败（买入后现金为 {leftover:.6f}，不得为负）"
            )
        leftover = 0.0

    market_value = shares * closes
    equity = leftover + market_value
    daily = pd.DataFrame(
        {
            "date": rows["date"].to_numpy(dtype="datetime64[ns]"),
            "cash": np.full(len(rows), leftover, dtype="float64"),
            "market_value": market_value.astype("float64"),
            "equity": equity.astype("float64"),
        },
        columns=_DAILY_COLUMNS,
    )

    buy_day = pd.Timestamp(rows["date"].iloc[0])
    last_day = pd.Timestamp(rows["date"].iloc[-1])
    trades = pd.DataFrame(
        [
            {
                "date": buy_day,
                "code": code,
                "side": "buy",
                "price": buy_price,
                "shares": int(shares),
                "cost": float(buy_cost),
                "reason": BUY_REASON,
            }
        ],
        columns=_TRADE_COLUMNS,
    )

    metrics = performance_metrics(daily, capital)
    yearly = yearly_performance(daily, capital)

    # summary 与 metrics 共用同一口径（trading_days=行数；calendar_days=diff+1）。
    trading_days = int(metrics["trading_days"])
    calendar_days = int(metrics["calendar_days"])
    final_close = float(closes[-1])
    final_equity = float(equity[-1])
    sell_shares = int(shares)
    sell_amount = final_close * sell_shares
    sell_cost = _sell_cost(final_close, sell_shares)
    final_equity_after_sell = final_equity - sell_cost
    net_total_return = final_equity_after_sell / capital - 1.0
    if not math.isfinite(net_total_return):
        raise ValueError(
            f"ETF {code}：无法计算有限净收益（final_equity_after_sell={final_equity_after_sell!r}, "
            f"initial_capital={capital!r}）"
        )
    net_annualized_return = _annualize_return(net_total_return, calendar_days)

    net_after_sell: dict[str, Any] = {
        "sell_date": _iso(last_day),
        "sell_price": final_close,
        "sell_shares": sell_shares,
        "sell_amount": float(sell_amount),
        "sell_cost": float(sell_cost),
        "final_equity": float(final_equity_after_sell),
        "final_equity_after_sell": float(final_equity_after_sell),
        "total_return": float(net_total_return),
        "annualized_return": net_annualized_return,
    }
    summary: dict[str, Any] = {
        "code": code,
        "requested_start": start_iso,
        "requested_end": end_iso,
        "start_date": _iso(buy_day),
        "end_date": _iso(last_day),
        "initial_capital": float(capital),
        "buy_date": _iso(buy_day),
        "buy_price": buy_price,
        "shares": int(shares),
        "buy_amount": float(buy_amount),
        "buy_cost": float(buy_cost),
        "leftover_cash": float(leftover),
        "final_close": final_close,
        "final_equity": final_equity,
        "sell_cost": float(sell_cost),
        "final_equity_after_sell": float(final_equity_after_sell),
        "total_return": float(metrics["total_return"]),
        "annualized_return": metrics["annualized_return"],
        "net_total_return": float(net_total_return),
        "net_annualized_return": net_annualized_return,
        "trading_days": trading_days,
        "calendar_days": calendar_days,
        "net_after_sell": dict(net_after_sell),
        "yearly": yearly,
    }
    return EtfResult(
        code=code,
        summary=summary,
        metrics=metrics,
        net_after_sell=net_after_sell,
        daily=daily,
        trades=trades,
    )


# ---------------------------------------------------------------------------
# 公共入口
# ---------------------------------------------------------------------------


def run_etf_buy_hold(
    codes: Sequence[str],
    *,
    start: str,
    end: str,
    initial_capital: float = 100_000.0,
    cache_dir: str | Path = ETF_CACHE_DIR,
) -> list[EtfResult]:
    """对若干 ETF 分别做单标的买入持有回测（不套 stage；设计 §9）。

    Args:
        codes: ETF 代码序列（如 ``["518880", "511010"]``；接受 ``sh510300`` /
            ``510300`` 等写法，经 ``normalize_code`` 归一化并保序去重）。
        start: 请求起点（含；``YYYY-MM-DD`` 或 ``YYYYMMDD``）；必须 >= 缓存首日。
        end: 请求终点（含）；必须 <= 缓存末日。
        initial_capital: 每只 ETF 独立起算的初始资金（有限正数；默认 100,000）。
        cache_dir: ETF 前复权缓存目录（默认 ``bubble.stage4.local_data.ETF_CACHE_DIR``）。

    Returns:
        与归一化后代码顺序一致的 ``list[EtfResult]``。

    Raises:
        ValueError: 日期区间非法/越界、区间内不足 2 个交易日、代码非法/为空、
            缓存文件缺失或格式非法、资金不足一手、initial_capital 非法等；
            消息点名代码/日期/路径/实际值，不返回部分结果。
    """
    start_ts = _parse_bound(start, "start")
    end_ts = _parse_bound(end, "end")
    if start_ts > end_ts:
        raise ValueError(f"start（{_iso(start_ts)}）不能晚于 end（{_iso(end_ts)}）")
    capital = _validate_initial_capital(initial_capital)
    normalized = _normalize_codes(codes)
    cache_path = Path(cache_dir)
    return [
        _run_single(
            code,
            start_ts=start_ts,
            end_ts=end_ts,
            capital=capital,
            cache_dir=cache_path,
        )
        for code in normalized
    ]
