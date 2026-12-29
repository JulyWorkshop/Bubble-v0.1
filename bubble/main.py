"""命令行入口：拉数据 → 前复权 → 撮合 → 计成本 → 输出报告。

用法示例（信号由外部 CSV 提供，列为 ``date,signal``，1=买入意图/0=卖出意图）：:

    python -m bubble.main sh600000 \
        --stage stage.json --signals signals.csv \
        --start 20240101 --end 20241231 \
        --signal-depends-on-close false

阶段条件字段是声明式元数据，本版本不解析表达式；信号必须显式提供。
测试通过 monkeypatch ``bubble.main.fetch_qfq`` 注入假数据，不依赖 akshare。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

import pandas as pd

from .adjust import build_qfq_prices
from .cost import DEFAULT_PARAMS, make_cost_hook
from .data import fetch_qfq, validate_coverage
from .engine import INITIAL_CAPITAL, LIMIT_THRESHOLDS, run_backtest
from .report import ReportMeta, export_backtest
from .stage import load_stage_config

__all__ = ["build_parser", "_infer_board", "run", "main"]


def _parse_bool(value: str) -> bool:
    text = value.strip().lower()
    if text in {"true", "1", "yes", "y"}:
        return True
    if text in {"false", "0", "no", "n"}:
        return False
    raise argparse.ArgumentTypeError(
        f"布尔值只接受 true/false/1/0/yes/no，收到 {value!r}"
    )


def _infer_board(code: str, name: str | None = None) -> str:
    """从证券名称/代码前缀推断板块：ST > 科创板(sh68*) > 创业板(sz30*) > 主板。

    ST 是状态而非代码特征，仅当数据带 ``name`` 列（含 ST）或调用方显式
    ``--board ST`` 时识别；绝不从代码硬猜 ST。
    """
    if name and "ST" in str(name).upper():
        return "ST"
    text = str(code).strip().upper()
    if text.startswith(("SH68", "68")):
        return "科创板"
    if text.startswith(("SZ30", "30")):
        return "创业板"
    return "main"


def _resolve_board(
    raw: pd.DataFrame, code: str, explicit: str | None
) -> tuple[str, str]:
    """返回 ``(板块, 来源说明)``；显式参数 > 数据 name 列 > 代码前缀。"""
    if explicit is not None:
        return explicit, "命令行 --board 显式指定"
    if "name" in raw.columns:
        names = raw["name"].astype(str).str.upper()
        if names.str.contains("ST").any():
            return "ST", "数据 name 列含 ST"
    return _infer_board(code), "代码前缀推断"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bubble",
        description="A 股单标的前复权回测：输出资金曲线 CSV/PNG 与 Markdown 报告",
    )
    parser.add_argument("code", help="股票代码，如 sh600000")
    parser.add_argument("--stage", required=True, help="StageConfig JSON 文件路径")
    parser.add_argument(
        "--signals", required=True, help="信号 CSV 路径（列：date,signal；1=买/0=卖）"
    )
    parser.add_argument("--start", required=True, help="起始日期，如 20240101")
    parser.add_argument("--end", required=True, help="结束日期，如 20241231")
    parser.add_argument(
        "--signal-depends-on-close",
        type=_parse_bool,
        required=True,
        help="信号是否依赖当日收盘价；必须显式给出 true/false"
        "（收盘成交下 True 合法，不再回退其他时点）",
    )
    parser.add_argument(
        "--board",
        choices=sorted(LIMIT_THRESHOLDS),
        default=None,
        help="涨跌停板块档位（默认按代码前缀推断；ST 需显式指定或数据带 name 列）",
    )
    parser.add_argument(
        "--limit-threshold", type=float, default=None,
        help="显式涨跌停阈值（0<x<1），覆盖板块默认档位",
    )
    parser.add_argument(
        "--initial-capital", type=float, default=INITIAL_CAPITAL,
        help=f"初始资金，默认 {INITIAL_CAPITAL:.0f} 元",
    )
    parser.add_argument(
        "--output-root", default=None,
        help="输出根目录，默认 <项目>/output；产物落在 <root>/<code>_backtest/",
    )
    return parser


def run(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.limit_threshold is not None and not 0.0 < args.limit_threshold < 1.0:
        raise ValueError("--limit-threshold 必须落在 (0,1) 区间")

    raw = fetch_qfq(args.code, args.start, args.end)
    data_start, data_end = validate_coverage(raw, args.start, args.end)
    board, board_source = _resolve_board(raw, args.code, args.board)
    qfq = build_qfq_prices(raw)
    qfq_base_date = qfq.attrs.get("qfq_base_date")
    snapshot_date = qfq.attrs.get("snapshot_date")
    if qfq_base_date is None or snapshot_date is None:
        raise ValueError(
            "前复权数据缺少基准日或快照日期元数据，拒绝输出不可复现的报告"
        )

    # stage 层要求 bool；收盘成交下 True 合法。--signal-depends-on-close 必填，
    # 显式声明同时透传给 engine（engine 不再接受 None / 非 bool）。
    stage = load_stage_config(
        args.stage,
        signal_depends_on_close=args.signal_depends_on_close,
    )

    signals = pd.read_csv(args.signals)
    missing = {"date", "signal"} - set(signals.columns)
    if missing:
        raise ValueError(f"信号 CSV 缺少列：{sorted(missing)}")
    signals = signals.loc[:, ["date", "signal"]].copy()
    signals["date"] = pd.to_datetime(signals["date"])

    work = qfq.merge(signals, on="date", how="left")
    # 前复权口径下的前收价：由 qfq 收盘价推导；首行 NaN 时撮合层会显式报错
    work["prev_close_qfq"] = work["close_qfq"].shift(1)
    # 板块列供 engine 逐行选涨跌停阈值；--limit-threshold 优先于本列
    work["board"] = board

    result = run_backtest(
        work,
        stage,
        signal_depends_on_close=args.signal_depends_on_close,
        cost_hook=make_cost_hook(DEFAULT_PARAMS),
        initial_capital=args.initial_capital,
        limit_threshold=args.limit_threshold,
    )

    meta = ReportMeta(
        code=args.code,
        qfq_base_date=qfq_base_date,
        snapshot_date=snapshot_date,
        entry_timing=stage.entry_timing,
        exit_timing=stage.exit_timing,
        signal_depends_on_close=args.signal_depends_on_close,
        cost_applied=True,
        cost_params=DEFAULT_PARAMS,
        initial_capital=args.initial_capital,
        board=board,
        board_source=board_source,
        limit_threshold=args.limit_threshold,
        requested_start=args.start,
        requested_end=args.end,
        data_start=data_start,
        data_end=data_end,
    )
    paths = export_backtest(result, meta, output_root=args.output_root)

    print(f"回测完成：{args.code}")
    print(f"最终金额：{result.final_amount:,.2f} 元")
    print(f"最大回撤：{result.max_drawdown:.2%}")
    print(f"成交笔数：{len(result.trades)}")
    for kind, path in paths.items():
        print(f"  {kind}: {Path(path)}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return run(argv)
    except (ValueError, OSError, pd.errors.ParserError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
