"""bubble.engine 的单元测试：逐日撮合引擎（全程离线，合成前复权数据）。

固定信号接口：df 必须含 ``signal`` 列，1=买入意图、0=卖出意图；缺列/非法值
一律报错。StageConfig 的条件字段仅为声明式元数据，引擎不解析表达式。

Stage 4 收盘成交口径（用户 2026-12-21 21:25 决定）验收重点：
  - 结果/成交记录字段固定（BacktestResult 与 trade 的字段集合锁定）；
  - 唯一 timing 为 ``收盘``：signal==1 当日收盘价买、signal==0 当日收盘价卖；
    不再有 pending / 次日开盘分支；旧 timing 显式拒绝；
  - ``signal_depends_on_close`` 仍须显式 bool；True + 收盘合法，不再回退；
  - 盘中止盈 ``take_profit_price`` 仍按 high>=tp → max(open,tp) 成交；
    ``stop_loss_price`` 仅在加载时校验、不再产生任何盘中止损成交；
  - 涨停不买、跌停不卖（含首行前收缺失显式报错）、停牌不成交、失败不顺延；
  - 100 股整手、T+1（买入当日不可卖，次日可卖）；
  - 最大回撤 / 最终金额；
  - 成本钩子（Task 5 预留，本任务不内置成本，且不污染固定字段）。
"""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from bubble.engine import (
    LIMIT_THRESHOLDS,
    BacktestResult,
    run_backtest,
)
from bubble.stage import StageConfig


# ---------------------------------------------------------------- helpers


def _frame(
    closes,
    *,
    opens=None,
    volumes=None,
    signal=None,
    board=None,
    prev_close_qfq=None,
):
    """构造合成前复权日线；opens 默认等于 closes，signal 默认全 1。"""
    n = len(closes)
    opens = list(opens) if opens is not None else [float(c) for c in closes]
    volumes = [float(v) for v in volumes] if volumes is not None else [1.0] * n
    signal = [1] * n if signal is None else list(signal)
    df = pd.DataFrame({
        "date": pd.date_range("2024-01-01", periods=n, freq="B"),
        "open_qfq": [float(x) for x in opens],
        "high_qfq": [max(float(o), float(c)) for o, c in zip(opens, closes)],
        "low_qfq": [min(float(o), float(c)) for o, c in zip(opens, closes)],
        "close_qfq": [float(c) for c in closes],
        "volume": volumes,
        "signal": signal,
    })
    if board is not None:
        df["board"] = list(board)
    if prev_close_qfq is not None:
        df["prev_close_qfq"] = list(prev_close_qfq)
    return df


def _stage(entry_timing="收盘", exit_timing="收盘", **kw):
    """构造合法 StageConfig；条件字段是声明式元数据，不参与撮合。"""
    data = {
        "entry_timing": entry_timing,
        "exit_timing": exit_timing,
        "open_condition": "close_qfq > ma20_qfq",
        "buy_condition": "volume > ma5_volume",
        "stop_loss": 0.07,
        "close_condition": "close_qfq < ma10_qfq",
        "take_profit": 0.20,
    }
    data.update(kw)
    return StageConfig(**data)


def _run(df, stage=None, **kwargs):
    """默认显式声明 signal_depends_on_close=False 后调用 run_backtest。"""
    kwargs.setdefault("signal_depends_on_close", False)
    return run_backtest(df, stage if stage is not None else _stage(), **kwargs)


def _trades(result):
    """把成交流水转成易断言的元组列表。"""
    return [
        (t["date"], t["side"], t["price"], t["shares"]) for t in result.trades
    ]


# ------------------------------------------------ 固定字段契约 / 信号接口


def test_result_and_trade_fields_are_fixed():
    """BacktestResult 与单笔成交的字段集合恰好等于 brief 指定项。"""
    result = _run(_frame([10, 10], signal=[0, 1]))

    assert set(result.__dataclass_fields__) == {
        "daily_equity", "trades", "equity_curve", "max_drawdown", "final_amount",
    }
    assert result.trades
    assert all(
        set(t) == {"date", "side", "price", "shares"} for t in result.trades
    )


def test_missing_signal_column_raises():
    """缺 signal 列必须报错，不得静默零成交。"""
    df = _frame([10, 11], signal=[0, 1]).drop(columns=["signal"])

    with pytest.raises(ValueError, match="signal"):
        _run(df)


