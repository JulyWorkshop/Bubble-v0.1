"""Task 4 离线测试：Stage 4 共用绩效指标。

覆盖 ``performance_metrics`` / ``yearly_performance`` / ``round_trip_stats`` 的手算口径、
边界（1 天 / 零回撤 / 负收益 / 100% 亏损 / 年化溢出）、输入校验与 JSON 安全性。
全部为内存合成数据，不读写真实数据、不联网。

口径（Controller 口径裁定；详见 ``bubble/stage4/metrics.py`` 模块文档与 task-4-report.md）：
- 最大回撤为正幅度分数；running peak **以 initial_capital 为起始基线**（期初虚拟点），
  首日权益相对 initial_capital 的回报计入日收益/年化波动，因此首日买入费用会体现在
  总收益、首日收益与 MDD；若最大回撤的峰就是初始基线，``max_drawdown_peak_date``
  为 None，``max_drawdown_trough_date`` 为实际谷值日期；峰为实际某日则返回该日。
- 年化波动 = 日收益（首日 = equity[0]/initial_capital - 1，其后为相邻权益行收益）的
  样本标准差（ddof=1）× sqrt(252)；不足 2 个收益（1 天序列）→ None。
- ``calendar_days = (last_date - first_date).days + 1``；年化 =
  ``(1+total_return) ** (365/calendar_days) - 1``；1+total_return<=0（100% 及以上
  亏损）时年化 -1.0；年化溢出 → None。
- ``yearly_performance`` 每年 start_equity = 上年末权益（首年 initial_capital），
  年度 MDD 同样以 start_equity 为起始基线；年度 return = end_equity/start_equity - 1。
- ``round_trip_stats``：按 code 的 FIFO 配对；每个 (买入 lot, 卖出) 匹配段算 1 笔
  完整往返；profit 为扣买入/卖出费用（``cost`` 列，缺列视 0）后的净盈亏；
  return = 净盈亏 / (买入成交额 + 分摊买入费用)。
"""

from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
import pandas as pd
import pytest

from bubble.stage4.metrics import performance_metrics, round_trip_stats, yearly_performance

REQUIRED_METRIC_KEYS = {
    "initial_capital",
    "final_equity",
    "total_return",
    "annualized_return",
    "max_drawdown",
    "max_drawdown_peak_date",
    "max_drawdown_trough_date",
    "annualized_volatility",
    "calmar",
    "trading_days",
    "calendar_days",
    "start_date",
    "end_date",
}

REQUIRED_ROUND_TRIP_KEYS = {"round_trips", "win_rate", "avg_profit", "avg_return"}

REQUIRED_YEARLY_KEYS = {
    "year",
    "start_date",
    "end_date",
    "start_equity",
    "end_equity",
    "return",
    "max_drawdown",
    "trading_days",
}


def _daily(rows: list[tuple[str, float]]) -> pd.DataFrame:
    """由 (date, equity) 行构造 daily 帧（date 为 datetime64）。"""
    return pd.DataFrame(
        {
            "date": pd.to_datetime([day for day, _ in rows]),
            "equity": [float(value) for _, value in rows],
        }
    )


