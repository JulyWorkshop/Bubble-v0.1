"""Task 4 回测 / TWR 测试（全部离线：合成行情 + tmp_path；不联网、不写真实 data/）。"""

from __future__ import annotations

import dataclasses
import json
import math
from pathlib import Path

import pandas as pd
import pytest

from bubble import fund_data, permanent, sources

BASES = {"510880": 1.0, "510300": 4.0, "511010": 10.0, "518880": 5.0}


# --------------------------------------------------------------------------- helpers


def _index_frame(dates, *, level=3000.0):
    return pd.DataFrame(
        {
            "date": pd.to_datetime(list(dates)),
            "open": level,
            "high": level * 1.01,
            "low": level * 0.99,
            "close": level,
            "volume": 1_000_000_000.0,
            "prev_close": level,
            "source": "baostock",
            "snapshot_date": pd.Timestamp("2026-12-21"),
            "adjust_available": True,
            "is_st": False,
        }
    )


def _etf_frame(dates, *, base=1.0, drift=0.001, volume=100_000.0, tradestatus=1):
    rows = []
    prev_close = base
    for i, day in enumerate(dates):
        open_price = base * (1.0 + drift) ** i
        close_price = open_price * 1.0005
        rows.append(
            {
                "date": pd.Timestamp(day),
                "open": open_price,
                "high": max(open_price, close_price) * 1.001,
                "low": min(open_price, close_price) * 0.999,
                "close": close_price,
                "prev_close": prev_close,
                "volume": volume,
                "amount": 1_000_000.0,
                "tradestatus": tradestatus,
                "source": "baostock",
                "snapshot_date": pd.Timestamp("2026-12-21"),
            }
        )
        prev_close = close_price
    return pd.DataFrame(rows)


def _config():
    return permanent.load_permanent_config(permanent.DEFAULT_CONFIG_PATH)


def _dataset(dates, *, drift=0.001):
    dates = list(dates)
    index = _index_frame(dates)
    etfs = {code: _etf_frame(dates, base=base, drift=drift) for code, base in BASES.items()}
    return index, etfs


def _bday_dates(start="2025-01-02", end="2025-06-30"):
    return [d.strftime("%Y-%m-%d") for d in pd.bdate_range(start, end)]


def _monthly_dates(start_year=2015, end_year=2022):
    dates = []
    for year in range(start_year, end_year + 1):
        for month in range(1, 13):
            first = pd.Timestamp(year=year, month=month, day=1)
            last = first + pd.offsets.MonthEnd(0)
            d = first
            while d.weekday() >= 5:
                d += pd.Timedelta(days=1)
            e = last
            while e.weekday() >= 5:
                e -= pd.Timedelta(days=1)
            dates.append(d.strftime("%Y-%m-%d"))
            if e != d:
                dates.append(e.strftime("%Y-%m-%d"))
    return dates


def _fetchers(index, etfs, calls=None):
    def index_fetcher(code, start, end, *, source, refresh, cache_dir):
        if calls is not None:
            calls.append(("index", code, start, end, source, refresh, cache_dir))
        return index.copy()

    def etf_fetcher(code, start, end, *, source, refresh, cache_dir):
        if calls is not None:
            calls.append(("etf", code, start, end, source, refresh, cache_dir))
        return etfs[code].copy()

    return index_fetcher, etf_fetcher


def _write_cache(cache_dir, dates):
    index, etfs = _dataset(dates)
    index_path = Path(cache_dir) / "index" / "sh000001.csv"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index.to_csv(index_path, index=False)
    etf_dir = Path(cache_dir) / "etf_bs"
    etf_dir.mkdir(parents=True, exist_ok=True)
    for code, frame in etfs.items():
        frame.to_csv(etf_dir / f"sh{code}.csv", index=False)
    return cache_dir


# --------------------------------------------------------------------------- TWR pure


def test_compute_twr_metrics_canonical_open_flow_vector():
    # 首日入金 100 → 100；次日开盘再入 100、当日涨 10% 至 220；第三日无入金、跌 10% 至 198
    equity = [
        {"date": "2025-01-02", "equity": 100.0},
        {"date": "2025-01-03", "equity": 220.0},
        {"date": "2025-01-06", "equity": 198.0},
    ]
    cashflows = [
        {"date": "2025-01-02", "kind": "initial", "amount": 100.0},
        {"date": "2025-01-03", "kind": "contribution", "amount": 100.0},
    ]
    m = permanent.compute_twr_metrics(equity, cashflows)
    assert m["twr"] == pytest.approx(-0.01)  # 1.10 * 0.90 - 1，不是 198/100-1=98%
    assert m["observations"] == 3
    assert m["calendar_days"] == 4  # 01-02 -> 01-06
    assert m["annualized_twr"] == pytest.approx((0.99) ** (365.0 / 4.0) - 1.0)
    assert m["twr_max_drawdown"] == pytest.approx(0.10)  # 1.10 -> 0.99
    assert m["equity_max_drawdown"] == pytest.approx(0.10)  # 220 -> 198
    d = m["daily"]
    assert [row["inflow"] for row in d] == [100.0, 100.0, 0.0]
    assert [row["capital_base"] for row in d] == [100.0, 200.0, 220.0]
    assert [row["return"] for row in d] == pytest.approx([0.0, 0.10, -0.10])
    assert [row["twr"] for row in d] == pytest.approx([0.0, 0.10, -0.01])
    assert d[-1]["wealth"] == pytest.approx(0.99)
    assert m["annualized_volatility"] == pytest.approx(
        pd.Series([0.0, 0.10, -0.10]).std(ddof=1) * math.sqrt(252)
    )