def test_invalid_signal_value_raises():
    """signal 只允许 0/1；非法值显式报错。"""
    df = _frame([10, 11], signal=[0, 2])

    with pytest.raises(ValueError, match=r"只允许 0/1"):
        _run(df)


def test_no_signal_events_produce_no_trade():
    """signal 全 0 且无持仓时零成交，资金保持不变。"""
    result = _run(_frame([10, 11, 12], signal=[0, 0, 0]))

    assert result.trades == []
    assert result.final_amount == pytest.approx(100000.0)
    assert result.max_drawdown == pytest.approx(0.0)


# ------------------------------------------- 收盘成交（唯一合法 timing）


def test_close_entry_executes_at_signal_day_close():
    """signal=1 在 T 日产生，按 T 日收盘价成交（不是 T+1 开盘价）。"""
    df = _frame(closes=[10, 10, 11], opens=[10, 10, 12], signal=[0, 1, 1])
    result = _run(df)

    assert _trades(result) == [(df["date"].iloc[1], "buy", 10.0, 10000)]
    # 若误用 T+1 开盘价 12 只会买 8300 股、终值也不同；按 T 收盘 10 成交。
    assert result.final_amount == pytest.approx(110000.0)


def test_close_exit_executes_at_signal_day_close():
    """signal=0 在 T 日产生，按 T 日收盘价卖出（T+1 已满足）。"""
    df = _frame(
        closes=[10, 10, 11, 11], opens=[10, 10, 10.5, 12],
        signal=[0, 1, 0, 0],
    )
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 11.0, 10000),
    ]
    assert result.final_amount == pytest.approx(110000.0)


def test_close_with_close_dependent_signal_is_legal():
    """signal_depends_on_close=True + 收盘 合法：依赖收盘价的信号也当日收盘成交。"""
    df = _frame(closes=[10, 10, 11], opens=[10, 10, 12], signal=[0, 1, 1])
    result = _run(df, signal_depends_on_close=True)

    assert _trades(result) == [(df["date"].iloc[1], "buy", 10.0, 10000)]
    assert result.final_amount == pytest.approx(110000.0)


def test_close_signal_depends_on_close_required():
    """默认 None 必须报错：不得默认 False，也不得从别处猜测。"""
    df = _frame(closes=[10, 10], opens=[10, 10], signal=[0, 1])

    with pytest.raises(ValueError, match="必须显式传入 signal_depends_on_close"):
        run_backtest(df, _stage())


def test_close_ignores_stage_attr_and_df_attrs_without_explicit_arg():
    """即使 stage 属性 / df.attrs 携带标志，不显式传参仍拒绝。"""
    df = _frame(closes=[10, 10], opens=[10, 10], signal=[0, 1])
    df.attrs["signal_depends_on_close"] = False
    stage = _stage()
    object.__setattr__(stage, "signal_depends_on_close", False)

    with pytest.raises(ValueError, match="必须显式传入 signal_depends_on_close"):
        run_backtest(df, stage)


def test_non_bool_signal_depends_on_close_raises():
    """显式标志非 bool 时拒绝。"""
    df = _frame(closes=[10, 10], opens=[10, 10], signal=[0, 1])

    for bad in ("yes", 1, 0):
        with pytest.raises(ValueError, match="signal_depends_on_close 必须是 bool"):
            run_backtest(df, _stage(), signal_depends_on_close=bad)


@pytest.mark.parametrize(
    ("entry", "exit_", "field"),
    [
        ("尾盘", "收盘", "entry_timing"),
        ("次日开盘", "收盘", "entry_timing"),
        ("收盘", "尾盘", "exit_timing"),
        ("收盘", "次日开盘", "exit_timing"),
    ],
)
def test_old_timings_are_rejected(entry, exit_, field):
    """旧 尾盘 / 次日开盘 语义已删除：引擎不得保留任何旧分支。"""
    stage = SimpleNamespace(entry_timing=entry, exit_timing=exit_)
    with pytest.raises(ValueError, match=field) as exc:
        run_backtest(
            _frame(closes=[10, 10], signal=[0, 1]),
            stage,
            signal_depends_on_close=True,
        )
    assert "收盘" in str(exc.value)