def _assert_finite_json(value: Any, path: str = "root") -> None:
    """递归断言 JSON 可序列化且所有数字有限（不允许 NaN/Inf）。"""
    if isinstance(value, dict):
        for key, item in value.items():
            assert isinstance(key, str), f"{path}.{key} 的键不是字符串"
            _assert_finite_json(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_finite_json(item, f"{path}[{index}]")
    elif isinstance(value, bool) or value is None or isinstance(value, str):
        return
    elif isinstance(value, (int, float, np.integer, np.floating)):
        assert math.isfinite(float(value)), f"{path} 非有限：{value!r}"
    else:
        raise AssertionError(f"{path} 不是 JSON 基础类型：{type(value).__name__} {value!r}")
    json.dumps(value, allow_nan=False)


def _annualize(total_return: float, calendar_days: int) -> float | None:
    """测试侧独立实现的年化公式（禁止调用生产代码）。"""
    if calendar_days <= 0:  # pragma: no cover - 正常 daily 至少 1 个自然日
        return None
    growth = 1.0 + total_return
    if growth <= 0.0:
        return -1.0
    try:
        value = growth ** (365.0 / float(calendar_days)) - 1.0
    except OverflowError:
        return None
    return float(value) if math.isfinite(value) else None


# ---------------------------------------------------------------------------
# performance_metrics：手算全期
# ---------------------------------------------------------------------------


def test_performance_metrics_hand_computed_full_period() -> None:
    rows = [
        ("2023-12-29", 100_000.0),
        ("2024-01-02", 110_000.0),
        ("2024-01-03", 99_000.0),
        ("2024-01-04", 120_000.0),
    ]
    daily = _daily(rows)
    m = performance_metrics(daily, 100_000.0)

    assert REQUIRED_METRIC_KEYS <= set(m)
    assert m["initial_capital"] == pytest.approx(100_000.0)
    assert m["final_equity"] == pytest.approx(120_000.0)
    assert m["total_return"] == pytest.approx(0.2)
    # calendar_days = (last - first).days + 1 = 6 + 1。
    assert m["calendar_days"] == 7
    assert m["trading_days"] == 4
    assert m["start_date"] == "2023-12-29"
    assert m["end_date"] == "2024-01-04"

    expected_annualized = 1.2 ** (365.0 / 7.0) - 1.0
    assert m["annualized_return"] == pytest.approx(expected_annualized, rel=1e-12)

    # 峰 110000（2024-01-02）→ 谷 99000（2024-01-03）；正幅度 0.1。
    assert m["max_drawdown"] == pytest.approx(0.1, abs=1e-15)
    assert m["max_drawdown_peak_date"] == "2024-01-02"
    assert m["max_drawdown_trough_date"] == "2024-01-03"

    # 日收益含首日相对初始资金：0.0, 0.1, -0.1, 120000/99000-1；ddof=1 × sqrt(252)。
    returns = [
        100_000.0 / 100_000.0 - 1.0,
        110_000.0 / 100_000.0 - 1.0,
        99_000.0 / 110_000.0 - 1.0,
        120_000.0 / 99_000.0 - 1.0,
    ]
    expected_volatility = float(np.std(returns, ddof=1) * math.sqrt(252.0))
    assert m["annualized_volatility"] == pytest.approx(expected_volatility, rel=1e-12)

    assert m["calmar"] == pytest.approx(expected_annualized / 0.1, rel=1e-12)
    _assert_finite_json(m)
    assert isinstance(m["trading_days"], int)
    assert isinstance(m["calendar_days"], int)


def test_performance_metrics_accepts_iso_date_strings_and_extra_columns() -> None:
    daily = pd.DataFrame(
        {
            "date": ["2024-01-02", "2024-01-03", "2024-01-04"],
            "cash": [1_000.0, 1_000.0, 1_000.0],
            "market_value": [99_000.0, 89_000.0, 109_000.0],
            "equity": [100_000.0, 90_000.0, 110_000.0],
        }
    )
    before = daily.copy(deep=True)
    m = performance_metrics(daily, 100_000.0)
    pd.testing.assert_frame_equal(daily, before)  # 不修改输入
    assert m["total_return"] == pytest.approx(0.1)
    assert m["max_drawdown"] == pytest.approx(0.1)
    # 首日权益恰好等于初始基线（不是严格新高）→ 峰记初始基线 → peak_date None。
    assert m["max_drawdown_peak_date"] is None
    assert m["max_drawdown_trough_date"] == "2024-01-03"
    assert m["calendar_days"] == 3  # (01-04 - 01-02).days + 1
    assert m["start_date"] == "2024-01-02"
    assert m["end_date"] == "2024-01-04"


def test_max_drawdown_uses_running_peak_and_first_deepest_trough() -> None:
    daily = _daily(
        [
            ("2024-01-02", 100_000.0),
            ("2024-01-03", 120_000.0),
            ("2024-01-04", 90_000.0),  # 回撤 25%，但不是最大
            ("2024-01-05", 130_000.0),  # 新高
            ("2024-01-08", 80_000.0),  # 自 130000 回撤 38.46% ← 最大
            ("2024-01-09", 120_000.0),
        ]
    )
    m = performance_metrics(daily, 100_000.0)
    assert m["max_drawdown"] == pytest.approx((130_000.0 - 80_000.0) / 130_000.0, rel=1e-15)
    assert m["max_drawdown_peak_date"] == "2024-01-05"
    assert m["max_drawdown_trough_date"] == "2024-01-08"


def test_max_drawdown_equal_depth_keeps_first_occurrence() -> None:
    daily = _daily(
        [
            ("2024-01-02", 100_000.0),
            ("2024-01-03", 120_000.0),
            ("2024-01-04", 90_000.0),  # 首次 25%
            ("2024-01-05", 120_000.0),
            ("2024-01-08", 90_000.0),  # 再次 25%（不替换首次）
        ]
    )
    m = performance_metrics(daily, 100_000.0)
    assert m["max_drawdown"] == pytest.approx(0.25)
    assert m["max_drawdown_peak_date"] == "2024-01-03"
    assert m["max_drawdown_trough_date"] == "2024-01-04"


def test_initial_capital_is_the_starting_peak_baseline() -> None:
    """口径锁定：running peak 以 initial_capital 为起始基线（期初虚拟点）。"""
    daily = _daily([("2024-01-02", 99_000.0), ("2024-01-03", 98_000.0)])
    m = performance_metrics(daily, 100_000.0)
    # 峰 = 期初基线 100000（不是首日 99000）；谷 = 98000（2024-01-03）→ 2%。
    assert m["max_drawdown"] == pytest.approx((100_000.0 - 98_000.0) / 100_000.0, rel=1e-15)
    assert m["max_drawdown_peak_date"] is None
    assert m["max_drawdown_trough_date"] == "2024-01-03"

    # 首日权益低于初始资金、但此后走平：买入费用（0.4%）即最大回撤；
    # 峰是初始基线 → peak_date None；谷为首个达到最深回撤的日期。
    only_fee_day = _daily([("2024-01-02", 99_600.0), ("2024-01-03", 99_600.0)])
    m2 = performance_metrics(only_fee_day, 100_000.0)
    assert m2["total_return"] == pytest.approx(-0.004)
    assert m2["max_drawdown"] == pytest.approx(0.004)
    assert m2["max_drawdown_peak_date"] is None
    assert m2["max_drawdown_trough_date"] == "2024-01-02"
    assert m2["calmar"] is not None
    assert m2["calmar"] == pytest.approx(m2["annualized_return"] / 0.004, rel=1e-12)
    # 首日收益（相对 initial）计入波动率，且 2 个收益观察可算样本标准差。
    returns = [-0.004, 0.0]
    expected_vol = float(np.std(returns, ddof=1) * math.sqrt(252.0))
    assert m2["annualized_volatility"] == pytest.approx(expected_vol, rel=1e-12)
    _assert_finite_json(m2)


def test_peak_date_is_actual_day_only_when_equity_exceeds_initial_baseline() -> None:
    # 首日权益恰好等于初始基线（不是严格新高）→ 峰仍记为初始基线 → peak_date None。
    equal_first = _daily([("2024-01-02", 100_000.0), ("2024-01-03", 90_000.0)])
    m_equal = performance_metrics(equal_first, 100_000.0)
    assert m_equal["max_drawdown"] == pytest.approx(0.1)
    assert m_equal["max_drawdown_peak_date"] is None
    assert m_equal["max_drawdown_trough_date"] == "2024-01-03"

    # 实际某日严格超过初始基线并成为峰 → 返回该实际日期。
    actual_peak = _daily(
        [("2024-01-02", 100_000.0), ("2024-01-03", 110_000.0), ("2024-01-04", 88_000.0)]
    )
    m_peak = performance_metrics(actual_peak, 100_000.0)
    assert m_peak["max_drawdown"] == pytest.approx((110_000.0 - 88_000.0) / 110_000.0)
    assert m_peak["max_drawdown_peak_date"] == "2024-01-03"
    assert m_peak["max_drawdown_trough_date"] == "2024-01-04"

    # 首日即严格高于初始基线并形成峰（次日回落）→ peak_date 为首日。
    first_day_peak = _daily([("2024-01-02", 105_000.0), ("2024-01-03", 90_000.0)])
    m_first = performance_metrics(first_day_peak, 100_000.0)
    assert m_first["max_drawdown"] == pytest.approx((105_000.0 - 90_000.0) / 105_000.0)
    assert m_first["max_drawdown_peak_date"] == "2024-01-02"
    assert m_first["max_drawdown_trough_date"] == "2024-01-03"


def test_flat_curve_zero_drawdown_zero_volatility_and_calmar_none() -> None:
    daily = _daily(
        [
            ("2024-01-02", 100_000.0),
            ("2024-01-03", 100_000.0),
            ("2024-01-04", 100_000.0),
        ]
    )
    m = performance_metrics(daily, 100_000.0)
    assert m["total_return"] == 0.0
    assert m["annualized_return"] == 0.0
    assert m["max_drawdown"] == 0.0
    assert m["max_drawdown_peak_date"] is None
    assert m["max_drawdown_trough_date"] is None
    assert m["annualized_volatility"] == 0.0
    assert m["calmar"] is None
    _assert_finite_json(m)


def test_strictly_increasing_curve_has_zero_drawdown_no_calmar() -> None:
    daily = _daily(
        [
            ("2024-01-02", 100_000.0),
            ("2024-01-03", 101_000.0),
            ("2024-01-04", 102_000.0),
            ("2024-01-05", 104_000.0),
        ]
    )
    m = performance_metrics(daily, 100_000.0)
    assert m["max_drawdown"] == 0.0
    assert m["max_drawdown_peak_date"] is None
    assert m["max_drawdown_trough_date"] is None
    assert m["calmar"] is None  # 0 回撤 → None（不是 inf）
    assert m["annualized_volatility"] is not None
    assert m["annualized_volatility"] > 0.0
    _assert_finite_json(m)


# ---------------------------------------------------------------------------
# performance_metrics：1 天 / 2 天 / 亏损 / 年化边界
# ---------------------------------------------------------------------------


def test_single_day_series_annualizes_over_one_calendar_day_and_has_no_volatility() -> None:
    for final_equity, expected_total in ((101_000.0, 0.01), (99_000.0, -0.01)):
        daily = _daily([("2024-01-02", final_equity)])
        m = performance_metrics(daily, 100_000.0)
        assert m["trading_days"] == 1
        assert m["calendar_days"] == 1  # (last - first).days + 1
        assert m["start_date"] == "2024-01-02"
        assert m["end_date"] == "2024-01-02"
        assert m["final_equity"] == pytest.approx(final_equity)
        assert m["total_return"] == pytest.approx(expected_total)
        expected_annualized = _annualize(expected_total, 1)
        assert expected_annualized is not None and math.isfinite(expected_annualized)
        assert m["annualized_return"] == pytest.approx(expected_annualized, rel=1e-12)
        assert m["annualized_volatility"] is None  # 仅 1 个日收益观察 → 样本标准差不足
        # 首日相对 initial 的收益同时是日收益；MDD 以 initial 为起始峰。
        expected_mdd = max(0.0, 1.0 - final_equity / 100_000.0)
        assert m["max_drawdown"] == pytest.approx(expected_mdd)
        assert m["max_drawdown_peak_date"] is None
        if expected_mdd > 0.0:
            assert m["max_drawdown_trough_date"] == "2024-01-02"
            assert m["calmar"] == pytest.approx(expected_annualized / expected_mdd, rel=1e-12)
        else:
            assert m["max_drawdown_trough_date"] is None
            assert m["calmar"] is None
        _assert_finite_json(m)


def test_two_day_series_includes_first_day_return_in_volatility() -> None:
    daily = _daily([("2024-01-02", 100_000.0), ("2024-01-03", 100_100.0)])
    m = performance_metrics(daily, 100_000.0)
    assert m["calendar_days"] == 2
    assert m["trading_days"] == 2
    assert m["total_return"] == pytest.approx(0.001)
    expected = 1.001 ** (365.0 / 2.0) - 1.0
    assert m["annualized_return"] == pytest.approx(expected, rel=1e-12)
    # 2 个日收益（首日相对 initial 的 0.0 + 次日 +0.001）→ 样本标准差可算。
    expected_vol = float(np.std([0.0, 0.001], ddof=1) * math.sqrt(252.0))
    assert m["annualized_volatility"] == pytest.approx(expected_vol, rel=1e-12)
    assert m["max_drawdown"] == 0.0
    assert m["max_drawdown_peak_date"] is None
    assert m["max_drawdown_trough_date"] is None
    assert m["calmar"] is None
    _assert_finite_json(m)


def test_negative_return_has_negative_calmar_and_positive_drawdown() -> None:
    daily = _daily([("2024-01-02", 100_000.0), ("2024-01-03", 90_000.0), ("2024-01-04", 80_000.0)])
    m = performance_metrics(daily, 100_000.0)
    assert m["total_return"] == pytest.approx(-0.2)
    assert m["calendar_days"] == 3
    assert m["annualized_return"] == pytest.approx(_annualize(-0.2, 3), rel=1e-12)
    # 峰为初始基线 100000（首日恰好等于基线，不更新峰日）→ 谷 80000 → 20%。
    assert m["max_drawdown"] == pytest.approx(0.2)
    assert m["max_drawdown_peak_date"] is None
    assert m["max_drawdown_trough_date"] == "2024-01-04"
    assert m["calmar"] is not None and m["calmar"] < 0.0
    assert m["calmar"] == pytest.approx(m["annualized_return"] / m["max_drawdown"], rel=1e-12)
    # 3 个日收益：0.0, -0.1, 80000/90000-1。
    expected_vol = float(np.std([0.0, -0.1, 80_000.0 / 90_000.0 - 1.0], ddof=1) * math.sqrt(252.0))
    assert m["annualized_volatility"] == pytest.approx(expected_vol, rel=1e-12)
    _assert_finite_json(m)


def test_total_loss_annualization_is_minus_one_not_nan() -> None:
    daily = _daily(
        [
            ("2024-01-02", 100_000.0),
            ("2024-01-03", 50_000.0),
            ("2024-01-04", 0.0),
        ]
    )
    m = performance_metrics(daily, 100_000.0)
    assert m["final_equity"] == 0.0
    assert m["total_return"] == -1.0
    assert m["calendar_days"] == 3
    assert m["annualized_return"] == -1.0  # 1+total == 0 → 年化 -100%，不发散
    assert m["max_drawdown"] == pytest.approx(1.0)
    assert m["max_drawdown_peak_date"] is None  # 峰 = 初始基线（首日等于基线）
    assert m["max_drawdown_trough_date"] == "2024-01-04"
    assert m["calmar"] == pytest.approx(-1.0)
    expected_vol = float(np.std([0.0, -0.5, -1.0], ddof=1) * math.sqrt(252.0))
    assert m["annualized_volatility"] == pytest.approx(expected_vol, rel=1e-12)
    _assert_finite_json(m)


def test_negative_equity_is_handled_as_total_loss_annualization() -> None:
    """无杠杆策略不应出现负权益，但指标函数必须有限、JSON 安全、不抛复数。"""
    daily = _daily([("2024-01-02", 100_000.0), ("2024-01-05", -5_000.0)])
    m = performance_metrics(daily, 100_000.0)
    assert m["total_return"] == pytest.approx(-1.05)
    assert m["calendar_days"] == 4
    assert m["annualized_return"] == -1.0  # 1+total < 0 → 年化按 -100% 封顶
    assert m["max_drawdown"] == pytest.approx(1.05)
    assert m["max_drawdown_peak_date"] is None
    assert m["max_drawdown_trough_date"] == "2024-01-05"
    assert m["calmar"] == pytest.approx(-1.0 / 1.05)
    # 2 个日收益：首日 0.0；次日 -5000/100000-1 = -1.05（可为负、有限）。
    expected_vol = float(np.std([0.0, -1.05], ddof=1) * math.sqrt(252.0))
    assert m["annualized_volatility"] == pytest.approx(expected_vol, rel=1e-12)
    _assert_finite_json(m)


def test_all_zero_equity_curve_is_finite() -> None:
    daily = _daily(
        [
            ("2024-01-02", 0.0),
            ("2024-01-03", 0.0),
            ("2024-01-04", 0.0),
        ]
    )
    m = performance_metrics(daily, 100_000.0)
    assert m["total_return"] == -1.0
    assert m["calendar_days"] == 3
    assert m["annualized_return"] == -1.0
    assert m["max_drawdown"] == pytest.approx(1.0)  # 初始基线 100000 → 0
    assert m["max_drawdown_peak_date"] is None
    assert m["max_drawdown_trough_date"] == "2024-01-02"
    # 日收益：首日 -1.0；其后基期为 0 → 不定义、不参与波动样本 → 仅 1 个观察 → None。
    assert m["annualized_volatility"] is None
    assert m["calmar"] == pytest.approx(-1.0)
    _assert_finite_json(m)


def test_extreme_growth_annualization_overflow_is_none_and_json_safe() -> None:
    # 单日 10 倍： calendar_days=1 → 10 ** 365 溢出 → 年化 None（不是 inf）。
    daily = _daily([("2024-01-02", 1_000_000.0)])
    m = performance_metrics(daily, 100_000.0)
    assert m["total_return"] == pytest.approx(9.0)
    assert m["calendar_days"] == 1
    assert m["annualized_return"] is None
    assert m["calmar"] is None
    assert m["annualized_volatility"] is None
    assert m["max_drawdown"] == 0.0
    _assert_finite_json(m)
    json.dumps(m, allow_nan=False)


# ---------------------------------------------------------------------------
# performance_metrics：输入校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("daily", "match"),
    [
        (None, "DataFrame"),
        ([("2024-01-02", 100_000.0)], "DataFrame"),
        (pd.DataFrame({"date": pd.to_datetime(["2024-01-02"]), "equity": [100_000.0]}).iloc[0:0], "为空"),
        (pd.DataFrame({"date": pd.to_datetime(["2024-01-02"])}), "equity"),
        (pd.DataFrame({"equity": [100_000.0]}), "date"),
        (pd.DataFrame({"date": ["not-a-date"], "equity": [100_000.0]}), "date"),
        (pd.DataFrame({"date": ["2024-01-02", "2024-01-02"], "equity": [1.0, 2.0]}), "重复"),
        (
            pd.DataFrame({"date": ["2024-01-03", "2024-01-02"], "equity": [1.0, 2.0]}),
            "升序",
        ),
        (pd.DataFrame({"date": ["2024-01-02", "2024-01-03"], "equity": [1.0, float("nan")]}), "equity"),
        (pd.DataFrame({"date": ["2024-01-02", "2024-01-03"], "equity": [1.0, float("inf")]}), "equity"),
        (pd.DataFrame({"date": ["2024-01-02"], "equity": ["abc"]}), "equity"),
        (pd.DataFrame({"date": [None], "equity": [1.0]}), "date"),
    ],
)
def test_performance_metrics_rejects_bad_daily(daily: Any, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        performance_metrics(daily, 100_000.0)


@pytest.mark.parametrize("capital", [0.0, -1.0, -100_000.0, float("nan"), float("inf"), float("-inf"), True, "100000"])
def test_performance_metrics_rejects_bad_initial_capital(capital: Any) -> None:
    daily = _daily([("2024-01-02", 100_000.0), ("2024-01-03", 101_000.0)])
    with pytest.raises(ValueError, match="initial_capital"):
        performance_metrics(daily, capital)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# yearly_performance
# ---------------------------------------------------------------------------


def test_yearly_performance_hand_computed_across_year_boundaries() -> None:
    daily = _daily(
        [
            ("2023-12-29", 105_000.0),
            ("2024-01-02", 110_000.0),
            ("2024-01-03", 99_000.0),
            ("2024-12-31", 120_000.0),
            ("2025-01-02", 108_000.0),
            ("2025-03-31", 130_000.0),
        ]
    )
    years = yearly_performance(daily, 100_000.0)
    assert [item["year"] for item in years] == [2023, 2024, 2025]
    for item in years:
        assert REQUIRED_YEARLY_KEYS <= set(item)
        _assert_finite_json(item)

    y2023, y2024, y2025 = years
    # 首年：start_equity = initial_capital；单行 → 无回撤。
    assert y2023["start_date"] == "2023-12-29"
    assert y2023["end_date"] == "2023-12-29"
    assert y2023["start_equity"] == pytest.approx(100_000.0)
    assert y2023["end_equity"] == pytest.approx(105_000.0)
    assert y2023["return"] == pytest.approx(0.05)
    assert y2023["max_drawdown"] == 0.0
    assert y2023["trading_days"] == 1

    # 2024：start_equity = 2023 年末 105000；峰 110000 → 谷 99000 → 0.1。
    assert y2024["start_date"] == "2024-01-02"
    assert y2024["end_date"] == "2024-12-31"
    assert y2024["start_equity"] == pytest.approx(105_000.0)
    assert y2024["end_equity"] == pytest.approx(120_000.0)
    assert y2024["return"] == pytest.approx(120_000.0 / 105_000.0 - 1.0)
    assert y2024["max_drawdown"] == pytest.approx((110_000.0 - 99_000.0) / 110_000.0)
    assert y2024["trading_days"] == 3

    # 2025 部分年：start_equity = 2024 年末 120000（年度 MDD 以它为起始基线）；
    # 行 108000 → 130000：先自 120000 回撤 10%，再创新高至 130000。
    assert y2025["start_date"] == "2025-01-02"
    assert y2025["end_date"] == "2025-03-31"
    assert y2025["start_equity"] == pytest.approx(120_000.0)
    assert y2025["end_equity"] == pytest.approx(130_000.0)
    assert y2025["return"] == pytest.approx(130_000.0 / 120_000.0 - 1.0)
    assert y2025["max_drawdown"] == pytest.approx((120_000.0 - 108_000.0) / 120_000.0)
    assert y2025["trading_days"] == 2


def test_yearly_drawdown_includes_start_equity_baseline() -> None:
    """口径锁定：年度 MDD 以 start_equity（上年末/首年 initial）为起始基线。"""
    daily = _daily(
        [
            ("2023-12-29", 120_000.0),
            ("2024-01-02", 100_000.0),
            ("2024-12-31", 110_000.0),
        ]
    )
    years = yearly_performance(daily, 100_000.0)
    y2023, y2024 = years
    assert y2023["start_equity"] == pytest.approx(100_000.0)
    assert y2023["return"] == pytest.approx(0.2)
    assert y2023["max_drawdown"] == 0.0

    assert y2024["start_equity"] == pytest.approx(120_000.0)
    assert y2024["end_equity"] == pytest.approx(110_000.0)
    assert y2024["return"] == pytest.approx(110_000.0 / 120_000.0 - 1.0)
    # 路径 [120000(起始基线), 100000, 110000]：峰=起始基线，谷=100000 → 1/6。
    assert y2024["max_drawdown"] == pytest.approx((120_000.0 - 100_000.0) / 120_000.0)


def test_yearly_non_positive_start_equity_return_is_none_and_json_safe() -> None:
    daily = _daily(
        [
            ("2024-12-31", 0.0),
            ("2025-01-02", 10_000.0),
            ("2025-01-03", 0.0),
        ]
    )
    years = yearly_performance(daily, 100_000.0)
    y2024, y2025 = years
    assert y2024["start_equity"] == pytest.approx(100_000.0)
    assert y2024["end_equity"] == 0.0
    assert y2024["return"] == -1.0
    assert y2024["max_drawdown"] == pytest.approx(1.0)  # 起始基线 100000 → 0
    assert y2024["trading_days"] == 1

    assert y2025["start_equity"] == 0.0
    assert y2025["end_equity"] == 0.0
    assert y2025["return"] is None  # 基数非正 → 不定义，JSON null
    # 起始权益为 0 时不能作分母：从首个正权益 10000 起的回撤为 1.0（有限）。
    assert y2025["max_drawdown"] == pytest.approx(1.0)
    assert y2025["trading_days"] == 2
    _assert_finite_json(years)


def test_yearly_does_not_mutate_input_and_ignores_extra_columns() -> None:
    daily = pd.DataFrame(
        {
            "date": ["2024-12-30", "2024-12-31", "2025-01-02"],
            "equity": [100_000.0, 101_000.0, 100_000.0],
            "cash": [0.0, 0.0, 0.0],
        }
    )
    before = daily.copy(deep=True)
    years = yearly_performance(daily, 100_000.0)
    pd.testing.assert_frame_equal(daily, before)
    assert [item["year"] for item in years] == [2024, 2025]
    assert years[0]["return"] == pytest.approx(0.01)
    assert years[0]["max_drawdown"] == 0.0
    assert years[1]["start_equity"] == pytest.approx(101_000.0)
    assert years[1]["return"] == pytest.approx(100_000.0 / 101_000.0 - 1.0)
    assert years[1]["max_drawdown"] == pytest.approx((101_000.0 - 100_000.0) / 101_000.0)


@pytest.mark.parametrize(
    ("daily", "match"),
    [
        (None, "DataFrame"),
        (pd.DataFrame({"date": pd.to_datetime([]), "equity": []}), "为空"),
        (pd.DataFrame({"date": pd.to_datetime(["2024-01-02"])}), "equity"),
        (pd.DataFrame({"equity": [100_000.0]}), "date"),
        (
            pd.DataFrame({"date": ["2024-01-03", "2024-01-02"], "equity": [1.0, 2.0]}),
            "升序",
        ),
        (pd.DataFrame({"date": ["2024-01-02", "2024-01-03"], "equity": [1.0, float("nan")]}), "equity"),
    ],
)
def test_yearly_performance_rejects_bad_input(daily: Any, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        yearly_performance(daily, 100_000.0)


@pytest.mark.parametrize("capital", [0.0, -5.0, float("nan"), float("inf"), True])
def test_yearly_performance_rejects_bad_capital(capital: Any) -> None:
    daily = _daily([("2024-01-02", 100_000.0)])
    with pytest.raises(ValueError, match="initial_capital"):
        yearly_performance(daily, capital)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# round_trip_stats
# ---------------------------------------------------------------------------


def _trades(rows: list[dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def _empty_stats_ok(stats: dict[str, Any]) -> None:
    assert REQUIRED_ROUND_TRIP_KEYS <= set(stats)
    assert stats["round_trips"] == 0
    assert stats["win_rate"] is None
    assert stats["avg_profit"] == 0.0
    assert stats["avg_return"] == 0.0
    _assert_finite_json(stats)


def test_round_trip_stats_empty_trades_frame() -> None:
    _empty_stats_ok(round_trip_stats(pd.DataFrame()))
    _empty_stats_ok(
        round_trip_stats(
            pd.DataFrame(columns=["date", "code", "side", "price", "shares", "cost", "reason"])
        )
    )
    _empty_stats_ok(round_trip_stats(pd.DataFrame({"unexpected": []})))


def test_round_trip_stats_open_trades_only_do_not_crash() -> None:
    trades = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 5.0},
            {"date": "2024-01-03", "code": "sz000001", "side": "buy", "price": 20.0, "shares": 200, "cost": 12.0},
            {"date": "2024-01-04", "code": "sh600000", "side": "buy", "price": 11.0, "shares": 100, "cost": 5.0},
        ]
    )
    stats = round_trip_stats(trades)
    _empty_stats_ok(stats)
    assert stats["wins"] == 0
    assert stats["losses"] == 0
    assert stats["total_profit"] == 0.0
    assert stats["profit_factor"] is None


def test_round_trip_stats_one_win_one_loss_and_open_ignored() -> None:
    trades = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-05", "code": "sh600000", "side": "sell", "price": 12.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-02", "code": "sz000001", "side": "buy", "price": 20.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-05", "code": "sz000001", "side": "sell", "price": 18.0, "shares": 100, "cost": 0.0},
            # 未平仓：不计入往返统计，也不应报错。
            {"date": "2024-01-02", "code": "sh600519", "side": "buy", "price": 100.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-08", "code": "sh600519", "side": "buy", "price": 90.0, "shares": 100, "cost": 0.0},
        ]
    )
    stats = round_trip_stats(trades)
    assert stats["round_trips"] == 2
    assert stats["wins"] == 1
    assert stats["losses"] == 1
    assert stats["win_rate"] == pytest.approx(0.5)
    assert stats["total_profit"] == pytest.approx(0.0)
    assert stats["avg_profit"] == pytest.approx(0.0)
    # 收益：+20%（200/1000）与 -10%（-200/2000）的均值 = 5%。
    assert stats["avg_return"] == pytest.approx(0.05)
    assert stats["profit_factor"] == pytest.approx(200.0 / 200.0)
    _assert_finite_json(stats)


