"""bubble.risk_study 离线单测：合成指数/广度/510300 帧；不联网、不读写真实 data/。

覆盖：签名契约、状态/暴露/次开成交/整手/成本/停牌/涨跌停/T+1、episodes 与 fwd、whipsaw、
误触发/漏触发、分年/全期指标、insufficient/预热、clear_only、buy_hold、JSON 可序列化、
compare、CLI（``--source cache`` 用 tmp_path 缓存；``--source auto`` monkeypatch 取数）。
"""

from __future__ import annotations

import inspect
import json
import math
import statistics
from dataclasses import fields
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from bubble import risk_study
from bubble.cost import DEFAULT_PARAMS, trade_cost
from bubble.risk import RiskConfig, RiskThresholds, load_risk_config, risk_config_to_dict
from bubble.risk_study import (
    BUY_HOLD_DAILY_COLUMNS,
    DEFAULT_ETF_CACHE_DIR,
    DEFAULT_INDEX_CACHE_DIR,
    MISSED_DRAWDOWN_THRESHOLD,
    NO_STRESS_DRAWDOWN_THRESHOLD,
    OVERLAY_DAILY_COLUMNS,
    OVERLAY_MODES,
    STUDY_MODES,
    STUDY_YEARS,
    WHIPSAW_WINDOW_DAYS,
    RiskOverlayResult,
    compare_risk_study,
    format_summary,
    main,
    result_to_dict,
    run_buy_hold,
    run_risk_overlay,
)

PY = "C:\\Users\\July Workshop\\.workbuddy\\binaries\\python\\versions\\3.13.12\\python.exe"

# --------------------------------------------------------------------------- 合成数据 helpers


def only_ret1d_config(
    *,
    reduce_ret: float = -0.03,
    clear_ret: float = -0.05,
    reduce_fraction: float = 0.5,
    recovery_days: int = 2,
    ma_window: int = 2,
    warmup_days: int = 60,
) -> RiskConfig:
    """只让 ret_1d 可能触发的配置（其余 5 个条件用不可达阈值关闭），便于确定性构造状态。"""
    impossible = {
        "ret_5d_max": -1.0,
        "drawdown_60d_max": -1.0,
        "limit_down_count_min": 10**9,
        "limit_down_ratio_min": 1.0,
        "vol_20d_ann_min": 100.0,
    }
    return RiskConfig(
        reduce=RiskThresholds(ret_1d_max=reduce_ret, **impossible),
        clear=RiskThresholds(ret_1d_max=clear_ret, **impossible),
        ma_window=ma_window,
        warmup_days=warmup_days,
        recovery_days=recovery_days,
        reduce_fraction=reduce_fraction,
        index_code="sh000001",
    )


def _dates_for(n: int) -> pd.DatetimeIndex:
    return pd.bdate_range("2024-01-02", periods=n)


def make_etf(
    etf_closes: Any,
    *,
    etf_opens: Any = None,
    volumes: Any = None,
    tradestatus: Any = None,
    dates: Any = None,
) -> pd.DataFrame:
    closes = [float(value) for value in etf_closes]
    n = len(closes)
    ds = _dates_for(n) if dates is None else pd.DatetimeIndex(dates)
    assert len(ds) == n
    opens = list(closes) if etf_opens is None else [float(value) for value in etf_opens]
    prev = [closes[0]] + closes[:-1]
    volume_values = [1000.0] * n if volumes is None else [
        np.nan if value is None else float(value) for value in volumes
    ]
    status_values = [1] * n if tradestatus is None else [int(value) for value in tradestatus]
    return pd.DataFrame(
        {
            "date": ds,
            "open": opens,
            "high": [max(o, c) for o, c in zip(opens, closes)],
            "low": [min(o, c) for o, c in zip(opens, closes)],
            "close": closes,
            "prev_close": prev,
            "volume": volume_values,
            "tradestatus": status_values,
        }
    )