def test_compute_twr_metrics_drawdowns_differ_when_contributions_mask_loss():
    # 权益曲线 100 -> 120 -> 250 无回撤；但 TWR 为 1.0 -> 0.6 -> 0.46875（大回撤）
    equity = [
        {"date": "2025-01-02", "equity": 100.0},
        {"date": "2025-01-03", "equity": 120.0},
        {"date": "2025-01-06", "equity": 250.0},
    ]
    cashflows = [
        {"date": "2025-01-02", "kind": "initial", "amount": 100.0},
        {"date": "2025-01-03", "kind": "contribution", "amount": 100.0},
        {"date": "2025-01-06", "kind": "contribution", "amount": 200.0},
    ]
    m = permanent.compute_twr_metrics(equity, cashflows)
    assert m["daily"][1]["return"] == pytest.approx(-0.4)  # 120/(100+100)-1
    assert m["daily"][2]["return"] == pytest.approx(250.0 / 320.0 - 1.0)
    assert m["twr"] == pytest.approx(0.6 * (250.0 / 320.0) - 1.0)
    assert m["twr_max_drawdown"] == pytest.approx(1.0 - 0.6 * (250.0 / 320.0))
    assert m["equity_max_drawdown"] == 0.0


def test_compute_twr_metrics_zero_capital_days_skipped():
    equity = [
        {"date": "2025-01-02", "equity": 0.0},
        {"date": "2025-01-03", "equity": 100.0},
        {"date": "2025-01-06", "equity": 110.0},
    ]
    cashflows = [{"date": "2025-01-03", "kind": "contribution", "amount": 100.0}]
    m = permanent.compute_twr_metrics(equity, cashflows)
    assert m["observations"] == 2
    returns = [row["return"] for row in m["daily"]]
    assert returns[0] is None
    assert returns[1] == pytest.approx(0.0)
    assert returns[2] == pytest.approx(0.1)
    assert m["twr"] == pytest.approx(0.1)
    assert m["calendar_days"] == 4
    assert m["annualized_twr"] == pytest.approx(1.1 ** (365.0 / 4.0) - 1.0)
    assert m["twr_max_drawdown"] == 0.0 and m["equity_max_drawdown"] == 0.0

    # 全程零资本：TWR=0，不年化、不除零
    zero = permanent.compute_twr_metrics(
        [{"date": "2025-01-02", "equity": 0.0}, {"date": "2025-01-03", "equity": 0.0}], []
    )
    assert zero["twr"] == 0.0
    assert zero["observations"] == 0
    assert zero["annualized_twr"] is None
    assert zero["annualized_volatility"] is None
    assert zero["twr_max_drawdown"] == 0.0 and zero["equity_max_drawdown"] == 0.0

    # 单日：无自然日间隔 -> 不年化
    one = permanent.compute_twr_metrics(
        [{"date": "2025-01-02", "equity": 101.0}],
        [{"date": "2025-01-02", "kind": "initial", "amount": 100.0}],
    )
    assert one["twr"] == pytest.approx(0.01)
    assert one["calendar_days"] == 0
    assert one["annualized_twr"] is None


def test_compute_twr_metrics_rejects_cashflow_outside_equity_dates():
    with pytest.raises(ValueError, match="现金流"):
        permanent.compute_twr_metrics(
            [{"date": "2025-01-02", "equity": 100.0}],
            [{"date": "2025-01-03", "kind": "contribution", "amount": 10.0}],
        )


# --------------------------------------------------------------------------- single branch


def test_backtest_main_branch_core_gets_4750_not_5000():
    dates = _bday_dates("2025-01-02", "2025-03-31")
    index, etfs = _dataset(dates)
    res = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-03-31",
        initial_capital=0.0,
        monthly_total=5000.0,
        index_frame=index,
    )
    assert res["branch"] == "main"
    assert res["start_date"] == "2025-01-02" and res["end_date"] == "2025-03-31"
    assert res["trading_days"] == len(dates)
    assert res["initial_capital"] == 0.0
    assert res["monthly_total"] == 5000.0
    assert res["monthly_core"] == pytest.approx(4750.0)
    assert res["core_share"] == 0.95
    assert [c["date"] for c in res["cashflows"]] == [
        "2025-01-02",
        "2025-02-03",
        "2025-03-03",
    ]
    assert [c["kind"] for c in res["cashflows"]] == ["contribution"] * 3
    assert [c["amount"] for c in res["cashflows"]] == [4750.0] * 3
    assert res["total_contributions"] == pytest.approx(14250.0)
    assert 5000.0 not in [c["amount"] for c in res["cashflows"]]
    assert res["ending_equity"] == pytest.approx(res["daily"][-1]["equity"])
    assert res["twr"] == pytest.approx(res["daily"][-1]["twr"])
    assert res["twr_max_drawdown"] >= 0.0
    assert res["equity_max_drawdown"] >= 0.0
    assert res["total_costs"] == pytest.approx(sum(t["cost"] for t in res["trades"]))
    assert res["total_trades"] == len(res["trades"])
    assert res["total_orders"] == len(res["orders"])
    assert res["rebalance_count"] == sum(
        1 for _ in res["rebalance_triggered_dates"]
    )
    assert res["cash_yield_source"] == "fallback"
    assert res["cash_yield_fallback_annual_yield"] == 0.015
    assert [y["year"] for y in res["yearly"]] == [2025]
    assert res["stress_years"] == []
    assert res["stress_years_missing"] == [2015, 2016, 2018, 2022]
    # 年均/全期平均权重
    assert set(res["average_weights"]) == {"stock", "bond", "gold", "cash"}
    assert sum(res["average_weights"].values()) == pytest.approx(1.0)
    # 首日现金收益为 0（首日不计息），后续有现金利息
    assert res["daily"][0]["cash_yield"] == 0.0
    assert res["total_cash_yield"] > 0.0
    assert res["total_cash_yield"] == pytest.approx(sum(d["cash_yield"] for d in res["daily"]))
    # 严格 JSON
    json.dumps(res, allow_nan=False)


