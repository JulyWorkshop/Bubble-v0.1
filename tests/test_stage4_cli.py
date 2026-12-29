"""Task 6 离线测试：Stage 4 CLI（validate / stock-backtest / etf-backtest）。

全部使用 ``tmp_path`` 合成股票 / 指数 / 广度 / ETF 缓存；不读取真实 ``stock data/``、
``data/``，不联网，不写真实 ``output/``。覆盖：
- ``build_parser`` 恰好三个子命令、默认值、help；
- ``validate``：人类可读 / ``--json``、exit 0/2、相对错误路径、OSError、不写文件、无 traceback；
- ``stock-backtest``：端到端产物与 summary 一致、``--codes``、``--strict-nonfinite``、
  指数/广度可选路径、默认输出目录、覆盖保护（含受保护目录）、失败无半成品 / 保留旧输出；
- ``etf-backtest``：端到端、默认四只代码、净卖出 vs 持有期口径、错误与无半成品、覆盖保护；
- 通过 ``python -m bubble.stage4`` 子进程验证 ``__main__`` 的真实退出码。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

import pytest

import bubble.stage4.cli as cli_module
from bubble.stage4.cli import build_parser, main
from bubble.stage4.etf import run_etf_buy_hold
from bubble.stage4.report import write_etf_outputs
from bubble.stage4.schema import load_stage_file
from bubble.stage4.simulator import run_stock_simulation

REPO_ROOT = Path(__file__).resolve().parents[1]
DATES = ["2023-12-28", "2023-12-29", "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
ETF_DATES = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
ETF_DEFAULT_CODES = ["sh518880", "sh511010", "sh510300", "sh510880"]

STOCK_FILES = {
    "summary.json",
    "daily_equity.csv",
    "trades.csv",
    "candidates.csv",
    "positions.csv",
    "yearly.csv",
    "report.md",
}


# ---------------------------------------------------------------------------
# 合成数据与运行辅助
# ---------------------------------------------------------------------------


def _write_stock(
    data_dir: Path,
    code: str,
    closes: Sequence[float],
    *,
    dates: Sequence[str] | None = None,
) -> None:
    day_list = list(DATES[: len(closes)] if dates is None else dates)
    data_dir.mkdir(parents=True, exist_ok=True)
    rows: list[list[Any]] = []
    for i, close in enumerate(closes):
        close = float(close)
        prev = close if i == 0 else float(closes[i - 1])
        volume = 1_000_000.0
        rows.append([code, "测试股份", day_list[i], close, close, close, close, prev, volume, close * volume])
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


def _write_index(path: Path, dates: Sequence[str] = DATES, *, closes: Sequence[float] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    values = [3000.0 + i for i in range(len(dates))] if closes is None else list(closes)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "open", "high", "low", "close", "volume", "prev_close"])
        for i, (day, close) in enumerate(zip(dates, values)):
            prev = values[i - 1] if i > 0 else close
            writer.writerow([day, close, close, close, close, 1.0, prev])


def _write_breadth(path: Path, dates: Sequence[str] = DATES, *, ups: int = 2000, downs: int = 5) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "up_count", "limit_down_count", "total"])
        for day in dates:
            writer.writerow([day, int(ups), int(downs), int(ups) + int(downs)])


def _world(tmp_path: Path) -> dict[str, Path]:
    """两只合成股票 + 合成指数 / 广度。"""
    data_dir = tmp_path / "stock data"
    _write_stock(data_dir, "sh600000", [10.0, 10.2, 10.4, 9.6, 10.1, 10.0])
    _write_stock(data_dir, "sz000001", [5.0, 5.1, 5.2, 5.3, 5.4, 5.5])
    index_path = tmp_path / "index.csv"
    breadth_path = tmp_path / "breadth.csv"
    _write_index(index_path)
    _write_breadth(breadth_path)
    return {"data_dir": data_dir, "index_path": index_path, "breadth_path": breadth_path}


def _write_stage(path: Path, stage_id: str = "cli_demo", **overrides: Any) -> Path:
    data: dict[str, Any] = {
        "schema_version": 1,
        "stage_id": stage_id,
        "name": "CLI 演示策略",
        "description": "Task 6 CLI 合成数据测试用 stage",
        "open_condition": ["1 == 1"],
        "buy_condition": ["close > 0"],
        "stop_loss": ["close < entry_price * 0.97"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.5"},
        "take_profit": {"direction": "up", "price": "entry_price * 2.0"},
    }
    data.update(overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _write_etf_cache(cache_dir: Path, code: str, dates: Sequence[str], closes: Sequence[float]) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{code}.csv"
    lines = ["date,open,high,low,close,prev_close,volume,amount"]
    for i, (day, close) in enumerate(zip(dates, closes)):
        prev = closes[i - 1] if i > 0 else close
        volume = 1_000_000.0
        lines.append(f"{day},{close},{close},{close},{close},{prev},{volume},{close * volume}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _etf_cache(tmp_path: Path, codes: Sequence[str] | None = None) -> Path:
    cache_dir = tmp_path / "etf_cache"
    default_closes = {
        "sh518880": [2.40, 2.50, 2.30, 2.60],
        "sh511010": [92.0, 92.5, 93.0, 93.5],
        "sh510300": [1.90, 1.95, 2.00, 2.10],
        "sh510880": [1.03, 1.05, 1.02, 1.08],
    }
    for code in list(ETF_DEFAULT_CODES if codes is None else codes):
        closes = default_closes.get(code, [2.0, 2.1, 2.2, 2.3])
        _write_etf_cache(cache_dir, code, ETF_DATES, closes)
    return cache_dir


def _run(capsys: pytest.CaptureFixture[str], argv: Sequence[str]) -> tuple[int, str, str]:
    rc = main(list(argv))
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def _snapshot(root: Path) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        key = str(path.relative_to(root))
        result[key] = path.read_bytes() if path.is_file() else b"<dir>"
    return result


def _hidden_entries(root: Path) -> list[str]:
    return [p.name for p in root.iterdir() if p.name.startswith(".")]


def _stock_argv(
    world: dict[str, Path],
    stage: Path,
    out: Path | None,
    *extra: str,
    start: str = "20231228",
    end: str = "20240105",
    capital: str = "100000",
) -> list[str]:
    argv = [
        "stock-backtest",
        "--stage",
        str(stage),
        "--start",
        start,
        "--end",
        end,
        "--capital",
        capital,
        "--data-dir",
        str(world["data_dir"]),
        "--index-path",
        str(world["index_path"]),
        "--breadth-path",
        str(world["breadth_path"]),
    ]
    if out is not None:
        argv += ["--out", str(out)]
    argv += list(extra)
    return argv


def _etf_argv(
    cache: Path,
    out: Path | None,
    *extra: str,
    codes: str | None = None,
    start: str = "20240102",
    end: str = "20240105",
    capital: str = "100000",
) -> list[str]:
    argv = [
        "etf-backtest",
        "--start",
        start,
        "--end",
        end,
        "--capital",
        capital,
        "--etf-cache-dir",
        str(cache),
    ]
    if codes is not None:
        argv += ["--codes", codes]
    if out is not None:
        argv += ["--out", str(out)]
    argv += list(extra)
    return argv


def _run_module(args: Sequence[str], *, cwd: Path | None = None, timeout: int = 240) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "bubble.stage4", *args],
        cwd=str(cwd if cwd is not None else REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
    )


# ---------------------------------------------------------------------------
# build_parser / help
# ---------------------------------------------------------------------------


def test_parser_has_exactly_three_subcommands_and_expected_defaults() -> None:
    parser = build_parser()
    assert isinstance(parser, argparse.ArgumentParser)
    sub_actions = [action for action in parser._actions if isinstance(action, argparse._SubParsersAction)]
    assert len(sub_actions) == 1
    assert set(sub_actions[0].choices) == {"validate", "stock-backtest", "etf-backtest"}

    stock = parser.parse_args(["stock-backtest", "--stage", "x.stage.json"])
    assert stock.command == "stock-backtest"
    assert stock.stage == "x.stage.json"
    assert stock.start == "20100104"
    assert stock.end == "20250331"
    assert stock.capital == 100000.0
    assert stock.out is None
    assert stock.codes is None
    assert stock.strict_nonfinite is False
    assert stock.overwrite is False
    assert stock.data_dir is None
    assert stock.index_path is None
    assert stock.breadth_path is None

    etf = parser.parse_args(["etf-backtest"])
    assert etf.command == "etf-backtest"
    assert etf.codes == "518880,511010,510300,510880"
    assert etf.start == "20140102"
    assert etf.end == "20250331"
    assert etf.capital == 100000.0
    assert etf.out is None
    assert etf.overwrite is False
    assert etf.etf_cache_dir is None

    validate = parser.parse_args(["validate", "x.stage.json"])
    assert validate.command == "validate"
    assert validate.stage == "x.stage.json"
    assert validate.json is False
    assert parser.parse_args(["validate", "x.stage.json", "--json"]).json is True
    assert parser.parse_args(["validate", "--json", "x.stage.json"]).json is True

    # 可选 flags 可用且默认不被破坏
    custom = parser.parse_args(
        [
            "stock-backtest",
            "--stage",
            "x.stage.json",
            "--codes",
            "600000,000001",
            "--out",
            "tmp_out",
            "--overwrite",
            "--strict-nonfinite",
            "--data-dir",
            "stocks",
            "--index-path",
            "index.csv",
            "--breadth-path",
            "breadth.csv",
        ]
    )
    assert custom.codes == "600000,000001"
    assert custom.out == "tmp_out"
    assert custom.overwrite is True and custom.strict_nonfinite is True
    assert custom.data_dir == "stocks" and custom.index_path == "index.csv" and custom.breadth_path == "breadth.csv"


def test_help_in_process_and_subprocess(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["--help"])
    assert excinfo.value.code == 0
    top = capsys.readouterr()
    assert "usage:" in top.out.lower()
    for token in ("validate", "stock-backtest", "etf-backtest"):
        assert token in top.out
    assert "Traceback" not in top.out + top.err

    for subcommand, extra_tokens in (
        ("validate", ["--json", "STAGE_PATH"]),
        ("stock-backtest", ["--stage", "--codes", "--overwrite", "--strict-nonfinite", "--data-dir", "--index-path", "--breadth-path"]),
        ("etf-backtest", ["--codes", "--etf-cache-dir", "--overwrite"]),
    ):
        with pytest.raises(SystemExit) as sub_exc:
            main([subcommand, "--help"])
        assert sub_exc.value.code == 0
        text = capsys.readouterr().out
        for token in extra_tokens:
            assert token in text, f"{subcommand} --help 缺少 {token}"

    with pytest.raises(SystemExit) as empty_exc:
        main([])
    assert empty_exc.value.code == 2
    capsys.readouterr()

    proc = _run_module(["--help"])
    assert proc.returncode == 0
    for token in ("validate", "stock-backtest", "etf-backtest"):
        assert token in proc.stdout
    assert "Traceback" not in proc.stdout + proc.stderr

    # 不存在 overview / paper / permanent 等子命令
    proc_bad = _run_module(["overview"])
    assert proc_bad.returncode == 2
    assert "Traceback" not in proc_bad.stdout + proc_bad.stderr
    assert "usage:" in proc_bad.stderr.lower()
    proc_bad2 = _run_module(["paper"])
    assert proc_bad2.returncode == 2
    assert "Traceback" not in proc_bad2.stdout + proc_bad2.stderr


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------


def test_validate_valid_human_and_json_no_writes(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    monkeypatch.chdir(tmp_path)
    before = _snapshot(tmp_path)

    rc, out, err = _run(capsys, ["validate", str(stage)])
    assert rc == 0
    assert err == ""
    assert "校验通过" in out
    assert "cli_demo" in out and "CLI 演示策略" in out
    assert "Traceback" not in out + err
    assert _snapshot(tmp_path) == before
    assert not (tmp_path / "output").exists()

    rc, out, err = _run(capsys, ["validate", str(stage), "--json"])
    assert rc == 0
    assert err == ""
    payload = json.loads(out)
    assert payload == {"ok": True, "stage_id": "cli_demo", "errors": [], "warnings": []}
    assert _snapshot(tmp_path) == before
    assert not (tmp_path / "output").exists()

    # 非法 stage 的 validate 也不得写文件
    bad = _write_stage(tmp_path / "bad_demo.stage.json", "bad_demo", name="", entry_timing="收盘")
    before_bad = _snapshot(tmp_path)
    rc, out, err = _run(capsys, ["validate", str(bad), "--json"])
    assert rc == 2
    assert _snapshot(tmp_path) == before_bad
    assert not (tmp_path / "output").exists()


def test_validate_invalid_human_and_json_relative_paths(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    stage = _write_stage(
        tmp_path / "bad_demo.stage.json",
        "bad_demo",
        name="",
        entry_timing="收盘",
        buy_condition=["close > 0", "entry_price > 0"],
    )
    before = _snapshot(tmp_path)

    rc, out, err = _run(capsys, ["validate", str(stage)])
    assert rc == 2
    assert out == ""
    assert err.startswith("错误：")
    for token in ("Stage v2 校验失败", "name", "entry_timing", "buy_condition[1]", "entry_price"):
        assert token in err, f"stderr 缺少 {token}"
    assert "Traceback" not in out + err
    assert _snapshot(tmp_path) == before

    rc, out, err = _run(capsys, ["validate", str(stage), "--json"])
    assert rc == 2
    assert "错误：" in err
    assert "Traceback" not in out + err
    payload = json.loads(out)
    assert set(payload) == {"ok", "stage_id", "errors", "warnings"}
    assert payload["ok"] is False
    assert payload["stage_id"] == "bad_demo"
    assert payload["warnings"] == []
    assert isinstance(payload["errors"], list) and payload["errors"]
    for error in payload["errors"]:
        assert set(error) == {"path", "message"}
        assert isinstance(error["path"], str) and error["path"]
        assert isinstance(error["message"], str) and error["message"]
        # 错误路径是相对 JSON 路径，不含 tmp 路径
        assert str(tmp_path) not in error["path"]
        assert not error["path"].startswith(("/", "\\"))
        assert not re.match(r"^[A-Za-z]:", error["path"])
    paths = [error["path"] for error in payload["errors"]]
    assert "name" in paths
    assert "entry_timing" in paths
    assert "buy_condition[1]" in paths
    assert _snapshot(tmp_path) == before


def test_validate_json_syntax_error_missing_file_and_wrong_extension(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # JSON 语法错误：path="$"，stage_id=None
    syntax = tmp_path / "syntax.stage.json"
    syntax.write_text("{ this is not json", encoding="utf-8")
    before = _snapshot(tmp_path)
    rc, out, err = _run(capsys, ["validate", str(syntax), "--json"])
    assert rc == 2
    assert "错误：" in err and "Traceback" not in out + err
    payload = json.loads(out)
    assert payload["ok"] is False and payload["stage_id"] is None
    assert payload["errors"][0]["path"] == "$"
    assert payload["warnings"] == []
    assert _snapshot(tmp_path) == before

    # 文件名与 stage_id 不一致 -> 相对路径 stage_id
    mismatch = _write_stage(tmp_path / "other.stage.json", "cli_demo")
    before_mismatch = _snapshot(tmp_path)
    rc, out, err = _run(capsys, ["validate", str(mismatch), "--json"])
    assert rc == 2
    payload = json.loads(out)
    assert payload["ok"] is False and payload["stage_id"] == "cli_demo"
    assert [e["path"] for e in payload["errors"]] == ["stage_id"]
    assert _snapshot(tmp_path) == before_mismatch

    # 不存在的文件：OSError -> exit 2，JSON 仍输出机器可读错误，无 traceback
    missing = tmp_path / "missing.stage.json"
    rc, out, err = _run(capsys, ["validate", str(missing), "--json"])
    assert rc == 2
    assert "错误：" in err and "Traceback" not in out + err
    payload = json.loads(out)
    assert set(payload) == {"ok", "stage_id", "errors", "warnings"}
    assert payload["ok"] is False and payload["stage_id"] is None and payload["warnings"] == []
    assert payload["errors"][0]["path"] == "$"
    assert str(missing) in payload["errors"][0]["message"]
    assert str(missing) in err

    rc, out, err = _run(capsys, ["validate", str(missing)])
    assert rc == 2 and out == ""
    assert err.startswith("错误：") and str(missing) in err and "Traceback" not in err

    # 扩展名不是 .stage.json -> schema 的 $ 根错误，不读取内容
    wrong_ext = tmp_path / "foo.json"
    wrong_ext.write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
    before_wrong_ext = _snapshot(tmp_path)
    rc, out, err = _run(capsys, ["validate", str(wrong_ext), "--json"])
    assert rc == 2
    payload = json.loads(out)
    assert payload["ok"] is False
    assert payload["errors"][0]["path"] == "$"
    assert ".stage.json" in payload["errors"][0]["message"]
    assert _snapshot(tmp_path) == before_wrong_ext


def test_validate_unexpected_exception_still_no_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    stage = _write_stage(tmp_path / "cli_demo.stage.json")

    def boom(_path: Any) -> Any:
        raise RuntimeError("模拟校验内部异常")

    monkeypatch.setattr(cli_module, "load_stage_file", boom)
    rc, out, err = _run(capsys, ["validate", str(stage)])
    assert rc == 2
    assert err.startswith("错误：") and "模拟校验内部异常" in err
    assert "Traceback" not in out + err

    rc, out, err = _run(capsys, ["validate", str(stage), "--json"])
    assert rc == 2
    payload = json.loads(out)
    assert payload["ok"] is False and payload["errors"][0]["path"] == "$"
    assert "模拟校验内部异常" in payload["errors"][0]["message"]
    assert "Traceback" not in out + err


def test_validate_deeply_nested_json_no_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """极深 JSON 嵌套：validate 仍 exit 2、给机器可读 JSON（path=$）、无 traceback、不写文件。"""
    deep = tmp_path / "deep.stage.json"
    depth = 2500
    deep.write_text('{"a":' * depth + "1" + "}" * depth, encoding="utf-8")
    before = _snapshot(tmp_path)
    rc, out, err = _run(capsys, ["validate", str(deep), "--json"])
    assert rc == 2
    assert "错误：" in err and "Traceback" not in out + err
    payload = json.loads(out)
    assert set(payload) == {"ok", "stage_id", "errors", "warnings"}
    assert payload["ok"] is False and payload["stage_id"] is None and payload["warnings"] == []
    assert payload["errors"][0]["path"] == "$"
    assert isinstance(payload["errors"][0]["message"], str) and payload["errors"][0]["message"]
    assert _snapshot(tmp_path) == before

    rc, out, err = _run(capsys, ["validate", str(deep)])
    assert rc == 2 and out == ""
    assert err.startswith("错误：") and "Traceback" not in err
    assert _snapshot(tmp_path) == before


# ---------------------------------------------------------------------------
# stock-backtest
# ---------------------------------------------------------------------------


def test_stock_backtest_end_to_end_matches_simulator(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    out = tmp_path / "out"
    argv = _stock_argv(world, stage, out)

    rc, stdout, stderr = _run(capsys, argv)
    assert rc == 0
    assert stderr == ""
    assert "Traceback" not in stdout + stderr
    assert {p.name for p in out.iterdir()} == STOCK_FILES
    assert not any(p.name.startswith(".") for p in out.iterdir())
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith(".out")]

    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    expected = run_stock_simulation(
        load_stage_file(stage),
        start="2023-12-28",
        end="2024-01-05",
        initial_capital=100000.0,
        data_dir=world["data_dir"],
        index_path=world["index_path"],
        breadth_path=world["breadth_path"],
    )
    assert summary == expected.summary
    assert summary["stage_id"] == "cli_demo"
    assert summary["counts"]["buys"] == 3
    assert summary["counts"]["sells"] == 1
    assert summary["counts"]["nonfinite_events"] == 0
    metrics = summary["metrics"]
    assert summary["start_date"] == "2023-12-28" and summary["end_date"] == "2024-01-05"

    # CSV 行数与直接模拟一致
    def _rows(name: str) -> int:
        with open(out / name, encoding="utf-8", newline="") as handle:
            return sum(1 for _ in csv.DictReader(handle))

    assert _rows("daily_equity.csv") == len(expected.daily) == 6
    assert _rows("trades.csv") == len(expected.trades) == 4
    assert _rows("candidates.csv") == len(expected.candidates) == 3
    assert _rows("positions.csv") == len(expected.positions) == 2
    assert _rows("yearly.csv") == len(summary["yearly"]) == 2

    # 中文 stdout 摘要：stage / 日期 / 股票 / 候选与成交 / 权益 / 收益 / MDD / 非有限 / 文件
    for token in (
        "cli_demo",
        "CLI 演示策略",
        "2023-12-28",
        "2024-01-05",
        "参与股票",
        "范围",
        "全市场口径",
        "候选",
        "买入",
        "卖出",
        "期末权益",
        "总收益",
        "年化收益",
        "最大回撤",
        "非有限",
        "输出目录",
        str(out),
    ):
        assert token in stdout, f"stdout 缺少 {token!r}"
    assert f"{metrics['final_equity']:.2f}" in stdout
    assert f"{metrics['total_return'] * 100:.2f}%" in stdout
    assert f"{metrics['max_drawdown'] * 100:.2f}%" in stdout
    for filename in STOCK_FILES:
        assert filename in stdout, f"stdout 文件清单缺少 {filename}"
    assert "K 线分" in stdout and "K线分" in stdout and "未验证" in stdout
    assert "不构成收益承诺" in stdout

    report_md = (out / "report.md").read_text(encoding="utf-8")
    assert "cli_demo" in report_md and "CLI 演示策略" in report_md
    assert "样本内" in report_md and "未验证" in report_md
    assert "# Stage 4 选股回测报告" in report_md
    assert "| 范围 | 全市场口径" in report_md


def test_stock_backtest_respects_codes_and_date_formats(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    out = tmp_path / "out"
    argv = _stock_argv(world, stage, out, "--codes", " sz000001 ", start="2023-12-28", end="2024-01-05")
    rc, stdout, stderr = _run(capsys, argv)
    assert rc == 0, stderr
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["data_summary"]["stocks_in_universe"] == 1
    assert summary["data_summary"]["stocks_simulated"] == 1
    assert summary["counts"]["buys"] == 1
    assert summary["counts"]["sells"] == 0
    with open(out / "candidates.csv", encoding="utf-8", newline="") as handle:
        candidate_rows = list(csv.DictReader(handle))
    assert candidate_rows and {row["code"] for row in candidate_rows} == {"sz000001"}
    with open(out / "trades.csv", encoding="utf-8", newline="") as handle:
        trade_rows = list(csv.DictReader(handle))
    assert trade_rows and {row["code"] for row in trade_rows} == {"sz000001"}
    assert "sh600000" not in stdout
    # 子集口径：stdout 与 report.md 明示“非全市场、仅代表该子集”，不宣称全市场
    assert "非全市场" in stdout and "子集" in stdout and "1 只指定" in stdout
    assert "全市场口径" not in stdout
    subset_md = (out / "report.md").read_text(encoding="utf-8")
    assert "| 范围 | `--codes` 子集" in subset_md
    assert "非全市场" in subset_md and "仅代表该子集" in subset_md and "sz000001" in subset_md
    assert "| 范围 | 全市场口径" not in subset_md
    # summary.json 不新增 subset/codes 字段（仍严格 = result.summary）
    assert "subset" not in summary and "codes" not in summary

    # 不存在的代码：数据层 ValueError -> exit 2，无输出目录，无 traceback
    out_bad = tmp_path / "out_bad"
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, out_bad, "--codes", "sz999999"))
    assert rc == 2
    assert stdout == ""
    assert "错误：" in stderr and "sz999999" in stderr
    assert "Traceback" not in stderr
    assert not out_bad.exists()


def test_stock_backtest_index_breadth_optional_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world = _world(tmp_path)
    stage = _write_stage(
        tmp_path / "cli_ext.stage.json",
        "cli_ext",
        open_condition=["market_close > ma(market_close, 2)", "up_count >= 1000"],
    )
    out = tmp_path / "out"
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, out))
    assert rc == 0, stderr
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["data_summary"]["require_index"] is True
    assert summary["data_summary"]["require_breadth"] is True
    assert summary["data_summary"]["breadth_note"]
    assert any("旧固定阈值" in warning for warning in summary["warnings"])
    assert summary["counts"]["buys"] >= 1
    assert any("旧固定阈值" in line for line in stdout.splitlines())

    # 缺指数文件：错误应含路径与中文，退出 2，不产生输出
    out_bad = tmp_path / "out_bad"
    argv_bad = [
        "stock-backtest",
        "--stage",
        str(stage),
        "--start",
        "20231228",
        "--end",
        "20240105",
        "--capital",
        "100000",
        "--out",
        str(out_bad),
        "--data-dir",
        str(world["data_dir"]),
        "--index-path",
        str(tmp_path / "missing_index.csv"),
        "--breadth-path",
        str(world["breadth_path"]),
    ]
    rc, stdout, stderr = _run(capsys, argv_bad)
    assert rc == 2
    assert stdout == ""
    assert "错误：" in stderr and "missing_index.csv" in stderr
    assert "Traceback" not in stderr
    assert not out_bad.exists()


def test_stock_backtest_strict_nonfinite_flag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world = _world(tmp_path)
    stage = _write_stage(
        tmp_path / "cli_nf.stage.json",
        "cli_nf",
        open_condition=["1 / (close - close) > 0"],
    )
    out = tmp_path / "out"
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, out))
    assert rc == 0, stderr
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["counts"]["nonfinite_events"] == 12
    assert summary["strict_nonfinite"] is False
    assert summary["nonfinite_by_rule"]["open_condition[0]"] == 12
    assert summary["warnings"]
    assert "非有限" in stdout and "12" in stdout
    assert any(warning in stdout for warning in summary["warnings"])

    out_strict = tmp_path / "out_strict"
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, out_strict, "--strict-nonfinite"))
    assert rc == 2
    assert stdout == ""
    assert "错误：" in stderr and "strict_nonfinite" in stderr and "非有限" in stderr
    assert "Traceback" not in stderr
    assert not out_strict.exists()
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith(".out_strict")]


def test_stock_backtest_out_exists_and_overwrite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    out = tmp_path / "out"
    out.mkdir()
    (out / "sentinel.txt").write_text("old", encoding="utf-8")

    # 已存在（非空）目录、无 --overwrite：拒绝，旧内容字节不变，不新增文件
    before = _snapshot(out)
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, out))
    assert rc == 2
    assert stdout == ""
    assert "错误：" in stderr and "已存在" in stderr and "--overwrite" in stderr
    assert "Traceback" not in stderr
    assert _snapshot(out) == before

    # --overwrite：整体替换为完整新输出（旧 sentinel 不残留）
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, out, "--overwrite"))
    assert rc == 0, stderr
    assert {p.name for p in out.iterdir()} == STOCK_FILES
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith(".out")]

    # 空目录：无 --overwrite 也拒绝（CLI 约定 --out 必须是新路径），--overwrite 可写
    empty = tmp_path / "empty_out"
    empty.mkdir()
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, empty))
    assert rc == 2 and list(empty.iterdir()) == []
    assert "已存在" in stderr and "--overwrite" in stderr
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, empty, "--overwrite"))
    assert rc == 0, stderr
    assert {p.name for p in empty.iterdir()} == STOCK_FILES

    # 目标是已存在文件：无论是否 --overwrite 都拒绝，且文件不被破坏
    target = tmp_path / "target_file"
    target.write_text("keep-me", encoding="utf-8")
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, target))
    assert rc == 2 and target.read_text(encoding="utf-8") == "keep-me"
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, target, "--overwrite"))
    assert rc == 2 and target.read_text(encoding="utf-8") == "keep-me"
    assert "错误：" in stderr and "--overwrite" not in stderr


def test_stock_backtest_overwrite_guard_protects_data_and_workspace(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """--overwrite 不得覆盖只读数据目录 / 工作区根 / 受保护目录（用假工作区验证，绝不触碰真实工作区）。"""
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    fake_ws = tmp_path / "fake_ws"
    (fake_ws / "stock data").mkdir(parents=True)
    (fake_ws / "data").mkdir()
    (fake_ws / "output").mkdir()
    (fake_ws / "bubble").mkdir()
    (fake_ws / "stock data" / "keep.csv").write_text("data-keep", encoding="utf-8")
    (fake_ws / "data" / "keep.csv").write_text("data-keep2", encoding="utf-8")
    (fake_ws / "output" / "old.txt").write_text("output-keep", encoding="utf-8")
    (fake_ws / "bubble" / "keep.py").write_text("# keep", encoding="utf-8")
    monkeypatch.setattr(cli_module, "_WORKSPACE_ROOT", fake_ws)

    # 只读数据目录内：即使新路径 / 带 --overwrite 也拒绝（不写数据目录）
    for target in (fake_ws / "stock data" / "newout", fake_ws / "data" / "newout", fake_ws / "data"):
        before = _snapshot(fake_ws)
        rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, target, "--overwrite"))
        assert rc == 2, (target, stderr)
        assert stdout == ""
        assert "错误：" in stderr and ("只读" in stderr or "数据目录" in stderr)
        assert "Traceback" not in stderr
        assert _snapshot(fake_ws) == before

    # 工作区根 / 受保护目录 / 其上级：--overwrite 拒绝，内容不变
    for target in (fake_ws, fake_ws / "output", fake_ws / "bubble", fake_ws / "data" / ".."):
        before = _snapshot(fake_ws)
        rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, target, "--overwrite"))
        assert rc == 2, (target, stderr)
        assert stdout == ""
        assert "错误：" in stderr and "安全" in stderr
        assert "Traceback" not in stderr
        assert _snapshot(fake_ws) == before

    # 证据：受保护内容原样保留
    assert (fake_ws / "stock data" / "keep.csv").read_text(encoding="utf-8") == "data-keep"
    assert (fake_ws / "output" / "old.txt").read_text(encoding="utf-8") == "output-keep"
    assert (fake_ws / "bubble" / "keep.py").read_text(encoding="utf-8") == "# keep"

    # 假工作区之外的普通目录 --overwrite 正常
    ok_out = tmp_path / "ok_out"
    ok_out.mkdir()
    (ok_out / "old.txt").write_text("replace-me", encoding="utf-8")
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, ok_out, "--overwrite"))
    assert rc == 0, stderr
    assert {p.name for p in ok_out.iterdir()} == STOCK_FILES

    # 空字符串 --out 一律拒绝
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, None, "--out", ""))
    assert rc == 2 and "错误：" in stderr and "Traceback" not in stderr


def test_stock_backtest_guard_nested_source_dirs_and_output_roots(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review I-1：嵌套源码/文档/配置目录、共享 output 根一律拒绝（无论 --overwrite、是否存在）；
    只允许 output/stage4/<严格子目录> 或工作区外临时目录。用假工作区验证，不触碰真实工作区。"""
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    fake_ws = tmp_path / "fake_ws"
    files = {
        "bubble/stage4/report.py": "# keep bubble\n",
        "docs/superpowers/plan.md": "keep docs",
        "tests/__pycache__/keep.pyc": "keep pyc",
        "tests/test_keep.py": "keep test",
        "stages/generated/examples/demo.stage.json": "keep stage",
        "skills/bubble-stage-author/SKILL.md": "keep skill",
        "config/risk_rules.json": "keep config",
        "output/old_report/report.md": "keep old output",
        "output/stage4/old_run/sentinel.txt": "keep old run",
        "stock data/keep.csv": "keep data",
    }
    for relative, content in files.items():
        target_file = fake_ws / relative
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(content, encoding="utf-8")
    monkeypatch.setattr(cli_module, "_WORKSPACE_ROOT", fake_ws)

    protected_targets = [
        fake_ws / "bubble" / "newdir",                       # 新建源码子目录（无 overwrite 也拒绝）
        fake_ws / "bubble" / "stage4" / "newsub",            # 嵌套源码目录（已存在 tree 下新目录）
        fake_ws / "docs" / "superpowers",                    # 已存在嵌套文档目录
        fake_ws / "docs" / "superpowers" / "newsub",         # 新建文档子目录
        fake_ws / "tests" / "__pycache__",                   # 嵌套缓存目录
        fake_ws / "tests" / "newdir",
        fake_ws / "stages" / "generated" / "examples",       # 示例 stage 目录
        fake_ws / "skills" / "bubble-stage-author",          # Skill 目录
        fake_ws / "config" / "sub",
        fake_ws / "output",                                  # 共享输出根
        fake_ws / "output" / "stage4",                       # 共享输出根
        fake_ws / "output" / "old_report",                   # output 下非 stage4 目录
        fake_ws / "output" / "stage4" / "..",                # 解析为 output
        fake_ws / "bubble" / "stage4" / ".." / ".." / "docs",  # 解析为 docs
        fake_ws / "stock data",                              # 只读数据目录
        fake_ws,                                             # 工作区根
    ]
    for target in protected_targets:
        for extra in ((), ("--overwrite",)):
            before = _snapshot(fake_ws)
            rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, target, *extra))
            assert rc == 2, (target, extra, stdout, stderr)
            assert stdout == ""
            assert "错误：" in stderr and "Traceback" not in stderr
            assert ("安全" in stderr) or ("只读" in stderr), (target, stderr)
            assert _snapshot(fake_ws) == before, (target, extra)
            assert _hidden_entries(fake_ws) == []
    # 受保护内容原样保留（嵌套 + 根）
    for relative, content in files.items():
        assert (fake_ws / relative).read_text(encoding="utf-8") == content, relative

    # 唯一允许的工作区内位置：output/stage4/<严格子目录>（新目录；无 --overwrite）
    allowed_new = fake_ws / "output" / "stage4" / "new_run"
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, allowed_new))
    assert rc == 0, stderr
    assert {p.name for p in allowed_new.iterdir()} == STOCK_FILES
    assert "全市场口径" in stdout
    assert not [p.name for p in (fake_ws / "output" / "stage4").iterdir() if p.name.startswith(".")]

    # 同目录再次无 --overwrite：拒绝且旧输出逐字节不变
    before = _snapshot(allowed_new)
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, allowed_new))
    assert rc == 2 and stdout == ""
    assert "已存在" in stderr and "--overwrite" in stderr and "Traceback" not in stderr
    assert _snapshot(allowed_new) == before

    # --overwrite：整体替换 output/stage4/<子目录> 成功，无隐藏残留
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, allowed_new, "--overwrite"))
    assert rc == 0, stderr
    assert {p.name for p in allowed_new.iterdir()} == STOCK_FILES
    assert not [p.name for p in (fake_ws / "output" / "stage4").iterdir() if p.name.startswith(".")]

    # 已有 output/stage4/old_run：无 overwrite 拒绝（sentinel 保留）；--overwrite 整体替换（sentinel 移除）
    old_run = fake_ws / "output" / "stage4" / "old_run"
    before = _snapshot(old_run)
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, old_run))
    assert rc == 2 and _snapshot(old_run) == before
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, old_run, "--overwrite"))
    assert rc == 0, stderr
    assert {p.name for p in old_run.iterdir()} == STOCK_FILES
    assert not (old_run / "sentinel.txt").exists()
    assert not [p.name for p in (fake_ws / "output" / "stage4").iterdir() if p.name.startswith(".")]

    # 工作区外临时目录（如 pytest tmp_path / 系统临时目录）仍允许，保持测试与显式 --out 可用
    outside = tmp_path / "outside_out"
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, outside))
    assert rc == 0, stderr
    assert {p.name for p in outside.iterdir()} == STOCK_FILES


