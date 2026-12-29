"""Task 6 离线测试：Stage 4 report（`write_stock_outputs` / `write_etf_outputs`）。

全部使用 ``tmp_path`` 下的合成 CSV（股票 / ETF 缓存）与合成 / 真实小结果，不读取真实
``stock data/``、``data/``，不联网。覆盖：
- 股票输出文件集合、严格 JSON（等于 ``result.summary``）、CSV 列顺序 / ISO 日期 / 取值、
  中文 ``report.md`` 内容与局限；
- 空表 / 空 yearly 的稳定表头；非有限事件告警；期末持仓；
- 拒绝覆盖非空目录、序列化失败不落盘、写入中途失败清理、确定性；
- ETF 输出文件集合、``summary.json`` 信封（requested / effective / results / metadata）、
  ``etf_comparison.csv``、逐代码 daily / trades、持有期（未扣卖出费用）与净卖出口径不混用。
"""

from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

import pandas as pd
import pytest

import bubble.stage4.report as report_module
from bubble.stage4.etf import EtfResult, run_etf_buy_hold
from bubble.stage4.report import write_etf_outputs, write_stock_outputs
from bubble.stage4.schema import load_stage_dict
from bubble.stage4.simulator import (
    CANDIDATE_COLUMNS,
    DAILY_COLUMNS,
    POSITION_COLUMNS,
    TRADE_COLUMNS,
    SimulationResult,
    run_stock_simulation,
)

