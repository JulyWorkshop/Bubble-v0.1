"""bubble.portfolio 的单元测试：多标的组合回测（全程离线，合成日线）。

验收重点（task-6-brief）：
  - 权重校验与归一化（顺序保留、和为 1、非法输入 ValueError 点名 key）；
  - 首个交易日开盘按目标权重建仓，交易带 code，成本即时扣减；
  - 月末/周末/季末/每日再平衡：期间末收盘产生信号，下一交易日开盘执行；
  - rebalance=None 仅首次建仓；
  - 现金永不为负；成本与 trade_cost 逐笔求和一致；高费率下整手自动缩减；
  - 调仓执行日缺行的标的跳过交易并保持持仓，收盘价前向填充用于盯市；
  - max_drawdown 与 engine 相同峰值回撤算法；
  - 非法输入校验；不修改输入 data / weights。
"""

from __future__ import annotations

import pandas as pd
import pytest

from bubble.cost import CostParams, trade_cost
from bubble.engine import BacktestResult
from bubble.portfolio import normalize_weights, run_portfolio_backtest

ZERO_COST = CostParams(
    commission_rate=0.0,
    commission_min=0.0,
    stamp_duty_rate=0.0,
    transfer_fee_rate=0.0,
    slippage_rate=0.0,
)
HIGH_FEE = CostParams(
    commission_rate=0.05,
    commission_min=5.0,
    stamp_duty_rate=0.01,
    transfer_fee_rate=0.001,
    slippage_rate=0.02,
)


# ---------------------------------------------------------------- helpers


def _df(dates, opens, closes):
    """构造最小日线：date / open_qfq / close_qfq。"""
    return pd.DataFrame({
        "date": pd.to_datetime(dates),
        "open_qfq": [float(x) for x in opens],
        "close_qfq": [float(x) for x in closes],
    })


def _positions(trades, until=None):
    """由成交记录还原各标的累计持仓（不含现金）。"""
    pos: dict[str, int] = {}
    for t in trades:
        if until is not None and t["date"] > until:
            break
        sign = 1 if t["side"] == "buy" else -1
        pos[t["code"]] = pos.get(t["code"], 0) + sign * int(t["shares"])
    return pos


def _expected_cash(initial, trades, params=None):
    """按 trade_cost 逐笔重算现金余额（与实现无关的独立口径）。"""
    cash = float(initial)
    for t in trades:
        amount = float(t["shares"]) * float(t["price"])
        cost = trade_cost(t, params)["total"]
        if t["side"] == "buy":
            cash -= amount + cost
        else:
            cash += amount - cost
    return cash


# ---------------------------------------------------------------- weights


def test_normalize_weights():
    """按输入顺序归一化；已和为 1 保持不变；0 权重合法。"""
    out = normalize_weights({"A": 1, "B": 3})
    assert out == {"A": 0.25, "B": 0.75}
    assert list(out) == ["A", "B"]

    already = normalize_weights({"A": 0.2, "B": 0.3, "C": 0.5})
    assert already == {"A": 0.2, "B": 0.3, "C": 0.5}

    with_zero = normalize_weights({"A": 0.0, "B": 2})
    assert with_zero == {"A": 0.0, "B": 1.0}


def test_normalize_weights_invalid():
    """空 / 负 / NaN / 无穷 / 全 0 → ValueError，点名问题 key。"""
    with pytest.raises(ValueError):
        normalize_weights({})

    with pytest.raises(ValueError, match="A"):
        normalize_weights({"A": -0.1, "B": 1.1})

    with pytest.raises(ValueError, match="A"):
        normalize_weights({"A": float("nan"), "B": 1.0})

    with pytest.raises(ValueError, match="B"):
        normalize_weights({"A": 1.0, "B": float("inf")})

    with pytest.raises(ValueError):
        normalize_weights({"A": 0.0, "B": 0.0})


# ---------------------------------------------------------------- initial