def test_stock_backtest_overwrite_commit_failure_rolls_back_old_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """M-3：--overwrite 提交（staging→out rename）失败时回滚旧目录、清理 staging、exit 2、无隐藏残留。"""
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    out = tmp_path / "out"
    out.mkdir()
    (out / "sentinel.txt").write_text("old", encoding="utf-8")
    (out / "summary.json").write_text("old-summary", encoding="utf-8")
    before = _snapshot(out)

    real_rename = os.rename
    calls = {"n": 0}

    def flaky_rename(src: Any, dst: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:  # 1: old→backup；2: staging→out 模拟失败；3: backup→out 回滚
            raise OSError("模拟提交失败")
        return real_rename(src, dst)

    monkeypatch.setattr(cli_module.os, "rename", flaky_rename)
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, out, "--overwrite"))
    assert rc == 2
    assert stdout == ""
    assert "错误：" in stderr and "模拟提交失败" in stderr and "Traceback" not in stderr
    assert calls["n"] == 3
    assert _snapshot(out) == before  # 旧输出回滚成功（旧 summary.json / sentinel 字节不变）
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []  # staging / backup 均清理


def test_stock_backtest_parameter_errors_exit_2_without_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    out = tmp_path / "out"
    cases = [
        (["--start", "2024-13-99"], "--start"),
        (["--start", "20240105", "--end", "20240102"], "不能晚于"),
        (["--start", "20230101"], "覆盖"),
        (["--capital", "0"], "capital"),
        (["--capital", "-5"], "capital"),
        (["--capital", "nan"], "capital"),
        (["--capital", "inf"], "capital"),
        (["--codes", " , "], "codes"),
    ]
    for extra, expected in cases:
        argv = [
            "stock-backtest",
            "--stage",
            str(stage),
            "--start",
            "20231228",
            "--end",
            "20240105",
            "--capital",
            "100000",
            "--out",
            str(out),
            "--data-dir",
            str(world["data_dir"]),
            "--index-path",
            str(world["index_path"]),
            "--breadth-path",
            str(world["breadth_path"]),
            *extra,
        ]
        rc, stdout, stderr = _run(capsys, argv)
        assert rc == 2, (extra, stdout, stderr)
        assert stdout == ""
        assert "错误：" in stderr and expected.lower() in stderr.lower(), (extra, stderr)
        assert "Traceback" not in stderr
        assert not out.exists(), extra
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith(".out")]

    # 非数值 --capital 由 argparse 报错：子进程退出码 2，无 traceback
    proc = _run_module(
        [
            "stock-backtest",
            "--stage",
            str(stage),
            "--capital",
            "abc",
            "--out",
            str(out),
            "--data-dir",
            str(world["data_dir"]),
        ]
    )
    assert proc.returncode == 2
    assert "Traceback" not in proc.stdout + proc.stderr
    assert not out.exists()


