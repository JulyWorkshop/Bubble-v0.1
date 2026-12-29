"""Task 8 验收测试：编排入口 ``bubble/pipeline.py`` 端到端闭环（TDD RED -> GREEN）。

验收点：
1. 端到端：合成 120 个工作日日线 + 指数 + 广度表 + 临时信号定义 JSON ->
   ``run`` 返回 0，在 ``<output-root>/<code>_backtest/`` 产出 report.md /
   equity_curve.csv / equity_curve.png；报告含策略名、数据来源、广度口径、
   未评估规则原文、盘中止盈止损口径、策略归类、归类依据、第 8 节与第 3 节。
2. 公式分支：``spec.formula`` 非 None 时经 ``load_formula`` +
   ``validate_calibration`` + ``to_stage_fields`` 构造 stage，指数代码取口径
   ``calibration["index_code"]``（默认 ``sh000001``）。
3. 广度表覆盖不足 -> ``ValueError``，消息含广度表实际末日与「在线广度」。
4. 请求区间数据不足 -> 经 ``validate_coverage`` 抛 ``ValueError``。
5. ``main`` 捕获 ``ValueError``：stderr 打印 ``错误：...`` 并返回 2。
6. CLI 缺必填参数：argparse ``SystemExit`` 2。
7. 控制器裁定：``--data-source cache --refresh`` 在调用数据源前被拒绝。
8. 全程离线：monkeypatch ``bubble.pipeline.fetch_daily``，广度表用真实
   ``load_breadth`` 读临时 CSV；不触发 baostock / akshare 导入。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import bubble.pipeline as pipeline_mod
from bubble.formula import (
    EXISTING_DEPENDENCIES,
    EXTERNAL_DEPENDENCIES,
    load_formula,
    validate_calibration,
)
from bubble.pipeline import main, run

CODE = "sh600000"
SNAPSHOT = "2024-06-28"
EXIT_RULES_NOTE = (
    "盘中止盈 high>=take_profit_price 按 max(open,挂单价) 成交；"
    "stop_loss_price 已弃用，不执行盘中止损；"
    "止损按收盘信号以当日收盘价卖出；跌停不卖；T+1；"
    "退场后防重入（signal 回到 0 再出现 1 才可再买）"
)


# --------------------------------------------------------------- 合成夹具


def _dates(periods: int = 120) -> pd.DatetimeIndex:
    return pd.bdate_range("2024-01-02", periods=periods)


def make_stock_frame(periods: int = 120) -> pd.DataFrame:
    """合成统一列日线：价格 10.0 -> 13.0 缓升 + 小幅正弦波动（触发进出场）。"""
    dates = _dates(periods)
    n = len(dates)
    base = np.linspace(10.0, 13.0, n)
    wave = 0.15 * np.sin(np.arange(n) * 2.0 * np.pi / 10.0)
    close = np.round(base + wave, 4)
    open_ = np.round(close - 0.02, 4)
    high = np.round(np.maximum(open_, close) + 0.10, 4)
    low = np.round(np.minimum(open_, close) - 0.10, 4)
    prev_close = np.concatenate(([close[0]], close[:-1]))
    return pd.DataFrame({
        "date": dates,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": 1000,
        "prev_close": prev_close,
        "source": "baostock",
        "snapshot_date": pd.Timestamp(SNAPSHOT),
        "adjust_available": True,
        "is_st": False,
    })


def make_index_frame(dates: pd.DatetimeIndex | None = None) -> pd.DataFrame:
    """合成指数日线：与个股同日期，收盘 3000 -> 3300。"""
    dates = dates if dates is not None else _dates()
    n = len(dates)
    close = np.linspace(3000.0, 3300.0, n)
    return pd.DataFrame({
        "date": dates,
        "open": close,
        "high": close + 10.0,
        "low": close - 10.0,
        "close": close,
        "volume": 1_000_000,
    })


def write_breadth(path: Path, dates: Any = None) -> Path:
    dates = pd.to_datetime(dates) if dates is not None else _dates()
    pd.DataFrame({
        "date": dates,
        "up_count": 2000,
        "limit_down_count": 5,
        "total": 5000,
    }).to_csv(path, index=False)
    return path


def write_spec(
    path: Path, *, formula: str | None = None, name: str = "phase1-demo"
) -> Path:
    payload: dict[str, Any] = {
        "name": name,
        "entry_timing": "收盘",
        "signal_depends_on_close": True,
        "entry": ["close > ma(close, 3)"],
        "exit": ["close < ma(close, 3)"],
        "stop_loss": [],
        "take_profit": {"condition": "close < 0", "price": "close * 1.1"},
        "stop_loss_price": "close * 0.9",
        "unevaluated_rules": ["演示未评估规则甲", "演示未评估规则乙"],
    }
    if formula is not None:
        payload["formula"] = formula
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def write_formula(
    path: Path, *, calibration: dict[str, Any] | None = None
) -> Path:
    """最小可加载公式：五字段非空、收盘、声明全部 7 项数据依赖。"""
    payload = {
        "开仓前提": "演示开仓前提",
        "买入条件": "演示买入条件",
        "止损条件": "演示止损条件",
        "平仓条件": "演示平仓条件",
        "止盈条件": "演示止盈条件",
        "entry_timing": "收盘",
        "signal_depends_on_close": True,
        "calibration": dict(calibration) if calibration is not None else {},
        "data_dependencies": list(EXISTING_DEPENDENCIES) + list(EXTERNAL_DEPENDENCIES),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def install_fake_fetch(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stock: pd.DataFrame | None = None,
    index: pd.DataFrame | None = None,
    error: Exception | None = None,
) -> list[dict[str, Any]]:
    """monkeypatch ``bubble.pipeline.fetch_daily``，记录每次调用参数。"""
    calls: list[dict[str, Any]] = []

    def fake_fetch_daily(code: str, start: str, end: str, **kwargs: Any) -> pd.DataFrame:
        calls.append({"code": code, "start": start, "end": end, **kwargs})
        if error is not None:
            raise error
        if kwargs.get("asset") == "index":
            if index is not None:
                return index.copy()
            # 假指数默认覆盖实际请求的预热 + 区间（与真实数据源覆盖 ext_start..end 一致）
            idx_dates = pd.bdate_range(pd.Timestamp(start), pd.Timestamp(end))
            return make_index_frame(idx_dates)
        return (stock if stock is not None else make_stock_frame()).copy()

    monkeypatch.setattr(pipeline_mod, "fetch_daily", fake_fetch_daily)
    return calls


def make_argv(
    tmp_path: Path,
    spec: Path,
    breadth: Path,
    *,
    start: str,
    end: str,
    out_root: Path,
    extra: list[str] | None = None,
) -> list[str]:
    argv = [
        CODE,
        "--signal-spec", str(spec),
        "--start", start,
        "--end", end,
        "--cache-dir", str(tmp_path / "cache"),
        "--breadth-path", str(breadth),
        "--output-root", str(out_root),
    ]
    if extra:
        argv.extend(extra)
    return argv


def _default_range() -> tuple[str, str]:
    dates = _dates()
    return dates[19].strftime("%Y%m%d"), dates[109].strftime("%Y%m%d")


# --------------------------------------------------------------- 端到端


def test_pipeline_end_to_end_creates_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stock = make_stock_frame()
    dates = stock["date"]
    start, end = _default_range()
    calls = install_fake_fetch(monkeypatch, stock=stock)
    breadth = write_breadth(tmp_path / "breadth.csv", dates)
    spec = write_spec(tmp_path / "phase1-demo.signal.json")
    out_root = tmp_path / "out"

    rc = run(
        make_argv(tmp_path, spec, breadth, start=start, end=end, out_root=out_root)
    )
    assert rc == 0

    # 两次取数：个股（auto/auto）+ 指数（asset=index）；均 validate=False
    assert [call["code"] for call in calls] == [CODE, "sh000001"]
    assert calls[0]["asset"] == "auto"
    assert calls[0]["source"] == "auto"
    assert calls[0]["refresh"] is False
    assert calls[0]["validate"] is False
    assert calls[1]["asset"] == "index"
    assert calls[1]["validate"] is False

    out_dir = out_root / f"{CODE}_backtest"
    for name in ("report.md", "equity_curve.csv", "equity_curve.png"):
        assert (out_dir / name).is_file(), name

    text = (out_dir / "report.md").read_text(encoding="utf-8")
    expected_breadth_note = (
        f"本地 stock data 派生；覆盖 {dates.iloc[0]:%Y-%m-%d} ~ "
        f"{dates.iloc[-1]:%Y-%m-%d}；ST 按板块阈值近似排除（本地无 ST 字段）"
    )
    for token in (
        "策略名称：phase1-demo",
        "数据来源：",
        "baostock",
        f"数据来源：baostock（快照 {SNAPSHOT}）",
        "市场宽度表：",
        expected_breadth_note,
        "ST 按板块阈值近似排除",
        "演示未评估规则甲",
        "演示未评估规则乙",
        f"盘中止盈止损口径：{EXIT_RULES_NOTE}",
        "策略归类：",
        "归类依据：",
        "## 8. 策略规则与未评估项",
        "## 3. 成本假设",
        "入场时点：收盘",
        "出场时点：收盘",
        "预热：实际预热不足：19/60 个交易日",
        f"信号定义：{spec}",
    ):
        assert token in text, token

    # 归类依据：有完整平仓交易时写中位持仓（否则写无完整平仓交易）
    assert re.search(
        r"归类依据：中位持仓 [0-9]+(?:\.[0-9]+)? 个交易日"
        r"（阈值：短线≤5 / 中线≤60 / 长线>60）",
        text,
    ), text

    trade_match = re.search(r"成交笔数：(\d+)", text)
    assert trade_match is not None
    assert int(trade_match.group(1)) >= 1

    csv_path = out_dir / "equity_curve.csv"
    csv_text = csv_path.read_text(encoding="utf-8")
    assert csv_text.strip()
    curve = pd.read_csv(csv_path)
    assert not curve.empty
    last_equity = float(curve["equity"].iloc[-1])
    assert f"- 最终金额：{last_equity:,.2f} 元" in text

    printed = capsys.readouterr().out
    assert f"回测完成：{CODE}" in printed
    assert "策略归类：" in printed
    assert "report.md" in printed
    assert "equity_curve.csv" in printed
    assert "equity_curve.png" in printed


def test_pipeline_with_formula_builds_stage_and_uses_calibration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    formula_path = write_formula(tmp_path / "formula.json")
    spec = write_spec(tmp_path / "demo.signal.json", formula=str(formula_path))
    start, end = _default_range()
    calls = install_fake_fetch(monkeypatch)
    breadth = write_breadth(tmp_path / "breadth.csv")
    out_root = tmp_path / "out"

    rc = run(
        make_argv(
            tmp_path, spec, breadth, start=start, end=end, out_root=out_root
        )
    )
    assert rc == 0
    assert len(calls) == 2
    assert calls[0]["code"] == CODE
    assert calls[1]["code"] == "sh000001"
    assert calls[1]["asset"] == "index"

    loaded = load_formula(formula_path)
    assert loaded.calibration["index_code"] == "sh000001"
    assert calls[1]["code"] == loaded.calibration["index_code"]

    text = (out_root / f"{CODE}_backtest" / "report.md").read_text(encoding="utf-8")
    assert "策略名称：phase1-demo" in text
    assert "入场时点：收盘" in text
    assert "出场时点：收盘" in text
    assert "次日开盘" not in text


def test_pipeline_rejects_invalid_limit_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = install_fake_fetch(monkeypatch)
    breadth = write_breadth(tmp_path / "breadth.csv")
    spec = write_spec(tmp_path / "demo.signal.json")
    start, end = _default_range()
    with pytest.raises(ValueError, match="limit-threshold"):
        run(
            make_argv(
                tmp_path, spec, breadth, start=start, end=end,
                out_root=tmp_path / "out",
                extra=["--limit-threshold", "1.5"],
            )
        )
    assert calls == []


# --------------------------------------------------------------- 失败路径


def test_pipeline_rejects_cache_with_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """控制器裁定：cache + refresh 互斥，在调用数据源前由 pipeline 拒绝。"""
    calls = install_fake_fetch(monkeypatch)
    breadth = write_breadth(tmp_path / "breadth.csv")
    spec = write_spec(tmp_path / "demo.signal.json")
    start, end = _default_range()
    argv = make_argv(
        tmp_path, spec, breadth, start=start, end=end,
        out_root=tmp_path / "out",
        extra=["--data-source", "cache", "--refresh"],
    )
    with pytest.raises(
        ValueError, match="--refresh 不能与 --data-source cache 同时使用"
    ):
        run(argv)
    assert calls == []


def test_pipeline_breadth_out_of_range_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stock = make_stock_frame()
    dates = stock["date"]
    start, end = _default_range()
    install_fake_fetch(monkeypatch, stock=stock)
    spec = write_spec(tmp_path / "demo.signal.json")

    # 广度表截止早于 --end 超 7 天
    early = write_breadth(tmp_path / "breadth_early.csv", dates[:90])
    with pytest.raises(ValueError) as excinfo:
        run(
            make_argv(
                tmp_path, spec, early, start=start, end=end,
                out_root=tmp_path / "out_early",
            )
        )
    msg = str(excinfo.value)
    assert f"{dates[89]:%Y-%m-%d}" in msg
    assert "在线广度" in msg
    assert "bubble.breadth build" in msg

    # 广度表起点晚于 --start 超 7 天
    late = write_breadth(tmp_path / "breadth_late.csv", dates[30:])
    with pytest.raises(ValueError) as excinfo_late:
        run(
            make_argv(
                tmp_path, spec, late, start=start, end=end,
                out_root=tmp_path / "out_late",
            )
        )
    msg_late = str(excinfo_late.value)
    assert f"{dates[30]:%Y-%m-%d}" in msg_late
    assert "在线广度" in msg_late


def test_pipeline_short_data_raises_through_validate_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stock = make_stock_frame()
    dates = stock["date"]
    start, end = _default_range()
    short = stock.iloc[:90].reset_index(drop=True)
    calls = install_fake_fetch(monkeypatch, stock=short)
    breadth = write_breadth(tmp_path / "breadth.csv", dates)
    spec = write_spec(tmp_path / "demo.signal.json")

    with pytest.raises(ValueError, match="未覆盖请求区间"):
        run(
            make_argv(
                tmp_path, spec, breadth, start=start, end=end,
                out_root=tmp_path / "out",
            )
        )
    # 个股数据覆盖校验失败即中止，尚未取指数
    assert len(calls) == 1
    assert calls[0]["code"] == CODE


def test_pipeline_main_returns_2_on_value_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install_fake_fetch(monkeypatch, error=ValueError("boom"))
    breadth = write_breadth(tmp_path / "breadth.csv")
    spec = write_spec(tmp_path / "demo.signal.json")
    start, end = _default_range()

    rc = main(
        make_argv(
            tmp_path, spec, breadth, start=start, end=end,
            out_root=tmp_path / "out",
        )
    )
    assert rc == 2
    assert "错误：boom" in capsys.readouterr().err


def test_pipeline_cli_missing_required_args() -> None:
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


# ------------------------------------------------- Fix round 1：板块口径与公式口径


def test_pipeline_all_st_uses_st_board_when_board_not_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全区间 ``is_st=True`` 且未给 ``--board``：报告板块口径须为 ST / 5.00%。"""
    stock = make_stock_frame()
    stock["is_st"] = True
    start, end = _default_range()
    calls = install_fake_fetch(monkeypatch, stock=stock)
    breadth = write_breadth(tmp_path / "breadth.csv", stock["date"])
    spec = write_spec(tmp_path / "demo.signal.json")
    out_root = tmp_path / "out"

    rc = run(
        make_argv(
            tmp_path, spec, breadth, start=start, end=end, out_root=out_root
        )
    )
    assert rc == 0
    assert [call["code"] for call in calls] == [CODE, "sh000001"]

    text = (out_root / f"{CODE}_backtest" / "report.md").read_text(encoding="utf-8")
    assert "本次有效阈值 5.00%（板块 ST，来源：数据 is_st 全为 True）" in text
    assert "板块 main" not in text