def test_missing_timing_attribute_is_rejected():
    """stage 缺少 timing 属性时显式报错，不静默按收盘处理。"""
    with pytest.raises(ValueError, match="entry_timing"):
        run_backtest(
            _frame(closes=[10, 10], signal=[0, 1]),
            SimpleNamespace(),
            signal_depends_on_close=True,
        )


# ----------------------------------------- 涨跌停 / 停牌过滤


def test_limit_up_close_does_not_buy():
    """T 日收盘涨停（>= 前收 * 1.097）：买单不成交。"""
    df = _frame(closes=[10, 11], opens=[10, 11], signal=[0, 1])
    result = _run(df)

    assert result.trades == []
    assert result.final_amount == pytest.approx(100000.0)


def test_limit_up_close_does_not_buy_on_later_day():
    """非首行同样按收盘价判定涨停：T 日收盘涨停不买入。"""
    df = _frame(closes=[10, 10, 11], opens=[10, 10, 11], signal=[0, 0, 1])
    result = _run(df)

    assert result.trades == []


def test_limit_down_close_does_not_sell():
    """卖出日收盘跌停（<= 前收 * 0.903）：卖单不成交，继续持仓。"""
    df = _frame(
        closes=[10, 10, 10, 9], opens=[10, 10, 10, 9], signal=[0, 1, 1, 0],
    )
    result = _run(df)

    trades = _trades(result)
    assert len(trades) == 1
    assert trades[0][1] == "buy"
    assert result.daily_equity["shares"].iloc[-1] == 10000


def test_blocked_close_sell_is_not_pending_and_retries_only_on_new_signal():
    """跌停阻断的收盘卖单不顺延；下一日仅在重新出现 signal==0 时再评估。"""
    df = _frame(
        closes=[10, 10, 9, 9.5, 9.5], opens=[10, 10, 9, 9.5, 9.5],
        signal=[0, 1, 0, 1, 0],
    )
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[4], "sell", 9.5, 10000),
    ]


def test_limit_up_blocked_buy_is_not_carried_to_next_day():
    """涨停阻断的买单不产生 pending：次日 signal==0 不会在开盘或收盘补买。"""
    df = _frame(closes=[10, 11, 10.5], opens=[10, 11, 10.5], signal=[0, 1, 0])
    result = _run(df)

    assert result.trades == []
    assert result.final_amount == pytest.approx(100000.0)


def test_first_row_close_buy_raises_when_prev_missing():
    """Critical：首行无前收价时收盘买入显式报错，不把涨停当普通价放行。"""
    df = _frame(closes=[11], opens=[11], signal=[1])

    with pytest.raises(ValueError, match="前收价"):
        _run(df)


def test_first_row_close_sell_without_holdings_does_not_raise():
    """首行 signal=0 且无持仓时不触发撮合，不因缺前收误报错。"""
    df = _frame(closes=[11], opens=[11], signal=[0])
    result = _run(df)

    assert result.trades == []


def test_upstream_prev_close_qfq_enables_first_row_close_buy():
    """上游提供 prev_close_qfq 时，首行收盘可按涨跌停规则撮合。"""
    df = _frame(closes=[10.5], opens=[10.5], signal=[1],
                prev_close_qfq=[10.0])
    result = _run(df)

    assert _trades(result) == [(df["date"].iloc[0], "buy", 10.5, 9500)]


def test_suspension_close_buy_does_not_trade():
    """成交日成交量为 0（停牌）：收盘买入不成交。"""
    df = _frame(closes=[10, 10, 10], opens=[10, 10, 10],
                volumes=[1, 0, 1], signal=[0, 1, 0])
    result = _run(df)

    assert result.trades == []


def test_suspension_close_sell_blocked_not_pending_and_retried_on_new_signal():
    """停牌阻断收盘卖出不顺延；后续重新出现 signal==0 时按当日收盘再评估。"""
    df = _frame(closes=[10, 10, 10, 10, 10], opens=[10, 10, 10, 10, 10],
                volumes=[1, 1, 0, 1, 1], signal=[0, 1, 0, 1, 0])
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[4], "sell", 10.0, 10000),
    ]