def test_round_trip_stats_profit_is_net_of_buy_and_sell_costs() -> None:
    trades = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 5.0},
            {"date": "2024-01-05", "code": "sh600000", "side": "sell", "price": 12.0, "shares": 100, "cost": 7.0},
        ]
    )
    stats = round_trip_stats(trades)
    assert stats["round_trips"] == 1
    assert stats["wins"] == 1
    assert stats["losses"] == 0
    assert stats["win_rate"] == 1.0
    assert stats["total_profit"] == pytest.approx(188.0)  # 200 - 5 - 7
    assert stats["avg_profit"] == pytest.approx(188.0)
    assert stats["avg_return"] == pytest.approx(188.0 / 1005.0)  # / (1000 + 买入费用 5)
    assert stats["profit_factor"] is None  # 无亏损 → 不定义（JSON null，不是 inf）


def test_round_trip_stats_breakeven_is_neither_win_nor_loss() -> None:
    trades = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 10.0},
            {"date": "2024-01-05", "code": "sh600000", "side": "sell", "price": 10.1, "shares": 100, "cost": 0.0},
        ]
    )
    stats = round_trip_stats(trades)
    assert stats["round_trips"] == 1
    assert stats["wins"] == 0
    assert stats["losses"] == 0
    assert stats["win_rate"] == 0.0  # 0 笔盈利 / 1 笔完整平仓
    assert stats["total_profit"] == pytest.approx(0.0, abs=1e-12)
    assert stats["avg_profit"] == pytest.approx(0.0, abs=1e-12)
    assert stats["avg_return"] == pytest.approx(0.0, abs=1e-12)
    assert stats["profit_factor"] is None