def build_frames(
    closes: Any,
    *,
    etf_closes: Any = None,
    etf_opens: Any = None,
    volumes: Any = None,
    tradestatus: Any = None,
    dates: Any = None,
    up_count: int = 500,
    limit_down_count: int = 0,
    total: int = 1000,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    close_values = [float(value) for value in closes]
    n = len(close_values)
    ds = _dates_for(n) if dates is None else pd.DatetimeIndex(dates)
    assert len(ds) == n
    index = pd.DataFrame({"date": ds, "market_close": close_values})
    breadth = pd.DataFrame(
        {
            "date": ds,
            "up_count": [up_count] * n,
            "limit_down_count": [limit_down_count] * n,
            "total": [total] * n,
        }
    )
    ec = [4.0] * n if etf_closes is None else list(etf_closes)
    etf = make_etf(ec, etf_opens=etf_opens, volumes=volumes, tradestatus=tradestatus, dates=ds)
    return index, breadth, etf


def _iso(value: Any) -> str:
    return pd.Timestamp(value).strftime("%Y-%m-%d")


def run_overlay(
    closes: Any,
    *,
    config: RiskConfig | None = None,
    start: int = 60,
    end: int | None = None,
    mode: str = "reduce_clear",
    capital: float = 100_000.0,
    **kwargs: Any,
) -> tuple[RiskOverlayResult, pd.DatetimeIndex]:
    index, breadth, etf = build_frames(closes, **kwargs)
    dates = pd.DatetimeIndex(index["date"])
    end_pos = len(closes) - 1 if end is None else end
    cfg = only_ret1d_config() if config is None else config
    result = run_risk_overlay(
        index,
        breadth,
        etf,
        cfg,
        start_date=dates[start],
        end_date=dates[end_pos],
        mode=mode,
        initial_capital=capital,
    )
    return result, dates


def run_bh(
    etf_closes: Any,
    *,
    etf_opens: Any = None,
    volumes: Any = None,
    tradestatus: Any = None,
    start: int = 0,
    end: int | None = None,
    capital: float = 100_000.0,
) -> tuple[RiskOverlayResult, pd.DatetimeIndex]:
    etf = make_etf(
        etf_closes,
        etf_opens=etf_opens,
        volumes=volumes,
        tradestatus=tradestatus,
    )
    dates = pd.DatetimeIndex(etf["date"])
    end_pos = len(etf_closes) - 1 if end is None else end
    result = run_buy_hold(
        etf, start_date=dates[start], end_date=dates[end_pos], initial_capital=capital
    )
    return result, dates


def _trade_rows(result: RiskOverlayResult) -> list[tuple[Any, ...]]:
    return [
        (t["date"], t["side"], t["reason"], t["status"], t["shares"], t["price"])
        for t in result.trades
    ]


# --------------------------------------------------------------------------- 场景定义


def scenario_a_closes(n: int = 140) -> list[float]:
    """normal → reduce(61) → normal(64) → reduce(67, 持续到结束)：whipsaw 与多次调仓。"""
    closes = [100.0] * 61
    closes += [96.0, 96.0, 97.0, 98.0, 98.5, 99.0, 95.04, 95.04]
    closes += [95.04] * (n - len(closes))
    return closes


def scenario_b_closes(n: int = 140) -> list[float]:
    """normal → reduce(61) → clear(62 升级) → normal(64)：升级与恢复买回。"""
    closes = [100.0] * 61 + [96.0, 90.24, 91.0, 92.0]
    closes += [92.0] * (n - len(closes))
    return closes


def scenario_c_closes(n: int = 140) -> list[float]:
    """normal → clear(61 直接清仓，随后持平不恢复)：用于停牌/跌停卖单失败重试。"""
    return [100.0] * 61 + [94.0] * (n - 61)


def scenario_e_closes(n: int = 140) -> list[float]:
    """normal → reduce(61) → normal(63)：恒价 4.00 下的精确成本/整手校验。"""
    closes = [100.0] * 61 + [96.0, 97.0, 98.0]
    closes += [98.0] * (n - len(closes))
    return closes


def scenario_g_closes(n: int = 200) -> list[float]:
    """两次 >=15% 下跌：第一次缓跌无触发（漏触发），第二次 -4.5% 触发 reduce（非漏触发）。"""
    closes = [100.0] * 60 + [100.0]
    for _ in range(25):
        closes.append(closes[-1] * 0.992)
    for _ in range(40):
        closes.append(closes[-1] * 1.008)
    closes.append(closes[-1] * 0.955)
    for _ in range(14):
        closes.append(closes[-1] * 0.985)
    while len(closes) < n:
        closes.append(closes[-1] * 1.01)
    return closes


def scenario_h_closes(n: int = 140) -> list[float]:
    """reduce(61) 后市场持续上涨：fwd20 为正（误触发）且前向无回撤（无实质压力）。"""
    closes = [100.0] * 61 + [96.0]
    for _ in range(24):
        closes.append(closes[-1] * 1.01)
    while len(closes) < n:
        closes.append(closes[-1])
    return closes


def whipsaw_escalation_closes(n: int = 140) -> list[float]:
    """reduce(61)→normal(64)→reduce(67, whipsaw)→clear(68 升级，不得再计 whipsaw)，随后 clear 到底。"""
    closes = [100.0] * 61 + [96.0, 96.0, 97.0, 98.0, 98.5, 99.0, 95.04, 90.0]
    closes += [90.0] * (n - len(closes))
    return closes


def clear_only_whipsaw_closes(n: int = 140) -> list[float]:
    """clear(61)→normal(64)→reduce(67)→clear(68)：clear_only 下 reduce 非可行动，clear@68 可计 whipsaw。"""
    closes = [100.0] * 61 + [94.0, 94.0, 95.0, 96.0, 96.5, 97.0, 93.12, 88.0]
    closes += [88.0] * (n - len(closes))
    return closes


def underwater_cycle_closes() -> list[float]:
    """长期水下周期内的两次局部下跌：ATH 周期只算 1 个 >=15% 回撤，局部摆动口径算 2 个。

    rows: 0..59 flat 100；60=100；61..77 -1%×17；78..93 +1%×16；94..113 -1%×20；114..121 +1%×8。
    全部日变动 ±1% → 只开 ret_1d 的配置下状态恒 normal、无 episode。
    """
    closes = [100.0] * 60 + [100.0]
    for _ in range(17):
        closes.append(closes[-1] * 0.99)
    for _ in range(16):
        closes.append(closes[-1] * 1.01)
    for _ in range(20):
        closes.append(closes[-1] * 0.99)
    for _ in range(8):
        closes.append(closes[-1] * 1.01)
    return closes


# --------------------------------------------------------------------------- 常量 / 签名契约


def test_study_years_constant_matches_design():
    assert STUDY_YEARS == (2015, 2016, 2018, 2022)
    assert isinstance(STUDY_YEARS, tuple)
    assert OVERLAY_MODES == ("reduce_clear", "clear_only")
    assert STUDY_MODES == ("buy_hold", "reduce_clear", "clear_only")
    assert WHIPSAW_WINDOW_DAYS == 60
    assert MISSED_DRAWDOWN_THRESHOLD == -0.15
    assert NO_STRESS_DRAWDOWN_THRESHOLD == -0.05


def test_defaults_for_cache_dirs():
    assert Path(DEFAULT_ETF_CACHE_DIR).name == "etf_bs"
    assert Path(DEFAULT_INDEX_CACHE_DIR).name == "cache"


def test_risk_overlay_result_is_dataclass_with_required_fields():
    names = [field.name for field in fields(RiskOverlayResult)]
    assert names == ["daily", "trades", "episodes", "metrics"]


def test_public_function_signatures_match_brief():
    overlay = inspect.signature(run_risk_overlay)
    assert list(overlay.parameters) == [
        "index",
        "breadth",
        "etf",
        "config",
        "start_date",
        "end_date",
        "mode",
        "initial_capital",
    ]
    for name in ("start_date", "end_date", "mode", "initial_capital"):
        assert overlay.parameters[name].kind is inspect.Parameter.KEYWORD_ONLY
    assert overlay.parameters["mode"].default == "reduce_clear"
    assert overlay.parameters["initial_capital"].default == 100000.0

    buy_hold = inspect.signature(run_buy_hold)
    assert list(buy_hold.parameters) == ["etf", "start_date", "end_date", "initial_capital"]
    for name in ("start_date", "end_date", "initial_capital"):
        assert buy_hold.parameters[name].kind is inspect.Parameter.KEYWORD_ONLY

    compare = inspect.signature(compare_risk_study)
    assert list(compare.parameters) == [
        "index",
        "breadth",
        "etf",
        "config",
        "start_date",
        "end_date",
        "modes",
        "initial_capital",
    ]
    assert compare.parameters["modes"].default == ("buy_hold", "reduce_clear", "clear_only")
    assert compare.parameters["modes"].kind is inspect.Parameter.KEYWORD_ONLY


# --------------------------------------------------------------------------- 场景 A：状态 / 时序 / 交易


def test_scenario_a_daily_columns_and_dtypes():
    result, dates = run_overlay(scenario_a_closes())
    daily = result.daily
    assert list(daily.columns) == list(OVERLAY_DAILY_COLUMNS)
    assert str(daily["date"].dtype) == "datetime64[ns]"
    assert daily.index.equals(pd.RangeIndex(len(daily)))
    assert list(daily["date"]) == list(dates[60:])
    for column in (
        "market_close",
        "etf_open",
        "etf_close",
        "etf_prev_close",
        "target_exposure",
        "actual_exposure",
        "cash",
        "equity",
        "nav",
        "daily_return",
        "drawdown",
    ):
        assert str(daily[column].dtype) == "float64", column
    for column in ("shares", "order_intended_shares", "order_shares"):
        assert str(daily[column].dtype) == "int64", column
    assert isinstance(daily["trigger_reasons"].iloc[0], tuple)
    assert list(daily["trigger_reasons"].iloc[1]) == ["ret_1d"]
    assert set(daily["risk_state"]) <= {"normal", "insufficient", "reduce", "clear"}
    assert set(daily["order_status"]) <= {"none", "filled", "expired"}


def test_scenario_a_state_and_exposure_timeline():
    result, dates = run_overlay(scenario_a_closes())
    daily = result.daily
    # 收盘状态：60 normal；61-63 reduce；64-66 normal；67..reduce；无 clear/insufficient
    expected_states = ["normal"] + ["reduce"] * 3 + ["normal"] * 3 + ["reduce"] * 73
    assert list(daily["risk_state"]) == expected_states
    assert "clear" not in set(daily["risk_state"])
    assert "insufficient" not in set(daily["risk_state"])
    # 暴露由前一收盘状态决定（首日取 start 前一日=row59 normal）
    for i in range(1, len(daily)):
        prev = daily["risk_state"].iloc[i - 1]
        expected = 0.5 if prev == "reduce" else 1.0
        assert daily["target_exposure"].iloc[i] == pytest.approx(expected)
        assert daily["exposure_state"].iloc[i] == prev
    assert daily["target_exposure"].iloc[0] == pytest.approx(1.0)
    assert daily["exposure_state"].iloc[0] == "normal"
    # 信号日当天（row61）仍是满仓；次一交易日（row62）才降到 50%
    assert daily["shares"].iloc[1] == 24900
    assert daily["target_exposure"].iloc[1] == pytest.approx(1.0)
    assert daily["target_exposure"].iloc[2] == pytest.approx(0.5)
    assert daily["order_status"].iloc[1] == "none"
    assert daily["order_status"].iloc[2] == "filled"


def test_scenario_a_trades_exact_sequence_and_amounts():
    result, dates = run_overlay(scenario_a_closes())
    rows = _trade_rows(result)
    assert rows == [
        (_iso(dates[60]), "buy", "initial_buy", "filled", 24900, 4.0),
        (_iso(dates[62]), "sell", "risk_reduce", "filled", 12500, 4.0),
        (_iso(dates[65]), "buy", "risk_recover", "filled", 12300, 4.0),
        (_iso(dates[68]), "sell", "risk_reduce", "filled", 12400, 4.0),
    ]
    trades = result.trades
    assert [t["signal_date"] for t in trades] == [
        None,
        _iso(dates[61]),
        _iso(dates[64]),
        _iso(dates[67]),
    ]
    # 初始买入：25000 目标股数受成本约束只买得起 24900（含成本后现金非负）
    assert trades[0]["target_shares"] == 25000
    assert trades[0]["intended_shares"] == 24900
    assert trades[0]["cash_after"] == pytest.approx(0.604, abs=1e-9)
    assert trades[0]["cost"] == pytest.approx(
        {
            "commission": 298.8,
            "stamp_duty": 0.0,
            "transfer_fee": 0.996,
            "slippage": 99.6,
            "total": 399.396,
        },
        abs=1e-9,
    )
    # 减仓：equity_open=99600.604 -> 目标 12400 股，卖 12500
    assert trades[1]["equity_open"] == pytest.approx(99600.604, abs=1e-9)
    assert trades[1]["target_shares"] == 12400
    assert trades[1]["cash_after"] == pytest.approx(49775.104, abs=1e-9)
    assert trades[1]["cost"]["stamp_duty"] == pytest.approx(25.0)
    assert trades[1]["cost"]["total"] == pytest.approx(225.5)
    # 恢复：目标 24800，但现金只够 12300 股（整手+成本约束）
    assert trades[2]["equity_open"] == pytest.approx(99375.104, abs=1e-9)
    assert trades[2]["target_shares"] == 24800
    assert trades[2]["cash_after"] == pytest.approx(377.812, abs=1e-9)
    assert trades[2]["cost"]["total"] == pytest.approx(197.292)
    # 再次减仓：目标 12300，卖 12400
    assert trades[3]["equity_open"] == pytest.approx(99177.812, abs=1e-9)
    assert trades[3]["target_shares"] == 12300
    assert trades[3]["cash_after"] == pytest.approx(49754.116, abs=1e-9)
    assert trades[3]["cost"]["total"] == pytest.approx(223.696)
    # 无 expired，全部 filled
    assert all(t["status"] == "filled" and t["block_reason"] is None for t in trades)
    daily = result.daily
    assert daily["shares"].iloc[-1] == 12300
    assert daily["cash"].iloc[-1] == pytest.approx(49754.116, abs=1e-9)
    assert daily["equity"].iloc[-1] == pytest.approx(98954.116, abs=1e-9)
    assert daily["nav"].iloc[-1] == pytest.approx(0.98954116, abs=1e-12)


def test_scenario_a_every_filled_cost_matches_default_params():
    result, _ = run_overlay(scenario_a_closes())
    for trade in result.trades:
        if trade["status"] != "filled":
            continue
        expected = trade_cost(
            {"side": trade["side"], "price": trade["price"], "shares": trade["shares"]},
            DEFAULT_PARAMS,
        )
        assert trade["cost"] == pytest.approx(expected, abs=1e-9)
        assert trade["cost_total"] == pytest.approx(expected["total"], abs=1e-9)
        assert trade["turnover"] == pytest.approx(trade["shares"] * trade["price"])
    assert result.metrics["full"]["total_cost"] == pytest.approx(
        sum(t["cost_total"] for t in result.trades)
    )


def test_scenario_a_equity_identities_and_drawdown_recurrence():
    result, _ = run_overlay(scenario_a_closes())
    daily = result.daily
    peak = 1.0
    prev_equity = 100000.0
    for row in daily.itertuples(index=False):
        assert row.equity == pytest.approx(row.cash + row.shares * row.etf_close, abs=1e-6)
        assert row.nav == pytest.approx(row.equity / 100000.0)
        assert row.daily_return == pytest.approx(row.equity / prev_equity - 1.0)
        peak = max(peak, row.nav)
        assert row.drawdown == pytest.approx(row.nav / peak - 1.0)
        assert row.actual_exposure == pytest.approx(row.shares * row.etf_close / row.equity)
        assert 0.0 <= row.actual_exposure <= 1.0 + 1e-12
        assert row.cash >= -1e-9
        prev_equity = row.equity


def test_scenario_a_episode_structure_and_whipsaw():
    result, dates = run_overlay(scenario_a_closes())
    eps = result.episodes
    assert len(eps) == 2
    ep1, ep2 = eps
    assert ep1["episode_id"] == 1 and ep1["level"] == "reduce"
    assert ep1["entry_date"] == _iso(dates[61])
    assert ep1["last_date"] == _iso(dates[63])
    assert ep1["exit_date"] == _iso(dates[64])
    assert ep1["exit_reason"] == "recovered"
    assert ep1["duration_days"] == 3
    assert ep1["prev_state"] == "normal"
    assert ep1["continuing_from_prior_data"] is False
    assert ep1["entry_raw_level"] == "reduce"
    assert ep1["trigger_reasons"] == ["ret_1d"]
    assert ep1["is_whipsaw"] is False
    assert ep1["whipsaw_after_episode_id"] is None
    assert ep1["trading_days_since_recovery"] is None

    assert ep2["episode_id"] == 2 and ep2["level"] == "reduce"
    assert ep2["entry_date"] == _iso(dates[67])
    assert ep2["last_date"] == _iso(dates[-1])
    assert ep2["exit_date"] is None
    assert ep2["exit_reason"] == "end_of_data"
    assert ep2["duration_days"] == 73
    assert ep2["prev_state"] == "normal"
    assert ep2["trigger_reasons"] == ["ret_1d"]
    assert ep2["is_whipsaw"] is True
    assert ep2["whipsaw_after_episode_id"] == 1
    assert ep2["trading_days_since_recovery"] == 3

    indicators = ep1["entry_indicators"]
    assert indicators["market_close"] == pytest.approx(96.0)
    assert indicators["ret_1d"] == pytest.approx(-0.04)
    assert indicators["limit_down_count"] == 0
    assert indicators["up_ratio"] == pytest.approx(0.5)


def test_scenario_a_forward_returns_false_effective_no_stress():
    closes = scenario_a_closes()
    result, dates = run_overlay(closes)
    ep1, ep2 = result.episodes
    assert ep1["fwd_5d_index"] == pytest.approx(99.0 / 96.0 - 1.0)
    assert ep1["fwd_20d_index"] == pytest.approx(95.04 / 96.0 - 1.0)
    assert ep1["fwd_60d_index"] == pytest.approx(95.04 / 96.0 - 1.0)
    # ETF 恒价 4.0 → ETF 前向收益/回撤均为 0
    for key in ("fwd_5d_etf", "fwd_20d_etf", "fwd_60d_etf"):
        assert ep1[key] == pytest.approx(0.0)
        assert ep2[key] == pytest.approx(0.0)
    assert ep1["fwd_20d_max_drawdown_index"] == pytest.approx((95.04 - 99.0) / 99.0)
    assert ep1["fwd_60d_max_drawdown_index"] == pytest.approx((95.04 - 99.0) / 99.0)
    assert ep1["fwd_20d_max_drawdown_etf"] == pytest.approx(0.0)
    assert ep1["false_trigger_20d"] is False
    assert ep1["effective_trigger_20d"] is True
    assert ep1["no_stress_20d"] is True

    assert ep2["fwd_5d_index"] == pytest.approx(0.0)
    assert ep2["fwd_20d_index"] == pytest.approx(0.0)
    assert ep2["fwd_60d_index"] == pytest.approx(0.0)
    assert ep2["false_trigger_20d"] is False  # 恰好 0 不算“更高”
    assert ep2["effective_trigger_20d"] is False  # 恰好 0 不算“为负”
    assert ep2["no_stress_20d"] is True
    # 前向评估用 entry 之后的数据（若截断到 entry 之后不足则 None，见短样本测试）
    assert ep1["entry_date"] == _iso(dates[61])


def test_scenario_a_counts_and_full_metrics():
    result, dates = run_overlay(scenario_a_closes())
    metrics = result.metrics
    assert metrics["mode"] == "reduce_clear"
    assert metrics["years"] == [2024]
    assert metrics["study_years"] == []
    assert metrics["warmup_rows"] == 60
    assert metrics["initial_capital"] == 100000.0
    assert metrics["start_date"] == _iso(dates[60])
    assert metrics["end_date"] == _iso(dates[-1])
    full = metrics["full"]
    counts = full["counts"]
    assert full["trading_days"] == 80
    assert full["start_nav"] == 1.0
    assert full["end_nav"] == pytest.approx(0.98954116)
    assert full["end_equity"] == pytest.approx(98954.116)
    assert full["total_return"] == pytest.approx(0.98954116 - 1.0)
    assert full["max_drawdown"] <= 0.0
    assert full["max_drawdown"] == pytest.approx(min(daily_dd for daily_dd in result.daily["drawdown"]))
    assert full["total_cost"] == pytest.approx(1045.884)
    assert full["cost_breakdown"]["total"] == pytest.approx(1045.884)
    assert full["cost_breakdown"]["stamp_duty"] == pytest.approx(25.0 + 24.8)
    assert full["cost_breakdown"]["commission"] == pytest.approx(298.8 + 150.0 + 147.6 + 148.8)
    assert full["avg_exposure"] == pytest.approx(
        float(result.daily["actual_exposure"].mean())
    )
    # 状态天数
    assert counts["normal_days"] == 4
    assert counts["reduce_days"] == 76
    assert counts["clear_days"] == 0
    assert counts["insufficient_days"] == 0
    # 实际暴露日（由前一收盘状态决定）
    assert counts["exposure_days"] == {"full": 5, "reduce": 75, "clear": 0}
    assert counts["exposure_reduce_days"] == 75
    assert counts["exposure_clear_days"] == 0
    assert counts["defensive_days"] == 75
    # 触发/episode/forward 统计
    assert counts["episodes"] == 2
    assert counts["triggers"] == {"reduce": 2, "clear": 0, "total": 2}
    assert counts["trigger_reasons"]["reduce"]["ret_1d"] == 2
    assert counts["trigger_reasons"]["clear"]["ret_1d"] == 0
    assert sum(counts["trigger_reasons"]["reduce"].values()) == 2
    assert counts["episode_entries"] == [
        {"episode_id": 1, "date": _iso(dates[61]), "level": "reduce",
         "trigger_reasons": ["ret_1d"], "continuing_from_prior_data": False},
        {"episode_id": 2, "date": _iso(dates[67]), "level": "reduce",
         "trigger_reasons": ["ret_1d"], "continuing_from_prior_data": False},
    ]
    assert counts["recovery_dates"] == [_iso(dates[64])]
    assert counts["whipsaw_count"] == 1
    assert counts["whipsaw_episode_ids"] == [2]
    assert counts["episodes_with_fwd20"] == 2
    assert counts["false_trigger_20d_count"] == 0
    assert counts["false_trigger_20d_rate"] == pytest.approx(0.0)
    assert counts["no_stress_20d_count"] == 2
    assert counts["no_stress_20d_rate"] == pytest.approx(1.0)
    assert counts["effective_trigger_20d_count"] == 1
    assert counts["effective_trigger_20d_rate"] == pytest.approx(0.5)
    assert counts["effective_trigger_episode_ids"] == [1]
    # 交易与回撤
    assert counts["trades_filled"] == 4
    assert counts["trades_expired"] == 0
    assert counts["buys"] == 2 and counts["sells"] == 2
    assert counts["buy_amount"] == pytest.approx(24900 * 4.0 + 12300 * 4.0)
    assert counts["sell_amount"] == pytest.approx(12500 * 4.0 + 12400 * 4.0)
    assert counts["major_drawdown_episodes"] == 0
    assert counts["missed_drawdown_count"] == 0
    assert counts["missed_drawdowns"] == []
    # 顶层 counts 与 full.counts 相同；by_year["2024"] 与 full 相同
    assert metrics["counts"] == counts
    assert metrics["by_year"]["2024"] == full
    assert "notes" in metrics and any("insufficient" in note for note in metrics["notes"])


def test_scenario_a_annualized_volatility_calmar_formulas():
    result, _ = run_overlay(scenario_a_closes())
    full = result.metrics["full"]
    navs = [1.0] + [float(value) for value in result.daily["nav"].tolist()]
    returns = [navs[i] / navs[i - 1] - 1.0 for i in range(1, len(navs))]
    expected_vol = statistics.stdev(returns) * math.sqrt(252.0)
    assert full["volatility"] == pytest.approx(expected_vol)
    assert full["annualized_return"] == pytest.approx(
        (full["end_nav"] / full["start_nav"]) ** (252.0 / full["trading_days"]) - 1.0
    )
    if full["max_drawdown"] < 0:
        assert full["calmar"] == pytest.approx(
            full["annualized_return"] / abs(full["max_drawdown"])
        )


def test_scenario_a_no_future_rows_do_not_change_earlier_decisions():
    closes = scenario_a_closes()
    base, dates = run_overlay(closes)
    # 从 row70 起把指数改成另一组极端行情、ETF 价格也改掉；仅日期 <= row69 的内容应一致
    future = list(closes)
    for i in range(70, len(future)):
        future[i] = 60.0 if (i % 3 == 0) else 130.0
    variant, _ = run_overlay(
        future, etf_closes=[4.0] * 70 + [9.0] * 70, etf_opens=[4.0] * 70 + [9.0] * 70
    )
    cutoff = dates[69]
    base_daily = base.daily.loc[base.daily["date"] <= cutoff].reset_index(drop=True)
    variant_daily = variant.daily.loc[variant.daily["date"] <= cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(base_daily, variant_daily)
    base_trades = [trade for trade in base.trades if trade["date"] <= _iso(cutoff)]
    variant_trades = [trade for trade in variant.trades if trade["date"] <= _iso(cutoff)]
    assert base_trades == variant_trades
    # 截断数据（end=row69）与全量在 <= row69 的日度/交易也一致
    truncated, _ = run_overlay(closes, start=60, end=69)
    pd.testing.assert_frame_equal(
        truncated.daily.reset_index(drop=True),
        base_daily,
    )
    assert truncated.trades == base_trades


def test_execution_uses_next_open_price_not_signal_close():
    opens = [4.0] * 140
    opens[62] = 4.20
    opens[65] = 3.80
    opens[68] = 4.10
    result, dates = run_overlay(scenario_a_closes(), etf_opens=opens)
    rows = _trade_rows(result)
    assert [row[5] for row in rows] == [4.0, 4.20, 3.80, 4.10]
    assert [row[0] for row in rows] == [
        _iso(dates[60]),
        _iso(dates[62]),
        _iso(dates[65]),
        _iso(dates[68]),
    ]
    # 信号日（row61）当天仍满仓；row62 开盘成交后才按 4.20 重算目标
    daily = result.daily
    assert daily["shares"].iloc[1] == 24900
    assert daily["order_status"].iloc[1] == "none"
    assert daily["order_status"].iloc[2] == "filled"
    assert daily["etf_open"].iloc[2] == pytest.approx(4.20)
    # 成交价 = 当日开盘价（不是 close）
    assert result.trades[1]["price"] == pytest.approx(daily["etf_open"].iloc[2])
    assert result.trades[1]["equity_open"] == pytest.approx(
        daily["cash"].iloc[1] + daily["shares"].iloc[1] * 4.20
    )


# --------------------------------------------------------------------------- 场景 B：升级 / 恢复 / 原因


def test_scenario_b_escalation_trades_and_episodes():
    result, dates = run_overlay(scenario_b_closes())
    rows = _trade_rows(result)
    assert rows == [
        (_iso(dates[60]), "buy", "initial_buy", "filled", 24900, 4.0),
        (_iso(dates[62]), "sell", "risk_reduce", "filled", 12500, 4.0),
        (_iso(dates[63]), "sell", "risk_clear", "filled", 12400, 4.0),
        (_iso(dates[65]), "buy", "risk_recover", "filled", 24600, 4.0),
    ]
    assert [t["signal_date"] for t in result.trades] == [
        None,
        _iso(dates[61]),
        _iso(dates[62]),
        _iso(dates[64]),
    ]
    assert result.trades[2]["cash_after"] == pytest.approx(99151.408, abs=1e-9)
    assert result.trades[3]["cash_after"] == pytest.approx(356.824, abs=1e-9)
    assert result.trades[2]["cost"]["stamp_duty"] == pytest.approx(24.8)
    assert result.trades[3]["target_shares"] == 24700  # 现金只够 24600 股
    daily = result.daily
    # 收盘状态：60 normal；61 reduce；62-63 clear；64... normal
    assert list(daily["risk_state"]) == (
        ["normal", "reduce", "clear", "clear"] + ["normal"] * 76
    )
    # 暴露：61=1.0；62=0.5；63=0.0；64=0.0；65=1.0；其余 1.0
    assert list(daily["target_exposure"].iloc[:6]) == pytest.approx(
        [1.0, 1.0, 0.5, 0.0, 0.0, 1.0]
    )
    assert list(daily["exposure_state"].iloc[:6]) == [
        "normal",
        "normal",
        "reduce",
        "clear",
        "clear",
        "normal",
    ]
    assert daily["shares"].iloc[2] == 12400
    assert daily["shares"].iloc[3] == 0
    assert daily["shares"].iloc[5] == 24600
    assert daily["equity"].iloc[-1] == pytest.approx(98756.824, abs=1e-9)
    assert daily["equity"].iloc[-1] == pytest.approx(100000.0 - 1243.176, abs=1e-9)

    eps = result.episodes
    assert len(eps) == 2
    reduce_ep, clear_ep = eps
    assert reduce_ep["level"] == "reduce"
    assert reduce_ep["entry_date"] == _iso(dates[61])
    assert reduce_ep["last_date"] == _iso(dates[61])
    assert reduce_ep["duration_days"] == 1
    assert reduce_ep["exit_date"] == _iso(dates[62])
    assert reduce_ep["exit_reason"] == "escalated_to_clear"
    assert reduce_ep["prev_state"] == "normal"
    assert clear_ep["level"] == "clear"
    assert clear_ep["entry_date"] == _iso(dates[62])
    assert clear_ep["last_date"] == _iso(dates[63])
    assert clear_ep["duration_days"] == 2
    assert clear_ep["exit_date"] == _iso(dates[64])
    assert clear_ep["exit_reason"] == "recovered"
    assert clear_ep["prev_state"] == "reduce"
    assert clear_ep["trigger_reasons"] == ["ret_1d"]
    assert clear_ep["is_whipsaw"] is False  # 升级不是 whipsaw
    assert result.metrics["counts"]["whipsaw_count"] == 0


def test_scenario_b_forward_flags_and_counts():
    result, dates = run_overlay(scenario_b_closes())
    reduce_ep, clear_ep = result.episodes
    # reduce@61：fwd20 = 92/96-1 = -4.17%；fwd20 路径先跌到 90.24 → 前向回撤 -6%
    assert reduce_ep["fwd_20d_index"] == pytest.approx(92.0 / 96.0 - 1.0)
    assert reduce_ep["fwd_20d_max_drawdown_index"] == pytest.approx(-0.06)
    assert reduce_ep["false_trigger_20d"] is False
    assert reduce_ep["effective_trigger_20d"] is True
    # clear@62：fwd20 = 92/90.24-1 ≈ +1.95%（20 日后指数更高 → 误触发）；ETF 恒价 → 无实质压力
    assert clear_ep["fwd_5d_index"] == pytest.approx(92.0 / 90.24 - 1.0)
    assert clear_ep["fwd_20d_index"] == pytest.approx(92.0 / 90.24 - 1.0)
    assert clear_ep["fwd_60d_index"] == pytest.approx(92.0 / 90.24 - 1.0)
    assert clear_ep["false_trigger_20d"] is True
    assert clear_ep["no_stress_20d"] is True
    assert clear_ep["effective_trigger_20d"] is False
    counts = result.metrics["full"]["counts"]
    assert counts["episodes"] == 2
    assert counts["triggers"] == {"reduce": 1, "clear": 1, "total": 2}
    assert counts["trigger_reasons"]["reduce"]["ret_1d"] == 1
    assert counts["trigger_reasons"]["clear"]["ret_1d"] == 1
    assert counts["recovery_dates"] == [_iso(dates[64])]
    assert counts["episodes_with_fwd20"] == 2
    assert counts["false_trigger_20d_count"] == 1
    assert counts["false_trigger_20d_rate"] == pytest.approx(0.5)
    assert counts["no_stress_20d_count"] == 2
    assert counts["effective_trigger_20d_count"] == 1
    assert counts["effective_trigger_episode_ids"] == [1]
    assert counts["false_trigger_episode_ids"] == [2]
    assert counts["normal_days"] == 77
    assert counts["reduce_days"] == 1
    assert counts["clear_days"] == 2
    assert counts["exposure_days"] == {"full": 77, "reduce": 1, "clear": 2}
    assert counts["buys"] == 2 and counts["sells"] == 2
    assert counts["trades_filled"] == 4 and counts["trades_expired"] == 0
    assert result.metrics["full"]["total_cost"] == pytest.approx(1243.176)


def test_default_config_uses_risk_module_reasons_and_counts():
    # 默认配置：flat 100 预热 → row60 = 96.5（-3.5%）触发 reduce，原因仅 ret_1d
    closes_reduce = [100.0] * 60 + [96.5] + [96.5] * 9  # len 70
    result, dates = run_overlay(
        closes_reduce, config=load_risk_config(), start=59, end=69
    )
    daily = result.daily
    assert daily["risk_state"].iloc[0] == "normal"  # row59 首个可评级日 normal
    assert daily["risk_state"].iloc[1] == "reduce"
    assert list(daily["trigger_reasons"].iloc[1]) == ["ret_1d"]
    assert result.episodes[0]["entry_date"] == _iso(dates[60])
    assert result.episodes[0]["trigger_reasons"] == ["ret_1d"]
    assert result.metrics["counts"]["triggers"]["reduce"] == 1
    assert result.metrics["counts"]["triggers"]["clear"] == 0
    # row61 开盘卖到 50%（信号在 row60 收盘）；但默认 recovery=5、ma=20，未恢复
    # 研究从 row59 开始：iloc[0]=row59（首日建仓，normal），iloc[1]=row60（信号日收盘 reduce），
    # iloc[2]=row61（次一交易日开盘卖出）
    assert daily["order_status"].iloc[1] == "none"
    assert daily["order_side"].iloc[2] == "sell"
    assert daily["order_reason"].iloc[2] == "risk_reduce"
    assert daily["target_exposure"].iloc[2] == pytest.approx(0.5)

    # 默认配置：row55..59 = 103，row60 = 94（-8.74%）→ clear 且 ret_1d/ret_5d 同时命中 clear
    closes_clear = [100.0] * 55 + [103.0] * 5 + [94.0] + [94.0] * 9
    result2, dates2 = run_overlay(
        closes_clear, config=load_risk_config(), start=59, end=69
    )
    ep = result2.episodes[0]
    assert ep["level"] == "clear"
    assert ep["entry_date"] == _iso(dates2[60])
    assert ep["trigger_reasons"] == ["ret_1d", "ret_5d"]
    counts = result2.metrics["full"]["counts"]
    assert counts["trigger_reasons"]["clear"]["ret_1d"] == 1
    assert counts["trigger_reasons"]["clear"]["ret_5d"] == 1
    assert counts["trigger_reasons"]["clear"]["drawdown_60d"] == 0
    assert result2.metrics["full"]["total_return"] is not None


# --------------------------------------------------------------------------- 场景 E：精确成本 / reduce_fraction


def test_scenario_e_exact_cost_and_lot_math():
    result, dates = run_overlay(scenario_e_closes())
    rows = _trade_rows(result)
    assert rows == [
        (_iso(dates[60]), "buy", "initial_buy", "filled", 24900, 4.0),
        (_iso(dates[62]), "sell", "risk_reduce", "filled", 12500, 4.0),
        (_iso(dates[64]), "buy", "risk_recover", "filled", 12300, 4.0),
    ]
    daily = result.daily
    # 状态：60 normal；61 reduce；62-63 reduce（62 raw normal 但未恢复）；63 收盘 normal
    assert list(daily["risk_state"].iloc[:5]) == [
        "normal",
        "reduce",
        "reduce",
        "normal",
        "normal",
    ]
    assert list(daily["target_exposure"].iloc[:5]) == pytest.approx([1.0, 1.0, 0.5, 0.5, 1.0])
    # 期初：买 24900 股（成本 399.396）→ 现金 0.604
    assert daily["shares"].iloc[0] == 24900
    assert daily["cash"].iloc[0] == pytest.approx(0.604, abs=1e-9)
    # 减仓（row62 open 4.0）：卖 12500 股（成本 225.5）→ 现金 49775.104，持股 12400
    assert daily["shares"].iloc[2] == 12400
    assert daily["cash"].iloc[2] == pytest.approx(49775.104, abs=1e-9)
    # 恢复（row64 open 4.0）：目标 24800，但只买得起 12300（成本 197.292）→ 现金 377.812
    assert daily["shares"].iloc[4] == 24700
    assert daily["cash"].iloc[4] == pytest.approx(377.812, abs=1e-9)
    assert result.trades[2]["target_shares"] == 24800
    assert result.trades[2]["intended_shares"] == 12300
    assert result.metrics["full"]["total_cost"] == pytest.approx(822.188)
    assert daily["equity"].iloc[-1] == pytest.approx(100000.0 - 822.188, abs=1e-9)


def test_reduce_fraction_uses_one_minus_fraction_as_exposure():
    result, dates = run_overlay(
        scenario_e_closes(), config=only_ret1d_config(reduce_fraction=0.4)
    )
    daily = result.daily
    assert daily["target_exposure"].iloc[2] == pytest.approx(0.6)
    assert daily["target_exposure"].iloc[3] == pytest.approx(0.6)
    assert daily["target_exposure"].iloc[4] == pytest.approx(1.0)
    rows = _trade_rows(result)
    assert rows[1][4] == 10000  # 减仓 40%：卖 10000 股（12500 - 2500）
    assert rows[2][4] == 9900
    # row62: equity_open=99600.604 -> target=floor(0.6*99600.604/400)*100=14900
    assert result.trades[1]["target_shares"] == 14900
    assert result.trades[1]["equity_open"] == pytest.approx(99600.604, abs=1e-9)
    assert daily["shares"].iloc[2] == 14900
    assert daily["cash"].iloc[2] == pytest.approx(39820.204, abs=1e-9)
    assert daily["shares"].iloc[4] == 24800
    assert daily["cash"].iloc[4] == pytest.approx(61.408, abs=1e-9)


# --------------------------------------------------------------------------- 约束：停牌 / 涨跌停 / T+1 / 重试


def test_tradability_threshold_boundaries_and_suspension():
    from bubble.risk_study import _tradability_block_reason

    prev = 10.0
    threshold = 0.097
    assert _tradability_block_reason("buy", prev * (1 + threshold), prev, suspended=False) == "limit_up"
    assert _tradability_block_reason("buy", prev * (1 + threshold) - 1e-6, prev, suspended=False) is None
    assert _tradability_block_reason("buy", prev * 1.10, prev, suspended=False) == "limit_up"
    assert _tradability_block_reason("sell", prev * (1 - threshold), prev, suspended=False) == "limit_down"
    assert _tradability_block_reason("sell", prev * (1 - threshold) + 1e-6, prev, suspended=False) is None
    assert _tradability_block_reason("sell", prev * 0.90, prev, suspended=False) == "limit_down"
    assert _tradability_block_reason("sell", prev, prev, suspended=False) is None
    assert _tradability_block_reason("buy", prev, prev, suspended=True) == "suspended"
    assert _tradability_block_reason("sell", prev, prev, suspended=True) == "suspended"
    with pytest.raises(ValueError, match="side"):
        _tradability_block_reason("hold", prev, prev, suspended=False)


def test_t_plus_one_helpers_and_sell_after_buy_date():
    from bubble.risk_study import _consume_lots, _sellable_shares

    d1, d2, d3 = (pd.Timestamp(day) for day in ("2024-01-02", "2024-01-03", "2024-01-04"))
    lots = [
        {"buy_date": d1, "shares": 300},
        {"buy_date": d2, "shares": 200},
    ]
    assert _sellable_shares(lots, d2) == 300
    assert _sellable_shares(lots, d3) == 500
    assert _sellable_shares([{"buy_date": d2, "shares": 200}], d2) == 0
    updated = _consume_lots(lots, 400, d3)
    assert updated == [{"buy_date": d2, "shares": 100}]
    with pytest.raises(ValueError, match="T\\+1"):
        _consume_lots(lots, 400, d2)

    # 场景 B：卖出日严格晚于对应买入批次日（T+1 结构上满足）
    result, dates = run_overlay(scenario_b_closes())
    buy_dates: dict[str, pd.Timestamp] = {}
    for trade in result.trades:
        if trade["status"] != "filled":
            continue
        day = pd.Timestamp(trade["date"])
        if trade["side"] == "buy":
            buy_dates[trade["date"]] = day
        else:
            assert all(day > buy_day for buy_day in buy_dates.values())
    # 首日买入（row60），若 row60 收盘即 clear，卖出也只能在 row61 开盘
    closes = [100.0] * 60 + [94.0] + [94.0] * 9
    result2, dates2 = run_overlay(closes, start=59, end=69)
    first_buy = result2.trades[0]
    first_sell = result2.trades[1]
    assert first_buy["date"] == _iso(dates2[59]) and first_buy["shares"] == 24900
    assert first_sell["date"] == _iso(dates2[61]) and first_sell["reason"] == "risk_clear"
    assert pd.Timestamp(first_sell["date"]) > pd.Timestamp(first_buy["date"])


@pytest.mark.parametrize("block", ["suspended_volume", "suspended_status", "limit_down"])
def test_clear_sell_blocked_then_retried_next_open(block: str):
    closes = scenario_c_closes()
    kwargs: dict[str, Any] = {"etf_opens": None, "volumes": None, "tradestatus": None}
    if block == "suspended_volume":
        kwargs["volumes"] = [1000.0] * 62 + [0.0] + [1000.0] * 77
    elif block == "suspended_status":
        kwargs["tradestatus"] = [1] * 62 + [0] + [1] * 77
    else:
        opens = [4.0] * 140
        opens[62] = 3.6  # prev_close=4.0 → 3.6 < 4.0*0.903=3.612 → 跌停不可卖
        kwargs["etf_opens"] = opens
    result, dates = run_overlay(closes, **kwargs)
    trades = result.trades
    assert len(trades) == 3
    buy, expired, filled = trades
    assert buy["date"] == _iso(dates[60]) and buy["status"] == "filled"
    assert expired["date"] == _iso(dates[62])
    assert expired["side"] == "sell" and expired["status"] == "expired"
    assert expired["reason"] == "risk_clear"
    assert expired["shares"] == 0 and expired["price"] is None
    assert expired["intended_shares"] == 24900
    assert expired["cost_total"] == 0.0
    assert expired["block_reason"] == (
        "limit_down" if block == "limit_down" else "suspended"
    )
    assert expired["shares_after"] == 24900 and expired["cash_after"] == pytest.approx(0.604)
    assert filled["date"] == _iso(dates[63])
    assert filled["side"] == "sell" and filled["reason"] == "risk_clear"
    assert filled["status"] == "filled" and filled["shares"] == 24900
    assert filled["price"] == 4.0
    daily = result.daily
    # 失败日：不记成交、不扣成本、仍持有 24900 股；状态仍 clear
    assert daily["shares"].iloc[2] == 24900
    assert daily["order_status"].iloc[2] == "expired"
    assert daily["order_side"].iloc[2] == "sell"
    assert daily["order_shares"].iloc[2] == 0
    assert daily["order_intended_shares"].iloc[2] == 24900
    assert daily["risk_state"].iloc[2] == "clear"
    assert daily["cash"].iloc[2] == pytest.approx(0.604)
    assert daily["shares"].iloc[3] == 0
    assert daily["order_status"].iloc[3] == "filled"
    assert daily["cash"].iloc[3] == pytest.approx(99151.408, abs=1e-9)
    counts = result.metrics["full"]["counts"]
    assert counts["trades_filled"] == 2 and counts["trades_expired"] == 1
    assert counts["buys"] == 1 and counts["sells"] == 1
    assert counts["expired_by_reason"] == {
        "suspended": 1 if block != "limit_down" else 0,
        "limit_up": 0,
        "limit_down": 1 if block == "limit_down" else 0,
        "t_plus_one": 0,
    }
    assert result.metrics["full"]["total_cost"] == pytest.approx(399.396 + 449.196)
    assert result.episodes[0]["entry_date"] == _iso(dates[61])
    assert result.episodes[0]["exit_reason"] == "end_of_data"


@pytest.mark.parametrize("block", ["suspended_volume", "limit_down"])
def test_reduce_sell_blocked_then_retried_and_recomputed(block: str):
    # row61 -4% → reduce；row62 指数 95（raw normal 但 close<MA2 未恢复，仍 reduce）
    closes = [100.0] * 61 + [96.0, 95.0] + [95.0] * 77  # len 140
    kwargs: dict[str, Any] = {}
    if block == "suspended_volume":
        kwargs["volumes"] = [1000.0] * 62 + [0.0] + [1000.0] * 77
    else:
        opens = [4.0] * 140
        opens[62] = 3.6
        kwargs["etf_opens"] = opens
    result, dates = run_overlay(closes, **kwargs)
    trades = result.trades
    assert len(trades) == 3
    buy, expired, filled = trades
    assert expired["date"] == _iso(dates[62])
    assert expired["reason"] == "risk_reduce" and expired["status"] == "expired"
    assert expired["intended_shares"] == 12500
    assert expired["block_reason"] == ("limit_down" if block == "limit_down" else "suspended")
    assert expired["target_exposure"] == pytest.approx(0.5)
    assert expired["target_shares"] == 12400  # 以 row62 开盘权益 89640.604 计算
    assert filled["date"] == _iso(dates[63])
    assert filled["status"] == "filled" and filled["reason"] == "risk_reduce"
    assert filled["shares"] == 12500 and filled["price"] == 4.0
    assert filled["target_shares"] == 12400
    assert filled["cash_after"] == pytest.approx(49775.104, abs=1e-9)
    daily = result.daily
    assert daily["risk_state"].iloc[2] == "reduce"  # 失败日状态未恢复
    assert daily["shares"].iloc[2] == 24900
    assert daily["order_status"].iloc[2] == "expired"
    assert daily["target_exposure"].iloc[2] == pytest.approx(0.5)
    assert daily["shares"].iloc[3] == 12400
    assert daily["order_status"].iloc[3] == "filled"
    # 之后保持 50%，不再交易
    assert daily["shares"].iloc[-1] == 12400
    assert len(result.trades) == 3
    counts = result.metrics["full"]["counts"]
    assert counts["trades_expired"] == 1
    assert counts["episodes"] == 1
    assert result.episodes[0]["exit_reason"] == "end_of_data"


def test_reduce_sell_retry_recomputes_target_from_new_open_equity():
    # row62 开盘跌停被拦（3.6），row63 开盘 4.3：目标股数按 row63 开盘权益重算
    closes = [100.0] * 61 + [96.0, 95.0] + [95.0] * 77
    opens = [4.0] * 140
    opens[62] = 3.6
    opens[63] = 4.3
    result, dates = run_overlay(closes, etf_opens=opens)
    expired, filled = result.trades[1], result.trades[2]
    assert expired["date"] == _iso(dates[62]) and expired["target_shares"] == 12400
    # row63: equity_open = 0.604 + 24900*4.3 = 107070.604 → floor(0.5*107070.604/(4.3*100))*100 = 12400
    assert filled["equity_open"] == pytest.approx(0.604 + 24900 * 4.3, abs=1e-9)
    assert filled["target_shares"] == 12400
    # row64 target: 以 row63 收盘权益（4.3）重算：cash=0.604+24900*4.3 - 12499.?? ...
    # 只校验重试确实按新开盘价成交，而不是沿用旧价
    assert filled["price"] == pytest.approx(4.3)
    assert filled["date"] == _iso(dates[63])


def test_initial_buy_limit_up_retries_next_open():
    closes = [100.0] * 140  # 全程 normal
    opens = [4.0] * 140
    opens[60] = 4.4  # prev_close 4.0 → +10% 涨停，不可买
    result, dates = run_overlay(closes, etf_opens=opens)
    trades = result.trades
    assert len(trades) == 2
    expired, filled = trades
    assert expired["date"] == _iso(dates[60]) and expired["status"] == "expired"
    assert expired["side"] == "buy" and expired["reason"] == "initial_buy"
    assert expired["block_reason"] == "limit_up"
    assert expired["intended_shares"] == 22600  # 4.4 元时最多买 22600 股
    assert expired["target_shares"] == 22700
    assert expired["shares"] == 0 and expired["price"] is None
    assert filled["date"] == _iso(dates[61]) and filled["status"] == "filled"
    assert filled["reason"] == "initial_buy" and filled["shares"] == 24900
    assert filled["price"] == 4.0
    daily = result.daily
    assert daily["shares"].iloc[0] == 0
    assert daily["order_status"].iloc[0] == "expired"
    assert daily["actual_exposure"].iloc[0] == 0.0
    assert daily["shares"].iloc[1] == 24900
    assert daily["order_status"].iloc[1] == "filled"
    counts = result.metrics["full"]["counts"]
    assert counts["trades_filled"] == 1 and counts["trades_expired"] == 1
    assert counts["expired_by_reason"]["limit_up"] == 1
    assert counts["episodes"] == 0


def test_recovery_buy_limit_up_retries_next_open():
    opens = [4.0] * 140
    opens[65] = 4.4  # 恢复买回日涨停：row65 买不到，row66 重试
    result, dates = run_overlay(scenario_b_closes(), etf_opens=opens)
    trades = result.trades
    assert len(trades) == 5
    assert _trade_rows(result)[:3] == [
        (_iso(dates[60]), "buy", "initial_buy", "filled", 24900, 4.0),
        (_iso(dates[62]), "sell", "risk_reduce", "filled", 12500, 4.0),
        (_iso(dates[63]), "sell", "risk_clear", "filled", 12400, 4.0),
    ]
    expired, filled = trades[3], trades[4]
    assert expired["date"] == _iso(dates[65]) and expired["status"] == "expired"
    assert expired["side"] == "buy" and expired["reason"] == "risk_recover"
    assert expired["block_reason"] == "limit_up"
    assert expired["intended_shares"] == 22400
    assert expired["target_shares"] == 22500
    assert expired["shares"] == 0
    assert filled["date"] == _iso(dates[66])
    assert filled["status"] == "filled" and filled["reason"] == "risk_recover"
    assert filled["shares"] == 24600 and filled["price"] == 4.0
    daily = result.daily
    assert daily["order_status"].iloc[5] == "expired"
    assert daily["shares"].iloc[5] == 0
    assert daily["order_status"].iloc[6] == "filled"
    assert daily["shares"].iloc[6] == 24600
    counts = result.metrics["full"]["counts"]
    assert counts["trades_expired"] == 1
    assert counts["expired_by_reason"]["limit_up"] == 1
    assert counts["episodes"] == 2


def test_volume_nan_tradestatus_zero_mean_suspended_not_missing():
    from bubble.risk_study import _suspended_from_row

    base = {"volume": 100.0, "tradestatus": 1}
    assert _suspended_from_row(base) is False
    assert _suspended_from_row({"volume": float("nan"), "tradestatus": 1}) is True
    assert _suspended_from_row({"volume": 0.0, "tradestatus": 1}) is True
    assert _suspended_from_row({"volume": 100.0, "tradestatus": 0}) is True
    # end-to-end：row62 volume=NaN → 停牌，卖单 expired，次日成交
    closes = scenario_c_closes()
    result, dates = run_overlay(closes, volumes=[1000.0] * 62 + [None] + [1000.0] * 77)
    assert result.trades[1]["status"] == "expired"
    assert result.trades[1]["block_reason"] == "suspended"
    assert result.trades[2]["status"] == "filled"


# --------------------------------------------------------------------------- 预热 / insufficient / 首日状态


def test_insufficient_warmup_is_full_exposure_and_counted():
    result, dates = run_overlay([100.0] * 70, start=0, end=69)
    daily = result.daily
    assert result.metrics["warmup_rows"] == 0
    assert list(daily["risk_state"].iloc[:59]) == ["insufficient"] * 59
    assert daily["risk_state"].iloc[59] == "normal"  # 第 60 行首个可评级日
    assert list(daily["risk_state"].iloc[60:]) == ["normal"] * 10
    # 预热日按 100% 暴露处理（首日 normal 起步 → 初始满仓买入）
    assert list(daily["target_exposure"]) == pytest.approx([1.0] * 70)
    assert daily["exposure_state"].iloc[0] == "normal"
    assert list(daily["exposure_state"].iloc[1:60]) == ["insufficient"] * 59
    assert daily["order_status"].iloc[0] == "filled"
    assert daily["shares"].iloc[0] == 24900
    assert [t["date"] for t in result.trades] == [_iso(dates[0])]
    counts = result.metrics["full"]["counts"]
    assert counts["insufficient_days"] == 59
    assert counts["normal_days"] == 11
    assert counts["episodes"] == 0 and counts["triggers"]["total"] == 0
    assert counts["exposure_days"] == {"full": 70, "reduce": 0, "clear": 0}


def test_warmup_days_config_extends_insufficient_window():
    result, _ = run_overlay(
        [100.0] * 70,
        config=only_ret1d_config(warmup_days=65),
        start=0,
        end=69,
    )
    daily = result.daily
    # 有效预热 65 行：前 64 行（index 0..63）insufficient，第 65 行（index 64）首个可评级
    assert list(daily["risk_state"].iloc[:64]) == ["insufficient"] * 64
    assert daily["risk_state"].iloc[64] == "normal"
    assert result.metrics["counts"]["insufficient_days"] == 64
    assert result.metrics["counts"]["normal_days"] == 6


@pytest.mark.parametrize("n_rows", [1, 30, 59])
def test_sample_shorter_than_min_rows_raises(n_rows: int):
    with pytest.raises(ValueError, match="样本长度不足"):
        run_overlay([100.0] * n_rows, start=0, end=n_rows - 1)


def test_exactly_min_rows_is_accepted_and_last_row_ready():
    result, dates = run_overlay([100.0] * 60, start=0, end=59)
    assert len(result.daily) == 60
    assert result.daily["risk_state"].iloc[-1] == "normal"
    assert result.metrics["counts"]["insufficient_days"] == 59
    assert result.metrics["counts"]["normal_days"] == 1
    assert len(result.trades) == 1


def test_study_starting_inside_insufficient_window_counts_only_study_days():
    # 数据从 row0 开始，研究从 row30 开始：row30..58 insufficient（29 天），row59 normal
    result, dates = run_overlay([100.0] * 70, start=30, end=69)
    daily = result.daily
    assert list(daily["risk_state"].iloc[:29]) == ["insufficient"] * 29
    assert daily["risk_state"].iloc[29] == "normal"
    assert result.metrics["warmup_rows"] == 30
    assert result.metrics["counts"]["insufficient_days"] == 29
    assert result.metrics["full"]["trading_days"] == 40
    assert result.metrics["counts"]["normal_days"] == 11
    assert result.daily["shares"].iloc[0] == 24900


def test_prior_warmup_risk_state_sets_first_day_exposure():
    # row0..58 flat 100；row59 = 96（-4%，reduce）；研究从 row60 开始 → 首日目标 50%
    closes = [100.0] * 59 + [96.0] + [96.0] * 80
    result, dates = run_overlay(closes, start=60, end=139)
    daily = result.daily
    assert result.metrics["warmup_rows"] == 60
    assert daily["risk_state"].iloc[0] == "reduce"
    assert daily["exposure_state"].iloc[0] == "reduce"
    assert daily["target_exposure"].iloc[0] == pytest.approx(0.5)
    # 首日开盘直接建 50% 仓（不是先 100% 再减）
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade["date"] == _iso(dates[60])
    assert trade["reason"] == "initial_buy"
    assert trade["shares"] == 12500
    assert trade["price"] == 4.0
    assert trade["target_exposure"] == pytest.approx(0.5)
    # 初始建仓不是风险信号触发 → signal_date 为 None；前收状态体现在 target_exposure/exposure_state
    assert trade["signal_date"] is None
    assert daily["shares"].iloc[0] == 12500
    assert daily["cash"].iloc[0] == pytest.approx(49799.5, abs=1e-9)
    # 状态在首日前已存在：episode 标记 continuing_from_prior_data；entry_raw_level 为当日 raw
    assert len(result.episodes) == 1
    ep = result.episodes[0]
    assert ep["entry_date"] == _iso(dates[60])
    assert ep["level"] == "reduce"
    assert ep["continuing_from_prior_data"] is True
    assert ep["prev_state"] == "reduce"
    assert ep["entry_raw_level"] == "normal"
    assert ep["trigger_reasons"] == []
    assert ep["exit_reason"] == "end_of_data"
    assert result.metrics["counts"]["reduce_days"] == 80
    assert result.metrics["counts"]["exposure_days"] == {"full": 0, "reduce": 80, "clear": 0}


def test_prior_warmup_clear_state_starts_in_cash_without_initial_buy():
    # row59（首个可评级日）-6% 触发 clear，之后 flat 94（close==MA2）不恢复 → 研究首日仍 clear
    closes = [100.0] * 59 + [94.0] * 81
    result, dates = run_overlay(closes, start=60, end=139)
    daily = result.daily
    assert daily["risk_state"].iloc[0] == "clear"
    assert daily["exposure_state"].iloc[0] == "clear"
    assert daily["target_exposure"].iloc[0] == 0.0
    assert daily["shares"].iloc[0] == 0
    assert daily["cash"].iloc[0] == pytest.approx(100000.0)
    assert result.trades == []
    assert result.episodes and result.episodes[0]["continuing_from_prior_data"] is True
    assert result.episodes[0]["level"] == "clear"
    assert result.metrics["counts"]["clear_days"] == 80
    assert result.metrics["counts"]["trades_filled"] == 0
    assert result.metrics["full"]["total_return"] == pytest.approx(0.0)
    assert result.metrics["full"]["max_drawdown"] == pytest.approx(0.0)
    assert result.metrics["full"]["max_drawdown_peak_date"] is None
    assert result.metrics["full"]["volatility"] == pytest.approx(0.0)


# --------------------------------------------------------------------------- clear_only / buy_hold / 漏触发 / 误触发


def test_clear_only_disables_reduce_but_keeps_state_machine():
    result, dates = run_overlay(scenario_b_closes(), mode="clear_only")
    daily = result.daily
    # 状态序列与 reduce_clear 完全一致
    baseline, _ = run_overlay(scenario_b_closes(), mode="reduce_clear")
    assert list(daily["risk_state"]) == list(baseline.daily["risk_state"])
    # reduce 状态（row61 close）不改变暴露；row62 目标仍 100%；row62 close clear → row63 才清仓
    assert list(daily["target_exposure"].iloc[:6]) == pytest.approx([1.0, 1.0, 1.0, 0.0, 0.0, 1.0])
    rows = _trade_rows(result)
    assert rows == [
        (_iso(dates[60]), "buy", "initial_buy", "filled", 24900, 4.0),
        (_iso(dates[63]), "sell", "risk_clear", "filled", 24900, 4.0),
        (_iso(dates[65]), "buy", "risk_recover", "filled", 24600, 4.0),
    ]
    # 只有 clear 是可行动 episode；reduce 状态天数仍计数但不产生 reduce 暴露日
    eps = result.episodes
    assert len(eps) == 1
    assert eps[0]["level"] == "clear"
    assert eps[0]["entry_date"] == _iso(dates[62])
    assert eps[0]["prev_state"] == "reduce"
    assert eps[0]["duration_days"] == 2
    counts = result.metrics["full"]["counts"]
    assert counts["triggers"] == {"reduce": 0, "clear": 1, "total": 1}
    assert counts["reduce_days"] == 1
    assert counts["clear_days"] == 2
    assert counts["exposure_days"] == {"full": 78, "reduce": 0, "clear": 2}
    assert counts["exposure_reduce_days"] == 0
    assert counts["defensive_days"] == 2
    assert counts["buys"] == 2 and counts["sells"] == 1
    assert counts["episodes_with_fwd20"] == 1
    assert counts["false_trigger_20d_count"] == 1
    assert counts["whipsaw_count"] == 0
    assert result.trades[1]["cash_after"] == pytest.approx(99151.408, abs=1e-9)


def test_buy_hold_initial_buy_only_and_no_rebalancing():
    closes = [10.0, 12.0, 9.0, 11.0, 13.0, 8.0]
    opens = [10.0, 10.0, 12.0, 9.0, 11.0, 13.0]
    result, dates = run_bh(closes, etf_opens=opens)
    daily = result.daily
    assert list(daily.columns) == list(BUY_HOLD_DAILY_COLUMNS)
    assert list(daily["date"]) == list(dates)
    assert set(daily["exposure_state"]) == {"buy_hold"}
    assert list(daily["target_exposure"]) == pytest.approx([1.0] * 6)
    # 首日 10 元：10000 目标股数买不起（含成本），最多 9900 股
    assert daily["shares"].iloc[0] == 9900
    assert list(daily["shares"]) == [9900] * 6
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade["date"] == _iso(dates[0])
    assert trade["side"] == "buy" and trade["reason"] == "initial_buy"
    assert trade["shares"] == 9900 and trade["price"] == 10.0
    assert trade["signal_date"] is None
    assert trade["cash_after"] == pytest.approx(603.01, abs=1e-9)
    # 之后价格大涨大跌也不交易/不加仓
    assert [t["status"] for t in result.trades] == ["filled"]
    assert result.episodes == []
    counts = result.metrics["full"]["counts"]
    assert counts["episodes"] == 0 and counts["reduce_days"] == 0
    assert counts["trades_filled"] == 1 and counts["trades_expired"] == 0
    assert counts["buys"] == 1 and counts["sells"] == 0
    assert counts["exposure_days"] == {"full": 6, "reduce": 0, "clear": 0}
    assert counts["missed_drawdown_count"] == 0  # buy_hold 不做漏触发判定
    assert result.metrics["warmup_rows"] == 0


def test_buy_hold_hand_computed_metrics():
    closes = [10.0, 12.0, 9.0, 11.0]
    opens = [10.0, 10.0, 12.0, 9.0]
    result, dates = run_bh(closes, etf_opens=opens)
    full = result.metrics["full"]
    cash = 100000.0 - 9900 * 10.0 - 396.99
    assert cash == pytest.approx(603.01, abs=1e-9)
    equity = [cash + 9900 * close for close in closes]
    assert [float(v) for v in result.daily["equity"]] == pytest.approx(equity)
    assert full["start_equity"] == pytest.approx(100000.0)
    assert full["end_equity"] == pytest.approx(equity[-1])
    assert full["end_nav"] == pytest.approx(equity[-1] / 100000.0)
    assert full["total_return"] == pytest.approx(equity[-1] / 100000.0 - 1.0)
    assert full["annualized_return"] == pytest.approx(
        (equity[-1] / 100000.0) ** (252.0 / 4) - 1.0
    )
    # 回撤：D1 成本导致 -0.397%，D2 创新高，D3 从 119403.01 跌到 89703.01，D4 未收复
    peak = max(equity)
    assert peak == pytest.approx(119403.01)
    expected_mdd = 89703.01 / 119403.01 - 1.0
    assert full["max_drawdown"] == pytest.approx(expected_mdd)
    assert full["max_drawdown_peak_date"] == _iso(dates[1])
    assert full["max_drawdown_trough_date"] == _iso(dates[2])
    assert full["max_drawdown_recovery_date"] is None
    # 波动：样本标准差 × sqrt(252)
    navs = [1.0] + [value / 100000.0 for value in equity]
    returns = [navs[i] / navs[i - 1] - 1.0 for i in range(1, len(navs))]
    assert full["volatility"] == pytest.approx(statistics.stdev(returns) * math.sqrt(252.0))
    assert full["calmar"] == pytest.approx(
        full["annualized_return"] / abs(full["max_drawdown"])
    )
    assert full["total_cost"] == pytest.approx(396.99)
    assert full["cost_breakdown"] == pytest.approx(
        {"commission": 297.0, "stamp_duty": 0.0, "transfer_fee": 0.99, "slippage": 99.0, "total": 396.99}
    )
    assert 0.0 < full["avg_exposure"] <= 1.0


@pytest.mark.parametrize("block", ["limit_up", "suspended"])
def test_buy_hold_initial_buy_blocked_retries_next_open(block: str):
    opens = [4.0] * 70
    volumes = [1000.0] * 70
    if block == "limit_up":
        opens[0] = 4.4
    else:
        volumes[0] = 0.0
    result, dates = run_bh([4.0] * 70, etf_opens=opens, volumes=volumes)
    trades = result.trades
    assert len(trades) == 2
    expired, filled = trades
    assert expired["date"] == _iso(dates[0]) and expired["status"] == "expired"
    assert expired["reason"] == "initial_buy"
    assert expired["block_reason"] == ("limit_up" if block == "limit_up" else "suspended")
    assert expired["intended_shares"] == (22600 if block == "limit_up" else 24900)
    assert filled["date"] == _iso(dates[1])
    assert filled["status"] == "filled" and filled["shares"] == 24900
    daily = result.daily
    assert daily["shares"].iloc[0] == 0 and daily["actual_exposure"].iloc[0] == 0.0
    assert daily["order_status"].iloc[0] == "expired"
    assert daily["order_status"].iloc[1] == "filled"
    assert list(daily["shares"].iloc[1:]) == [24900] * 69
    counts = result.metrics["full"]["counts"]
    assert counts["trades_filled"] == 1 and counts["trades_expired"] == 1
    assert counts["expired_by_reason"] == {
        "suspended": 1 if block == "suspended" else 0,
        "limit_up": 1 if block == "limit_up" else 0,
        "limit_down": 0,
        "t_plus_one": 0,
    }


def test_buy_hold_single_row_allowed_and_handles_none_volatility():
    result, dates = run_bh([4.0])
    daily = result.daily
    assert len(daily) == 1
    assert daily["shares"].iloc[0] == 24900
    full = result.metrics["full"]
    assert full["volatility"] is None
    assert full["total_return"] == pytest.approx(0.99600604 - 1.0)
    assert full["max_drawdown"] == pytest.approx(0.99600604 - 1.0)
    assert full["max_drawdown_peak_date"] == _iso(dates[0])
    assert full["max_drawdown_trough_date"] == _iso(dates[0])
    assert full["max_drawdown_recovery_date"] is None
    assert full["annualized_return"] is not None
    assert result.metrics["study_years"] == []
    # compare 仅 buy_hold + format_summary 对 None 值容错
    comparison = compare_risk_study(
        None, None, make_etf([4.0]), only_ret1d_config(), start_date=dates[0], end_date=dates[0],
        modes=("buy_hold",),
    )
    summary = format_summary(comparison)
    assert "buy_hold" in summary and "n/a" in summary
    assert json.dumps(comparison, ensure_ascii=False, allow_nan=False)


def test_missed_drawdown_scenario_g_reduce_clear_and_clear_only():
    closes = scenario_g_closes()
    result, dates = run_overlay(closes, etf_closes=closes, start=60, end=199)
    full = result.metrics["full"]
    counts = full["counts"]
    # 两次 >=15% 的峰→谷回撤：第一次缓跌无触发 → 漏触发；第二次 -4.5% 触发 reduce → 已触发
    assert counts["major_drawdown_episodes"] == 2
    assert counts["missed_drawdown_count"] == 1
    missed = counts["missed_drawdowns"]
    assert len(missed) == 1
    assert missed[0]["peak_date"] == _iso(dates[60])
    assert missed[0]["trough_date"] == _iso(dates[85])
    assert missed[0]["recovery_date"] == _iso(dates[111])
    assert missed[0]["drawdown"] == pytest.approx(0.992**25 - 1.0, abs=1e-9)
    assert set(missed[0]) == {"peak_date", "trough_date", "recovery_date", "drawdown"}
    assert missed[0]["drawdown"] <= -0.15
    # 第二次下跌区间 [125, 140] 内含 reduce 状态 → 不算漏触发
    episodes = result.episodes
    assert len(episodes) == 1
    ep = episodes[0]
    assert ep["level"] == "reduce"
    assert ep["entry_date"] == _iso(dates[126])
    assert ep["exit_date"] == _iso(dates[142])
    assert ep["exit_reason"] == "recovered"
    assert ep["duration_days"] == 16
    # 该 reduce 的 fwd20 为负（有效触发）且前向 ETF 回撤显著（非无实质压力）
    assert ep["fwd_20d_index"] < 0
    assert ep["effective_trigger_20d"] is True
    assert ep["fwd_20d_max_drawdown_etf"] < -0.15
    assert ep["no_stress_20d"] is False
    assert ep["false_trigger_20d"] is False
    assert counts["reduce_days"] == 16 and counts["clear_days"] == 0
    assert counts["whipsaw_count"] == 0

    # clear_only：reduce 不行动 → 两次下跌都算漏触发，且没有 episode
    only, _ = run_overlay(closes, etf_closes=closes, start=60, end=199, mode="clear_only")
    counts_only = only.metrics["full"]["counts"]
    assert only.episodes == []
    assert counts_only["triggers"]["total"] == 0
    assert counts_only["major_drawdown_episodes"] == 2
    assert counts_only["missed_drawdown_count"] == 2
    assert counts_only["reduce_days"] == 16  # 状态天数仍为 16
    assert counts_only["exposure_reduce_days"] == 0
    assert counts_only["exposure_days"] == {"full": 140, "reduce": 0, "clear": 0}
    assert [m["trough_date"] for m in counts_only["missed_drawdowns"]] == [
        _iso(dates[85]),
        _iso(dates[140]),
    ]

    # buy_hold：同样能识别 2 个 >=15% 回撤，但不做漏触发判定
    bh = run_buy_hold(
        make_etf(closes, dates=dates), start_date=dates[60], end_date=dates[199]
    )
    bh_counts = bh.metrics["full"]["counts"]
    assert bh_counts["major_drawdown_episodes"] == 2
    assert bh_counts["missed_drawdown_count"] == 0
    assert bh_counts["missed_drawdowns"] == []


def test_case_g_drawdown_boundary_uses_diff_form_and_requires_15pct():
    # 恰好 -15%（100→85）算 >=15% 回撤；-14.9% 不算
    closes = [100.0] * 5 + [85.0] + [85.0] * 4
    index, breadth, etf = build_frames(closes, etf_closes=closes)
    result = run_buy_hold(etf, start_date=index["date"].iloc[0], end_date=index["date"].iloc[-1])
    assert result.metrics["full"]["counts"]["major_drawdown_episodes"] == 1
    closes_small = [100.0] * 5 + [85.1] + [85.1] * 4
    _, _, etf2 = build_frames(closes_small, etf_closes=closes_small)
    result2 = run_buy_hold(etf2, start_date=index["date"].iloc[0], end_date=index["date"].iloc[-1])
    assert result2.metrics["full"]["counts"]["major_drawdown_episodes"] == 0


def test_false_trigger_and_no_stress_scenario_h():
    closes = scenario_h_closes()
    result, dates = run_overlay(closes, etf_closes=closes)
    eps = result.episodes
    assert len(eps) == 1
    ep = eps[0]
    assert ep["level"] == "reduce"
    assert ep["entry_date"] == _iso(dates[61])
    assert ep["exit_date"] == _iso(dates[63])  # row62 涨、row63 继续涨 → 连续 2 日恢复
    assert ep["exit_reason"] == "recovered"
    assert ep["duration_days"] == 2
    assert ep["fwd_5d_index"] == pytest.approx(1.01**5 - 1.0)
    assert ep["fwd_20d_index"] == pytest.approx(1.01**20 - 1.0)
    assert ep["fwd_20d_index"] > 0
    assert ep["false_trigger_20d"] is True
    assert ep["effective_trigger_20d"] is False
    assert ep["fwd_20d_max_drawdown_etf"] == pytest.approx(0.0)
    assert ep["no_stress_20d"] is True
    counts = result.metrics["full"]["counts"]
    assert counts["whipsaw_count"] == 0  # 唯一一次 recovery 之后没有新进入
    assert counts["false_trigger_20d_count"] == 1
    assert counts["false_trigger_20d_rate"] == pytest.approx(1.0)
    assert counts["no_stress_20d_count"] == 1
    assert counts["effective_trigger_20d_count"] == 0
    assert counts["effective_trigger_20d_rate"] == pytest.approx(0.0)
    # 恢复后的买回成交（row64 open），且之后不再有 reduce 进入
    rows = _trade_rows(result)
    assert [row[2] for row in rows] == ["initial_buy", "risk_reduce", "risk_recover"]
    assert rows[2][0] == _iso(dates[64])


def test_forward_horizons_missing_near_data_end_are_none_and_excluded_from_rates():
    closes = scenario_a_closes(85)  # ep1@61 有 fwd20；ep2@67 的 fwd20=87 > 84 → None
    result, dates = run_overlay(closes)
    eps = result.episodes
    assert len(eps) == 2
    ep1, ep2 = eps
    assert ep1["fwd_20d_index"] is not None
    assert ep1["fwd_60d_index"] is None  # 61+60 > 84
    assert ep1["fwd_20d_max_drawdown_index"] is not None
    assert ep1["fwd_60d_max_drawdown_index"] is None
    assert ep1["fwd_5d_index"] is not None
    assert ep1["false_trigger_20d"] is not None
    assert ep1["effective_trigger_20d"] is not None
    assert ep1["no_stress_20d"] is not None
    assert ep2["fwd_5d_index"] is not None  # 67+5=72 <= 84
    assert ep2["fwd_20d_index"] is None  # 67+20=87 > 84
    assert ep2["fwd_60d_index"] is None
    assert ep2["fwd_20d_max_drawdown_etf"] is None
    assert ep2["false_trigger_20d"] is None
    assert ep2["effective_trigger_20d"] is None
    assert ep2["no_stress_20d"] is None
    counts = result.metrics["full"]["counts"]
    assert counts["episodes"] == 2
    assert counts["episodes_with_fwd20"] == 1
    assert counts["false_trigger_20d_count"] == 0
    assert counts["false_trigger_20d_rate"] == pytest.approx(0.0)
    assert counts["effective_trigger_20d_count"] == 1
    assert counts["effective_trigger_20d_rate"] == pytest.approx(1.0)
    # 数据末端最近的交易日收盘价 = 预期
    assert ep2["last_date"] == _iso(dates[84])


def test_whipsaw_window_boundary_60_days():
    # 恢复日 row64；第二次 reduce 进入在 row64+60=124 → whipsaw；+61=125 → 不是
    def build(second_trigger_row: int) -> list[float]:
        closes = [100.0] * 61 + [96.0, 96.0, 97.0, 98.0, 98.5, 99.0]
        closes += [99.0] * (second_trigger_row - len(closes))
        closes.append(99.0 * 0.96)  # -4% → reduce entry
        closes += [closes[-1]] * (160 - len(closes))
        return closes

    within, dates = run_overlay(build(124), start=60, end=159)
    eps = within.episodes
    assert len(eps) == 2
    assert eps[1]["entry_date"] == _iso(dates[124])
    assert eps[1]["trading_days_since_recovery"] == 60
    assert eps[1]["is_whipsaw"] is True
    assert within.metrics["counts"]["whipsaw_count"] == 1

    outside, dates2 = run_overlay(build(125), start=60, end=159)
    eps2 = outside.episodes
    assert len(eps2) == 2
    assert eps2[1]["entry_date"] == _iso(dates2[125])
    assert eps2[1]["trading_days_since_recovery"] is None
    assert eps2[1]["is_whipsaw"] is False
    assert outside.metrics["counts"]["whipsaw_count"] == 0


# --------------------------------------------------------------------------- 修复轮 1 回归：whipsaw 去重 / 摆动回撤 / notes


def test_whipsaw_does_not_double_count_reduce_to_clear_escalation():
    result, dates = run_overlay(whipsaw_escalation_closes())
    eps = result.episodes
    got = [
        (e["episode_id"], e["level"], e["entry_date"], e["prev_state"], e["exit_reason"])
        for e in eps
    ]
    assert got == [
        (1, "reduce", _iso(dates[61]), "normal", "recovered"),
        (2, "reduce", _iso(dates[67]), "normal", "escalated_to_clear"),
        (3, "clear", _iso(dates[68]), "reduce", "end_of_data"),
    ]
    # 只有 reduce@67 是对“恢复后再进入”的计数；clear@68 是同一风险段内的升级，不重复计
    assert [e["is_whipsaw"] for e in eps] == [False, True, False]
    assert eps[1]["whipsaw_after_episode_id"] == 1
    assert eps[1]["trading_days_since_recovery"] == 3
    assert eps[2]["whipsaw_after_episode_id"] is None
    assert eps[2]["trading_days_since_recovery"] is None
    counts = result.metrics["full"]["counts"]
    assert counts["whipsaw_count"] == 1
    assert counts["whipsaw_episode_ids"] == [2]
    assert counts["triggers"] == {"reduce": 2, "clear": 1, "total": 3}
    assert result.metrics["by_year"]["2024"]["counts"]["whipsaw_count"] == 1
    assert result.metrics["by_year"]["2024"]["counts"]["whipsaw_episode_ids"] == [2]
    # 升级路径的成交：买60、卖62(减)、买65(恢复)、卖68(减)、卖69(清)
    assert [(t["date"], t["side"], t["reason"]) for t in result.trades] == [
        (_iso(dates[60]), "buy", "initial_buy"),
        (_iso(dates[62]), "sell", "risk_reduce"),
        (_iso(dates[65]), "buy", "risk_recover"),
        (_iso(dates[68]), "sell", "risk_reduce"),
        (_iso(dates[69]), "sell", "risk_clear"),
    ]


def test_whipsaw_clear_only_allows_clear_entered_from_reduce_after_recovery():
    closes = clear_only_whipsaw_closes()
    only, dates = run_overlay(closes, mode="clear_only")
    got = [
        (e["level"], e["entry_date"], e["prev_state"], e["exit_reason"], e["is_whipsaw"])
        for e in only.episodes
    ]
    # clear@61 恢复(64) → reduce@67（clear_only 不行动）→ clear@68（从 reduce 进入 clear）：
    # clear_only 下 reduce 不是可行动态，故 clear@68 是恢复后的首个可行动进入，计 1 次 whipsaw。
    assert got == [
        ("clear", _iso(dates[61]), "normal", "recovered", False),
        ("clear", _iso(dates[68]), "reduce", "end_of_data", True),
    ]
    assert only.episodes[1]["whipsaw_after_episode_id"] == 1
    assert only.episodes[1]["trading_days_since_recovery"] == 4
    assert only.metrics["counts"]["whipsaw_count"] == 1
    assert only.metrics["counts"]["whipsaw_episode_ids"] == [2]

    # 同一路径 reduce_clear：clear@61 恢复 → reduce@67(whipsaw) → clear@68 升级(不计) → 仍为 1
    both, _ = run_overlay(closes, mode="reduce_clear")
    got2 = [
        (e["level"], e["entry_date"], e["prev_state"], e["exit_reason"], e["is_whipsaw"])
        for e in both.episodes
    ]
    assert got2 == [
        ("clear", _iso(dates[61]), "normal", "recovered", False),
        ("reduce", _iso(dates[67]), "normal", "escalated_to_clear", True),
        ("clear", _iso(dates[68]), "reduce", "end_of_data", False),
    ]
    assert both.metrics["counts"]["whipsaw_count"] == 1
    assert both.metrics["counts"]["whipsaw_episode_ids"] == [2]


def test_continuing_episode_trigger_reasons_bucket_by_entry_raw_level():
    # row59 -6% → clear（首个可评级日）；row60 -4% → raw reduce，但状态仍 clear（continuing）
    closes = [100.0] * 59 + [94.0, 90.24] + [90.24] * 79
    result, dates = run_overlay(closes, start=60, end=139)
    assert result.daily["risk_state"].iloc[0] == "clear"
    ep = result.episodes[0]
    assert ep["level"] == "clear"
    assert ep["continuing_from_prior_data"] is True
    assert ep["entry_raw_level"] == "reduce"
    assert ep["trigger_reasons"] == ["ret_1d"]
    counts = result.metrics["full"]["counts"]
    # 按 entry_raw_level 归桶：reduce 原因进 reduce 桶，不再错记到 clear 桶
    assert counts["trigger_reasons"]["reduce"]["ret_1d"] == 1
    assert counts["trigger_reasons"]["clear"]["ret_1d"] == 0
    assert sum(counts["trigger_reasons"]["clear"].values()) == 0
    assert counts["triggers"] == {"reduce": 0, "clear": 1, "total": 1}
    assert result.trades == []  # 首日起即 clear → 0% 起步、无成交
    assert result.metrics["by_year"]["2024"]["counts"]["trigger_reasons"] == counts["trigger_reasons"]


def test_swing_drawdown_scan_zigzag_and_exact_15pct_boundary():
    from bubble.risk_study import _find_drawdown_episodes, _find_swing_drawdowns

    dates = _dates_for(9)
    closes = np.array([100.0, 99.0, 85.0, 84.0, 90.0, 97.0, 98.0, 83.0, 82.0])
    # 100→85 恰为 -15%（触发下跌段）；84→97 反弹 >15%（确认谷）；98→82 为数据末未完成摆动
    swings = _find_swing_drawdowns(closes, dates)
    assert len(swings) == 2
    first, second = swings
    assert (first["peak_date"], first["trough_date"]) == (_iso(dates[0]), _iso(dates[3]))
    assert first["drawdown"] == pytest.approx(84.0 / 100.0 - 1.0)
    assert first["recovery_date"] is None
    assert (second["peak_date"], second["trough_date"]) == (_iso(dates[6]), _iso(dates[8]))
    assert second["drawdown"] == pytest.approx(82.0 / 98.0 - 1.0)
    assert second["recovery_date"] is None
    # ATH 周期口径只有 1 个（100→82）；摆动口径识别出两个局部峰→谷
    ath = _find_drawdown_episodes(closes, dates)
    assert len(ath) == 1
    assert (ath[0]["peak_date"], ath[0]["trough_date"]) == (_iso(dates[0]), _iso(dates[8]))
    assert ath[0]["drawdown"] == pytest.approx(82.0 / 100.0 - 1.0)


def test_swing_metric_captures_local_peaks_inside_long_underwater_cycle():
    closes = underwater_cycle_closes()
    assert len(closes) == 122
    result, dates = run_overlay(closes, etf_closes=closes, start=60, end=121)
    assert result.episodes == []  # 全部日变动 ±1%，不开 ret_1d 阈值 → 状态恒 normal
    counts = result.metrics["full"]["counts"]
    # ATH 周期口径：整个水下周期只有一个 100→80.84 的 >=15% 回撤，漏触发 1
    assert counts["major_drawdown_episodes"] == 1
    assert counts["missed_drawdown_count"] == 1
    ath = counts["missed_drawdowns"]
    assert len(ath) == 1
    assert (ath[0]["peak_date"], ath[0]["trough_date"]) == (_iso(dates[60]), _iso(dates[113]))
    assert ath[0]["recovery_date"] is None
    assert ath[0]["drawdown"] == pytest.approx(closes[113] / closes[60] - 1.0)
    assert ath[0]["drawdown"] <= -0.15
    # 局部摆动口径：100→84.29 与 98.84→80.84 两次局部下跌，均无风险状态 → 漏触发 2
    assert counts["swing_drawdown_episodes"] == 2
    assert counts["missed_swing_drawdown_count"] == 2
    swings = counts["swing_drawdowns"]
    assert [(s["peak_date"], s["trough_date"]) for s in swings] == [
        (_iso(dates[60]), _iso(dates[77])),
        (_iso(dates[93]), _iso(dates[113])),
    ]
    assert [s["triggered"] for s in swings] == [False, False]
    assert swings[0]["drawdown"] == pytest.approx(closes[77] / closes[60] - 1.0)
    assert swings[1]["drawdown"] == pytest.approx(closes[113] / closes[93] - 1.0)
    assert swings[0]["drawdown"] <= -0.15 and swings[1]["drawdown"] <= -0.15
    assert all(s["recovery_date"] is None for s in swings)
    assert counts["missed_swing_drawdowns"] == [
        {
            "peak_date": s["peak_date"],
            "trough_date": s["trough_date"],
            "recovery_date": s["recovery_date"],
            "drawdown": s["drawdown"],
        }
        for s in swings
    ]
    assert result.metrics["by_year"]["2024"]["counts"]["swing_drawdown_episodes"] == 2
    assert result.metrics["by_year"]["2024"]["counts"]["missed_swing_drawdown_count"] == 2
    # buy_hold：摆动是市场属性同样计数；不做漏触发判定，triggered=null
    etf = build_frames(closes, etf_closes=closes)[2]
    bh = run_buy_hold(etf, start_date=dates[60], end_date=dates[121])
    bh_counts = bh.metrics["full"]["counts"]
    assert bh_counts["major_drawdown_episodes"] == 1
    assert bh_counts["swing_drawdown_episodes"] == 2
    assert bh_counts["missed_drawdown_count"] == 0
    assert bh_counts["missed_swing_drawdown_count"] == 0
    assert bh_counts["missed_swing_drawdowns"] == []
    assert [s["triggered"] for s in bh_counts["swing_drawdowns"]] == [None, None]


def test_scenario_g_swing_counts_and_triggered_flags():
    closes = scenario_g_closes()
    result, dates = run_overlay(closes, etf_closes=closes, start=60, end=199)
    counts = result.metrics["full"]["counts"]
    assert counts["major_drawdown_episodes"] == 2
    assert counts["missed_drawdown_count"] == 1
    assert counts["swing_drawdown_episodes"] == 2
    assert counts["missed_swing_drawdown_count"] == 1
    swings = counts["swing_drawdowns"]
    assert [(s["peak_date"], s["trough_date"]) for s in swings] == [
        (_iso(dates[60]), _iso(dates[85])),
        (_iso(dates[125]), _iso(dates[140])),
    ]
    assert [s["triggered"] for s in swings] == [False, True]
    assert swings[0]["recovery_date"] == _iso(dates[111])
    assert swings[1]["recovery_date"] == _iso(dates[166])
    assert counts["missed_swing_drawdowns"] == [
        {
            "peak_date": _iso(dates[60]),
            "trough_date": _iso(dates[85]),
            "recovery_date": _iso(dates[111]),
            "drawdown": swings[0]["drawdown"],
        }
    ]
    # clear_only：reduce 不行动 → 第二笔摆动（reduce 区间内）也算漏触发
    only, _ = run_overlay(closes, etf_closes=closes, start=60, end=199, mode="clear_only")
    c2 = only.metrics["full"]["counts"]
    assert c2["swing_drawdown_episodes"] == 2
    assert c2["missed_swing_drawdown_count"] == 2
    assert [s["triggered"] for s in c2["swing_drawdowns"]] == [False, False]
    assert c2["major_drawdown_episodes"] == 2 and c2["missed_drawdown_count"] == 2


def test_notes_cover_start_state_swing_metrics_and_partial_year_caveats():
    result, _ = run_overlay(scenario_a_closes())
    notes = " ".join(result.metrics["notes"])
    for token in (
        "连续策略",
        "2014-12-31",
        "clear",
        "2015-01-05",
        "swing_drawdown_episodes",
        "局部峰",
        "ZigZag",
        "部分年",
        "57",
        "entry_raw_level",
    ):
        assert token in notes, token
    payload = result_to_dict(result)
    assert "2014-12-31" in " ".join(payload["metrics"]["notes"])
    json.dumps(payload, ensure_ascii=False, allow_nan=False)
    # meta.notes 与 metrics.notes 相同（JSON 自包含）
    index, breadth, etf = build_frames(scenario_a_closes())
    dates = pd.DatetimeIndex(index["date"])
    comparison = compare_risk_study(
        index, breadth, etf, only_ret1d_config(), start_date=dates[60], end_date=dates[-1]
    )
    assert comparison["meta"]["notes"] == comparison["results"]["reduce_clear"]["metrics"]["notes"]
    text = format_summary(comparison)
    assert "部分年" in text and "2024（80 个交易日）" in text
    assert "起始：" in text
    assert "漏触发(ATH周期)" in text and "漏触发(局部摆动)" in text
    # 场景 A：ETF 恒价 → 无回撤；两口径均为 0
    counts = result.metrics["full"]["counts"]
    assert counts["swing_drawdown_episodes"] == 0
    assert counts["swing_drawdowns"] == []
    assert counts["missed_swing_drawdown_count"] == 0
    assert counts["missed_swing_drawdowns"] == []


# --------------------------------------------------------------------------- 分年指标 / 年份结构


def test_by_year_chain_and_mdd_across_year_boundary_buy_hold():
    dates = pd.DatetimeIndex(
        ["2015-12-29", "2015-12-30", "2015-12-31", "2016-01-04", "2016-01-05",
         "2016-01-06", "2016-01-07", "2016-01-08"]
    )  # 3 天 2015 + 5 天 2016（不含 2016-01-01 假日）
    assert [int(day.year) for day in dates] == [2015, 2015, 2015, 2016, 2016, 2016, 2016, 2016]
    closes = [10.0, 11.0, 12.0, 9.0, 10.0, 11.0, 12.0, 13.0]
    opens = [10.0, 10.0, 11.0, 12.0, 9.0, 10.0, 11.0, 12.0]
    etf = make_etf(closes, etf_opens=opens, dates=dates)
    result = run_buy_hold(etf, start_date=dates[0], end_date=dates[-1])
    metrics = result.metrics
    assert metrics["years"] == [2015, 2016]
    assert metrics["study_years"] == [2015, 2016]
    assert metrics["warmup_rows"] == 0
    y15 = metrics["by_year"]["2015"]
    y16 = metrics["by_year"]["2016"]
    full = metrics["full"]
    assert y15["trading_days"] == 3 and y16["trading_days"] == 5
    assert y15["start_nav"] == 1.0
    assert y16["start_nav"] == pytest.approx(y15["end_nav"])
    assert y16["start_date"] == _iso(dates[3])
    # 相邻年收益首尾相接 = 全期收益
    assert (1.0 + y15["total_return"]) * (1.0 + y16["total_return"]) - 1.0 == pytest.approx(
        full["total_return"]
    )
    assert full["total_return"] == pytest.approx(1.2930301 - 1.0)
    # 2016 年内的回撤：期初参考 = 2015 年末 1.1940301，从 1/4 的 0.8970301 起算
    assert y16["max_drawdown"] == pytest.approx(89703.01 / 119403.01 - 1.0)
    assert y16["max_drawdown_peak_date"] == "2015-12-31"
    assert y16["max_drawdown_trough_date"] == "2016-01-04"
    assert y16["max_drawdown_recovery_date"] == "2016-01-07"
    # 2015 年回撤：首日成本造成 -0.397%
    assert y15["max_drawdown"] == pytest.approx(99603.01 / 100000.0 - 1.0)
    assert y15["max_drawdown_peak_date"] == "2015-12-29"
    assert y15["max_drawdown_trough_date"] == "2015-12-29"
    # 成本按成交日归年；交易笔数按执行日归年
    assert y15["total_cost"] == pytest.approx(396.99)
    assert y16["total_cost"] == pytest.approx(0.0)
    assert y15["counts"]["buys"] == 1 and y16["counts"]["buys"] == 0
    assert sum(y["trading_days"] for y in (y15, y16)) == full["trading_days"] == 8
    assert y15["volatility"] is not None and y16["volatility"] is not None


def test_study_years_listed_in_long_span_with_stress_years_present():
    dates = pd.date_range("2010-01-01", "2022-12-01", freq="BMS")  # 156 个月度行
    assert len(dates) == 156
    closes = [100.0] * len(dates)
    index, breadth, etf = build_frames(closes, etf_closes=[4.0] * len(dates), dates=dates)
    result = run_risk_overlay(
        index,
        breadth,
        etf,
        only_ret1d_config(),
        start_date="2015-01-01",
        end_date="2022-12-01",
        mode="reduce_clear",
    )
    metrics = result.metrics
    assert metrics["warmup_rows"] == 60
    assert metrics["study_start_date"] == "2015-01-01"
    assert metrics["study_end_date"] == "2022-12-01"
    assert metrics["years"] == [2015, 2016, 2017, 2018, 2019, 2020, 2021, 2022]
    assert metrics["study_years"] == [2015, 2016, 2018, 2022]
    assert list(metrics["by_year"]) == ["2015", "2016", "2017", "2018", "2019", "2020", "2021", "2022"]
    for year in metrics["years"]:
        assert metrics["by_year"][str(year)]["trading_days"] == 12
    full = metrics["full"]
    assert full["trading_days"] == 96
    assert sum(metrics["by_year"][str(y)]["trading_days"] for y in metrics["years"]) == 96
    # 全部 normal：首日初始买入 24900 股后不变；总成本仅首日 399.396；flat 价格下总收益=-成本/本金
    assert full["total_cost"] == pytest.approx(399.396)
    assert full["total_return"] == pytest.approx(-399.396 / 100000.0)
    assert full["max_drawdown"] == pytest.approx(-399.396 / 100000.0)
    assert metrics["by_year"]["2015"]["total_return"] == pytest.approx(-399.396 / 100000.0)
    assert metrics["by_year"]["2016"]["total_return"] == pytest.approx(0.0)
    assert metrics["by_year"]["2016"]["max_drawdown"] == pytest.approx(0.0)
    assert metrics["counts"]["episodes"] == 0
    # 全期收益 = 各年复利
    compounded = 1.0
    for year in metrics["years"]:
        compounded *= 1.0 + metrics["by_year"][str(year)]["total_return"]
    assert compounded - 1.0 == pytest.approx(full["total_return"])


# --------------------------------------------------------------------------- JSON / compare / summary


def test_result_to_dict_is_json_safe_and_shape():
    result, dates = run_overlay(scenario_b_closes())
    payload = result_to_dict(result)
    assert set(payload) == {"mode", "metrics", "trades", "episodes", "daily"}
    assert payload["mode"] == "reduce_clear"
    text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    assert "NaN" not in text and "Infinity" not in text
    daily = payload["daily"]
    assert len(daily) == len(result.daily) == 80
    assert all(isinstance(record["date"], str) and len(record["date"]) == 10 for record in daily)
    by_date = {record["date"]: record for record in daily}
    row61 = by_date[_iso(dates[61])]
    assert row61["risk_state"] == "reduce"
    assert row61["trigger_reasons"] == ["ret_1d"]
    assert row61["order_status"] == "none"
    assert row61["shares"] == 24900
    row62 = by_date[_iso(dates[62])]
    assert row62["risk_state"] == "clear"
    assert row62["order_side"] == "sell" and row62["order_status"] == "filled"
    assert row62["order_reason"] == "risk_reduce"
    assert row62["order_intended_shares"] == 12500 and row62["order_shares"] == 12500
    row63 = by_date[_iso(dates[63])]
    assert row63["order_reason"] == "risk_clear" and row63["order_shares"] == 12400
    assert row63["exposure_state"] == "clear" and row63["target_exposure"] == 0.0
    # trades/episodes/metrics 单独也 JSON 可序列化
    for part in (result.trades, result.episodes, result.metrics):
        json.dumps(part, ensure_ascii=False, allow_nan=False)
    # 副本独立：改 payload 不影响 result
    payload["trades"][0]["shares"] = 1
    assert result.trades[0]["shares"] == 24900


def test_result_to_dict_buy_hold_and_invalid_input():
    result, _ = run_bh([10.0, 12.0, 9.0, 11.0], etf_opens=[10.0, 10.0, 12.0, 9.0])
    payload = result_to_dict(result)
    assert payload["mode"] == "buy_hold"
    assert payload["episodes"] == []
    assert all("trigger_reasons" not in record for record in payload["daily"])
    json.dumps(payload, ensure_ascii=False, allow_nan=False)
    with pytest.raises(ValueError, match="RiskOverlayResult"):
        result_to_dict({"mode": "buy_hold"})  # type: ignore[arg-type]


def test_compare_default_modes_returns_json_safe_consistent_dict():
    result, dates = run_overlay(scenario_b_closes())
    index, breadth, etf = build_frames(scenario_b_closes())
    cfg = only_ret1d_config()
    comparison = compare_risk_study(
        index, breadth, etf, cfg, start_date=dates[60], end_date=dates[-1]
    )
    assert set(comparison) == {"meta", "results"}
    meta = comparison["meta"]
    assert meta["modes"] == ["buy_hold", "reduce_clear", "clear_only"]
    assert meta["start_date"] == _iso(dates[60]) and meta["end_date"] == _iso(dates[-1])
    assert meta["study_start_date"] == _iso(dates[60])
    assert meta["study_end_date"] == _iso(dates[-1])
    assert meta["trading_days"] == 80
    assert meta["warmup_rows"] == 60  # 取 overlay 的预热行数（不是 buy_hold 的 0）
    assert meta["initial_capital"] == 100000.0
    assert meta["config"] == risk_config_to_dict(cfg)
    assert meta["cost_params"]["commission_rate"] == DEFAULT_PARAMS.commission_rate
    assert meta["cost_params"]["stamp_duty_rate"] == DEFAULT_PARAMS.stamp_duty_rate
    assert meta["cost_params"]["cash_yield"] == 0.0
    assert list(comparison["results"]) == ["buy_hold", "reduce_clear", "clear_only"]
    for mode, payload in comparison["results"].items():
        assert payload["mode"] == mode
        assert payload["metrics"]["mode"] == mode
        assert len(payload["daily"]) == 80
        assert payload["daily"][0]["date"] == _iso(dates[60])
    assert comparison["results"]["reduce_clear"]["metrics"]["full"]["counts"]["episodes"] == 2
    assert comparison["results"]["clear_only"]["metrics"]["full"]["counts"]["triggers"] == {
        "reduce": 0, "clear": 1, "total": 1,
    }
    assert comparison["results"]["buy_hold"]["episodes"] == []
    assert comparison["results"]["buy_hold"]["metrics"]["full"]["counts"]["episodes"] == 0
    # 三个模式同日期集；buy_hold 买入 4.0 首日（ETF 恒价 4.0）与 reduce_clear 首日初始买入相同
    assert comparison["results"]["buy_hold"]["daily"][0]["shares"] == 24900
    text = json.dumps(comparison, ensure_ascii=False, allow_nan=False)
    assert "NaN" not in text and "Infinity" not in text
    for payload in comparison["results"].values():
        json.dumps(payload["metrics"], allow_nan=False)
        json.dumps(payload["episodes"], allow_nan=False)


def test_compare_subset_modes_and_initial_capital():
    closes = scenario_b_closes()
    index, breadth, etf = build_frames(closes)
    dates = pd.DatetimeIndex(index["date"])
    cfg = only_ret1d_config()
    subset = compare_risk_study(
        index, breadth, etf, cfg, start_date=dates[60], end_date=dates[-1],
        modes=("clear_only", "buy_hold"),
    )
    assert list(subset["results"]) == ["clear_only", "buy_hold"]
    assert subset["meta"]["modes"] == ["clear_only", "buy_hold"]
    only_overlay = compare_risk_study(
        index, breadth, etf, cfg, start_date=dates[60], end_date=dates[-1],
        modes=("reduce_clear",),
    )
    assert list(only_overlay["results"]) == ["reduce_clear"]
    assert only_overlay["meta"]["warmup_rows"] == 60
    scaled = compare_risk_study(
        index, breadth, etf, cfg, start_date=dates[60], end_date=dates[-1],
        modes=("buy_hold", "reduce_clear"), initial_capital=200000.0,
    )
    assert scaled["meta"]["initial_capital"] == 200000.0
    for mode in ("buy_hold", "reduce_clear"):
        m = scaled["results"][mode]["metrics"]
        assert m["initial_capital"] == 200000.0
        assert m["full"]["start_equity"] == pytest.approx(200000.0)
        assert m["full"]["end_equity"] == pytest.approx(
            200000.0 + (scaled["results"][mode]["metrics"]["full"]["end_nav"] - 1.0) * 200000.0
        )
    # buy_hold 的 shares 不随本金线性（整手），但收益/成本口径仍自洽
    assert scaled["results"]["buy_hold"]["metrics"]["full"]["total_cost"] > 396.99


def test_compare_rejects_invalid_modes():
    index, breadth, etf = build_frames(scenario_a_closes())
    cfg = only_ret1d_config()
    dates = pd.DatetimeIndex(index["date"])
    kwargs: dict[str, Any] = {"start_date": dates[60], "end_date": dates[-1]}
    with pytest.raises(ValueError, match="modes 不能为空"):
        compare_risk_study(index, breadth, etf, cfg, modes=(), **kwargs)
    with pytest.raises(ValueError, match="未知 mode"):
        compare_risk_study(index, breadth, etf, cfg, modes=("reduce_clear", "bogus"), **kwargs)
    with pytest.raises(ValueError, match="重复"):
        compare_risk_study(index, breadth, etf, cfg, modes=("buy_hold", "buy_hold"), **kwargs)
    with pytest.raises(ValueError, match="modes"):
        compare_risk_study(index, breadth, etf, cfg, modes="buy_hold", **kwargs)
    with pytest.raises(ValueError, match="config 必须是 RiskConfig"):
        compare_risk_study(index, breadth, etf, None, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="initial_capital"):
        compare_risk_study(index, breadth, etf, cfg, initial_capital=-1, **kwargs)


def test_compare_rejects_calendar_mismatch_between_modes():
    closes = scenario_a_closes()
    index, breadth, etf = build_frames(closes)
    dates = pd.DatetimeIndex(index["date"])
    # ETF 多出一个不在指数日历里的日期 → buy_hold 会包含它，overlay 会忽略它 → 日历不一致
    extra_date = dates[70] + pd.Timedelta(hours=12)
    extra = pd.DataFrame(
        {
            "date": [extra_date],
            "open": [4.0],
            "close": [4.0],
            "prev_close": [4.0],
            "volume": [1000.0],
            "tradestatus": [1],
        }
    )
    etf_extra = pd.concat([etf, extra], ignore_index=True).sort_values("date").reset_index(drop=True)
    with pytest.raises(ValueError, match="交易日历不一致"):
        compare_risk_study(
            index, breadth, etf_extra, only_ret1d_config(),
            start_date=dates[60], end_date=dates[-1],
        )
    # 单独 run_buy_hold 只用自己的 ETF 日历（会多 1 天），overlay 忽略额外日期
    bh = run_buy_hold(etf_extra, start_date=dates[60], end_date=dates[-1])
    assert len(bh.daily) == 81
    overlay = run_risk_overlay(
        index, breadth, etf_extra, only_ret1d_config(),
        start_date=dates[60], end_date=dates[-1],
    )
    assert len(overlay.daily) == 80


def test_format_summary_contains_modes_full_and_yearly_rows():
    index, breadth, etf = build_frames(scenario_a_closes())
    dates = pd.DatetimeIndex(index["date"])
    comparison = compare_risk_study(
        index, breadth, etf, only_ret1d_config(), start_date=dates[60], end_date=dates[-1]
    )
    text = format_summary(comparison)
    assert "510300" in text and "sh000001" in text
    assert "== buy_hold ==" in text and "== reduce_clear ==" in text and "== clear_only ==" in text
    assert _iso(dates[60]) in text and _iso(dates[-1]) in text
    assert "全期" in text and "最大回撤" in text and "漏触发" in text and "whipsaw" in text
    assert "2024" in text
    assert "reduce 触发原因" in text and "clear 触发原因" in text
    assert "漏触发(ATH周期)" in text and "漏触发(局部摆动)" in text
    assert "起始：" in text and "部分年" in text
    # 数字格式：百分比与千分位金额
    assert "%" in text
    assert "399.40" in text  # buy_hold 成本（399.396）
    assert "1,045.88" in text  # reduce_clear 成本（1045.884）


# --------------------------------------------------------------------------- 输入校验


def test_overlay_rejects_bad_top_level_arguments():
    closes = [100.0] * 70
    index, breadth, etf = build_frames(closes)
    dates = pd.DatetimeIndex(index["date"])
    cfg = only_ret1d_config()
    kw: dict[str, Any] = {"start_date": dates[60], "end_date": dates[69]}
    with pytest.raises(ValueError, match="index 必须是 pandas DataFrame"):
        run_risk_overlay([1, 2], breadth, etf, cfg, **kw)
    with pytest.raises(ValueError, match="breadth 必须是 pandas DataFrame"):
        run_risk_overlay(index, None, etf, cfg, **kw)
    with pytest.raises(ValueError, match="etf 必须是 pandas DataFrame"):
        run_risk_overlay(index, breadth, [1], cfg, **kw)
    with pytest.raises(ValueError, match="config 必须是 RiskConfig"):
        run_risk_overlay(index, breadth, etf, None, **kw)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="config 必须是 RiskConfig"):
        run_risk_overlay(index, breadth, etf, {"mode": "x"}, **kw)  # type: ignore[arg-type]
    for bad_mode in ("buy_hold", "risk_overlay", "", "REDUCE_CLEAR", None):
        with pytest.raises(ValueError, match="mode"):
            run_risk_overlay(index, breadth, etf, cfg, mode=bad_mode, **kw)  # type: ignore[arg-type]
    for bad_cap in (0, -1, -100000.0, float("nan"), float("inf"), True, False, "100000", None):
        with pytest.raises(ValueError, match="initial_capital"):
            run_risk_overlay(index, breadth, etf, cfg, initial_capital=bad_cap, **kw)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="start_date"):
        run_risk_overlay(index, breadth, etf, cfg, start_date="not-a-date", end_date=dates[69])
    with pytest.raises(ValueError, match="end_date"):
        run_risk_overlay(index, breadth, etf, cfg, start_date=dates[60], end_date=None)
    with pytest.raises(ValueError, match="start_date 晚于 end_date"):
        run_risk_overlay(index, breadth, etf, cfg, start_date=dates[69], end_date=dates[60])
    for bad_date in (20240102, True, 1.5):
        with pytest.raises(ValueError, match="start_date"):
            run_risk_overlay(index, breadth, etf, cfg, start_date=bad_date, end_date=dates[69])


