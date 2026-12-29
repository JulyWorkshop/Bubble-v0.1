"""Task 5 离线测试：Stage 4 全市场股票筛选模拟器。

全部使用 ``tmp_path`` 下的合成本地 CSV（股票 + 指数 + 广度），不读取真实
``stock data/`` / ``data/``，不联网。

口径（设计 §4.2 / §6 / §7.4 / §8.4 / §16 与 Task 5 brief）：
- T 日收盘评估 ``open_condition`` AND ``buy_condition`` → T 日收盘价买入；
- 已有持仓（buy_date < T）顺序：``close_condition`` 日内 → ``take_profit`` 日内 →
  ``stop_loss`` 收盘；已触发但被跌停/成交价非法阻断的规则当日不穿透；
- T+1；停牌（缺行 / volume==0 由数据层剔除）不评估、不计 holding_days、按最后收盘盯市；
- 100 股整手、买/卖均用 ``DEFAULT_PARAMS`` 费用、现金不为负、当日卖出回款可用于当日买入；
- 候选：非持仓、当日未卖、有效 bar、entry 条件真、非退市、收盘非涨停；按
  ``(bonus_score desc, 6 位数字代码 asc, 交易所前缀 asc)`` 排序；rank 为排序名次；
  一手总成本 > 当日可用现金 C 的记 unaffordable；在可负担子集上从 k=M 递减找最大 k，
  使前 k 只每只一手总成本 ≤ C/k；target=C/k；逐只按 target 与当前现金买最大整手；
- 期末不强制平仓，按最后可用收盘价计入权益；无未来数据；确定性。
"""

from __future__ import annotations

import csv
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from bubble.cost import DEFAULT_PARAMS, trade_cost
from bubble.stage4.metrics import performance_metrics, round_trip_stats, yearly_performance
from bubble.stage4.schema import StageSpec, load_stage_dict
from bubble.stage4.simulator import SimulationResult, run_stock_simulation

# 8 个连续交易日（2020-01-02 周四 ~ 2020-01-13 周一）
DATES = [
    "2020-01-02",
    "2020-01-03",
    "2020-01-06",
    "2020-01-07",
    "2020-01-08",
    "2020-01-09",
    "2020-01-10",
    "2020-01-13",
]

TRADE_COLUMNS = [
    "date",
    "code",
    "side",
    "price",
    "shares",
    "cost",
    "reason",
    "entry_price",
    "holding_days",
    "pattern_score",
    "rank",
    "target_amount",
]
CANDIDATE_COLUMNS = [
    "date",
    "code",
    "bullish_engulfing",
    "harami",
    "harami_cross",
    "bonus_score",
    "rank",
    "selected",
    "reason",
    "target_amount",
]
POSITION_COLUMNS = [
    "code",
    "shares",
    "entry_date",
    "entry_price",
    "last_close",
    "market_value",
    "holding_days",
]
DAILY_COLUMNS = ["date", "cash", "market_value", "equity", "positions_count"]
COUNT_KEYS = {
    "candidates_total",
    "buys",
    "sells",
    "selected",
    "skipped_unaffordable",
    "skipped_not_selected",
    "blocked_closes",
    "blocked_take_profits",
    "blocked_stops",
    "blocked_buys",
    "nonfinite_events",
}


# ---------------------------------------------------------------------------
# 合成本地数据
# ---------------------------------------------------------------------------


def _write_stock(
    data_dir: Path,
    code: str,
    closes: Sequence[float],
    *,
    dates: Sequence[str] | None = None,
    opens: Sequence[float] | None = None,
    highs: Sequence[float] | None = None,
    lows: Sequence[float] | None = None,
    volumes: Sequence[float] | None = None,
    names: Sequence[str] | None = None,
    prev_closes: Sequence[float | None] | None = None,
    amounts: Sequence[float | None] | None = None,
) -> None:
    """写一只股票的 GB18030 本地 CSV（默认无除权：prev_close=上一日 close，factor=1）。"""
    n = len(closes)
    day_list = list(DATES[:n]) if dates is None else list(dates)
    assert len(day_list) == n, "dates 与 closes 长度不一致"
    data_dir.mkdir(parents=True, exist_ok=True)
    header = [
        "股票代码",
        "股票名称",
        "交易日期",
        "开盘价",
        "最高价",
        "最低价",
        "收盘价",
        "前收盘价",
        "成交量",
        "成交额",
    ]
    rows: list[list[Any]] = []
    for i in range(n):
        close = float(closes[i])
        open_ = close if opens is None else float(opens[i])
        high = max(open_, close) if highs is None else float(highs[i])
        low = min(open_, close) if lows is None else float(lows[i])
        if prev_closes is None:
            prev = close if i == 0 else float(closes[i - 1])
        else:
            value = prev_closes[i]
            prev = "" if value is None else float(value)
        volume = 1_000_000.0 if volumes is None else float(volumes[i])
        if amounts is None:
            amount: Any = close * volume
        else:
            value = amounts[i]
            amount = "" if value is None else float(value)
        name = "测试股份" if names is None else names[i]
        rows.append(
            [
                code,
                name,
                day_list[i],
                open_,
                high,
                low,
                close,
                prev,
                volume,
                amount,
            ]
        )
    path = data_dir / f"{code}.csv"
    with open(path, "w", encoding="gb18030", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def _write_index(path: Path, dates: Sequence[str], closes: Sequence[float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "open", "high", "low", "close", "volume", "prev_close"])
        for i, (day, close) in enumerate(zip(dates, closes)):
            prev = closes[i - 1] if i > 0 else close
            writer.writerow([day, close, close, close, close, 1.0, prev])


def _write_breadth(
    path: Path,
    dates: Sequence[str],
    ups: Sequence[int],
    downs: Sequence[int],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "up_count", "limit_down_count", "total"])
        for i, day in enumerate(dates):
            writer.writerow([day, int(ups[i]), int(downs[i]), int(ups[i]) + int(downs[i])])