def test_round_trip_stats_fifo_multiple_lots_and_partial_sell() -> None:
    trades = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 5.0},
            {"date": "2024-01-03", "code": "sh600000", "side": "buy", "price": 12.0, "shares": 100, "cost": 5.0},
            {"date": "2024-01-04", "code": "sh600000", "side": "sell", "price": 15.0, "shares": 150, "cost": 7.5},
        ]
    )
    stats = round_trip_stats(trades)
    # 卖出 150 拆成两段：先 FIFO 吃 lot1 100 股，再吃 lot2 50 股 → 2 笔往返。
    first_pnl = (15.0 - 10.0) * 100.0 - 5.0 - 7.5 * 100.0 / 150.0  # 490
    second_pnl = (15.0 - 12.0) * 50.0 - 5.0 * 50.0 / 100.0 - 7.5 * 50.0 / 150.0  # 145
    first_return = first_pnl / (10.0 * 100.0 + 5.0)
    second_return = second_pnl / (12.0 * 50.0 + 2.5)
    assert stats["round_trips"] == 2
    assert stats["wins"] == 2
    assert stats["losses"] == 0
    assert stats["win_rate"] == 1.0
    assert stats["total_profit"] == pytest.approx(first_pnl + second_pnl)
    assert stats["avg_profit"] == pytest.approx((first_pnl + second_pnl) / 2.0)
    assert stats["avg_return"] == pytest.approx((first_return + second_return) / 2.0)
    assert stats["profit_factor"] is None
    _assert_finite_json(stats)