def test_overlay_accepts_compact_and_timestamp_dates_and_normalizes():
    index, breadth, etf = build_frames(scenario_a_closes())
    dates = pd.DatetimeIndex(index["date"])
    cfg = only_ret1d_config()
    by_compact = run_risk_overlay(
        index, breadth, etf, cfg,
        start_date=dates[60].strftime("%Y%m%d"), end_date=dates[-1].strftime("%Y%m%d"),
    )
    by_text = run_risk_overlay(
        index, breadth, etf, cfg,
        start_date=dates[60].strftime("%Y-%m-%d"), end_date=dates[-1].strftime("%Y-%m-%d"),
    )
    by_ts = run_risk_overlay(index, breadth, etf, cfg, start_date=dates[60], end_date=dates[-1])
    pd.testing.assert_frame_equal(by_compact.daily, by_text.daily)
    pd.testing.assert_frame_equal(by_text.daily, by_ts.daily)
    assert by_ts.metrics["start_date"] == _iso(dates[60])
    assert by_ts.metrics["end_date"] == _iso(dates[-1])
    # 周末/节假日边界：请求 start=周六、end=周末后 → 归一到区间内首/末交易日，7 天内容差
    requested_start = dates[60] - pd.Timedelta(days=3)
    requested_end = dates[69] + pd.Timedelta(days=2)
    in_window = np.flatnonzero((dates >= requested_start) & (dates <= requested_end))
    first_idx, last_idx = int(in_window[0]), int(in_window[-1])
    assert first_idx < 60 and last_idx > 69  # 起点前移 3 天跨到更早交易日；终点后移 2 天跨到更晚交易日
    shifted = run_risk_overlay(
        index, breadth, etf, cfg, start_date=requested_start, end_date=requested_end
    )
    assert shifted.metrics["start_date"] == _iso(requested_start)
    assert shifted.metrics["end_date"] == _iso(requested_end)
    assert shifted.metrics["study_start_date"] == _iso(dates[first_idx])
    assert shifted.metrics["study_end_date"] == _iso(dates[last_idx])
    pd.testing.assert_frame_equal(
        shifted.daily.reset_index(drop=True),
        run_risk_overlay(index, breadth, etf, cfg, start_date=dates[first_idx], end_date=dates[last_idx]).daily,
    )