def test_initial_build_at_first_open():
    """首日开盘按归一化目标权重整手建仓，成本即时从现金扣减。"""
    dates = ["2024-01-02", "2024-01-03", "2024-01-04"]
    data = {
        "A": _df(dates, [9.9, 9.9, 9.9], [9.9, 9.9, 9.9]),
        "B": _df(dates, [19.8, 19.8, 19.8], [19.8, 19.8, 19.8]),
    }
    weights = {"A": 0.6, "B": 0.4}

    res = run_portfolio_backtest(data, weights, initial_capital=100_000.0)

    assert isinstance(res, BacktestResult)
    assert list(res.daily_equity.columns) == [
        "date", "cash", "market_value", "equity",
    ]
    buys = res.trades
    assert len(buys) == 2
    assert [t["side"] for t in buys] == ["buy", "buy"]
    assert [t["code"] for t in buys] == ["A", "B"]
    assert [t["shares"] for t in buys] == [6000, 2000]
    assert [t["price"] for t in buys] == [pytest.approx(9.9), pytest.approx(19.8)]
    assert all(t["date"] == pd.Timestamp("2024-01-02") for t in buys)
    for t in buys:
        assert {"date", "side", "price", "shares", "code"} <= set(t)

    total_cost = sum(trade_cost(t)["total"] for t in buys)
    assert total_cost > 0.0
    first_cash = float(res.daily_equity["cash"].iloc[0])
    assert first_cash == pytest.approx(
        100_000.0 - (6000 * 9.9 + 2000 * 19.8) - total_cost
    )
    assert first_cash >= 0.0
    assert res.daily_equity["cash"].min() >= 0.0

    # 首日收盘：6000*9.9 + 2000*19.8 + cash
    assert float(res.daily_equity["market_value"].iloc[0]) == pytest.approx(
        6000 * 9.9 + 2000 * 19.8
    )
    assert res.final_amount == pytest.approx(float(res.equity_curve.iloc[-1]))
    assert res.final_amount == pytest.approx(
        float(res.daily_equity["equity"].iloc[-1])
    )
    assert len(res.equity_curve) == 3
    assert res.equity_curve.index.name == "date"
    assert list(res.daily_equity["date"]) == list(pd.to_datetime(dates))


def test_weights_normalized_in_backtest():
    """非 1 和为 1 的权重在回测内按归一化比例建仓。"""
    dates = ["2024-01-02", "2024-01-03"]
    data = {
        "A": _df(dates, [9.9, 9.9], [9.9, 9.9]),
        "B": _df(dates, [9.9, 9.9], [9.9, 9.9]),
    }
    res = run_portfolio_backtest(data, {"A": 2, "B": 6})
    assert [t["code"] for t in res.trades] == ["A", "B"]
    assert [t["shares"] for t in res.trades] == [2500, 7500]


def test_initial_build_scales_buys_to_keep_cash_non_negative():
    """目标金额恰好等于初始资金时，含成本买入按可用现金比例缩放整手。"""
    dates = ["2024-01-02", "2024-01-03"]
    data = {
        "A": _df(dates, [10.0, 10.0], [10.0, 10.0]),
        "B": _df(dates, [20.0, 20.0], [20.0, 20.0]),
    }
    res = run_portfolio_backtest(
        data, {"A": 0.6, "B": 0.4}, initial_capital=100_000.0
    )
    # need = 6000*10 + 2000*20 + cost > 100000 → 缩放为 5900 / 1900
    assert [t["code"] for t in res.trades] == ["A", "B"]
    assert [t["shares"] for t in res.trades] == [5900, 1900]
    assert all(t["shares"] % 100 == 0 for t in res.trades)
    assert float(res.daily_equity["cash"].min()) >= 0.0


# ---------------------------------------------------------------- schedule


def _month_end_data():
    """跨月日线：A 在月末前大涨，导致月初首个交易日需要卖出 A 买入 B。"""
    dates = ["2024-01-29", "2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"]
    a = _df(
        dates,
        [9.9, 14.0, 19.8, 20.0, 20.0],
        [9.9, 19.8, 19.8, 20.0, 20.0],
    )
    b = _df(
        dates,
        [9.9, 9.9, 9.9, 10.0, 10.0],
        [9.9, 9.9, 9.9, 10.0, 10.0],
    )
    return {"A": a, "B": b}, dates