def test_round_trip_stats_fifo_consumes_oldest_lot_first() -> None:
    """FIFO 顺序：先卖 100@15 必须配 100@10（不是 100@20），故两笔均为盈利。"""
    trades = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-03", "code": "sh600000", "side": "buy", "price": 20.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-04", "code": "sh600000", "side": "sell", "price": 15.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-05", "code": "sh600000", "side": "sell", "price": 25.0, "shares": 100, "cost": 0.0},
        ]
    )
    stats = round_trip_stats(trades)
    assert stats["round_trips"] == 2
    assert stats["wins"] == 2
    assert stats["losses"] == 0
    assert stats["total_profit"] == pytest.approx(1_000.0)  # 500 + 500
    assert stats["avg_profit"] == pytest.approx(500.0)
    # 收益：500/1000=50%（lot1）与 500/2000=25%（lot2）→ 均值 37.5%。
    # LIFO 会得到 -25% 与 +150% → 均值 62.5%，因此该断言能区分 FIFO/LIFO。
    assert stats["avg_return"] == pytest.approx(0.375)


def test_round_trip_stats_pairs_by_code_independently() -> None:
    trades = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-02", "code": "sz000001", "side": "buy", "price": 20.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-03", "code": "sz000001", "side": "sell", "price": 22.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-04", "code": "sh600000", "side": "sell", "price": 9.0, "shares": 100, "cost": 0.0},
        ]
    )
    stats = round_trip_stats(trades)
    assert stats["round_trips"] == 2
    assert stats["wins"] == 1
    assert stats["losses"] == 1
    assert stats["win_rate"] == pytest.approx(0.5)
    assert stats["total_profit"] == pytest.approx(200.0 - 100.0)
    assert stats["avg_profit"] == pytest.approx(50.0)
    assert stats["avg_return"] == pytest.approx((0.1 - 0.1) / 2.0)
    # 盈利总额 200 / 亏损总额绝对值 100 → 2.0。
    assert stats["profit_factor"] == pytest.approx(2.0)