def test_backtest_initial_capital_and_monthly_override():
    dates = _bday_dates("2025-01-02", "2025-02-28")
    index, etfs = _dataset(dates)
    res = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-02-28",
        initial_capital=50000.0,
        monthly_total=0.0,
        index_frame=index,
    )
    assert res["initial_capital"] == 50000.0
    assert res["monthly_total"] == 0.0
    assert res["monthly_core"] == 0.0
    assert res["cashflows"] == [
        {"date": "2025-01-02", "kind": "initial", "amount": 50000.0}
    ]
    assert res["total_contributions"] == pytest.approx(50000.0)
    assert all(t["date"] == "2025-01-02" for t in res["trades"])
    assert res["twr"] == pytest.approx(res["daily"][-1]["equity"] / 50000.0 - 1.0)

    # monthly_total=None 时沿用 config.monthly_total
    res2 = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-02-28",
        initial_capital=0.0,
        monthly_total=None,
        index_frame=index,
    )
    assert res2["monthly_total"] == 5000.0
    assert res2["total_contributions"] == pytest.approx(9500.0)


def test_backtest_fixed_branch_passes_monthly_zero_and_no_contribution_days(monkeypatch):
    dates = _bday_dates("2025-01-02", "2025-04-30")
    index, etfs = _dataset(dates)
    original_step = permanent.step_permanent_day
    captured = []

    def spy(config, state, day):
        captured.append(
            {"first": day.is_first_day, "contrib": day.is_contribution_day, "me": day.is_month_end}
        )
        return original_step(config, state, day)

    monkeypatch.setattr(permanent, "step_permanent_day", spy)
    fixed = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-04-30",
        initial_capital=100000.0,
        monthly_total=0.0,
        index_frame=index,
        branch="fixed",
    )
    assert len(captured) == len(dates)
    assert all(c["first"] is False for c in captured[1:])
    assert captured[0]["first"] is True
    assert sum(1 for c in captured if c["first"]) == 1
    assert all(c["contrib"] is False for c in captured)
    assert sum(1 for c in captured if c["me"]) == 4  # 1~4 月每月末
    assert fixed["monthly_total"] == 0.0 and fixed["monthly_core"] == 0.0
    assert fixed["cashflows"] == [
        {"date": "2025-01-02", "kind": "initial", "amount": 100000.0}
    ]
    assert fixed["total_contributions"] == pytest.approx(100000.0)
    # 固定本金：仅首日投入；后续月份没有贡献、也不主动用闲置现金买 ETF
    assert all(t["date"] == "2025-01-02" for t in fixed["trades"])
    assert fixed["ending_equity"] > 0.0

    # 主分支：贡献日 = 每月首个指数交易日（含首日），且首日仅一次
    captured.clear()
    main = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-04-30",
        initial_capital=0.0,
        monthly_total=5000.0,
        index_frame=index,
        branch="main",
    )
    contrib_days = [d for d, c in zip(dates, captured) if c["contrib"]]
    assert contrib_days == ["2025-01-02", "2025-02-03", "2025-03-03", "2025-04-01"]
    assert sum(1 for c in captured if c["first"]) == 1
    assert main["total_contributions"] == pytest.approx(4 * 4750.0)


def test_backtest_branches_main_and_fixed_are_separate_no_250_mixing():
    dates = _bday_dates("2025-01-02", "2025-03-31")
    index, etfs = _dataset(dates)
    report = permanent.run_backtest_branches(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-03-31",
        index_frame=index,
        main_initial_capital=0.0,
        main_monthly_total=5000.0,
        fixed_initial_capital=100000.0,
        benchmark_code="510300",
    )
    assert set(report["branches"]) == {"main", "fixed"}
    main = report["branches"]["main"]
    fixed = report["branches"]["fixed"]
    assert main["monthly_core"] == pytest.approx(4750.0)
    assert main["total_contributions"] == pytest.approx(14250.0)
    assert fixed["initial_capital"] == 100000.0
    assert fixed["monthly_total"] == 0.0 and fixed["monthly_core"] == 0.0
    assert fixed["total_contributions"] == pytest.approx(100000.0)
    assert [c["amount"] for c in fixed["cashflows"]] == [100000.0]
    # 250 主动仓绝不出现在任何分支现金流/权益中
    for branch in (main, fixed):
        assert all(c["amount"] != 250.0 and c["amount"] != 5000.0 for c in branch["cashflows"])
        assert branch["start_date"] == "2025-01-02" and branch["end_date"] == "2025-03-31"
        assert branch["trading_days"] == len(dates)
    assert main["ending_equity"] != pytest.approx(fixed["ending_equity"])
    json.dumps(report, allow_nan=False)


# --------------------------------------------------------------------------- yearly / stress years


