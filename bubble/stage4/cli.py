"""Bubble Stage 4 命令行入口：``python -m bubble.stage4 validate|stock-backtest|etf-backtest``。

约定（设计 §10.2 / Task 6 计划）
--------------------------------
- 子命令恰好三个：``validate``、``stock-backtest``、``etf-backtest``；不提供 ``overview`` /
  ``paper`` / ``permanent`` 等其它子命令，不改旧 CLI。
- 成功 exit 0；校验 / 数据 / 参数 / 写盘错误 exit 2；错误消息中文，写入 stderr，不打印 traceback。
  参数级语法错误（缺必需 flag、未知子命令、非数值 --capital 等）由 argparse 以 exit 2 结束。
- ``validate``：只读 stage 文件，不读行情、不执行表达式、不写任何文件；``--json`` 时 stdout 只输出
  ``{"ok": bool, "stage_id": ..., "errors": [...], "warnings": [...]}``（错误路径为相对 JSON 路径）。
- 回测：先完成全部计算与产物序列化，再写到 ``--out`` 同级临时目录并整体 rename 为最终目录；
  任一步失败都清理临时目录，不留下半成品。``--out`` 默认 ``output/stage4/<stage_id|etf>_<timestamp>``。
- 默认拒绝覆盖任何已存在路径（含空目录）；``--overwrite`` 显式允许整体替换，但拒绝覆盖只读数据目录
  （``stock data/``、``data/``、``.workbuddy/``）与工作区受保护目录 / 当前目录 / 其上级。
- 默认数据路径来自 :mod:`bubble.stage4.local_data`；``--data-dir`` / ``--index-path`` /
  ``--breadth-path`` / ``--etf-cache-dir`` 仅供测试 / 调参覆盖默认值。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import sys
import tempfile
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from .etf import run_etf_buy_hold
from .local_data import DEFAULT_BREADTH_PATH, DEFAULT_INDEX_PATH, ETF_CACHE_DIR, STOCK_DATA_DIR
from .report import (
    STOCK_OUTPUT_FILES,
    _fmt_money,
    _fmt_pct,
    _fmt_ratio,
    write_etf_outputs,
    write_stock_outputs,
)
from .schema import StageSpec, StageValidationError, load_stage_file
from .simulator import run_stock_simulation

__all__ = ["build_parser", "main"]

# 默认区间 / 资金 / 代码（设计 §6.1、§9、§10.2）。
DEFAULT_START = "20100104"
DEFAULT_END = "20250331"
DEFAULT_CAPITAL = 100_000.0
DEFAULT_ETF_START = "20140102"
DEFAULT_ETF_END = "20250331"
DEFAULT_ETF_CODES = "518880,511010,510300,510880"

_WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
_DATE_RE = re.compile(r"^(?:\d{8}|\d{4}-\d{2}-\d{2})$")
_DATE_FORMATS: tuple[str, ...] = ("%Y-%m-%d", "%Y%m%d")


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """构造 CLI 解析器：恰好 ``validate`` / ``stock-backtest`` / ``etf-backtest`` 三个子命令。"""
    epilog = "\n".join(
        [
            "示例：",
            "  python -m bubble.stage4 validate stages/generated/foo.stage.json --json",
            "  python -m bubble.stage4 stock-backtest --stage stages/generated/foo.stage.json \\",
            "      --start 20100104 --end 20250331 --capital 100000 --out output/stage4/foo_YYYYMMDD_HHMMSS",
            "  python -m bubble.stage4 etf-backtest --codes 518880,511010,510300,510880 \\",
            "      --start 20140102 --end 20250331 --capital 100000 --out output/stage4/etf_YYYYMMDD_HHMMSS",
            "",
            "说明：成功 exit 0；校验 / 数据 / 参数 / 写盘错误 exit 2（中文错误到 stderr，不打印 traceback）；"
            "默认不覆盖已有输出目录，--overwrite 显式整体替换；不联网、不接 API、不接实盘。",
        ]
    )
    parser = argparse.ArgumentParser(
        prog="python -m bubble.stage4",
        description=(
            "Bubble Stage 4：stage v2 机器优先校验、全市场选股回测（本地前复权数据）与 ETF 买入持有对比。"
            "离线运行；不接 API / 实时数据 / 实盘。"
        ),
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
        title="子命令",
        description="validate（校验 stage，不写文件）/ stock-backtest（全市场选股回测）/ etf-backtest（ETF 买入持有对比）",
    )

    # ---- validate ---------------------------------------------------------
    p_validate = subparsers.add_parser(
        "validate",
        help="校验 stage v2 JSON（离线静态校验；不读行情、不执行表达式、不写任何文件）",
        description=(
            "校验 stage v2 机器文件：顶层键、五条件、stage_id 正则与文件名一致、价格规则与安全表达式。"
            "只读输入，不读行情、不执行表达式、不写任何文件。"
        ),
    )
    p_validate.add_argument(
        "stage",
        metavar="STAGE_PATH",
        help="stage v2 文件路径（必须以 .stage.json 结尾，文件名须等于 <stage_id>.stage.json）",
    )
    p_validate.add_argument(
        "--json",
        action="store_true",
        help='stdout 输出机器可读 JSON：{"ok": bool, "stage_id": ..., "errors": [...], "warnings": [...]}；错误路径为相对 JSON 路径',
    )

    # ---- stock-backtest ---------------------------------------------------
    p_stock = subparsers.add_parser(
        "stock-backtest",
        help="全市场（或 --codes 子集）Stage 4 选股回测，写出 JSON / CSV / Markdown 产物并打印中文摘要",
        description=(
            "按 stage v2 规则运行 Stage 4 全市场选股模拟：候选按 K 线分 + 代码排序、等权 k 缩减、"
            "T+1、100 股整手、成本 DEFAULT_PARAMS；先完成计算与产物序列化，再整体写入 --out。"
        ),
    )
    p_stock.add_argument("--stage", required=True, metavar="PATH", help="stage v2 文件路径（*.stage.json；由 validate 校验通过）")
    p_stock.add_argument(
        "--start",
        default=DEFAULT_START,
        metavar="YYYYMMDD",
        help=f"回测起始日（含；YYYYMMDD 或 YYYY-MM-DD；默认 {DEFAULT_START}）",
    )
    p_stock.add_argument(
        "--end",
        default=DEFAULT_END,
        metavar="YYYYMMDD",
        help=f"回测结束日（含；YYYYMMDD 或 YYYY-MM-DD；默认 {DEFAULT_END}）",
    )
    p_stock.add_argument(
        "--capital",
        type=float,
        default=DEFAULT_CAPITAL,
        metavar="YUAN",
        help=f"初始资金（元；有限正数；默认 {DEFAULT_CAPITAL:g}）",
    )
    p_stock.add_argument(
        "--out",
        default=None,
        metavar="DIR",
        help="输出目录（必须不存在；已存在须配合 --overwrite；默认 output/stage4/<stage_id>_<YYYYMMDD_HHMMSS>）",
    )
    p_stock.add_argument(
        "--codes",
        default=None,
        metavar="CODES",
        help="逗号分隔的股票代码子集（调试用；如 sh600000,sz000001；默认全市场）",
    )
    p_stock.add_argument(
        "--strict-nonfinite",
        action="store_true",
        help="有效数据上存在算术非有限事件时硬失败（exit 2；默认按不触发处理并计数/告警）",
    )
    p_stock.add_argument(
        "--overwrite",
        action="store_true",
        help="允许整体替换已存在的输出目录（默认拒绝覆盖；拒绝覆盖只读数据目录与工作区受保护目录）",
    )
    p_stock.add_argument(
        "--data-dir",
        default=None,
        metavar="DIR",
        help="本地股票 CSV 目录（默认 stock data/；测试 / 调试用，不改变默认全市场行为）",
    )
    p_stock.add_argument(
        "--index-path",
        default=None,
        metavar="PATH",
        help="指数 CSV 路径（默认 data/cache/index/sh000001.csv；仅表达式引用 market_close 时读取）",
    )
    p_stock.add_argument(
        "--breadth-path",
        default=None,
        metavar="PATH",
        help="广度 CSV 路径（默认 data/derived/breadth.csv；仅表达式引用 up_count / limit_down_count 时读取）",
    )

    # ---- etf-backtest -----------------------------------------------------
    p_etf = subparsers.add_parser(
        "etf-backtest",
        help="ETF 单标的买入持有对比（首日收盘买、整手、持有到期末；另列若期末卖出的净口径）",
        description=(
            "对若干 ETF 分别做买入持有回测（不套 stage、不做择时）：首个有效交易日收盘价整手买入（含费用），"
            "持有到期末；持有期指标未扣尚未发生的卖出费用，另列“若期末按收盘价卖出并扣卖出费用”的净口径。"
        ),
    )
    p_etf.add_argument(
        "--codes",
        default=DEFAULT_ETF_CODES,
        metavar="CODES",
        help=f"逗号分隔的 ETF 代码（默认 {DEFAULT_ETF_CODES}；如 518880,510300）",
    )
    p_etf.add_argument(
        "--start",
        default=DEFAULT_ETF_START,
        metavar="YYYYMMDD",
        help=f"请求起始日（含；须不早于缓存首日；YYYYMMDD 或 YYYY-MM-DD；默认 {DEFAULT_ETF_START}）",
    )
    p_etf.add_argument(
        "--end",
        default=DEFAULT_ETF_END,
        metavar="YYYYMMDD",
        help=f"请求结束日（含；须不晚于缓存末日；默认 {DEFAULT_ETF_END}）",
    )
    p_etf.add_argument(
        "--capital",
        type=float,
        default=DEFAULT_CAPITAL,
        metavar="YUAN",
        help=f"每只 ETF 独立起算的初始资金（元；有限正数；默认 {DEFAULT_CAPITAL:g}）",
    )
    p_etf.add_argument(
        "--out",
        default=None,
        metavar="DIR",
        help="输出目录（必须不存在；已存在须配合 --overwrite；默认 output/stage4/etf_<YYYYMMDD_HHMMSS>）",
    )
    p_etf.add_argument(
        "--etf-cache-dir",
        default=None,
        metavar="DIR",
        help="ETF 前复权缓存目录（默认 data/cache/etf_bs；测试 / 调试用）",
    )
    p_etf.add_argument(
        "--overwrite",
        action="store_true",
        help="允许整体替换已存在的输出目录（默认拒绝覆盖；拒绝覆盖只读数据目录与工作区受保护目录）",
    )
    return parser


# ---------------------------------------------------------------------------
# 错误输出 / validate
# ---------------------------------------------------------------------------


def _validate_failure(
    args: argparse.Namespace,
    *,
    stage_id: str | None,
    errors: list[dict[str, str]],
    text: str,
    context: str,
) -> int:
    """validate 失败：--json 时 stdout 只输出机器可读信封；stderr 仍给一行中文错误；exit 2。"""
    if getattr(args, "json", False):
        payload = {"ok": False, "stage_id": stage_id, "errors": errors, "warnings": []}
        print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
        print(
            f"错误：stage 校验失败（{len(errors)} 项错误）；stage_id={stage_id!r}；来源：{context}",
            file=sys.stderr,
        )
    else:
        print(f"错误：{text}", file=sys.stderr)
        print(
            "提示：请按错误路径（errors[].path，相对 stage JSON）修改后重试；加 --json 可获得机器可读错误。",
            file=sys.stderr,
        )
    return 2


def _cmd_validate(args: argparse.Namespace) -> int:
    """validate 子命令：只读输入、只打印；任何失败都返回 2，不打印 traceback。"""
    stage_path = str(args.stage)
    try:
        spec = load_stage_file(args.stage)
    except StageValidationError as exc:
        return _validate_failure(
            args,
            stage_id=exc.stage_id,
            errors=[dict(error) for error in exc.errors],
            text=str(exc),
            context=stage_path,
        )
    except OSError as exc:
        message = f"无法读取 stage 文件 {stage_path}：{exc}"
        return _validate_failure(
            args,
            stage_id=None,
            errors=[{"path": "$", "message": message}],
            text=message,
            context=stage_path,
        )
    except RecursionError as exc:
        message = f"stage 文件嵌套过深，校验递归失败：{stage_path}（{type(exc).__name__}: {exc}）"
        return _validate_failure(
            args,
            stage_id=None,
            errors=[{"path": "$", "message": message}],
            text=message,
            context=stage_path,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 边界：预期外错误也不得打印 traceback
        message = f"校验 stage 时发生未预期错误（{type(exc).__name__}）：{exc}"
        return _validate_failure(
            args,
            stage_id=None,
            errors=[{"path": "$", "message": message}],
            text=message,
            context=stage_path,
        )

    if args.json:
        payload = {"ok": True, "stage_id": spec.stage_id, "errors": [], "warnings": []}
        print(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    else:
        print(f"校验通过：{spec.stage_id}（{spec.name}）")
        print(f"来源：{stage_path}")
        print("校验为离线静态校验：不读取行情、不执行表达式、不写任何文件。")
    return 0


# ---------------------------------------------------------------------------
# 参数校验小工具
# ---------------------------------------------------------------------------


def _parse_date_arg(value: Any, *, flag: str) -> str:
    """校验命令行日期（YYYYMMDD / YYYY-MM-DD）并返回 ISO ``YYYY-MM-DD``。"""
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value.strip()):
        raise ValueError(f"{flag} 日期格式非法：{value!r}（应为 YYYYMMDD 或 YYYY-MM-DD，如 20100104 或 2010-01-04）")
    text = value.strip()
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.strftime("%Y-%m-%d")
    raise ValueError(f"{flag} 不是合法日期：{value!r}（应为 YYYYMMDD 或 YYYY-MM-DD，如 20100104 或 2010-01-04）")


def _parse_capital_arg(value: Any, *, flag: str = "--capital") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{flag} 必须是有限正数（>0），收到 {value!r}")
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{flag} 必须是有限正数（>0 且有限，不能为 NaN / Inf / 0 / 负数），收到 {value!r}")
    return number


def _parse_codes_arg(value: Any, *, flag: str = "--codes") -> list[str]:
    if value is None:
        raise ValueError(f"{flag} 不能为空：需要逗号分隔的代码列表（如 sh600000,sz000001）")
    tokens = [token.strip() for token in str(value).split(",")]
    tokens = [token for token in tokens if token]
    if not tokens:
        raise ValueError(f"{flag} 不能为空：需要逗号分隔的代码列表（如 sh600000,sz000001）")
    return tokens


def _load_stage_for_backtest(path_text: str) -> StageSpec:
    """加载 stage；OSError 补中文与路径上下文（StageValidationError 原样交给 main 打印）。"""
    try:
        return load_stage_file(path_text)
    except StageValidationError:
        raise
    except OSError as exc:
        raise OSError(f"无法读取 stage 文件 {path_text}：{exc}") from exc
    except RecursionError as exc:
        raise ValueError(f"stage 文件嵌套过深，无法加载：{path_text}（{type(exc).__name__}: {exc}）") from exc


def _resolve_out(out_text: Any, *, overwrite: bool) -> Path:
    """校验 --out：默认拒绝任何已存在路径；源码树 / 只读数据 / 共享输出根一律拒绝（与 --overwrite 无关）。

    允许的输出位置（两种模式共同）：
    - 工作区内：**仅** ``output/stage4/<严格子目录>``（不能是工作区根、``output/``、``output/stage4/``
      本身或 ``output/`` 下其它目录；``bubble/``、``tests/``、``docs/``、``stages/``、``config/``、
      ``skills/``、``.workbuddy/`` 等源码/文档/数据目录全部拒绝，即使 --overwrite 也不允许整目录替换）；
    - 工作区外：任意非受保护目录（如 pytest ``tmp_path``、系统临时目录），供测试 / 显式 ``--out`` 使用。

    另外 ``--overwrite`` 不允许目标为工作区根 / 其上级 / 当前工作目录 / 其上级。
    """
    if not isinstance(out_text, str) or not out_text.strip():
        raise ValueError("--out 不能为空：请提供一个输出目录（或省略以使用默认 output/stage4/... 路径）")
    out = Path(out_text)
    try:
        resolved = out.resolve()
    except OSError as exc:  # pragma: no cover - 极端路径
        raise ValueError(f"--out 路径无法解析：{out_text!r}（{exc}）") from exc
    workspace = _WORKSPACE_ROOT.resolve()
    stage4_root = (workspace / "output" / "stage4").resolve()

    # 1) 只读数据目录：即使 --overwrite 也绝不写入（stock data/、data/、.workbuddy/）。
    for root in (workspace / "stock data", workspace / "data", workspace / ".workbuddy"):
        root_resolved = root.resolve()
        if resolved == root_resolved or resolved.is_relative_to(root_resolved):
            raise ValueError(
                f"输出目录不能位于只读数据目录内：{out}（解析为 {resolved}；只读目录：{root_resolved}）"
            )

    # 2) 工作区内的任何路径：只允许 output/stage4/<严格子目录>。
    #    源码 / 测试 / 文档 / 配置 / stages / skills / output 根 / output/stage4 根一律拒绝，
    #    且与是否 --overwrite 无关（无 overwrite 也不允许在源码树中新建目录 / 写产物）。
    if resolved.is_relative_to(workspace):
        if not (resolved != stage4_root and resolved.is_relative_to(stage4_root)):
            raise ValueError(
                f"为安全起见，工作区内的输出目录只能是 output/stage4/ 下的具体子目录（不能是工作区根、"
                f"output/、output/stage4/ 本身或 output/ 下其它目录，也不能写入 bubble/、tests/、docs/、"
                f"stages/、config/、skills/、.workbuddy/ 等源码/文档/数据目录）：{out}"
                f"（解析为 {resolved}；允许根：{stage4_root}）；工作区外临时目录可用 --out 指定"
            )

    if overwrite:
        # 3) --overwrite 不允许目标是工作区根 / 其上级，或当前工作目录 / 其上级。
        if workspace.is_relative_to(resolved):
            raise ValueError(
                f"为安全起见，--overwrite 不允许覆盖工作区根或其上级：{out}（解析为 {resolved}；工作区：{workspace}）"
            )
        cwd = Path.cwd().resolve()
        if resolved == cwd or cwd.is_relative_to(resolved):
            raise ValueError(
                f"为安全起见，--overwrite 不允许覆盖当前工作目录或其上级：{out}（解析为 {resolved}；当前目录：{cwd}）"
            )

    if out.exists() or out.is_symlink():
        if not out.is_dir():
            raise ValueError(f"输出路径已存在且不是目录：{out}（不能作为输出目录）")
        if not overwrite:
            raise ValueError(
                f"输出目录已存在：{out}；不会覆盖已有输出（请换一个 --out 目录，或加 --overwrite 显式覆盖）"
            )
    return out


def _default_out(stem: str) -> Path:
    """默认输出目录：``output/stage4/<stem>_<YYYYMMDD_HHMMSS>``；同秒冲突自动加 ``_2``、``_3``…"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = Path("output") / "stage4"
    candidate = base / f"{stem}_{stamp}"
    counter = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = base / f"{stem}_{stamp}_{counter}"
        counter += 1
    return candidate