def test_month_end_rebalance_executes_next_open():
    """1 月末为信号日，2 月首个交易日开盘执行；先卖后买；成交价为当日开盘价。"""
    data, dates = _month_end_data()
    res = run_portfolio_backtest(data, {"A": 0.5, "B": 0.5})

    feb1 = pd.Timestamp("2024-02-01")
    on_feb1 = [t for t in res.trades if t["date"] == feb1]
    assert [t["side"] for t in on_feb1] == ["sell", "buy"]
    assert [t["code"] for t in on_feb1] == ["A", "B"]
    assert on_feb1[0]["price"] == pytest.approx(20.0)  # 当日 open_qfq，非前收
    assert on_feb1[1]["price"] == pytest.approx(10.0)
    assert [t["shares"] for t in on_feb1] == [1300, 2500]

    # 除首日建仓与 2 月首个交易日外无其他成交
    other = [
        t for t in res.trades
        if t["date"] not in (pd.Timestamp(dates[0]), feb1)
    ]
    assert other == []
    assert len(res.trades) == 4

    # 调仓后持仓与权重接近 50/50（仅整手与成本误差）
    pos = _positions(res.trades, until=feb1)
    assert pos == {"A": 3700, "B": 7500}
    mv_a = pos["A"] * 20.0
    mv_b = pos["B"] * 10.0
    total = mv_a + mv_b
    assert mv_a / total == pytest.approx(0.5, abs=0.01)
    assert mv_b / total == pytest.approx(0.5, abs=0.01)
    assert float(res.daily_equity["cash"].iloc[-1]) >= 0.0


def test_rebalance_none_no_trades_after_initial():
    """rebalance=None 只在首日建仓，之后价格变化不再调仓。"""
    data, dates = _month_end_data()
    res = run_portfolio_backtest(data, {"A": 0.5, "B": 0.5}, rebalance=None)

    assert len(res.trades) == 2
    assert all(t["date"] == pd.Timestamp(dates[0]) for t in res.trades)
    assert [t["side"] for t in res.trades] == ["buy", "buy"]
    assert list(res.daily_equity["date"]) == list(pd.to_datetime(dates))
    # 持仓未动：首日买入 5000/5000，月末 A 大涨后权益随之上升
    assert _positions(res.trades) == {"A": 5000, "B": 5000}
    assert float(res.daily_equity["equity"].iloc[-1]) > 130_000.0


