"""Task 4 离线测试：Stage 4 ETF 单标的买入持有回测。

全部使用 tmp_path 下的合成 ETF 缓存 CSV，不读取真实 ``data/cache/etf_bs``、不联网。

口径（设计 §9 + Controller 口径裁定）：
- 首日收盘价买入；股数 = 能负担的最大 100 股整手（**含** ``DEFAULT_PARAMS`` 买入费用，
  不融资、现金不为负）；余钱留存；持有到最后一行；不中途加减仓；
- ``daily``：date, cash, market_value = shares*close, equity = cash + market_value；
- ``metrics`` = ``performance_metrics(daily, initial_capital)``：买入费用已扣、不计
  尚未发生的卖出费用；running peak 以 initial_capital 为起始基线；
- ``net_after_sell``：最后收盘价卖出全部份额，扣卖出费用（含印花税）后的净期末权益/
  净总收益/净年化（同一 365 自然日公式，calendar_days = diff + 1）；
- 区间覆盖：请求 start >= 缓存首日、end <= 缓存末日；区间内取 [start, end] 的缓存行，
  非交易日边界自然落到区间内首/尾行；越界（缓存未覆盖）或区间内不足 2 行 → ValueError，
  不静默缩短/延长区间；
- ``trades`` 只有 1 行买入（无卖出成交行）；``reason == "buy_and_hold"``。
"""

from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from bubble.cost import DEFAULT_PARAMS, trade_cost
from bubble.stage4.etf import EtfResult, run_etf_buy_hold
from bubble.stage4.metrics import performance_metrics

CAPITAL = 100_000.0