# ---------------------------------------------------------------------------
# 原子输出：临时目录 + 整体替换
# ---------------------------------------------------------------------------


def _commit_staging(staging: Path, out: Path, *, overwrite: bool) -> None:
    """把已完整写好的临时目录提交为最终输出目录；覆盖时先备份旧目录，失败回滚。"""
    backup: Path | None = None
    if out.exists() or out.is_symlink():
        if not overwrite:
            raise ValueError(
                f"输出目录已存在：{out}；不会覆盖已有输出（请换一个 --out 目录，或加 --overwrite 显式覆盖）"
            )
        if not out.is_dir():
            raise ValueError(f"输出路径已存在且不是目录：{out}（不能作为输出目录）")
        backup = out.parent / f".{out.name}.old-{uuid.uuid4().hex}"
        os.rename(out, backup)
    try:
        os.rename(staging, out)
    except BaseException:
        if backup is not None and backup.exists() and not out.exists():
            try:
                os.rename(backup, out)
            except OSError:  # pragma: no cover - 回滚失败不掩盖原始异常
                pass
        raise
    if backup is not None:
        try:
            if backup.is_symlink() or backup.is_file():
                backup.unlink()
            else:
                shutil.rmtree(backup)
        except OSError:  # pragma: no cover - 旧目录清理失败不影响已提交的新输出
            pass


