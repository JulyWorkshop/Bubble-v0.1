"""bubble.cost 的单元测试：保守 A 股交易成本模型（全程离线，合成 trade）。

验收重点（task-5-brief）：
  - 佣金 3‰（万30）双向、最低 5 元生效；
  - 印花税 0.5‰ 卖出单边；
  - 过户费 0.01‰ 双向；
  - 滑点 0.1% 双向；
  - 同一笔交易的总成本高于太平洋证券费率（沪 0.09‰ / 深 0.10‰）下的成本；
    该"严格更高"仅在佣金进入比例计费区间后成立；触底 5 元时两者相等
    （监管最低收费造成，不算违反，见 test_pacific_floor_boundary）；
  - 不改动 canonical trade 固定字段 date/side/price/shares，不污染原列表；
  - 提供与 engine.cost_hook 契约兼容的回调（收到副本、返回 float）。
"""

from __future__ import annotations

import pandas as pd
import pytest

from bubble.cost import (
    DEFAULT_PARAMS,
    CostParams,
    apply_costs,
    commission_floor_turnover,
    make_cost_hook,
    trade_cost,
)
from bubble.engine import run_backtest
from bubble.stage import StageConfig


# ---------------------------------------------------------------- helpers


def _trade(side="buy", price=10.0, shares=1000, date="2024-01-02"):
    """构造 canonical trade 字典（固定字段集合锁定）。"""
    return {"date": date, "side": side, "price": price, "shares": shares}


def _pacific_params(rate):
    """太平洋证券费率：仅佣金不同，其余政策费率/滑点保持一致。"""
    return CostParams(commission_rate=rate, commission_min=5.0)


# ---------------------------------------------------------------- defaults


def test_default_params_match_brief():
    """默认值必须按 brief 锁定，不得调低。"""
    assert DEFAULT_PARAMS.commission_rate == 0.003
    assert DEFAULT_PARAMS.commission_min == 5.0
    assert DEFAULT_PARAMS.stamp_duty_rate == 0.0005
    assert DEFAULT_PARAMS.transfer_fee_rate == 0.00001
    assert DEFAULT_PARAMS.slippage_rate == 0.001


# ---------------------------------------------------------------- rates


def test_buy_breakdown_rates():
    """买入：佣金/过户费/滑点双向计入，印花税为 0。"""
    turnover = 10.0 * 10000  # 100000，佣金远超 5 元下限
    cost = trade_cost(_trade("buy", 10.0, 10000))
    assert cost["commission"] == pytest.approx(turnover * 0.003)
    assert cost["stamp_duty"] == pytest.approx(0.0)
    assert cost["transfer_fee"] == pytest.approx(turnover * 0.00001)
    assert cost["slippage"] == pytest.approx(turnover * 0.001)
    assert cost["total"] == pytest.approx(
        cost["commission"] + cost["stamp_duty"]
        + cost["transfer_fee"] + cost["slippage"]
    )


def test_sell_breakdown_rates():
    """卖出：印花税 0.5‰ 单边计入，其余双向费用同样计入。"""
    turnover = 10.0 * 10000
    cost = trade_cost(_trade("sell", 10.0, 10000))
    assert cost["commission"] == pytest.approx(turnover * 0.003)
    assert cost["stamp_duty"] == pytest.approx(turnover * 0.0005)
    assert cost["transfer_fee"] == pytest.approx(turnover * 0.00001)
    assert cost["slippage"] == pytest.approx(turnover * 0.001)
    assert cost["total"] == pytest.approx(
        cost["commission"] + cost["stamp_duty"]
        + cost["transfer_fee"] + cost["slippage"]
    )


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_commission_min_five_applies(side):
    """小额成交佣金不足 5 元按 5 元收取（双向）。"""
    cost = trade_cost(_trade(side, price=2.0, shares=100))  # turnover=200
    assert 200 * 0.003 < 5.0  # 前提：线性费率低于下限
    assert cost["commission"] == pytest.approx(5.0)


# ------------------------------------------------------- canonical fields


def test_apply_costs_preserves_fixed_fields_and_does_not_mutate():
    """输出保留固定字段并新增 cost 明细；原始 trades 不被改动。"""
    trades = [_trade("buy", 10.0, 10000), _trade("sell", 11.0, 10000)]
    originals = [dict(t) for t in trades]

    result = apply_costs(trades)

    assert trades == originals  # 原列表零变更
    assert result is not trades
    for src, out in zip(trades, result):
        assert set(src) == {"date", "side", "price", "shares"}
        assert out["date"] == src["date"]
        assert out["side"] == src["side"]
        assert out["price"] == src["price"]
        assert out["shares"] == src["shares"]
        assert set(out["cost"]) == {
            "commission", "stamp_duty", "transfer_fee", "slippage", "total"
        }