def test_round_trip_stats_sorts_by_date_stably_and_does_not_mutate_input() -> None:
    trades = _trades(
        [
            # 输入乱序：卖出在前，买入在后；应按 date 升序稳定排序后配对。
            {"date": "2024-01-05", "code": "sh600000", "side": "sell", "price": 12.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 0.0},
        ]
    )
    before = trades.copy(deep=True)
    stats = round_trip_stats(trades)
    pd.testing.assert_frame_equal(trades, before)  # 不修改调用方帧
    assert stats["round_trips"] == 1
    assert stats["total_profit"] == pytest.approx(200.0)
    assert stats["avg_return"] == pytest.approx(0.2)

    # 同一日期保持输入顺序：先买后卖可配对。
    same_day = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-02", "code": "sh600000", "side": "sell", "price": 11.0, "shares": 100, "cost": 0.0},
        ]
    )
    stats2 = round_trip_stats(same_day)
    assert stats2["round_trips"] == 1
    assert stats2["total_profit"] == pytest.approx(100.0)


def test_round_trip_stats_works_with_minimal_columns_no_date_no_cost() -> None:
    """trades 最小列：code/side/price/shares（无 date、无 cost）；cost 视为 0。"""
    trades = pd.DataFrame(
        {
            "code": ["sh600000", "sh600000"],
            "side": ["buy", "sell"],
            "price": [10.0, 12.0],
            "shares": [100, 100],
        }
    )
    stats = round_trip_stats(trades)
    assert stats["round_trips"] == 1
    assert stats["wins"] == 1
    assert stats["win_rate"] == 1.0
    assert stats["avg_profit"] == pytest.approx(200.0)
    assert stats["avg_return"] == pytest.approx(0.2)
    assert stats["profit_factor"] is None