def test_backtest_yearly_metrics_and_stress_years_2015_2016_2018_2022():
    dates = _monthly_dates(2015, 2022)
    index, etfs = _dataset(dates, drift=0.001)
    # 给指数日历补一条 2023-01 的记录（仅用于判定 2022-12 月末；不进入 ETF 数据/不参与回测）
    index = pd.concat(
        [index, _index_frame(["2023-01-03"])], ignore_index=True
    )
    res = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2015-01-01",
        end_date="2022-12-30",
        initial_capital=0.0,
        monthly_total=5000.0,
        index_frame=index,
    )
    yearly = res["yearly"]
    assert [y["year"] for y in yearly] == list(range(2015, 2023))
    assert res["stress_years_missing"] == []
    assert [y["year"] for y in res["stress_years"]] == [2015, 2016, 2018, 2022]
    for y in yearly:
        assert y["trading_days"] == 24
        assert y["month_end_checks"] == 12
        assert y["contributions"] == pytest.approx(12 * 4750.0)
        assert y["ending_equity"] == pytest.approx(
            [d for d in res["daily"] if d["date"].startswith(str(y["year"]))][-1]["equity"]
        )
    assert sum(y["contributions"] for y in yearly) == pytest.approx(res["total_contributions"])
    assert res["total_contributions"] == pytest.approx(8 * 12 * 4750.0)
    # 2015 期初权益=0；之后每年期初=上年末权益
    assert yearly[0]["opening_equity"] == 0.0
    for prev, cur in zip(yearly, yearly[1:]):
        assert cur["opening_equity"] == pytest.approx(prev["ending_equity"])
    assert yearly[-1]["ending_equity"] == pytest.approx(res["ending_equity"])
    # 年度 TWR = 该年每日收益连乘 - 1
    returns = {d["date"]: d["return"] for d in res["daily"]}
    for y in yearly:
        wealth = 1.0
        for d in res["daily"]:
            if d["date"].startswith(str(y["year"])) and d["return"] is not None:
                wealth *= 1.0 + d["return"]
        assert y["twr"] == pytest.approx(wealth - 1.0)
        assert y["twr_max_drawdown"] >= 0.0
        assert y["equity_max_drawdown"] >= 0.0
        assert isinstance(y["rebalance_triggered_dates"], list)
        assert y["outside_band_month_ends"] <= y["month_end_checks"]
        assert sum(y["average_weights"].values()) == pytest.approx(1.0)
    # 压力年条目就是年度条目（含是否越界/触发月份字段）
    for s in res["stress_years"]:
        match = [y for y in yearly if y["year"] == s["year"]][0]
        assert s == match


def test_backtest_no_future_data_and_index_frame_optional():
    dates = _bday_dates("2025-01-02", "2025-03-31")
    index, etfs = _dataset(dates)
    base = permanent.run_permanent_backtest(
        _config(), etfs, start_date="2025-01-02", end_date="2025-03-31", index_frame=index
    )
    # 改动 2025-03-03 之后的所有价格（包含 03-03 之后）：截止 02-28 的结果必须完全一致
    mutated = {code: frame.copy() for code, frame in etfs.items()}
    for frame in mutated.values():
        mask = frame["date"] > pd.Timestamp("2025-02-28")
        frame.loc[mask, ["open", "close", "prev_close", "high", "low"]] *= 5.0
    early = permanent.run_permanent_backtest(
        _config(),
        mutated,
        start_date="2025-01-02",
        end_date="2025-02-28",
        index_frame=index,
    )
    cutoff = "2025-02-28"
    n = len([d for d in dates if d <= cutoff])
    assert early["daily"] == base["daily"][:n]
    assert [t for t in base["trades"] if t["date"] <= cutoff] == early["trades"]
    assert [o for o in base["orders"] if o["exec_date"] <= cutoff] == early["orders"]
    assert [c for c in base["cashflows"] if c["date"] <= cutoff] == early["cashflows"]
    assert early["twr"] == pytest.approx(base["daily"][n - 1]["twr"])

    # index_frame=None：以 ETF 帧日期并集为日历
    no_index = permanent.run_permanent_backtest(
        _config(), etfs, start_date="2025-01-02", end_date="2025-02-28"
    )
    assert no_index["daily"] == early["daily"]
    assert no_index["ending_equity"] == pytest.approx(early["ending_equity"])


# --------------------------------------------------------------------------- benchmark


def _benchmark_dataset():
    dates = ["2025-01-02", "2025-01-31", "2025-02-03", "2025-02-28", "2025-03-03", "2025-03-31"]
    index, etfs = _dataset(dates, drift=0.0)
    opens = [1.0, 1.0, 1.1, 1.1, 1.21, 1.21]
    prevs = [1.0, 1.0, 1.0, 1.1, 1.1, 1.21]
    frame = etfs["510300"]
    frame["open"] = opens
    frame["close"] = opens
    frame["high"] = [o * 1.001 for o in opens]
    frame["low"] = [o * 0.999 for o in opens]
    frame["prev_close"] = prevs
    return index, etfs


def test_backtest_benchmark_510300_buy_and_hold_same_cashflows():
    index, etfs = _benchmark_dataset()
    main = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-03-31",
        initial_capital=0.0,
        monthly_total=5000.0,
        index_frame=index,
    )
    bench = main["benchmark"]
    assert bench is not None
    assert bench["code"] == "510300"
    assert "same" in bench["method"] or "same" in bench["method"].lower()
    assert bench["total_contributions"] == pytest.approx(14250.0)
    # 开盘入金口径：02-03 r=9975/(4750+4750)-1=5%；03-03 r=15722.5/(9975+4750)-1
    # 故 TWR = 1.05 * (15722.5/14725) - 1 ≈ 12.1129%（不是 1.05*1.10-1）
    assert bench["twr"] == pytest.approx(1.05 * (15722.5 / 14725.0) - 1.0)
    assert bench["ending_equity"] == pytest.approx(
        4750 * 1.21 + 4750 * (1.21 / 1.1) + 4750 * 1.0
    )
    assert bench["twr_max_drawdown"] == 0.0
    assert bench["equity_max_drawdown"] == 0.0
    assert [y["year"] for y in bench["yearly"]] == [2025]

    fixed = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-03-31",
        initial_capital=100000.0,
        monthly_total=0.0,
        index_frame=index,
        branch="fixed",
    )
    fbench = fixed["benchmark"]
    assert fbench["total_contributions"] == pytest.approx(100000.0)
    assert fbench["twr"] == pytest.approx(0.21)
    assert fbench["ending_equity"] == pytest.approx(121000.0)
    assert fbench["twr_max_drawdown"] == 0.0

    # 显式关闭或数据集不含基准 -> benchmark None
    off = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-03-31",
        index_frame=index,
        benchmark_code=None,
    )
    assert off["benchmark"] is None