def _write_outputs_transactionally(out: Path, *, overwrite: bool, writer: Callable[[Path], Any]) -> None:
    """在 ``out`` 的同级临时目录写产物，全部成功后整体 rename；失败清理临时目录、保留旧输出。"""
    parent = out.parent if str(out.parent) else Path(".")
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.staging-", dir=parent))
    committed = False
    try:
        writer(staging)
        _commit_staging(staging, out, overwrite=overwrite)
        committed = True
    finally:
        if not committed:
            shutil.rmtree(staging, ignore_errors=True)


# ---------------------------------------------------------------------------
# 中文摘要输出
# ---------------------------------------------------------------------------


def _print_stock_summary(result: Any, out: Path, *, codes: Sequence[str] | None = None) -> None:
    summary = result.summary
    metrics = summary.get("metrics") or {}
    counts = summary.get("counts") or {}
    data_summary = summary.get("data_summary") or {}
    skipped = int(data_summary.get("stocks_skipped_empty", 0) or 0) + int(
        data_summary.get("stocks_skipped_no_data_in_range", 0) or 0
    )
    if codes is None:
        scope_text = "全市场口径（数据目录内全部股票）"
    else:
        scope_text = (
            f"--codes 子集（{len(codes)} 只指定：{'、'.join(str(code) for code in codes)}；"
            "非全市场，结果仅代表该子集）"
        )
    lines = [
        "Stage 4 选股回测完成",
        f"  Stage：{summary.get('stage_id')}（{summary.get('stage_name')}）",
        f"  范围：{scope_text}",
        f"  实际区间：{summary.get('start_date')} ~ {summary.get('end_date')}"
        f"（{data_summary.get('trading_days', metrics.get('trading_days', '?'))} 个交易日）",
        f"  参与股票：{data_summary.get('stocks_simulated', '?')} 只（股票池 {data_summary.get('stocks_in_universe', '?')} 只；"
        f"跳过空 / 无行情 {skipped} 只）",
        f"  候选 / 买入 / 卖出：{counts.get('candidates_total', '?')} / {counts.get('buys', '?')} / {counts.get('sells', '?')}",
        f"  期末权益：{_fmt_money(metrics.get('final_equity'))} 元（初始 {_fmt_money(summary.get('initial_capital'))} 元；未扣尚未发生的卖出费用）",
        f"  总收益：{_fmt_pct(metrics.get('total_return'))}",
        f"  年化收益：{_fmt_pct(metrics.get('annualized_return'))}（自然日 365 天）",
        f"  最大回撤：{_fmt_pct(metrics.get('max_drawdown'))}",
        f"  非有限事件：{counts.get('nonfinite_events', 0)}（有效数据上的算术非有限按“不触发”处理并计数；"
        f"strict_nonfinite={bool(summary.get('strict_nonfinite'))}）",
    ]
    warnings = summary.get("warnings") or []
    if warnings:
        lines.append("  警告：")
        lines += [f"    - {warning}" for warning in warnings]
    else:
        lines.append("  警告：无")
    lines += [
        f"  输出目录：{out}",
        f"  输出文件：{'、'.join(STOCK_OUTPUT_FILES)}",
        "  声明：样本内历史回测，不构成收益承诺，不构成投资建议；前复权近似；成本按 DEFAULT_PARAMS；"
        "K 线分（K线分）仅用于排序、未验证；无 API / 无实时数据 / 无 UI / 不接 TuShare；详见 report.md。",
    ]
    print("\n".join(lines))