def test_reserved_limit_thresholds():
    """预留 9.7% 默认阈值与 ST(5%)、创业板/科创板(20%)。"""
    assert LIMIT_THRESHOLDS["main"] == pytest.approx(0.097)
    assert LIMIT_THRESHOLDS["ST"] == pytest.approx(0.05)
    assert LIMIT_THRESHOLDS["创业板"] == pytest.approx(0.20)
    assert LIMIT_THRESHOLDS["科创板"] == pytest.approx(0.20)


def test_board_column_selects_st_threshold():
    """board 列可切换阈值：ST 股票 +6% 收盘视为涨停，不买。"""
    df = _frame(closes=[10, 10.6], opens=[10, 10.6], signal=[0, 1],
                board=["main", "ST"])
    result = _run(df)

    assert result.trades == []


def test_limit_threshold_override():
    """limit_threshold 覆盖默认阈值：+10% 在 15% 阈值下可买入。"""
    df = _frame(closes=[10, 11], opens=[10, 11], signal=[0, 1])
    result = _run(df, limit_threshold=0.15)

    assert _trades(result) == [(df["date"].iloc[1], "buy", 11.0, 9000)]


def test_dirty_price_raises_instead_of_silent_nan():
    """脏价格显式报错，不静默转 NaN 跳过成交。"""
    df = _frame(closes=[10, 10], opens=[10, 10], signal=[0, 1])
    df["close_qfq"] = df["close_qfq"].astype(object)
    df.loc[1, "close_qfq"] = "oops"

    with pytest.raises((ValueError, TypeError)):
        _run(df)


# --------------------------------------------- 整手 / T+1


def test_buy_uses_100_share_lots():
    """买入股数为 100 的整数倍且不透支现金。"""
    df = _frame(closes=[11.11, 11.11], opens=[11.11, 11.11], signal=[0, 1])
    result = _run(df)

    shares = _trades(result)[0][3]
    assert shares % 100 == 0
    assert shares * 11.11 <= 100000.0
    assert (shares + 100) * 11.11 > 100000.0


def test_t_plus_1_blocks_same_day_take_profit_on_new_buy():
    """买入当日盘中触及止盈价也不可卖：T 日收盘买入的份额 T 日不可卖。"""
    df = _frame(closes=[10, 10, 10.2], opens=[10, 10, 10.0],
                signal=[0, 1, 1])
    df = _with_high_low(df, highs=[10, 10.8, 10.3], lows=[10, 10.0, 10.0])
    df["take_profit_price"] = [_NAN, 10.5, _NAN]
    df["stop_loss_price"] = [_NAN] * 3
    result = _run(df)

    assert _trades(result) == [(df["date"].iloc[1], "buy", 10.0, 10000)]
    assert result.daily_equity["shares"].iloc[-1] == 10000


def test_t_plus_1_allows_next_day_sell():
    """次日即可卖出（买入日 < 卖出日），按次日收盘价成交。"""
    df = _frame(closes=[10, 10, 10], opens=[10, 10, 10], signal=[0, 1, 0])
    result = _run(df)

    assert [t[1] for t in _trades(result)] == ["buy", "sell"]


def test_t_plus_1_allows_next_day_take_profit():
    """次日盘中触及止盈价可按止盈规则成交（T+1 已满足）。"""
    df = _frame(closes=[10, 10, 10.5], opens=[10, 10, 10.0],
                signal=[0, 1, 1])
    df = _with_high_low(df, highs=[10, 10, 10.8], lows=[10, 10, 10.0])
    df["take_profit_price"] = [_NAN, _NAN, 10.5]
    df["stop_loss_price"] = [_NAN] * 3
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 10.5, 10000),
    ]


# ----------------------------------------- 结果指标 / 钩子 / 边界


def test_equity_curve_drawdown_and_final_amount():
    """资金曲线按收盘价盯市；最大回撤与最终金额可手工核对。"""
    df = _frame(closes=[10, 10, 8, 12], opens=[10, 10, 8, 12],
                signal=[0, 1, 1, 1])
    result = _run(df)

    assert result.equity_curve.tolist() == pytest.approx(
        [100000, 100000, 80000, 120000]
    )
    assert list(result.equity_curve.index) == list(df["date"])
    assert result.max_drawdown == pytest.approx(0.20)
    assert result.final_amount == pytest.approx(120000.0)
    assert set(result.daily_equity.columns) >= {
        "date", "cash", "shares", "equity",
    }