# --------------------------------------------------------------------------- cash yield labels


def test_backtest_cash_yield_labels(tmp_path):
    dates = _bday_dates("2025-01-02", "2025-02-28")
    index, etfs = _dataset(dates)
    config = _config()

    # 1) 无文件 -> fallback 1.5%
    res_fb = permanent.run_permanent_backtest(
        config, etfs, start_date="2025-01-02", end_date="2025-02-28", index_frame=index
    )
    assert res_fb["cash_yield_source"] == "fallback"
    assert res_fb["cash_yield_missing_dates"] == []

    # 2) 完整文件（3%）-> file，利息应高于 fallback
    path = tmp_path / "cy.csv"
    path.write_text(
        "date,annual_yield\n" + "\n".join(f"{d},0.03" for d in dates) + "\n", encoding="utf-8"
    )
    cy = fund_data.load_cash_yield(path, fallback_annual_yield=0.015)
    res_file = permanent.run_permanent_backtest(
        config, etfs, start_date="2025-01-02", end_date="2025-02-28",
        index_frame=index, cash_yield=cy,
    )
    assert res_file["cash_yield_source"] == "file"
    assert res_file["cash_yield_missing_dates"] == []
    assert res_file["total_cash_yield"] > res_fb["total_cash_yield"] > 0.0
    assert res_file["daily"][0]["cash_yield"] == 0.0
    # 用事件公式复算第二日现金利息 = 前日现金 * ((1.03)^(Δdays/365)-1)
    d0, d1 = res_file["daily"][0], res_file["daily"][1]
    delta = (pd.Timestamp(d1["date"]) - pd.Timestamp(d0["date"])).days
    assert d1["cash_yield"] == pytest.approx(
        d0["cash"] * ((1.03) ** (delta / 365.0) - 1.0)
    )

    # 3) 稀疏文件缺一天 -> 整体回退 fallback，且 missing_dates 点名
    sparse = tmp_path / "sparse.csv"
    sparse.write_text(
        "date,annual_yield\n"
        + "\n".join(f"{d},0.03" for d in dates if d != dates[4])
        + "\n",
        encoding="utf-8",
    )
    cy_sparse = fund_data.load_cash_yield(sparse, fallback_annual_yield=0.015)
    res_sparse = permanent.run_permanent_backtest(
        config, etfs, start_date="2025-01-02", end_date="2025-02-28",
        index_frame=index, cash_yield=cy_sparse,
    )
    assert res_sparse["cash_yield_source"] == "fallback"
    assert res_sparse["cash_yield_missing_dates"] == [dates[4]]
    assert res_sparse["daily"] == res_fb["daily"]

    # 4) 推荐签名里的 cash_ytd_yields（年份→年化，或日期→年化）作为提供序列
    provided = permanent.run_permanent_backtest(
        config, etfs, start_date="2025-01-02", end_date="2025-02-28",
        index_frame=index, cash_ytd_yields={2025: 0.03},
    )
    assert provided["cash_yield_source"] == "provided"
    assert provided["daily"] == res_file["daily"]
    partial = permanent.run_permanent_backtest(
        config, etfs, start_date="2025-01-02", end_date="2025-02-28",
        index_frame=index, cash_ytd_yields={d: 0.03 for d in dates if d != dates[2]},
    )
    assert partial["cash_yield_source"] == "fallback"
    assert partial["cash_yield_missing_dates"] == [dates[2]]
    assert partial["daily"] == res_fb["daily"]


# --------------------------------------------------------------------------- zero capital / validation


def test_backtest_zero_capital_branch_all_days_skipped():
    dates = _bday_dates("2025-01-02", "2025-01-31")
    index, etfs = _dataset(dates)
    res = permanent.run_permanent_backtest(
        _config(),
        etfs,
        start_date="2025-01-02",
        end_date="2025-01-31",
        initial_capital=0.0,
        monthly_total=0.0,
        index_frame=index,
    )
    assert res["cashflows"] == [] and res["trades"] == [] and res["orders"] == []
    assert res["total_contributions"] == 0.0
    assert all(d["equity"] == 0.0 for d in res["daily"])
    assert res["twr"] == 0.0
    assert res["annualized_twr"] is None
    assert res["observations"] == 0
    assert res["ending_equity"] == 0.0
    assert res["twr_max_drawdown"] == 0.0 and res["equity_max_drawdown"] == 0.0
    assert res["benchmark"] is not None
    assert res["benchmark"]["twr"] == 0.0
    assert res["benchmark"]["ending_equity"] == 0.0