def test_apply_costs_empty():
    assert apply_costs([]) == []


def test_invalid_side_raises():
    with pytest.raises(ValueError):
        trade_cost(_trade("hold"))


def test_params_accepts_dict_override():
    """参数可配置：字典覆盖同样生效。"""
    cost = trade_cost(_trade("buy", 10.0, 10000), {"slippage_rate": 0.0})
    assert cost["slippage"] == pytest.approx(0.0)


# --------------------------------------------------- pacific comparison


@pytest.mark.parametrize("rate", [0.00009, 0.00010])  # 沪 0.09‰ / 深 0.10‰
def test_model_cost_strictly_higher_than_pacific(rate):
    """比例计费区间内，同一笔交易总成本严格高于太平洋费率下的成本。"""
    for side in ("buy", "sell"):
        trade = _trade(side, 10.0, 10000)  # turnover=100000，两档均按比例计费
        ours = trade_cost(trade)["total"]
        pacific = trade_cost(trade, _pacific_params(rate))["total"]
        assert ours > pacific, (side, rate, ours, pacific)


@pytest.mark.parametrize("rate", [0.00009, 0.00010])  # 沪 0.09‰ / 深 0.10‰
@pytest.mark.parametrize("side", ["buy", "sell"])
def test_pacific_floor_boundary(rate, side):
    """边界口径：触底 5 元时相等（监管最低收费），比例区间内严格更高。"""
    pacific = _pacific_params(rate)
    ours_floor = commission_floor_turnover()             # 5/0.003 ≈ 1666.67
    pacific_floor = commission_floor_turnover(pacific)   # 5/0.0001 = 50000；5/0.00009 ≈ 55555.56
    assert ours_floor < pacific_floor  # 区间顺序：先触底（本模型）→ 后触底（太平洋）

    # (1) 两档均触底 5 元：佣金相等、总成本相等，不算违反"更高"要求
    low = _trade(side, price=10.0, shares=100)  # turnover=1000 < ours_floor
    assert low["price"] * low["shares"] < ours_floor
    ours_low = trade_cost(low)["commission"]
    pac_low = trade_cost(low, pacific)["commission"]
    assert ours_low == pytest.approx(5.0)
    assert pac_low == pytest.approx(5.0)
    assert ours_low == pac_low
    assert trade_cost(low)["total"] == pytest.approx(
        trade_cost(low, pacific)["total"]
    )  # 其它费用一致，总成本亦相等

    # (2) 两档均进入比例计费区间：本模型佣金与总成本严格更高
    high = _trade(side, price=10.0, shares=10000)  # turnover=100000 > pacific_floor
    assert high["price"] * high["shares"] > pacific_floor
    ours_high = trade_cost(high)["commission"]
    pac_high = trade_cost(high, pacific)["commission"]
    assert ours_high > pac_high
    assert trade_cost(high)["total"] > trade_cost(high, pacific)["total"]


# --------------------------------------------------------- engine hook


def test_make_cost_hook_matches_breakdown_and_cannot_mutate():
    """hook 收到副本、返回 float；值等于明细 total；hook 不改动传入对象。"""
    trade = _trade("sell", 10.0, 10000)
    hook = make_cost_hook()
    copy = dict(trade)  # 引擎实际传入的是副本（engine: cost_hook(dict(trade))）

    assert hook(copy) == pytest.approx(trade_cost(trade)["total"])
    assert copy == trade  # hook 未改动传入的副本
    assert trade == _trade("sell", 10.0, 10000)  # 原 trade 未被改动


def test_hook_integrates_with_engine_end_to_end():
    """端到端：make_cost_hook 接入 run_backtest，现金按成本扣减，字段仍干净。"""
    n = 2
    df = pd.DataFrame({
        "date": pd.date_range("2024-01-01", periods=n, freq="B"),
        "open_qfq": [10.0] * n,
        "high_qfq": [10.0] * n,
        "low_qfq": [10.0] * n,
        "close_qfq": [10.0] * n,
        # Stage 4 收盘成交：首行无前收不买，T=1 的 signal==1 按当日收盘价 10.0 买入。
        "signal": [0, 1],
    })
    stage = StageConfig(
        entry_timing="收盘", exit_timing="收盘",
        open_condition="x", buy_condition="x", stop_loss=0.07,
        close_condition="x", take_profit=0.20,
    )

    result = run_backtest(
        df, stage, signal_depends_on_close=False, cost_hook=make_cost_hook()
    )
    expected_cost = trade_cost(_trade("buy", 10.0, 10000))["total"]
    assert result.final_amount == pytest.approx(100000.0 - expected_cost)
    assert all(set(t) == {"date", "side", "price", "shares"} for t in result.trades)
