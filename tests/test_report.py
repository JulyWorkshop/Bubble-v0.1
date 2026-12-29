"""Task 6 验收测试：资金曲线 CSV/PNG、Markdown 报告与 CLI（TDD RED -> GREEN）。

验收点：
1. 已知简单策略：资金曲线 / 最大回撤 / 最终金额与手算一致（含成本口径）。
2. 报告含前复权基准日、数据快照日期、全部成本费率、成交时点规则。
3. 输出到 ``output/<code>_backtest/``（测试通过 --output-root 重定向到 tmp_path）。
4. CLI 用假 fetch_qfq 驱动，不依赖 akshare / 真实交易。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from bubble.adjust import build_qfq_prices
from bubble.cost import DEFAULT_PARAMS, make_cost_hook
from bubble.engine import BacktestResult, run_backtest
from bubble.report import (
    ReportMeta,
    default_output_dir,
    equity_csv_text,
    export_backtest,
    render_report,
    write_equity_csv,
)
from bubble.stage import StageConfig

CODE = "sh600000"
BASE = "2024-01-08"
SNAP = "2024-01-09"
DATES = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]
CLOSE = [10.0, 11.0, 12.0, 11.0, 10.0]
PREV = [9.5, 10.0, 11.0, 12.0, 11.0]
SIGNALS = [1, 0, 0, 1, 0]
# CLI 走真实 schema：首行无前收价，故首行 signal 必须为 0（旧 次日开盘 依赖
# 下一行开盘价，允许首行 signal=1；收盘成交下首行买入会因缺前收显式报错）。
CLOSE_SIGNALS = [0, 0, 1, 0, 0]


def _stage(*, entry: str = "收盘", exit_: str = "收盘") -> StageConfig:
    return StageConfig(
        entry_timing=entry,
        exit_timing=exit_,
        open_condition="always",
        buy_condition="always",
        stop_loss=0.0,
        close_condition="always",
        take_profit=0.0,
    )


def _raw() -> pd.DataFrame:
    """统一列日线（akshare qfq 形状）；adjust_available 全真 -> 直用为 qfq。"""
    return pd.DataFrame({
        "date": pd.to_datetime(DATES),
        "open": [10.0, 10.5, 11.0, 12.0, 11.0],
        "high": [10.5, 11.0, 11.5, 12.5, 11.5],
        "low": [9.8, 10.2, 10.8, 11.5, 10.5],
        "close": CLOSE,
        "volume": [1000] * 5,
        "prev_close": PREV,
        "source": "akshare",
        "snapshot_date": [SNAP] * 5,
        "adjust_available": [True] * 5,
    })


def _qfq() -> pd.DataFrame:
    qfq = build_qfq_prices(_raw())
    # 撮合层按显式复权前收判定涨跌停，避免首行 NaN
    qfq["prev_close_qfq"] = PREV
    qfq["signal"] = SIGNALS
    return qfq


def _result(*, cost: bool = False, capital: float = 100_000.0) -> BacktestResult:
    return run_backtest(
        _qfq(),
        _stage(),
        signal_depends_on_close=False,
        cost_hook=make_cost_hook() if cost else None,
        initial_capital=capital,
    )


def _meta(**overrides: object) -> ReportMeta:
    meta = ReportMeta(
        code=CODE,
        qfq_base_date=BASE,
        snapshot_date=SNAP,
        entry_timing="收盘",
        exit_timing="收盘",
        signal_depends_on_close=False,
        cost_applied=False,
    )
    if overrides:
        from dataclasses import replace

        return replace(meta, **overrides)  # type: ignore[arg-type]
    return meta


# ---------------------------------------------------------- 手算验收


def test_hand_calc_equity_curve_no_cost() -> None:
    """无成本：满仓买入/卖出，资金曲线、回撤、终值与手算一致。"""
    r = _result()
    assert r.equity_curve.tolist() == pytest.approx(
        [100_000.0, 110_000.0, 110_000.0, 110_000.0, 100_000.0]
    )
    assert r.max_drawdown == pytest.approx(10_000.0 / 110_000.0)
    assert r.final_amount == pytest.approx(100_000.0)
    assert len(r.trades) == 4
    assert [t["side"] for t in r.trades] == ["buy", "sell", "buy", "sell"]


def test_hand_calc_with_cost_hook() -> None:
    """含成本：逐笔按 cost.py 默认费率手算，验证终值与回撤。"""
    r = _result(cost=True, capital=100_500.0)
    p = DEFAULT_PARAMS

    turn0 = 10_000 * 10.0  # 100_000
    cost0 = max(turn0 * p.commission_rate, p.commission_min) + turn0 * (
        p.transfer_fee_rate + p.slippage_rate
    )
    cash0 = 100_500.0 - turn0 - cost0

    turn1 = 10_000 * 11.0  # 110_000
    cost1 = max(turn1 * p.commission_rate, p.commission_min) + turn1 * (
        p.stamp_duty_rate + p.transfer_fee_rate + p.slippage_rate
    )
    cash1 = cash0 + turn1 - cost1

    shares3 = int(cash1 // (11.0 * 100)) * 100
    turn3 = shares3 * 11.0
    cost3 = max(turn3 * p.commission_rate, p.commission_min) + turn3 * (
        p.transfer_fee_rate + p.slippage_rate
    )
    cash3 = cash1 - turn3 - cost3

    turn4 = shares3 * 10.0
    cost4 = max(turn4 * p.commission_rate, p.commission_min) + turn4 * (
        p.stamp_duty_rate + p.transfer_fee_rate + p.slippage_rate
    )
    cash4 = cash3 + turn4 - cost4

    expected = [cash0 + turn0, cash1, cash1, cash3 + turn3, cash4]
    peak = max(100_500.0, *expected)
    expected_dd = max((peak - v) / peak for v in expected)

    assert r.equity_curve.tolist() == pytest.approx(expected)
    assert r.final_amount == pytest.approx(cash4)
    assert r.max_drawdown == pytest.approx(expected_dd)


# ---------------------------------------------------------- CSV / PNG / 报告


def test_equity_csv_text_and_roundtrip(tmp_path: Path) -> None:
    r = _result()
    text = equity_csv_text(r)
    assert text.splitlines()[0] == "date,cash,shares,close_qfq,market_value,equity"

    path = write_equity_csv(r, tmp_path / "equity.csv")
    back = pd.read_csv(path)
    assert list(back.columns) == list(r.daily_equity.columns)
    assert back["date"].tolist() == DATES
    assert back["equity"].tolist() == pytest.approx(r.equity_curve.tolist())


def test_report_contains_required_metadata() -> None:
    text = render_report(_result(), _meta())
    assert BASE in text
    assert SNAP in text
    # 成本假设：全部费率 + 名称 + 最低佣金
    for token in ("佣金", "印花税", "过户费", "滑点", "0.003", "0.0005",
                  "0.00001", "0.001", "5.0"):
        assert token in text, token
    # 成交时点规则（Stage 4：仅收盘成交；旧 timing 文案已清除）
    for token in ("收盘", "T+1", "100 股", "涨跌停"):
        assert token in text, token
    for old in ("尾盘", "次日开盘"):
        assert old not in text, old


def test_report_reflects_numbers_and_cost_state() -> None:
    r = _result(cost=True, capital=100_500.0)
    text = render_report(r, _meta(cost_applied=True, initial_capital=100_500.0))
    assert "初始资金：100,500.00 元" in text
    assert f"{r.final_amount:,.2f}" in text
    assert f"{r.max_drawdown:.2%}" in text
    assert "成本是否已扣减：是" in text
    assert "| 佣金 |" in text  # 成交明细含成本列


def test_report_close_timing_with_close_dependency_has_no_fallback() -> None:
    """收盘 + 信号依赖收盘价：报告声明盘后固定价格交易合法，不写回退旧时点。"""
    text = render_report(
        _result(),
        _meta(signal_depends_on_close=True, cost_applied=False),
    )
    assert "入场时点：收盘（T 日收盘价成交）" in text
    assert "出场时点：收盘（T 日收盘价成交）" in text
    assert "信号是否依赖当日收盘价：是" in text
    assert "实际生效时点：入场 收盘 / 出场 收盘" in text
    assert "盘后固定价格交易" in text
    assert "stop_loss_price 已弃用，不执行盘中止损" in text
    for old in ("回退", "防未来函数", "尾盘", "次日开盘"):
        assert old not in text, old


def test_export_backtest_writes_three_files(tmp_path: Path) -> None:
    r = _result()
    paths = export_backtest(r, _meta(), output_root=tmp_path)
    out_dir = tmp_path / f"{CODE}_backtest"
    assert paths["csv"] == out_dir / "equity_curve.csv"
    assert paths["png"] == out_dir / "equity_curve.png"
    assert paths["report"] == out_dir / "report.md"
    for p in paths.values():
        assert p.is_file(), p
    assert paths["png"].read_bytes()[:4] == b"\x89PNG"
    assert BASE in paths["report"].read_text(encoding="utf-8")


def test_default_output_dir_shape() -> None:
    path = default_output_dir(CODE)
    assert path.name == f"{CODE}_backtest"
    assert path.parent.name == "output"


# ---------------------------------------------------------- CLI（假数据）


def test_cli_end_to_end_with_fakes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import bubble.main as main_mod

    monkeypatch.setattr(main_mod, "fetch_qfq", lambda code, start, end: _raw())

    stage_file = tmp_path / "stage.json"
    stage_file.write_text(
        json.dumps({
            "entry_timing": "收盘",
            "exit_timing": "收盘",
            "open_condition": "always",
            "buy_condition": "always",
            "stop_loss": 0,
            "close_condition": "always",
            "take_profit": 0,
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    signal_file = tmp_path / "signals.csv"
    pd.DataFrame({"date": DATES, "signal": CLOSE_SIGNALS}).to_csv(
        signal_file, index=False
    )

    rc = main_mod.main([
        CODE,
        "--stage", str(stage_file),
        "--signals", str(signal_file),
        "--start", DATES[0],
        "--end", DATES[-1],
        "--output-root", str(tmp_path),
        "--signal-depends-on-close", "true",
    ])
    assert rc == 0

    out_dir = tmp_path / f"{CODE}_backtest"
    for name in ("equity_curve.csv", "equity_curve.png", "report.md"):
        assert (out_dir / name).is_file(), name
    text = (out_dir / "report.md").read_text(encoding="utf-8")
    assert BASE in text and SNAP in text
    assert "入场时点：收盘" in text
    assert "出场时点：收盘" in text
    assert "次日开盘" not in text
    assert "尾盘" not in text
    assert "0.003" in text


# ------------------------------------------------- 修复波：board / 区间覆盖


def _cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    code: str = CODE,
    raw: pd.DataFrame | None = None,
    signals: pd.DataFrame | None = None,
    timing: str = "收盘",
    depends: str = "true",
    extra: list[str] | None = None,
) -> tuple[int, str]:
    """用假 fetch_qfq 跑 CLI，返回 (rc, report.md 文本)。"""
    import bubble.main as main_mod

    payload = raw if raw is not None else _raw()
    monkeypatch.setattr(main_mod, "fetch_qfq", lambda c, s, e: payload)

    stage_file = tmp_path / "stage.json"
    stage_file.write_text(
        json.dumps({
            "entry_timing": timing,
            "exit_timing": timing,
            "open_condition": "always",
            "buy_condition": "always",
            "stop_loss": 0,
            "close_condition": "always",
            "take_profit": 0,
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    sig = signals if signals is not None else pd.DataFrame(
        {"date": DATES, "signal": CLOSE_SIGNALS}
    )
    signal_file = tmp_path / "signals.csv"
    sig.to_csv(signal_file, index=False)

    argv = [
        code,
        "--stage", str(stage_file),
        "--signals", str(signal_file),
        "--start", str(payload["date"].min().date()),
        "--end", str(payload["date"].max().date()),
        "--output-root", str(tmp_path),
        "--signal-depends-on-close", depends,
    ]
    if extra:
        argv.extend(extra)
    rc = main_mod.main(argv)
    path = tmp_path / f"{code}_backtest" / "report.md"
    return rc, path.read_text(encoding="utf-8") if path.is_file() else ""


def test_infer_board_from_code_prefix() -> None:
    from bubble.main import _infer_board

    assert _infer_board("sh688981") == "科创板"
    assert _infer_board("688981") == "科创板"
    assert _infer_board("sz300750") == "创业板"
    assert _infer_board("300750") == "创业板"
    assert _infer_board("sh600000") == "main"
    assert _infer_board("sh600000", name="*ST某某") == "ST"


def test_cli_reports_inferred_board_and_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rc, text = _cli(tmp_path, monkeypatch, code="sh688981")
    assert rc == 0
    assert "板块 科创板" in text
    assert "20.00%" in text
    assert "代码前缀推断" in text


def test_cli_reports_explicit_board_and_threshold_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rc, st_text = _cli(
        tmp_path, monkeypatch, code="sh688981", extra=["--board", "ST"]
    )
    assert rc == 0
    assert "板块 ST" in st_text
    assert "5.00%" in st_text
    assert "显式指定" in st_text

    rc2, override_text = _cli(
        tmp_path, monkeypatch, code="sh688981",
        extra=["--limit-threshold", "0.15"],
    )
    assert rc2 == 0
    assert "15.00%" in override_text
    assert "覆盖" in override_text


def test_cli_board_threshold_changes_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """+6% 买入：ST(5%) 判涨停不成交；主板(9.7%) 可成交。"""
    short = pd.DataFrame({
        "date": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"]),
        "open": [10.0, 10.6, 10.6],
        "high": [10.2, 10.8, 10.8],
        "low": [9.8, 10.4, 10.4],
        "close": [10.0, 10.6, 10.6],
        "volume": [1000] * 3,
        "prev_close": [9.5, 10.0, 10.6],
        "source": "akshare",
        "snapshot_date": [SNAP] * 3,
        "adjust_available": [True] * 3,
    })
    signals = pd.DataFrame({"date": short["date"], "signal": [0, 1, 0]})

    rc_st, st_text = _cli(tmp_path, monkeypatch, code="sh600000",
                          extra=["--board", "ST"],
                          raw=short, signals=signals)
    assert rc_st == 0
    assert "成交笔数：0" in st_text

    rc_main, main_text = _cli(tmp_path, monkeypatch, code="sh600000",
                              raw=short, signals=signals,
                              extra=["--board", "main"])
    assert rc_main == 0
    assert "成交笔数：2" in main_text


def test_validate_coverage_accepts_weekend_start() -> None:
    from bubble.data import validate_coverage

    first, last = validate_coverage(_raw(), "2023-12-30", "2024-01-08")
    assert first == pd.Timestamp("2024-01-02")
    assert last == pd.Timestamp("2024-01-08")


def test_validate_coverage_rejects_shortfall() -> None:
    from bubble.data import validate_coverage

    with pytest.raises(ValueError, match="未覆盖请求区间"):
        validate_coverage(_raw(), "2024-01-01", "2024-02-29")


def test_cli_rejects_short_fetched_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rc, _ = _cli(
        tmp_path, monkeypatch,
        extra=["--start", "2024-01-01", "--end", "2024-02-29"],
    )
    assert rc == 2
    assert "未覆盖请求区间" in capsys.readouterr().err


def test_report_states_requested_and_actual_coverage() -> None:
    text = render_report(_result(), _meta(
        requested_start="2024-01-02",
        requested_end="2024-01-08",
        data_start="2024-01-02",
        data_end="2024-01-08",
    ))
    assert "请求区间" in text
    assert "数据实际覆盖" in text


# ------------------------------------------------- Task 7：策略元信息与归类扩展


def test_report_optional_strategy_fields_rendered() -> None:
    rules = ("演示未评估规则甲", "演示未评估规则乙")
    text = render_report(_result(), _meta(
        strategy_name="phase1-demo",
        classification="短线",
        classification_detail="中位持仓 3.0 个交易日（阈值：短线≤5 / 中线≤60 / 长线>60）",
        data_source="baostock（快照 2024-01-09）",
        breadth_note="本地 stock data 派生；ST 按板块阈值近似排除（本地无 ST 字段）",
        warmup_note="已按 20 个交易日预热后裁剪",
        signal_spec="specs/demo.json",
        exit_rules_note="盘中止盈 high>=take_profit_price 按 max(open,挂单价) 成交；"
                        "stop_loss_price 已弃用，不执行盘中止损；"
                        "止损按收盘信号以当日收盘价卖出",
        unevaluated_rules=rules,
    ))
    for token in (
        "策略名称：phase1-demo",
        "策略归类：短线",
        "归类依据：中位持仓 3.0 个交易日",
        "数据来源：baostock（快照 2024-01-09）",
        "市场宽度表：本地 stock data 派生",
        "预热：已按 20 个交易日预热后裁剪",
        "## 8. 策略规则与未评估项",
        "信号定义：specs/demo.json",
        "盘中止盈止损口径：盘中止盈 high>=take_profit_price",
        "未评估规则（因缺数据本版不参与计算）：",
        "  1. 演示未评估规则甲",
        "  2. 演示未评估规则乙",
    ):
        assert token in text, token
    for rule in rules:
        assert rule in text
    assert text.index("## 7. 口径声明") < text.index("## 8. 策略规则与未评估项")


def test_report_omits_optional_fields_by_default() -> None:
    text = render_report(_result(), _meta())
    assert "## 8." not in text
    for token in (
        "策略名称：",
        "策略归类：",
        "归类依据：",
        "数据来源：",
        "市场宽度表：",
        "预热：",
        "信号定义：",
        "盘中止盈止损口径：",
        "未评估规则",
    ):
        assert token not in text, token


def test_report_section8_only_when_rule_fields_non_default() -> None:
    """仅 unevaluated_rules 非默认也触发第 8 节，且不输出未提供的规则行。"""
    text = render_report(_result(), _meta(unevaluated_rules=("仅此一条",)))
    assert "## 8. 策略规则与未评估项" in text
    assert "未评估规则（因缺数据本版不参与计算）：" in text
    assert "  1. 仅此一条" in text
    assert "信号定义：" not in text
    assert "盘中止盈止损口径：" not in text


# ------------------------------------------------- 最终修复波


def test_report_other_tier_text_excludes_active_board() -> None:
    """其他档位（未生效）排除当前生效板块；默认 main 文本逐字保持原样。"""
    default_text = render_report(_result(), _meta())
    assert (
        "本次有效阈值 9.70%（板块 main，来源：默认）；"
        "其他档位（未生效）：ST 5.00% / 创业板 20.00% / 科创板 20.00%。"
        in default_text
    )

    st_text = render_report(
        _result(), _meta(board="ST", board_source="数据 is_st 全为 True")
    )
    assert "本次有效阈值 5.00%（板块 ST，来源：数据 is_st 全为 True）" in st_text
    assert (
        "其他档位（未生效）：main 9.70% / 创业板 20.00% / 科创板 20.00%。"
        in st_text
    )
    other_segment = st_text.split("其他档位（未生效）：", 1)[1]
    assert "ST 5.00%" not in other_segment

    gem_text = render_report(_result(), _meta(board="创业板"))
    assert "本次有效阈值 20.00%（板块 创业板，来源：默认）" in gem_text
    assert (
        "其他档位（未生效）：main 9.70% / ST 5.00% / 科创板 20.00%。"
        in gem_text
    )


def test_report_trade_table_adds_symbol_column_only_when_trades_have_code() -> None:
    """组合成交带 code 时成交明细增加「标的」列；无 code 的默认报告表头不变。"""
    from bubble.portfolio import run_portfolio_backtest

    default_text = render_report(_result(), _meta())
    assert (
        "| 日期 | 方向 | 价格 | 股数 | 成交额 | 佣金 | 印花税 | 过户费 | 滑点 | 合计 |"
        in default_text
    )
    assert "| 标的 |" not in default_text

    dates = ["2024-01-02", "2024-01-03"]

    def _frame(price: float) -> pd.DataFrame:
        return pd.DataFrame({
            "date": pd.to_datetime(dates),
            "open_qfq": [price, price],
            "close_qfq": [price, price],
        })

    res = run_portfolio_backtest(
        {"sh600000": _frame(10.0), "sz000001": _frame(20.0)},
        {"sh600000": 0.5, "sz000001": 0.5},
    )
    text = render_report(res, _meta(code="portfolio"))
    assert (
        "| 日期 | 标的 | 方向 | 价格 | 股数 | 成交额 | 佣金 | 印花税 | 过户费 | 滑点 | 合计 |"
        in text
    )
    assert "| 2024-01-02 | sh600000 | 买入 | 10.00 |" in text
    assert "| 2024-01-02 | sz000001 | 买入 | 20.00 |" in text