# 6 个交易日，跨 2023 / 2024 两个自然年（2023-12-28 周四 ~ 2024-01-05 周五）。
DATES = ["2023-12-28", "2023-12-29", "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]

STOCK_FILES = (
    "summary.json",
    "daily_equity.csv",
    "trades.csv",
    "candidates.csv",
    "positions.csv",
    "yearly.csv",
    "report.md",
)
YEARLY_COLUMNS = [
    "year",
    "start_date",
    "end_date",
    "start_equity",
    "end_equity",
    "return",
    "max_drawdown",
    "trading_days",
]
ETF_COMPARISON_COLUMNS = [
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
    "total_return",
    "annualized_return",
    "max_drawdown",
    "max_drawdown_peak_date",
    "max_drawdown_trough_date",
    "annualized_volatility",
    "calmar",
    "trading_days",
    "calendar_days",
    "sell_date",
    "sell_price",
    "sell_shares",
    "sell_amount",
    "sell_cost",
    "final_equity_after_sell",
    "net_total_return",
    "net_annualized_return",
]

COUNT_KEYS = (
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
)
NONFINITE_RULE_KEYS = (
    "open_condition[0]",
    "buy_condition[0]",
    "close_condition.price",
    "take_profit.price",
    "stop_loss[0]",
)


# ---------------------------------------------------------------------------
# 合成数据 / 结果
# ---------------------------------------------------------------------------


def _write_stock(
    data_dir: Path,
    code: str,
    closes: Sequence[float],
    *,
    dates: Sequence[str] | None = None,
) -> None:
    """写一只股票的 GB18030 本地 CSV（无除权：prev_close = 上一日 close）。"""
    day_list = list(DATES[: len(closes)] if dates is None else dates)
    assert len(day_list) == len(closes)
    data_dir.mkdir(parents=True, exist_ok=True)
    rows: list[list[Any]] = []
    for i, close in enumerate(closes):
        close = float(close)
        prev = close if i == 0 else float(closes[i - 1])
        volume = 1_000_000.0
        rows.append(
            [
                code,
                "测试股份",
                day_list[i],
                close,
                close,
                close,
                close,
                prev,
                volume,
                close * volume,
            ]
        )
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
    with open(data_dir / f"{code}.csv", "w", encoding="gb18030", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def _stage(**overrides: Any) -> Any:
    data: dict[str, Any] = {
        "schema_version": 1,
        "stage_id": "report_demo",
        "name": "报告演示策略",
        "open_condition": ["1 == 1"],
        "buy_condition": ["close > 0"],
        "stop_loss": ["close < entry_price * 0.97"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.5"},
        "take_profit": {"direction": "up", "price": "entry_price * 2.0"},
    }
    data.update(overrides)
    return load_stage_dict(data)


def _stock_result(tmp_path: Path) -> SimulationResult:
    """6 日 / 2 只股票：A 第 4 日止损卖出、第 5 日回买；B 一路持有到期末。

    预期：trades 3 买 1 卖，candidates 3，yearly 2 行（2023、2024），期末 2 个持仓。
    """
    data_dir = tmp_path / "stock data"
    _write_stock(data_dir, "sh600000", [10.0, 10.2, 10.4, 9.6, 10.1, 10.0])
    _write_stock(data_dir, "sz000001", [5.0, 5.1, 5.2, 5.3, 5.4, 5.5])
    return run_stock_simulation(
        _stage(),
        start=DATES[0],
        end=DATES[-1],
        initial_capital=100_000.0,
        data_dir=data_dir,
        index_path=tmp_path / "unused-index.csv",
        breadth_path=tmp_path / "unused-breadth.csv",
    )


def _nonfinite_result(tmp_path: Path) -> SimulationResult:
    """open_condition 恒为算术非有限：每只股票每个交易日 1 次事件，无候选 / 无交易。"""
    data_dir = tmp_path / "stock data"
    _write_stock(data_dir, "sh600000", [10.0, 10.2, 10.4, 9.6, 10.1, 10.0])
    _write_stock(data_dir, "sz000001", [5.0, 5.1, 5.2, 5.3, 5.4, 5.5])
    stage = load_stage_dict(
        {
            "schema_version": 1,
            "stage_id": "nonfinite_demo",
            "name": "非有限事件演示",
            "open_condition": ["1 / (close - close) > 0"],
            "buy_condition": ["close > 0"],
            "stop_loss": ["close < entry_price * 0.97"],
            "close_condition": {"direction": "down", "price": "entry_price * 0.5"},
            "take_profit": {"direction": "up", "price": "entry_price * 2.0"},
        }
    )
    return run_stock_simulation(
        stage,
        start=DATES[0],
        end=DATES[-1],
        initial_capital=100_000.0,
        data_dir=data_dir,
    )


def _empty_stock_result() -> SimulationResult:
    """人工最小结果：无 yearly / 无交易 / 无候选 / 无持仓，验证空表稳定表头与报告空态。"""
    summary: dict[str, Any] = {
        "stage_id": "empty_demo",
        "stage_name": "空结果演示",
        "start_date": "2024-01-02",
        "end_date": "2024-01-02",
        "initial_capital": 100_000.0,
        "metrics": {
            "initial_capital": 100_000.0,
            "final_equity": 100_000.0,
            "total_return": 0.0,
            "annualized_return": 0.0,
            "max_drawdown": 0.0,
            "max_drawdown_peak_date": None,
            "max_drawdown_trough_date": None,
            "annualized_volatility": None,
            "calmar": None,
            "trading_days": 1,
            "calendar_days": 1,
            "start_date": "2024-01-02",
            "end_date": "2024-01-02",
        },
        "yearly": [],
        "trade_stats": {
            "round_trips": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": None,
            "total_profit": 0.0,
            "avg_profit": 0.0,
            "avg_return": 0.0,
            "profit_factor": None,
        },
        "counts": {key: 0 for key in COUNT_KEYS},
        "data_summary": {
            "stocks_in_universe": 1,
            "stocks_simulated": 1,
            "stocks_skipped_empty": 0,
            "stocks_skipped_no_data_in_range": 0,
            "trading_days": 1,
            "start_date": "2024-01-02",
            "end_date": "2024-01-02",
            "require_index": False,
            "require_breadth": False,
            "qfq_note": "前复权说明",
            "kline_score_note": "K 线分仅排序、未验证说明",
            "breadth_note": None,
            "constraints_note": "成交约束说明",
            "end_positions_count": 0,
            "end_positions_without_recent_bar": [],
        },
        "warnings": [],
        "strict_nonfinite": False,
        "nonfinite_examples": [],
        "nonfinite_by_rule": {key: 0 for key in NONFINITE_RULE_KEYS},
    }
    daily = pd.DataFrame(
        {
            "date": pd.to_datetime(["2024-01-02"]),
            "cash": [100_000.0],
            "market_value": [0.0],
            "equity": [100_000.0],
            "positions_count": [0],
        },
        columns=DAILY_COLUMNS,
    )
    empty_trades = pd.DataFrame(
        {column: pd.Series(dtype="datetime64[ns]" if column == "date" else "float64") for column in TRADE_COLUMNS}
    )[TRADE_COLUMNS]
    empty_candidates = pd.DataFrame(
        {column: pd.Series(dtype="datetime64[ns]" if column == "date" else "float64") for column in CANDIDATE_COLUMNS}
    )[CANDIDATE_COLUMNS]
    empty_positions = pd.DataFrame(
        {column: pd.Series(dtype="datetime64[ns]" if column == "entry_date" else "float64") for column in POSITION_COLUMNS}
    )[POSITION_COLUMNS]
    return SimulationResult(
        summary=summary,
        daily=daily,
        trades=empty_trades,
        candidates=empty_candidates,
        positions=empty_positions,
    )


def _write_etf_cache(cache_dir: Path, code: str, dates: Sequence[str], closes: Sequence[float]) -> Path:
    """写合成 ETF 缓存（date, open/high/low/close, prev_close, volume, amount）。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{code}.csv"
    frame = pd.DataFrame(
        {
            "date": list(dates),
            "open": list(closes),
            "high": list(closes),
            "low": list(closes),
            "close": list(closes),
            "prev_close": [closes[0], *closes[:-1]],
            "volume": [1_000_000.0] * len(closes),
            "amount": [1_000_000.0 * float(value) for value in closes],
        }
    )
    frame.to_csv(path, index=False, encoding="utf-8")
    return path


ETF_DATES = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]


def _etf_results(tmp_path: Path) -> list[EtfResult]:
    cache_dir = tmp_path / "etf_cache"
    _write_etf_cache(cache_dir, "sh518880", ETF_DATES, [2.40, 2.50, 2.30, 2.60])
    _write_etf_cache(cache_dir, "sh510300", ETF_DATES, [1.90, 1.95, 2.00, 2.10])
    return run_etf_buy_hold(
        ["518880", "510300"],
        start=ETF_DATES[0],
        end=ETF_DATES[-1],
        initial_capital=100_000.0,
        cache_dir=cache_dir,
    )


# ---------------------------------------------------------------------------
# 读回辅助
# ---------------------------------------------------------------------------


def _read_json(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    assert "NaN" not in text and "Infinity" not in text, f"{path.name} 含非严格 JSON 常量"
    json.dumps(json.loads(text), allow_nan=False)
    return json.loads(text)


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with open(path, encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        return list(reader.fieldnames or []), rows


def _iso(value: Any) -> str:
    return pd.Timestamp(value).strftime("%Y-%m-%d")


def _assert_json_safe(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            assert isinstance(key, str)
            _assert_json_safe(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _assert_json_safe(item)
    elif value is None or isinstance(value, (bool, str, int)):
        return
    elif isinstance(value, float):
        assert math.isfinite(value), f"非有限：{value!r}"
    else:
        raise AssertionError(f"非 JSON 类型：{type(value).__name__}")


# ---------------------------------------------------------------------------
# 股票输出：文件集合 / summary.json / CSV
# ---------------------------------------------------------------------------


def test_stock_outputs_create_exact_files_and_return_out_dir(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    returned = write_stock_outputs(result, out)
    assert returned == out
    assert out.is_dir()
    assert sorted(p.name for p in out.iterdir()) == sorted(STOCK_FILES)
    # 无隐藏临时文件 / 备份残留
    assert not any(p.name.startswith(".") for p in out.iterdir())
    assert not any(p.name.startswith(".out") for p in tmp_path.iterdir())


def test_stock_summary_json_equals_result_summary_and_is_strict(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    text = (out / "summary.json").read_text(encoding="utf-8")
    assert text.endswith("\n")
    data = json.loads(text)
    assert data == result.summary
    assert "NaN" not in text and "Infinity" not in text
    json.dumps(data, ensure_ascii=False, allow_nan=False)
    _assert_json_safe(data)
    # 关键键来自 simulator（防止报告自行编造 summary）；非有限事件只在 counts 下。
    assert "nonfinite_events" not in data
    assert "nonfinite_events" in data["counts"]
    assert data["stage_id"] == "report_demo"
    assert data["counts"]["buys"] == 3
    assert data["counts"]["sells"] == 1
    assert data["counts"]["candidates_total"] == 3
    assert len(data["yearly"]) == 2
    assert [row["year"] for row in data["yearly"]] == [2023, 2024]


def test_stock_csv_headers_preserve_simulator_column_order(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    expected = {
        "daily_equity.csv": DAILY_COLUMNS,
        "trades.csv": TRADE_COLUMNS,
        "candidates.csv": CANDIDATE_COLUMNS,
        "positions.csv": POSITION_COLUMNS,
        "yearly.csv": YEARLY_COLUMNS,
    }
    for filename, columns in expected.items():
        header, _ = _read_csv_rows(out / filename)
        assert header == list(columns), filename


def test_stock_daily_equity_csv_matches_result_and_iso_dates(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    header, rows = _read_csv_rows(out / "daily_equity.csv")
    assert header == DAILY_COLUMNS
    daily = result.daily.reset_index(drop=True)
    assert len(rows) == len(daily) == 6
    assert [row["date"] for row in rows] == [_iso(v) for v in daily["date"]]
    for i, row in enumerate(rows):
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["date"])
        for column in ("cash", "market_value", "equity"):
            assert float(row[column]) == pytest.approx(float(daily.loc[i, column]), rel=0, abs=1e-9)
        assert int(row["positions_count"]) == int(daily.loc[i, "positions_count"])
    assert rows[0]["date"] == result.summary["start_date"]
    assert rows[-1]["date"] == result.summary["end_date"]
    assert float(rows[-1]["equity"]) == pytest.approx(result.summary["metrics"]["final_equity"], rel=0, abs=1e-9)


def test_stock_trades_csv_matches_result(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    header, rows = _read_csv_rows(out / "trades.csv")
    assert header == TRADE_COLUMNS
    trades = result.trades.reset_index(drop=True)
    assert len(rows) == len(trades) == 4
    for i, row in enumerate(rows):
        assert row["date"] == _iso(trades.loc[i, "date"])
        assert row["code"] == trades.loc[i, "code"]
        assert row["side"] == trades.loc[i, "side"]
        assert row["reason"] == trades.loc[i, "reason"]
        for column in ("price", "cost", "entry_price", "target_amount"):
            assert float(row[column]) == pytest.approx(float(trades.loc[i, column]), rel=0, abs=1e-9)
        for column in ("shares", "holding_days", "pattern_score", "rank"):
            assert int(row[column]) == int(trades.loc[i, column])
    sides = [row["side"] for row in rows]
    reasons = [row["reason"] for row in rows]
    assert sides.count("buy") == 3 and sides.count("sell") == 1
    assert "entry" in reasons and "stop_loss" in reasons
    # 买入/卖出费用均落为金额，卖出行为 A 第 4 日止损（9.6）。
    sell_row = rows[reasons.index("stop_loss")]
    assert sell_row["code"] == "sh600000"
    assert sell_row["date"] == "2024-01-03"
    assert float(sell_row["price"]) == pytest.approx(9.6)


def test_stock_candidates_csv_matches_result_and_has_reason_schema(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    header, rows = _read_csv_rows(out / "candidates.csv")
    assert header == CANDIDATE_COLUMNS
    candidates = result.candidates.reset_index(drop=True)
    assert len(rows) == len(candidates) == 3
    for i, row in enumerate(rows):
        assert row["date"] == _iso(candidates.loc[i, "date"])
        assert row["code"] == candidates.loc[i, "code"]
        assert row["reason"] == candidates.loc[i, "reason"]
        assert row["reason"] in {"selected", "not_selected_score", "unaffordable", "blocked_buy"}
        assert row["selected"] == ("True" if bool(candidates.loc[i, "selected"]) else "False")
        for column in ("bullish_engulfing", "harami", "harami_cross"):
            assert row[column] == ("True" if bool(candidates.loc[i, column]) else "False")
        for column in ("bonus_score", "rank"):
            assert int(row[column]) == int(candidates.loc[i, column])
        assert float(row["target_amount"]) == pytest.approx(float(candidates.loc[i, "target_amount"]), rel=0, abs=1e-9)


def test_stock_positions_csv_matches_result(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    header, rows = _read_csv_rows(out / "positions.csv")
    assert header == POSITION_COLUMNS
    positions = result.positions.reset_index(drop=True)
    assert len(rows) == len(positions) == 2
    assert [row["code"] for row in rows] == ["sh600000", "sz000001"]
    for i, row in enumerate(rows):
        assert row["entry_date"] == _iso(positions.loc[i, "entry_date"])
        for column in ("entry_price", "last_close", "market_value"):
            assert float(row[column]) == pytest.approx(float(positions.loc[i, column]), rel=0, abs=1e-9)
        for column in ("shares", "holding_days"):
            assert int(row[column]) == int(positions.loc[i, column])


def test_stock_yearly_csv_matches_summary_yearly(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    header, rows = _read_csv_rows(out / "yearly.csv")
    assert header == YEARLY_COLUMNS
    yearly = result.summary["yearly"]
    assert len(rows) == len(yearly) == 2
    for row, expected in zip(rows, yearly):
        assert int(row["year"]) == expected["year"]
        assert row["start_date"] == expected["start_date"]
        assert row["end_date"] == expected["end_date"]
        for column in ("start_equity", "end_equity", "return", "max_drawdown"):
            assert float(row[column]) == pytest.approx(float(expected[column]), rel=0, abs=1e-9)
        assert int(row["trading_days"]) == expected["trading_days"]
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["start_date"])


# ---------------------------------------------------------------------------
# 股票 report.md
# ---------------------------------------------------------------------------


def test_stock_report_md_has_metrics_counts_yearly_and_limitations(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    md = (out / "report.md").read_text(encoding="utf-8")
    summary = result.summary
    metrics = summary["metrics"]
    trade_stats = summary["trade_stats"]
    counts = summary["counts"]

    required = [
        "# Stage 4 选股回测报告",
        "全市场口径",
        "报告演示策略",
        "report_demo",
        "2023-12-28",
        "2024-01-05",
        "2023",
        "2024",
        "期末权益",
        "总收益",
        "年化收益",
        "最大回撤",
        "年化波动率",
        "Calmar",
        "完整往返",
        "平均每笔净收益率",
        "盈亏比",
        "候选总数",
        "买入",
        "卖出",
        "非有限",
        "期末持仓",
        "输出文件",
        "局限与未验证事项",
        "样本内",
        "前复权",
        "成本假设",
        "无 API",
        "实时",
        "K 线分",
        "K线分",
        "未验证",
        "排序",
        "盘口",
        "ETF 净卖出假设",
        "不构成收益承诺",
        "不构成投资建议",
        # Task 5 复核裁定：rank=综合分排名（先排名后 affordability；selected 不能由 rank<=k 推断）
        "综合分排名",
        "rank <= k",
        # 计数无聚合 blocked；期末权益取 metrics["final_equity"]
        "聚合 `blocked` 键",
        "无顶层 `final_equity`",
        # 非有限与阻断语义披露
        "非有限与阻断语义",
        "不消费退出路径",
        "任一有限真值即卖出",
        "已加载股票",
        "仅对实际被评估到的持有行",
        "不穿透",
        # 范围 / 旧路径 / UI / TuShare（设计 §14.1，Task 6 review I-2）
        "无 UI",
        "不接 TuShare",
        "旧 paper/pipeline 已迁移",
        "legacy",
        "permanent",
        "household",
        "risk_study",
    ]
    for token in required:
        assert token in md, f"report.md 缺少：{token!r}"

    # 关键数字直接来自 summary（2 位小数显示，无千分位），未编造。
    assert f"{metrics['final_equity']:.2f}" in md
    assert f"{metrics['total_return'] * 100:.2f}%" in md
    assert f"{metrics['annualized_return'] * 100:.2f}%" in md
    assert f"{metrics['max_drawdown'] * 100:.2f}%" in md
    assert f"{metrics['annualized_volatility'] * 100:.2f}%" in md
    assert f"{metrics['calmar']:.4f}" in md
    assert f"{trade_stats['total_profit']:.2f}" in md
    assert f"{trade_stats['win_rate'] * 100:.2f}%" in md
    assert f"{counts['candidates_total']}" in md
    assert f"{counts['buys']}" in md and f"{counts['sells']}" in md
    # counts 的所有键都列出
    for key in COUNT_KEYS:
        assert key in md, f"report.md 缺少计数字段：{key}"
    # 年度表两行 + 年度收益
    assert "年度表现" in md and "年内最大回撤" in md
    for row in summary["yearly"]:
        assert row["start_date"] in md and row["end_date"] in md
        assert f"{row['return'] * 100:.2f}%" in md
    # 数据摘要与说明文本来自 summary["data_summary"]
    data_summary = summary["data_summary"]
    assert data_summary["qfq_note"] in md
    assert data_summary["kline_score_note"] in md
    assert data_summary["constraints_note"] in md
    assert str(data_summary["stocks_simulated"]) in md
    # 期末持仓明细（2 只）
    assert "sh600000" in md and "sz000001" in md
    assert "期末无持仓（未强制平仓）" not in md
    # 输出文件清单
    for filename in STOCK_FILES:
        assert filename in md, f"report.md 缺少文件说明：{filename}"
    # 不出现 Python None / NaN 字样
    assert "None" not in md
    assert "NaN" not in md


def test_stock_report_md_empty_tables_and_yearly(tmp_path: Path) -> None:
    result = _empty_stock_result()
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "无年度数据" in md
    assert "期末无持仓（未强制平仓）" in md
    assert "不可用" in md
    assert "本次运行无额外警告" in md
    assert "None" not in md
    assert "NaN" not in md
    # 空表也保留稳定表头
    for filename, columns in (
        ("trades.csv", TRADE_COLUMNS),
        ("candidates.csv", CANDIDATE_COLUMNS),
        ("positions.csv", POSITION_COLUMNS),
        ("yearly.csv", YEARLY_COLUMNS),
    ):
        raw = (out / filename).read_text(encoding="utf-8")
        assert raw == ",".join(columns) + "\n", filename
    header, rows = _read_csv_rows(out / "daily_equity.csv")
    assert header == DAILY_COLUMNS and len(rows) == 1
    assert json.loads((out / "summary.json").read_text(encoding="utf-8")) == result.summary


def test_stock_report_md_shows_nonfinite_counts_warning_and_examples(tmp_path: Path) -> None:
    result = _nonfinite_result(tmp_path)
    summary = result.summary
    assert summary["counts"]["nonfinite_events"] == 12  # 2 只 × 6 日
    assert summary["counts"]["candidates_total"] == 0
    assert summary["warnings"]
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "非有限" in md
    assert "12" in md
    assert "open_condition[0]" in md
    for warning in summary["warnings"]:
        assert warning in md
    example = summary["nonfinite_examples"][0]
    assert example["code"] in md
    assert example["date"] in md
    assert example["field"] in md
    assert summary["nonfinite_by_rule"]["open_condition[0]"] == 12
    assert "期末无持仓（未强制平仓）" in md
    # summary 仍严格 JSON 且与 result.summary 全等
    assert _read_json(out / "summary.json") == summary


def test_stock_report_md_subset_scope_and_summary_unchanged(tmp_path: Path) -> None:
    """`--codes` 子集：report.md 明确“非全市场、仅代表该子集”；summary.json / CSV 不变。"""
    result = _stock_result(tmp_path)
    out = tmp_path / "out_subset"
    write_stock_outputs(result, out, codes=[" sh600000 ", "sz000001"])
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "# Stage 4 选股回测报告" in md
    assert "| 范围 | `--codes` 子集" in md
    assert "非全市场" in md and "仅代表该子集" in md
    assert "2 只指定" in md and "sh600000" in md and "sz000001" in md
    assert "| 范围 | 全市场口径" not in md
    # summary.json 仍严格等于 result.summary：不新增 subset / codes 字段；CSV 与全市场写出逐字节相同。
    payload = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert payload == result.summary
    assert set(payload) == set(result.summary)
    assert "subset" not in payload and "codes" not in payload
    out_full = tmp_path / "out_full"
    write_stock_outputs(result, out_full)
    for name in ("summary.json", "daily_equity.csv", "trades.csv", "candidates.csv", "positions.csv", "yearly.csv"):
        assert (out / name).read_bytes() == (out_full / name).read_bytes(), name
    assert (out / "report.md").read_bytes() != (out_full / "report.md").read_bytes()
    assert "| 范围 | 全市场口径" in (out_full / "report.md").read_text(encoding="utf-8")

    # codes 仅接受 None / 非空字符串序列；非法值在落盘前失败
    for index, bad_codes in enumerate(([], "sh600000", [""], [123], ["  "], ["sh600000", None])):
        bad_out = tmp_path / f"bad_scope_{index}"
        with pytest.raises((TypeError, ValueError)):
            write_stock_outputs(result, bad_out, codes=bad_codes)  # type: ignore[arg-type]
        assert not bad_out.exists()


# ---------------------------------------------------------------------------
# 股票输出：覆盖保护 / 失败清理 / 确定性
# ---------------------------------------------------------------------------


def test_stock_outputs_refuse_nonempty_dir_and_file_target(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out = tmp_path / "out"
    write_stock_outputs(result, out)
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    with pytest.raises(FileExistsError) as excinfo:
        write_stock_outputs(result, out)
    assert "非空" in str(excinfo.value) or "已存在" in str(excinfo.value)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before
    assert not any(p.name.startswith(".") for p in out.iterdir())

    # 目标路径是已存在文件 -> 拒绝，不破坏文件。
    target = tmp_path / "not_a_dir"
    target.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        write_stock_outputs(result, target)
    assert target.read_text(encoding="utf-8") == "keep"

    # 已存在的空目录允许写入（CLI 用其作为临时 staging）。
    empty = tmp_path / "empty_out"
    empty.mkdir()
    assert write_stock_outputs(result, empty) == empty
    assert sorted(p.name for p in empty.iterdir()) == sorted(STOCK_FILES)


def test_stock_outputs_serialize_before_creating_any_output(tmp_path: Path) -> None:
    # 非有限 summary：严格 JSON 序列化失败，不得创建输出目录或文件。
    result = _stock_result(tmp_path)
    result.summary["metrics"]["final_equity"] = float("nan")
    out = tmp_path / "bad_out"
    with pytest.raises(ValueError):
        write_stock_outputs(result, out)
    assert not out.exists()
    assert not any(p.name.startswith(".bad_out") for p in tmp_path.iterdir())

    # 已存在的空目录保持为空
    empty = tmp_path / "bad_empty"
    empty.mkdir()
    with pytest.raises(ValueError):
        write_stock_outputs(result, empty)
    assert list(empty.iterdir()) == []
    assert not any(p.name.startswith(".bad_empty") for p in tmp_path.iterdir())

    # 非 JSON 类型同样在落盘前失败
    result2 = _stock_result(tmp_path)
    result2.summary["warnings"] = [object()]
    out2 = tmp_path / "bad_obj"
    with pytest.raises(TypeError):
        write_stock_outputs(result2, out2)
    assert not out2.exists()


def test_stock_outputs_clean_up_partial_files_on_write_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _stock_result(tmp_path)
    original = report_module._atomic_write_text
    calls = {"n": 0}

    def flaky(path: Path, text: str) -> None:
        calls["n"] += 1
        if calls["n"] == 4:
            raise OSError("模拟磁盘写入失败")
        original(path, text)

    monkeypatch.setattr(report_module, "_atomic_write_text", flaky)
    out = tmp_path / "out"
    with pytest.raises(OSError, match="模拟磁盘写入失败"):
        write_stock_outputs(result, out)
    assert not out.exists()
    assert calls["n"] == 4
    assert sorted(p.name for p in tmp_path.iterdir()) == ["stock data"]

    # 预先存在的空目录：失败后仍为空，无半成品 / 临时文件。
    calls["n"] = 1
    empty = tmp_path / "empty_out"
    empty.mkdir()
    with pytest.raises(OSError):
        write_stock_outputs(result, empty)
    assert list(empty.iterdir()) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["empty_out", "stock data"]


def test_stock_outputs_are_deterministic(tmp_path: Path) -> None:
    result = _stock_result(tmp_path)
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    write_stock_outputs(result, out1)
    write_stock_outputs(result, out2)
    names1 = sorted(p.name for p in out1.iterdir())
    assert names1 == sorted(p.name for p in out2.iterdir())
    for name in names1:
        assert (out1 / name).read_bytes() == (out2 / name).read_bytes(), name


# ---------------------------------------------------------------------------
# ETF 输出
# ---------------------------------------------------------------------------


def _write_etf(tmp_path: Path) -> tuple[list[EtfResult], Path]:
    results = _etf_results(tmp_path)
    out = tmp_path / "out"
    returned = write_etf_outputs(
        results,
        out_dir=out,
        start="20240102",
        end="20240105",
        initial_capital=100_000.0,
    )
    assert returned == out
    return results, out


def test_etf_outputs_create_exact_files_and_return_out_dir(tmp_path: Path) -> None:
    results, out = _write_etf(tmp_path)
    expected = {
        "summary.json",
        "etf_comparison.csv",
        "report.md",
        "daily_sh518880.csv",
        "trades_sh518880.csv",
        "daily_sh510300.csv",
        "trades_sh510300.csv",
    }
    assert {p.name for p in out.iterdir()} == expected
    assert not any(p.name.startswith(".") for p in out.iterdir())
    assert [r.code for r in results] == ["sh518880", "sh510300"]


def test_etf_summary_json_envelope_schema_and_strict(tmp_path: Path) -> None:
    results, out = _write_etf(tmp_path)
    payload = _read_json(out / "summary.json")
    assert set(payload) == {
        "schema_version",
        "kind",
        "requested",
        "effective",
        "results",
        "warnings",
        "limitations",
        "files",
        "metadata",
    }
    assert payload["schema_version"] == 1
    assert payload["kind"] == "etf_backtest"

    requested = payload["requested"]
    assert requested == {
        "codes": ["sh518880", "sh510300"],
        "start": "2024-01-02",
        "end": "2024-01-05",
        "initial_capital": 100_000.0,
    }
    effective = payload["effective"]
    assert effective["codes"] == ["sh518880", "sh510300"]
    assert effective["start_date"] == "2024-01-02"
    assert effective["end_date"] == "2024-01-05"
    assert effective["trading_days"] == {"sh518880": 4, "sh510300": 4}

    assert [item["code"] for item in payload["results"]] == ["sh518880", "sh510300"]
    for item, result in zip(payload["results"], results):
        assert set(item) == {"code", "summary", "metrics", "net_after_sell"}
        assert item["summary"] == result.summary
        assert item["metrics"] == result.metrics
        assert item["net_after_sell"] == result.net_after_sell
        # 持有期（未扣卖出费用）与净卖出口径各自一致，不混用
        assert item["summary"]["final_equity"] == item["metrics"]["final_equity"]
        assert item["summary"]["final_equity_after_sell"] == item["net_after_sell"]["final_equity"]
        assert item["net_after_sell"]["final_equity"] == pytest.approx(
            item["summary"]["final_equity"] - item["summary"]["sell_cost"], rel=0, abs=1e-9
        )
        assert item["summary"]["sell_cost"] > 0
        assert item["net_after_sell"]["final_equity"] < item["summary"]["final_equity"]

    assert payload["warnings"] == []
    assert isinstance(payload["limitations"], list) and payload["limitations"]
    assert all(isinstance(item, str) and item for item in payload["limitations"])
    limitations_text = "\n".join(payload["limitations"])
    for token in ("无 UI", "不接 TuShare", "旧 paper/pipeline 已迁移", "legacy", "permanent", "household", "risk_study"):
        assert token in limitations_text, f"summary.limitations 缺少：{token!r}"
    assert payload["files"] == {
        "summary": "summary.json",
        "comparison": "etf_comparison.csv",
        "report": "report.md",
        "daily": {"sh518880": "daily_sh518880.csv", "sh510300": "daily_sh510300.csv"},
        "trades": {"sh518880": "trades_sh518880.csv", "sh510300": "trades_sh510300.csv"},
    }
    metadata = payload["metadata"]
    assert metadata["generator"] == "bubble.stage4.report"
    assert isinstance(metadata["generated_at"], str)
    assert datetime.fromisoformat(metadata["generated_at"]).tzinfo is not None
    assert metadata["python_version"] and metadata["pandas_version"] and metadata["numpy_version"]
    assert "artifacts" in metadata["note"] or "离线" in metadata["note"]
    _assert_json_safe(payload)
    json.dumps(payload, ensure_ascii=False, allow_nan=False)


def test_etf_comparison_csv_one_row_per_code_with_both_bases(tmp_path: Path) -> None:
    results, out = _write_etf(tmp_path)
    header, rows = _read_csv_rows(out / "etf_comparison.csv")
    assert header == ETF_COMPARISON_COLUMNS
    assert [row["code"] for row in rows] == ["sh518880", "sh510300"]
    assert len(rows) == 2
    for row, result in zip(rows, results):
        summary = result.summary
        metrics = result.metrics
        net = result.net_after_sell
        assert row["requested_start"] == "2024-01-02"
        assert row["requested_end"] == "2024-01-05"
        assert row["start_date"] == summary["start_date"]
        assert row["end_date"] == summary["end_date"]
        assert row["buy_date"] == summary["buy_date"]
        assert row["sell_date"] == net["sell_date"]
        assert row["max_drawdown_peak_date"] == (metrics["max_drawdown_peak_date"] or "")
        assert row["max_drawdown_trough_date"] == (metrics["max_drawdown_trough_date"] or "")
        for column in (
            "initial_capital",
            "buy_price",
            "buy_amount",
            "buy_cost",
            "leftover_cash",
            "final_close",
            "final_equity",
            "total_return",
            "annualized_return",
            "max_drawdown",
            "annualized_volatility",
            "calmar",
            "sell_price",
            "sell_amount",
            "sell_cost",
            "final_equity_after_sell",
            "net_total_return",
            "net_annualized_return",
        ):
            assert float(row[column]) == pytest.approx(
                float(_comparison_expected(summary, metrics, net, column)), rel=0, abs=1e-9
            ), (
                f"{result.code}.{column}"
            )
        assert int(row["shares"]) == summary["shares"]
        assert int(row["sell_shares"]) == net["sell_shares"]
        assert int(row["trading_days"]) == summary["trading_days"]
        assert int(row["calendar_days"]) == summary["calendar_days"]
        # 同一行里两个口径都保留且不同：final_equity=未扣卖费；final_equity_after_sell=扣卖费
        assert float(row["final_equity"]) == pytest.approx(summary["final_equity"], rel=0, abs=1e-9)
        assert float(row["final_equity_after_sell"]) == pytest.approx(net["final_equity"], rel=0, abs=1e-9)
        assert float(row["final_equity_after_sell"]) < float(row["final_equity"])
        assert float(row["net_total_return"]) < float(row["total_return"])
        assert float(row["final_equity_after_sell"]) == pytest.approx(
            float(row["final_equity"]) - float(row["sell_cost"]), rel=0, abs=1e-9
        )


def _comparison_expected(
    summary: dict[str, Any], metrics: dict[str, Any], net: dict[str, Any], column: str
) -> Any:
    """把 comparison CSV 列映射回 summary / metrics / net_after_sell 的原始口径。"""
    if column == "final_equity_after_sell":
        return net["final_equity"]
    if column == "net_total_return":
        return net["total_return"]
    if column == "net_annualized_return":
        return net["annualized_return"]
    if column in summary:
        return summary[column]
    if column in metrics:
        return metrics[column]
    return net[column]


def test_etf_per_code_daily_csv_matches_result(tmp_path: Path) -> None:
    results, out = _write_etf(tmp_path)
    for result in results:
        header, rows = _read_csv_rows(out / f"daily_{result.code}.csv")
        assert header == ["date", "cash", "market_value", "equity"]
        daily = result.daily.reset_index(drop=True)
        assert len(rows) == len(daily) == 4
        assert [row["date"] for row in rows] == [_iso(v) for v in daily["date"]]
        for i, row in enumerate(rows):
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["date"])
            for column in ("cash", "market_value", "equity"):
                assert float(row[column]) == pytest.approx(float(daily.loc[i, column]), rel=0, abs=1e-9)


def test_etf_per_code_trades_csv_only_buy_row(tmp_path: Path) -> None:
    results, out = _write_etf(tmp_path)
    for result in results:
        header, rows = _read_csv_rows(out / f"trades_{result.code}.csv")
        assert header == ["date", "code", "side", "price", "shares", "cost", "reason"]
        assert len(rows) == 1  # 净卖出只是期末假设，不写成卖出成交行
        row = rows[0]
        expected = result.trades.reset_index(drop=True)
        assert row["date"] == _iso(expected.loc[0, "date"])
        assert row["code"] == result.code == expected.loc[0, "code"]
        assert row["side"] == "buy"
        assert row["reason"] == "buy_and_hold"
        assert int(row["shares"]) == int(expected.loc[0, "shares"])
        assert float(row["price"]) == pytest.approx(float(expected.loc[0, "price"]), rel=0, abs=1e-9)
        assert float(row["cost"]) == pytest.approx(float(expected.loc[0, "cost"]), rel=0, abs=1e-9)
        assert all(r["side"] != "sell" for r in rows)


def test_etf_report_md_distinguishes_pre_sell_and_net_after_sell(tmp_path: Path) -> None:
    results, out = _write_etf(tmp_path)
    md = (out / "report.md").read_text(encoding="utf-8")
    required = [
        "# Stage 4 ETF 买入持有对比报告",
        "sh518880",
        "sh510300",
        "持有期口径",
        "未扣卖出费用",
        "若期末按收盘价卖出",
        "扣卖出费用",
        "ETF 净卖出假设",
        "样本内",
        "前复权",
        "成本假设",
        "无 API",
        "实时",
        "K 线分",
        "K线分",
        "未验证",
        "盘口",
        "不构成投资建议",
        "年度表现",
        "输出文件",
        "局限与未验证事项",
        # 范围 / 旧路径 / UI / TuShare（设计 §14.1，Task 6 review I-2）
        "无 UI",
        "不接 TuShare",
        "旧 paper/pipeline 已迁移",
        "legacy",
        "permanent",
        "household",
        "risk_study",
        'summary["final_equity"]',
        'net_after_sell["final_equity"]',
        "final_equity_after_sell",
        "trades_<code>.csv",
    ]
    for token in required:
        assert token in md, f"report.md 缺少：{token!r}"
    # 两套口径的章节都存在，先持有期、后净卖出；数字各归其位，不混用。
    idx_holding = md.index("持有期口径")
    idx_net = md.index("若期末按收盘价卖出并扣卖出费用")
    assert idx_holding < idx_net
    holding_part = md[:idx_net]
    net_part = md[idx_net:]
    for result in results:
        summary = result.summary
        net = result.net_after_sell
        pre_text = f"{summary['final_equity']:.2f}"
        net_text = f"{net['final_equity']:.2f}"
        assert pre_text != net_text
        assert pre_text in holding_part, f"持有期表缺 {result.code} 期末权益"
        assert net_text in net_part, f"净卖出表缺 {result.code} 净期末权益"
        assert f"{result.metrics['total_return'] * 100:.2f}%" in holding_part
        assert f"{net['total_return'] * 100:.2f}%" in net_part
        assert f"{net['sell_cost']:.2f}" in net_part
        assert f"{summary['buy_cost']:.2f}" in holding_part
        assert f"{result.metrics['max_drawdown'] * 100:.2f}%" in holding_part
        # 年度表现：每个自然年与年度收益（持有期口径）
        for row in summary["yearly"]:
            assert row["start_date"] in md and row["end_date"] in md
            assert f"{row['return'] * 100:.2f}%" in md
    for filename in (
        "summary.json",
        "etf_comparison.csv",
        "daily_sh518880.csv",
        "trades_sh518880.csv",
        "daily_sh510300.csv",
        "trades_sh510300.csv",
        "report.md",
    ):
        assert filename in md, f"report.md 缺少文件说明：{filename}"
    assert "None" not in md
    assert "NaN" not in md


def test_etf_outputs_refuse_nonempty_dir_and_file_target(tmp_path: Path) -> None:
    results = _etf_results(tmp_path)
    out = tmp_path / "out"
    write_etf_outputs(results, out_dir=out, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    with pytest.raises(FileExistsError):
        write_etf_outputs(results, out_dir=out, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before

    target = tmp_path / "not_a_dir"
    target.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        write_etf_outputs(results, out_dir=target, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    assert target.read_text(encoding="utf-8") == "keep"

    empty = tmp_path / "empty_out"
    empty.mkdir()
    write_etf_outputs(results, out_dir=empty, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    assert "summary.json" in {p.name for p in empty.iterdir()}


def test_etf_outputs_reject_bad_arguments_before_writing(tmp_path: Path) -> None:
    results = _etf_results(tmp_path)
    out = tmp_path / "out"

    def call(**overrides: Any) -> Path:
        kwargs: dict[str, Any] = {
            "results": results,
            "out_dir": out,
            "start": "2024-01-02",
            "end": "2024-01-05",
            "initial_capital": 100_000.0,
        }
        kwargs.update(overrides)
        return write_etf_outputs(**kwargs)

    # 空 / 非序列 / 元素类型错 / 重复代码
    for bad_results in ([], "not-a-sequence", None, 123, [object()], [results[0], results[0]]):
        with pytest.raises((TypeError, ValueError)):
            call(results=bad_results)
        assert not out.exists()

    # 资金非法 / 与结果不一致
    for bad_capital in (0, -1.0, float("nan"), float("inf"), True, "100000"):
        with pytest.raises((TypeError, ValueError)):
            call(initial_capital=bad_capital)
        assert not out.exists()
    with pytest.raises(ValueError, match="initial_capital"):
        call(initial_capital=50_000.0)
    assert not out.exists()

    # 日期非法 / 逆序
    for start, end in (("2024-13-99", "2024-01-05"), ("bad", "2024-01-05"), ("2024-01-05", "2024-01-02")):
        with pytest.raises(ValueError):
            call(start=start, end=end)
        assert not out.exists()

    # 代码不能安全用于文件名
    evil = replace(results[0], code="../sh510300")
    with pytest.raises(ValueError):
        call(results=[evil])
    assert not out.exists()


def test_etf_outputs_serialize_before_creating_any_output(tmp_path: Path) -> None:
    results = _etf_results(tmp_path)
    results[1].metrics["final_equity"] = float("nan")
    out = tmp_path / "bad_out"
    with pytest.raises(ValueError):
        write_etf_outputs(results, out_dir=out, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    assert not out.exists()
    assert not any(p.name.startswith(".bad_out") for p in tmp_path.iterdir())

    empty = tmp_path / "bad_empty"
    empty.mkdir()
    with pytest.raises(ValueError):
        write_etf_outputs(results, out_dir=empty, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    assert list(empty.iterdir()) == []

    results2 = _etf_results(tmp_path / "second")
    results2[0].summary["warnings"] = [object()]
    out2 = tmp_path / "bad_obj"
    with pytest.raises(TypeError):
        write_etf_outputs(results2, out_dir=out2, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    assert not out2.exists()


def test_etf_outputs_cross_check_requested_range(tmp_path: Path) -> None:
    """M-1：writer 的 start/end 必须与各结果 summary.requested_* 一致（YYYYMMDD 与 ISO 等价）。"""
    results = _etf_results(tmp_path)
    out = tmp_path / "out"
    for start, end in (
        ("2024-01-03", "2024-01-05"),
        ("2024-01-02", "2024-01-04"),
        ("20240103", "20240105"),
        ("2024-01-02", "2024-01-06"),
    ):
        with pytest.raises(ValueError, match="请求区间"):
            write_etf_outputs(results, out_dir=out, start=start, end=end, initial_capital=100_000.0)
        assert not out.exists()
    # 等价的 YYYYMMDD / ISO 请求日期均可；信封 requested 为 ISO
    write_etf_outputs(results, out_dir=out, start="20240102", end="20240105", initial_capital=100_000.0)
    payload = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert payload["requested"]["start"] == "2024-01-02"
    assert payload["requested"]["end"] == "2024-01-05"
    assert {p.name for p in out.iterdir()} == {
        "summary.json",
        "etf_comparison.csv",
        "report.md",
        "daily_sh518880.csv",
        "trades_sh518880.csv",
        "daily_sh510300.csv",
        "trades_sh510300.csv",
    }


def test_etf_outputs_clean_up_partial_files_on_write_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    results = _etf_results(tmp_path)
    original = report_module._atomic_write_text
    calls = {"n": 0}

    def flaky(path: Path, text: str) -> None:
        calls["n"] += 1
        if calls["n"] == 4:
            raise OSError("模拟磁盘写入失败")
        original(path, text)

    monkeypatch.setattr(report_module, "_atomic_write_text", flaky)
    out = tmp_path / "out"
    with pytest.raises(OSError, match="模拟磁盘写入失败"):
        write_etf_outputs(results, out_dir=out, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    assert not out.exists()
    assert calls["n"] == 4
    assert not any(p.name.startswith(".out") for p in tmp_path.iterdir())
    assert sorted(p.name for p in tmp_path.iterdir()) == ["etf_cache"]

    calls["n"] = 1
    empty = tmp_path / "empty_out"
    empty.mkdir()
    with pytest.raises(OSError):
        write_etf_outputs(results, out_dir=empty, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    assert list(empty.iterdir()) == []


def test_etf_outputs_deterministic_except_generated_at(tmp_path: Path) -> None:
    results = _etf_results(tmp_path)
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    for out in (out1, out2):
        write_etf_outputs(results, out_dir=out, start="2024-01-02", end="2024-01-05", initial_capital=100_000.0)
    names1 = sorted(p.name for p in out1.iterdir())
    assert names1 == sorted(p.name for p in out2.iterdir())
    for name in names1:
        if name == "summary.json":
            first = json.loads((out1 / name).read_text(encoding="utf-8"))
            second = json.loads((out2 / name).read_text(encoding="utf-8"))
            first["metadata"].pop("generated_at")
            second["metadata"].pop("generated_at")
            assert first == second
        else:
            assert (out1 / name).read_bytes() == (out2 / name).read_bytes(), name