def _stage(**overrides: Any) -> StageSpec:
    data: dict[str, Any] = {
        "schema_version": 1,
        "stage_id": "sim_test",
        "name": "模拟测试策略",
        "open_condition": ["1 == 1"],
        "buy_condition": ["close > 0"],
        "stop_loss": ["close < entry_price * 0.5"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.5"},
        "take_profit": {"direction": "up", "price": "entry_price * 2.0"},
    }
    data.update(overrides)
    return load_stage_dict(data)


def _run(
    tmp_path: Path,
    stocks: Mapping[str, Mapping[str, Any]],
    *,
    stage: StageSpec | None = None,
    capital: float = 100_000.0,
    start: str | None = None,
    end: str | None = None,
    codes: Sequence[str] | None = None,
    strict_nonfinite: bool = False,
    index_dates: Sequence[str] | None = None,
    index_closes: Mapping[str, float] | None = None,
    breadth_dates: Sequence[str] | None = None,
    breadth_ups: Mapping[str, int] | int | None = None,
    breadth_downs: Mapping[str, int] | int | None = None,
    write_index: bool = True,
    write_breadth: bool = True,
) -> SimulationResult:
    data_dir = tmp_path / "stock data"
    data_dir.mkdir(parents=True, exist_ok=True)
    all_dates: set[str] = set()
    for code, spec in stocks.items():
        params = dict(spec)
        closes = params.pop("closes")
        dates = params.get("dates")
        if dates is None:
            dates = DATES[: len(closes)]
        params["dates"] = dates
        _write_stock(data_dir, code, closes, **params)
        all_dates.update(dates)
    sorted_dates = sorted(all_dates)
    if start is None:
        start = sorted_dates[0]
    if end is None:
        end = sorted_dates[-1]

    index_path = tmp_path / "index.csv"
    breadth_path = tmp_path / "breadth.csv"
    if write_index:
        idx_dates = sorted(all_dates if index_dates is None else list(index_dates))
        idx_closes = []
        for i, day in enumerate(idx_dates):
            if index_closes is not None and day in index_closes:
                idx_closes.append(float(index_closes[day]))
            else:
                idx_closes.append(3000.0 + i)
        _write_index(index_path, idx_dates, idx_closes)
    else:
        index_path = tmp_path / "missing-index.csv"
    if write_breadth:
        br_dates = sorted(all_dates if breadth_dates is None else list(breadth_dates))

        def _pick(value: Mapping[str, int] | int | None, default: int, day: str) -> int:
            if value is None:
                return default
            if isinstance(value, Mapping):
                return int(value.get(day, default))
            return int(value)

        _write_breadth(
            breadth_path,
            br_dates,
            [_pick(breadth_ups, 2000, day) for day in br_dates],
            [_pick(breadth_downs, 5, day) for day in br_dates],
        )
    else:
        breadth_path = tmp_path / "missing-breadth.csv"

    if stage is None:
        stage = _stage()
    return run_stock_simulation(
        stage,
        start=start,
        end=end,
        initial_capital=capital,
        codes=codes,
        data_dir=data_dir,
        index_path=index_path,
        breadth_path=breadth_path,
        strict_nonfinite=strict_nonfinite,
    )


def _counts(**overrides: int) -> dict[str, int]:
    base = {
        "candidates_total": 0,
        "buys": 0,
        "sells": 0,
        "selected": 0,
        "skipped_unaffordable": 0,
        "skipped_not_selected": 0,
        "blocked_closes": 0,
        "blocked_take_profits": 0,
        "blocked_stops": 0,
        "blocked_buys": 0,
        "nonfinite_events": 0,
    }
    base.update(overrides)
    return base


def _buy_cost(price: float, shares: int) -> float:
    total = trade_cost({"side": "buy", "price": price, "shares": shares}, DEFAULT_PARAMS)
    return price * shares + total["total"]


def _sell_proceeds(price: float, shares: int) -> float:
    total = trade_cost({"side": "sell", "price": price, "shares": shares}, DEFAULT_PARAMS)
    return price * shares - total["total"]


def _assert_json_safe(value: Any, path: str = "summary") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            assert isinstance(key, str), f"{path} 的键不是字符串：{key!r}"
            _assert_json_safe(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_json_safe(item, f"{path}[{index}]")
    elif isinstance(value, (bool, str)) or value is None or isinstance(value, (int, np.integer)):
        return
    elif isinstance(value, (float, np.floating)):
        assert math.isfinite(float(value)), f"{path} 含非有限浮点数：{value!r}"
    else:
        raise AssertionError(f"{path} 不是 JSON 安全类型：{type(value).__name__}")


def _assert_result_schema(result: SimulationResult) -> None:
    assert isinstance(result, SimulationResult)
    assert list(result.daily.columns) == DAILY_COLUMNS
    assert list(result.trades.columns) == TRADE_COLUMNS
    assert list(result.candidates.columns) == CANDIDATE_COLUMNS
    assert list(result.positions.columns) == POSITION_COLUMNS
    for frame, col in (
        (result.daily, "date"),
        (result.trades, "date"),
        (result.candidates, "date"),
        (result.positions, "entry_date"),
    ):
        assert pd.api.types.is_datetime64_any_dtype(frame[col]), f"{col} 应为 datetime64"
    summary = result.summary
    for key in (
        "stage_id",
        "stage_name",
        "start_date",
        "end_date",
        "initial_capital",
        "metrics",
        "yearly",
        "trade_stats",
        "counts",
        "data_summary",
        "warnings",
        "strict_nonfinite",
        "nonfinite_examples",
        "nonfinite_by_rule",
    ):
        assert key in summary, f"summary 缺少键 {key}"
    assert set(summary["counts"]) == COUNT_KEYS
    for key, value in summary["counts"].items():
        assert isinstance(value, int) and not isinstance(value, bool), f"counts.{key} 应为 int"
        assert value >= 0
    for key in (
        "stocks_in_universe",
        "stocks_simulated",
        "stocks_skipped_empty",
        "stocks_skipped_no_data_in_range",
        "trading_days",
        "start_date",
        "end_date",
        "require_index",
        "require_breadth",
        "qfq_note",
        "kline_score_note",
        "breadth_note",
        "constraints_note",
        "end_positions_count",
        "end_positions_without_recent_bar",
    ):
        assert key in summary["data_summary"], f"data_summary 缺少键 {key}"
    _assert_json_safe(summary)
    json.dumps(summary, allow_nan=False, ensure_ascii=False)
    # 与 Task 4 metrics 完全一致
    assert summary["metrics"] == performance_metrics(result.daily, summary["initial_capital"])
    assert summary["yearly"] == yearly_performance(result.daily, summary["initial_capital"])
    assert summary["trade_stats"] == round_trip_stats(result.trades)


# ---------------------------------------------------------------------------
# 1. 同日收盘买入 / 费用 / 余钱 / 输出 schema / 确定性
# ---------------------------------------------------------------------------


def test_same_day_close_buy_fees_leftover_schema_and_determinism(tmp_path: Path) -> None:
    stocks = {"sh600000": {"dates": DATES[:3], "closes": [10.0, 10.0, 10.0]}}
    result = _run(tmp_path, stocks, capital=2500.0)

    _assert_result_schema(result)
    assert [str(day.date()) for day in result.daily["date"]] == DATES[:3]
    assert result.daily["cash"].tolist() == pytest.approx([491.98, 491.98, 491.98])
    assert result.daily["market_value"].tolist() == pytest.approx([2000.0, 2000.0, 2000.0])
    assert result.daily["equity"].tolist() == pytest.approx([2491.98, 2491.98, 2491.98])
    assert result.daily["positions_count"].tolist() == [1, 1, 1]

    assert len(result.trades) == 1
    trade = result.trades.iloc[0]
    assert trade["date"] == pd.Timestamp(DATES[0])
    assert trade["code"] == "sh600000"
    assert trade["side"] == "buy"
    assert trade["price"] == pytest.approx(10.0)
    assert trade["shares"] == 200
    assert trade["cost"] == pytest.approx(8.02)  # 1040*0.3%+0.01%+0.1%，无印花税
    assert trade["reason"] == "entry"
    assert trade["entry_price"] == pytest.approx(10.0)
    assert trade["holding_days"] == 0
    assert trade["pattern_score"] == 0
    assert trade["rank"] == 1
    assert trade["target_amount"] == pytest.approx(2500.0)

    assert len(result.candidates) == 1
    cand = result.candidates.iloc[0]
    assert cand["date"] == pd.Timestamp(DATES[0])
    assert cand["code"] == "sh600000"
    assert bool(cand["bullish_engulfing"]) is False
    assert bool(cand["harami"]) is False
    assert bool(cand["harami_cross"]) is False
    assert int(cand["bonus_score"]) == 0
    assert int(cand["rank"]) == 1
    assert bool(cand["selected"]) is True
    assert cand["reason"] == "selected"
    assert cand["target_amount"] == pytest.approx(2500.0)

    assert len(result.positions) == 1
    pos = result.positions.iloc[0]
    assert pos["code"] == "sh600000"
    assert pos["shares"] == 200
    assert pos["entry_date"] == pd.Timestamp(DATES[0])
    assert pos["entry_price"] == pytest.approx(10.0)
    assert pos["last_close"] == pytest.approx(10.0)
    assert pos["market_value"] == pytest.approx(2000.0)
    assert pos["holding_days"] == 2

    summary = result.summary
    assert summary["stage_id"] == "sim_test"
    assert summary["stage_name"] == "模拟测试策略"
    assert summary["start_date"] == DATES[0]
    assert summary["end_date"] == DATES[2]
    assert summary["initial_capital"] == pytest.approx(2500.0)
    assert summary["strict_nonfinite"] is False
    assert summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)
    assert summary["warnings"] == []

    data = summary["data_summary"]
    assert data["stocks_in_universe"] == 1
    assert data["stocks_simulated"] == 1
    assert data["stocks_skipped_empty"] == 0
    assert data["trading_days"] == 3
    assert data["start_date"] == DATES[0]
    assert data["end_date"] == DATES[2]
    assert data["require_index"] is False
    assert data["require_breadth"] is False
    assert data["end_positions_count"] == 1
    assert data["end_positions_without_recent_bar"] == []
    assert "前复权" in data["qfq_note"]

    again = _run(tmp_path, stocks, capital=2500.0)
    assert again.summary == result.summary
    pd.testing.assert_frame_equal(again.daily, result.daily)
    pd.testing.assert_frame_equal(again.trades, result.trades)
    pd.testing.assert_frame_equal(again.candidates, result.candidates)
    pd.testing.assert_frame_equal(again.positions, result.positions)


# ---------------------------------------------------------------------------
# 2. T+1 / 买入日为 0 / 止损按收盘价
# ---------------------------------------------------------------------------


def test_t_plus_one_ignores_exit_rules_on_buy_day_and_stop_sells_at_close(tmp_path: Path) -> None:
    # 买入日 high=25 / low=5 本会触发止盈/平仓，但 T 日新买不可卖；
    # 次一有效交易日 holding_days=1，stop_loss=(holding_days<=1) 成立，按收盘 9.4 卖出。
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": [10.0, 9.4, 9.4],
            "opens": [10.0, 9.4, 9.4],
            "highs": [25.0, 9.5, 9.5],
            "lows": [5.0, 9.3, 9.3],
        }
    }
    stage = _stage(
        buy_condition=["close >= 10"],
        stop_loss=["(holding_days <= 1) & (close < entry_price * 0.96)"],
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)

    _assert_result_schema(result)
    buys = result.trades[result.trades["side"] == "buy"].reset_index(drop=True)
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(buys) == 1 and len(sells) == 1
    assert buys.iloc[0]["date"] == pd.Timestamp(DATES[0])
    assert buys.iloc[0]["price"] == pytest.approx(10.0)
    assert buys.iloc[0]["shares"] == 100
    assert buys.iloc[0]["cost"] == pytest.approx(6.01)
    assert sells.iloc[0]["date"] == pd.Timestamp(DATES[1])
    assert sells.iloc[0]["reason"] == "stop_loss"
    assert sells.iloc[0]["price"] == pytest.approx(9.4)
    assert sells.iloc[0]["shares"] == 100
    assert sells.iloc[0]["cost"] == pytest.approx(6.4194)
    assert sells.iloc[0]["entry_price"] == pytest.approx(10.0)
    assert sells.iloc[0]["holding_days"] == 1
    assert sells.iloc[0]["pattern_score"] == 0
    assert sells.iloc[0]["rank"] == 1
    assert sells.iloc[0]["target_amount"] == pytest.approx(1200.0)

    cash0 = 1200.0 - 1006.01
    cash1 = cash0 + _sell_proceeds(9.4, 100)
    assert result.daily["cash"].tolist() == pytest.approx([cash0, cash1, cash1])
    assert result.daily["market_value"].tolist() == pytest.approx([1000.0, 0.0, 0.0])
    assert result.daily["positions_count"].tolist() == [1, 0, 0]
    assert result.positions.empty
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, sells=1, selected=1)
    assert result.summary["trade_stats"]["round_trips"] == 1
    assert result.summary["trade_stats"]["losses"] == 1
    assert result.summary["trade_stats"]["total_profit"] == pytest.approx(
        9.4 * 100 - 6.4194 - (10.0 * 100 + 6.01)
    )


# ---------------------------------------------------------------------------
# 3. 止盈：日内触及 / 高开跳空 / 边界
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case", "opens", "highs", "lows", "closes", "expected_price", "expected_cash"),
    [
        (
            "intraday_high_equals_target",
            [10.0, 10.2, 10.4],
            [10.0, 11.0, 10.4],
            [10.0, 10.1, 10.4],
            [10.0, 10.4, 10.4],
            11.0,
            (1200.0 - 1006.01) + _sell_proceeds(11.0, 100),
        ),
        (
            "gap_up_open_above_target",
            [10.0, 12.0, 12.0],
            [10.0, 12.5, 12.5],
            [10.0, 11.8, 11.8],
            [10.0, 12.0, 12.0],
            12.0,
            (1200.0 - 1006.01) + _sell_proceeds(12.0, 100),
        ),
    ],
)
def test_take_profit_intraday_and_gap_fill(
    tmp_path: Path,
    case: str,
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    expected_price: float,
    expected_cash: float,
) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": closes,
            "opens": opens,
            "highs": highs,
            "lows": lows,
        }
    }
    stage = _stage(
        buy_condition=["close <= 10.0"],
        take_profit={"direction": "up", "price": "entry_price * 1.10"},
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)

    _assert_result_schema(result)
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(sells) == 1, case
    sell = sells.iloc[0]
    assert sell["date"] == pd.Timestamp(DATES[1])
    assert sell["reason"] == "take_profit"
    assert sell["price"] == pytest.approx(expected_price)
    assert sell["shares"] == 100
    assert sell["cost"] == pytest.approx(
        trade_cost({"side": "sell", "price": expected_price, "shares": 100}, DEFAULT_PARAMS)["total"]
    )
    assert sell["entry_price"] == pytest.approx(10.0)
    assert sell["holding_days"] == 1
    assert result.daily["cash"].tolist()[1] == pytest.approx(expected_cash)
    assert result.daily["market_value"].tolist()[1] == pytest.approx(0.0)
    assert result.daily["positions_count"].tolist() == [1, 0, 0]
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, sells=1, selected=1)
    assert result.summary["trade_stats"]["wins"] == 1


def test_take_profit_not_triggered_when_high_below_target(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": [10.0, 10.4, 10.6],
            "opens": [10.0, 10.1, 10.4],
            "highs": [10.0, 10.99, 10.7],
            "lows": [10.0, 10.0, 10.3],
        }
    }
    stage = _stage(
        buy_condition=["close <= 10.0"],
        take_profit={"direction": "up", "price": "entry_price * 1.10"},
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    assert result.trades["side"].tolist() == ["buy"]
    assert result.positions.iloc[0]["holding_days"] == 2
    assert result.positions.iloc[0]["last_close"] == pytest.approx(10.6)
    assert result.daily["market_value"].tolist() == pytest.approx([1000.0, 1040.0, 1060.0])


# ---------------------------------------------------------------------------
# 4. close_condition 优先于 take_profit；方向/跳空成交价
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case", "buy_condition", "close_rule", "opens", "highs", "lows", "closes", "expected_price"),
    [
        (
            "down_and_up_both_trigger_down_wins",
            ["close <= 10.0"],
            {"direction": "down", "price": "entry_price"},
            [10.0, 10.2, 10.5],
            [10.0, 11.5, 10.5],
            [10.0, 9.8, 10.5],
            [10.0, 10.5, 10.5],
            10.0,
        ),
        (
            "up_close_and_tp_both_trigger_close_wins",
            ["close <= 10.0"],
            {"direction": "up", "price": "entry_price * 1.05"},
            [10.0, 10.1, 10.8],
            [10.0, 11.5, 10.8],
            [10.0, 10.0, 10.8],
            [10.0, 10.8, 10.8],
            10.5,
        ),
        (
            "down_gap_fills_at_open",
            ["close >= 10.0"],
            {"direction": "down", "price": "entry_price * 0.98"},
            [10.0, 9.5, 9.9],
            [10.0, 10.2, 10.0],
            [10.0, 9.4, 9.8],
            [10.0, 9.9, 9.9],
            9.5,
        ),
    ],
)
def test_close_condition_priority_and_fill(
    tmp_path: Path,
    case: str,
    buy_condition: list[str],
    close_rule: dict[str, str],
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    expected_price: float,
) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": closes,
            "opens": opens,
            "highs": highs,
            "lows": lows,
        }
    }
    stage = _stage(
        buy_condition=buy_condition,
        close_condition=close_rule,
        take_profit={"direction": "up", "price": "entry_price * 1.10"},
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)

    _assert_result_schema(result)
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(sells) == 1, case
    sell = sells.iloc[0]
    assert sell["date"] == pd.Timestamp(DATES[1])
    assert sell["reason"] == "close_condition", case
    assert sell["price"] == pytest.approx(expected_price)
    assert result.summary["counts"]["sells"] == 1
    assert result.summary["counts"]["blocked_closes"] == 0
    assert result.daily["positions_count"].tolist() == [1, 0, 0]


# ---------------------------------------------------------------------------
# 5. 阻断不穿透 + 次日重评
# ---------------------------------------------------------------------------


