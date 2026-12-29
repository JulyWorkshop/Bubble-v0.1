"""短/中/长线归类：按 FIFO 配对计算已平仓交易的持仓交易日数中位数。

口径（与阶段 1 报告一致）：
  - 持仓交易日数 = ``numpy.busday_count(买入日, 卖出日)``（工作日计数）；
  - FIFO：按输入顺序处理，买入入队 ``[date, shares_remaining]``，卖出依次消耗
    最早未平仓 lot；每消耗一个 lot（无论是否部分）记录一次持仓交易日数；
  - 若任意 trade 含 ``code`` 字段，按 ``code`` 分组各自配对，否则全局配对；
  - 只有卖出无买入、或未平仓买入不计；无完整平仓 -> ``无交易``；
  - 中位数 <= 5 交易日 -> 短线；<= 60 -> 中线；> 60 -> 长线。

本模块只做纯计算，不读写文件、无网络依赖。
"""

from __future__ import annotations

from collections import deque
from datetime import date
from statistics import median
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

SHORT_MAX_DAYS = 5
MID_MAX_DAYS = 60
THRESHOLDS_TEXT = "短线≤5 / 中线≤60 / 长线>60"
NO_TRADE_LABEL = "无交易"

__all__ = [
    "SHORT_MAX_DAYS",
    "MID_MAX_DAYS",
    "classify_stage",
    "summarize_stage",
]


def _as_date(value: Any) -> date:
    """把 Timestamp / datetime / date / 日期字符串统一成 ``datetime.date``。"""
    return pd.Timestamp(value).date()


def _closed_holding_days(trades: Sequence[Mapping[str, Any]]) -> list[int]:
    """返回每个被消耗 lot 的持仓交易日数列表（每次消耗一条）。"""
    grouped = any("code" in trade for trade in trades)
    lots_by_key: dict[Any, deque[list[Any]]] = {}
    holding_days: list[int] = []

    for trade in trades:
        side = trade.get("side")
        if side not in ("buy", "sell"):
            continue
        shares = int(trade.get("shares", 0) or 0)
        if shares <= 0:
            continue
        key = trade.get("code") if grouped else None
        lots = lots_by_key.setdefault(key, deque())
        if side == "buy":
            lots.append([_as_date(trade["date"]), shares])
            continue
        # 卖出：按 FIFO 消耗各 lot，每消耗一个 lot 记录一次持仓交易日数
        sell_date = _as_date(trade["date"])
        remaining = shares
        while remaining > 0 and lots:
            lot = lots[0]
            buy_date, lot_shares = lot[0], lot[1]
            consumed = min(lot_shares, remaining)
            lot[1] -= consumed
            remaining -= consumed
            holding_days.append(int(np.busday_count(buy_date, sell_date)))
            if lot[1] <= 0:
                lots.popleft()
        # 超出未平仓总量的卖出份额无可配对买入，直接忽略
    return holding_days


def summarize_stage(trades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """汇总归类结果：label / median_holding_days / closed_events / thresholds。"""
    days = _closed_holding_days(trades)
    if not days:
        return {
            "label": NO_TRADE_LABEL,
            "median_holding_days": None,
            "closed_events": 0,
            "thresholds": THRESHOLDS_TEXT,
        }
    middle = float(median(days))
    if middle <= SHORT_MAX_DAYS:
        label = "短线"
    elif middle <= MID_MAX_DAYS:
        label = "中线"
    else:
        label = "长线"
    return {
        "label": label,
        "median_holding_days": middle,
        "closed_events": len(days),
        "thresholds": THRESHOLDS_TEXT,
    }


def classify_stage(trades: Sequence[Mapping[str, Any]]) -> str:
    """返回 ``短线 | 中线 | 长线 | 无交易``。"""
    return str(summarize_stage(trades)["label"])