def test_backtest_validation_errors(tmp_path):
    dates = _bday_dates("2025-01-02", "2025-01-31")
    index, etfs = _dataset(dates)
    cfg = _config()

    with pytest.raises(ValueError, match="早于|晚于|start|end"):
        permanent.run_permanent_backtest(
            cfg, etfs, start_date="2025-02-01", end_date="2025-01-31", index_frame=index
        )
    with pytest.raises(ValueError):
        permanent.run_permanent_backtest(
            cfg, etfs, start_date="2024-01-01", end_date="2025-01-31", index_frame=index
        )
    with pytest.raises(ValueError):
        permanent.run_permanent_backtest(
            cfg, etfs, start_date="2025-01-02", end_date="2025-02-28", index_frame=index
        )
    with pytest.raises(ValueError, match="ETF|510880"):
        bad = {k: v for k, v in etfs.items() if k != "518880"}
        permanent.run_permanent_backtest(cfg, bad, start_date="2025-01-02", end_date="2025-01-31", index_frame=index)
    missing = {k: v.copy() for k, v in etfs.items()}
    missing["511010"] = missing["511010"].loc[missing["511010"]["date"] != pd.Timestamp("2025-01-15")].reset_index(drop=True)
    with pytest.raises(ValueError, match="511010"):
        permanent.run_permanent_backtest(cfg, missing, start_date="2025-01-02", end_date="2025-01-31", index_frame=index)
    nan = {k: v.copy() for k, v in etfs.items()}
    nan["510880"].loc[2, "close"] = float("nan")
    with pytest.raises(ValueError, match="close"):
        permanent.run_permanent_backtest(cfg, nan, start_date="2025-01-02", end_date="2025-01-31", index_frame=index)
    with pytest.raises(ValueError):
        permanent.run_permanent_backtest(cfg, etfs, start_date="2025-01-02", end_date="2025-01-31", initial_capital=-1.0, index_frame=index)
    with pytest.raises(ValueError):
        permanent.run_permanent_backtest(cfg, etfs, start_date="2025-01-02", end_date="2025-01-31", monthly_total=-1.0, index_frame=index)
    dup_index = pd.concat([index, index.iloc[[0]]], ignore_index=True)
    with pytest.raises(ValueError, match="重复"):
        permanent.run_permanent_backtest(cfg, etfs, start_date="2025-01-02", end_date="2025-01-31", index_frame=dup_index)


# --------------------------------------------------------------------------- high-level / CLI


def test_run_backtest_high_level_outputs_json_markdown_and_metadata(tmp_path):
    dates = _bday_dates("2025-01-02", "2025-06-30")
    index, etfs = _dataset(dates)
    calls = []
    index_fetcher, etf_fetcher = _fetchers(index, etfs, calls)
    json_out = tmp_path / "out" / "backtest.json"
    md_out = tmp_path / "out" / "backtest.md"
    report = permanent.run_backtest(
        portfolio="BT1",
        start_date="20250102",
        end_date="20250630",
        initial_capital=0.0,
        monthly_total=5000.0,
        config_path=None,
        source="auto",
        refresh=False,
        cache_dir=tmp_path / "cache_root",
        cash_yield_path=tmp_path / "cash_yield_missing.csv",
        json_out=json_out,
        markdown_out=md_out,
        index_fetcher=index_fetcher,
        etf_fetcher=etf_fetcher,
        today="2026-12-21",
    )
    assert report["schema"] == permanent.BACKTEST_SCHEMA
    assert report["generated_at"] == "2026-12-21"
    assert report["portfolio"] == "BT1"
    req = report["requested"]
    assert req["start_date"] == "2025-01-02" and req["end_date"] == "2025-06-30"
    assert req["initial_capital"] == 0.0 and req["monthly_total"] == 5000.0
    assert req["source"] == "auto" and req["refresh"] is False
    strat = report["strategy"]
    assert strat["core_share"] == 0.95
    assert strat["monthly_core"] == pytest.approx(4750.0)
    assert strat["monthly_active"] == pytest.approx(250.0)
    assert strat["total_monthly"] == pytest.approx(5000.0)

    # 数据取数顺序/端点：指数先取；ETF 端点归一化到指数交易日
    assert calls[0][0] == "index" and calls[0][1] == "sh000001"
    # 指数请求含起点前 30 自然日回看 + 终点所在自然月末+20 天（月末判定地平线）
    assert calls[0][2] == "2024-12-03" and calls[0][3] == "2025-07-20"
    etf_calls = [c for c in calls if c[0] == "etf"]
    assert [c[1] for c in etf_calls] == list(permanent.ETF_CODES)
    for c in etf_calls:
        assert c[2] == "2025-01-02" and c[3] == "2025-06-30"
    data = report["data"]
    assert data["index_code"] == "sh000001"
    assert data["start_date"] == "2025-01-02" and data["end_date"] == "2025-06-30"
    assert data["trading_days"] == len(dates)
    assert data["index_rows"] == len(dates)
    assert data["index_fetch_start"] == "2024-12-03"
    assert data["index_fetch_end"] == "2025-07-20"
    for code in permanent.ETF_CODES:
        assert data["etf"][code]["rows"] == len(dates)
        assert data["etf"][code]["first_date"] == "2025-01-02"
        assert data["etf"][code]["last_date"] == "2025-06-30"
        assert data["etf"][code]["snapshot_dates"] == ["2026-12-21"]
    cy = report["cash_yield"]
    assert cy["source"] == "fallback" and cy["fallback_annual_yield"] == 0.015
    assert "fallback" in cy["note"]

    branches = report["branches"]
    main, fixed = branches["main"], branches["fixed"]
    assert main["total_contributions"] == pytest.approx(6 * 4750.0)
    assert fixed["total_contributions"] == pytest.approx(100000.0)
    assert fixed["monthly_total"] == 0.0 and fixed["monthly_core"] == 0.0
    assert main["benchmark"]["code"] == "510300"
    assert fixed["benchmark"]["code"] == "510300"
    assert report["benchmark"]["code"] == "510300"

    # 文件输出
    assert json_out.is_file() and md_out.is_file()
    assert report["outputs"]["json"] == str(json_out)
    assert report["outputs"]["markdown"] == str(md_out)
    on_disk = json.loads(json_out.read_text(encoding="utf-8"))
    json.dumps(on_disk, allow_nan=False)
    assert on_disk["schema"] == permanent.BACKTEST_SCHEMA
    assert on_disk["branches"]["main"]["ending_equity"] == pytest.approx(main["ending_equity"])
    assert on_disk["branches"]["fixed"]["total_contributions"] == pytest.approx(100000.0)
    assert on_disk["generated_at"] == "2026-12-21"
    md = md_out.read_text(encoding="utf-8")
    for needle in ("永久组合核心回测", "TWR", "510300", "固定本金", "现金收益", "fallback", "2025", "数据", "限制"):
        assert needle in md, needle
    # 不写真实账本 / 真实 data
    assert not (tmp_path / "cache_root").exists()
    assert not (permanent.PROJECT_ROOT / "data" / "portfolio" / "permanent" / "BT1").exists()