def test_overlay_rejects_missing_columns_and_empty_frames():
    index, breadth, etf = build_frames([100.0] * 70)
    dates = pd.DatetimeIndex(index["date"])
    cfg = only_ret1d_config()
    kw: dict[str, Any] = {"start_date": dates[60], "end_date": dates[69]}
    with pytest.raises(ValueError, match="index 缺少必需列"):
        run_risk_overlay(index.drop(columns=["market_close"]), breadth, etf, cfg, **kw)
    with pytest.raises(ValueError, match="index 缺少必需列"):
        run_risk_overlay(index.drop(columns=["date"]), breadth, etf, cfg, **kw)
    for column in ("up_count", "limit_down_count", "total", "date"):
        with pytest.raises(ValueError, match="breadth 缺少必需列"):
            run_risk_overlay(index, breadth.drop(columns=[column]), etf, cfg, **kw)
    for column in ("date", "open", "close", "prev_close", "volume"):
        with pytest.raises(ValueError, match="etf 缺少必需列"):
            run_risk_overlay(index, breadth, etf.drop(columns=[column]), cfg, **kw)
    with pytest.raises(ValueError, match="index 不能为空"):
        run_risk_overlay(index.iloc[0:0], breadth, etf, cfg, **kw)
    with pytest.raises(ValueError, match="breadth 不能为空"):
        run_risk_overlay(index, breadth.iloc[0:0], etf, cfg, **kw)
    with pytest.raises(ValueError, match="etf 不能为空"):
        run_risk_overlay(index, breadth, etf.iloc[0:0], cfg, **kw)
    # tradestatus 列可缺省（按 volume 判断停牌）
    result = run_risk_overlay(index, breadth, etf.drop(columns=["tradestatus"]), cfg, **kw)
    assert len(result.daily) == 10
    assert result.daily["shares"].iloc[0] == 24900