def test_missing_qfq_columns_raise():
    """缺少前复权价格列时显式报错，不静默用原始价撮合。"""
    df = _frame([10, 11], signal=[0, 1]).drop(columns=["close_qfq"])

    with pytest.raises(ValueError, match="close_qfq"):
        _run(df)


def test_run_backtest_does_not_mutate_input():
    """撮合不修改调用方 DataFrame（不写入中间列）。"""
    df = _frame(closes=[10, 10], opens=[10, 10], signal=[0, 1])
    before = list(df.columns)

    _run(df)

    assert list(df.columns) == before
    assert "_prev_close_qfq" not in df.columns


def test_cost_hook_is_applied_without_builtin_costs():
    """成本钩子（Task 5 预留）：默认零成本，传入后按每笔成本扣减现金。"""
    df = _frame(closes=[10, 10], opens=[10, 10], signal=[0, 1])

    baseline = _run(df)
    assert baseline.final_amount == pytest.approx(100000.0)  # 本任务无内置成本

    with_cost = _run(df, cost_hook=lambda trade: 100.0)
    assert with_cost.final_amount == pytest.approx(99900.0)


def test_cost_hook_cannot_mutate_canonical_trade_dict():
    """cost_hook 收到副本：新增 cost 键不得污染 trades 的固定字段。"""
    df = _frame(closes=[10, 10], opens=[10, 10], signal=[0, 1])

    def greedy_hook(trade):
        trade["cost"] = 999.0        # 试图篡改
        trade["price"] = 0.01        # 试图篡改固定字段
        return 100.0

    result = _run(df, cost_hook=greedy_hook)

    assert all(
        set(t) == {"date", "side", "price", "shares"} for t in result.trades
    )
    assert result.trades[0]["price"] == pytest.approx(10.0)
    assert result.final_amount == pytest.approx(99900.0)


# --------------------------------- 盘中止盈 / stop_loss_price 弃用 / 防重入

_NAN = float("nan")


def _with_high_low(df, highs, lows):
    """覆盖合成日线的最高/最低价（默认 helper 仅由开盘/收盘推得）。"""
    out = df.copy()
    out["high_qfq"] = [float(x) for x in highs]
    out["low_qfq"] = [float(x) for x in lows]
    return out


def test_take_profit_intraday_fills_at_limit_price():
    """T+1 盘中触及止盈价：按止盈价成交（优先于收盘信号）。"""
    df = _frame(closes=[10, 10, 10.3], opens=[10, 10, 10.2],
                signal=[0, 1, 1])
    df = _with_high_low(df, highs=[10, 10, 10.8], lows=[10, 10, 10.0])
    df["take_profit_price"] = [_NAN, _NAN, 10.5]
    df["stop_loss_price"] = [_NAN, _NAN, _NAN]
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 10.5, 10000),
    ]
    assert result.final_amount == pytest.approx(105000.0)


def test_take_profit_gap_open_fills_at_open():
    """止盈跳空高开：按开盘价（高于止盈价）成交。"""
    df = _frame(closes=[10, 10, 10.8], opens=[10, 10, 10.8],
                signal=[0, 1, 1])
    df = _with_high_low(df, highs=[10, 10, 10.9], lows=[10, 10, 10.7])
    df["take_profit_price"] = [_NAN, _NAN, 10.5]
    df["stop_loss_price"] = [_NAN, _NAN, _NAN]
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 10.8, 10000),
    ]
    assert result.final_amount == pytest.approx(108000.0)


def test_take_profit_not_triggered_when_high_below():
    """最高价未达止盈价时不卖出。"""
    df = _frame(closes=[10, 10, 10.2], opens=[10, 10, 10.1],
                signal=[0, 1, 1])
    df = _with_high_low(df, highs=[10, 10, 10.4], lows=[10, 10, 10.0])
    df["take_profit_price"] = [_NAN, _NAN, 10.5]
    df["stop_loss_price"] = [_NAN, _NAN, _NAN]
    result = _run(df)

    assert [t[1] for t in _trades(result)] == ["buy"]
    assert result.daily_equity["shares"].iloc[-1] == 10000