def test_stock_backtest_failures_leave_no_partial_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    out = tmp_path / "out"

    # 1) stage 校验失败：exit 2，无 out，无 traceback
    bad_stage = _write_stage(tmp_path / "bad_cli.stage.json", "bad_cli", name="", entry_timing="收盘")
    rc, stdout, stderr = _run(capsys, _stock_argv(world, bad_stage, out))
    assert rc == 2 and stdout == ""
    assert "错误：" in stderr and "Stage v2 校验失败" in stderr
    assert "Traceback" not in stderr
    assert not out.exists()

    # 2) 不存在的 stage：exit 2，中文 + 路径，无 out
    missing_stage = tmp_path / "missing.stage.json"
    rc, stdout, stderr = _run(capsys, _stock_argv(world, missing_stage, out))
    assert rc == 2 and stdout == ""
    assert "错误：" in stderr and str(missing_stage) in stderr and "Traceback" not in stderr
    assert not out.exists()

    # 3) 模拟阶段数据错误（ValueError）：无 out / staging 残留
    def fail_sim(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("模拟数据错误：指数未覆盖")

    monkeypatch.setattr(cli_module, "run_stock_simulation", fail_sim)
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, out))
    assert rc == 2 and stdout == ""
    assert "错误：" in stderr and "模拟数据错误" in stderr and "Traceback" not in stderr
    assert not out.exists()
    assert _hidden_entries(tmp_path) == []
    monkeypatch.undo()

    # 4) 写盘失败（OSError）：无 out / 无 staging 残留
    def fail_write(*args: Any, **kwargs: Any) -> Any:
        raise OSError("模拟写盘失败")

    monkeypatch.setattr(cli_module, "write_stock_outputs", fail_write)
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, out))
    assert rc == 2 and stdout == ""
    assert "错误：" in stderr and "模拟写盘失败" in stderr and "Traceback" not in stderr
    assert not out.exists()
    assert _hidden_entries(tmp_path) == []

    # 5) --overwrite 场景写盘失败：旧输出原样保留，不被删除 / 替换
    old_out = tmp_path / "old_out"
    old_out.mkdir()
    (old_out / "summary.json").write_text("old-summary", encoding="utf-8")
    before = _snapshot(old_out)
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, old_out, "--overwrite"))
    assert rc == 2 and stdout == ""
    assert "模拟写盘失败" in stderr and "Traceback" not in stderr
    assert _snapshot(old_out) == before
    assert _hidden_entries(tmp_path) == []