def test_weekly_and_daily_rebalance_schedules():
    """W=每周首交易日调仓；D=每个交易日检查（价格不变无成交且不报错）。"""
    # ---- W：1/5(周五, week1) 建仓；1/8(周一, week2)、1/15(周一, week3) 调仓
    w_dates = ["2024-01-05", "2024-01-08", "2024-01-09", "2024-01-12", "2024-01-15"]
    w_data = {
        "A": _df(
            w_dates,
            [9.9, 19.8, 19.8, 19.8, 9.9],
            [9.9, 19.8, 19.8, 19.8, 9.9],
        ),
        "B": _df(w_dates, [9.9] * 5, [9.9] * 5),
    }
    weekly = run_portfolio_backtest(w_data, {"A": 0.5, "B": 0.5}, rebalance="W")

    trade_dates = [t["date"] for t in weekly.trades]
    jan8 = pd.Timestamp("2024-01-08")
    jan15 = pd.Timestamp("2024-01-15")
    assert jan8 in trade_dates
    assert jan15 in trade_dates
    assert pd.Timestamp("2024-01-09") not in trade_dates
    assert pd.Timestamp("2024-01-12") not in trade_dates
    assert list(weekly.daily_equity["date"]) == list(pd.to_datetime(w_dates))

    on_jan8 = [t for t in weekly.trades if t["date"] == jan8]
    assert [t["side"] for t in on_jan8] == ["sell", "buy"]
    assert [t["code"] for t in on_jan8] == ["A", "B"]
    assert [t["price"] for t in on_jan8] == [
        pytest.approx(19.8), pytest.approx(9.9),
    ]
    on_jan15 = [t for t in weekly.trades if t["date"] == jan15]
    assert [t["side"] for t in on_jan15] == ["sell", "buy"]
    assert [t["code"] for t in on_jan15] == ["B", "A"]
    assert all(t["date"] == pd.Timestamp("2024-01-05")
               for t in weekly.trades if t["date"] not in (jan8, jan15))
    assert float(weekly.daily_equity["cash"].min()) >= 0.0

    # ---- D：价格不变时每日检查无额外成交、不报错、日期序列完整
    d_dates = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
    flat_data = {
        "A": _df(d_dates, [9.9] * 4, [9.9] * 4),
        "B": _df(d_dates, [9.9] * 4, [9.9] * 4),
    }
    daily_flat = run_portfolio_backtest(
        flat_data, {"A": 0.5, "B": 0.5}, rebalance="D"
    )
    assert len(daily_flat.trades) == 2
    assert all(t["date"] == pd.Timestamp("2024-01-02")
               for t in daily_flat.trades)
    assert list(daily_flat.daily_equity["date"]) == list(pd.to_datetime(d_dates))

    # ---- D：价格每日变化时，每个后续交易日均在前一日周期末后执行调仓
    move_data = {
        "A": _df(d_dates, [9.9, 19.8, 9.9, 19.8], [9.9, 19.8, 9.9, 19.8]),
        "B": _df(d_dates, [9.9] * 4, [9.9] * 4),
    }
    daily_move = run_portfolio_backtest(
        move_data, {"A": 0.5, "B": 0.5}, rebalance="D"
    )
    assert {t["date"] for t in daily_move.trades} == set(pd.to_datetime(d_dates))
    assert float(daily_move.daily_equity["cash"].min()) >= 0.0
    assert list(daily_move.daily_equity["date"]) == list(pd.to_datetime(d_dates))


def test_quarterly_rebalance_schedule():
    """Q：同季度内跨月不调仓；季末后下一交易日开盘调仓。"""
    dates = ["2024-01-31", "2024-02-01", "2024-03-29", "2024-04-01"]
    data = {
        "A": _df(dates, [9.9, 19.8, 19.8, 19.8], [9.9, 19.8, 19.8, 19.8]),
        "B": _df(dates, [9.9] * 4, [9.9] * 4),
    }
    res = run_portfolio_backtest(data, {"A": 0.5, "B": 0.5}, rebalance="Q")

    apr1 = pd.Timestamp("2024-04-01")
    trade_dates = [t["date"] for t in res.trades]
    assert pd.Timestamp("2024-02-01") not in trade_dates  # 同季度不调仓
    assert pd.Timestamp("2024-03-29") not in trade_dates
    assert apr1 in trade_dates
    assert all(t["date"] in (pd.Timestamp("2024-01-31"), apr1)
               for t in res.trades)
    on_apr1 = [t for t in res.trades if t["date"] == apr1]
    assert [t["side"] for t in on_apr1] == ["sell", "buy"]
    assert [t["code"] for t in on_apr1] == ["A", "B"]


# ---------------------------------------------------------------- costs