def test_blocked_close_condition_does_not_fall_through_and_reevaluates_next_day(
    tmp_path: Path,
) -> None:
    # 第 1 日：low=9.0 <= close_condition target 9.0 → 触发；fill=min(open 9.05, 9.0)=9.0
    # 低于跌停价 10*0.903=9.03 → blocked_closes；同日 take_profit(high 11.5>=11) 与
    # stop_loss(close 9.2<9.5) 均成立，但不得穿透。第 2 日重新评估：only take_profit 触发。
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": [10.0, 9.2, 9.8],
            "opens": [10.0, 9.05, 9.6],
            "highs": [10.0, 11.5, 11.5],
            "lows": [10.0, 9.0, 9.5],
        }
    }
    stage = _stage(
        buy_condition=["close >= 10"],
        close_condition={"direction": "down", "price": "entry_price * 0.90"},
        take_profit={"direction": "up", "price": "entry_price * 1.10"},
        stop_loss=["close < entry_price * 0.95"],
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)

    _assert_result_schema(result)
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(sells) == 1
    sell = sells.iloc[0]
    assert sell["date"] == pd.Timestamp(DATES[2])
    assert sell["reason"] == "take_profit"
    assert sell["price"] == pytest.approx(11.0)
    assert sell["holding_days"] == 2
    assert result.daily["positions_count"].tolist() == [1, 1, 0]
    assert result.summary["counts"] == _counts(
        candidates_total=1,
        buys=1,
        sells=1,
        selected=1,
        blocked_closes=1,
    )
    assert any("阻断" in warning for warning in result.summary["warnings"])


def test_blocked_take_profit_does_not_fall_through_to_stop_loss(tmp_path: Path) -> None:
    # 第 1 日：TP 目标 = entry*0.9 = 9.0（up 方向），high=9.5>=9 → 触发；fill=max(8.5,9)=9.0
    # ≤ 跌停 10*0.903=9.03 → blocked_take_profits；stop_loss(8.6<9.5) 成立但不得穿透。
    # 第 2 日：TP 未触发（high 8.9 < 9），stop_loss 成立 → 收盘 8.8 卖出。
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": [10.0, 8.6, 8.8],
            "opens": [10.0, 8.5, 8.7],
            "highs": [10.0, 9.5, 8.9],
            "lows": [10.0, 8.4, 8.6],
        }
    }
    stage = _stage(
        buy_condition=["close >= 10"],
        close_condition={"direction": "down", "price": "entry_price * 0.5"},
        take_profit={"direction": "up", "price": "entry_price * 0.90"},
        stop_loss=["close < entry_price * 0.95"],
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)

    _assert_result_schema(result)
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(sells) == 1
    sell = sells.iloc[0]
    assert sell["date"] == pd.Timestamp(DATES[2])
    assert sell["reason"] == "stop_loss"
    assert sell["price"] == pytest.approx(8.8)
    assert sell["holding_days"] == 2
    assert result.summary["counts"] == _counts(
        candidates_total=1,
        buys=1,
        sells=1,
        selected=1,
        blocked_take_profits=1,
    )


def test_blocked_stop_loss_reevaluates_next_day(tmp_path: Path) -> None:
    # 第 1 日收盘 9.0 = 跌停（10*0.903=9.03）→ stop 成立但 blocked_stops；
    # 第 2 日收盘 8.8（prev_close=9.0，跌停 8.127）→ stop 成立且可卖。
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": [10.0, 9.0, 8.8],
            "opens": [10.0, 9.0, 8.8],
            "highs": [10.0, 9.2, 9.0],
            "lows": [10.0, 8.9, 8.7],
        }
    }
    stage = _stage(
        buy_condition=["close >= 10"],
        stop_loss=["close < entry_price * 0.95"],
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)

    _assert_result_schema(result)
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(sells) == 1
    sell = sells.iloc[0]
    assert sell["date"] == pd.Timestamp(DATES[2])
    assert sell["reason"] == "stop_loss"
    assert sell["price"] == pytest.approx(8.8)
    assert sell["holding_days"] == 2
    assert result.daily["positions_count"].tolist() == [1, 1, 0]
    assert result.summary["counts"] == _counts(
        candidates_total=1,
        buys=1,
        sells=1,
        selected=1,
        blocked_stops=1,
    )
    assert result.summary["trade_stats"]["round_trips"] == 1


# ---------------------------------------------------------------------------
# 6. 停牌（缺行 / volume==0）：不评估、不计 holding_days、按最后收盘盯市
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["missing_row", "zero_volume"])
def test_suspension_no_eval_no_trade_mark_last_close_and_holding_days(
    tmp_path: Path, mode: str
) -> None:
    if mode == "missing_row":
        a_spec: dict[str, Any] = {
            "dates": [DATES[0], DATES[2], DATES[3], DATES[4]],
            "closes": [10.0, 9.6, 9.6, 9.6],
            "opens": [10.0, 9.6, 9.6, 9.6],
            "highs": [10.0, 9.7, 9.7, 9.7],
            "lows": [10.0, 9.5, 9.5, 9.5],
        }
    else:
        # 第 2 个日历日 volume==0：数据层剔除该行（原始前收/复权链仍连续）
        a_spec = {
            "dates": DATES[:5],
            "closes": [10.0, 10.0, 9.6, 9.6, 9.6],
            "opens": [10.0, 10.0, 9.6, 9.6, 9.6],
            "highs": [10.0, 10.0, 9.7, 9.7, 9.7],
            "lows": [10.0, 10.0, 9.5, 9.5, 9.5],
            "volumes": [1000.0, 0.0, 1000.0, 1000.0, 1000.0],
        }
    stocks = {
        "sh600000": a_spec,
        # B 保证 2020-01-03 仍在市场日历中（全市场并集）
        "sz000001": {"dates": DATES[:5], "closes": [5.0, 5.0, 5.0, 5.0, 5.0]},
    }
    stage = _stage(
        buy_condition=["close >= 10"],
        stop_loss=["(close < entry_price * 0.97) & (holding_days >= 1)"],
        close_condition={"direction": "down", "price": "entry_price * 0.5"},
        take_profit={"direction": "up", "price": "entry_price * 2.0"},
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)

    _assert_result_schema(result)
    assert [str(day.date()) for day in result.daily["date"]] == DATES[:5]
    cash0 = 1200.0 - 1006.01
    cash2 = cash0 + _sell_proceeds(9.6, 100)
    assert result.daily["cash"].tolist() == pytest.approx([cash0, cash0, cash2, cash2, cash2])
    # 停牌日按最后收盘价 10.0 盯市
    assert result.daily["market_value"].tolist() == pytest.approx([1000.0, 1000.0, 0.0, 0.0, 0.0])
    assert result.daily["positions_count"].tolist() == [1, 1, 0, 0, 0]
    assert result.daily["equity"].tolist() == pytest.approx(
        [cash0 + 1000.0, cash0 + 1000.0, cash2, cash2, cash2]
    )

    buys = result.trades[result.trades["side"] == "buy"].reset_index(drop=True)
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(buys) == 1 and len(sells) == 1
    assert buys.iloc[0]["date"] == pd.Timestamp(DATES[0])
    assert sells.iloc[0]["date"] == pd.Timestamp(DATES[2])
    assert sells.iloc[0]["reason"] == "stop_loss"
    # 买入日=0，停牌日不计数；第 2 个有效交易日评估前 holding_days=1
    assert sells.iloc[0]["holding_days"] == 1
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, sells=1, selected=1)
    assert result.positions.empty


# ---------------------------------------------------------------------------
# 7. 涨停不买 / 跌停不卖 / ST / 创业板日期阈值 / 退市
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "dates", "names", "closes", "expect_buy"),
    [
        ("sh600000", DATES[:2], ["测试股份", "测试股份"], [10.0, 10.6], True),
        ("sh600000", DATES[:2], ["ST测试", "ST测试"], [10.0, 10.6], False),  # ST 5%：10.6>=10.5
        ("sh600000", DATES[:2], ["ST测试", "ST测试"], [10.0, 10.4], True),  # 10.4<10.5 可买
        ("sz300059", ["2020-08-20", "2020-08-21"], ["测试股份", "测试股份"], [10.0, 11.0], False),
        ("sz300059", ["2020-08-24", "2020-08-25"], ["测试股份", "测试股份"], [10.0, 11.0], True),
    ],
)
def test_limit_up_buy_exclusion_and_per_row_board_thresholds(
    tmp_path: Path,
    code: str,
    dates: list[str],
    names: list[str],
    closes: list[float],
    expect_buy: bool,
) -> None:
    stocks = {code: {"dates": dates, "closes": closes, "names": names}}
    stage = _stage(buy_condition=["close > 10.3"])
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)

    _assert_result_schema(result)
    buys = result.trades[result.trades["side"] == "buy"]
    if expect_buy:
        assert len(buys) == 1
        assert result.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)
        buy = buys.iloc[0]
        assert buy["price"] == pytest.approx(closes[1])
        assert buy["target_amount"] == pytest.approx(1200.0)
    else:
        assert buys.empty
        assert result.summary["counts"] == _counts()
        assert result.candidates.empty
        assert result.daily["cash"].tolist() == pytest.approx([1200.0, 1200.0])
        assert result.daily["equity"].tolist() == pytest.approx([1200.0, 1200.0])


def test_st_limit_down_blocks_stop_sell_but_delisting_uses_board_threshold(tmp_path: Path) -> None:
    # ST 行（非退市）：收盘 9.4 = -6%，ST 跌停价 10*0.95=9.5 → blocked_stops
    st_stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 9.4],
            "opens": [10.0, 9.4],
            "highs": [10.0, 9.5],
            "lows": [10.0, 9.3],
            "names": ["ST测试", "ST测试"],
        }
    }
    st_stage = _stage(
        buy_condition=["close >= 10"],
        stop_loss=["close < entry_price * 0.95"],
    )
    st = _run(tmp_path / "st", st_stocks, stage=st_stage, capital=1200.0)
    assert st.summary["counts"] == _counts(
        candidates_total=1, buys=1, selected=1, blocked_stops=1
    )
    assert st.trades["side"].tolist() == ["buy"]
    assert st.daily["positions_count"].tolist() == [1, 1]

    # 退市整理（名称含“退”，即使含 ST）按板块阈值 9.7%，不套 ST 5%：9.4 > 9.03 → 可卖
    delist_stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 9.4],
            "opens": [10.0, 9.4],
            "highs": [10.0, 9.5],
            "lows": [10.0, 9.3],
            "names": ["测试股份", "ST退市"],
        }
    }
    dl = _run(tmp_path / "delist", delist_stocks, stage=st_stage, capital=1200.0)
    assert dl.summary["counts"] == _counts(candidates_total=1, buys=1, sells=1, selected=1)
    sells = dl.trades[dl.trades["side"] == "sell"]
    assert len(sells) == 1
    assert sells.iloc[0]["reason"] == "stop_loss"
    assert sells.iloc[0]["price"] == pytest.approx(9.4)
    assert dl.daily["positions_count"].tolist() == [1, 0]


def test_delisting_row_blocks_new_entry(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 10.6],
            "names": ["测试股份", "退市测试"],
        }
    }
    stage = _stage(buy_condition=["close > 10.5"])
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    assert result.summary["counts"] == _counts()
    assert result.candidates.empty and result.trades.empty and result.positions.empty
    assert result.daily["cash"].tolist() == pytest.approx([1200.0, 1200.0])

    control = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 10.6],
            "names": ["测试股份", "测试股份"],
        }
    }
    ok = _run(tmp_path, control, stage=stage, capital=1200.0)
    assert ok.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)
    assert ok.trades.iloc[0]["price"] == pytest.approx(10.6)


# ---------------------------------------------------------------------------
# 8. 等权 / k 缩减 / 一手不可买 / 余钱 / 无候选
# ---------------------------------------------------------------------------


def test_equal_weight_all_candidates_fit(tmp_path: Path) -> None:
    stocks = {
        "sz000001": {"dates": DATES[:1], "closes": [8.0]},
        "sz000002": {"dates": DATES[:1], "closes": [8.0]},
        "sz000003": {"dates": DATES[:1], "closes": [8.0]},
    }
    result = _run(tmp_path, stocks, capital=3000.0)
    _assert_result_schema(result)
    assert result.daily["cash"].tolist() == pytest.approx([3000.0 - 3 * _buy_cost(8.0, 100)])
    assert result.daily["market_value"].tolist() == pytest.approx([2400.0])
    assert result.positions["shares"].tolist() == [100, 100, 100]
    assert result.positions["code"].tolist() == ["sz000001", "sz000002", "sz000003"]
    assert result.trades["shares"].tolist() == [100, 100, 100]
    assert result.trades["target_amount"].tolist() == pytest.approx([1000.0, 1000.0, 1000.0])
    assert result.candidates["selected"].tolist() == [True, True, True]
    assert result.candidates["target_amount"].tolist() == pytest.approx([1000.0, 1000.0, 1000.0])
    assert result.summary["counts"] == _counts(candidates_total=3, buys=3, selected=3)