def test_stock_backtest_default_out_under_cwd_and_collision(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "cli_demo.stage.json")
    workdir = tmp_path / "run_here"
    workdir.mkdir()
    monkeypatch.chdir(workdir)

    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, None))
    assert rc == 0, stderr
    base = workdir / "output" / "stage4"
    dirs = sorted(p for p in base.iterdir() if p.is_dir())
    assert len(dirs) == 1
    first = dirs[0]
    assert re.fullmatch(r"cli_demo_\d{8}_\d{6}", first.name)
    assert {p.name for p in first.iterdir()} == STOCK_FILES
    assert "output" in stdout and first.name in stdout and "summary.json" in stdout

    # 同一秒内再次默认输出：自动避让为 _2（不覆盖已有目录）
    rc, stdout, stderr = _run(capsys, _stock_argv(world, stage, None))
    assert rc == 0, stderr
    dirs2 = sorted(p for p in base.iterdir() if p.is_dir())
    assert len(dirs2) == 2
    assert first in dirs2
    assert any(re.fullmatch(r"cli_demo_\d{8}_\d{6}(_\d+)?", p.name) for p in dirs2 if p != first)
    assert not [p.name for p in base.iterdir() if p.name.startswith(".cli_demo")]


# ---------------------------------------------------------------------------
# etf-backtest
# ---------------------------------------------------------------------------