def test_round_trip_stats_loss_only_has_zero_profit_factor() -> None:
    trades = _trades(
        [
            {"code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 0.0},
            {"code": "sh600000", "side": "sell", "price": 8.0, "shares": 100, "cost": 0.0},
        ]
    )
    stats = round_trip_stats(trades)
    assert stats["round_trips"] == 1
    assert stats["wins"] == 0
    assert stats["losses"] == 1
    assert stats["win_rate"] == 0.0
    assert stats["avg_profit"] == pytest.approx(-200.0)
    assert stats["avg_return"] == pytest.approx(-0.2)
    assert stats["profit_factor"] == 0.0
    _assert_finite_json(stats)


def test_round_trip_stats_invalid_ledger_raises_value_error() -> None:
    # 卖出超过买入可配对数量。
    oversell = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-03", "code": "sh600000", "side": "sell", "price": 12.0, "shares": 200, "cost": 0.0},
        ]
    )
    with pytest.raises(ValueError, match="sh600000|可配对|卖出"):
        round_trip_stats(oversell)

    # 无任何买入即卖出。
    naked_sell = _trades(
        [{"date": "2024-01-02", "code": "sh600000", "side": "sell", "price": 12.0, "shares": 100, "cost": 0.0}]
    )
    with pytest.raises(ValueError, match="sh600000|可配对|卖出"):
        round_trip_stats(naked_sell)

    # 同一 code 的卖出不能拿别的 code 的持仓配对。
    cross_code = _trades(
        [
            {"date": "2024-01-02", "code": "sh600000", "side": "buy", "price": 10.0, "shares": 100, "cost": 0.0},
            {"date": "2024-01-03", "code": "sz000001", "side": "sell", "price": 12.0, "shares": 100, "cost": 0.0},
        ]
    )
    with pytest.raises(ValueError, match="sz000001|可配对|卖出"):
        round_trip_stats(cross_code)