def test_run_backtest_validation_does_not_write_outputs(tmp_path):
    dates = _bday_dates("2025-01-02", "2025-01-31")
    index, etfs = _dataset(dates)
    bad = {k: v.copy() for k, v in etfs.items()}
    bad["510300"].loc[2, "close"] = float("nan")
    index_fetcher, etf_fetcher = _fetchers(index, bad)
    json_out = tmp_path / "out.json"
    md_out = tmp_path / "out.md"
    with pytest.raises(ValueError, match="close"):
        permanent.run_backtest(
            start_date="2025-01-02", end_date="2025-01-31",
            cash_yield_path=tmp_path / "none.csv",
            json_out=json_out, markdown_out=md_out,
            index_fetcher=index_fetcher, etf_fetcher=etf_fetcher,
        )
    assert not json_out.exists() and not md_out.exists()
    with pytest.raises(ValueError):
        permanent.run_backtest(
            start_date="2025-02-01", end_date="2025-01-31",
            index_fetcher=index_fetcher, etf_fetcher=etf_fetcher,
        )


def test_backtest_cli_with_strict_cache_and_outputs(tmp_path, monkeypatch, capsys):
    dates = _bday_dates("2025-01-02", "2025-06-30")
    cache = _write_cache(tmp_path / "cache", dates)
    root = tmp_path / "perm"
    json_out = tmp_path / "report.json"
    md_out = tmp_path / "report.md"

    def _boom(*args, **kwargs):
        raise AssertionError("strict cache backtest must not touch network")

    monkeypatch.setattr(fund_data, "_load_baostock", _boom)
    monkeypatch.setattr(sources, "_load_baostock", _boom)
    monkeypatch.setattr(sources, "_load_akshare", _boom)

    rc = permanent.run(
        [
            "backtest",
            "--portfolio", "BT",
            "--start", "20250102",
            "--end", "20250630",
            "--source", "cache",
            "--cache-dir", str(cache),
            "--cash-yield-path", str(tmp_path / "none.csv"),
            "--json-out", str(json_out),
            "--markdown-out", str(md_out),
            "--portfolio-root", str(root),
            "--today", "2026-12-21",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "回测完成" in out and "BT" in out
    assert "TWR" in out and "510300" in out
    assert json_out.is_file() and md_out.is_file()
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["schema"] == permanent.BACKTEST_SCHEMA
    assert data["branches"]["main"]["total_contributions"] == pytest.approx(6 * 4750.0)
    assert data["branches"]["fixed"]["initial_capital"] == 100000.0
    assert data["data"]["source"] == "cache" and data["data"]["refresh"] is False
    assert data["cash_yield"]["source"] == "fallback"
    json.dumps(data, allow_nan=False)
    # 回测不写账本目录
    assert not root.exists()

    # 缓存缺一只 -> 返回 2、stderr 有错误、不写新输出
    (cache / "etf_bs" / "sh510880.csv").unlink()
    json2 = tmp_path / "report2.json"
    rc2 = permanent.run(
        [
            "backtest",
            "--portfolio", "BT",
            "--start", "20250102",
            "--end", "20250630",
            "--source", "cache",
            "--cache-dir", str(cache),
            "--cash-yield-path", str(tmp_path / "none.csv"),
            "--json-out", str(json2),
            "--portfolio-root", str(root),
        ]
    )
    assert rc2 == 2
    captured = capsys.readouterr()
    assert "错误：" in captured.err
    assert not json2.exists()


# --------------------------------------------------------------------------- 边界 / 日历缺口 / 月末（fix round 1）


def _holiday_dates(start="2024-02-01", end="2025-02-28"):
    """真实形状 A 股日历：工作日 + 2025 春节缺口（01-28~02-04 无交易日）。"""
    return [
        d.strftime("%Y-%m-%d")
        for d in pd.bdate_range(start, end)
        if not (pd.Timestamp("2025-01-28") <= d <= pd.Timestamp("2025-02-04"))
    ]


def test_backtest_index_hole_where_etf_has_row_hard_fails():
    dates = _bday_dates("2025-01-02", "2025-01-31")
    index, etfs = _dataset(dates)
    index = index.loc[index["date"] != pd.Timestamp("2025-01-15")].reset_index(drop=True)
    with pytest.raises(ValueError, match="2025-01-15"):
        permanent.run_permanent_backtest(
            _config(),
            etfs,
            start_date="2025-01-02",
            end_date="2025-01-31",
            index_frame=index,
        )


def test_backtest_start_boundary_requires_lookback_or_trading_day():
    # 1) 请求起点 2025-01-02 不是数据中的指数日（数据从 2025-01-06 开始）-> 拒绝
    dates = [d for d in _bday_dates("2025-01-02", "2025-01-31") if d >= "2025-01-06"]
    index, etfs = _dataset(dates)
    with pytest.raises(ValueError, match="回看|头部缺失|起点"):
        permanent.run_permanent_backtest(
            _config(), etfs, start_date="2025-01-02", end_date="2025-01-31", index_frame=index
        )

    # 2) 长假非交易日起点：回看日历覆盖 -> 接受，首处理日=节后首个指数日 2025-02-05
    hdates = _holiday_dates()
    hindex, hetfs = _dataset(hdates)
    res = permanent.run_permanent_backtest(
        _config(), hetfs, start_date="2025-01-28", end_date="2025-02-28", index_frame=hindex
    )
    assert res["requested_start_date"] == "2025-01-28"
    assert res["start_date"] == "2025-02-05"
    assert res["end_date"] == "2025-02-28"
    assert res["cashflows"][0] == {"date": "2025-02-05", "kind": "contribution", "amount": 4750.0}
    assert res["total_contributions"] == pytest.approx(4750.0)  # 仅 2 月首日一次贡献


def test_backtest_end_must_be_actual_covered_index_trading_day():
    dates = _bday_dates("2025-01-02", "2025-01-31")
    index, etfs = _dataset(dates)
    # 超出数据仅 3 天（2025-02-03 周一）-> 不再静默缩短，必须报错
    with pytest.raises(ValueError, match="尚未覆盖到回测终点|覆盖"):
        permanent.run_permanent_backtest(
            _config(), etfs, start_date="2025-01-02", end_date="2025-02-03", index_frame=index
        )
    # 数据区间内但非指数交易日（2025-01-18 周六）-> 报错
    with pytest.raises(ValueError, match="不是指数交易日"):
        permanent.run_permanent_backtest(
            _config(), etfs, start_date="2025-01-02", end_date="2025-01-18", index_frame=index
        )
    # 正常交易日仍通过
    ok = permanent.run_permanent_backtest(
        _config(), etfs, start_date="2025-01-02", end_date="2025-01-31", index_frame=index
    )
    assert ok["end_date"] == "2025-01-31"


def test_backtest_full_index_frame_derives_holiday_month_end_and_triggers():
    # 纯回测传入完整指数日历（含节后 02-05..）：2025-01-27 虽非自然月末，但下一指数日
    # 在 2 月 -> 正确判为 1 月末；band 33–34% 使每月末都越界，第 12 个越界月末
    # （2025-01-27）触发完整再平衡（end=01-27，pending 尚未执行）。
    dates = _holiday_dates()
    index, etfs = _dataset(dates)
    cfg = dataclasses.replace(_config(), band_low=0.33, band_high=0.34)
    res = permanent.run_permanent_backtest(
        cfg,
        etfs,
        start_date="2024-02-01",
        end_date="2025-01-27",
        initial_capital=0.0,
        monthly_total=5000.0,
        index_frame=index,
    )
    assert res["end_date"] == "2025-01-27"
    yearly = {y["year"]: y for y in res["yearly"]}
    assert yearly[2024]["month_end_checks"] == 11  # 2024-02 .. 2024-12
    assert yearly[2025]["month_end_checks"] == 1  # 2025-01-27（长假前最后交易日）
    assert yearly[2025]["outside_band_month_ends"] == 1
    assert yearly[2025]["rebalance_triggered_dates"] == ["2025-01-27"]
    assert res["rebalance_triggered_dates"] == ["2025-01-27"]
    assert res["rebalance_count"] == 1
    assert res["total_contributions"] == pytest.approx(12 * 4750.0)
    assert res["orders"] == []  # 01-27 收盘触发 -> 次日 02-05 才执行；end=01-27 含不到


def _hole_dataset(all_dates, index_dates):
    index = _index_frame(index_dates)
    etfs = {code: _etf_frame(all_dates, base=base) for code, base in BASES.items()}
    return index, etfs


def test_backtest_start_hole_small_with_valid_lookback_hard_fails(tmp_path):
    """回看有效（12 月指数行在），指数缺 01-02/01-03 而 ETF 有行：纯回测与
    高级 run_backtest 都必须硬失败点名 2025-01-02（不得静默从 01-06 开始）。"""
    all_dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-12-02", "2025-01-31")]
    index_dates = [d for d in all_dates if d not in ("2025-01-02", "2025-01-03")]
    index, etfs = _hole_dataset(all_dates, index_dates)
    with pytest.raises(ValueError, match="2025-01-02"):
        permanent.run_permanent_backtest(
            _config(), etfs, start_date="2025-01-02", end_date="2025-01-31", index_frame=index
        )

    calls = []
    index_fetcher, etf_fetcher = _fetchers(index, etfs, calls)
    with pytest.raises(ValueError, match="2025-01-02"):
        permanent.run_backtest(
            start_date="2025-01-02",
            end_date="2025-01-31",
            source="auto",
            cache_dir=tmp_path / "nocache",
            cash_yield_path=tmp_path / "none.csv",
            index_fetcher=index_fetcher,
            etf_fetcher=etf_fetcher,
        )
    etf_calls = [c for c in calls if c[0] == "etf"]
    # 该合成日历里 2025-01-01 也是指数交易日；上界 01-31 缺 01-02/01-03
    assert etf_calls and all(c[2] == "2025-01-01" for c in etf_calls)


def test_backtest_start_hole_all_january_missing_hard_fails(tmp_path):
    all_dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-12-02", "2025-02-28")]
    index_dates = [d for d in all_dates if not ("2025-01-01" <= d <= "2025-01-31")]
    index, etfs = _hole_dataset(all_dates, index_dates)
    with pytest.raises(ValueError, match="2025-01-02"):
        permanent.run_permanent_backtest(
            _config(), etfs, start_date="2025-01-02", end_date="2025-02-28", index_frame=index
        )
    calls = []
    index_fetcher, etf_fetcher = _fetchers(index, etfs, calls)
    with pytest.raises(ValueError, match="2025-01-02"):
        permanent.run_backtest(
            start_date="2025-01-02",
            end_date="2025-02-28",
            source="auto",
            cache_dir=tmp_path / "nocache",
            cash_yield_path=tmp_path / "none.csv",
            index_fetcher=index_fetcher,
            etf_fetcher=etf_fetcher,
        )
    etf_calls = [c for c in calls if c[0] == "etf"]
    assert etf_calls and all(c[2] == "2024-12-31" for c in etf_calls)