def _write_etf(
    cache_dir: Path,
    code: str,
    dates: list[str],
    closes: list[float],
    *,
    columns: str = "full",
) -> Path:
    """写合成 ETF 缓存（``full`` 仿真实缓存 11 列；``minimal`` 仅 date,close）。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{code}.csv"
    if columns == "minimal":
        frame = pd.DataFrame({"date": dates, "close": closes})
    else:
        frame = pd.DataFrame(
            {
                "date": dates,
                "open": closes,
                "high": closes,
                "low": closes,
                "close": closes,
                "prev_close": [closes[0], *closes[:-1]],
                "volume": [1_000_000.0] * len(dates),
                "amount": [1_000_000.0 * value for value in closes],
                "tradestatus": [1] * len(dates),
                "source": ["synthetic"] * len(dates),
                "snapshot_date": ["2026-12-21"] * len(dates),
            }
        )
    frame.to_csv(path, index=False, encoding="utf-8")
    return path


def _assert_json_safe(value: Any, path: str = "root") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            assert isinstance(key, str), f"{path}.{key} 的键不是字符串"
            _assert_json_safe(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_json_safe(item, f"{path}[{index}]")
    elif isinstance(value, bool) or value is None or isinstance(value, str):
        return
    elif isinstance(value, (int, float, np.integer, np.floating)):
        assert math.isfinite(float(value)), f"{path} 非有限：{value!r}"
    else:
        raise AssertionError(f"{path} 不是 JSON 基础类型：{type(value).__name__}")
    json.dumps(value, allow_nan=False)


def _iso_dates(series: pd.Series) -> list[str]:
    return [pd.Timestamp(value).strftime("%Y-%m-%d") for value in series]


# ---------------------------------------------------------------------------
# 手算主场景：一个完整年度、先涨后跌再新高
# ---------------------------------------------------------------------------

MAIN_DATES = ["2024-01-02", "2024-06-03", "2024-09-02", "2024-12-31"]
MAIN_CLOSES = [10.0, 11.0, 9.0, 12.0]


def _main_result(tmp_path: Path) -> EtfResult:
    cache_dir = tmp_path / "etf_bs"
    _write_etf(cache_dir, "sh510300", MAIN_DATES, MAIN_CLOSES)
    results = run_etf_buy_hold(
        ["510300"],
        start="20240102",
        end="20241231",
        initial_capital=CAPITAL,
        cache_dir=cache_dir,
    )
    assert len(results) == 1
    return results[0]


def test_hand_computed_buy_shares_cash_daily_trades(tmp_path: Path) -> None:
    result = _main_result(tmp_path)
    assert isinstance(result, EtfResult)
    assert result.code == "sh510300"

    # 手算买入：整手 100 股 × 10 元。裸算 100 手(10000 股) 成交额 100000 + 费用 401
    # 超过 100000 → 只能买 99 手 = 9900 股；卖出费用 535.788 见下。
    # buy: 佣金 max(99000*0.003, 5)=297；过户 0.99；滑点 99；印花 0 → 396.99
    expected_shares = 9_900
    expected_buy_cost = 396.99
    expected_cash = CAPITAL - 99_000.0 - expected_buy_cost  # 603.01
    expected_market_value = [expected_shares * close for close in MAIN_CLOSES]
    expected_equity = [expected_cash + value for value in expected_market_value]

    trades = result.trades
    assert list(trades.columns) == ["date", "code", "side", "price", "shares", "cost", "reason"]
    assert len(trades) == 1  # 只有买入行；没有卖出成交行
    trade = trades.iloc[0]
    assert pd.Timestamp(trade["date"]) == pd.Timestamp("2024-01-02")
    assert trade["code"] == "sh510300"
    assert trade["side"] == "buy"
    assert float(trade["price"]) == pytest.approx(10.0)
    assert int(trade["shares"]) == expected_shares
    assert int(trade["shares"]) % 100 == 0  # 100 股整手
    assert float(trade["cost"]) == pytest.approx(expected_buy_cost)
    assert trade["reason"] == "buy_and_hold"
    assert float(trade["cost"]) == pytest.approx(
        trade_cost({"side": "buy", "price": 10.0, "shares": expected_shares}, DEFAULT_PARAMS)["total"]
    )

    daily = result.daily
    assert list(daily.columns) == ["date", "cash", "market_value", "equity"]
    assert len(daily) == 4
    assert _iso_dates(daily["date"]) == MAIN_DATES
    assert pd.api.types.is_datetime64_any_dtype(daily["date"])
    assert daily["cash"].to_numpy() == pytest.approx([expected_cash] * 4, rel=1e-15, abs=1e-12)
    assert daily["market_value"].to_numpy() == pytest.approx(expected_market_value, rel=1e-15)
    assert daily["equity"].to_numpy() == pytest.approx(expected_equity, rel=1e-15)
    assert (daily["cash"] >= 0.0).all()
    # 现金 + 市值 == 权益；现金恒定（不再交易）。
    assert np.allclose(daily["cash"] + daily["market_value"], daily["equity"], rtol=1e-15, atol=1e-9)


def test_hand_computed_metrics_include_buy_fee_and_initial_baseline(tmp_path: Path) -> None:
    result = _main_result(tmp_path)
    daily = result.daily
    expected_cash = CAPITAL - 99_000.0 - 396.99
    expected_equity = [expected_cash + 9_900.0 * close for close in MAIN_CLOSES]
    expected_final = expected_equity[-1]  # 119403.01（未扣卖出费用）
    expected_total = expected_final / CAPITAL - 1.0  # 0.1940301

    metrics = result.metrics
    # `metrics` 必须就是共享指标函数对 daily 的结果（含买入费用、不含卖出费用）。
    assert metrics == performance_metrics(daily, CAPITAL)
    assert metrics["initial_capital"] == pytest.approx(CAPITAL)
    assert metrics["final_equity"] == pytest.approx(expected_final)
    assert metrics["total_return"] == pytest.approx(expected_total, rel=1e-15)
    assert metrics["trading_days"] == 4
    # 2024-01-02 → 2024-12-31：首尾自然日均计入 = 364 + 1 = 365。
    assert metrics["calendar_days"] == 365
    assert metrics["start_date"] == "2024-01-02"
    assert metrics["end_date"] == "2024-12-31"
    # 恰好 365 自然日 → 年化 == 总收益。
    assert metrics["annualized_return"] == pytest.approx(expected_total, rel=1e-12)

    # 回撤：初始基线 100000 → 首日 99603.01（买入费用 0.39699%）→ 峰 109503.01
    # （2024-06-03）→ 谷 89703.01（2024-09-02）：19800 / 109503.01。
    expected_mdd = (expected_equity[1] - expected_equity[2]) / expected_equity[1]
    assert expected_mdd == pytest.approx(19_800.0 / 109_503.01, rel=1e-15)
    assert metrics["max_drawdown"] == pytest.approx(expected_mdd, rel=1e-12)
    assert metrics["max_drawdown_peak_date"] == "2024-06-03"
    assert metrics["max_drawdown_trough_date"] == "2024-09-02"

    # 波动：首日相对 initial 的收益也计入（4 个日收益观察，ddof=1）。
    returns = [
        expected_equity[0] / CAPITAL - 1.0,
        expected_equity[1] / expected_equity[0] - 1.0,
        expected_equity[2] / expected_equity[1] - 1.0,
        expected_equity[3] / expected_equity[2] - 1.0,
    ]
    expected_vol = float(np.std(returns, ddof=1) * math.sqrt(252.0))
    assert metrics["annualized_volatility"] == pytest.approx(expected_vol, rel=1e-12)
    assert metrics["calmar"] == pytest.approx(
        metrics["annualized_return"] / expected_mdd, rel=1e-12
    )
    _assert_json_safe(metrics)


def test_hand_computed_net_after_sell_charges_sell_cost(tmp_path: Path) -> None:
    result = _main_result(tmp_path)
    expected_buy_cost = 396.99
    expected_cash = CAPITAL - 99_000.0 - expected_buy_cost
    final_before_sell = expected_cash + 9_900.0 * 12.0  # 119403.01

    # 卖出 9900 股 @ 12：成交额 118800；佣金 356.4；印花税 59.4；过户 1.188；滑点 118.8
    # → 卖出费用 535.788；净期末 118867.222。
    expected_sell_cost = 535.788
    expected_after_sell = final_before_sell - expected_sell_cost
    expected_net_total = expected_after_sell / CAPITAL - 1.0

    net = result.net_after_sell
    assert net["sell_cost"] == pytest.approx(expected_sell_cost, rel=1e-15)
    assert net["final_equity"] == pytest.approx(expected_after_sell, rel=1e-15)
    assert net["final_equity_after_sell"] == pytest.approx(expected_after_sell, rel=1e-15)
    assert net["total_return"] == pytest.approx(expected_net_total, rel=1e-15)
    # 同样 calendar_days = 365 → 年化 == 净总收益。
    assert net["annualized_return"] == pytest.approx(expected_net_total, rel=1e-12)
    assert net["sell_price"] == pytest.approx(12.0)
    assert net["sell_shares"] == 9_900
    assert net["sell_date"] == "2024-12-31"
    assert net["sell_amount"] == pytest.approx(118_800.0)
    assert net["sell_cost"] == pytest.approx(
        trade_cost({"side": "sell", "price": 12.0, "shares": 9_900}, DEFAULT_PARAMS)["total"]
    )

    # 卖出费用只在净口径扣除；metrics 的期末权益不含尚未发生的卖出费用。
    assert result.metrics["final_equity"] == pytest.approx(final_before_sell, rel=1e-15)
    assert result.metrics["final_equity"] - net["sell_cost"] == pytest.approx(
        net["final_equity"], rel=1e-15
    )
    assert net["total_return"] < result.metrics["total_return"]
    _assert_json_safe(net)


def test_summary_schema_matches_metrics_and_net_after_sell(tmp_path: Path) -> None:
    result = _main_result(tmp_path)
    summary = result.summary
    expected_cash = CAPITAL - 99_000.0 - 396.99
    expected_final = expected_cash + 9_900.0 * 12.0
    expected_after_sell = expected_final - 535.788

    expected_keys = {
        "code",
        "requested_start",
        "requested_end",
        "start_date",
        "end_date",
        "initial_capital",
        "buy_date",
        "buy_price",
        "shares",
        "buy_amount",
        "buy_cost",
        "leftover_cash",
        "final_close",
        "final_equity",
        "sell_cost",
        "final_equity_after_sell",
        "total_return",
        "annualized_return",
        "net_total_return",
        "net_annualized_return",
        "trading_days",
        "calendar_days",
        "net_after_sell",
        "yearly",
    }
    assert expected_keys <= set(summary)
    assert summary["code"] == "sh510300"
    # 请求用 YYYYMMDD；summary 中统一为 ISO 日期；有效区间 = 实际首尾行。
    assert summary["requested_start"] == "2024-01-02"
    assert summary["requested_end"] == "2024-12-31"
    assert summary["start_date"] == "2024-01-02"
    assert summary["end_date"] == "2024-12-31"
    assert summary["initial_capital"] == pytest.approx(CAPITAL)
    assert summary["buy_date"] == "2024-01-02"
    assert summary["buy_price"] == pytest.approx(10.0)
    assert summary["shares"] == 9_900
    assert summary["shares"] % 100 == 0
    assert summary["buy_amount"] == pytest.approx(99_000.0)
    assert summary["buy_cost"] == pytest.approx(396.99)
    assert summary["leftover_cash"] == pytest.approx(expected_cash, rel=1e-15)
    assert summary["final_close"] == pytest.approx(12.0)
    assert summary["final_equity"] == pytest.approx(expected_final, rel=1e-15)
    assert summary["sell_cost"] == pytest.approx(535.788)
    assert summary["final_equity_after_sell"] == pytest.approx(expected_after_sell, rel=1e-15)
    assert summary["total_return"] == pytest.approx(result.metrics["total_return"])
    assert summary["annualized_return"] == pytest.approx(result.metrics["annualized_return"])
    assert summary["net_total_return"] == pytest.approx(result.net_after_sell["total_return"])
    assert summary["net_annualized_return"] == pytest.approx(
        result.net_after_sell["annualized_return"]
    )
    assert summary["trading_days"] == 4
    assert summary["calendar_days"] == 365
    assert summary["net_after_sell"] == result.net_after_sell

    # 年度表现也放在 summary 里，便于 report/CLI 直接落 yearly.csv。
    yearly = summary["yearly"]
    assert isinstance(yearly, list) and len(yearly) == 1
    row = yearly[0]
    assert row["year"] == 2024
    assert row["start_date"] == "2024-01-02"
    assert row["end_date"] == "2024-12-31"
    assert row["start_equity"] == pytest.approx(CAPITAL)
    assert row["end_equity"] == pytest.approx(expected_final)
    assert row["return"] == pytest.approx(expected_final / CAPITAL - 1.0)
    assert row["max_drawdown"] == pytest.approx(result.metrics["max_drawdown"])
    assert row["trading_days"] == 4
    _assert_json_safe(summary)


def test_etf_result_is_frozen_and_daily_does_not_alias_cache(tmp_path: Path) -> None:
    result = _main_result(tmp_path)
    params = dataclasses.is_dataclass(result)
    assert params is True
    assert EtfResult.__dataclass_params__.frozen is True
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.code = "sz159915"  # type: ignore[misc]

    # 每日权益为独立 DataFrame；调用方修改不会影响再次运行的结果（确定性）。
    cache_dir = tmp_path / "etf_bs"
    again = run_etf_buy_hold(
        ["510300"], start="2024-01-02", end="2024-12-31", cache_dir=cache_dir
    )[0]
    pd.testing.assert_frame_equal(result.daily, again.daily)
    pd.testing.assert_frame_equal(result.trades, again.trades)
    assert result.metrics == again.metrics
    assert result.summary == again.summary
    assert result.net_after_sell == again.net_after_sell
    assert result.daily is not again.daily
    result.daily.loc[0, "equity"] = -1.0
    assert again.daily.loc[0, "equity"] > 0.0


# ---------------------------------------------------------------------------
# 整手与费用边界
# ---------------------------------------------------------------------------


def test_lot_sizing_uses_max_whole_lots_affordable_after_fees(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    _write_etf(cache_dir, "sh510300", ["2024-01-02", "2024-01-03"], [10.0, 10.5])

    # 资金 10500：1000 股成交额 10000 + 费用 40.1 = 10040.1 <= 10500 → 买满 1000 股，
    # 余钱 459.9（不是“永远少买一手”）。
    result = run_etf_buy_hold(
        ["510300"], start="2024-01-02", end="2024-01-03", initial_capital=10_500.0, cache_dir=cache_dir
    )[0]
    assert result.summary["shares"] == 1_000
    assert result.summary["buy_cost"] == pytest.approx(40.1)
    assert result.summary["leftover_cash"] == pytest.approx(459.9)
    assert (result.daily["cash"] >= 0.0).all()

    # 资金 10000：1000 股需 10000 + 40.1 = 10040.1 > 10000 → 退到 900 股：
    # 成交额 9000 + 费用 (27 + 0.09 + 9 = 36.09) = 9036.09 <= 10000，余 963.91。
    result2 = run_etf_buy_hold(
        ["510300"], start="2024-01-02", end="2024-01-03", initial_capital=10_000.0, cache_dir=cache_dir
    )[0]
    assert result2.summary["shares"] == 900
    assert result2.summary["buy_cost"] == pytest.approx(36.09)
    assert result2.summary["leftover_cash"] == pytest.approx(963.91)
    assert result2.trades.iloc[0]["shares"] == 900
    assert result2.daily["cash"].iloc[0] == pytest.approx(963.91)
    assert result2.daily["equity"].iloc[0] == pytest.approx(963.91 + 900 * 10.0)
    assert result2.daily["equity"].iloc[1] == pytest.approx(963.91 + 900 * 10.5)


def test_two_lots_that_look_affordable_but_fees_push_over_are_reduced(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    # 价格 2.0：资金 100000 裸算 500 手 = 50000 股 (100000 元)，含费用 100400.2 > 100000；
    # 499 手 = 99800 + 400.198 = 100200.198 > 100000；498 手 = 99600 + 399.396 = 99999.396 ≤ 100000。
    _write_etf(cache_dir, "sz159915", ["2024-01-02", "2024-01-03"], [2.0, 2.2])
    result = run_etf_buy_hold(
        ["159915"], start="2024-01-02", end="2024-01-03", initial_capital=CAPITAL, cache_dir=cache_dir
    )[0]
    assert result.code == "sz159915"
    assert result.summary["shares"] == 49_800
    assert result.summary["buy_cost"] == pytest.approx(399.396)
    assert result.summary["leftover_cash"] == pytest.approx(0.604, abs=1e-9)
    assert result.daily["cash"].iloc[0] == pytest.approx(0.604, abs=1e-9)
    assert result.daily["cash"].iloc[0] >= 0.0
    assert result.daily["equity"].iloc[-1] == pytest.approx(0.604 + 49_800 * 2.2, rel=1e-12)


@pytest.mark.parametrize(
    ("price", "capital"),
    [
        (10.0, 1_000.0),  # 一手成交额恰好 1000，但含费用 1006.01 > 1000
        (100.0, 9_999.0),  # 一手 10000 都买不起
        (10.0, 0.5),
    ],
)
def test_unaffordable_one_lot_raises_value_error_with_code_and_capital(
    tmp_path: Path, price: float, capital: float
) -> None:
    cache_dir = tmp_path / "etf_bs"
    _write_etf(cache_dir, "sh510300", ["2024-01-02", "2024-01-03"], [price, price * 1.1])
    with pytest.raises(ValueError, match="sh510300") as excinfo:
        run_etf_buy_hold(
            ["510300"],
            start="2024-01-02",
            end="2024-01-03",
            initial_capital=capital,
            cache_dir=cache_dir,
        )
    message = str(excinfo.value)
    assert "不足以买入 1 手" in message
    assert "100 股" in message
    assert f"{capital:.2f}" in message
    assert "sh510300" in message


# ---------------------------------------------------------------------------
# 费用、平价与下跌场景
# ---------------------------------------------------------------------------


def test_flat_prices_only_buy_fee_lost_but_counted_in_mdd_and_volatility(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    _write_etf(cache_dir, "sh510300", ["2024-01-02", "2024-01-03"], [10.0, 10.0])
    result = run_etf_buy_hold(
        ["510300"], start="2024-01-02", end="2024-01-03", initial_capital=CAPITAL, cache_dir=cache_dir
    )[0]
    expected_cash = CAPITAL - 99_000.0 - 396.99
    expected_equity = expected_cash + 99_000.0  # 99603.01，两日相同
    metrics = result.metrics

    assert result.summary["buy_cost"] == pytest.approx(396.99)
    assert metrics["final_equity"] == pytest.approx(expected_equity, rel=1e-15)
    assert metrics["total_return"] == pytest.approx(expected_equity / CAPITAL - 1.0, rel=1e-15)
    assert metrics["calendar_days"] == 2
    assert metrics["annualized_return"] == pytest.approx(
        (expected_equity / CAPITAL) ** (365.0 / 2.0) - 1.0, rel=1e-12
    )
    # 买入费用体现在首日相对 initial 的下跌：MDD = 396.99 / 100000；峰为初始基线。
    assert metrics["max_drawdown"] == pytest.approx(396.99 / CAPITAL, rel=1e-12)
    assert metrics["max_drawdown_peak_date"] is None
    assert metrics["max_drawdown_trough_date"] == "2024-01-02"
    assert metrics["calmar"] == pytest.approx(
        metrics["annualized_return"] / metrics["max_drawdown"], rel=1e-12
    )
    # 2 个日收益（首日 -0.0039699、次日 0.0）→ 样本波动率有定义。
    first_return = expected_equity / CAPITAL - 1.0
    expected_vol = float(np.std([first_return, 0.0], ddof=1) * math.sqrt(252.0))
    assert metrics["annualized_volatility"] == pytest.approx(expected_vol, rel=1e-12)

    # 净口径：卖出费用 = 297 + 49.5 + 0.99 + 99 = 446.49；净期末 99156.52。
    net = result.net_after_sell
    assert net["sell_cost"] == pytest.approx(446.49)
    assert net["final_equity"] == pytest.approx(expected_equity - 446.49, rel=1e-15)
    assert net["total_return"] == pytest.approx((expected_equity - 446.49) / CAPITAL - 1.0, rel=1e-15)
    assert net["annualized_return"] == pytest.approx(
        ((expected_equity - 446.49) / CAPITAL) ** (365.0 / 2.0) - 1.0, rel=1e-12
    )
    assert net["total_return"] < metrics["total_return"] < 0.0
    _assert_json_safe(result.summary)


def test_declining_prices_negative_return_mdd_and_net_loss(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    _write_etf(cache_dir, "sh510300", ["2024-01-02", "2024-01-03", "2024-01-04"], [10.0, 8.0, 9.0])
    result = run_etf_buy_hold(
        ["510300"], start="2024-01-02", end="2024-01-04", initial_capital=CAPITAL, cache_dir=cache_dir
    )[0]
    cash = CAPITAL - 99_000.0 - 396.99
    equity = [cash + 9_900.0 * close for close in (10.0, 8.0, 9.0)]  # 99603.01, 79803.01, 89703.01
    metrics = result.metrics

    assert metrics["final_equity"] == pytest.approx(equity[-1], rel=1e-15)
    assert metrics["total_return"] == pytest.approx(equity[-1] / CAPITAL - 1.0, rel=1e-15)
    assert metrics["total_return"] < 0.0
    assert metrics["calendar_days"] == 3
    assert metrics["annualized_return"] == pytest.approx(
        (equity[-1] / CAPITAL) ** (365.0 / 3.0) - 1.0, rel=1e-12
    )
    assert metrics["annualized_return"] < 0.0
    # 峰 = 初始基线 100000（首日 99603.01 未超过它）→ 谷 = 79803.01（2024-01-03）。
    assert metrics["max_drawdown"] == pytest.approx((CAPITAL - equity[1]) / CAPITAL, rel=1e-12)
    assert metrics["max_drawdown_peak_date"] is None
    assert metrics["max_drawdown_trough_date"] == "2024-01-03"
    assert metrics["calmar"] is not None and metrics["calmar"] < 0.0
    returns = [equity[0] / CAPITAL - 1.0, equity[1] / equity[0] - 1.0, equity[2] / equity[1] - 1.0]
    expected_vol = float(np.std(returns, ddof=1) * math.sqrt(252.0))
    assert metrics["annualized_volatility"] == pytest.approx(expected_vol, rel=1e-12)

    # 卖出 9900 @ 9：佣金 267.3 + 印花 44.55 + 过户 0.891 + 滑点 89.1 = 401.841。
    net = result.net_after_sell
    assert net["sell_cost"] == pytest.approx(401.841)
    assert net["final_equity"] == pytest.approx(equity[-1] - 401.841, rel=1e-15)
    assert net["total_return"] == pytest.approx((equity[-1] - 401.841) / CAPITAL - 1.0, rel=1e-15)
    assert net["total_return"] < metrics["total_return"]
    assert net["sell_date"] == "2024-01-04"
    assert net["sell_price"] == pytest.approx(9.0)
    _assert_json_safe(result.summary)


# ---------------------------------------------------------------------------
# 区间过滤 / 非交易日边界 / 覆盖校验
# ---------------------------------------------------------------------------

RANGE_DATES = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08", "2024-01-09"]
RANGE_CLOSES = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]


def _range_cache(tmp_path: Path) -> Path:
    cache_dir = tmp_path / "etf_bs"
    _write_etf(cache_dir, "sh510300", RANGE_DATES, RANGE_CLOSES)
    return cache_dir


def test_requested_subrange_uses_first_row_in_range_as_buy_day(tmp_path: Path) -> None:
    cache_dir = _range_cache(tmp_path)
    result = run_etf_buy_hold(
        ["510300"], start="2024-01-04", end="2024-01-08", initial_capital=CAPITAL, cache_dir=cache_dir
    )[0]
    assert _iso_dates(result.daily["date"]) == ["2024-01-04", "2024-01-05", "2024-01-08"]
    # 必须用区间内首行 12.0 买入（不是缓存首日 10.0）：8300 股，费用 399.396。
    assert result.summary["buy_date"] == "2024-01-04"
    assert result.summary["buy_price"] == pytest.approx(12.0)
    assert result.summary["shares"] == 8_300
    assert result.summary["buy_cost"] == pytest.approx(399.396)
    assert result.summary["leftover_cash"] == pytest.approx(0.604, abs=1e-9)
    assert result.summary["requested_start"] == "2024-01-04"
    assert result.summary["requested_end"] == "2024-01-08"
    assert result.summary["start_date"] == "2024-01-04"
    assert result.summary["end_date"] == "2024-01-08"
    assert result.metrics["start_date"] == "2024-01-04"
    assert result.metrics["end_date"] == "2024-01-08"
    assert result.metrics["trading_days"] == 3
    assert result.metrics["calendar_days"] == 5  # (01-08 - 01-04).days + 1
    assert result.summary["final_close"] == pytest.approx(14.0)
    assert result.summary["final_equity"] == pytest.approx(
        0.604 + 8_300 * 14.0, abs=1e-9
    )
    # 不得混入区间外行（10.0 / 11.0 / 15.0）。
    assert result.daily["market_value"].tolist() == pytest.approx([99_600.0, 107_900.0, 116_200.0])
    assert result.trades.iloc[0]["date"] == pd.Timestamp("2024-01-04")
    # 净卖出 @ 14：成交额 116200 → 348.6 + 58.1 + 1.162 + 116.2 = 524.062。
    assert result.net_after_sell["sell_cost"] == pytest.approx(524.062)
    assert result.net_after_sell["sell_price"] == pytest.approx(14.0)
    assert result.net_after_sell["sell_date"] == "2024-01-08"


def test_non_trading_weekend_boundaries_snap_to_first_and_last_rows_in_range(tmp_path: Path) -> None:
    cache_dir = _range_cache(tmp_path)
    # start=周六 2024-01-06（区间内首个交易日 01-08）→ end=01-09；共 2 行。
    result = run_etf_buy_hold(
        ["510300"], start="2024-01-06", end="2024-01-09", initial_capital=CAPITAL, cache_dir=cache_dir
    )[0]
    assert _iso_dates(result.daily["date"]) == ["2024-01-08", "2024-01-09"]
    assert result.summary["requested_start"] == "2024-01-06"
    assert result.summary["requested_end"] == "2024-01-09"
    assert result.summary["start_date"] == "2024-01-08"
    assert result.summary["end_date"] == "2024-01-09"
    assert result.summary["buy_date"] == "2024-01-08"
    assert result.summary["buy_price"] == pytest.approx(14.0)
    # 7100 股：成交额 99400 + 费用 398.594 = 99798.594 <= 100000；余 201.406。
    assert result.summary["shares"] == 7_100
    assert result.summary["buy_cost"] == pytest.approx(398.594)
    assert result.summary["leftover_cash"] == pytest.approx(201.406, abs=1e-9)
    assert result.summary["trading_days"] == 2
    assert result.metrics["calendar_days"] == 2  # (01-09 - 01-08).days + 1
    # 2 行 → 2 个日收益（首日相对 initial + 次日）→ 波动率有定义。
    equity = result.daily["equity"].to_numpy()
    returns = [equity[0] / CAPITAL - 1.0, equity[1] / equity[0] - 1.0]
    expected_vol = float(np.std(returns, ddof=1) * math.sqrt(252.0))
    assert result.metrics["annualized_volatility"] == pytest.approx(expected_vol, rel=1e-12)
    # 首日相对 initial 的买入费用跌 398.594/100000 → MDD 峰为初始基线。
    assert result.metrics["max_drawdown"] == pytest.approx(398.594 / CAPITAL, rel=1e-12)
    assert result.metrics["max_drawdown_peak_date"] is None
    assert result.metrics["max_drawdown_trough_date"] == "2024-01-08"
    # 净卖出 7100 @ 15：成交额 106500 → 319.5 + 53.25 + 1.065 + 106.5 = 480.315。
    assert result.net_after_sell["sell_cost"] == pytest.approx(480.315)
    assert result.net_after_sell["sell_price"] == pytest.approx(15.0)
    assert result.net_after_sell["sell_date"] == "2024-01-09"
    assert result.net_after_sell["final_equity"] == pytest.approx(
        equity[-1] - 480.315, rel=1e-15
    )


def test_request_before_cache_start_is_rejected_not_silently_shortened(tmp_path: Path) -> None:
    cache_dir = _range_cache(tmp_path)
    with pytest.raises(ValueError, match="早于缓存首日") as excinfo:
        run_etf_buy_hold(
            ["510300"], start="2024-01-01", end="2024-01-08", cache_dir=cache_dir
        )
    message = str(excinfo.value)
    assert "sh510300" in message
    assert "2024-01-01" in message
    assert "2024-01-02" in message
    assert "不静默缩短" in message


def test_request_after_cache_end_is_rejected_not_silently_shortened(tmp_path: Path) -> None:
    cache_dir = _range_cache(tmp_path)
    with pytest.raises(ValueError, match="晚于缓存末日") as excinfo:
        run_etf_buy_hold(
            ["510300"], start="2024-01-02", end="2024-01-10", cache_dir=cache_dir
        )
    message = str(excinfo.value)
    assert "sh510300" in message
    assert "2024-01-10" in message
    assert "2024-01-09" in message
    assert "不静默缩短" in message


def test_request_range_with_no_trading_rows_raises(tmp_path: Path) -> None:
    cache_dir = _range_cache(tmp_path)
    # 周六~周日：请求区间在缓存首尾之内，但没有任何缓存行。
    with pytest.raises(ValueError, match="没有交易日") as excinfo:
        run_etf_buy_hold(
            ["510300"], start="2024-01-06", end="2024-01-07", cache_dir=cache_dir
        )
    message = str(excinfo.value)
    assert "sh510300" in message
    assert "2024-01-06" in message
    assert "2024-01-07" in message
    assert "0 个交易日" in message


def test_request_range_with_single_trading_row_raises(tmp_path: Path) -> None:
    cache_dir = _range_cache(tmp_path)
    for start, end in (("2024-01-05", "2024-01-05"), ("2024-01-05", "2024-01-07")):
        with pytest.raises(ValueError, match="至少需要 2") as excinfo:
            run_etf_buy_hold(["510300"], start=start, end=end, cache_dir=cache_dir)
        message = str(excinfo.value)
        assert "sh510300" in message
        assert "仅 1 个交易日" in message
        assert "不静默延长" in message


def test_start_after_end_raises_value_error(tmp_path: Path) -> None:
    cache_dir = _range_cache(tmp_path)
    with pytest.raises(ValueError, match="不能晚于"):
        run_etf_buy_hold(["510300"], start="2024-01-08", end="2024-01-04", cache_dir=cache_dir)


# ---------------------------------------------------------------------------
# codes 归一化 / 顺序 / 去重 / 非法输入
# ---------------------------------------------------------------------------


def test_codes_are_normalized_deduplicated_and_keep_requested_order(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    _write_etf(cache_dir, "sh510300", ["2024-01-02", "2024-01-03"], [10.0, 11.0])
    _write_etf(cache_dir, "sz159915", ["2024-01-02", "2024-01-03"], [2.0, 2.2])
    results = run_etf_buy_hold(
        ["159915", "sh510300", "510300", "sz159915"],
        start="2024-01-02",
        end="2024-01-03",
        initial_capital=CAPITAL,
        cache_dir=cache_dir,
    )
    assert [item.code for item in results] == ["sz159915", "sh510300"]
    first, second = results
    assert first.summary["buy_price"] == pytest.approx(2.0)
    assert first.summary["shares"] == 49_800
    assert second.summary["buy_price"] == pytest.approx(10.0)
    assert second.summary["shares"] == 9_900
    # 每只 ETF 独立以相同初始资金起算。
    assert first.metrics["initial_capital"] == pytest.approx(CAPITAL)
    assert second.metrics["initial_capital"] == pytest.approx(CAPITAL)
    assert first.metrics["final_equity"] == pytest.approx(0.604 + 49_800 * 2.2, abs=1e-9)
    assert second.metrics["final_equity"] == pytest.approx(
        CAPITAL - 99_000.0 - 396.99 + 9_900 * 11.0, abs=1e-9
    )


@pytest.mark.parametrize(
    ("codes", "match"),
    [
        ([], "codes 为空"),
        (None, "codes 必须是"),
        ("510300", "codes 必须是"),
        (b"510300", "codes 必须是"),
        (42, "codes 必须是"),
    ],
)
def test_invalid_codes_raise_value_error(tmp_path: Path, codes: Any, match: str) -> None:
    cache_dir = tmp_path / "etf_bs"
    cache_dir.mkdir()
    with pytest.raises(ValueError, match=match):
        run_etf_buy_hold(
            codes, start="2024-01-02", end="2024-01-03", cache_dir=cache_dir
        )


def test_missing_etf_file_raises_value_error_naming_code_and_path(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    cache_dir.mkdir()
    with pytest.raises(ValueError, match="sh518880") as excinfo:
        run_etf_buy_hold(
            ["518880"], start="2024-01-02", end="2024-01-03", cache_dir=cache_dir
        )
    assert "不存在" in str(excinfo.value)
    assert "sh518880.csv" in str(excinfo.value)


@pytest.mark.parametrize("capital", [0.0, -1.0, float("nan"), float("inf"), True, "100000"])
def test_invalid_initial_capital_raises_value_error(tmp_path: Path, capital: Any) -> None:
    cache_dir = tmp_path / "etf_bs"
    _write_etf(cache_dir, "sh510300", ["2024-01-02", "2024-01-03"], [10.0, 11.0])
    with pytest.raises(ValueError, match="initial_capital"):
        run_etf_buy_hold(
            ["510300"],
            start="2024-01-02",
            end="2024-01-03",
            initial_capital=capital,
            cache_dir=cache_dir,
        )


@pytest.mark.parametrize(
    ("start", "end", "match"),
    [
        ("not-a-date", "2024-01-03", "start"),
        ("2024-01-02", "not-a-date", "end"),
        ("2024/01/02", "2024-01-03", "start"),
        (None, "2024-01-03", "start"),
        ("2024-01-02", None, "end"),
    ],
)
def test_invalid_start_end_dates_raise_value_error(
    tmp_path: Path, start: Any, end: Any, match: str
) -> None:
    cache_dir = tmp_path / "etf_bs"
    _write_etf(cache_dir, "sh510300", ["2024-01-02", "2024-01-03"], [10.0, 11.0])
    with pytest.raises(ValueError, match=match):
        run_etf_buy_hold(["510300"], start=start, end=end, cache_dir=cache_dir)


# ---------------------------------------------------------------------------
# 缓存文件 / 最小列 / GB18030
# ---------------------------------------------------------------------------


def test_minimal_date_close_cache_columns_and_gb18030_encoding_are_supported(tmp_path: Path) -> None:
    cache_dir = tmp_path / "etf_bs"
    cache_dir.mkdir(parents=True)
    # 最小必需列 date, close；GB18030 编码（含中文备注列），load_etf_frame 回退读取。
    csv_text = "date,close,备注\n2024-01-02,10.0,测试一\n2024-01-03,11.0,测试二\n"
    (cache_dir / "sh511010.csv").write_bytes(csv_text.encode("gb18030"))
    result = run_etf_buy_hold(
        ["511010"], start="2024-01-02", end="2024-01-03", initial_capital=CAPITAL, cache_dir=cache_dir
    )[0]
    assert result.code == "sh511010"
    assert result.summary["shares"] == 9_900
    assert result.summary["buy_price"] == pytest.approx(10.0)
    assert result.daily["equity"].tolist() == pytest.approx([99_603.01, 109_503.01])

    # 也支持仅有 date,close 两列的 UTF-8 最小文件。
    _write_etf(cache_dir, "sz159915", ["2024-01-02", "2024-01-03"], [2.0, 2.2], columns="minimal")
    result2 = run_etf_buy_hold(
        ["159915"], start="2024-01-02", end="2024-01-03", initial_capital=CAPITAL, cache_dir=cache_dir
    )[0]
    assert result2.summary["shares"] == 49_800
    assert result2.daily["cash"].iloc[0] >= 0.0


@pytest.mark.parametrize(
    ("content", "match"),
    [
        # 缺 close 必需列。
        ("date,open\n2024-01-02,10.0\n2024-01-03,11.0\n", "缺少必需列"),
        # 缺 date 必需列。
        ("close\n10.0\n11.0\n", "缺少必需列"),
        # 仅有表头、没有数据行。
        ("date,close\n", "空"),
        # 日期逆序（数据层严格校验，不静默排序）。
        ("date,close\n2024-01-03,10.0\n2024-01-02,11.0\n", "升序"),
        # 重复日期。
        ("date,close\n2024-01-02,10.0\n2024-01-02,11.0\n", "重复"),
        # close 非正数。
        ("date,close\n2024-01-02,0\n2024-01-03,11.0\n", "close"),
        # close 非数值。
        ("date,close\n2024-01-02,abc\n2024-01-03,11.0\n", "close"),
    ],
)
def test_invalid_cache_csv_raises_value_error_naming_etf(
    tmp_path: Path, content: str, match: str
) -> None:
    cache_dir = tmp_path / "etf_bs"
    cache_dir.mkdir(parents=True)
    (cache_dir / "sh510300.csv").write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=match) as excinfo:
        run_etf_buy_hold(
            ["510300"], start="2024-01-02", end="2024-01-03", cache_dir=cache_dir
        )
    message = str(excinfo.value)
    assert "sh510300" in message
    assert "510300.csv" in message