@pytest.mark.parametrize(
    ("trades", "match"),
    [
        (None, "DataFrame"),
        (pd.DataFrame({"code": ["sh600000"], "side": ["buy"], "price": [10.0]}), "shares"),
        (pd.DataFrame({"side": ["buy"], "price": [10.0], "shares": [100]}), "code"),
        (pd.DataFrame({"code": ["sh600000"], "price": [10.0], "shares": [100]}), "side"),
        (pd.DataFrame({"code": ["sh600000"], "side": ["buy"], "shares": [100]}), "price"),
        (
            pd.DataFrame({"code": ["sh600000"], "side": ["hold"], "price": [10.0], "shares": [100]}),
            "side",
        ),
        (
            pd.DataFrame({"code": ["sh600000"], "side": ["buy"], "price": [0.0], "shares": [100]}),
            "price",
        ),
        (
            pd.DataFrame({"code": ["sh600000"], "side": ["buy"], "price": [-1.0], "shares": [100]}),
            "price",
        ),
        (
            pd.DataFrame({"code": ["sh600000"], "side": ["buy"], "price": [10.0], "shares": [0]}),
            "shares",
        ),
        (
            pd.DataFrame({"code": ["sh600000"], "side": ["buy"], "price": [10.0], "shares": [100], "cost": [-1.0]}),
            "cost",
        ),
        (
            pd.DataFrame(
                {"code": ["sh600000"], "side": ["buy"], "price": [10.0], "shares": [100], "cost": [float("nan")]}
            ),
            "cost",
        ),
        (
            pd.DataFrame({"date": ["bad-date"], "code": ["sh600000"], "side": ["buy"], "price": [10.0], "shares": [100]}),
            "date",
        ),
    ],
)
def test_round_trip_stats_rejects_bad_trades(trades: Any, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        round_trip_stats(trades)