def test_pipeline_mixed_st_keeps_inferred_board_and_prints_notice(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """混合 ST / 非 ST 且未给 ``--board``：保留代码前缀推断档并打印一行提示。"""
    stock = make_stock_frame()
    stock.loc[20:24, "is_st"] = True
    start, end = _default_range()
    install_fake_fetch(monkeypatch, stock=stock)
    breadth = write_breadth(tmp_path / "breadth.csv", stock["date"])
    spec = write_spec(tmp_path / "demo.signal.json")
    out_root = tmp_path / "out"

    rc = run(
        make_argv(
            tmp_path, spec, breadth, start=start, end=end, out_root=out_root
        )
    )
    assert rc == 0

    printed = capsys.readouterr().out
    assert "提示：" in printed
    assert "混合" in printed

    text = (out_root / f"{CODE}_backtest" / "report.md").read_text(encoding="utf-8")
    assert (
        "本次有效阈值 9.70%（板块 main，来源：数据 is_st + 代码前缀推断）" in text
    )


def test_pipeline_formula_uses_custom_calibration_index_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """指数代码须真正取自公式 ``calibration["index_code"]``（非默认值）。"""
    validate_calibration({"index_code": "sh000300"})
    formula_path = write_formula(
        tmp_path / "formula_csi300.json",
        calibration={"index_code": "sh000300"},
    )
    spec = write_spec(tmp_path / "demo.signal.json", formula=str(formula_path))
    loaded = load_formula(formula_path)
    assert loaded.calibration["index_code"] == "sh000300"

    start, end = _default_range()
    calls = install_fake_fetch(monkeypatch)
    breadth = write_breadth(tmp_path / "breadth.csv")
    out_root = tmp_path / "out"

    rc = run(
        make_argv(
            tmp_path, spec, breadth, start=start, end=end, out_root=out_root
        )
    )
    assert rc == 0
    assert [call["code"] for call in calls] == [CODE, "sh000300"]
    assert calls[1]["asset"] == "index"


def test_pipeline_index_code_flag_overrides_formula_calibration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--index-code`` 优先于公式口径 ``index_code``。"""
    formula_path = write_formula(
        tmp_path / "formula_csi300.json",
        calibration={"index_code": "sh000300"},
    )
    spec = write_spec(tmp_path / "demo.signal.json", formula=str(formula_path))
    start, end = _default_range()
    calls = install_fake_fetch(monkeypatch)
    breadth = write_breadth(tmp_path / "breadth.csv")
    out_root = tmp_path / "out"

    rc = run(
        make_argv(
            tmp_path, spec, breadth, start=start, end=end, out_root=out_root,
            extra=["--index-code", "sh000905"],
        )
    )
    assert rc == 0
    assert [call["code"] for call in calls] == [CODE, "sh000905"]
    assert calls[1]["asset"] == "index"


def test_pipeline_warmup_sufficient_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """实际预热行数 >= --warmup-bars 时报告写「已按 n 个交易日预热后裁剪」。"""
    start, end = _default_range()
    install_fake_fetch(monkeypatch)
    breadth = write_breadth(tmp_path / "breadth.csv")
    spec = write_spec(tmp_path / "demo.signal.json")
    out_root = tmp_path / "out"

    rc = run(
        make_argv(
            tmp_path, spec, breadth, start=start, end=end, out_root=out_root,
            extra=["--warmup-bars", "19"],
        )
    )
    assert rc == 0
    text = (out_root / f"{CODE}_backtest" / "report.md").read_text(encoding="utf-8")
    assert "预热：已按 19 个交易日预热后裁剪" in text


# ------------------------------------------------- Final fix wave（全分支审查）


def write_custom_spec(path: Path, **overrides: Any) -> Path:
    """以默认演示口径为底，按需覆盖字段的最小 SignalSpec 文件。"""
    payload: dict[str, Any] = {
        "name": "phase1-custom",
        "entry_timing": "收盘",
        "signal_depends_on_close": True,
        "entry": ["close > ma(close, 3)"],
        "exit": ["close < ma(close, 3)"],
        "stop_loss": [],
        "take_profit": {"condition": "close < 0", "price": "close * 1.1"},
        "stop_loss_price": "close * 0.9",
        "unevaluated_rules": [],
    }
    payload.update(overrides)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("code", "board"),
    [("sh.688981", "科创板"), ("sz.300750", "创业板")],
)
def test_pipeline_dotted_code_infers_board(
    code: str, board: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """带点号代码 sh.688981 / sz.300750 仍按前缀推断 科创板/创业板（20.00%）。"""
    start, end = _default_range()
    calls = install_fake_fetch(monkeypatch)
    breadth = write_breadth(tmp_path / "breadth.csv")
    spec = write_spec(tmp_path / "demo.signal.json")
    out_root = tmp_path / "out"
    argv = make_argv(
        tmp_path, spec, breadth, start=start, end=end, out_root=out_root
    )
    argv[0] = code

    rc = run(argv)
    assert rc == 0
    assert [call["code"] for call in calls] == [code, "sh000001"]

    text = (out_root / f"{code}_backtest" / "report.md").read_text(encoding="utf-8")
    assert (
        f"本次有效阈值 20.00%（板块 {board}，来源：数据 is_st + 代码前缀推断）"
        in text
    )
    assert "板块 main" not in text


def test_pipeline_warmup_note_uses_spec_required_lookback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ma(close,100) 需 100 根预热：默认 60 不足，取数起点与预热说明按 100 计。"""
    stock = make_stock_frame()  # 120 根，请求区间前仅 19 根
    start, end = _default_range()
    start_ts = pd.Timestamp(start)
    calls = install_fake_fetch(monkeypatch, stock=stock)
    breadth = write_breadth(tmp_path / "breadth.csv", stock["date"])
    spec = write_custom_spec(
        tmp_path / "deep.signal.json",
        entry=["close > ma(close, 100)"],
        exit=["close < ma(close, 100)"],
    )
    out_root = tmp_path / "out"

    rc = run(
        make_argv(tmp_path, spec, breadth, start=start, end=end, out_root=out_root)
    )
    assert rc == 0
    expected_ext = (start_ts - pd.Timedelta(days=200)).strftime("%Y%m%d")
    assert calls[0]["start"] == expected_ext
    text = (out_root / f"{CODE}_backtest" / "report.md").read_text(encoding="utf-8")
    assert "预热：实际预热不足：19/100 个交易日" in text


def test_pipeline_sufficient_warmup_with_deep_lookback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """实际预热 120 >= required 100：报告写实际预热根数，扩展取数按 200 天。"""
    stock = make_stock_frame(periods=240)
    dates = stock["date"]
    start_ts, end_ts = dates[120], dates[239]
    start, end = start_ts.strftime("%Y%m%d"), end_ts.strftime("%Y%m%d")
    calls = install_fake_fetch(monkeypatch, stock=stock)
    breadth = write_breadth(tmp_path / "breadth.csv", dates)
    spec = write_custom_spec(
        tmp_path / "deep.signal.json",
        entry=["close > ma(close, 100)"],
        exit=["close < ma(close, 100)"],
    )
    out_root = tmp_path / "out"

    rc = run(
        make_argv(tmp_path, spec, breadth, start=start, end=end, out_root=out_root)
    )
    assert rc == 0
    assert calls[0]["start"] == (start_ts - pd.Timedelta(days=200)).strftime(
        "%Y%m%d"
    )
    text = (out_root / f"{CODE}_backtest" / "report.md").read_text(encoding="utf-8")
    assert "预热：已按 120 个交易日预热后裁剪" in text


def test_pipeline_short_index_data_raises_with_code_and_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """指数数据未覆盖预热+请求区间 -> ValueError 点名指数代码与区间。"""
    stock = make_stock_frame()
    start, end = _default_range()
    expected_ext = (
        pd.Timestamp(start) - pd.Timedelta(days=120)
    ).strftime("%Y%m%d")
    short_index = make_index_frame(pd.bdate_range("2023-09-01", "2024-03-01"))
    calls = install_fake_fetch(monkeypatch, stock=stock, index=short_index)
    breadth = write_breadth(tmp_path / "breadth.csv", stock["date"])
    spec = write_spec(tmp_path / "demo.signal.json")

    with pytest.raises(ValueError) as excinfo:
        run(
            make_argv(
                tmp_path, spec, breadth, start=start, end=end,
                out_root=tmp_path / "out",
            )
        )
    msg = str(excinfo.value)
    assert "sh000001" in msg
    assert expected_ext in msg
    assert "未覆盖" in msg
    assert [call["code"] for call in calls] == [CODE, "sh000001"]


@pytest.mark.parametrize("bad_capital", ["0", "-1", "nan", "inf"])
def test_pipeline_rejects_invalid_initial_capital(
    bad_capital: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--initial-capital 非有限或 <= 0：入口抛 ValueError，不触达数据源。"""
    calls = install_fake_fetch(monkeypatch)
    breadth = write_breadth(tmp_path / "breadth.csv")
    spec = write_spec(tmp_path / "demo.signal.json")
    start, end = _default_range()
    with pytest.raises(ValueError, match="initial-capital"):
        run(
            make_argv(
                tmp_path, spec, breadth, start=start, end=end,
                out_root=tmp_path / "out",
                extra=["--initial-capital", bad_capital],
            )
        )
    assert calls == []


def test_pipeline_exit_rules_note_tailored_to_price_columns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """仅止盈价列：只声明盘中止盈；仅旧止损价列：声明其已弃用且不宣称盘中止盈。"""
    start, end = _default_range()
    install_fake_fetch(monkeypatch)
    breadth = write_breadth(tmp_path / "breadth.csv")

    tp_spec = write_custom_spec(
        tmp_path / "tp_only.signal.json", stop_loss_price=None
    )
    tp_out = tmp_path / "out_tp"
    assert run(
        make_argv(
            tmp_path, tp_spec, breadth, start=start, end=end, out_root=tp_out
        )
    ) == 0
    tp_text = (tp_out / f"{CODE}_backtest" / "report.md").read_text(encoding="utf-8")
    assert "盘中止盈 high>=take_profit_price 按 max(open,挂单价) 成交" in tp_text
    assert "无盘中价止损列，止损按收盘信号以当日收盘价卖出" in tp_text
    tp_note = next(
        line for line in tp_text.splitlines()
        if line.startswith("- 盘中止盈止损口径：")
    )
    assert "盘中止损" not in tp_note
    assert "止损优先" not in tp_text
    assert "stop_loss_price" not in tp_note

    sl_spec = write_custom_spec(
        tmp_path / "sl_only.signal.json",
        take_profit={"condition": "close < 0"},
    )
    sl_out = tmp_path / "out_sl"
    assert run(
        make_argv(
            tmp_path, sl_spec, breadth, start=start, end=end, out_root=sl_out
        )
    ) == 0
    sl_text = (sl_out / f"{CODE}_backtest" / "report.md").read_text(encoding="utf-8")
    sl_note = next(
        line for line in sl_text.splitlines()
        if line.startswith("- 盘中止盈止损口径：")
    )
    assert "stop_loss_price 已弃用，不执行盘中止损" in sl_note
    assert "无盘中止盈列" in sl_note
    assert "止损按收盘信号以当日收盘价卖出" in sl_note
    assert "止损优先" not in sl_text
    assert "盘中止损 low<=" not in sl_text
    assert "盘中止盈 high>=take_profit_price" not in sl_text
