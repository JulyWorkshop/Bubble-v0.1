"""Task 7 验收测试：短/中/长线归类（TDD RED -> GREEN）。

验收点：
1. 边界阈值：中位持仓 <=5 交易日 -> 短线；<=60 -> 中线；>60 -> 长线。
2. 无交易 / 只有未平仓买入 -> 无交易，median_holding_days=None。
3. FIFO 配对、每消耗一个 lot（含部分消耗）记录一次持仓交易日数，median 归类。
4. 多标的（含 code）按 code 各自 FIFO 配对，不串。
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest

from bubble.classify import (
    MID_MAX_DAYS,
    SHORT_MAX_DAYS,
    classify_stage,
    summarize_stage,
)


def _trade(
    date: str,
    side: str,
    shares: int = 100,
    *,
    price: float = 10.0,
    code: str | None = None,
) -> dict[str, Any]:
    trade: dict[str, Any] = {
        "date": pd.Timestamp(date),
        "side": side,
        "price": price,
        "shares": shares,
    }
    if code is not None:
        trade["code"] = code
    return trade


def _round_trip(buy: str, sell: str, shares: int = 100) -> list[dict[str, Any]]:
    return [_trade(buy, "buy", shares), _trade(sell, "sell", shares)]


def test_threshold_constants() -> None:
    assert SHORT_MAX_DAYS == 5
    assert MID_MAX_DAYS == 60


def test_busday_count_reference() -> None:
    """固定 busday_count 口径，避免日期手算误差影响分类测试。"""
    base = pd.Timestamp("2024-01-01").date()
    counts = {
        d: int(np.busday_count(base, pd.Timestamp(d).date()))
        for d in ("2024-01-08", "2024-01-09", "2024-03-25", "2024-03-26")
    }
    assert counts == {
        "2024-01-08": 5,
        "2024-01-09": 6,
        "2024-03-25": 60,
        "2024-03-26": 61,
    }


@pytest.mark.parametrize(
    ("sell", "expected"),
    [
        ("2024-01-08", "短线"),  # 5 个交易日：边界仍为短线
        ("2024-01-09", "中线"),  # 6 个交易日
        ("2024-03-25", "中线"),  # 60 个交易日：边界仍为中线
        ("2024-03-26", "长线"),  # 61 个交易日
    ],
)
def test_classify_boundaries(sell: str, expected: str) -> None:
    trades = _round_trip("2024-01-01", sell)
    assert classify_stage(trades) == expected


def test_classify_no_trades_and_unclosed() -> None:
    assert classify_stage([]) == "无交易"
    only_buy = [_trade("2024-01-01", "buy"), _trade("2024-01-08", "buy")]
    assert classify_stage(only_buy) == "无交易"
    # 只有卖出、没有可配对的买入也视为无完整平仓
    assert classify_stage([_trade("2024-01-08", "sell")]) == "无交易"

    summary = summarize_stage(only_buy)
    assert summary["label"] == "无交易"
    assert summary["median_holding_days"] is None
    assert summary["closed_events"] == 0
    assert summary["thresholds"] == "短线≤5 / 中线≤60 / 长线>60"


def test_fifo_pairing_and_median() -> None:
    # 4 个交易日（01-01 -> 01-05）与 10 个交易日（01-01 -> 01-15）-> 中位 7 -> 中线
    trades = _round_trip("2024-01-01", "2024-01-05") + _round_trip(
        "2024-01-01", "2024-01-15"
    )
    assert classify_stage(trades) == "中线"

    summary = summarize_stage(trades)
    assert summary == {
        "label": "中线",
        "median_holding_days": 7.0,
        "closed_events": 2,
        "thresholds": "短线≤5 / 中线≤60 / 长线>60",
    }


def test_partial_lot_consumption_records_each_lot() -> None:
    """买入 01-01 100 股 + 01-08 100 股，01-15 卖 200 股：两个 lot 各记一次。"""
    trades = [
        _trade("2024-01-01", "buy", 100),
        _trade("2024-01-08", "buy", 100),
        _trade("2024-01-15", "sell", 200),
    ]
    # 10 个交易日（01-01 -> 01-15）与 5 个交易日（01-08 -> 01-15）-> 中位 7.5
    summary = summarize_stage(trades)
    assert summary["closed_events"] == 2
    assert summary["median_holding_days"] == pytest.approx(7.5)
    assert summary["label"] == "中线"


def test_partial_sell_keeps_remaining_lot_fifo() -> None:
    """先买 01-01 200 股，01-08 卖 100 股（部分消耗），01-15 再卖 100 股。"""
    trades = [
        _trade("2024-01-01", "buy", 200),
        _trade("2024-01-08", "sell", 100),
        _trade("2024-01-15", "sell", 100),
    ]
    summary = summarize_stage(trades)
    # 同一 lot 被消耗两次：5 日与 10 日 -> 中位 7.5
    assert summary["closed_events"] == 2
    assert summary["median_holding_days"] == pytest.approx(7.5)


def test_portfolio_trades_grouped_by_code() -> None:
    """A/B 交错买卖：按 code 各自 FIFO 配对，不串。"""
    trades = [
        _trade("2024-01-01", "buy", 300, code="sh600000"),
        _trade("2024-01-08", "buy", 100, code="sz000001"),
        _trade("2024-01-15", "sell", 100, code="sz000001"),  # B: 5 日
        _trade("2024-01-16", "sell", 300, code="sh600000"),  # A: 11 日
    ]
    summary = summarize_stage(trades)
    assert summary["closed_events"] == 2
    assert summary["median_holding_days"] == pytest.approx(8.0)
    assert summary["label"] == "中线"
    # 若不按 code 分组：B 卖单先消耗 A 的 lot（10 日），A 卖单再消耗 A 剩余 + B
    # -> 3 次持仓事件，中位 10 日；以此对照确认按 code 分组生效。
    assert summary["closed_events"] != 3


def test_global_fifo_when_no_trade_has_code() -> None:
    """无任何 trade 含 code 时走全局 FIFO 配对。"""
    trades = [
        _trade("2024-01-01", "buy", 100),
        _trade("2024-01-15", "sell", 100),
    ]
    summary = summarize_stage(trades)
    assert summary["median_holding_days"] == pytest.approx(10.0)
    assert summary["label"] == "中线"
