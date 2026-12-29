"""bubble.promotion 的单元测试：纯内存合成 equity/trades 帧，离线，手算校验口径。"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bubble.promotion import (
    DEFAULT_PROMOTION_CONFIG_PATH,
    PROJECT_ROOT,
    PROMOTION_CONFIG_KEYS,
    PromotionConfig,
    _annualize_return,
    evaluate_promotion,
    load_promotion_config,
    summarize_performance,
)

N_DAYS = 60
CAPITAL = 100000.0

METRIC_KEYS = [
    "trading_days",
    "total_return",
    "annual_return",
    "benchmark_return",
    "benchmark_annual",
    "excess_annual",
    "max_drawdown",
    "max_drawdown_start",
    "max_drawdown_end",
    "annual_over_drawdown",
    "closed_trades",
    "win_rate",
    "profit_loss_ratio",
    "avg_trade_pnl",
    "max_single_loss",
    "daily_std",
]

CHECK_KEYS = [
    "trading_days",
    "closed_trades",
    "total_return",
    "excess_annual",
    "max_drawdown",
    "annual_over_drawdown",
]


# ---------------------------------------------------------------------------
# 构造助手
# ---------------------------------------------------------------------------


def _equity_frame(dates, equity, index_close) -> pd.DataFrame:
    """由日期序列与两列数值构造 equity 帧（非法日期原样保留，供校验测试用）。"""
    if isinstance(dates, (pd.DatetimeIndex, pd.Series)):
        date_col = pd.Series(dates)
    elif all(isinstance(d, str) for d in dates):
        try:
            date_col = pd.Series(pd.to_datetime(list(dates), format="%Y-%m-%d"))
        except (ValueError, TypeError):
            date_col = pd.Series(list(dates), dtype="object")
    else:
        date_col = pd.Series(list(dates), dtype="object")
    return pd.DataFrame({
        "date": date_col,
        "equity": list(equity),
        "index_close": list(index_close),
    })


def _trades_frame(rows: Sequence[tuple]) -> pd.DataFrame:
    """由 (date, side, price, shares, cost) 元组序列构造 trades 帧。"""
    return pd.DataFrame(list(rows), columns=["date", "side", "price", "shares", "cost"])


def _ok_equity() -> pd.DataFrame:
    return _equity_frame(
        ["2024-01-02", "2024-01-03", "2024-01-04"],
        [100.0, 101.0, 102.0],
        [3000.0, 3010.0, 3020.0],
    )


def _ok_trade_rows() -> list[tuple]:
    return [
        ("2024-01-02", "buy", 10.0, 100, 5.0),
        ("2024-01-03", "sell", 11.0, 100, 6.0),
    ]


def _passing_equity() -> pd.DataFrame:
    """60 个工作日、总收益 +20%、中途一次 -7% 单日回撤、指数 +10% 的达标权益曲线。"""
    dates = pd.bdate_range("2024-01-02", periods=N_DAYS)
    equity = [100000.0 + 20000.0 * i / (N_DAYS - 1) for i in range(N_DAYS)]
    equity[30] = equity[29] * 0.93  # 单日 -7% 回撤
    index_close = [3000.0 + 300.0 * i / (N_DAYS - 1) for i in range(N_DAYS)]
    return pd.DataFrame({"date": dates, "equity": equity, "index_close": index_close})


def _passing_trades(n: int = 5) -> pd.DataFrame:
    """n 笔完整平仓的盈利交易：每笔 100 股 @10 买、@11 卖，费用买 5 卖 6，单笔 +89。"""
    days = pd.bdate_range("2024-01-02", periods=2 * n)
    rows = []
    for k in range(n):
        rows.append((days[2 * k], "buy", 10.0, 100, 5.0))
        rows.append((days[2 * k + 1], "sell", 11.0, 100, 6.0))
    return _trades_frame(rows)


def _assert_only_failed(result: dict, key: str) -> dict:
    """断言恰好只有 ``key`` 这一项 check 未通过，并返回该 check。"""
    assert result["passed"] is False
    failed = [c["key"] for c in result["checks"] if not c["passed"]]
    assert failed == [key]
    check = next(c for c in result["checks"] if c["key"] == key)
    assert check["passed"] is False
    assert len(result["failures"]) == 1
    assert check["label"] in result["failures"][0]
    return check


# ---------------------------------------------------------------------------
# 配置：PromotionConfig
# ---------------------------------------------------------------------------


def test_promotion_config_defaults() -> None:
    config = PromotionConfig()
    assert config.min_trading_days == 60
    assert config.min_closed_trades == 5
    assert config.max_drawdown == 0.15
    assert config.min_annual_over_drawdown == 1.0
    assert config.min_total_return == 0.0
    assert isinstance(config.min_trading_days, int)
    assert isinstance(config.min_closed_trades, int)
    assert isinstance(config.max_drawdown, float)
    assert isinstance(config.min_annual_over_drawdown, float)
    assert isinstance(config.min_total_return, float)


def test_promotion_config_is_frozen() -> None:
    config = PromotionConfig()
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.min_trading_days = 1  # type: ignore[misc]


def test_promotion_config_accepts_boundary_valid_values() -> None:
    config = PromotionConfig(
        min_trading_days=0,
        min_closed_trades=0,
        max_drawdown=1,
        min_annual_over_drawdown=0,
        min_total_return=0,
    )
    assert config.max_drawdown == 1.0
    assert isinstance(config.max_drawdown, float)
    assert isinstance(config.min_annual_over_drawdown, float)
    assert isinstance(config.min_total_return, float)
    assert config == PromotionConfig(
        min_trading_days=0,
        min_closed_trades=0,
        max_drawdown=1.0,
        min_annual_over_drawdown=0.0,
        min_total_return=0.0,
    )


_INVALID_CONFIG_OVERRIDES = [
    {"min_trading_days": 60.0},
    {"min_trading_days": True},
    {"min_trading_days": "60"},
    {"min_trading_days": None},
    {"min_trading_days": -1},
    {"min_closed_trades": 5.0},
    {"min_closed_trades": False},
    {"min_closed_trades": -1},
    {"min_closed_trades": "5"},
    {"max_drawdown": 0},
    {"max_drawdown": 0.0},
    {"max_drawdown": 1.01},
    {"max_drawdown": -0.15},
    {"max_drawdown": True},
    {"max_drawdown": "0.15"},
    {"max_drawdown": float("nan")},
    {"max_drawdown": float("inf")},
    {"min_annual_over_drawdown": -0.01},
    {"min_annual_over_drawdown": float("nan")},
    {"min_annual_over_drawdown": float("inf")},
    {"min_annual_over_drawdown": True},
    {"min_annual_over_drawdown": "1.0"},
    {"min_total_return": -0.01},
    {"min_total_return": float("nan")},
    {"min_total_return": float("inf")},
    {"min_total_return": True},
    {"min_total_return": None},
]


def _config_case_id(overrides: dict) -> str:
    return ", ".join(f"{key}={value!r}" for key, value in overrides.items())


@pytest.mark.parametrize(
    "overrides", _INVALID_CONFIG_OVERRIDES, ids=_config_case_id
)
def test_promotion_config_rejects_invalid_values(overrides: dict) -> None:
    with pytest.raises(ValueError):
        PromotionConfig(**overrides)


# ---------------------------------------------------------------------------
# 配置：load_promotion_config 与 config/promotion.json
# ---------------------------------------------------------------------------


def _valid_config_dict() -> dict:
    return {
        "min_trading_days": 60,
        "min_closed_trades": 5,
        "max_drawdown": 0.15,
        "min_annual_over_drawdown": 1.0,
        "min_total_return": 0.0,
    }


def _write_text(tmp_path: Path, payload: object, *, bom: bool = False) -> Path:
    target = tmp_path / "promotion.json"
    text = payload if isinstance(payload, str) else json.dumps(payload)
    target.write_text(text, encoding="utf-8-sig" if bom else "utf-8")
    return target


def test_default_promotion_config_file_matches_defaults() -> None:
    assert PROJECT_ROOT == Path(__file__).resolve().parent.parent
    assert DEFAULT_PROMOTION_CONFIG_PATH == PROJECT_ROOT / "config" / "promotion.json"
    assert DEFAULT_PROMOTION_CONFIG_PATH.is_file()
    raw = json.loads(DEFAULT_PROMOTION_CONFIG_PATH.read_text(encoding="utf-8-sig"))
    assert raw == _valid_config_dict()
    assert set(raw) == set(PROMOTION_CONFIG_KEYS)
    assert load_promotion_config() == PromotionConfig()


def test_load_promotion_config_custom_file_and_str_path(tmp_path: Path) -> None:
    payload = {
        "min_trading_days": 20,
        "min_closed_trades": 3,
        "max_drawdown": 0.1,
        "min_annual_over_drawdown": 2.0,
        "min_total_return": 0.01,
    }
    target = _write_text(tmp_path, payload, bom=True)
    expected = PromotionConfig(
        min_trading_days=20,
        min_closed_trades=3,
        max_drawdown=0.1,
        min_annual_over_drawdown=2.0,
        min_total_return=0.01,
    )
    assert load_promotion_config(target) == expected
    assert load_promotion_config(str(target)) == expected


def test_load_promotion_config_normalizes_integral_floats(tmp_path: Path) -> None:
    payload = {
        "min_trading_days": 0,
        "min_closed_trades": 0,
        "max_drawdown": 1,
        "min_annual_over_drawdown": 0,
        "min_total_return": 0,
    }
    target = _write_text(tmp_path, payload)
    loaded = load_promotion_config(target)
    assert loaded.max_drawdown == 1.0
    assert isinstance(loaded.max_drawdown, float)
    assert isinstance(loaded.min_annual_over_drawdown, float)
    assert isinstance(loaded.min_total_return, float)


def test_load_promotion_config_missing_file_names_path(tmp_path: Path) -> None:
    target = tmp_path / "missing-promotion.json"
    with pytest.raises(ValueError) as excinfo:
        load_promotion_config(target)
    assert str(target) in str(excinfo.value)


def test_load_promotion_config_rejects_invalid_path_type() -> None:
    with pytest.raises(ValueError, match="path"):
        load_promotion_config(123)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "text",
    ["", "{", "not json", "[1, 2, 3]", '"text"', "null", "60"],
    ids=["empty", "truncated", "plain-text", "array", "string", "null", "number"],
)
def test_load_promotion_config_rejects_bad_json(tmp_path: Path, text: str) -> None:
    target = _write_text(tmp_path, text)
    with pytest.raises(ValueError) as excinfo:
        load_promotion_config(target)
    assert str(target) in str(excinfo.value)


@pytest.mark.parametrize("missing_key", PROMOTION_CONFIG_KEYS)
def test_load_promotion_config_requires_every_key(
    tmp_path: Path, missing_key: str
) -> None:
    payload = _valid_config_dict()
    del payload[missing_key]
    target = _write_text(tmp_path, payload)
    with pytest.raises(ValueError) as excinfo:
        load_promotion_config(target)
    message = str(excinfo.value)
    assert missing_key in message
    assert str(target) in message


def test_load_promotion_config_rejects_unknown_key(tmp_path: Path) -> None:
    payload = _valid_config_dict()
    payload["unexpected"] = 1
    target = _write_text(tmp_path, payload)
    with pytest.raises(ValueError) as excinfo:
        load_promotion_config(target)
    message = str(excinfo.value)
    assert "unexpected" in message
    assert str(target) in message


@pytest.mark.parametrize(
    "overrides",
    [
        {"min_trading_days": True},
        {"min_trading_days": 59.5},
        {"min_trading_days": -1},
        {"min_closed_trades": 4.0},
        {"max_drawdown": 0.0},
        {"max_drawdown": 1.5},
        {"max_drawdown": -0.15},
        {"max_drawdown": "0.15"},
        {"min_annual_over_drawdown": -1.0},
        {"min_total_return": -0.01},
    ],
    ids=_config_case_id,
)
def test_load_promotion_config_rejects_invalid_values(
    tmp_path: Path, overrides: dict
) -> None:
    payload = _valid_config_dict()
    payload.update(overrides)
    target = _write_text(tmp_path, payload)
    with pytest.raises(ValueError) as excinfo:
        load_promotion_config(target)
    message = str(excinfo.value)
    assert str(target) in message
    field = next(iter(overrides))
    assert field in message


def test_load_promotion_config_rejects_non_finite_numbers(tmp_path: Path) -> None:
    text = (
        '{"min_trading_days": 60, "min_closed_trades": 5, "max_drawdown": NaN, '
        '"min_annual_over_drawdown": 1.0, "min_total_return": 0.0}'
    )
    target = _write_text(tmp_path, text)
    with pytest.raises(ValueError, match="max_drawdown"):
        load_promotion_config(target)


# ---------------------------------------------------------------------------
# 年化助手：1+total<=0 特判与溢出
# ---------------------------------------------------------------------------


def test_annualize_return_formula() -> None:
    assert _annualize_return(0.0, 100) == 0.0
    assert _annualize_return(0.1, 365) == pytest.approx(0.1)
    assert _annualize_return(0.21, 2) == pytest.approx(1.21 ** (365 / 2) - 1)


def test_annualize_return_nonpositive_growth_returns_minus_one() -> None:
    assert _annualize_return(-1.0, 365) == -1.0
    assert _annualize_return(-1.5, 10) == -1.0
    assert _annualize_return(-2.0, 1) == -1.0


def test_annualize_return_overflow_returns_inf() -> None:
    assert math.isinf(_annualize_return(1000.0, 1))
    assert _annualize_return(1000.0, 1) > 0


# ---------------------------------------------------------------------------
# 手算口径：回撤 / 年化 / 基准超额 / calmar
# ---------------------------------------------------------------------------


def test_hand_computed_metrics_drawdown_annual_benchmark_calmar() -> None:
    dates = ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"]
    equity = _equity_frame(
        dates, [100.0, 120.0, 90.0, 108.0], [3000.0, 3100.0, 3050.0, 3300.0]
    )
    m = summarize_performance(equity, pd.DataFrame(), 100.0)

    assert list(m) == METRIC_KEYS
    # calendar_days = (2024-01-04 - 2024-01-01).days + 1 = 4
    assert m["trading_days"] == 4
    assert m["total_return"] == pytest.approx(108.0 / 100.0 - 1.0)
    annual = 1.08 ** (365 / 4) - 1
    assert m["annual_return"] == pytest.approx(annual)
    assert m["benchmark_return"] == pytest.approx(3300.0 / 3000.0 - 1.0)
    benchmark_annual = 1.10 ** (365 / 4) - 1
    assert m["benchmark_annual"] == pytest.approx(benchmark_annual)
    assert m["excess_annual"] == pytest.approx(annual - benchmark_annual)
    assert m["excess_annual"] < 0  # 1.08 < 1.10：跑输基准

    # 峰 120（01-02）→ 谷 90（01-03）：回撤 = 1 - 90/120 = 0.25
    assert m["max_drawdown"] == pytest.approx(0.25)
    assert m["max_drawdown_start"] == "2024-01-02"
    assert m["max_drawdown_end"] == "2024-01-03"
    assert m["annual_over_drawdown"] == pytest.approx(annual / 0.25)

    # 日收益（首日相对初始资金）：[0%, +20%, -25%, +20%]，样本标准差 ddof=1
    expected_returns = pd.Series([0.0, 0.2, -0.25, 0.2])
    assert m["daily_std"] == pytest.approx(expected_returns.std(ddof=1))


def test_max_drawdown_uses_peak_before_trough() -> None:
    dates = [f"2024-01-0{i}" for i in range(1, 7)]
    equity = _equity_frame(
        dates, [100.0, 110.0, 99.0, 121.0, 90.0, 95.0], [3000.0] * 6
    )
    m = summarize_performance(equity, pd.DataFrame(), 100.0)
    # 浅回撤 99/110-1=-10%；深回撤 90/121-1=-25.62%（峰在 01-04）
    assert m["max_drawdown"] == pytest.approx(1.0 - 90.0 / 121.0)
    assert m["max_drawdown_start"] == "2024-01-04"
    assert m["max_drawdown_end"] == "2024-01-05"


def test_max_drawdown_peak_uses_last_equal_peak() -> None:
    dates = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
    equity = _equity_frame(dates, [100.0, 120.0, 120.0, 90.0], [3000.0] * 4)
    m = summarize_performance(equity, pd.DataFrame(), 100.0)
    assert m["max_drawdown"] == pytest.approx(0.25)
    assert m["max_drawdown_start"] == "2024-01-04"
    assert m["max_drawdown_end"] == "2024-01-05"


def test_total_return_uses_initial_capital_not_first_equity_row() -> None:
    dates = pd.bdate_range("2024-01-02", periods=2)
    equity = _equity_frame(dates, [100.0, 110.0], [3000.0, 3000.0])
    m = summarize_performance(equity, pd.DataFrame(), 50.0)
    assert m["total_return"] == pytest.approx(110.0 / 50.0 - 1.0)
    # 首日收益相对初始资金：100/50-1=+100%；次日 110/100-1=+10%
    assert m["daily_std"] == pytest.approx(pd.Series([1.0, 0.1]).std(ddof=1))


def test_dates_in_metrics_are_iso_strings_and_json_serializable() -> None:
    result = evaluate_promotion(_passing_equity(), _passing_trades(), CAPITAL)
    m = result["metrics"]
    assert isinstance(m["max_drawdown_start"], str)
    assert isinstance(m["max_drawdown_end"], str)
    payload = json.dumps(result, ensure_ascii=False)
    assert json.loads(payload)["passed"] is True


# ---------------------------------------------------------------------------
# 零回撤特判 / 单行 / 1+total<=0
# ---------------------------------------------------------------------------


def test_zero_drawdown_positive_return_gives_inf_calmar() -> None:
    dates = pd.bdate_range("2024-01-02", periods=3)
    equity = _equity_frame(dates, [100.0, 101.0, 102.0], [3000.0, 3010.0, 3020.0])
    m = summarize_performance(equity, pd.DataFrame(), 100.0)
    assert m["total_return"] == pytest.approx(0.02)
    assert m["max_drawdown"] == 0.0
    assert m["max_drawdown_start"] == "2024-01-02"
    assert m["max_drawdown_end"] == "2024-01-02"
    assert math.isinf(m["annual_over_drawdown"])
    assert m["annual_over_drawdown"] > 0


def test_zero_drawdown_nonpositive_return_gives_zero_calmar() -> None:
    dates = pd.bdate_range("2024-01-02", periods=2)
    flat = _equity_frame(dates, [100.0, 100.0], [3000.0, 3000.0])

    m = summarize_performance(flat, pd.DataFrame(), 100.0)
    assert m["total_return"] == 0.0
    assert m["max_drawdown"] == 0.0
    assert m["annual_over_drawdown"] == 0.0

    # 首末相同（零回撤）但相对初始资金亏损：total<0 → calmar=0.0
    m2 = summarize_performance(flat, pd.DataFrame(), 200.0)
    assert m2["total_return"] == pytest.approx(-0.5)
    assert m2["max_drawdown"] == 0.0
    assert m2["annual_over_drawdown"] == 0.0


def test_zero_drawdown_calmar_check_passes_with_inf() -> None:
    dates = pd.bdate_range("2024-01-02", periods=3)
    equity = _equity_frame(dates, [100.0, 101.0, 102.0], [3000.0, 3010.0, 3020.0])
    result = evaluate_promotion(equity, pd.DataFrame(), 100.0)
    checks = {c["key"]: c for c in result["checks"]}
    assert checks["max_drawdown"]["passed"] is True
    assert checks["total_return"]["passed"] is True
    assert checks["excess_annual"]["passed"] is True
    assert checks["annual_over_drawdown"]["passed"] is True
    assert math.isinf(checks["annual_over_drawdown"]["actual"])
    assert checks["trading_days"]["passed"] is False
    assert checks["closed_trades"]["passed"] is False
    assert result["passed"] is False


def test_single_row_equity_is_handled_gracefully() -> None:
    equity = _equity_frame(["2024-01-02"], [105.0], [3300.0])
    m = summarize_performance(equity, pd.DataFrame(), 100.0)
    assert m["trading_days"] == 1
    assert m["total_return"] == pytest.approx(0.05)
    assert m["annual_return"] == pytest.approx(1.05 ** 365 - 1)
    assert m["benchmark_return"] == 0.0
    assert m["benchmark_annual"] == 0.0
    assert m["excess_annual"] == pytest.approx(1.05 ** 365 - 1)
    assert m["max_drawdown"] == 0.0
    assert m["max_drawdown_start"] == "2024-01-02"
    assert m["max_drawdown_end"] == "2024-01-02"
    assert math.isinf(m["annual_over_drawdown"])
    assert m["closed_trades"] == 0
    assert m["win_rate"] is None
    assert m["profit_loss_ratio"] is None
    assert m["avg_trade_pnl"] == 0.0
    assert m["max_single_loss"] == 0.0
    assert m["daily_std"] == 0.0


def test_total_return_rounding_to_minus_one_uses_minus_one_annual() -> None:
    dates = pd.bdate_range("2024-01-02", periods=2)
    equity = _equity_frame(dates, [1e-9, 1e-9], [3000.0, 3000.0])
    m = summarize_performance(equity, pd.DataFrame(), 1e12)
    # 1e-9/1e12 - 1 在 float64 下舍入为 -1.0：触发 1+total<=0 分支
    assert m["total_return"] == -1.0
    assert m["annual_return"] == -1.0
    assert m["max_drawdown"] == 0.0
    assert m["annual_over_drawdown"] == 0.0


# ---------------------------------------------------------------------------
# 输入校验与排序
# ---------------------------------------------------------------------------


def test_unsorted_equity_is_sorted_and_input_untouched() -> None:
    equity = _equity_frame(
        ["2024-01-04", "2024-01-02", "2024-01-03"],
        [108.0, 100.0, 120.0],
        [3300.0, 3000.0, 3050.0],
    )
    original = equity.copy(deep=True)
    m = summarize_performance(equity, pd.DataFrame(), 100.0)
    pd.testing.assert_frame_equal(equity, original)
    # 排序后：100 → 120 → 108；峰 120（01-03）→ 谷 108（01-04）
    assert m["total_return"] == pytest.approx(0.08)
    assert m["benchmark_return"] == pytest.approx(0.10)
    assert m["max_drawdown"] == pytest.approx(0.10)
    assert m["max_drawdown_start"] == "2024-01-03"
    assert m["max_drawdown_end"] == "2024-01-04"


def test_middle_index_close_nan_is_allowed() -> None:
    equity = _equity_frame(
        ["2024-01-02", "2024-01-03", "2024-01-04"],
        [100.0, 101.0, 102.0],
        [3000.0, np.nan, 3300.0],
    )
    m = summarize_performance(equity, pd.DataFrame(), 100.0)
    assert m["benchmark_return"] == pytest.approx(0.10)


def test_extra_columns_are_ignored() -> None:
    equity = _ok_equity().assign(note=["a", "b", "c"])
    trades = _trades_frame(_ok_trade_rows()).assign(note=["x", "y"])
    m = summarize_performance(equity, trades, 100.0)
    assert m["closed_trades"] == 1
    assert m["avg_trade_pnl"] == pytest.approx(1100.0 - 1000.0 - 5.0 - 6.0)


_INVALID_EQUITY_FRAMES = [
    pytest.param("not a frame", id="not-dataframe"),
    pytest.param(
        pd.DataFrame({"date": ["2024-01-02"], "equity": [100.0]}),
        id="missing-index-close",
    ),
    pytest.param(
        pd.DataFrame({"date": ["2024-01-02"], "index_close": [3000.0]}),
        id="missing-equity",
    ),
    pytest.param(
        pd.DataFrame({"equity": [100.0], "index_close": [3000.0]}),
        id="missing-date",
    ),
    pytest.param(
        pd.DataFrame(columns=["date", "equity", "index_close"]), id="empty"
    ),
    pytest.param(
        _equity_frame(
            ["2024-01-02", "2024-01-02"], [100.0, 101.0], [3000.0, 3010.0]
        ),
        id="duplicate-dates",
    ),
    pytest.param(
        _equity_frame(
            ["not-a-date", "2024-01-03"], [100.0, 101.0], [3000.0, 3010.0]
        ),
        id="bad-date",
    ),
    pytest.param(
        pd.DataFrame({
            "date": [20240102, 20240103],
            "equity": [100.0, 101.0],
            "index_close": [3000.0, 3010.0],
        }),
        id="numeric-date",
    ),
    pytest.param(
        _equity_frame([pd.NaT, "2024-01-03"], [100.0, 101.0], [3000.0, 3010.0]),
        id="nat-date",
    ),
    pytest.param(
        pd.DataFrame({
            "date": pd.to_datetime(["2024-01-02"]).tz_localize("Asia/Shanghai"),
            "equity": [100.0],
            "index_close": [3000.0],
        }),
        id="tz-aware-date",
    ),
    pytest.param(
        _equity_frame(["2024-01-02", "2024-01-03"], [100.0, np.nan], [3000.0, 3010.0]),
        id="nan-equity",
    ),
    pytest.param(
        _equity_frame(["2024-01-02", "2024-01-03"], [100.0, np.inf], [3000.0, 3010.0]),
        id="inf-equity",
    ),
    pytest.param(
        _equity_frame(["2024-01-02", "2024-01-03"], [100.0, 0.0], [3000.0, 3010.0]),
        id="zero-equity",
    ),
    pytest.param(
        _equity_frame(["2024-01-02", "2024-01-03"], [100.0, -5.0], [3000.0, 3010.0]),
        id="negative-equity",
    ),
    pytest.param(
        pd.DataFrame({
            "date": ["2024-01-02", "2024-01-03"],
            "equity": ["100", "101"],
            "index_close": [3000.0, 3010.0],
        }),
        id="string-equity",
    ),
    pytest.param(
        pd.DataFrame({
            "date": ["2024-01-02", "2024-01-03"],
            "equity": [True, False],
            "index_close": [3000.0, 3010.0],
        }),
        id="bool-equity",
    ),
    pytest.param(
        _equity_frame(["2024-01-02", "2024-01-03"], [100.0, 101.0], [np.nan, 3010.0]),
        id="nan-first-index",
    ),
    pytest.param(
        _equity_frame(["2024-01-02", "2024-01-03"], [100.0, 101.0], [3000.0, np.nan]),
        id="nan-last-index",
    ),
    pytest.param(
        _equity_frame(["2024-01-02", "2024-01-03"], [100.0, 101.0], [0.0, 3010.0]),
        id="zero-first-index",
    ),
    pytest.param(
        _equity_frame(["2024-01-02", "2024-01-03"], [100.0, 101.0], [3000.0, -1.0]),
        id="negative-last-index",
    ),
    pytest.param(
        pd.DataFrame({
            "date": ["2024-01-02", "2024-01-03"],
            "equity": [100.0, 101.0],
            "index_close": ["3000", "3010"],
        }),
        id="string-index",
    ),
]


@pytest.mark.parametrize("bad_equity", _INVALID_EQUITY_FRAMES)
def test_equity_validation_errors(bad_equity) -> None:
    with pytest.raises(ValueError):
        summarize_performance(bad_equity, pd.DataFrame(), 100000.0)


def test_equity_error_messages_name_the_problem() -> None:
    with pytest.raises(ValueError, match="index_close"):
        summarize_performance(
            pd.DataFrame({"date": ["2024-01-02"], "equity": [100.0]}),
            pd.DataFrame(),
            100.0,
        )
    with pytest.raises(ValueError, match="不得为空"):
        summarize_performance(
            pd.DataFrame(columns=["date", "equity", "index_close"]),
            pd.DataFrame(),
            100.0,
        )
    with pytest.raises(ValueError, match="2024-01-03"):
        summarize_performance(
            _equity_frame(
                ["2024-01-02", "2024-01-03"], [100.0, np.nan], [3000.0, 3010.0]
            ),
            pd.DataFrame(),
            100.0,
        )
    with pytest.raises(ValueError, match="2024-01-02"):
        summarize_performance(
            _equity_frame(
                ["2024-01-02", "2024-01-03"], [100.0, 101.0], [np.nan, 3010.0]
            ),
            pd.DataFrame(),
            100.0,
        )
    with pytest.raises(ValueError, match="时区"):
        summarize_performance(
            pd.DataFrame({
                "date": pd.to_datetime(["2024-01-02"]).tz_localize("Asia/Shanghai"),
                "equity": [100.0],
                "index_close": [3000.0],
            }),
            pd.DataFrame(),
            100.0,
        )


@pytest.mark.parametrize(
    "capital",
    [0, 0.0, -100.0, float("nan"), float("inf"), True, "100", None],
    ids=["zero-int", "zero-float", "negative", "nan", "inf", "bool", "str", "none"],
)
def test_initial_capital_validation(capital) -> None:
    with pytest.raises(ValueError):
        summarize_performance(_ok_equity(), pd.DataFrame(), capital)


_INVALID_TRADES = [
    pytest.param("not a frame", id="not-dataframe"),
    pytest.param(
        pd.DataFrame([{"date": "2024-01-02", "side": "buy", "price": 10.0, "shares": 100}]),
        id="missing-cost",
    ),
    pytest.param(
        pd.DataFrame([
            {"date": "2024-01-02", "side": "buy", "price": 10.0, "shares": 100, "cost": 5.0},
            {"date": "2024-01-03", "side": "hold", "price": 11.0, "shares": 100, "cost": 6.0},
        ]),
        id="bad-side",
    ),
    pytest.param(_trades_frame([("2024-01-02", "BUY", 10.0, 100, 5.0)]), id="side-case-sensitive"),
    pytest.param(_trades_frame([("2024-01-02", "buy", np.nan, 100, 5.0)]), id="nan-price"),
    pytest.param(_trades_frame([("2024-01-02", "buy", 0.0, 100, 5.0)]), id="zero-price"),
    pytest.param(_trades_frame([("2024-01-02", "buy", -1.0, 100, 5.0)]), id="negative-price"),
    pytest.param(_trades_frame([("2024-01-02", "buy", 10.0, 0, 5.0)]), id="zero-shares"),
    pytest.param(_trades_frame([("2024-01-02", "buy", 10.0, -100, 5.0)]), id="negative-shares"),
    pytest.param(_trades_frame([("2024-01-02", "buy", 10.0, 100.5, 5.0)]), id="fractional-shares"),
    pytest.param(_trades_frame([("2024-01-02", "buy", 10.0, np.nan, 5.0)]), id="nan-shares"),
    pytest.param(_trades_frame([("2024-01-02", "buy", 10.0, 100, -1.0)]), id="negative-cost"),
    pytest.param(_trades_frame([("2024-01-02", "buy", 10.0, 100, np.nan)]), id="nan-cost"),
    pytest.param(_trades_frame([("2024-01-02", "buy", 10.0, 100, np.inf)]), id="inf-cost"),
    pytest.param(_trades_frame([("bad-date", "buy", 10.0, 100, 5.0)]), id="bad-date"),
    pytest.param(
        pd.DataFrame({
            "date": [20240102],
            "side": ["buy"],
            "price": [10.0],
            "shares": [100],
            "cost": [5.0],
        }),
        id="numeric-date",
    ),
    pytest.param(
        pd.DataFrame({
            "date": [pd.NaT],
            "side": ["buy"],
            "price": [10.0],
            "shares": [100],
            "cost": [5.0],
        }),
        id="nat-date",
    ),
    pytest.param(
        pd.DataFrame({
            "date": ["2024-01-02"],
            "side": ["buy"],
            "price": [10.0],
            "shares": [True],
            "cost": [5.0],
        }),
        id="bool-shares",
    ),
    pytest.param(
        pd.DataFrame({
            "date": ["2024-01-02"],
            "side": ["buy"],
            "price": ["10"],
            "shares": [100],
            "cost": [5.0],
        }),
        id="string-price",
    ),
    pytest.param(_trades_frame([("2024-01-03", "sell", 10.0, 100, 5.0)]), id="sell-without-buy"),
    pytest.param(
        _trades_frame([
            ("2024-01-02", "buy", 10.0, 100, 5.0),
            ("2024-01-03", "sell", 10.0, 200, 5.0),
        ]),
        id="oversell",
    ),
    pytest.param(
        _trades_frame([
            ("2024-01-06", "buy", 10.0, 100, 5.0),
            ("2024-01-03", "sell", 10.0, 100, 5.0),
        ]),
        id="buy-is-after-sell-by-date",
    ),
]


@pytest.mark.parametrize("bad_trades", _INVALID_TRADES)
def test_trades_validation_errors(bad_trades) -> None:
    with pytest.raises(ValueError):
        summarize_performance(_ok_equity(), bad_trades, 100000.0)


def test_trade_error_messages_name_problem_date_or_column() -> None:
    with pytest.raises(ValueError, match="cost"):
        summarize_performance(
            _ok_equity(),
            pd.DataFrame([{"date": "2024-01-02", "side": "buy", "price": 10.0, "shares": 100}]),
            100.0,
        )
    with pytest.raises(ValueError, match="2024-01-03"):
        summarize_performance(
            _ok_equity(),
            _trades_frame([("2024-01-03", "sell", 10.0, 100, 5.0)]),
            100.0,
        )
    with pytest.raises(ValueError, match="2024-01-04"):
        summarize_performance(
            _ok_equity(),
            _trades_frame([
                ("2024-01-02", "buy", 10.0, 100, 5.0),
                ("2024-01-04", "sell", 10.0, 200, 5.0),
            ]),
            100.0,
        )
    with pytest.raises(ValueError, match="side"):
        summarize_performance(
            _ok_equity(),
            _trades_frame([("2024-01-03", "hold", 10.0, 100, 5.0)]),
            100.0,
        )
    with pytest.raises(ValueError, match="2024-01-03"):
        summarize_performance(
            _ok_equity(),
            _trades_frame([("2024-01-03", "buy", 10.0, 100, -1.0)]),
            100.0,
        )
    with pytest.raises(ValueError, match="shares"):
        summarize_performance(
            _ok_equity(),
            _trades_frame([("2024-01-03", "buy", 10.0, 10.5, 0.0)]),
            100.0,
        )


# ---------------------------------------------------------------------------
# FIFO 平仓、胜率、盈亏比
# ---------------------------------------------------------------------------


def test_fifo_closed_trades_win_rate_profit_loss_ratio_hand_computed() -> None:
    trades = _trades_frame([
        ("2024-01-02", "buy", 10.00, 100, 5.00),   # B1：100 股，费用 5
        ("2024-01-05", "buy", 12.00, 200, 7.00),   # B2：200 股，费用 7
        ("2024-01-10", "sell", 15.00, 150, 12.00), # S1：150 股，费用 12 → B1 100 + B2 50
        ("2024-01-15", "sell", 11.00, 150, 9.00),  # S2：150 股，费用 9 → B2 剩余 150
        ("2024-01-16", "buy", 20.00, 100, 5.00),   # B3：期末未平仓，忽略
    ])
    dates = pd.bdate_range("2024-01-02", periods=3)
    equity = _equity_frame(dates, [100.0, 100.0, 100.0], [3000.0] * 3)
    m = summarize_performance(equity, trades, 100.0)

    # 配对 1（B1×S1，100 股）：1500 - 1000 - 5*(100/100) - 12*(100/150) = 487.00
    # 配对 2（B2×S1，50 股）：750 - 600 - 7*(50/200) - 12*(50/150) = 144.25
    # 配对 3（B2×S2，150 股）：1650 - 1800 - 5.25 - 9 = -164.25
    assert m["closed_trades"] == 3
    assert m["win_rate"] == pytest.approx(2 / 3)
    avg_win = (487.0 + 144.25) / 2
    assert m["profit_loss_ratio"] == pytest.approx(avg_win / 164.25)
    assert m["avg_trade_pnl"] == pytest.approx((487.0 + 144.25 - 164.25) / 3)
    assert m["max_single_loss"] == pytest.approx(164.25)


def test_fifo_matches_by_date_then_preserves_input_order_and_does_not_mutate() -> None:
    # 输入故意乱序：01-05 的卖单写在 01-02 两笔买单之前；
    # 同日两笔买单按输入顺序先进先出（B 在前，先匹配 B）。
    trades = _trades_frame([
        ("2024-01-05", "sell", 15.0, 100, 0.0),
        ("2024-01-02", "buy", 20.0, 100, 4.0),   # B
        ("2024-01-02", "buy", 10.0, 100, 2.0),   # A
    ])
    original = trades.copy(deep=True)
    equity = _equity_frame(
        ["2024-01-02", "2024-01-05"], [100.0, 100.0], [3000.0, 3000.0]
    )
    m = summarize_performance(equity, trades, 100.0)
    pd.testing.assert_frame_equal(trades, original)
    assert m["closed_trades"] == 1
    # 先匹配 B（20.0）：1500 - 2000 - 4 - 0 = -504；A 期末未平仓被忽略
    assert m["avg_trade_pnl"] == pytest.approx(1500.0 - 2000.0 - 4.0)
    assert m["win_rate"] == 0.0
    assert m["profit_loss_ratio"] == 0.0  # 有亏损但无盈利
    assert m["max_single_loss"] == pytest.approx(504.0)


def test_fifo_same_date_input_order_is_preserved() -> None:
    trades = _trades_frame([
        ("2024-01-02", "buy", 10.0, 100, 2.0),   # A 在前
        ("2024-01-02", "buy", 20.0, 100, 4.0),   # B 在后
        ("2024-01-05", "sell", 15.0, 100, 0.0),
    ])
    equity = _equity_frame(
        ["2024-01-02", "2024-01-05"], [100.0, 100.0], [3000.0, 3000.0]
    )
    m = summarize_performance(equity, trades, 100.0)
    assert m["closed_trades"] == 1
    # 先匹配 A（10.0）：1500 - 1000 - 2 = +498
    assert m["avg_trade_pnl"] == pytest.approx(1500.0 - 1000.0 - 2.0)
    assert m["win_rate"] == 1.0
    assert m["profit_loss_ratio"] is None
    assert m["max_single_loss"] == 0.0


def test_partial_close_records_closed_trade_and_ignores_remainder() -> None:
    trades = _trades_frame([
        ("2024-01-02", "buy", 10.0, 200, 10.0),   # 费用 10，按股 0.05
        ("2024-01-05", "sell", 12.0, 100, 2.0),   # 卖 100 股，费用 2
    ])
    equity = _equity_frame(
        ["2024-01-02", "2024-01-05"], [100.0, 100.0], [3000.0, 3000.0]
    )
    m = summarize_performance(equity, trades, 100.0)
    assert m["closed_trades"] == 1
    # 1200 - 1000 - 5 - 2 = +193；剩余 100 股未平仓忽略
    assert m["avg_trade_pnl"] == pytest.approx(193.0)
    assert m["win_rate"] == 1.0
    assert m["profit_loss_ratio"] is None
    assert m["max_single_loss"] == 0.0


def test_one_sell_closing_two_buys_counts_two_closed_trades() -> None:
    trades = _trades_frame([
        ("2024-01-02", "buy", 10.0, 100, 0.0),
        ("2024-01-03", "buy", 12.0, 100, 0.0),
        ("2024-01-04", "sell", 13.0, 200, 0.0),
    ])
    equity = _equity_frame(
        ["2024-01-02", "2024-01-04"], [100.0, 100.0], [3000.0, 3000.0]
    )
    m = summarize_performance(equity, trades, 100.0)
    assert m["closed_trades"] == 2
    # 配对 1：(13-10)*100 = +300；配对 2：(13-12)*100 = +100
    assert m["avg_trade_pnl"] == pytest.approx(200.0)
    assert m["win_rate"] == 1.0


def test_all_losing_trades() -> None:
    trades = _trades_frame([
        ("2024-01-02", "buy", 20.0, 100, 0.0),
        ("2024-01-03", "sell", 19.0, 100, 0.0),   # -100
        ("2024-01-04", "buy", 20.0, 100, 0.0),
        ("2024-01-05", "sell", 17.0, 100, 0.0),   # -300
    ])
    dates = pd.bdate_range("2024-01-02", periods=4)
    equity = _equity_frame(dates, [100.0] * 4, [3000.0] * 4)
    m = summarize_performance(equity, trades, 100.0)
    assert m["closed_trades"] == 2
    assert m["win_rate"] == 0.0
    assert m["profit_loss_ratio"] == 0.0
    assert m["avg_trade_pnl"] == pytest.approx(-200.0)
    assert m["max_single_loss"] == pytest.approx(300.0)


def test_breakeven_trade_is_neither_win_nor_loss() -> None:
    trades = _trades_frame([
        ("2024-01-02", "buy", 10.0, 100, 0.0),
        ("2024-01-03", "sell", 10.0, 100, 0.0),
    ])
    equity = _equity_frame(
        ["2024-01-02", "2024-01-03"], [100.0, 100.0], [3000.0, 3000.0]
    )
    m = summarize_performance(equity, trades, 100.0)
    assert m["closed_trades"] == 1
    assert m["win_rate"] == 0.0
    assert m["profit_loss_ratio"] is None  # 无亏损
    assert m["avg_trade_pnl"] == 0.0
    assert m["max_single_loss"] == 0.0


# ---------------------------------------------------------------------------
# evaluate_promotion：六项检查
# ---------------------------------------------------------------------------


def test_passing_case_all_checks_true() -> None:
    equity, trades = _passing_equity(), _passing_trades()
    result = evaluate_promotion(equity, trades, CAPITAL)

    assert set(result) == {"passed", "checks", "metrics", "failures"}
    assert result["passed"] is True
    assert result["failures"] == []
    assert [c["key"] for c in result["checks"]] == CHECK_KEYS
    assert all(set(c) == {"key", "label", "passed", "actual", "threshold"} for c in result["checks"])
    assert all(c["passed"] is True for c in result["checks"])
    assert result["metrics"] == summarize_performance(equity, trades, CAPITAL)

    labels = [c["label"] for c in result["checks"]]
    assert len(set(labels)) == 6
    assert all(isinstance(label, str) and label for label in labels)

    by_key = {c["key"]: c for c in result["checks"]}
    assert by_key["trading_days"]["actual"] == 60
    assert by_key["trading_days"]["threshold"] == 60
    assert by_key["closed_trades"]["actual"] == 5
    assert by_key["closed_trades"]["threshold"] == 5
    assert isinstance(by_key["trading_days"]["threshold"], int)
    assert isinstance(by_key["closed_trades"]["threshold"], int)
    assert by_key["total_return"]["threshold"] == 0.0
    assert by_key["excess_annual"]["threshold"] == 0.0
    assert by_key["max_drawdown"]["threshold"] == 0.15
    assert by_key["annual_over_drawdown"]["threshold"] == 1.0

    m = result["metrics"]
    assert list(m) == METRIC_KEYS
    assert m["trading_days"] == 60
    assert m["closed_trades"] == 5
    assert m["total_return"] == pytest.approx(0.2)
    assert m["max_drawdown"] == pytest.approx(0.07)
    assert m["max_drawdown_start"] == "2024-02-12"  # dates[29]
    assert m["max_drawdown_end"] == "2024-02-13"    # dates[30]
    assert m["win_rate"] == pytest.approx(1.0)
    assert m["profit_loss_ratio"] is None
    assert m["avg_trade_pnl"] == pytest.approx(89.0)
    assert m["max_single_loss"] == 0.0
    assert m["excess_annual"] > 0
    assert m["annual_over_drawdown"] >= 1.0


def test_evaluate_promotion_reports_config_thresholds() -> None:
    config = PromotionConfig(
        min_trading_days=10,
        min_closed_trades=2,
        max_drawdown=0.5,
        min_annual_over_drawdown=0.5,
        min_total_return=0.01,
    )
    result = evaluate_promotion(
        _passing_equity(), _passing_trades(), CAPITAL, config
    )
    assert result["passed"] is True
    thresholds = {c["key"]: c["threshold"] for c in result["checks"]}
    assert thresholds == {
        "trading_days": 10,
        "closed_trades": 2,
        "total_return": 0.01,
        "excess_annual": 0.0,
        "max_drawdown": 0.5,
        "annual_over_drawdown": 0.5,
    }


def test_evaluate_promotion_rejects_non_config() -> None:
    for bad in ({"min_trading_days": 60}, 60, "config"):
        with pytest.raises(ValueError, match="PromotionConfig"):
            evaluate_promotion(
                _passing_equity(), _passing_trades(), CAPITAL, bad
            )


def test_trading_days_check_fails_alone() -> None:
    config = PromotionConfig(min_trading_days=61)
    result = evaluate_promotion(_passing_equity(), _passing_trades(), CAPITAL, config)
    check = _assert_only_failed(result, "trading_days")
    assert check["actual"] == 60
    assert check["threshold"] == 61


def test_closed_trades_check_fails_alone() -> None:
    config = PromotionConfig(min_closed_trades=6)
    result = evaluate_promotion(_passing_equity(), _passing_trades(), CAPITAL, config)
    check = _assert_only_failed(result, "closed_trades")
    assert check["actual"] == 5
    assert check["threshold"] == 6


def test_total_return_check_fails_alone_and_is_strict() -> None:
    equity, trades = _passing_equity(), _passing_trades()
    m = summarize_performance(equity, trades, CAPITAL)
    config = PromotionConfig(min_total_return=m["total_return"])
    result = evaluate_promotion(equity, trades, CAPITAL, config)
    check = _assert_only_failed(result, "total_return")
    assert check["actual"] == check["threshold"]


def test_excess_annual_check_fails_alone_when_underperforming_benchmark() -> None:
    dates = pd.bdate_range("2024-01-02", periods=N_DAYS)
    # 总收益 +5%、无回撤（calmar=inf 通过），但指数 +10% → 仅跑输基准
    equity = pd.DataFrame({
        "date": dates,
        "equity": [100000.0 + 5000.0 * i / (N_DAYS - 1) for i in range(N_DAYS)],
        "index_close": [3000.0 + 300.0 * i / (N_DAYS - 1) for i in range(N_DAYS)],
    })
    result = evaluate_promotion(equity, _passing_trades(), CAPITAL)
    check = _assert_only_failed(result, "excess_annual")
    assert check["actual"] < 0
    assert check["threshold"] == 0.0
    m = result["metrics"]
    assert m["total_return"] == pytest.approx(0.05)
    assert m["max_drawdown"] == 0.0
    assert math.isinf(m["annual_over_drawdown"])


def test_max_drawdown_check_fails_alone_when_drawdown_too_deep() -> None:
    equity = _passing_equity()
    equity.loc[30, "equity"] = equity.loc[29, "equity"] * 0.80  # 单日 -20%
    result = evaluate_promotion(equity, _passing_trades(), CAPITAL)
    check = _assert_only_failed(result, "max_drawdown")
    assert check["actual"] == pytest.approx(0.20)
    assert check["threshold"] == 0.15
    m = result["metrics"]
    assert m["max_drawdown_start"] == "2024-02-12"
    assert m["max_drawdown_end"] == "2024-02-13"
    assert m["annual_over_drawdown"] >= 1.0


def test_annual_over_drawdown_check_fails_alone() -> None:
    dates = pd.bdate_range("2024-01-02", periods=N_DAYS)
    equity_values = []
    for i in range(N_DAYS):
        if i <= 40:
            equity_values.append(100.0 + 10.0 * i / 40)          # 100 → 110
        elif i <= 45:
            equity_values.append(110.0 - (110.0 - 96.8) * (i - 40) / 5)  # → 96.8
        else:
            equity_values.append(96.8 + (102.0 - 96.8) * (i - 45) / 14)  # → 102
    equity = pd.DataFrame({
        "date": dates,
        "equity": equity_values,
        "index_close": [3000.0] * N_DAYS,
    })
    result = evaluate_promotion(equity, _passing_trades(), 100.0)
    check = _assert_only_failed(result, "annual_over_drawdown")
    m = result["metrics"]
    assert m["total_return"] == pytest.approx(0.02)
    assert m["max_drawdown"] == pytest.approx(13.2 / 110.0)
    assert m["max_drawdown_start"] == "2024-02-27"  # dates[40]
    assert m["max_drawdown_end"] == "2024-03-05"    # dates[45]
    assert 0.0 < m["annual_over_drawdown"] < 1.0
    assert check["actual"] == m["annual_over_drawdown"]
    assert check["threshold"] == 1.0


def test_threshold_boundaries_inclusive_and_strict() -> None:
    equity, trades = _passing_equity(), _passing_trades()
    m = summarize_performance(equity, trades, CAPITAL)
    at_boundary = PromotionConfig(
        min_trading_days=60,
        min_closed_trades=5,
        max_drawdown=m["max_drawdown"],
        min_annual_over_drawdown=m["annual_over_drawdown"],
        min_total_return=m["total_return"] - 1e-9,
    )
    ok = evaluate_promotion(equity, trades, CAPITAL, at_boundary)
    assert ok["passed"] is True

    # total_return 为严格大于：等于阈值不通过
    strict_total = replace(at_boundary, min_total_return=m["total_return"])
    _assert_only_failed(
        evaluate_promotion(equity, trades, CAPITAL, strict_total), "total_return"
    )
    # max_drawdown 为 <=：略低于实际值即不通过
    strict_dd = replace(at_boundary, max_drawdown=m["max_drawdown"] - 1e-12)
    _assert_only_failed(
        evaluate_promotion(equity, trades, CAPITAL, strict_dd), "max_drawdown"
    )
    # annual_over_drawdown 为 >=：略高于实际值即不通过
    strict_calmar = replace(
        at_boundary, min_annual_over_drawdown=m["annual_over_drawdown"] + 1e-9
    )
    _assert_only_failed(
        evaluate_promotion(equity, trades, CAPITAL, strict_calmar),
        "annual_over_drawdown",
    )


def test_empty_trades_fails_closed_trades_check() -> None:
    empties = [
        pd.DataFrame(),
        pd.DataFrame(columns=["date", "side", "price", "shares", "cost"]),
    ]
    for empty in empties:
        result = evaluate_promotion(_passing_equity(), empty, CAPITAL)
        _assert_only_failed(result, "closed_trades")
        m = result["metrics"]
        assert m["closed_trades"] == 0
        assert m["win_rate"] is None
        assert m["profit_loss_ratio"] is None
        assert m["avg_trade_pnl"] == 0.0
        assert m["max_single_loss"] == 0.0


def test_failures_describe_failed_checks() -> None:
    result = evaluate_promotion(_passing_equity(), pd.DataFrame(), CAPITAL)
    assert result["passed"] is False
    failed = [c for c in result["checks"] if not c["passed"]]
    assert [c["key"] for c in failed] == ["closed_trades"]
    assert len(result["failures"]) == 1
    message = result["failures"][0]
    assert failed[0]["label"] in message
    assert "0" in message
    assert "5" in message


def test_declining_equity_fails_multiple_checks() -> None:
    dates = pd.bdate_range("2024-01-02", periods=4)
    equity = _equity_frame(
        dates,
        [100.0, 110.0, 95.0, 96.0],
        [3000.0, 3050.0, 3100.0, 3200.0],
    )
    result = evaluate_promotion(equity, pd.DataFrame(), 100.0)
    assert result["passed"] is False
    failed = [c["key"] for c in result["checks"] if not c["passed"]]
    assert failed == [
        "trading_days",
        "closed_trades",
        "total_return",
        "excess_annual",
        "annual_over_drawdown",
    ]
    assert len(result["failures"]) == 5
    for check in result["checks"]:
        if not check["passed"]:
            assert any(check["label"] in msg for msg in result["failures"])
    m = result["metrics"]
    assert m["total_return"] == pytest.approx(-0.04)
    assert m["max_drawdown"] == pytest.approx(15.0 / 110.0)
    assert m["max_drawdown_start"] == "2024-01-03"
    assert m["max_drawdown_end"] == "2024-01-04"
    assert m["annual_return"] < 0
    assert m["annual_over_drawdown"] < 1.0
    # 最大回撤 13.64% <= 15%：该项通过
    checks = {c["key"]: c for c in result["checks"]}
    assert checks["max_drawdown"]["passed"] is True