def test_cash_never_negative_and_costs_deducted():
    """现金全程非负；总成本与 trade_cost 逐笔求和一致；高费率自动缩减整手。"""
    # 多轮再平衡（涨跌交替，持续产生卖+买）
    w_dates = ["2024-01-05", "2024-01-08", "2024-01-09", "2024-01-12", "2024-01-15"]
    w_data = {
        "A": _df(
            w_dates,
            [9.9, 19.8, 9.9, 19.8, 9.9],
            [9.9, 19.8, 9.9, 19.8, 9.9],
        ),
        "B": _df(w_dates, [9.9] * 5, [9.9] * 5),
    }
    res = run_portfolio_backtest(
        w_data, {"A": 0.5, "B": 0.5}, rebalance="W"
    )
    assert len(res.trades) >= 6
    assert float(res.daily_equity["cash"].min()) >= 0.0
    assert float(res.daily_equity["equity"].min()) >= 0.0

    # 逐笔成本与手工独立口径一致；最终现金 = 初始资金 - 现金流
    per_trade_costs = [trade_cost(t)["total"] for t in res.trades]
    assert sum(per_trade_costs) > 0.0
    assert float(res.daily_equity["cash"].iloc[-1]) == pytest.approx(
        _expected_cash(100_000.0, res.trades)
    )
    assert float(res.daily_equity["cash"].iloc[-1]) == pytest.approx(
        100_000.0
        - sum(t["shares"] * t["price"] for t in res.trades if t["side"] == "buy")
        + sum(t["shares"] * t["price"] for t in res.trades if t["side"] == "sell")
        - sum(per_trade_costs)
    )

    # 高费率：买入整手自动缩减，现金仍非负
    dates = ["2024-01-02", "2024-01-03"]
    data = {
        "A": _df(dates, [10.0, 10.0], [10.0, 10.0]),
        "B": _df(dates, [20.0, 20.0], [20.0, 20.0]),
    }
    default_res = run_portfolio_backtest(
        data, {"A": 0.6, "B": 0.4}, initial_capital=100_000.0
    )
    high_res = run_portfolio_backtest(
        data,
        {"A": 0.6, "B": 0.4},
        initial_capital=100_000.0,
        cost_params=HIGH_FEE,
    )
    def_shares = [t["shares"] for t in default_res.trades]
    high_shares = [t["shares"] for t in high_res.trades]
    assert def_shares == [5900, 1900]
    assert high_shares == [5600, 1800]
    assert all(h < d for h, d in zip(high_shares, def_shares))
    assert all(s % 100 == 0 for s in high_shares)
    assert float(high_res.daily_equity["cash"].min()) >= 0.0

    high_costs = [trade_cost(t, HIGH_FEE)["total"] for t in high_res.trades]
    assert sum(high_costs) > sum(per_trade_costs)
    assert float(high_res.daily_equity["cash"].iloc[-1]) == pytest.approx(
        _expected_cash(100_000.0, high_res.trades, HIGH_FEE)
    )
    assert float(high_res.daily_equity["cash"].iloc[-1]) == pytest.approx(
        100_000.0
        - sum(t["shares"] * t["price"] for t in high_res.trades)
        - sum(high_costs)
    )

    # 字典形式 cost_params 与 CostParams 等价
    dict_res = run_portfolio_backtest(
        data,
        {"A": 0.6, "B": 0.4},
        initial_capital=100_000.0,
        cost_params={
            "commission_rate": HIGH_FEE.commission_rate,
            "commission_min": HIGH_FEE.commission_min,
            "stamp_duty_rate": HIGH_FEE.stamp_duty_rate,
            "transfer_fee_rate": HIGH_FEE.transfer_fee_rate,
            "slippage_rate": HIGH_FEE.slippage_rate,
        },
    )
    assert [t["shares"] for t in dict_res.trades] == high_shares


# ---------------------------------------------------------------- missing