def test_etf_backtest_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cache = _etf_cache(tmp_path, ["sh510300", "sh518880"])
    out = tmp_path / "out"
    argv = _etf_argv(cache, out, codes="510300, 518880")
    rc, stdout, stderr = _run(capsys, argv)
    assert rc == 0, stderr
    assert stderr == ""
    assert "Traceback" not in stdout + stderr
    expected_files = {
        "summary.json",
        "etf_comparison.csv",
        "report.md",
        "daily_sh518880.csv",
        "trades_sh518880.csv",
        "daily_sh510300.csv",
        "trades_sh510300.csv",
    }
    assert {p.name for p in out.iterdir()} == expected_files
    assert not any(p.name.startswith(".") for p in out.iterdir())
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith(".out")]

    payload = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert payload["requested"]["codes"] == ["sh510300", "sh518880"]
    assert payload["requested"]["start"] == "2024-01-02"
    assert payload["requested"]["end"] == "2024-01-05"
    assert payload["requested"]["initial_capital"] == 100000.0
    assert payload["effective"]["codes"] == ["sh510300", "sh518880"]
    assert payload["effective"]["start_date"] == "2024-01-02"
    assert payload["effective"]["end_date"] == "2024-01-05"
    assert payload["effective"]["trading_days"] == {"sh510300": 4, "sh518880": 4}
    assert [item["code"] for item in payload["results"]] == ["sh510300", "sh518880"]

    direct = run_etf_buy_hold(
        ["510300", "518880"],
        start="2024-01-02",
        end="2024-01-05",
        initial_capital=100000.0,
        cache_dir=cache,
    )
    assert [item["summary"] for item in payload["results"]] == [r.summary for r in direct]
    assert [item["metrics"] for item in payload["results"]] == [r.metrics for r in direct]
    assert [item["net_after_sell"] for item in payload["results"]] == [r.net_after_sell for r in direct]

    with open(out / "etf_comparison.csv", encoding="utf-8", newline="") as handle:
        comparison = list(csv.DictReader(handle))
    assert [row["code"] for row in comparison] == ["sh510300", "sh518880"]
    for row, result in zip(comparison, direct):
        assert float(row["final_equity"]) == pytest.approx(result.summary["final_equity"], rel=0, abs=1e-9)
        assert float(row["final_equity_after_sell"]) == pytest.approx(
            result.net_after_sell["final_equity"], rel=0, abs=1e-9
        )
        assert float(row["final_equity_after_sell"]) < float(row["final_equity"])

    # 中文 stdout 对比：代码、持有期与净口径、数字、文件、声明
    for token in (
        "Stage 4 ETF 买入持有对比完成",
        "sh510300",
        "sh518880",
        "持有期口径",
        "未扣卖出费用",
        "若期末按收盘价卖出",
        "扣卖出费用",
        "净期末权益",
        "输出目录",
        str(out),
        "summary.json",
        "etf_comparison.csv",
        "report.md",
        "样本内",
        "不构成投资建议",
    ):
        assert token in stdout, f"stdout 缺少 {token!r}"
    for result in direct:
        assert f"{result.summary['final_equity']:.2f}" in stdout
        assert f"{result.net_after_sell['final_equity']:.2f}" in stdout
        assert f"{result.metrics['total_return'] * 100:.2f}%" in stdout
        assert f"{result.metrics['max_drawdown'] * 100:.2f}%" in stdout
    assert "K 线分" in stdout and "K线分" in stdout and "未验证" in stdout
    for filename in expected_files:
        assert filename in stdout, f"stdout 文件清单缺少 {filename}"

    md = (out / "report.md").read_text(encoding="utf-8")
    assert "ETF 净卖出假设" in md and "未扣卖出费用" in md and "扣卖出费用" in md
    assert "sh510300" in md and "sh518880" in md