def test_take_profit_intraday_precedes_close_signal_sell():
    """同日止盈触发与 signal==0 并存：先执行盘中止盈 max(open,tp)，不按收盘价再卖。"""
    df = _frame(closes=[10, 10, 10.2], opens=[10, 10, 10.0],
                signal=[0, 1, 0])
    df = _with_high_low(df, highs=[10, 10, 10.8], lows=[10, 10, 10.0])
    df["take_profit_price"] = [_NAN, _NAN, 10.5]
    df["stop_loss_price"] = [_NAN, _NAN, _NAN]
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 10.5, 10000),
    ]
    assert result.final_amount == pytest.approx(105000.0)


def test_stop_loss_price_no_longer_triggers_intraday_sell():
    """旧盘中止损价语义已删除：low<=stop_loss_price 不再产生任何卖出成交。"""
    df = _frame(closes=[10, 10, 9.6], opens=[10, 10, 10.0],
                signal=[0, 1, 1])
    df = _with_high_low(df, highs=[10, 10, 10.1], lows=[10, 10, 9.2])
    df["take_profit_price"] = [_NAN] * 3
    df["stop_loss_price"] = [_NAN, _NAN, 9.5]
    result = _run(df)

    assert _trades(result) == [(df["date"].iloc[1], "buy", 10.0, 10000)]
    assert result.daily_equity["shares"].iloc[-1] == 10000
    assert result.final_amount == pytest.approx(96000.0)


def test_close_signal_stop_loss_sells_at_close_not_at_stop_price():
    """止损由收盘 signal==0 承担：按 T 日收盘价卖出，而非旧止损价或开盘价。"""
    df = _frame(closes=[10, 10, 9.2], opens=[10, 10, 9.4],
                signal=[0, 1, 0])
    df = _with_high_low(df, highs=[10, 10, 9.5], lows=[10, 10, 9.1])
    df["take_profit_price"] = [_NAN] * 3
    df["stop_loss_price"] = [_NAN, _NAN, 9.5]
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 9.2, 10000),
    ]
    assert result.final_amount == pytest.approx(92000.0)


def test_take_profit_and_stop_loss_price_same_day_stop_price_ignored():
    """同日盘中触发止盈与旧止损价：止盈照常按 max(open,tp) 成交，止损价不参与。"""
    df = _frame(closes=[10, 10, 10.0], opens=[10, 10, 10.0],
                signal=[0, 1, 1])
    df = _with_high_low(df, highs=[10, 10, 10.8], lows=[10, 10, 9.2])
    df["take_profit_price"] = [_NAN, _NAN, 10.5]
    df["stop_loss_price"] = [_NAN, _NAN, 9.5]
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 10.5, 10000),
    ]
    assert result.final_amount == pytest.approx(105000.0)


def test_limit_down_blocks_take_profit_and_does_not_fall_back_to_stop_price():
    """止盈触发但成交价触及跌停：当日不卖，不回退到旧止损价；次日重评不保留委托。"""
    df = _frame(closes=[10, 10, 9.0, 9.4], opens=[10, 10, 9.0, 9.4],
                signal=[0, 1, 1, 0])
    df = _with_high_low(df, highs=[10, 10, 9.1, 9.5],
                        lows=[10, 10, 8.9, 9.3])
    df["take_profit_price"] = [_NAN, _NAN, 9.0, _NAN]
    df["stop_loss_price"] = [_NAN] * 4
    result = _run(df)

    # 第 2 行止盈触及跌停（9.0 <= 10*0.903）被拦；第 3 行 signal==0 按收盘 9.4 卖出。
    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[3], "sell", 9.4, 10000),
    ]
    assert result.final_amount == pytest.approx(94000.0)


def test_tp_price_nan_skips_trigger():
    """止盈价 NaN 行不触发；之后非 NaN 行可触发。"""
    df = _frame(closes=[10, 10, 10.2, 10.2], opens=[10, 10, 10.0, 10.1],
                signal=[0, 1, 1, 1])
    df = _with_high_low(df, highs=[10, 10, 10.6, 10.6],
                        lows=[10, 10, 10.0, 10.0])
    df["take_profit_price"] = [_NAN, _NAN, _NAN, 10.5]
    df["stop_loss_price"] = [_NAN, _NAN, _NAN, _NAN]
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[3], "sell", 10.5, 10000),
    ]