def test_missing_symbol_row_skips_trade_and_holds():
    """调仓执行日 B 缺行：不对 B 下单、持仓不变；盯市用前收 ffill。"""
    dates_a = ["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-02"]
    dates_b = ["2024-01-30", "2024-01-31", "2024-02-02"]  # 2/1 缺行
    data = {
        "A": _df(
            dates_a,
            [9.9, 19.8, 20.0, 20.0],
            [9.9, 19.8, 20.0, 20.0],
        ),
        "B": _df(
            dates_b,
            [9.9, 9.9, 10.5],
            [9.9, 9.9, 10.5],
        ),
    }
    res = run_portfolio_backtest(data, {"A": 0.5, "B": 0.5})

    feb1 = pd.Timestamp("2024-02-01")
    # 日历取并集：1/30, 1/31, 2/1, 2/2
    assert list(res.daily_equity["date"]) == list(
        pd.to_datetime(dates_a)
    )

    on_feb1 = [t for t in res.trades if t["date"] == feb1]
    assert all(t["code"] != "B" for t in on_feb1)
    assert [t["code"] for t in on_feb1] == ["A"]
    assert [t["side"] for t in on_feb1] == ["sell"]
    assert [t["shares"] for t in on_feb1] == [1300]
    assert on_feb1[0]["price"] == pytest.approx(20.0)

    # B 持仓保持 5000 股不变（仅有首日买入，无卖出）
    pos = _positions(res.trades, until=feb1)
    assert pos == {"A": 3700, "B": 5000}

    # 2/1 盯市：A 3700*20.0；B 用 1/31 收盘 9.9 前向填充
    row_feb1 = res.daily_equity.loc[res.daily_equity["date"] == feb1].iloc[0]
    assert float(row_feb1["market_value"]) == pytest.approx(
        3700 * 20.0 + 5000 * 9.9
    )
    # 2/2 B 复牌且无调仓：B 5000 股按 10.5 盯市，证明持仓确实保留
    feb2 = pd.Timestamp("2024-02-02")
    row_feb2 = res.daily_equity.loc[res.daily_equity["date"] == feb2].iloc[0]
    assert float(row_feb2["market_value"]) == pytest.approx(
        3700 * 20.0 + 5000 * 10.5
    )
    assert all(t["date"] <= feb1 for t in res.trades)
    assert float(res.daily_equity["cash"].min()) >= 0.0


# ---------------------------------------------------------------- drawdown


def test_drawdown_manual():
    """先涨后跌：max_drawdown 与手算峰值回撤一致（零成本隔离价格因素）。"""
    dates = ["2024-01-02", "2024-01-03", "2024-01-04"]
    data = {
        "A": _df(dates, [10.0, 20.0, 10.0], [10.0, 20.0, 10.0]),
        "B": _df(dates, [10.0, 10.0, 10.0], [10.0, 10.0, 10.0]),
    }
    res = run_portfolio_backtest(
        data,
        {"A": 0.5, "B": 0.5},
        initial_capital=100_000.0,
        cost_params=ZERO_COST,
    )
    equities = [float(x) for x in res.daily_equity["equity"]]
    assert equities == pytest.approx([100_000.0, 150_000.0, 100_000.0])

    peak = 100_000.0
    expected = 0.0
    for value in equities:
        peak = max(peak, value)
        expected = max(expected, (peak - value) / peak)
    assert expected == pytest.approx(1.0 / 3.0)
    assert res.max_drawdown == pytest.approx(expected)
    assert res.max_drawdown == pytest.approx(1.0 / 3.0)
    assert res.final_amount == pytest.approx(100_000.0)


# ---------------------------------------------------------------- validation


def test_invalid_inputs_raise():
    """未知代码、非法权重、空 data、缺列、非法 rebalance、非正资金均报错。"""
    dates = ["2024-01-02", "2024-01-03"]
    good = {
        "A": _df(dates, [10.0, 10.0], [10.0, 10.0]),
        "B": _df(dates, [10.0, 10.0], [10.0, 10.0]),
    }

    # 未知代码，错误信息点名
    with pytest.raises(ValueError, match="ZZZ"):
        run_portfolio_backtest(good, {"A": 0.5, "ZZZ": 0.5})

    # 负权重，点名 key
    with pytest.raises(ValueError, match="A"):
        run_portfolio_backtest(good, {"A": -0.5, "B": 1.5})

    # NaN 权重
    with pytest.raises(ValueError, match="A"):
        run_portfolio_backtest(good, {"A": float("nan"), "B": 1.0})

    # 空 weights
    with pytest.raises(ValueError):
        run_portfolio_backtest(good, {})

    # 空 data
    with pytest.raises(ValueError):
        run_portfolio_backtest({}, {"A": 1.0})

    # 空 frame
    with pytest.raises(ValueError, match="A"):
        run_portfolio_backtest(
            {"A": pd.DataFrame(columns=["date", "open_qfq", "close_qfq"])},
            {"A": 1.0},
        )

    # 缺 close_qfq：点名代码与列
    no_close = {"A": pd.DataFrame({
        "date": pd.to_datetime(dates),
        "open_qfq": [10.0, 10.0],
    })}
    with pytest.raises(ValueError) as excinfo:
        run_portfolio_backtest(no_close, {"A": 1.0})
    msg = str(excinfo.value)
    assert "A" in msg and "close_qfq" in msg

    # 缺 open_qfq / date
    no_open = {"A": pd.DataFrame({
        "date": pd.to_datetime(dates),
        "close_qfq": [10.0, 10.0],
    })}
    with pytest.raises(ValueError) as excinfo:
        run_portfolio_backtest(no_open, {"A": 1.0})
    assert "A" in str(excinfo.value) and "open_qfq" in str(excinfo.value)

    # 非法 rebalance
    with pytest.raises(ValueError):
        run_portfolio_backtest(good, {"A": 1.0}, rebalance="X")

    with pytest.raises(ValueError):
        run_portfolio_backtest(good, {"A": 1.0}, rebalance="Y")

    # 非正 initial_capital
    for bad_capital in (0.0, -1000.0, float("nan")):
        with pytest.raises(ValueError):
            run_portfolio_backtest(good, {"A": 1.0}, initial_capital=bad_capital)