def test_etf_backtest_default_codes_order(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cache = _etf_cache(tmp_path)  # 四只默认 ETF
    out = tmp_path / "out"
    rc, stdout, stderr = _run(capsys, _etf_argv(cache, out))
    assert rc == 0, stderr
    payload = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert payload["requested"]["codes"] == ETF_DEFAULT_CODES
    assert payload["effective"]["codes"] == ETF_DEFAULT_CODES
    with open(out / "etf_comparison.csv", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["code"] for row in rows] == ETF_DEFAULT_CODES
    expected_files = {"summary.json", "etf_comparison.csv", "report.md"}
    expected_files |= {f"daily_{code}.csv" for code in ETF_DEFAULT_CODES}
    expected_files |= {f"trades_{code}.csv" for code in ETF_DEFAULT_CODES}
    assert {p.name for p in out.iterdir()} == expected_files
    for code in ETF_DEFAULT_CODES:
        assert code in stdout
        assert (out / f"daily_{code}.csv").is_file()
        assert (out / f"trades_{code}.csv").is_file()


def test_etf_backtest_errors_leave_no_partial_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = _etf_cache(tmp_path, ["sh510300"])
    out = tmp_path / "out"

    # 缺 ETF 文件：exit 2，错误含代码 / 路径，无 out
    rc, stdout, stderr = _run(capsys, _etf_argv(cache, out, codes="510300,999999"))
    assert rc == 2 and stdout == ""
    assert "错误：" in stderr and "999999" in stderr
    assert "Traceback" not in stderr
    assert not out.exists()

    # 请求区间超出缓存覆盖：exit 2
    rc, stdout, stderr = _run(capsys, _etf_argv(cache, out, codes="510300", start="20230101"))
    assert rc == 2 and stdout == ""
    assert "错误：" in stderr and ("覆盖" in stderr or "早于" in stderr)
    assert "Traceback" not in stderr
    assert not out.exists()

    # 参数错误：capital / 日期 / 空 codes
    for extra, expected in (
        (["--capital", "0"], "capital"),
        (["--capital", "-1"], "capital"),
        (["--capital", "nan"], "capital"),
        (["--start", "2024-13-99"], "--start"),
        (["--start", "20240105", "--end", "20240102"], "不能晚于"),
        (["--codes", " , "], "codes"),
    ):
        argv = [
            "etf-backtest",
            "--etf-cache-dir",
            str(cache),
            "--out",
            str(out),
            "--codes",
            "510300",
            "--start",
            "20240102",
            "--end",
            "20240105",
            "--capital",
            "100000",
            *extra,
        ]
        rc, stdout, stderr = _run(capsys, argv)
        assert rc == 2, (extra, stdout, stderr)
        assert stdout == ""
        assert "错误：" in stderr and expected.lower() in stderr.lower(), (extra, stderr)
        assert "Traceback" not in stderr
        assert not out.exists()

    # 写盘失败：无 out / 无 staging 残留
    def fail_write(*args: Any, **kwargs: Any) -> Any:
        raise OSError("模拟 ETF 写盘失败")

    monkeypatch.setattr(cli_module, "write_etf_outputs", fail_write)
    rc, stdout, stderr = _run(capsys, _etf_argv(cache, out, codes="510300"))
    assert rc == 2 and stdout == ""
    assert "错误：" in stderr and "模拟 ETF 写盘失败" in stderr and "Traceback" not in stderr
    assert not out.exists()
    assert _hidden_entries(tmp_path) == []
    monkeypatch.undo()

    # --overwrite 写盘失败：旧输出原样保留
    old_out = tmp_path / "old_out"
    old_out.mkdir()
    (old_out / "report.md").write_text("old-report", encoding="utf-8")
    before = _snapshot(old_out)
    monkeypatch.setattr(cli_module, "write_etf_outputs", fail_write)
    rc, stdout, stderr = _run(capsys, _etf_argv(cache, old_out, "--overwrite", codes="510300"))
    assert rc == 2 and stdout == ""
    assert "模拟 ETF 写盘失败" in stderr and "Traceback" not in stderr
    assert _snapshot(old_out) == before
    assert _hidden_entries(tmp_path) == []


def test_etf_backtest_out_exists_and_overwrite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cache = _etf_cache(tmp_path, ["sh510300"])
    out = tmp_path / "out"
    out.mkdir()
    (out / "sentinel.txt").write_text("old", encoding="utf-8")
    before = _snapshot(out)

    rc, stdout, stderr = _run(capsys, _etf_argv(cache, out, codes="510300"))
    assert rc == 2 and stdout == ""
    assert "错误：" in stderr and "已存在" in stderr and "--overwrite" in stderr
    assert "Traceback" not in stderr
    assert _snapshot(out) == before

    rc, stdout, stderr = _run(capsys, _etf_argv(cache, out, "--overwrite", codes="510300"))
    assert rc == 0, stderr
    assert {p.name for p in out.iterdir()} == {
        "summary.json",
        "etf_comparison.csv",
        "report.md",
        "daily_sh510300.csv",
        "trades_sh510300.csv",
    }
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith(".out")]

    # 目标是文件：拒绝且不破坏
    target = tmp_path / "target_file"
    target.write_text("keep", encoding="utf-8")
    for extra in ((), ("--overwrite",)):
        rc, stdout, stderr = _run(capsys, _etf_argv(cache, target, codes="510300", *extra))
        assert rc == 2 and target.read_text(encoding="utf-8") == "keep"
        assert "错误：" in stderr and "Traceback" not in stderr