def _print_etf_summary(results: Sequence[Any], out: Path, *, start: str, end: str, capital: float) -> None:
    codes = "、".join(result.code for result in results)
    effective_start = min(result.summary["start_date"] for result in results)
    effective_end = max(result.summary["end_date"] for result in results)
    lines = [
        "Stage 4 ETF 买入持有对比完成",
        f"  请求区间：{start} ~ {end}；实际覆盖：{effective_start} ~ {effective_end}",
        f"  初始资金：{_fmt_money(capital)} 元/只；ETF：{codes}",
        "",
        '持有期口径（未扣卖出费用；metrics / summary["final_equity"]）：',
        "| 代码 | 买入日 | 买入价 | 股数 | 买入费用 | 期末收盘 | 期末权益（未扣卖出费用） | 总收益 | 年化收益 | 最大回撤 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for result in results:
        summary = result.summary
        metrics = result.metrics
        lines.append(
            f"| {result.code} | {summary['buy_date']} | {_fmt_ratio(summary['buy_price'], 4)} | "
            f"{summary['shares']} | {_fmt_money(summary['buy_cost'])} | {_fmt_ratio(summary['final_close'], 4)} | "
            f"{_fmt_money(summary['final_equity'])} | {_fmt_pct(metrics.get('total_return'))} | "
            f"{_fmt_pct(metrics.get('annualized_return'))} | {_fmt_pct(metrics.get('max_drawdown'))} |"
        )
    lines += [
        "",
        '若期末按收盘价卖出并扣卖出费用（净口径，假设；net_after_sell / summary["final_equity_after_sell"]）：',
        "| 代码 | 卖出假设日 | 卖出价 | 卖出费用 | 净期末权益（扣卖出费用） | 净总收益 | 净年化收益 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for result in results:
        net = result.net_after_sell
        lines.append(
            f"| {result.code} | {net['sell_date']} | {_fmt_ratio(net['sell_price'], 4)} | "
            f"{_fmt_money(net['sell_cost'])} | {_fmt_money(net['final_equity'])} | "
            f"{_fmt_pct(net.get('total_return'))} | {_fmt_pct(net.get('annualized_return'))} |"
        )
    files = ["summary.json", "etf_comparison.csv"]
    files += [f"daily_{result.code}.csv" for result in results]
    files += [f"trades_{result.code}.csv" for result in results]
    files.append("report.md")
    lines += [
        "",
        "  说明：持有期口径的 final_equity 未扣尚未发生的卖出费用；净口径为“若期末按收盘价卖出并扣卖出费用（含印花税）”的假设，"
        "两者不可混用；trades_<code>.csv 仅买入成交、不写卖出成交行。",
        f"  输出目录：{out}",
        f"  输出文件：{'、'.join(files)}",
        "  声明：样本内历史回测，不构成收益承诺，不构成投资建议；前复权缓存；成本按 DEFAULT_PARAMS；"
        "K 线分（K线分）未验证（ETF 不使用 K 线分）；无 API / 无实时数据 / 无 UI / 不接 TuShare；详见 report.md。",
    ]
    print("\n".join(lines))


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------


def _cmd_stock_backtest(args: argparse.Namespace) -> int:
    start_iso = _parse_date_arg(args.start, flag="--start")
    end_iso = _parse_date_arg(args.end, flag="--end")
    if start_iso > end_iso:
        raise ValueError(f"--start（{start_iso}）不能晚于 --end（{end_iso}）")
    capital = _parse_capital_arg(args.capital, flag="--capital")
    codes = _parse_codes_arg(args.codes, flag="--codes") if args.codes is not None else None

    out: Path | None = None
    if args.out is not None:
        out = _resolve_out(args.out, overwrite=bool(args.overwrite))

    stage = _load_stage_for_backtest(args.stage)
    if out is None:
        out = _resolve_out(str(_default_out(stage.stage_id)), overwrite=False)

    data_dir = Path(args.data_dir) if args.data_dir else STOCK_DATA_DIR
    index_path = Path(args.index_path) if args.index_path else DEFAULT_INDEX_PATH
    breadth_path = Path(args.breadth_path) if args.breadth_path else DEFAULT_BREADTH_PATH

    result = run_stock_simulation(
        stage,
        start=start_iso,
        end=end_iso,
        initial_capital=capital,
        codes=codes,
        data_dir=data_dir,
        index_path=index_path,
        breadth_path=breadth_path,
        strict_nonfinite=bool(args.strict_nonfinite),
    )
    _write_outputs_transactionally(
        out,
        overwrite=bool(args.overwrite),
        writer=lambda directory: write_stock_outputs(result, directory, codes=codes),
    )
    _print_stock_summary(result, out, codes=codes)
    return 0


def _cmd_etf_backtest(args: argparse.Namespace) -> int:
    start_iso = _parse_date_arg(args.start, flag="--start")
    end_iso = _parse_date_arg(args.end, flag="--end")
    if start_iso > end_iso:
        raise ValueError(f"--start（{start_iso}）不能晚于 --end（{end_iso}）")
    capital = _parse_capital_arg(args.capital, flag="--capital")
    codes = _parse_codes_arg(args.codes, flag="--codes")

    out: Path | None = None
    if args.out is not None:
        out = _resolve_out(args.out, overwrite=bool(args.overwrite))

    cache_dir = Path(args.etf_cache_dir) if args.etf_cache_dir else ETF_CACHE_DIR
    results = run_etf_buy_hold(
        codes,
        start=start_iso,
        end=end_iso,
        initial_capital=capital,
        cache_dir=cache_dir,
    )
    if out is None:
        out = _resolve_out(str(_default_out("etf")), overwrite=False)

    _write_outputs_transactionally(
        out,
        overwrite=bool(args.overwrite),
        writer=lambda directory: write_etf_outputs(
            results,
            out_dir=directory,
            start=start_iso,
            end=end_iso,
            initial_capital=capital,
        ),
    )
    _print_etf_summary(results, out, start=start_iso, end=end_iso, capital=capital)
    return 0


# ---------------------------------------------------------------------------
# 公共入口
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 主入口：返回退出码（0 成功；2 校验 / 数据 / 参数 / 写盘错误）；不向调用方抛预期内异常。"""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.command == "validate":
            return _cmd_validate(args)
        if args.command == "stock-backtest":
            return _cmd_stock_backtest(args)
        if args.command == "etf-backtest":
            return _cmd_etf_backtest(args)
        raise ValueError(f"未知子命令：{args.command!r}（仅支持 validate / stock-backtest / etf-backtest）")
    except StageValidationError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except (ValueError, OSError, RecursionError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI 边界：任何未预期错误都不打印 traceback
        print(f"错误：内部错误（{type(exc).__name__}）：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