def test_overlay_rejects_bad_index_and_breadth_data():
    index, breadth, etf = build_frames([100.0] * 70)
    dates = pd.DatetimeIndex(index["date"])
    cfg = only_ret1d_config()
    kw: dict[str, Any] = {"start_date": dates[60], "end_date": dates[69]}

    bad = index.copy()
    bad.loc[1, "date"] = bad.loc[0, "date"]
    with pytest.raises(ValueError, match="index 的 date 存在重复日期"):
        run_risk_overlay(bad, breadth, etf, cfg, **kw)

    bad = index.copy()
    bad.loc[1, "date"], bad.loc[2, "date"] = dates[2], dates[1]
    with pytest.raises(ValueError, match="index 的 date 必须按升序排列"):
        run_risk_overlay(bad, breadth, etf, cfg, **kw)

    bad = index.copy()
    bad["date"] = range(len(bad))
    with pytest.raises(ValueError, match="index 的 date 列必须是日期或日期字符串"):
        run_risk_overlay(bad, breadth, etf, cfg, **kw)

    # 预热完成后 NaN → 风控内核硬失败
    bad = index.copy()
    bad.loc[65, "market_close"] = np.nan
    with pytest.raises(ValueError, match="风控指标"):
        run_risk_overlay(bad, breadth, etf, cfg, **kw)

    bad = index.copy()
    bad.loc[65, "market_close"] = 0.0
    with pytest.raises(ValueError, match="market_close"):
        run_risk_overlay(bad, breadth, etf, cfg, **kw)

    # breadth 缺行（指数交易日无广度行）
    bad_breadth = breadth.drop(index=65).reset_index(drop=True)
    with pytest.raises(ValueError, match="breadth 缺少 index 交易日"):
        run_risk_overlay(index, bad_breadth, etf, cfg, **kw)

    # breadth 非法 total（即使在预热期也硬失败）
    bad_breadth = breadth.copy()
    bad_breadth.loc[10, "total"] = 0
    with pytest.raises(ValueError, match="total"):
        run_risk_overlay(index, bad_breadth, etf, cfg, **kw)

    bad_breadth = breadth.copy()
    bad_breadth.loc[10, "total"] = np.nan
    with pytest.raises(ValueError, match="total"):
        run_risk_overlay(index, bad_breadth, etf, cfg, **kw)

    bad_breadth = breadth.copy()
    bad_breadth["date"] = bad_breadth["date"].iloc[::-1].to_numpy()
    with pytest.raises(ValueError, match="breadth 的 date 必须按升序排列"):
        run_risk_overlay(index, bad_breadth, etf, cfg, **kw)