def test_k_reduction_keeps_high_ranked_and_leaves_leftover(tmp_path: Path) -> None:
    # A(45): 一手 4518.045；B(20): 2010.2；C(20): 2010.2；C_cash=10000。
    # k=3: C/3=3333.33 < 4518.045 失败；k=2: C/2=5000 >= max(top2)=4518.045 成功。
    stocks = {
        "sz000001": {"dates": DATES[:1], "closes": [45.0]},
        "sz000002": {"dates": DATES[:1], "closes": [20.0]},
        "sz000003": {"dates": DATES[:1], "closes": [20.0]},
    }
    result = _run(tmp_path, stocks, capital=10000.0)
    _assert_result_schema(result)
    candidates = result.candidates.reset_index(drop=True)
    assert candidates["code"].tolist() == ["sz000001", "sz000002", "sz000003"]
    assert candidates["rank"].tolist() == [1, 2, 3]
    assert candidates["selected"].tolist() == [True, True, False]
    assert candidates["reason"].tolist() == ["selected", "selected", "not_selected_score"]
    assert candidates["target_amount"].tolist() == pytest.approx([5000.0, 5000.0, 0.0])

    trades = result.trades.reset_index(drop=True)
    assert trades["code"].tolist() == ["sz000001", "sz000002"]
    assert trades["shares"].tolist() == [100, 200]
    assert trades["price"].tolist() == pytest.approx([45.0, 20.0])
    assert trades["cost"].tolist() == pytest.approx([18.045, 16.04])
    assert trades["target_amount"].tolist() == pytest.approx([5000.0, 5000.0])
    expected_cash = 10000.0 - _buy_cost(45.0, 100) - _buy_cost(20.0, 200)
    assert expected_cash == pytest.approx(1465.915)
    assert result.daily["cash"].tolist() == pytest.approx([expected_cash])
    assert result.daily["market_value"].tolist() == pytest.approx([8500.0])
    assert result.daily["equity"].tolist() == pytest.approx([9965.915])
    assert result.positions["code"].tolist() == ["sz000001", "sz000002"]
    assert result.positions["shares"].tolist() == [100, 200]
    assert result.summary["counts"] == _counts(
        candidates_total=3, buys=2, sells=0, selected=2, skipped_not_selected=1
    )


def test_unaffordable_top_is_excluded_and_does_not_block_the_day(tmp_path: Path) -> None:
    # A(40): 一手 4016.04 > C=3000 → unaffordable（rank 1）；B(10): 1006.01；C(20): 2010.2。
    # 可负担子集 [B,C]：k=2 → C/2=1500 < 2010.2 失败；k=1 → 1006.01 <= 3000 成功。
    stocks = {
        "sz000001": {"dates": DATES[:1], "closes": [40.0]},
        "sz000002": {"dates": DATES[:1], "closes": [10.0]},
        "sz000003": {"dates": DATES[:1], "closes": [20.0]},
    }
    result = _run(tmp_path, stocks, capital=3000.0)
    _assert_result_schema(result)
    candidates = result.candidates.reset_index(drop=True)
    assert candidates["code"].tolist() == ["sz000001", "sz000002", "sz000003"]
    assert candidates["rank"].tolist() == [1, 2, 3]
    assert candidates["selected"].tolist() == [False, True, False]
    assert candidates["reason"].tolist() == ["unaffordable", "selected", "not_selected_score"]
    assert candidates["target_amount"].tolist() == pytest.approx([0.0, 3000.0, 0.0])

    trades = result.trades.reset_index(drop=True)
    assert len(trades) == 1
    assert trades.iloc[0]["code"] == "sz000002"
    assert trades.iloc[0]["shares"] == 200
    assert trades.iloc[0]["price"] == pytest.approx(10.0)
    assert trades.iloc[0]["cost"] == pytest.approx(8.02)
    assert trades.iloc[0]["rank"] == 2
    assert trades.iloc[0]["target_amount"] == pytest.approx(3000.0)
    assert result.daily["cash"].tolist() == pytest.approx([991.98])
    assert result.daily["market_value"].tolist() == pytest.approx([2000.0])
    assert result.daily["equity"].tolist() == pytest.approx([2991.98])
    assert result.summary["counts"] == _counts(
        candidates_total=3,
        buys=1,
        selected=1,
        skipped_unaffordable=1,
        skipped_not_selected=1,
    )


def test_all_candidates_unaffordable_no_trade(tmp_path: Path) -> None:
    stocks = {"sz000001": {"dates": DATES[:1], "closes": [10.0]}}
    result = _run(tmp_path, stocks, capital=500.0)
    _assert_result_schema(result)
    assert result.summary["counts"] == _counts(candidates_total=1, skipped_unaffordable=1)
    cand = result.candidates.iloc[0]
    assert cand["rank"] == 1
    assert bool(cand["selected"]) is False
    assert cand["reason"] == "unaffordable"
    assert cand["target_amount"] == pytest.approx(0.0)
    assert result.trades.empty
    assert list(result.trades.columns) == TRADE_COLUMNS
    assert result.positions.empty
    assert list(result.positions.columns) == POSITION_COLUMNS
    assert result.daily["cash"].tolist() == pytest.approx([500.0])
    assert result.daily["market_value"].tolist() == pytest.approx([0.0])
    assert result.daily["equity"].tolist() == pytest.approx([500.0])
    assert result.daily["positions_count"].tolist() == [0]
    assert result.summary["trade_stats"] == {
        "round_trips": 0,
        "wins": 0,
        "losses": 0,
        "win_rate": None,
        "total_profit": 0.0,
        "avg_profit": 0.0,
        "avg_return": 0.0,
        "profit_factor": None,
    }
    assert result.summary["counts"]["selected"] == 0


def test_no_candidates_leaves_cash_untouched(tmp_path: Path) -> None:
    stocks = {"sz000001": {"dates": DATES[:2], "closes": [5.0, 5.0]}}
    stage = _stage(buy_condition=["close > 10"])
    result = _run(tmp_path, stocks, stage=stage, capital=1500.0)
    _assert_result_schema(result)
    assert result.summary["counts"] == _counts()
    assert result.trades.empty and result.candidates.empty and result.positions.empty
    assert result.daily["cash"].tolist() == pytest.approx([1500.0, 1500.0])
    assert result.daily["equity"].tolist() == pytest.approx([1500.0, 1500.0])
    assert result.daily["positions_count"].tolist() == [0, 0]
    assert result.summary["warnings"] == []


# ---------------------------------------------------------------------------
# 9. 代码 tie-break：先 6 位数字，再交易所前缀（sh < sz）
# ---------------------------------------------------------------------------


def test_code_tie_breaks_six_digit_then_exchange_prefix(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {"dates": DATES[:1], "closes": [10.0]},
        "sz600000": {"dates": DATES[:1], "closes": [10.0]},
        "sz000001": {"dates": DATES[:1], "closes": [10.0]},
        "sh000001": {"dates": DATES[:1], "closes": [10.0]},
    }
    result = _run(tmp_path, stocks, capital=1200.0)
    _assert_result_schema(result)
    # 000001 < 600000；同数字 sh < sz。资本 1200 只够 k=1（一手 1006.01）→ 仅 sh000001 被选。
    assert result.candidates["code"].tolist() == [
        "sh000001",
        "sz000001",
        "sh600000",
        "sz600000",
    ]
    assert result.candidates["rank"].tolist() == [1, 2, 3, 4]
    assert result.candidates["selected"].tolist() == [True, False, False, False]
    assert result.candidates["reason"].tolist() == [
        "selected",
        "not_selected_score",
        "not_selected_score",
        "not_selected_score",
    ]
    assert result.trades["code"].tolist() == ["sh000001"]
    assert result.summary["counts"] == _counts(
        candidates_total=4, buys=1, selected=1, skipped_not_selected=3
    )


# ---------------------------------------------------------------------------
# 10. K 线分排序（bonus_score 仅排序、仅资金不足时影响 k；形态来自完整历史）
# ---------------------------------------------------------------------------


def _pattern_stocks() -> dict[str, dict[str, Any]]:
    """第 2 日：Z 孕线+身怀六甲(bonus2)；Y 仅孕线(bonus1)；X 无形态(bonus0)。"""
    return {
        "sz000003": {
            "dates": DATES[:2],
            "closes": [10.0, 10.45],
            "opens": [11.0, 10.4],
            "highs": [11.1, 10.5],
            "lows": [9.9, 10.3],
        },
        "sz000002": {
            "dates": DATES[:2],
            "closes": [10.5, 10.9],
            "opens": [11.0, 10.6],
            "highs": [11.1, 11.0],
            "lows": [10.4, 10.5],
        },
        "sz000001": {
            "dates": DATES[:2],
            "closes": [10.2, 10.8],
            "opens": [10.0, 10.3],
            "highs": [10.3, 10.9],
            "lows": [9.9, 10.2],
        },
    }


def test_kline_bonus_orders_candidates_and_records_patterns(tmp_path: Path) -> None:
    stocks = _pattern_stocks()
    stage = _stage(buy_condition=["(close > 10.3) & (close > prev_close)"])
    result = _run(tmp_path, stocks, stage=stage, capital=3000.0)

    _assert_result_schema(result)
    # 第 1 日 prev_close 未 ready（lookback=1）→ 无候选；只有第 2 日 3 只候选。
    assert result.candidates["date"].tolist() == [pd.Timestamp(DATES[1])] * 3
    cands = result.candidates.reset_index(drop=True)
    assert cands["code"].tolist() == ["sz000003", "sz000002", "sz000001"]
    assert cands["bonus_score"].tolist() == [2, 1, 0]
    assert cands["bullish_engulfing"].tolist() == [False, False, False]
    assert cands["harami"].tolist() == [True, True, False]
    assert cands["harami_cross"].tolist() == [True, False, False]
    assert cands["rank"].tolist() == [1, 2, 3]
    # C=3000：k=3 → C/3=1000 < 1096.1009 失败；k=2 → 1500 >= 1096.1009 成功 → 只选 Z、Y。
    assert cands["selected"].tolist() == [True, True, False]
    assert cands["reason"].tolist() == ["selected", "selected", "not_selected_score"]
    assert cands["target_amount"].tolist() == pytest.approx([1500.0, 1500.0, 0.0])

    trades = result.trades.reset_index(drop=True)
    assert trades["code"].tolist() == ["sz000003", "sz000002"]
    assert trades["shares"].tolist() == [100, 100]
    assert trades["pattern_score"].tolist() == [2, 1]
    assert trades["rank"].tolist() == [1, 2]
    assert trades["target_amount"].tolist() == pytest.approx([1500.0, 1500.0])
    assert trades["price"].tolist() == pytest.approx([10.45, 10.9])
    assert trades["cost"].tolist() == pytest.approx([6.05545, 6.1009])
    assert result.daily["cash"].tolist() == pytest.approx([3000.0, 3000.0 - 1051.05545 - 1096.1009])
    assert result.daily["market_value"].tolist() == pytest.approx([0.0, 2135.0])
    assert result.summary["counts"] == _counts(
        candidates_total=3, buys=2, selected=2, skipped_not_selected=1
    )

    # 资金充足时 k=3，bonus=0 的 X 同样买入：K 线分不是买入前提，只在资金不足时排序。
    rich = _run(tmp_path, stocks, stage=stage, capital=10000.0)
    assert rich.summary["counts"] == _counts(candidates_total=3, buys=3, selected=3)
    rich_cands = rich.candidates.reset_index(drop=True)
    assert rich_cands["selected"].tolist() == [True, True, True]
    assert rich.trades["code"].tolist() == ["sz000003", "sz000002", "sz000001"]
    assert rich.trades["pattern_score"].tolist() == [2, 1, 0]
    assert rich.summary["trade_stats"]["round_trips"] == 0  # 全部未平仓
    assert set(rich.positions["code"]) == {"sz000001", "sz000002", "sz000003"}