def test_etf_backtest_default_out_under_cwd(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = _etf_cache(tmp_path, ["sh510300"])
    workdir = tmp_path / "run_here"
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    rc, stdout, stderr = _run(capsys, _etf_argv(cache, None, codes="510300"))
    assert rc == 0, stderr
    base = workdir / "output" / "stage4"
    dirs = [p for p in base.iterdir() if p.is_dir()]
    assert len(dirs) == 1
    assert re.fullmatch(r"etf_\d{8}_\d{6}", dirs[0].name)
    assert "summary.json" in {p.name for p in dirs[0].iterdir()}
    assert dirs[0].name in stdout and "输出目录" in stdout


# ---------------------------------------------------------------------------
# __main__ 子进程：真实退出码
# ---------------------------------------------------------------------------


def test_subprocess_entrypoint_exit_codes_for_validate(tmp_path: Path) -> None:
    valid = _write_stage(tmp_path / "sub_demo.stage.json", "sub_demo")
    proc = _run_module(["validate", str(valid)])
    assert proc.returncode == 0
    assert "校验通过" in proc.stdout and "sub_demo" in proc.stdout
    assert "Traceback" not in proc.stdout + proc.stderr

    proc_json = _run_module(["validate", str(valid), "--json"])
    assert proc_json.returncode == 0
    assert json.loads(proc_json.stdout) == {"ok": True, "stage_id": "sub_demo", "errors": [], "warnings": []}

    invalid = _write_stage(tmp_path / "sub_bad.stage.json", "sub_bad", name="", timing="收盘")
    proc_bad = _run_module(["validate", str(invalid), "--json"])
    assert proc_bad.returncode == 2
    payload = json.loads(proc_bad.stdout)
    assert payload["ok"] is False and payload["stage_id"] == "sub_bad"
    assert "name" in [error["path"] for error in payload["errors"]]
    assert "错误：" in proc_bad.stderr
    assert "Traceback" not in proc_bad.stdout + proc_bad.stderr

    proc_missing = _run_module(["validate", str(tmp_path / "missing.stage.json"), "--json"])
    assert proc_missing.returncode == 2
    assert json.loads(proc_missing.stdout)["ok"] is False
    assert "Traceback" not in proc_missing.stdout + proc_missing.stderr


def test_subprocess_entrypoint_stock_and_etf_backtest(tmp_path: Path) -> None:
    world = _world(tmp_path)
    stage = _write_stage(tmp_path / "sub_demo.stage.json", "sub_demo")
    out = tmp_path / "out"
    argv = [
        "stock-backtest",
        "--stage",
        str(stage),
        "--start",
        "20231228",
        "--end",
        "20240105",
        "--capital",
        "100000",
        "--out",
        str(out),
        "--data-dir",
        str(world["data_dir"]),
        "--index-path",
        str(world["index_path"]),
        "--breadth-path",
        str(world["breadth_path"]),
    ]
    proc = _run_module(argv)
    assert proc.returncode == 0, proc.stderr
    assert "期末权益" in proc.stdout and "sub_demo" in proc.stdout
    assert "Traceback" not in proc.stdout + proc.stderr
    assert {p.name for p in out.iterdir()} == STOCK_FILES
    assert json.loads((out / "summary.json").read_text(encoding="utf-8"))["stage_id"] == "sub_demo"

    cache = _etf_cache(tmp_path, ["sh510300", "sh518880"])
    etf_out = tmp_path / "etf_out"
    proc_etf = _run_module(
        [
            "etf-backtest",
            "--codes",
            "510300,518880",
            "--start",
            "20240102",
            "--end",
            "20240105",
            "--capital",
            "100000",
            "--out",
            str(etf_out),
            "--etf-cache-dir",
            str(cache),
        ]
    )
    assert proc_etf.returncode == 0, proc_etf.stderr
    assert "未扣卖出费用" in proc_etf.stdout
    assert "Traceback" not in proc_etf.stdout + proc_etf.stderr
    payload = json.loads((etf_out / "summary.json").read_text(encoding="utf-8"))
    assert payload["requested"]["codes"] == ["sh510300", "sh518880"]

    # 错误路径子进程：数据错误 exit 2、中文错误、无 traceback
    proc_err = _run_module(
        [
            "etf-backtest",
            "--codes",
            "510300,999999",
            "--start",
            "20240102",
            "--end",
            "20240105",
            "--out",
            str(tmp_path / "err_out"),
            "--etf-cache-dir",
            str(cache),
        ]
    )
    assert proc_err.returncode == 2
    assert "Traceback" not in proc_err.stdout + proc_err.stderr
    assert "错误：" in proc_err.stderr
    assert not (tmp_path / "err_out").exists()

    proc_noargs = _run_module([])
    assert proc_noargs.returncode == 2
    assert "Traceback" not in proc_noargs.stdout + proc_noargs.stderr