def test_overlay_sample_length_checked_before_risk_frame():
    index, breadth, etf = build_frames([100.0] * 59)
    cfg = only_ret1d_config()
    with pytest.raises(ValueError, match="样本长度不足"):
        run_risk_overlay(
            index, breadth, etf, cfg,
            start_date=index["date"].iloc[0], end_date=index["date"].iloc[-1],
        )
    # warmup_days=65 时 64 行不足
    index64, breadth64, etf64 = build_frames([100.0] * 64)
    with pytest.raises(ValueError, match="样本长度不足"):
        run_risk_overlay(
            index64, breadth64, etf64, only_ret1d_config(warmup_days=65),
            start_date=index64["date"].iloc[0], end_date=index64["date"].iloc[-1],
        )


def test_overlay_coverage_errors_and_empty_window():
    index, breadth, etf = build_frames([100.0] * 70)
    dates = pd.DatetimeIndex(index["date"])
    cfg = only_ret1d_config()
    # 起点超出数据覆盖 7 天以上
    with pytest.raises(ValueError, match="index 未覆盖请求区间"):
        run_risk_overlay(
            index, breadth, etf, cfg,
            start_date=dates[0] - pd.Timedelta(days=10), end_date=dates[69],
        )
    # 终点超出数据覆盖 7 天以上
    with pytest.raises(ValueError, match="index 未覆盖请求区间"):
        run_risk_overlay(
            index, breadth, etf, cfg,
            start_date=dates[60], end_date=dates[69] + pd.Timedelta(days=10),
        )
    # 区间内没有指数交易日
    with pytest.raises(ValueError, match="没有交易日"):
        run_risk_overlay(
            index, breadth, etf, cfg,
            start_date=dates[69] + pd.Timedelta(days=1),
            end_date=dates[69] + pd.Timedelta(days=5),
        )
    # 容差边界：+7 天可、+8 天不可（起点）
    start_plus7 = dates[0] - pd.Timedelta(days=7)
    assert run_risk_overlay(
        index, breadth, etf, cfg, start_date=start_plus7, end_date=dates[69]
    ).metrics["study_start_date"] == _iso(dates[0])
    with pytest.raises(ValueError, match="index 未覆盖请求区间"):
        run_risk_overlay(
            index, breadth, etf, cfg,
            start_date=dates[0] - pd.Timedelta(days=8), end_date=dates[69],
        )
    end_minus7 = dates[69] + pd.Timedelta(days=7)
    assert run_risk_overlay(
        index, breadth, etf, cfg, start_date=dates[60], end_date=end_minus7
    ).metrics["study_end_date"] == _iso(dates[69])
    with pytest.raises(ValueError, match="index 未覆盖请求区间"):
        run_risk_overlay(
            index, breadth, etf, cfg,
            start_date=dates[60], end_date=dates[69] + pd.Timedelta(days=8),
        )