def test_pattern_warmup_uses_pre_start_candle(tmp_path: Path) -> None:
    # 起始日 = DATES[1]；其前一根（DATES[0]，区间外）是阴线，区间首日形成身怀六甲。
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": [10.0, 10.45, 10.45],
            "opens": [11.0, 10.4, 10.45],
            "highs": [11.1, 10.5, 10.45],
            "lows": [9.9, 10.3, 10.45],
        }
    }
    stage = _stage(buy_condition=["close > open"])
    result = _run(tmp_path, stocks, stage=stage, start=DATES[1], end=DATES[2], capital=1200.0)

    _assert_result_schema(result)
    assert [str(day.date()) for day in result.daily["date"]] == DATES[1:3]
    assert len(result.candidates) == 1
    cand = result.candidates.iloc[0]
    assert cand["date"] == pd.Timestamp(DATES[1])
    assert int(cand["bonus_score"]) == 2
    assert bool(cand["harami"]) is True
    assert bool(cand["harami_cross"]) is True
    buy = result.trades.iloc[0]
    assert buy["pattern_score"] == 2
    assert buy["price"] == pytest.approx(10.45)
    assert buy["target_amount"] == pytest.approx(1200.0)
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)


# ---------------------------------------------------------------------------
# 11. 当日卖出回款同日可用 / 当日卖出不回买 / 已持仓不加仓
# ---------------------------------------------------------------------------


def test_sale_proceeds_available_same_day_and_sold_stock_not_rebought(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 11.0],
            "opens": [10.0, 10.5],
            "highs": [10.0, 11.2],
            "lows": [10.0, 10.4],
        },
        # B 第 1 日 9.8 <10 无信号；第 2 日 10.05>=10 有信号（+2.55%，非涨停）
        "sz000001": {
            "dates": DATES[:2],
            "closes": [9.8, 10.05],
            "opens": [9.8, 9.9],
            "highs": [9.8, 10.1],
            "lows": [9.8, 9.85],
        },
    }
    stage = _stage(
        buy_condition=["close >= 10"],
        take_profit={"direction": "up", "price": "entry_price * 1.10"},
    )
    result = _run(tmp_path, stocks, stage=stage, capital=2000.0)

    _assert_result_schema(result)
    trades = result.trades.reset_index(drop=True)
    assert trades["date"].tolist() == [
        pd.Timestamp(DATES[0]),
        pd.Timestamp(DATES[1]),
        pd.Timestamp(DATES[1]),
    ]
    assert trades["side"].tolist() == ["buy", "sell", "buy"]
    assert trades["code"].tolist() == ["sh600000", "sh600000", "sz000001"]

    sell_a = trades.iloc[1]
    assert sell_a["reason"] == "take_profit"
    assert sell_a["price"] == pytest.approx(11.0)
    assert sell_a["holding_days"] == 1
    assert sell_a["entry_price"] == pytest.approx(10.0)
    assert sell_a["pattern_score"] == 0
    assert sell_a["rank"] == 1
    assert sell_a["target_amount"] == pytest.approx(2000.0)

    cash_after_sale = 2000.0 - _buy_cost(10.0, 100) + _sell_proceeds(11.0, 100)
    assert cash_after_sale == pytest.approx(2087.329)
    buy_b = trades.iloc[2]
    assert buy_b["code"] == "sz000001"
    assert buy_b["shares"] == 200
    assert buy_b["price"] == pytest.approx(10.05)
    assert buy_b["cost"] == pytest.approx(8.0601)
    # target=C(2087.329)/1；200 股成本 2018.0601 <= target，300 股 3027.09015 > target
    assert buy_b["target_amount"] == pytest.approx(2087.329)
    assert buy_b["rank"] == 1
    assert result.daily["cash"].tolist() == pytest.approx(
        [2000.0 - 1006.01, cash_after_sale - _buy_cost(10.05, 200)]
    )
    assert result.daily["cash"].tolist()[1] == pytest.approx(69.2689, abs=1e-6)
    assert result.daily["market_value"].tolist() == pytest.approx([1000.0, 2010.0])
    assert result.daily["positions_count"].tolist() == [1, 1]

    # 当日卖出的 A 不得在当日重新成为候选：第 2 日候选只有 B
    day2_cands = result.candidates[result.candidates["date"] == pd.Timestamp(DATES[1])]
    assert day2_cands["code"].tolist() == ["sz000001"]
    assert len(result.candidates) == 2
    assert result.summary["counts"] == _counts(
        candidates_total=2, buys=2, sells=1, selected=2
    )
    # 期末只剩 B；A 已了结
    assert result.positions["code"].tolist() == ["sz000001"]
    assert result.positions.iloc[0]["shares"] == 200
    assert result.positions.iloc[0]["holding_days"] == 0
    assert result.summary["trade_stats"]["round_trips"] == 1
    assert result.summary["trade_stats"]["wins"] == 1


def test_existing_holding_not_added_even_when_entry_signal_still_true(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": [10.0, 10.4, 10.4],
            "opens": [10.0, 10.4, 10.4],
            "highs": [10.0, 10.5, 10.5],
            "lows": [10.0, 10.3, 10.3],
        },
        "sz000001": {
            "dates": DATES[:3],
            "closes": [7.9, 8.0, 8.0],
            "opens": [7.9, 8.0, 8.0],
            "highs": [7.9, 8.05, 8.05],
            "lows": [7.9, 7.95, 7.95],
        },
    }
    stage = _stage(buy_condition=["close >= 8"])
    result = _run(tmp_path, stocks, stage=stage, capital=5000.0)

    _assert_result_schema(result)
    trades = result.trades.reset_index(drop=True)
    assert trades["side"].tolist() == ["buy", "buy"]
    assert trades["code"].tolist() == ["sh600000", "sz000001"]
    assert trades["date"].tolist() == [pd.Timestamp(DATES[0]), pd.Timestamp(DATES[1])]
    assert trades["shares"].tolist() == [400, 100]
    assert trades["price"].tolist() == pytest.approx([10.0, 8.0])
    assert trades["target_amount"].tolist() == pytest.approx([5000.0, 983.96])

    # A 第 2/3 日 entry 信号仍真，但已持仓：不进入候选、不加仓
    cands = result.candidates.reset_index(drop=True)
    assert cands["date"].tolist() == [pd.Timestamp(DATES[0]), pd.Timestamp(DATES[1])]
    assert cands["code"].tolist() == ["sh600000", "sz000001"]
    assert len(cands) == 2
    assert result.summary["counts"] == _counts(candidates_total=2, buys=2, selected=2)

    cash = 5000.0 - _buy_cost(10.0, 400) - _buy_cost(8.0, 100)
    assert cash == pytest.approx(178.152)
    assert result.daily["cash"].tolist() == pytest.approx([983.96, 178.152, 178.152])
    assert result.daily["market_value"].tolist() == pytest.approx([4000.0, 4960.0, 4960.0])
    assert result.daily["positions_count"].tolist() == [1, 2, 2]
    positions = result.positions.reset_index(drop=True)
    assert positions["code"].tolist() == ["sh600000", "sz000001"]
    assert positions["shares"].tolist() == [400, 100]
    assert positions["holding_days"].tolist() == [2, 1]
    assert positions["last_close"].tolist() == pytest.approx([10.4, 8.0])
    assert positions["entry_date"].tolist() == [pd.Timestamp(DATES[0]), pd.Timestamp(DATES[1])]


# ---------------------------------------------------------------------------
# 12. 非有限：entry / exit / price target / strict / 原始缺失硬失败
# ---------------------------------------------------------------------------


def test_nonfinite_entry_rule_counted_no_signal_and_strict_raises(tmp_path: Path) -> None:
    flat = {
        "dates": DATES[:2],
        "closes": [10.0, 10.0],
        "opens": [10.0, 10.0],
        "highs": [10.0, 10.0],
        "lows": [10.0, 10.0],
    }
    b_spec = {
        "dates": DATES[:2],
        "closes": [10.0, 10.2],
        "opens": [9.9, 10.1],
        "highs": [10.2, 10.5],
        "lows": [9.8, 10.0],
    }
    stocks = {"sh600000": flat, "sz000001": b_spec}
    expr = "(close / (high - low) > 0) & (close > 9.0)"
    stage = _stage(buy_condition=[expr])
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)

    # A 两日均 high==low → 2 个 entry 非有限事件；B 正常买入
    assert result.summary["counts"] == _counts(
        candidates_total=1, buys=1, selected=1, nonfinite_events=2
    )
    by_rule = result.summary["nonfinite_by_rule"]
    assert by_rule["buy_condition[0]"] == 2
    assert by_rule["open_condition[0]"] == 0
    assert by_rule["close_condition.price"] == 0
    assert by_rule["take_profit.price"] == 0
    assert by_rule["stop_loss[0]"] == 0
    examples = result.summary["nonfinite_examples"]
    assert [item["date"] for item in examples] == DATES[:2]
    assert {item["code"] for item in examples} == {"sh600000"}
    assert {item["field"] for item in examples} == {"buy_condition[0]"}
    assert {item["expr"] for item in examples} == {expr}
    assert any("非有限" in warning for warning in result.summary["warnings"])
    assert [str(day.date()) for day in result.daily["date"]] == DATES[:2]
    assert result.candidates["code"].tolist() == ["sz000001"]
    assert result.candidates["date"].tolist() == [pd.Timestamp(DATES[0])]
    assert result.daily["positions_count"].tolist() == [1, 1]

    with pytest.raises(ValueError) as excinfo:
        _run(tmp_path, stocks, stage=stage, capital=1200.0, strict_nonfinite=True)
    message = str(excinfo.value)
    assert "strict_nonfinite" in message
    assert "sh600000" in message
    assert "buy_condition[0]" in message
    assert DATES[0] in message
    assert any("非有限" in segment for segment in (message,))
    assert any("非有限" in warning for warning in result.summary["warnings"])


def test_nonfinite_entry_in_pre_start_warmup_is_not_counted(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": [10.0, 10.2, 10.4],
            "opens": [10.0, 10.0, 10.1],
            "highs": [10.0, 10.5, 10.6],
            "lows": [10.0, 9.8, 10.0],
        }
    }
    stage = _stage(buy_condition=["(close / (high - low) > 0) & (close > 9.0)"])
    result = _run(tmp_path, stocks, stage=stage, start=DATES[1], end=DATES[2], capital=1200.0)
    _assert_result_schema(result)
    # DATES[0]（区间外预热行）flat → 算术非有限，但不是区间内 eligible 行，不计数
    assert result.summary["counts"]["nonfinite_events"] == 0
    assert result.summary["nonfinite_examples"] == []
    assert [str(day.date()) for day in result.daily["date"]] == DATES[1:3]
    assert len(result.candidates) == 1
    assert result.candidates.iloc[0]["date"] == pd.Timestamp(DATES[1])
    assert result.trades.iloc[0]["price"] == pytest.approx(10.2)
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)


def test_raw_missing_amount_hard_fails_even_without_strict(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 10.0],
            "amounts": [None, 1000.0],
        }
    }
    stage = _stage(buy_condition=["amount > 0"])
    with pytest.raises(ValueError) as excinfo:
        _run(tmp_path, stocks, stage=stage, capital=1200.0)
    message = str(excinfo.value)
    assert "sh600000" in message
    assert "buy_condition[0]" in message
    assert "amount" in message
    assert "原始缺失" in message


def test_nonfinite_stop_loss_counted_only_on_held_eligible_rows_and_strict(
    tmp_path: Path,
) -> None:
    a_spec = {
        "dates": DATES[:4],
        "closes": [10.0, 10.05, 10.0, 10.1],
        "opens": [10.0, 10.0, 10.0, 10.05],
        "highs": [10.0, 10.2, 10.0, 10.2],
        "lows": [10.0, 9.9, 10.0, 10.0],
    }
    b_spec = {"dates": DATES[:4], "closes": [5.0, 5.0, 5.0, 5.0]}
    stocks = {"sh600000": a_spec, "sz000001": b_spec}
    expr = "(close / (high - low)) < 0.5 * entry_price"
    stage = _stage(
        buy_condition=["close >= 10"],
        stop_loss=[expr],
        close_condition={"direction": "down", "price": "entry_price * 0.5"},
        take_profit={"direction": "up", "price": "entry_price * 2.0"},
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)

    # 只有 A 被持有。A：买入日 flat（不评估退出）、第 2 个有效日 flat → 非有限、第 3 日正常。
    # B 从未持有 → 其 flat 行不产生退出非有限事件；买入日 rel=0 也不计。
    assert result.summary["counts"] == _counts(
        candidates_total=1, buys=1, selected=1, nonfinite_events=1
    )
    assert result.summary["nonfinite_by_rule"]["stop_loss[0]"] == 1
    assert result.summary["nonfinite_by_rule"]["buy_condition[0]"] == 0
    examples = result.summary["nonfinite_examples"]
    assert examples == [
        {
            "date": DATES[2],
            "code": "sh600000",
            "field": "stop_loss[0]",
            "expr": expr,
        }
    ]
    assert result.trades["side"].tolist() == ["buy"]
    assert result.daily["positions_count"].tolist() == [1, 1, 1, 1]
    pos = result.positions.iloc[0]
    assert pos["code"] == "sh600000"
    assert pos["holding_days"] == 3
    assert pos["last_close"] == pytest.approx(10.1)

    with pytest.raises(ValueError) as excinfo:
        _run(tmp_path, stocks, stage=stage, capital=1200.0, strict_nonfinite=True)
    message = str(excinfo.value)
    assert "strict_nonfinite" in message
    assert "sh600000" in message
    assert "stop_loss[0]" in message
    assert DATES[2] in message