# ---------------------------------------------------------------- purity


def test_does_not_mutate_inputs():
    """不修改输入的 data / weights；乱序输入与额外列不影响结果。"""
    dates = ["2024-01-03", "2024-01-02", "2024-01-04"]  # 乱序
    a = _df(dates, [9.9, 10.5, 11.0], [9.9, 10.6, 11.1])
    a["volume"] = [1000, 2000, 3000]
    b = _df(["2024-01-02", "2024-01-03", "2024-01-04"], [19.8] * 3, [19.8] * 3)
    a_before = a.copy(deep=True)
    b_before = b.copy(deep=True)
    data = {"A": a, "B": b}
    weights = {"A": 2, "B": 3}
    weights_before = dict(weights)

    res = run_portfolio_backtest(data, weights, rebalance="D")

    pd.testing.assert_frame_equal(a, a_before)
    pd.testing.assert_frame_equal(b, b_before)
    assert weights == weights_before
    assert list(data) == ["A", "B"]
    assert list(res.daily_equity["date"]) == list(
        pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    )
    assert all(t["date"] >= pd.Timestamp("2024-01-02") for t in res.trades)


# ------------------------------------------------- 最终修复波


def test_non_weighted_code_dates_do_not_shift_rebalance():
    """非权重（data 多出/零权重）标的的独有日期不进日历，不跳过月末调仓。"""
    ab_dates = ["2024-01-29", "2024-01-30", "2024-01-31", "2024-02-05"]
    data = {
        "A": _df(ab_dates, [9.9, 14.0, 19.8, 20.0], [9.9, 19.8, 19.8, 20.0]),
        "B": _df(ab_dates, [9.9, 9.9, 9.9, 10.0], [9.9, 9.9, 9.9, 10.0]),
        # 非权重标的 C：独有日期 2024-02-01 若进日历，会把 1/31 的信号挪到
        # 2/1 执行（A/B 当日缺行无成交），随后 2/5 不再触发调仓。
        "C": _df(
            ["2024-01-29", "2024-01-30", "2024-01-31", "2024-02-01", "2024-02-05"],
            [5.0] * 5,
            [5.0] * 5,
        ),
    }
    feb5 = pd.Timestamp("2024-02-05")
    for weights in ({"A": 0.5, "B": 0.5}, {"A": 0.5, "B": 0.5, "C": 0.0}):
        res = run_portfolio_backtest(data, weights)
        assert list(res.daily_equity["date"]) == list(pd.to_datetime(ab_dates))
        on_feb5 = [t for t in res.trades if t["date"] == feb5]
        assert [t["side"] for t in on_feb5] == ["sell", "buy"]
        assert [t["code"] for t in on_feb5] == ["A", "B"]
        assert all(t["code"] != "C" for t in res.trades)
        assert all(
            t["date"] in (pd.Timestamp("2024-01-29"), feb5)
            for t in res.trades
        )