def test_overlay_etf_missing_row_coverage_and_bad_prices():
    closes = scenario_c_closes()
    index, breadth, etf = build_frames(closes)
    dates = pd.DatetimeIndex(index["date"])
    cfg = only_ret1d_config()
    kw: dict[str, Any] = {"start_date": dates[60], "end_date": dates[-1]}

    # 缺行（窗口内某指数交易日无 ETF 行）→ 硬失败，不当作停牌
    dropped = etf.drop(index=65).reset_index(drop=True)
    with pytest.raises(ValueError, match="etf 缺少指数交易日行"):
        run_risk_overlay(index, breadth, dropped, cfg, **kw)
    with pytest.raises(ValueError, match="etf 缺少指数交易日行"):
        compare_risk_study(index, breadth, dropped, cfg, **kw)

    # 覆盖不足（尾部缺 10 天）
    short = etf.iloc[:-10].reset_index(drop=True)
    with pytest.raises(ValueError, match="etf 未覆盖请求区间"):
        run_risk_overlay(index, breadth, short, cfg, **kw)

    # 首部覆盖不足
    late = etf.iloc[70:].reset_index(drop=True)  # 首个窗口内 ETF 行 = dates[70]（start+10 天）> +7
    with pytest.raises(ValueError, match="etf 未覆盖请求区间"):
        run_risk_overlay(index, breadth, late, cfg, **kw)

    for bad_value in (0.0, -1.0, float("nan"), float("inf")):
        bad = etf.copy()
        bad.loc[62, "open"] = bad_value
        with pytest.raises(ValueError, match="open 列必须为有限正数"):
            run_risk_overlay(index, breadth, bad, cfg, **kw)
        bad = etf.copy()
        bad.loc[62, "close"] = bad_value
        with pytest.raises(ValueError, match="close 列必须为有限正数"):
            run_risk_overlay(index, breadth, bad, cfg, **kw)
        bad = etf.copy()
        bad.loc[62, "prev_close"] = bad_value
        with pytest.raises(ValueError, match="prev_close 列必须为有限正数"):
            run_risk_overlay(index, breadth, bad, cfg, **kw)
    # 非法 volume（负/inf）硬失败；NaN 是合法停牌（见其它测试）
    for bad_value in (-1.0, float("inf")):
        bad = etf.copy()
        bad.loc[62, "volume"] = bad_value
        with pytest.raises(ValueError, match="volume 列必须为有限"):
            run_risk_overlay(index, breadth, bad, cfg, **kw)
    # 非法 tradestatus
    for bad_value in (2, -1, 0.5, np.nan):
        bad = etf.copy()
        bad["tradestatus"] = bad["tradestatus"].astype("float64")
        bad.loc[62, "tradestatus"] = bad_value
        with pytest.raises(ValueError, match="tradestatus 列必须为 0/1"):
            run_risk_overlay(index, breadth, bad, cfg, **kw)
    bad = etf.copy()
    bad["tradestatus"] = ["1"] * len(bad)
    with pytest.raises(ValueError, match="tradestatus 列必须是数值 dtype"):
        run_risk_overlay(index, breadth, bad, cfg, **kw)
    # 字符串/布尔价格列
    bad = etf.copy()
    bad["open"] = ["4.0"] * len(bad)
    with pytest.raises(ValueError, match="open 列必须是数值 dtype"):
        run_risk_overlay(index, breadth, bad, cfg, **kw)
    bad = etf.copy()
    bad["volume"] = [True] * len(bad)
    with pytest.raises(ValueError, match="volume 列必须是数值 dtype"):
        run_risk_overlay(index, breadth, bad, cfg, **kw)
    # ETF 日期重复/逆序/数值 date
    bad = etf.copy()
    bad.loc[1, "date"] = bad.loc[0, "date"]
    with pytest.raises(ValueError, match="etf 的 date 存在重复日期"):
        run_risk_overlay(index, breadth, bad, cfg, **kw)
    bad = etf.copy()
    bad.loc[61, "date"], bad.loc[62, "date"] = bad.loc[62, "date"], bad.loc[61, "date"]
    with pytest.raises(ValueError, match="etf 的 date 必须按升序排列"):
        run_risk_overlay(index, breadth, bad, cfg, **kw)
    bad = etf.copy()
    bad["date"] = range(len(bad))
    with pytest.raises(ValueError, match="etf 的 date 列必须是日期或日期字符串"):
        run_risk_overlay(index, breadth, bad, cfg, **kw)