@pytest.mark.parametrize("rule_name", ["close_condition", "take_profit"])
def test_nonfinite_price_target_counts_no_trigger_and_stop_still_runs(
    tmp_path: Path, rule_name: str
) -> None:
    # 目标价 = entry_price - 100 < 0 → 非有限：该规则不触发并计数；不消费退出路径 → 止损仍执行。
    stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 9.4],
            "opens": [10.0, 9.4],
            "highs": [10.0, 9.5],
            "lows": [10.0, 9.3],
        }
    }
    if rule_name == "close_condition":
        close_rule = {"direction": "down", "price": "entry_price - 100"}
        tp_rule = {"direction": "up", "price": "entry_price * 2.0"}
    else:
        close_rule = {"direction": "down", "price": "entry_price * 0.5"}
        tp_rule = {"direction": "up", "price": "entry_price - 100"}
    stage = _stage(
        buy_condition=["close >= 10"],
        stop_loss=["close < entry_price * 0.95"],
        close_condition=close_rule,
        take_profit=tp_rule,
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)

    assert result.summary["counts"] == _counts(
        candidates_total=1, buys=1, sells=1, selected=1, nonfinite_events=1
    )
    field = f"{rule_name}.price"
    assert result.summary["nonfinite_by_rule"][field] == 1
    assert result.summary["nonfinite_examples"] == [
        {
            "date": DATES[1],
            "code": "sh600000",
            "field": field,
            "expr": "entry_price - 100",
        }
    ]
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(sells) == 1
    assert sells.iloc[0]["reason"] == "stop_loss"
    assert sells.iloc[0]["price"] == pytest.approx(9.4)
    assert result.summary["counts"]["blocked_closes"] == 0
    assert result.summary["counts"]["blocked_take_profits"] == 0
    assert result.summary["counts"]["blocked_stops"] == 0
    assert result.daily["cash"].tolist() == pytest.approx(
        [1200.0 - 1006.01, 1200.0 - 1006.01 + _sell_proceeds(9.4, 100)]
    )


def test_price_target_nonfinite_on_entry_day_and_valid_nontrigger_day(tmp_path: Path) -> None:
    # close_condition.price = entry_price/(open-prev_close)（up 方向）。
    # 买入日 open==prev_close（rel=0，不评估）；第 2 个有效日 open==prev_close → 非有限；
    # 第 3 个有效日 open!=prev_close → 目标 200（远超 high，不触发）；第 4 日再次非有限。
    stocks = {
        "sh600000": {
            "dates": DATES[:4],
            "closes": [10.0, 10.05, 10.2, 10.3],
            "opens": [10.0, 10.0, 10.1, 10.2],
            "highs": [10.0, 10.2, 10.3, 10.4],
            "lows": [10.0, 9.9, 10.0, 10.1],
        }
    }
    stage = _stage(
        buy_condition=["close >= 10"],
        close_condition={"direction": "up", "price": "entry_price / (open - prev_close)"},
        take_profit={"direction": "up", "price": "entry_price * 100"},
        stop_loss=["close < entry_price * 0.5"],
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)
    assert result.summary["counts"] == _counts(
        candidates_total=1, buys=1, selected=1, nonfinite_events=2
    )
    assert result.summary["nonfinite_by_rule"]["close_condition.price"] == 2
    assert [item["date"] for item in result.summary["nonfinite_examples"]] == [
        DATES[1],
        DATES[3],
    ]
    assert result.trades["side"].tolist() == ["buy"]
    assert result.daily["positions_count"].tolist() == [1, 1, 1, 1]
    pos = result.positions.iloc[0]
    assert pos["holding_days"] == 3
    assert pos["last_close"] == pytest.approx(10.3)
    assert result.daily["market_value"].tolist() == pytest.approx([1000.0, 1005.0, 1020.0, 1030.0])


def test_stop_loss_any_true_sells_even_if_another_expression_nonfinite(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 9.4],
            "opens": [10.0, 9.4],
            "highs": [10.0, 9.4],
            "lows": [10.0, 9.4],
        }
    }
    stage = _stage(
        buy_condition=["close >= 10"],
        stop_loss=["close < entry_price * 0.95", "(close / (high - low)) < 0.5"],
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)
    assert result.summary["counts"] == _counts(
        candidates_total=1, buys=1, sells=1, selected=1, nonfinite_events=1
    )
    assert result.summary["nonfinite_by_rule"]["stop_loss[0]"] == 0
    assert result.summary["nonfinite_by_rule"]["stop_loss[1]"] == 1
    sells = result.trades[result.trades["side"] == "sell"]
    assert len(sells) == 1
    assert sells.iloc[0]["reason"] == "stop_loss"
    assert sells.iloc[0]["price"] == pytest.approx(9.4)


# ---------------------------------------------------------------------------
# 13. 预热：区间前个股历史 / market_close / 广度；指数/广度需求推断
# ---------------------------------------------------------------------------


def test_entry_indicator_warmup_uses_pre_start_stock_history(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:4],
            "closes": [10.0, 10.0, 10.5, 10.5],
            "opens": [10.0, 10.0, 10.5, 10.5],
            "highs": [10.0, 10.0, 10.5, 10.5],
            "lows": [10.0, 10.0, 10.5, 10.5],
        }
    }
    stage = _stage(buy_condition=["ma(close, 3) > 10"])
    result = _run(tmp_path, stocks, stage=stage, start=DATES[2], end=DATES[3], capital=1200.0)
    _assert_result_schema(result)
    assert [str(day.date()) for day in result.daily["date"]] == DATES[2:4]
    assert len(result.candidates) == 1
    assert result.candidates.iloc[0]["date"] == pd.Timestamp(DATES[2])
    assert result.trades.iloc[0]["price"] == pytest.approx(10.5)
    assert result.trades.iloc[0]["shares"] == 100
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)


def test_market_close_warmup_uses_pre_start_index_rows_and_trims_when_absent(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:4],
            "closes": [10.0, 10.0, 10.0, 10.0],
        }
    }
    stage = _stage(
        open_condition=["market_close > ma(market_close, 2)"],
        buy_condition=["close >= 10"],
    )
    index_closes = {
        DATES[0]: 3000.0,
        DATES[1]: 3000.0,
        DATES[2]: 3010.0,
        DATES[3]: 3020.0,
    }
    # 指数文件含 start 前 2 行 → 区间首日 ma2=(3000+3010)/2=3005 < 3010 → 首日有信号
    with_warmup = _run(
        tmp_path,
        stocks,
        stage=stage,
        start=DATES[2],
        end=DATES[3],
        capital=1200.0,
        index_closes=index_closes,
    )
    _assert_result_schema(with_warmup)
    assert with_warmup.summary["data_summary"]["require_index"] is True
    assert with_warmup.summary["data_summary"]["require_breadth"] is False
    assert len(with_warmup.candidates) == 1
    assert with_warmup.candidates.iloc[0]["date"] == pd.Timestamp(DATES[2])
    assert with_warmup.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)

    # 指数文件只覆盖请求区间（无 start 前预热行）→ 首日 ma2 未 ready，无信号；第 2 日 ready 且有信号。
    without_warmup = _run(
        tmp_path,
        stocks,
        stage=stage,
        start=DATES[2],
        end=DATES[3],
        capital=1200.0,
        index_dates=DATES[2:4],
        index_closes=index_closes,
    )
    _assert_result_schema(without_warmup)
    assert len(without_warmup.candidates) == 1
    assert without_warmup.candidates.iloc[0]["date"] == pd.Timestamp(DATES[3])
    assert without_warmup.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)
    assert without_warmup.trades.iloc[0]["price"] == pytest.approx(10.0)


def test_breadth_required_warmup_warning_and_flag(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:4],
            "closes": [10.0, 10.0, 10.0, 10.0],
        }
    }
    stage = _stage(
        open_condition=["up_count > ma(up_count, 2)"],
        buy_condition=["close >= 10"],
    )
    ups = {DATES[0]: 1000, DATES[1]: 1000, DATES[2]: 2000, DATES[3]: 3000}
    with_warmup = _run(
        tmp_path,
        stocks,
        stage=stage,
        start=DATES[2],
        end=DATES[3],
        capital=1200.0,
        breadth_ups=ups,
    )
    _assert_result_schema(with_warmup)
    data = with_warmup.summary["data_summary"]
    assert data["require_index"] is False
    assert data["require_breadth"] is True
    assert data["breadth_note"] is not None and "旧固定阈值" in data["breadth_note"]
    assert any("旧固定阈值" in warning for warning in with_warmup.summary["warnings"])
    assert len(with_warmup.candidates) == 1
    assert with_warmup.candidates.iloc[0]["date"] == pd.Timestamp(DATES[2])

    # 广度只覆盖区间（无 start 前预热行）：首日 ma2 未 ready；次日 (2000+3000)/2=2500 < 3000 才有信号
    no_warmup = _run(
        tmp_path,
        stocks,
        stage=stage,
        start=DATES[2],
        end=DATES[3],
        capital=1200.0,
        breadth_dates=DATES[2:4],
        breadth_ups=ups,
    )
    _assert_result_schema(no_warmup)
    assert len(no_warmup.candidates) == 1
    assert no_warmup.candidates.iloc[0]["date"] == pd.Timestamp(DATES[3])


def test_require_flags_inferred_from_union_of_all_expressions(tmp_path: Path) -> None:
    stocks = {"sh600000": {"dates": DATES[:1], "closes": [10.0]}}
    # 不引用市场/广度列：即使对应文件缺失也能运行（不被读取）
    plain = _run(tmp_path, stocks, write_index=False, write_breadth=False, capital=1200.0)
    assert plain.summary["data_summary"]["require_index"] is False
    assert plain.summary["data_summary"]["require_breadth"] is False
    assert plain.summary["counts"]["buys"] == 1

    # 仅 open_condition 引用 market_close → require_index；缺指数文件硬失败
    with pytest.raises(ValueError):
        _run(
            tmp_path,
            stocks,
            stage=_stage(open_condition=["market_close > 0"]),
            write_index=False,
            capital=1200.0,
        )
    # 仅 stop_loss 引用 market_close → 也要求指数（union 含退出规则）
    with pytest.raises(ValueError):
        _run(
            tmp_path,
            stocks,
            stage=_stage(stop_loss=["market_close < 0"]),
            write_index=False,
            capital=1200.0,
        )
    # 仅 stop_loss 引用广度列 → 要求广度
    with pytest.raises(ValueError):
        _run(
            tmp_path,
            stocks,
            stage=_stage(stop_loss=["up_count >= 0"]),
            write_breadth=False,
            capital=1200.0,
        )
    # 仅 price 表达式（不允许市场列）不会要求外部数据；正常只引用个股列 + 指数缺失不报错
    ok = _run(
        tmp_path,
        stocks,
        stage=_stage(
            open_condition=["1 == 1"],
            close_condition={"direction": "down", "price": "entry_price * 0.9"},
            take_profit={"direction": "up", "price": "entry_price * 1.1"},
            stop_loss=["close < entry_price * 0.5"],
        ),
        write_index=False,
        write_breadth=False,
        capital=1200.0,
    )
    assert ok.summary["data_summary"]["require_index"] is False
    assert ok.summary["data_summary"]["require_breadth"] is False


# ---------------------------------------------------------------------------
# 14. 期末持仓 / 不强制平仓 / 数据提前终止
# ---------------------------------------------------------------------------