def test_non_positive_price_column_raises():
    """非 NaN 且 <= 0 的止盈/弃用止损价仍显式报错并点名列名。"""
    df = _frame(closes=[10, 10], opens=[10, 10], signal=[0, 1])
    df["take_profit_price"] = [10.5, 0.0]
    with pytest.raises(ValueError, match="take_profit_price"):
        _run(df)

    df2 = _frame(closes=[10, 10], opens=[10, 10], signal=[0, 1])
    df2["stop_loss_price"] = [9.5, -0.1]
    with pytest.raises(ValueError, match="stop_loss_price"):
        _run(df2)


def test_tp_latch_blocks_reentry_until_signal_resets():
    """止盈离场后 signal 连续 1 不得买；signal 变 0 后再变 1 才可买（且按当日收盘）。"""
    df = _frame(
        closes=[10, 10, 10.5, 10.5, 10.5, 10.5, 10.5],
        opens=[10, 10, 10.0, 10.5, 10.5, 10.5, 10.5],
        signal=[0, 1, 1, 1, 0, 1, 1],
    )
    df = _with_high_low(
        df,
        highs=[10, 10, 10.8, 10.5, 10.5, 10.5, 10.5],
        lows=[10, 10, 10.0, 10.5, 10.5, 10.5, 10.5],
    )
    df["take_profit_price"] = [_NAN, _NAN, 10.5, _NAN, _NAN, _NAN, _NAN]
    df["stop_loss_price"] = [_NAN] * 7
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 10.5, 10000),
        (df["date"].iloc[5], "buy", 10.5, 10000),
    ]


def test_tp_sell_same_day_signal_1_no_rebuy():
    """盘中止盈卖出当天 signal==1 也不得同日回买（收盘信号同样被 latch 冻结）。"""
    df = _frame(
        closes=[10, 10, 10.2, 10.2],
        opens=[10, 10, 10.0, 10.2],
        signal=[0, 1, 1, 1],
    )
    df = _with_high_low(df, highs=[10, 10, 10.8, 10.2],
                        lows=[10, 10, 10.0, 10.2])
    df["take_profit_price"] = [_NAN, _NAN, 10.5, _NAN]
    df["stop_loss_price"] = [_NAN] * 4
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 10.5, 10000),
    ]


def test_tp_latch_cleared_by_signal_0_allows_later_close_buy():
    """止盈离场后下一天 signal==0 解除 latch；其后 signal==1 按当日收盘价再买。"""
    df = _frame(
        closes=[10, 10, 10.5, 10.5, 10.5, 10.5],
        opens=[10, 10, 10.0, 10.5, 10.5, 10.5],
        signal=[0, 1, 1, 0, 1, 1],
    )
    df = _with_high_low(
        df,
        highs=[10, 10, 10.8, 10.5, 10.5, 10.5],
        lows=[10, 10, 10.0, 10.5, 10.5, 10.5],
    )
    df["take_profit_price"] = [_NAN, _NAN, 10.5, _NAN, _NAN, _NAN]
    df["stop_loss_price"] = [_NAN] * 6
    result = _run(df)

    assert _trades(result) == [
        (df["date"].iloc[1], "buy", 10.0, 10000),
        (df["date"].iloc[2], "sell", 10.5, 10000),
        (df["date"].iloc[4], "buy", 10.5, 10000),
    ]


def test_without_price_columns_no_extra_intraday_trades():
    """不含止盈价列时，即使高低价大幅波动也不产生盘中成交；仅添加止盈列后才启用。"""
    df = _frame(closes=[10, 10, 10], opens=[10, 10, 10],
                signal=[0, 1, 1])
    df = _with_high_low(df, highs=[10, 10, 10.8], lows=[10, 10, 9.2])
    baseline = _run(df)

    assert _trades(baseline) == [(df["date"].iloc[1], "buy", 10.0, 10000)]
    assert baseline.daily_equity["shares"].iloc[-1] == 10000
    assert baseline.final_amount == pytest.approx(100000.0)

    # 仅添加止盈列后才启用盘中离场，证明没有止盈列时无新增成交。
    with_tp = df.copy()
    with_tp["take_profit_price"] = [_NAN, _NAN, 10.5]
    assert [t["side"] for t in _run(with_tp).trades] == [
        "buy", "sell",
    ]