def test_buy_hold_validation_and_coverage():
    etf = make_etf([4.0] * 70)
    dates = pd.DatetimeIndex(etf["date"])
    kw: dict[str, Any] = {"start_date": dates[0], "end_date": dates[-1]}
    with pytest.raises(ValueError, match="etf 必须是 pandas DataFrame"):
        run_buy_hold([1, 2], **kw)
    with pytest.raises(ValueError, match="etf 不能为空"):
        run_buy_hold(etf.iloc[0:0], **kw)
    with pytest.raises(ValueError, match="etf 缺少必需列"):
        run_buy_hold(etf.drop(columns=["open"]), **kw)
    with pytest.raises(ValueError, match="initial_capital"):
        run_buy_hold(etf, initial_capital=0, **kw)
    with pytest.raises(ValueError, match="start_date 晚于 end_date"):
        run_buy_hold(etf, start_date=dates[5], end_date=dates[0])
    with pytest.raises(ValueError, match="etf 未覆盖请求区间"):
        run_buy_hold(etf.iloc[:-10], start_date=dates[0], end_date=dates[-1])
    with pytest.raises(ValueError, match="etf 未覆盖请求区间"):
        run_buy_hold(etf, start_date=dates[0] - pd.Timedelta(days=10), end_date=dates[-1])
    with pytest.raises(ValueError, match="没有任何交易日"):
        run_buy_hold(etf, start_date=dates[-1] + pd.Timedelta(days=1), end_date=dates[-1] + pd.Timedelta(days=3))
    bad = etf.copy()
    bad.loc[3, "close"] = np.nan
    with pytest.raises(ValueError, match="close 列必须为有限正数"):
        run_buy_hold(bad, **kw)
    bad = etf.copy()
    bad.loc[3, "open"] = -5.0
    with pytest.raises(ValueError, match="open 列必须为有限正数"):
        run_buy_hold(bad, **kw)
    # 区间裁剪：只取子区间
    result = run_buy_hold(etf, start_date=dates[10], end_date=dates[20])
    assert list(result.daily["date"]) == list(dates[10:21])
    assert result.metrics["full"]["trading_days"] == 11
    assert result.metrics["study_start_date"] == _iso(dates[10])


# --------------------------------------------------------------------------- CLI

_FIXTURE_CACHE_FILES = None


def _write_cache_fixture(root: Path) -> dict[str, Any]:
    """写一份 2014-01-02..2025-03-31 的合成缓存：2015-06-19 单日 -6% 触发默认 clear。"""
    dates = pd.bdate_range("2014-01-02", "2025-03-31")
    closes = np.full(len(dates), 100.0)
    trigger_pos = int(dates.get_loc(pd.Timestamp("2015-06-19")))
    closes[trigger_pos:] = 94.0
    prev = np.concatenate([[closes[0]], closes[:-1]])

    index = pd.DataFrame(
        {
            "date": dates,
            "open": closes,
            "high": closes,
            "low": closes,
            "close": closes,
            "volume": np.full(len(dates), 1.0e9),
            "prev_close": prev,
            "source": "baostock",
            "snapshot_date": pd.Timestamp("2026-12-21"),
            "adjust_available": True,
            "is_st": False,
        }
    )
    index_root = root / "index_root"
    (index_root / "index").mkdir(parents=True)
    index.to_csv(index_root / "index" / "sh000001.csv", index=False, encoding="utf-8")

    etf = pd.DataFrame(
        {
            "date": dates,
            "open": np.full(len(dates), 4.0),
            "high": np.full(len(dates), 4.0),
            "low": np.full(len(dates), 4.0),
            "close": np.full(len(dates), 4.0),
            "prev_close": np.full(len(dates), 4.0),
            "volume": np.full(len(dates), 1000.0),
            "amount": np.full(len(dates), 4000.0),
            "tradestatus": np.ones(len(dates), dtype=int),
            "source": "baostock",
            "snapshot_date": pd.Timestamp("2026-12-21"),
        }
    )
    etf_root = root / "etf_root"
    etf_root.mkdir()
    etf.to_csv(etf_root / "sh510300.csv", index=False, encoding="utf-8")

    breadth = pd.DataFrame(
        {
            "date": dates,
            "up_count": 500,
            "limit_down_count": 0,
            "total": 1000,
        }
    )
    breadth_path = root / "breadth.csv"
    breadth.to_csv(breadth_path, index=False, encoding="utf-8")
    return {
        "index_root": index_root,
        "etf_root": etf_root,
        "breadth": breadth_path,
        "dates": dates,
        "closes": closes,
    }


def _cache_cli_args(fixture: dict[str, Any], *extra: str) -> list[str]:
    return [
        "--start", "20150105",
        "--end", "20250331",
        "--source", "cache",
        "--index-cache-dir", str(fixture["index_root"]),
        "--etf-cache-dir", str(fixture["etf_root"]),
        "--breadth", str(fixture["breadth"]),
        *extra,
    ]


def test_cli_cache_mode_end_to_end_and_json_out(tmp_path, capsys):
    fixture = _write_cache_fixture(tmp_path)
    out = tmp_path / "nested" / "risk_study.json"
    rc = main(_cache_cli_args(fixture, "--json-out", str(out)))
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert out.is_file()
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert set(payload) == {"meta", "results"}
    meta = payload["meta"]
    assert meta["modes"] == ["buy_hold", "reduce_clear", "clear_only"]
    assert meta["start_date"] == "2015-01-05"
    assert meta["end_date"] == "2025-03-31"
    assert meta["study_start_date"] == "2015-01-05"
    assert meta["study_end_date"] == "2025-03-31"
    fixture_dates = fixture["dates"]
    window_mask = (fixture_dates >= pd.Timestamp("2015-01-05")) & (
        fixture_dates <= pd.Timestamp("2025-03-31")
    )
    expected_days = int(window_mask.sum())
    expected_warmup = int((fixture_dates < pd.Timestamp("2015-01-05")).sum())
    assert meta["trading_days"] == expected_days
    assert meta["warmup_rows"] == expected_warmup  # 2014 预热行（2014-01-02..2014-12-31）
    assert meta["initial_capital"] == 100000.0
    assert meta["study_years"] == [2015, 2016, 2018, 2022]
    assert meta["config"]["reduce"]["ret_1d_max"] == -0.03
    assert meta["cost_params"]["cash_yield"] == 0.0
    results = payload["results"]
    assert list(results) == ["buy_hold", "reduce_clear", "clear_only"]
    bh = results["buy_hold"]
    assert len(bh["trades"]) == 1
    assert bh["trades"][0]["date"] == "2015-01-05"
    assert bh["trades"][0]["reason"] == "initial_buy" and bh["trades"][0]["shares"] == 24900
    rc_result = results["reduce_clear"]
    trade_rows = [
        (t["date"], t["side"], t["reason"], t["status"], t["shares"])
        for t in rc_result["trades"]
    ]
    assert trade_rows == [
        ("2015-01-05", "buy", "initial_buy", "filled", 24900),
        ("2015-06-22", "sell", "risk_clear", "filled", 24900),
    ]
    # 2015-06-19 收盘 -6% → clear；次一交易日 2015-06-22 开盘清仓
    eps = rc_result["episodes"]
    assert len(eps) == 1
    assert eps[0]["level"] == "clear" and eps[0]["entry_date"] == "2015-06-19"
    assert eps[0]["prev_state"] == "normal"
    assert eps[0]["trigger_reasons"] == ["ret_1d"]
    assert eps[0]["exit_reason"] == "end_of_data"
    assert eps[0]["fwd_20d_index"] == pytest.approx(0.0)  # 之后持平 94
    assert eps[0]["false_trigger_20d"] is False
    assert eps[0]["effective_trigger_20d"] is False
    assert eps[0]["no_stress_20d"] is True  # ETF 恒价
    rc_counts = rc_result["metrics"]["counts"]
    assert rc_counts["triggers"] == {"reduce": 0, "clear": 1, "total": 1}
    assert rc_counts["buys"] == 1 and rc_counts["sells"] == 1
    assert rc_counts["trades_expired"] == 0
    assert rc_counts["missed_drawdown_count"] == 0
    assert rc_counts["insufficient_days"] == 0
    assert rc_result["metrics"]["full"]["end_equity"] == pytest.approx(99151.408, abs=1e-6)
    assert rc_result["metrics"]["by_year"]["2015"]["counts"]["triggers"]["clear"] == 1
    assert rc_result["metrics"]["by_year"]["2019"]["total_return"] == pytest.approx(0.0)
    # clear_only 与 reduce_clear 在该合成路径上交易相同（未出现 reduce 状态）
    assert results["clear_only"]["trades"] == rc_result["trades"]
    # 逐日长度 + 日期串 + JSON 无 NaN
    assert len(rc_result["daily"]) == expected_days
    assert rc_result["daily"][0]["date"] == "2015-01-05"
    assert rc_result["daily"][1]["risk_state"] == "normal"
    assert rc_result["daily"][-1]["risk_state"] == "clear"
    text = out.read_text(encoding="utf-8")
    assert "NaN" not in text and "Infinity" not in text
    # 终端摘要
    out_text = captured.out
    assert "== buy_hold ==" in out_text and "== reduce_clear ==" in out_text and "== clear_only ==" in out_text
    assert "2015" in out_text and "2025" in out_text and "最大回撤" in out_text
    assert str(out) in out_text
    assert "起始：" in out_text and "部分年" in out_text
    assert "漏触发(ATH周期)" in out_text and "漏触发(局部摆动)" in out_text
    assert "2015-06-19" in json.dumps(eps)


def test_cli_cache_mode_subset_modes(tmp_path, capsys):
    fixture = _write_cache_fixture(tmp_path)
    out = tmp_path / "subset.json"
    rc = main(_cache_cli_args(fixture, "--modes", "buy_hold", "clear_only", "--json-out", str(out)))
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert list(payload["results"]) == ["buy_hold", "clear_only"]
    assert payload["meta"]["modes"] == ["buy_hold", "clear_only"]
    assert "== reduce_clear ==" not in captured.out
    assert "== clear_only ==" in captured.out


def test_cli_auto_mode_uses_fetchers_and_monkeypatch(tmp_path, capsys, monkeypatch):
    index, breadth, etf = build_frames(scenario_a_closes())
    dates = pd.DatetimeIndex(index["date"])
    calls: dict[str, Any] = {}

    def fake_fetch_daily(code, start, end, **kwargs):
        calls["index"] = {"code": code, "start": start, "end": end, **kwargs}
        return pd.DataFrame(
            {"date": index["date"], "close": index["market_close"], "open": index["market_close"]}
        )

    def fake_fetch_etf(code, start, end, **kwargs):
        calls["etf"] = {"code": code, "start": start, "end": end, **kwargs}
        return etf.copy()

    monkeypatch.setattr(risk_study.sources, "fetch_daily", fake_fetch_daily)
    monkeypatch.setattr(risk_study.fund_data, "fetch_etf_qfq_baostock", fake_fetch_etf)

    cfg_path = tmp_path / "risk_cfg.json"
    cfg_path.write_text(
        json.dumps(risk_config_to_dict(only_ret1d_config())), encoding="utf-8"
    )
    breadth_path = tmp_path / "breadth.csv"
    breadth.to_csv(breadth_path, index=False, encoding="utf-8")
    out = tmp_path / "auto.json"
    rc = main(
        [
            "--start", dates[60].strftime("%Y%m%d"),
            "--end", dates[139].strftime("%Y%m%d"),
            "--warmup-start", dates[0].strftime("%Y%m%d"),
            "--source", "auto",
            "--risk-config", str(cfg_path),
            "--breadth", str(breadth_path),
            "--index-cache-dir", str(tmp_path / "idx_cache"),
            "--etf-cache-dir", str(tmp_path / "etf_cache"),
            "--json-out", str(out),
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert calls["index"]["code"] == "sh000001"
    assert calls["index"]["asset"] == "index"
    assert calls["index"]["source"] == "auto"
    assert calls["index"]["cache_dir"] == str(tmp_path / "idx_cache")
    assert calls["index"]["validate"] is True
    assert calls["index"]["start"] == dates[0].strftime("%Y%m%d")
    assert calls["index"]["end"] == dates[139].strftime("%Y%m%d")
    assert calls["etf"]["code"] == "510300"
    assert calls["etf"]["cache_dir"] == str(tmp_path / "etf_cache")
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["meta"]["modes"] == ["buy_hold", "reduce_clear", "clear_only"]
    assert payload["meta"]["config"]["ma_window"] == 2
    assert payload["meta"]["warmup_rows"] == 60
    rc_result = payload["results"]["reduce_clear"]
    assert [t["reason"] for t in rc_result["trades"]] == [
        "initial_buy", "risk_reduce", "risk_recover", "risk_reduce",
    ]
    assert rc_result["metrics"]["full"]["counts"]["whipsaw_count"] == 1
    assert "== reduce_clear ==" in captured.out


def test_cli_error_paths_return_2_and_write_stderr(tmp_path, capsys):
    # 缺缓存 → 2，stderr 有错误信息，不抛 traceback
    rc = main(
        [
            "--start", "20150105", "--end", "20250331", "--source", "cache",
            "--index-cache-dir", str(tmp_path / "missing_index"),
            "--etf-cache-dir", str(tmp_path / "missing_etf"),
            "--breadth", str(tmp_path / "missing_breadth.csv"),
        ]
    )
    captured = capsys.readouterr()
    assert rc == 2
    assert "错误：" in captured.err
    assert "缓存" in captured.err or "cache" in captured.err
    assert "Traceback" not in captured.err
    assert captured.out == ""

    # ETF 缓存缺失（指数/广度正常）
    fixture = _write_cache_fixture(tmp_path)
    rc = main(
        [
            "--start", "20150105", "--end", "20250331", "--source", "cache",
            "--index-cache-dir", str(fixture["index_root"]),
            "--etf-cache-dir", str(tmp_path / "no_etf"),
            "--breadth", str(fixture["breadth"]),
        ]
    )
    captured = capsys.readouterr()
    assert rc == 2
    assert "错误：" in captured.err and "ETF" in captured.err

    # 风险配置缺失 → 2
    rc = main(
        [
            "--start", "20150105", "--end", "20250331",
            "--risk-config", str(tmp_path / "no_such_config.json"),
        ]
    )
    captured = capsys.readouterr()
    assert rc == 2
    assert "错误：" in captured.err

    # start > end → 2
    rc = main(["--start", "20250101", "--end", "20240101"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "错误：" in captured.err and "晚于" in captured.err

    # warmup_start 晚于 start → 2
    rc = main(
        ["--start", "20240101", "--end", "20250101", "--warmup-start", "20240601"]
    )
    captured = capsys.readouterr()
    assert rc == 2
    assert "错误：" in captured.err

    # initial-capital <= 0 → 2
    rc = main(["--start", "20150105", "--end", "20250331", "--initial-capital", "0"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "错误：" in captured.err and "initial_capital" in captured.err


def test_cli_default_warmup_start_is_previous_jan1():
    from bubble.risk_study import _default_warmup_start

    assert _default_warmup_start(pd.Timestamp("2015-01-05")) == pd.Timestamp("2014-01-01")
    assert _default_warmup_start(pd.Timestamp("2024-12-31")) == pd.Timestamp("2023-01-01")