def test_end_positions_marked_at_last_close_without_forced_liquidation(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:3],
            "closes": [10.0, 10.5, 10.6],
            "opens": [10.0, 10.4, 10.5],
            "highs": [10.0, 10.6, 10.7],
            "lows": [10.0, 10.3, 10.4],
        }
    }
    stage = _stage(buy_condition=["close >= 10"])
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)
    assert result.trades["side"].tolist() == ["buy"]
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)
    pos = result.positions.iloc[0]
    assert pos["shares"] == 100
    assert pos["entry_date"] == pd.Timestamp(DATES[0])
    assert pos["entry_price"] == pytest.approx(10.0)
    assert pos["last_close"] == pytest.approx(10.6)
    assert pos["market_value"] == pytest.approx(1060.0)
    assert pos["holding_days"] == 2
    cash = 1200.0 - 1006.01
    assert result.daily["cash"].tolist() == pytest.approx([cash, cash, cash])
    assert result.daily["market_value"].tolist() == pytest.approx([1000.0, 1050.0, 1060.0])
    assert result.daily["equity"].tolist() == pytest.approx([cash + 1000.0, cash + 1050.0, cash + 1060.0])
    assert result.summary["metrics"]["final_equity"] == pytest.approx(cash + 1060.0)
    assert result.summary["trade_stats"]["round_trips"] == 0
    assert result.summary["data_summary"]["end_positions_count"] == 1
    assert result.summary["data_summary"]["end_positions_without_recent_bar"] == []


def test_stale_held_position_keeps_last_close_and_is_reported(tmp_path: Path) -> None:
    stocks = {
        # A 的数据只到 DATES[1]，但区间结束于 DATES[2]；B 提供 DATES[2] 的日历
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 10.5],
            "opens": [10.0, 10.5],
            "highs": [10.0, 10.6],
            "lows": [10.0, 10.4],
        },
        "sz000001": {"dates": DATES[:3], "closes": [5.0, 5.0, 5.0]},
    }
    stage = _stage(buy_condition=["close >= 10"])
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)
    assert result.daily["market_value"].tolist() == pytest.approx([1000.0, 1050.0, 1050.0])
    assert result.daily["positions_count"].tolist() == [1, 1, 1]
    cash = 1200.0 - 1006.01
    assert result.daily["cash"].tolist() == pytest.approx([cash, cash, cash])
    assert result.daily["equity"].tolist() == pytest.approx(
        [cash + 1000.0, cash + 1050.0, cash + 1050.0]
    )
    pos = result.positions.iloc[0]
    assert pos["code"] == "sh600000"
    assert pos["last_close"] == pytest.approx(10.5)
    # 停牌/数据终止不计 holding_days：最后有效 bar 为买入后第 1 个有效交易日
    assert pos["holding_days"] == 1
    assert pos["market_value"] == pytest.approx(1050.0)
    assert result.summary["data_summary"]["end_positions_without_recent_bar"] == ["sh600000"]
    assert any("最后" in warning or "数据" in warning for warning in result.summary["warnings"])
    assert result.trades["side"].tolist() == ["buy"]


# ---------------------------------------------------------------------------
# 15. 无未来函数：区间后数据不影响；区间内未来价格不影响此前结果
# ---------------------------------------------------------------------------


def test_future_rows_after_end_do_not_affect_result(tmp_path: Path) -> None:
    base_a = {
        "dates": DATES[:3],
        "closes": [10.0, 10.2, 10.3],
        "opens": [10.0, 10.1, 10.2],
        "highs": [10.0, 10.3, 10.4],
        "lows": [10.0, 10.0, 10.1],
    }
    base_b = {"dates": DATES[:3], "closes": [5.0, 5.0, 5.0]}
    stocks = {"sh600000": base_a, "sz000001": base_b}
    stage = _stage(buy_condition=["close >= 10"])
    reference = _run(tmp_path, stocks, stage=stage, start=DATES[0], end=DATES[2], capital=1200.0)

    # 追加区间后的极端行情：若不截断/有未来函数，会改变止损/权益/候选。
    extended_a = {
        "dates": DATES[:6],
        "closes": [10.0, 10.2, 10.3, 2.0, 2.0, 2.0],
        "opens": [10.0, 10.1, 10.2, 2.0, 2.0, 2.0],
        "highs": [10.0, 10.3, 10.4, 2.1, 2.1, 2.1],
        "lows": [10.0, 10.0, 10.1, 1.9, 1.9, 1.9],
    }
    extended_b = {"dates": DATES[:6], "closes": [5.0, 5.0, 5.0, 20.0, 20.0, 20.0]}
    with_future = _run(
        tmp_path,
        {"sh600000": extended_a, "sz000001": extended_b},
        stage=stage,
        start=DATES[0],
        end=DATES[2],
        capital=1200.0,
    )
    assert with_future.summary == reference.summary
    pd.testing.assert_frame_equal(with_future.daily, reference.daily)
    pd.testing.assert_frame_equal(with_future.trades, reference.trades)
    pd.testing.assert_frame_equal(with_future.candidates, reference.candidates)
    pd.testing.assert_frame_equal(with_future.positions, reference.positions)


def test_changing_later_in_range_prices_does_not_change_earlier_outputs(tmp_path: Path) -> None:
    base = {
        "dates": DATES[:8],
        "closes": [10.0, 10.2, 10.4, 10.6, 10.8, 11.0, 11.2, 11.4],
        "opens": [10.0, 10.1, 10.3, 10.5, 10.7, 10.9, 11.1, 11.3],
        "highs": [10.0, 10.3, 10.5, 10.7, 10.9, 11.1, 11.3, 11.5],
        "lows": [10.0, 10.0, 10.2, 10.4, 10.6, 10.8, 11.0, 11.2],
    }
    stage = _stage(buy_condition=["close >= 10"])
    reference = _run(tmp_path, {"sh600000": base}, stage=stage, capital=1200.0)

    # 只改第 5 个交易日（index 4）及以后的价格，前 4 日的结果必须完全一致。
    changed = {
        "dates": DATES[:8],
        "closes": [10.0, 10.2, 10.4, 10.6, 2.0, 2.1, 2.2, 2.3],
        "opens": [10.0, 10.1, 10.3, 10.5, 1.9, 2.0, 2.1, 2.2],
        "highs": [10.0, 10.3, 10.5, 10.7, 2.2, 2.3, 2.4, 2.5],
        "lows": [10.0, 10.0, 10.2, 10.4, 1.8, 1.9, 2.0, 2.1],
    }
    altered = _run(tmp_path, {"sh600000": changed}, stage=stage, capital=1200.0)

    pd.testing.assert_frame_equal(altered.daily.iloc[:4], reference.daily.iloc[:4])
    cutoff = pd.Timestamp(DATES[3])
    pd.testing.assert_frame_equal(
        altered.trades[altered.trades["date"] <= cutoff].reset_index(drop=True),
        reference.trades[reference.trades["date"] <= cutoff].reset_index(drop=True),
    )
    pd.testing.assert_frame_equal(
        altered.candidates[altered.candidates["date"] <= cutoff].reset_index(drop=True),
        reference.candidates[reference.candidates["date"] <= cutoff].reset_index(drop=True),
    )
    # 改后的后续行情确实改变了之后的结果（证明测试不是平凡相等）
    assert not altered.daily["equity"].equals(reference.daily["equity"])
    assert altered.summary["counts"]["sells"] > reference.summary["counts"]["sells"]


# ---------------------------------------------------------------------------
# 16. 全停牌股票跳过 / 多股票小宇宙不变量 / 条件 AND / 参数校验
# ---------------------------------------------------------------------------


def test_all_suspended_stock_is_skipped_and_small_universe_still_runs(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 10.0],
            "volumes": [0.0, 0.0],
        },
        "sz000001": {"dates": DATES[:2], "closes": [10.0, 10.0]},
    }
    result = _run(tmp_path, stocks, capital=1200.0)
    _assert_result_schema(result)
    data = result.summary["data_summary"]
    assert data["stocks_in_universe"] == 2
    assert data["stocks_simulated"] == 1
    assert data["stocks_skipped_empty"] == 1
    assert data["trading_days"] == 2
    assert result.candidates["code"].tolist() == ["sz000001"]  # 第 1 日买入；第 2 日已持仓
    assert len(result.candidates) == 1
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)
    assert any("停牌" in warning or "跳过" in warning for warning in result.summary["warnings"])


def test_open_and_buy_condition_lists_are_and(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 10.0],
            "volumes": [500.0, 500.0],
        },
        "sz000001": {
            "dates": DATES[:2],
            "closes": [10.0, 10.0],
            "volumes": [2000.0, 2000.0],
        },
    }
    stage = _stage(
        open_condition=["market_close > 3000", "up_count >= 1500"],
        buy_condition=["close > open - 10", "volume > 1000"],
    )
    index_closes = {DATES[0]: 2900.0, DATES[1]: 3100.0}
    breadth_ups = {DATES[0]: 1000, DATES[1]: 2000}
    result = _run(
        tmp_path,
        stocks,
        stage=stage,
        capital=1200.0,
        index_closes=index_closes,
        breadth_ups=breadth_ups,
    )
    _assert_result_schema(result)
    # 第 1 日 open 条件不全真（指数 2900、up 1000）→ 无候选；
    # 第 2 日 open 全真；sh600000 volume 500 不满足 buy 全真 → 仅 sz000001。
    assert result.candidates["code"].tolist() == ["sz000001"]
    assert result.candidates.iloc[0]["date"] == pd.Timestamp(DATES[1])
    assert result.trades["code"].tolist() == ["sz000001"]
    assert result.trades.iloc[0]["price"] == pytest.approx(10.0)
    assert result.summary["data_summary"]["require_index"] is True
    assert result.summary["data_summary"]["require_breadth"] is True
    assert result.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)


def test_multi_stock_invariants_cash_shares_candidates_metrics(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:5],
            "closes": [10.0, 11.0, 10.2, 10.3, 10.4],
            "opens": [10.0, 10.5, 10.2, 10.3, 10.4],
            "highs": [10.0, 11.2, 10.4, 10.5, 10.6],
            "lows": [10.0, 10.4, 10.0, 10.1, 10.2],
        },
        "sz000001": {
            "dates": DATES[:5],
            "closes": [10.0, 10.2, 10.4, 10.6, 10.8],
            "opens": [10.0, 10.1, 10.3, 10.5, 10.7],
            "highs": [10.0, 10.3, 10.5, 10.7, 10.9],
            "lows": [10.0, 10.0, 10.2, 10.4, 10.6],
        },
        "sz000002": {
            "dates": DATES[:5],
            "closes": [8.0, 8.2, 8.4, 8.6, 8.8],
            "opens": [8.0, 8.1, 8.3, 8.5, 8.7],
            "highs": [8.0, 8.3, 8.5, 8.7, 8.9],
            "lows": [8.0, 8.0, 8.2, 8.4, 8.6],
        },
    }
    stage = _stage(
        buy_condition=["close > open"],
        stop_loss=["close < entry_price * 0.97"],
        close_condition={"direction": "down", "price": "entry_price * 0.9"},
        take_profit={"direction": "up", "price": "entry_price * 1.08"},
    )
    result = _run(tmp_path, stocks, stage=stage, capital=10000.0)
    _assert_result_schema(result)

    # 基础不变量
    assert result.daily["cash"].ge(0.0).all()
    assert result.daily["market_value"].ge(0.0).all()
    assert result.daily["equity"].ge(0.0).all()
    assert (result.daily["equity"] - (result.daily["cash"] + result.daily["market_value"])).abs().max() <= 1e-8
    assert (result.positions["shares"] % 100 == 0).all()
    assert (result.trades["shares"] % 100 == 0).all()
    assert result.positions["shares"].gt(0).all()
    assert result.daily["positions_count"].iloc[-1] == len(result.positions)
    assert [str(day.date()) for day in result.daily["date"]] == DATES[:5]

    counts = result.summary["counts"]
    assert counts["buys"] == int((result.trades["side"] == "buy").sum())
    assert counts["sells"] == int((result.trades["side"] == "sell").sum())
    assert counts["candidates_total"] == len(result.candidates)
    assert counts["candidates_total"] == (
        counts["selected"] + counts["skipped_unaffordable"] + counts["skipped_not_selected"]
    )
    assert counts["buys"] == counts["selected"] - counts["blocked_buys"]
    assert counts["buys"] <= counts["selected"]

    # 逐笔现金守恒：initial - Σ(买入成交额+买入费) + Σ(卖出成交额-卖出费) == 最后现金
    flows = 0.0
    for _, trade in result.trades.iterrows():
        notional = float(trade["price"]) * int(trade["shares"])
        if trade["side"] == "buy":
            flows -= notional + float(trade["cost"])
        else:
            flows += notional - float(trade["cost"])
    assert result.daily["cash"].iloc[-1] == pytest.approx(10000.0 + flows, abs=1e-6)

    # 候选表 rank 连续、reason 合法、target 与 selected 一致
    for _, group in result.candidates.groupby("date", sort=True):
        assert group["rank"].tolist() == list(range(1, len(group) + 1))
    assert set(result.candidates["reason"]).issubset(
        {"selected", "not_selected_score", "unaffordable", "blocked_buy"}
    )
    for _, cand in result.candidates.iterrows():
        if cand["reason"] == "unaffordable":
            assert bool(cand["selected"]) is False
            assert cand["target_amount"] == pytest.approx(0.0)
        if cand["reason"] == "not_selected_score":
            assert bool(cand["selected"]) is False
            assert cand["target_amount"] == pytest.approx(0.0)

    # 持仓按 code 升序；每只股票至多一个未平仓；买入数量与期末持仓 + 已卖数量守恒
    assert result.positions["code"].tolist() == sorted(result.positions["code"].tolist())
    for code in result.trades["code"].unique():
        net = 0
        for _, trade in result.trades[result.trades["code"] == code].iterrows():
            net += int(trade["shares"]) if trade["side"] == "buy" else -int(trade["shares"])
        held = int(result.positions.loc[result.positions["code"] == code, "shares"].sum())
        assert net == held
    # 卖出前必须已有同 code 的买入，且每只持仓的卖出价/原因可审计
    for _, trade in result.trades[result.trades["side"] == "sell"].iterrows():
        assert trade["reason"] in {"close_condition", "take_profit", "stop_loss"}
        assert trade["entry_price"] > 0
        assert trade["holding_days"] >= 1

    # 确定性
    again = _run(tmp_path, stocks, stage=stage, capital=10000.0)
    assert again.summary == result.summary
    for attr in ("daily", "trades", "candidates", "positions"):
        pd.testing.assert_frame_equal(getattr(again, attr), getattr(result, attr))


