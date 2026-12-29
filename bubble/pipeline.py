"""编排入口：信号定义 + 数据抓取 + 广度/指数 + 前复权 + 撮合 + 报告（阶段 1）。

用法::

    python -m bubble.pipeline sh600000 \
        --signal-spec stages/尾盘绝技.signal.json \
        --start 20240101 --end 20250331

流程（按序）
------------
1. 解析参数（``--limit-threshold`` 须在 (0,1)；``--initial-capital`` 须为有限
   正数；``--warmup-bars`` 须 >= 0）；``load_signal_spec``。
   ``--data-source cache`` 与 ``--refresh`` 互斥：在调用任何数据源前由本入口
   直接抛 ``ValueError``（控制器裁定；sources 层亦拒绝，CLI 层先拦截）。
2. ``spec.formula`` 非 None：``load_formula`` -> ``validate_calibration`` ->
   读 ``calibration["index_code"]``（默认 ``sh000001``）-> ``to_stage_fields``
   后以 ``SimpleNamespace`` 作为 stage；否则 stage 仅含 timing
   （``entry_timing=spec.entry_timing``、``exit_timing="收盘"``）。
   Stage 4 起唯一合法 timing 为 ``收盘``：T 日收盘后评估并按当日收盘价成交。
3. 预热：``required = max(warmup_bars, required_lookback(spec))``；
   ``ext_start = start - max(120, required*2) 自然日``；
   ``fetch_daily(code, ..., asset="auto", validate=False)`` -> ``build_qfq_prices``
   -> ``validate_coverage(raw, start, end)``（请求区间必须被覆盖）。
4. 指数：``fetch_daily(index_code, ..., asset="index", validate=False)`` ->
   ``validate_coverage(idx_raw, ext_start, end)``（预热 + 请求区间须被覆盖，
   失败点名指数代码与区间）-> ``market = DataFrame(date, market_close=close)``。
5. 广度：``load_breadth(path)``；覆盖不足（容差 7 天）抛 ``ValueError`` 点名
   实际覆盖区间并提示重跑 ``python -m bubble.breadth build``（本阶段不接在线广度）。
6. 组装 ``work``：``date``、``open/high/low/close = *_qfq``、``volume``、
   ``prev_close = close.shift(1)``、``prev_close_qfq = close.shift(1)``
   （均在扩展区间上算好再裁），保留 ``is_st / source / snapshot_date``。
7. ``evaluate_signals(work, spec, market=..., breadth=...)`` -> 按
   ``start <= date <= end`` 裁剪得 ``trimmed``；按实际预热行数与 ``required``
   比较生成 ``warmup_note``。
8. 逐行 ``board``：显式 ``--board`` 优先；否则 ``is_st`` 为真 -> ``"ST"``，
   其余按 ``_infer_board(code 去点号)``（``sh.688981``/``sz.300750`` 与无点号
   等价，ETF 前缀落主板档）。报告 ``meta.board``：
   全区间同一档时取该档（全 ST 时 ``board_source`` 记 "数据 is_st 全为 True"）；
   混合 ST / 非 ST 时保留代码前缀推断档并打印一行 stdout 提示（撮合仍逐行取阈值）。
9. ``run_backtest``：透传 ``signal_depends_on_close``、默认保守成本钩子、
   ``initial_capital`` 与 ``limit_threshold``。
10. ``summarize_stage(trades)`` 得短/中/长线归类。
11. 组装带自证口径的 ``ReportMeta``（含策略名、数据来源、广度表覆盖、预热、
    未评估规则、盘中止盈止损口径（仅按实际存在的盘中价列描述）、归类与归类依据）。
12. ``export_backtest`` 写出 ``report.md / equity_curve.csv / equity_curve.png``
    到 ``<output-root>/<code>_backtest/``，打印摘要与产物路径，返回 0。

错误经 ``main`` 打印 ``错误：...`` 到 stderr 并返回 2；argparse 参数错误由
argparse 以 ``SystemExit(2)`` 退出。测试 monkeypatch ``bubble.pipeline.fetch_daily``，
全程离线；广度表用真实 ``load_breadth`` 读临时 CSV。
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Sequence

import pandas as pd

from bubble.adjust import build_qfq_prices
from bubble.breadth import load_breadth
from bubble.classify import summarize_stage
from bubble.cost import DEFAULT_PARAMS, make_cost_hook
from bubble.data import validate_coverage
from bubble.engine import INITIAL_CAPITAL, LIMIT_THRESHOLDS, run_backtest
from bubble.formula import load_formula, to_stage_fields, validate_calibration
from bubble.main import _infer_board
from bubble.report import ReportMeta, export_backtest
from bubble.signal import (
    SignalSpec,
    evaluate_signals,
    load_signal_spec,
    required_lookback,
)
from bubble.sources import fetch_daily

__all__ = [
    "PROJECT_ROOT",
    "DEFAULT_CACHE_DIR",
    "DEFAULT_BREADTH_PATH",
    "DATA_SOURCE_CHOICES",
    "EXIT_RULES_NOTE",
    "build_parser",
    "run",
    "main",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_DIR = PROJECT_ROOT / "data" / "cache"
DEFAULT_BREADTH_PATH = PROJECT_ROOT / "data" / "derived" / "breadth.csv"
DATA_SOURCE_CHOICES = ("auto", "baostock", "akshare", "cache")

# 广度表覆盖容差与数据覆盖校验（bubble.data.validate_coverage）一致
_BREADTH_TOLERANCE_DAYS = 7
_DEFAULT_WARMUP_BARS = 60

# 盘中止盈 / 弃用止损价口径（报告第 8 节逐字声明；Stage 4 收盘成交）
EXIT_RULES_NOTE = (
    "盘中止盈 high>=take_profit_price 按 max(open,挂单价) 成交；"
    "stop_loss_price 已弃用，不执行盘中止损；"
    "止损按收盘信号以当日收盘价卖出；跌停不卖；T+1；"
    "退场后防重入（signal 回到 0 再出现 1 才可再买）"
)

# 仅存在单一盘中价列时的定制口径：不宣称未启用的盘中规则/优先级
_EXIT_TP_ONLY_NOTE = (
    "盘中止盈 high>=take_profit_price 按 max(open,挂单价) 成交；"
    "无盘中价止损列，止损按收盘信号以当日收盘价卖出；"
    "跌停不卖；T+1；退场后防重入（signal 回到 0 再出现 1 才可再买）"
)
_EXIT_SL_ONLY_NOTE = (
    "stop_loss_price 已弃用，不执行盘中止损；"
    "止损按收盘信号以当日收盘价卖出；"
    "无盘中止盈列；跌停不卖；T+1；"
    "退场后防重入（signal 回到 0 再出现 1 才可再买）"
)

_BOARD_EXPLICIT_SOURCE = "命令行 --board 显式指定"
_BOARD_INFERRED_SOURCE = "数据 is_st + 代码前缀推断"
_BOARD_ST_SOURCE = "数据 is_st 全为 True"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bubble.pipeline",
        description="信号定义驱动的单标的前复权回测：逐日信号求值 + 撮合 + 报告",
    )
    parser.add_argument("code", help="证券代码，如 sh600000")
    parser.add_argument(
        "--signal-spec", required=True, help="SignalSpec JSON 文件路径"
    )
    parser.add_argument(
        "--start", required=True, help="回测起始日（YYYYMMDD，如 20240101）"
    )
    parser.add_argument(
        "--end", required=True, help="回测结束日（YYYYMMDD，如 20241231）"
    )
    parser.add_argument(
        "--data-source",
        choices=DATA_SOURCE_CHOICES,
        default="auto",
        help="数据源：auto / baostock / akshare / cache"
        "（cache 只读缓存，不能与 --refresh 同时使用）",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="跳过读缓存强制重抓并覆盖写（不能与 --data-source cache 同时使用）",
    )
    parser.add_argument(
        "--cache-dir",
        default=str(DEFAULT_CACHE_DIR),
        help=f"缓存目录，默认 {DEFAULT_CACHE_DIR}",
    )
    parser.add_argument(
        "--breadth-path",
        default=str(DEFAULT_BREADTH_PATH),
        help=f"历史广度表 CSV 路径，默认 {DEFAULT_BREADTH_PATH}",
    )
    parser.add_argument(
        "--index-code",
        default=None,
        help="大盘指数代码（默认取公式口径 index_code，否则 sh000001）",
    )
    parser.add_argument(
        "--initial-capital",
        type=float,
        default=INITIAL_CAPITAL,
        help=f"初始资金，默认 {INITIAL_CAPITAL:.0f} 元",
    )
    parser.add_argument(
        "--output-root",
        default=None,
        help="输出根目录，默认 <项目>/output；产物落在 <root>/<code>_backtest/",
    )
    parser.add_argument(
        "--board",
        choices=sorted(LIMIT_THRESHOLDS),
        default=None,
        help="涨跌停板块档位（默认逐行按 is_st 与代码前缀推断）",
    )
    parser.add_argument(
        "--limit-threshold",
        type=float,
        default=None,
        help="显式涨跌停阈值（0<x<1），覆盖板块档位",
    )
    parser.add_argument(
        "--warmup-bars",
        type=int,
        default=_DEFAULT_WARMUP_BARS,
        help=f"预热交易日数，默认 {_DEFAULT_WARMUP_BARS}",
    )
    return parser


def _check_breadth_coverage(
    breadth: pd.DataFrame,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    *,
    start_iso: str,
    end_iso: str,
) -> None:
    """广度表实际覆盖须覆盖 [start, end]（容差 7 天），否则显式 ``ValueError``。"""
    hint = (
        "本阶段不接在线广度数据，请重跑 `python -m bubble.breadth build` 或缩小回测区间"
    )
    if breadth.empty:
        raise ValueError(
            f"广度表覆盖不足：实际覆盖（空表），请求区间 {start_iso} ~ {end_iso}；{hint}"
        )
    tolerance = pd.Timedelta(days=_BREADTH_TOLERANCE_DAYS)
    bmin = breadth["date"].min()
    bmax = breadth["date"].max()
    if bmin > start_ts + tolerance or bmax < end_ts - tolerance:
        raise ValueError(
            f"广度表覆盖不足：实际覆盖 {bmin:%Y-%m-%d} ~ {bmax:%Y-%m-%d}，"
            f"请求区间 {start_iso} ~ {end_iso}（容差 {_BREADTH_TOLERANCE_DAYS} 天）；"
            f"{hint}"
        )


def _normalize_code_for_board(code: str) -> str:
    """去掉 ``sh.688981`` / ``sz.300750`` 的点号分隔后再按前缀推断板块。"""
    return str(code).strip().replace(".", "")


def _build_exit_rules_note(trimmed: pd.DataFrame) -> str | None:
    """按实际存在的盘中价列生成口径说明；两列都没有时返回 None。"""
    has_tp = "take_profit_price" in trimmed.columns
    has_sl = "stop_loss_price" in trimmed.columns
    if has_tp and has_sl:
        return EXIT_RULES_NOTE
    if has_tp:
        return _EXIT_TP_ONLY_NOTE
    if has_sl:
        return _EXIT_SL_ONLY_NOTE
    return None


def _resolve_stage(
    spec: SignalSpec, *, index_code_arg: str | None
) -> tuple[SimpleNamespace, str]:
    """按 ``spec.formula`` 是否给出构造 stage 与指数代码。"""
    if spec.formula is not None:
        formula_path = Path(spec.formula)
        if not formula_path.is_absolute():
            formula_path = PROJECT_ROOT / formula_path
        formula = load_formula(formula_path)
        validate_calibration(formula.calibration)
        index_code = index_code_arg or formula.calibration.get(
            "index_code", "sh000001"
        )
        stage_fields = to_stage_fields(formula, exit_timing="收盘")
        return SimpleNamespace(**stage_fields), index_code
    stage = SimpleNamespace(entry_timing=spec.entry_timing, exit_timing="收盘")
    return stage, (index_code_arg or "sh000001")


def run(argv: Sequence[str] | None = None) -> int:
    """执行 12 步编排；参数/数据/口径问题抛 ``ValueError``（由 ``main`` 转返回码 2）。"""
    args = build_parser().parse_args(argv)

    if args.limit_threshold is not None and not 0.0 < args.limit_threshold < 1.0:
        raise ValueError("--limit-threshold 必须落在 (0,1) 区间")
    if not math.isfinite(args.initial_capital) or args.initial_capital <= 0.0:
        raise ValueError(
            f"--initial-capital 必须为有限正数，收到 {args.initial_capital!r}"
        )
    if args.warmup_bars < 0:
        raise ValueError("--warmup-bars 必须是非负整数")
    # 控制器裁定：--data-source cache 只读缓存，与 --refresh 互斥；在调用数据源前拦截
    if args.data_source == "cache" and args.refresh:
        raise ValueError(
            "--refresh 不能与 --data-source cache 同时使用：仅读缓存无法强制刷新"
        )

    start_ts = pd.Timestamp(args.start)
    end_ts = pd.Timestamp(args.end)
    if start_ts > end_ts:
        raise ValueError(f"--start 不能晚于 --end：{args.start} > {args.end}")
    start_iso = start_ts.strftime("%Y-%m-%d")
    end_iso = end_ts.strftime("%Y-%m-%d")

    # 1. 信号定义（加载即校验）
    spec = load_signal_spec(args.signal_spec)

    # 2. stage 与指数代码（公式存在则先复校口径，再搬运七字段）
    stage, index_code = _resolve_stage(spec, index_code_arg=args.index_code)

    cache_dir = Path(args.cache_dir)
    # 预热须同时满足 --warmup-bars 与 spec 全部表达式 AST 推断回看
    required_warmup = max(args.warmup_bars, required_lookback(spec))
    ext_start = (
        start_ts - pd.Timedelta(days=max(120, required_warmup * 2))
    ).strftime("%Y%m%d")

    # 3. 个股日线（扩展区间预热）-> 前复权 -> 请求区间覆盖校验
    raw = fetch_daily(
        args.code,
        ext_start,
        end_iso,
        asset="auto",
        source=args.data_source,
        cache_dir=cache_dir,
        refresh=args.refresh,
        validate=False,
    )
    qfq = build_qfq_prices(raw)
    validate_coverage(raw, start_iso, end_iso)

    # 4. 指数日线 -> 大盘收盘价（供信号表达式的 market_close）
    idx_raw = fetch_daily(
        index_code,
        ext_start,
        end_iso,
        asset="index",
        source=args.data_source,
        cache_dir=cache_dir,
        refresh=args.refresh,
        validate=False,
    )
    try:
        validate_coverage(idx_raw, ext_start, end_iso)
    except ValueError as exc:
        raise ValueError(
            f"指数 {index_code} 数据未覆盖预热与请求区间"
            f"（请求 {ext_start} ~ {end_iso}）：{exc}"
        ) from None
    market = pd.DataFrame({
        "date": idx_raw["date"],
        "market_close": idx_raw["close"],
    })

    # 5. 历史广度表与覆盖校验
    breadth = load_breadth(args.breadth_path)
    _check_breadth_coverage(
        breadth, start_ts, end_ts, start_iso=start_iso, end_iso=end_iso
    )

    # 6. 组装信号输入帧（prev_close / prev_close_qfq 在扩展区间上算好再裁）
    work = pd.DataFrame({
        "date": qfq["date"],
        "open": qfq["open_qfq"],
        "high": qfq["high_qfq"],
        "low": qfq["low_qfq"],
        "close": qfq["close_qfq"],
    })
    if "volume" in qfq.columns:
        work["volume"] = qfq["volume"]
    work["prev_close"] = work["close"].shift(1)
    work["prev_close_qfq"] = work["close"].shift(1)
    for col in ("is_st", "source", "snapshot_date"):
        if col in qfq.columns:
            work[col] = qfq[col]

    # 7. 信号求值 -> 裁剪到 [start, end] -> 预热说明
    signaled = evaluate_signals(work, spec, market=market, breadth=breadth)
    mask = (signaled["date"] >= start_ts) & (signaled["date"] <= end_ts)
    trimmed = signaled.loc[mask].copy().reset_index(drop=True)
    if trimmed.empty:
        raise ValueError(f"回测区间 {start_iso} ~ {end_iso} 内无可用交易日数据")
    # 撮合引擎消费 *_qfq 列：信号帧以 open/high/low/close 求值，裁剪后映射回 qfq 列名
    for base_col in ("open", "high", "low", "close"):
        trimmed[f"{base_col}_qfq"] = trimmed[base_col]

    warmup_bars = int((work["date"] < start_ts).sum())
    if warmup_bars < required_warmup:
        warmup_note = f"实际预热不足：{warmup_bars}/{required_warmup} 个交易日"
    else:
        warmup_note = f"已按 {warmup_bars} 个交易日预热后裁剪"

    # 8. 逐行板块：显式 --board 优先；否则 is_st -> ST，其余按代码前缀推断
    inferred_board = _infer_board(_normalize_code_for_board(args.code))
    if args.board is not None:
        board = args.board
        board_source = _BOARD_EXPLICIT_SOURCE
        row_boards = [board] * len(trimmed)
    else:
        if "is_st" in trimmed.columns:
            is_st_flags = [
                bool(flag) if pd.notna(flag) else False for flag in trimmed["is_st"]
            ]
        else:
            is_st_flags = [False] * len(trimmed)
        row_boards = ["ST" if flag else inferred_board for flag in is_st_flags]
        unique_boards = list(dict.fromkeys(row_boards))
        if len(unique_boards) == 1:
            # 全区间同一档：报告板块口径直接取该档（全 ST 时来源记为 is_st 全为 True）
            board = unique_boards[0]
            board_source = (
                _BOARD_ST_SOURCE if board == "ST" else _BOARD_INFERRED_SOURCE
            )
        else:
            # 混合 ST / 非 ST：报告正文只能展示单一板块口径，保留代码前缀推断档并提示；
            # 撮合仍按逐行 board 列取涨跌停阈值（engine 逐行读取）。
            board = inferred_board
            board_source = _BOARD_INFERRED_SOURCE
            print(
                f"提示：回测区间内板块混合（含 ST 与非 ST），报告板块口径按代码前缀 "
                f"{inferred_board} 展示；撮合按逐行 board 列取涨跌停阈值"
            )
    trimmed["board"] = row_boards

    # 9. 撮合（默认保守成本模型）
    result = run_backtest(
        trimmed,
        stage,
        signal_depends_on_close=spec.signal_depends_on_close,
        cost_hook=make_cost_hook(DEFAULT_PARAMS),
        initial_capital=args.initial_capital,
        limit_threshold=args.limit_threshold,
    )

    # 10. 策略归类
    cls = summarize_stage(result.trades)

    # 11. 报告元数据（口径自证）
    qfq_base_date = qfq.attrs.get("qfq_base_date")
    snapshot_date = qfq.attrs.get("snapshot_date")
    if qfq_base_date is None or snapshot_date is None:
        raise ValueError(
            "前复权数据缺少基准日或快照日期元数据，拒绝输出不可复现的报告"
        )

    source_names = "+".join(sorted(set(qfq["source"].astype(str))))
    data_source = (
        f"{source_names}（快照 {pd.Timestamp(snapshot_date):%Y-%m-%d}）"
    )

    bmin = breadth["date"].min()
    bmax = breadth["date"].max()
    breadth_note = (
        f"本地 stock data 派生；覆盖 {bmin:%Y-%m-%d} ~ {bmax:%Y-%m-%d}；"
        "ST 按板块阈值近似排除（本地无 ST 字段）"
    )

    has_intraday_prices = (
        "take_profit_price" in trimmed.columns
        or "stop_loss_price" in trimmed.columns
    )
    exit_rules_note = _build_exit_rules_note(trimmed) if has_intraday_prices else None

    median_days = cls["median_holding_days"]
    if median_days is None:
        classification_detail = f"无完整平仓交易（阈值：{cls['thresholds']}）"
    else:
        classification_detail = (
            f"中位持仓 {median_days} 个交易日（阈值：{cls['thresholds']}）"
        )

    meta = ReportMeta(
        code=args.code,
        qfq_base_date=qfq_base_date,
        snapshot_date=snapshot_date,
        entry_timing=stage.entry_timing,
        exit_timing=stage.exit_timing,
        signal_depends_on_close=spec.signal_depends_on_close,
        cost_applied=True,
        cost_params=DEFAULT_PARAMS,
        initial_capital=args.initial_capital,
        board=board,
        board_source=board_source,
        limit_threshold=args.limit_threshold,
        requested_start=start_iso,
        requested_end=end_iso,
        data_start=trimmed["date"].min(),
        data_end=trimmed["date"].max(),
        strategy_name=spec.name,
        signal_spec=str(args.signal_spec),
        data_source=data_source,
        breadth_note=breadth_note,
        warmup_note=warmup_note,
        unevaluated_rules=tuple(spec.unevaluated_rules),
        exit_rules_note=exit_rules_note,
        classification=cls["label"],
        classification_detail=classification_detail,
    )

    # 12. 导出资金曲线 CSV/PNG 与 Markdown 报告，打印摘要
    paths = export_backtest(result, meta, output_root=args.output_root)
    print(f"回测完成：{args.code}")
    print(f"最终金额：{result.final_amount:,.2f} 元")
    print(f"最大回撤：{result.max_drawdown:.2%}")
    print(f"成交笔数：{len(result.trades)}")
    print(f"策略归类：{cls['label']}")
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