def test_invalid_inputs_raise_value_error(tmp_path: Path) -> None:
    stocks = {"sh600000": {"dates": DATES[:1], "closes": [10.0]}}
    with pytest.raises(ValueError):
        _run(tmp_path, stocks, capital=0.0)
    with pytest.raises(ValueError):
        _run(tmp_path, stocks, capital=-100.0)
    with pytest.raises(ValueError):
        _run(tmp_path, stocks, capital=float("nan"))
    with pytest.raises(ValueError):
        _run(tmp_path, stocks, capital=float("inf"))
    with pytest.raises(ValueError):
        _run(tmp_path, stocks, capital=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        _run(tmp_path, stocks, capital="100000")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        _run(tmp_path, stocks, start=DATES[1], end=DATES[0])
    with pytest.raises(ValueError):
        _run(tmp_path, stocks, codes=["sh600000", "sz999999"])
    # stage 必须是 StageSpec
    with pytest.raises(ValueError):
        run_stock_simulation(
            {"stage_id": "bad"},  # type: ignore[arg-type]
            start=DATES[0],
            end=DATES[0],
            data_dir=tmp_path / "stock data",
        )
    # 空候选/无交易时仍返回完整 schema
    empty = _run(tmp_path, stocks, stage=_stage(buy_condition=["1 == 0"]), capital=1200.0)
    _assert_result_schema(empty)
    assert empty.summary["counts"] == _counts()
    assert empty.daily["positions_count"].tolist() == [0]


# ---------------------------------------------------------------------------
# 17. 补充边界：首行 prev_close 涨停 / 退出引用外生列 / open 非有限 / 子集 / 边界资金
# ---------------------------------------------------------------------------


def test_first_row_prev_close_numeric_is_used_for_limit_up_check(tmp_path: Path) -> None:
    stage = _stage(buy_condition=["close > 0"])
    # 首行 raw 前收 9.0 → qfq prev_close=9.0（数值，非 NaN）；close 10 >= 9*1.097 → 涨停不买
    blocked = _run(
        tmp_path / "blocked",
        {"sh600000": {"dates": DATES[:1], "closes": [10.0], "prev_closes": [9.0]}},
        stage=stage,
        capital=1200.0,
    )
    _assert_result_schema(blocked)
    assert blocked.summary["counts"] == _counts()
    assert blocked.candidates.empty and blocked.trades.empty
    assert blocked.daily["cash"].tolist() == pytest.approx([1200.0])

    allowed = _run(
        tmp_path / "allowed",
        {"sh600000": {"dates": DATES[:1], "closes": [10.0], "prev_closes": [10.0]}},
        stage=stage,
        capital=1200.0,
    )
    assert allowed.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)
    assert allowed.trades.iloc[0]["price"] == pytest.approx(10.0)


def test_stop_loss_can_reference_market_close_on_held_positions(tmp_path: Path) -> None:
    stocks = {"sh600000": {"dates": DATES[:2], "closes": [10.0, 10.0]}}
    stage = _stage(buy_condition=["close >= 10"], stop_loss=["market_close < 3000"])
    result = _run(
        tmp_path,
        stocks,
        stage=stage,
        capital=1200.0,
        index_closes={DATES[0]: 3100.0, DATES[1]: 2900.0},
    )
    _assert_result_schema(result)
    assert result.summary["data_summary"]["require_index"] is True
    assert result.summary["counts"] == _counts(
        candidates_total=1, buys=1, sells=1, selected=1
    )
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(sells) == 1
    assert sells.iloc[0]["date"] == pd.Timestamp(DATES[1])
    assert sells.iloc[0]["reason"] == "stop_loss"
    assert sells.iloc[0]["price"] == pytest.approx(10.0)
    assert result.daily["positions_count"].tolist() == [1, 0]
    assert result.daily["cash"].tolist() == pytest.approx(
        [1200.0 - 1006.01, 1200.0 - 1006.01 + _sell_proceeds(10.0, 100)]
    )


def test_open_condition_nonfinite_counted_and_blocks_candidates(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 10.0],
            "opens": [10.0, 10.0],
            "highs": [10.0, 10.0],
            "lows": [10.0, 10.0],
        }
    }
    expr = "close / (high - low) > 0"
    stage = _stage(open_condition=[expr], buy_condition=["close > 0"])
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)
    assert result.summary["counts"] == _counts(nonfinite_events=2)
    assert result.summary["nonfinite_by_rule"]["open_condition[0]"] == 2
    assert result.summary["nonfinite_by_rule"]["buy_condition[0]"] == 0
    assert result.summary["nonfinite_examples"] == [
        {"date": DATES[0], "code": "sh600000", "field": "open_condition[0]", "expr": expr},
        {"date": DATES[1], "code": "sh600000", "field": "open_condition[0]", "expr": expr},
    ]
    assert result.candidates.empty and result.trades.empty and result.positions.empty
    assert result.daily["cash"].tolist() == pytest.approx([1200.0, 1200.0])


def test_codes_subset_and_stock_without_rows_in_range_are_reported(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {"dates": DATES[:1], "closes": [10.0]},
        "sz000001": {"dates": DATES[:1], "closes": [10.0]},
        # 只在区间之后才有行情
        "sz000002": {"dates": DATES[4:6], "closes": [10.0, 10.0]},
    }
    subset = _run(
        tmp_path / "subset",
        stocks,
        codes=["sh600000"],
        start=DATES[0],
        end=DATES[0],
        capital=1200.0,
    )
    _assert_result_schema(subset)
    assert subset.summary["data_summary"]["stocks_in_universe"] == 1
    assert subset.summary["data_summary"]["stocks_simulated"] == 1
    assert subset.candidates["code"].tolist() == ["sh600000"]
    assert subset.summary["counts"] == _counts(candidates_total=1, buys=1, selected=1)

    full = _run(
        tmp_path / "full",
        stocks,
        start=DATES[0],
        end=DATES[0],
        capital=1200.0,
    )
    _assert_result_schema(full)
    data = full.summary["data_summary"]
    assert data["stocks_in_universe"] == 3
    assert data["stocks_simulated"] == 2
    assert data["stocks_skipped_no_data_in_range"] == 1
    assert data["stocks_skipped_empty"] == 0
    # 两只候选同分同价：6 位数字代码 sz000001 先于 sh600000；C=1200 只够 k=1
    assert full.candidates["code"].tolist() == ["sz000001", "sh600000"]
    assert full.trades["code"].tolist() == ["sz000001"]
    assert full.summary["counts"] == _counts(
        candidates_total=2, buys=1, selected=1, skipped_not_selected=1
    )
    assert any("区间内无有效行情" in warning for warning in full.summary["warnings"])


def test_k_equal_weight_exact_one_lot_boundary_no_negative_cash(tmp_path: Path) -> None:
    stocks = {
        "sz000001": {"dates": DATES[:1], "closes": [10.0]},
        "sz000002": {"dates": DATES[:1], "closes": [10.0]},
    }
    # C = 2 * 一手总成本 1006.01 = 2012.02 → k=2、每只正好 1 手，余钱≈0 且现金不得为负
    result = _run(tmp_path, stocks, capital=2012.02)
    _assert_result_schema(result)
    assert result.summary["counts"] == _counts(candidates_total=2, buys=2, selected=2)
    assert result.daily["cash"].tolist()[0] == pytest.approx(0.0, abs=1e-6)
    assert result.daily["cash"].tolist()[0] >= 0.0
    assert result.trades["shares"].tolist() == [100, 100]
    assert result.daily["market_value"].tolist() == pytest.approx([2000.0])
    assert result.positions["shares"].tolist() == [100, 100]


def test_stop_loss_indicator_keeps_pre_entry_warmup_prefix(tmp_path: Path) -> None:
    # 第 3 行（index 2）才买入；stop 的 ma(close,3) 在买入后的首个可卖日（index 3）
    # 需要 index 1,2,3 三行 → 必须在完整历史上求值再切片，不能从 entry_idx 重新起算预热。
    stocks = {
        "sh600000": {
            "dates": DATES[:4],
            "closes": [10.0, 10.0, 10.5, 9.6],
            "opens": [10.0, 10.0, 10.5, 9.6],
            "highs": [10.0, 10.0, 10.5, 9.7],
            "lows": [10.0, 10.0, 10.5, 9.5],
        }
    }
    stage = _stage(
        buy_condition=["close > 10.2"],
        stop_loss=["close < ma(close, 3) * 0.97"],
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)
    assert result.summary["counts"] == _counts(
        candidates_total=1, buys=1, sells=1, selected=1
    )
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(sells) == 1
    assert sells.iloc[0]["date"] == pd.Timestamp(DATES[3])
    assert sells.iloc[0]["reason"] == "stop_loss"
    assert sells.iloc[0]["price"] == pytest.approx(9.6)
    assert sells.iloc[0]["holding_days"] == 1
    assert result.daily["positions_count"].tolist() == [0, 0, 1, 0]
    # ma(10.0,10.5,9.6)=10.0333…；*0.97=9.7323… > 9.6 → 止损成立；若丢掉 index 1 预热则不成立。
    assert 9.6 < (10.0 + 10.5 + 9.6) / 3.0 * 0.97


def test_close_condition_price_may_use_prev_close_on_first_sellable_day(tmp_path: Path) -> None:
    stocks = {
        "sh600000": {
            "dates": DATES[:2],
            "closes": [10.0, 9.9],
            "opens": [10.0, 9.9],
            "highs": [10.0, 10.1],
            "lows": [10.0, 9.7],
        }
    }
    stage = _stage(
        buy_condition=["close >= 10"],
        close_condition={"direction": "down", "price": "prev_close * 0.98"},
        take_profit={"direction": "up", "price": "entry_price * 2.0"},
        stop_loss=["close < entry_price * 0.5"],
    )
    result = _run(tmp_path, stocks, stage=stage, capital=1200.0)
    _assert_result_schema(result)
    # 第 2 日 prev_close=10（已 ready，lookback=1）→ target 9.8；low 9.7<=9.8 → fill=min(9.9,9.8)=9.8
    sells = result.trades[result.trades["side"] == "sell"].reset_index(drop=True)
    assert len(sells) == 1
    assert sells.iloc[0]["date"] == pd.Timestamp(DATES[1])
    assert sells.iloc[0]["reason"] == "close_condition"
    assert sells.iloc[0]["price"] == pytest.approx(9.8)
    assert result.summary["counts"] == _counts(
        candidates_total=1, buys=1, sells=1, selected=1
    )
