"""Bubble Stage 4 报告输出：股票全市场模拟与 ETF 买入持有对比的 JSON / CSV / Markdown 产物。

公共接口（Task 6 计划固定）::

    write_stock_outputs(result: SimulationResult, out_dir: str | Path) -> Path
    write_etf_outputs(results: Sequence[EtfResult], *, out_dir, start, end, initial_capital) -> Path

设计要点
--------
- **机器优先、字段稳定**：JSON 严格（``allow_nan=False``）；CSV 列顺序与模拟器 / ETF 表列
  顺序一致；日期统一 ISO ``YYYY-MM-DD``；空表也保留表头。
- **不编造**：股票 ``summary.json`` 就是 ``result.summary``；报告正文的所有数字/计数/告警均来自
  result（或 ETF 的 summary / metrics / net_after_sell），只做 2~4 位小数显示，不重算指标。
- **两种 ETF 口径不混用**：``summary["final_equity"]`` / ``metrics`` = 未扣尚未发生的卖出费用
  （持有期口径）；``net_after_sell["final_equity"]`` / ``summary["final_equity_after_sell"]`` =
  若期末按收盘价卖出并扣卖出费用（净口径、假设）。报告分两张表、两份说明分别标注。
- **不覆盖**：输出目录必须不存在或为空；非空目录抛 ``FileExistsError``（CLI 的 ``--overwrite``
  通过"临时目录 + 整体替换"实现，不调用本模块覆盖写）。失败的写入会清理本次已写文件。
- **确定性**：股票产物逐字节确定；ETF 仅 ``summary.json.metadata.generated_at`` 为生成时间，
  其余内容确定。

本模块不联网、不读取真实行情、不写日志；只写 ``out_dir`` 下的产物文件。
"""

from __future__ import annotations

import json
import math
import os
import platform
import re
import tempfile
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

__all__ = ["write_stock_outputs", "write_etf_outputs"]

# 输出文件清单（稳定；CLI 打印与报告"输出文件"一节共用）。
STOCK_OUTPUT_FILES: tuple[str, ...] = (
    "summary.json",
    "daily_equity.csv",
    "trades.csv",
    "candidates.csv",
    "positions.csv",
    "yearly.csv",
    "report.md",
)

# 与 simulator.py 的固定表列一致（preserve column order）。
STOCK_TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "daily_equity.csv": ("date", "cash", "market_value", "equity", "positions_count"),
    "trades.csv": (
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
    ),
    "candidates.csv": (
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
    ),
    "positions.csv": (
        "code",
        "shares",
        "entry_date",
        "entry_price",
        "last_close",
        "market_value",
        "holding_days",
    ),
}

YEARLY_COLUMNS: tuple[str, ...] = (
    "year",
    "start_date",
    "end_date",
    "start_equity",
    "end_equity",
    "return",
    "max_drawdown",
    "trading_days",
)

ETF_DAILY_COLUMNS: tuple[str, ...] = ("date", "cash", "market_value", "equity")
ETF_TRADES_COLUMNS: tuple[str, ...] = ("date", "code", "side", "price", "shares", "cost", "reason")

#: ``etf_comparison.csv`` 列顺序：先持有期（未扣卖出费用），后净卖出（扣卖出费用假设）。
#: 列名与 Task 4 的 ``summary`` / ``metrics`` / ``net_after_sell`` 键一一对应，避免二次命名歧义：
#: - ``final_equity`` = 未扣卖出费用（= metrics.final_equity = summary.final_equity）
#: - ``final_equity_after_sell`` = 扣卖出费用后（= net_after_sell.final_equity）
ETF_COMPARISON_COLUMNS: tuple[str, ...] = (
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
)

_DATE_COLUMNS: frozenset[str] = frozenset({"date", "entry_date", "exit_date"})
_DATE_FORMATS: tuple[str, ...] = ("%Y-%m-%d", "%Y%m%d")
_ETF_CODE_RE = re.compile(r"^[a-z]{2}\d{6}$")

_STOCK_REQUIRED_SUMMARY_KEYS: tuple[str, ...] = (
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
)
_STOCK_COUNT_KEYS: tuple[tuple[str, str], ...] = (
    ("candidates_total", "候选总数（进入候选集合的股票-日数）"),
    ("buys", "买入成交笔数"),
    ("sells", "卖出成交笔数"),
    ("selected", "被 k 规则选中的候选数（含执行时被拦截者）"),
    ("skipped_unaffordable", "因一手总成本 > 可用现金而跳过的候选数"),
    ("skipped_not_selected", "可负担但未进入前 k 的候选数"),
    ("blocked_closes", "平仓规则已触发但被跌停/成交价阻断的次数"),
    ("blocked_take_profits", "止盈规则已触发但被阻断的次数"),
    ("blocked_stops", "止损规则已触发但被阻断的次数"),
    ("blocked_buys", "已选中但执行时被拦截的买入次数"),
    ("nonfinite_events", "有效数据上的算术非有限事件总数"),
)

# ETF 报告 / summary.limitations 共用（纯文本；不含需要转义的 Markdown 粗体标记）。
_ETF_LIMITATIONS: tuple[str, ...] = (
    "样本内回测：仅基于本地历史 ETF 缓存（前复权）的买入持有结果，不构成收益承诺或投资建议；未做样本外 / 滚动验证。",
    "前复权：使用已前复权的本地 ETF 缓存，不再复权；与交易所原始价、分红再投资、管理费、跟踪误差等存在差异。",
    "成本假设：按 bubble.cost.DEFAULT_PARAMS 计费（佣金 3‰、双向、每笔最低 5 元；印花税 0.5‰、仅卖出；"
    "过户费 0.01‰、双向；滑点 0.1%、双向）；ETF 按统一保守成本模型处理，假设卖出也计印花税，"
    "未按 ETF 实际免印花税等规则调整。",
    "无 API / 无实时数据：离线读取本地缓存，不联网、不接行情 API、不接实盘；数据时点以本地缓存文件为准，不是实时行情或实时净值。",
    "K 线分未验证（K线分）：ETF 买入持有不套 stage、不使用 K 线分或任何择时信号；股票全市场报告中的 K 线分仅用于资金不足时排序，"
    "未验证其有效性，不宣称 alpha。",
    "无盘口 / 无冲击成本：不建模盘口、排队、成交量 / 流动性约束与冲击成本；ETF 仅按首日收盘价买入、末日收盘价（假设）卖出。",
    "ETF 净卖出假设：持有期口径（metrics / summary[\"final_equity\"]）未扣尚未发生的卖出费用；"
    "“若期末按收盘价卖出并扣卖出费用”的净口径（net_after_sell / summary[\"final_equity_after_sell\"]）"
    "仅为期末一次性假设，按 DEFAULT_PARAMS 扣卖出费用（含印花税）；trades_<code>.csv 不写卖出成交行，"
    "也不计算卖出后的逐日净值；实际 ETF 免印花税、交易规则 / 费用差异未建模。",
    "ETF 简化建模：不建模 T+1、涨跌停、停牌、成交量、折溢价、跟踪误差、管理费、分红再投资；首日收盘买入、"
    "末日假设卖出，不中途加减仓；不做“哪只更好”的结论或推荐。",
    "数据覆盖：每只 ETF 的请求区间必须落在本地缓存覆盖内（不静默缩短 / 延长）；区间内不足 2 个交易日或资金不足一手会硬失败。",
    "未验证事项：样本外表现、参数稳健性、成本 / 滑点敏感性、真实盘口与流动性、实盘可执行性、数据长期质量等均未验证；"
    "历史表现不代表未来。",
    "无 UI / 不接 TuShare：当前仅提供 CLI / 后端与 JSON / CSV / Markdown 产物，无图形界面、无定时任务、无实盘接入；"
    "本轮不接 TuShare / 其它行情 API / 实时数据，仅使用本地前复权 ETF 缓存。",
    "旧路径与阶段 3：旧 paper/pipeline 已迁移至收盘成交规则（legacy 语义保留，见 docs/rule-corrections.md）；"
    "本 Stage 4 为独立包，不改旧账本、无真实旧账本；阶段 3 的 permanent / household / risk_study 未改。",
    "不构成投资建议：本报告仅供研究 / 审计，不应作为投资决策依据。",
)


# ---------------------------------------------------------------------------
# 小工具：格式化 / 转义 / 日期 / JSON
# ---------------------------------------------------------------------------


def _md(value: Any) -> str:
    """Markdown 表格 / 列表单元安全文本（不改变中文与普通字符）。"""
    return str(value).replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


def _fmt_money(value: Any) -> str:
    """金额显示：2 位小数、无千分位；None / 非有限 -> 不可用。"""
    if value is None or isinstance(value, bool):
        return "不可用"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "不可用"
    if not math.isfinite(number):
        return "不可用"
    return f"{number:.2f}"


def _fmt_pct(value: Any) -> str:
    """比例（0.1234 -> 12.34%）显示；None / 非有限 -> 不可用。"""
    if value is None or isinstance(value, bool):
        return "不可用"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "不可用"
    if not math.isfinite(number):
        return "不可用"
    return f"{number * 100:.2f}%"


def _fmt_ratio(value: Any, digits: int = 4) -> str:
    """比率显示（Calmar、profit factor 等）；None / 非有限 -> 不可用。"""
    if value is None or isinstance(value, bool):
        return "不可用"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "不可用"
    if not math.isfinite(number):
        return "不可用"
    return f"{number:.{int(digits)}f}"


def _fmt_int(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return "不可用"
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return "不可用"


def _fmt_timestamp(value: Any) -> str:
    """把 datetime64 / Timestamp / date / ISO 字符串统一为 ``YYYY-MM-DD``（空值 -> 空串）。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    try:
        return pd.Timestamp(value).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return _md(value)


def _normalize_date(value: Any, *, label: str) -> str:
    """校验并规范化请求日期（支持 YYYYMMDD / YYYY-MM-DD / date 类），返回 ISO。"""
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return pd.Timestamp(value).strftime("%Y-%m-%d")
    if not isinstance(value, str):
        raise TypeError(f"{label} 必须是日期字符串（YYYYMMDD 或 YYYY-MM-DD），收到 {type(value).__name__}")
    text = value.strip()
    if not text:
        raise ValueError(f"{label} 不能为空（应为 YYYYMMDD 或 YYYY-MM-DD）")
    for fmt in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.strftime("%Y-%m-%d")
    raise ValueError(f"{label} 日期格式非法：{value!r}（应为 YYYYMMDD 或 YYYY-MM-DD，如 20100104 或 2010-01-04）")


def _validate_capital(value: Any, *, label: str = "initial_capital") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise TypeError(f"{label} 必须是有限正数（数值），收到 {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{label} 必须是有限正数，收到 {value!r}")
    return number


def _coerce_out_dir(out_dir: Any) -> Path:
    if isinstance(out_dir, Path):
        return out_dir
    if isinstance(out_dir, str):
        if not out_dir.strip():
            raise ValueError("out_dir 不能为空")
        return Path(out_dir)
    raise TypeError(f"out_dir 必须是 str 或 Path，收到 {type(out_dir).__name__}")


def _json_default(value: Any) -> Any:
    """只允许 numpy 标量与日期；其余类型一律拒绝，避免把非 JSON 值（或 NaN）悄悄写入。"""
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"非有限浮点数 {value!r} 不能写入严格 JSON")
        return number
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return _fmt_timestamp(value)
    raise TypeError(f"无法序列化为严格 JSON 的类型：{type(value).__name__}（值 {value!r}）")


def _dump_json(payload: Any, *, label: str = "JSON") -> str:
    """严格 JSON 文本（``allow_nan=False``；中文不转义；2 空格缩进；末尾换行）。"""
    try:
        return (
            json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
                indent=2,
                default=_json_default,
            )
            + "\n"
        )
    except ValueError as exc:
        raise ValueError(f"{label} 含非有限数值或无法严格序列化（allow_nan=False）：{exc}") from exc


# ---------------------------------------------------------------------------
# 原子写文件 / 输出目录
# ---------------------------------------------------------------------------


def _atomic_write_text(path: Path, text: str) -> None:
    """同目录临时文件 + ``os.replace``：单个文件要么完整落盘，要么不存在。"""
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:  # pragma: no cover - 清理失败不掩盖原始异常
            pass
        raise


def _write_text_files(out: Path, files: Mapping[str, str]) -> None:
    """把已序列化的文件写入目录；拒绝非空目录；失败清理本次已写文件。"""
    created_dir = False
    if not out.exists():
        out.mkdir(parents=True)
        created_dir = True
    elif not out.is_dir():
        raise FileExistsError(f"输出路径已存在且不是目录：{out}（不能作为输出目录）")
    else:
        try:
            next(out.iterdir())
        except StopIteration:
            pass
        else:
            raise FileExistsError(
                f"输出目录已存在且非空，拒绝覆盖：{out}（请换一个输出目录；CLI 可用 --overwrite 显式整体替换）"
            )

    written: list[Path] = []
    try:
        for name, text in files.items():
            target = out / name
            _atomic_write_text(target, text)
            written.append(target)
    except BaseException:
        for target in written:
            try:
                target.unlink(missing_ok=True)
            except OSError:  # pragma: no cover
                pass
        if created_dir:
            try:
                if out.exists() and not any(out.iterdir()):
                    out.rmdir()
            except OSError:  # pragma: no cover
                pass
        raise


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------


def _table_csv(frame: Any, *, columns: Sequence[str], label: str) -> str:
    """DataFrame -> CSV 文本；保留列顺序、日期 ISO、空表保留表头。"""
    if not isinstance(frame, pd.DataFrame):
        raise TypeError(f"{label} 必须是 pandas.DataFrame，收到 {type(frame).__name__}")
    columns = [str(column) for column in columns]
    data = frame.copy()
    if len(data.columns) == 0:
        # 完全空的 DataFrame（连列都没有）：按稳定表头输出空表。
        data = pd.DataFrame(columns=columns)
    else:
        missing = [column for column in columns if column not in data.columns]
        if missing:
            raise ValueError(f"{label} 缺少必需列：{', '.join(missing)}（实际列：{', '.join(map(str, data.columns))}）")
        data = data[list(data.columns)]
    for column in data.columns:
        if column in _DATE_COLUMNS:
            data[column] = pd.to_datetime(data[column], errors="raise").dt.strftime("%Y-%m-%d")
    return data.to_csv(index=False, lineterminator="\n")


def _yearly_csv(summary: Mapping[str, Any]) -> str:
    yearly = summary.get("yearly")
    if yearly is None:
        yearly = []
    if not isinstance(yearly, list):
        raise ValueError(f"summary['yearly'] 必须是 list，收到 {type(yearly).__name__}")
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(yearly):
        if not isinstance(item, Mapping):
            raise ValueError(f"summary['yearly'][{index}] 必须是 dict，收到 {type(item).__name__}")
        rows.append({column: item.get(column) for column in YEARLY_COLUMNS})
    frame = pd.DataFrame(rows, columns=list(YEARLY_COLUMNS))
    return frame.to_csv(index=False, lineterminator="\n")


# ---------------------------------------------------------------------------
# 股票：报告正文
# ---------------------------------------------------------------------------


def _mapping_or_empty(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _normalize_scope_codes(codes: Any) -> list[str] | None:
    """校验可选的 ``codes``（仅用于 report.md 的范围说明，不改变 summary / 模拟）。"""
    if codes is None:
        return None
    if isinstance(codes, (str, bytes, Mapping)):
        raise TypeError("codes 必须是代码序列（如 ['sh600000', 'sz000001']）或 None，不能是单个字符串 / 映射")
    try:
        items = list(codes)
    except TypeError as exc:
        raise TypeError(f"codes 必须是代码序列（如 ['sh600000']）或 None，收到 {type(codes).__name__}") from exc
    if not items:
        raise ValueError("codes 不能为空列表：全市场口径请省略该参数或传 None")
    normalized: list[str] = []
    for index, item in enumerate(items):
        if not isinstance(item, str) or not item.strip():
            raise TypeError(f"codes[{index}] 必须是非空字符串，收到 {type(item).__name__}（{item!r}）")
        normalized.append(item.strip())
    return normalized


def _stock_report_markdown(result: Any, summary: Mapping[str, Any], *, codes: Sequence[str] | None = None) -> str:
    metrics = _mapping_or_empty(summary.get("metrics"))
    trade_stats = _mapping_or_empty(summary.get("trade_stats"))
    counts = _mapping_or_empty(summary.get("counts"))
    data_summary = _mapping_or_empty(summary.get("data_summary"))
    yearly = summary.get("yearly") or []
    warnings = summary.get("warnings") or []
    nonfinite_examples = summary.get("nonfinite_examples") or []
    nonfinite_by_rule = _mapping_or_empty(summary.get("nonfinite_by_rule"))

    stage_id = _md(summary.get("stage_id", "?"))
    stage_name = _md(summary.get("stage_name", "?"))
    start_date = _md(summary.get("start_date", ""))
    end_date = _md(summary.get("end_date", ""))

    if codes is None:
        scope_text = (
            "全市场口径（数据目录内全部股票；若数据目录本身为自定义子集，以 `stocks_in_universe` / "
            "`stocks_simulated` 为准）"
        )
    else:
        scope_text = (
            f"`--codes` 子集（{len(codes)} 只指定：{_md('、'.join(codes))}；**非全市场**，结果仅代表该子集）"
        )

    lines: list[str] = [
        "# Stage 4 选股回测报告",
        "",
        "> **重要声明**：本报告为**历史样本内**回测（全市场或 `--codes` 子集，见下表“范围”），基于本地历史数据，"
        "不构成收益承诺或投资建议；K 线分仅用于资金不足时排序、**未验证**其有效性；详见文末“局限与未验证事项”。",
        "",
        "## 1. 回测概览",
        "",
        "| 项目 | 值 |",
        "|---|---|",
        f"| Stage | `{stage_id}`（{stage_name}） |",
        f"| 范围 | {scope_text} |",
        f"| 回测区间（实际交易日） | {start_date} ~ {end_date} |",
        f"| 初始资金（元） | {_fmt_money(summary.get('initial_capital'))} |",
        f"| 期末权益（元，未扣尚未发生的卖出费用） | {_fmt_money(metrics.get('final_equity'))} |",
        f"| 参与模拟股票数（stocks_simulated） | {_fmt_int(data_summary.get('stocks_simulated'))} |",
        f"| 交易日数 | {_fmt_int(metrics.get('trading_days', data_summary.get('trading_days')))} |",
        f"| 候选数 / 买入笔数 / 卖出笔数 | {_fmt_int(counts.get('candidates_total'))} / "
        f"{_fmt_int(counts.get('buys'))} / {_fmt_int(counts.get('sells'))} |",
        f"| 期末持仓数 | {_fmt_int(data_summary.get('end_positions_count'))} |",
        "",
        "## 2. 绩效指标",
        "",
        "> 口径：`performance_metrics`。年化按自然日 365 天；最大回撤为正幅度、以初始资金为起始基线；"
        "期末不强制平仓，股票期末持仓按最后可用收盘价估值；**持有期权益未扣尚未发生的卖出费用**。"
        "`summary` 无顶层 `final_equity`，期末权益取 `metrics[\"final_equity\"]`。",
        "",
        "| 指标 | 值 |",
        "|---|---:|",
        f"| 初始资金（元） | {_fmt_money(metrics.get('initial_capital', summary.get('initial_capital')))} |",
        f"| 期末权益（元） | {_fmt_money(metrics.get('final_equity'))} |",
        f"| 总收益 | {_fmt_pct(metrics.get('total_return'))} |",
        f"| 年化收益（自然日 365 天） | {_fmt_pct(metrics.get('annualized_return'))} |",
    ]

    mdd = metrics.get("max_drawdown")
    peak = metrics.get("max_drawdown_peak_date")
    trough = metrics.get("max_drawdown_trough_date")
    if mdd is None:
        mdd_text = "不可用"
    else:
        try:
            mdd_zero = float(mdd) == 0.0
        except (TypeError, ValueError):
            mdd_zero = False
        if mdd_zero:
            mdd_text = f"{_fmt_pct(mdd)}（无回撤；峰 / 谷：无）"
        else:
            mdd_text = f"{_fmt_pct(mdd)}（峰：{_md(peak) if peak else '初始资金基线'}；谷：{_md(trough) if trough else '无'}）"
    lines += [
        f"| 最大回撤 | {mdd_text} |",
        f"| 年化波动率 | {_fmt_pct(metrics.get('annualized_volatility'))} |",
        f"| Calmar | {_fmt_ratio(metrics.get('calmar'), 4)} |",
        f"| 交易日数 / 自然日数 | {_fmt_int(metrics.get('trading_days'))} / {_fmt_int(metrics.get('calendar_days'))} |",
        f"| 实际首 / 末交易日 | {_md(metrics.get('start_date', start_date))} ~ {_md(metrics.get('end_date', end_date))} |",
        "",
        "## 3. 交易统计（FIFO 完整往返，净口径）",
        "",
        "| 指标 | 值 |",
        "|---|---:|",
        f"| 完整往返（FIFO 配对段数） | {_fmt_int(trade_stats.get('round_trips'))} |",
        f"| 盈利 / 亏损（笔） | {_fmt_int(trade_stats.get('wins'))} / {_fmt_int(trade_stats.get('losses'))} |",
        f"| 胜率 | {_fmt_pct(trade_stats.get('win_rate'))} |",
        f"| 总净盈亏（元） | {_fmt_money(trade_stats.get('total_profit'))} |",
        f"| 平均每笔净盈亏（元） | {_fmt_money(trade_stats.get('avg_profit'))} |",
        f"| 平均每笔净收益率 | {_fmt_pct(trade_stats.get('avg_return'))} |",
        f"| 盈亏比（profit factor） | {_fmt_ratio(trade_stats.get('profit_factor'), 2)} |",
        "",
        "> 仅统计已由卖出配对的 FIFO 完整往返（净口径：已扣买卖两侧分摊费用）；期末未平仓持仓不计入；"
        "0 笔完整往返时胜率 / 盈亏比显示“不可用”。",
        "",
        "## 4. 计数统计",
        "",
        "| 计数键 | 说明 | 值 |",
        "|---|---|---:|",
    ]
    for key, description in _STOCK_COUNT_KEYS:
        lines.append(f"| `{key}` | {description} | {_fmt_int(counts.get(key))} |")

    lines += [
        "",
        "> `candidates_total = selected + skipped_unaffordable + skipped_not_selected`；"
        "`blocked_*` 为被跌停 / 成交价 / 执行校验阻断的次数（不穿透到低优先级规则）；"
        "`nonfinite_events` 为有效数据上的算术非有限事件总数（并非 `strict_nonfinite` 硬失败）；"
        "计数中**没有**聚合 `blocked` 键，请使用 `blocked_closes` / `blocked_take_profits` / `blocked_stops` / `blocked_buys` 分项。",
        "",
        "## 5. 年度表现",
        "",
    ]
    if not yearly:
        lines += ["无年度数据（`yearly` 为空）。", ""]
    else:
        lines += [
            "| 年份 | 起始日 | 结束日 | 起始权益（元） | 期末权益（元） | 年度收益 | 年内最大回撤 | 交易日数 |",
            "|---:|---|---|---:|---:|---:|---:|---:|",
        ]
        for item in yearly:
            if not isinstance(item, Mapping):
                continue
            lines.append(
                f"| {_fmt_int(item.get('year'))} | {_md(item.get('start_date', ''))} | {_md(item.get('end_date', ''))} | "
                f"{_fmt_money(item.get('start_equity'))} | {_fmt_money(item.get('end_equity'))} | "
                f"{_fmt_pct(item.get('return'))} | {_fmt_pct(item.get('max_drawdown'))} | "
                f"{_fmt_int(item.get('trading_days'))} |"
            )
        lines += [
            "",
            "> 年度口径：`yearly_performance`；年度收益以年初权益（首年为初始资金）为基数；"
            "年内最大回撤以年初权益为起始基线；不做年化；来自 `summary['yearly']`（同 `yearly.csv`）。",
            "",
        ]

    stale = data_summary.get("end_positions_without_recent_bar") or []
    stale_text = "、".join(_md(code) for code in stale) if stale else "无"
    lines += [
        "## 6. 数据快照与口径摘要（data_summary）",
        "",
        "| 项目 | 值 |",
        "|---|---|",
        f"| 股票池文件数（stocks_in_universe） | {_fmt_int(data_summary.get('stocks_in_universe'))} |",
        f"| 参与模拟股票数（stocks_simulated） | {_fmt_int(data_summary.get('stocks_simulated'))} |",
        f"| 全停牌 / 空数据跳过（stocks_skipped_empty） | {_fmt_int(data_summary.get('stocks_skipped_empty'))} |",
        f"| 区间内无行情跳过（stocks_skipped_no_data_in_range） | {_fmt_int(data_summary.get('stocks_skipped_no_data_in_range'))} |",
        f"| 交易日数（trading_days） | {_fmt_int(data_summary.get('trading_days'))} |",
        f"| 数据首 / 末交易日 | {_md(data_summary.get('start_date', start_date))} ~ {_md(data_summary.get('end_date', end_date))} |",
        f"| 是否要求指数数据（require_index） | {'是' if data_summary.get('require_index') else '否'} |",
        f"| 是否要求广度数据（require_breadth） | {'是' if data_summary.get('require_breadth') else '否'} |",
        f"| 期末持仓数（end_positions_count） | {_fmt_int(data_summary.get('end_positions_count'))} |",
        f"| 期末无近期行情持仓（end_positions_without_recent_bar） | {stale_text} |",
        "",
        f"- 前复权说明：{_md(data_summary.get('qfq_note', '不可用'))}",
        f"- K 线分说明：{_md(data_summary.get('kline_score_note', '不可用'))}",
        "- 广度口径："
        + (
            _md(data_summary.get("breadth_note"))
            if data_summary.get("breadth_note")
            else "本次未使用广度数据（require_breadth=false）。"
        ),
        f"- 成交约束：{_md(data_summary.get('constraints_note', '不可用'))}",
        "- 排名口径：`rank` 是**综合分排名**——全部候选按 `(K 线分降序, 6 位数字代码升序, 交易所前缀升序)` 的 1 基名次，"
        "先排名、后剔除一手总成本 > 可用现金的候选（不重排名）；`selected` 表示被 k 规则选中（含执行时被拦截者），"
        "**不能**由 `rank <= k` 推断（k 因资金不足缩减时，被选中的候选 `rank` 可以大于 k）；`unaffordable` 候选保留其综合分排名。",
        "- 范围口径：`stocks_in_universe` 是**本次参与集合大小**——未传 `--codes` 时为数据目录内全部股票"
        "（默认全市场，真实数据 5368 只）；传 `--codes` 时为该子集大小（**非全市场**，结果仅代表该子集）；"
        "`stocks_simulated` 为其中有区间有效行情并参与信号 / 交易的股票数。`summary.json` 严格等于 `result.summary`，"
        "本身不含子集标记；子集范围以本报告“范围”与 `stocks_in_universe` 为准。",
        "",
        "## 7. 非有限事件与警告",
        "",
        f"- 算术非有限事件总数（`counts[\"nonfinite_events\"]`）：**{_fmt_int(counts.get('nonfinite_events'))}**",
        "- `strict_nonfinite` 模式："
        + ("开启（存在事件时硬失败）" if summary.get("strict_nonfinite") else "关闭（按不触发处理并计数）"),
        "",
    ]
    if nonfinite_by_rule:
        lines += [
            "### 7.1 按规则字段计数（`nonfinite_by_rule`）",
            "",
            "| 字段 | 事件数 |",
            "|---|---:|",
        ]
        for field, value in nonfinite_by_rule.items():
            lines.append(f"| `{_md(field)}` | {_fmt_int(value)} |")
        lines.append("")
    else:
        lines += ["无按规则字段计数（`nonfinite_by_rule` 为空）。", ""]

    if nonfinite_examples:
        lines += [
            "### 7.2 最早示例（`nonfinite_examples`，最多 20 条）",
            "",
            "| 日期 | 代码 | 字段 | 表达式 |",
            "|---|---|---|---|",
        ]
        for item in nonfinite_examples:
            if not isinstance(item, Mapping):
                continue
            lines.append(
                f"| {_md(item.get('date', ''))} | {_md(item.get('code', ''))} | "
                f"`{_md(item.get('field', ''))}` | `{_md(item.get('expr', ''))}` |"
            )
        lines.append("")
    else:
        lines += ["无非有限事件示例（`nonfinite_examples` 为空）。", ""]

    if warnings:
        lines += ["### 7.3 运行警告（`warnings`）", ""]
        for warning in warnings:
            lines.append(f"- {_md(warning)}")
        lines.append("")
    else:
        lines += ["本次运行无额外警告（`warnings` 为空）。", ""]

    lines += [
        "### 7.4 非有限与阻断语义（与模拟器实现一致）",
        "",
        "- **目标价非有限 = 未触发，不消费退出路径**：`close_condition.price` / `take_profit.price` 非有限或 <= 0 时，"
        "该规则当日视为“未触发”、计对应 price 字段 1 次事件，之后仍按顺序评估 `take_profit` / `stop_loss`"
        "（不会把无效目标当作“已触发被阻断”）。",
        "- **止损为 OR，任一有限真值即卖出**：`stop_loss` 各表达式逐条求值并各自计非有限事件；只要有一个 ready 且有限的表达式为真，"
        "即触发收盘止损卖出（即使其它表达式非有限）；另一个表达式非有限只计数、不阻止该真值生效。",
        "- **入场规则 nonfinite 计数范围**：`open_condition` / `buy_condition` 在区间日历内所有已加载股票的 ready 行上评估，"
        "按“规则-股票-日”各计 1 次（含当时已持仓、退市整理、收盘涨停等股票）；该行不触发入场、不进入候选集合。",
        "- **退出规则 nonfinite 计数范围**：仅对实际被评估到的持有行计数（买入日 rel=0 不评估；停牌 / 无行不评估；"
        "被阻断或已成交的日内规则之后的低优先级规则不再评估，其 nonfinite 也不计数）。",
        "- **阻断不穿透**：已触发的 `close_condition` / `take_profit` / `stop_loss` 若因跌停或成交价非法无法成交，"
        "当日不再尝试更低优先级退出规则、不成交并计 `blocked_closes` / `blocked_take_profits` / `blocked_stops`，"
        "下一交易日按当时数据重新评估全部规则；这与“目标价非有限 = 未触发”是两种不同情形。",
        "- **strict 模式**：`--strict-nonfinite`（`strict_nonfinite=True`）时，若上述事件总数 > 0 则硬失败（exit 2）、"
        "不返回部分结果、不写任何产物；默认（关闭）按“不触发”处理并计数/告警。原始数据缺失 / 非法始终硬失败，不静默填补。",
        "",
    ]

    lines += ["## 8. 期末持仓（未强制平仓，按最后可用收盘价估值）", ""]
    positions = result.positions
    if positions is None or len(positions) == 0:
        lines += ["期末无持仓（未强制平仓）。", ""]
    else:
        lines += [
            "| 代码 | 股数 | 买入日 | 买入价 | 最后收盘 | 市值（元） | 持有交易日数 |",
            "|---|---:|---|---:|---:|---:|---:|",
        ]
        for _, row in positions.iterrows():
            lines.append(
                f"| {_md(row.get('code', ''))} | {_fmt_int(row.get('shares'))} | "
                f"{_fmt_timestamp(row.get('entry_date'))} | {_fmt_money(row.get('entry_price'))} | "
                f"{_fmt_money(row.get('last_close'))} | {_fmt_money(row.get('market_value'))} | "
                f"{_fmt_int(row.get('holding_days'))} |"
            )
        try:
            total_market_value = float(pd.to_numeric(positions["market_value"], errors="coerce").fillna(0.0).sum())
        except (KeyError, TypeError, ValueError):  # pragma: no cover - 正常表必有 market_value
            total_market_value = float("nan")
        lines += [
            "",
            f"期末共 {len(positions)} 只持仓（未强制平仓），合计市值 {_fmt_money(total_market_value)} 元；"
            "明细见 `positions.csv`；未扣尚未发生的卖出费用。",
            "",
        ]

    lines += [
        "## 9. 输出文件",
        "",
        "| 文件 | 内容 |",
        "|---|---|",
        "| `summary.json` | 机器可读摘要（Stage 参数、指标、年度、交易统计、计数、数据快照、警告、非有限事件；严格 JSON） |",
        "| `daily_equity.csv` | 每个交易日一行：`date, cash, market_value, equity, positions_count` |",
        "| `trades.csv` | 逐笔成交：日期、代码、方向、价格、股数、费用金额、原因、买入价、持有交易日数、K 线分、综合分排名、目标金额"
        "（买入 `reason=entry`；卖出 `reason=close_condition / take_profit / stop_loss`） |",
        "| `candidates.csv` | 每个候选股票-日：三个形态布尔、`bonus_score`、`rank`（综合分排名）、`selected`、`reason`、`target_amount`"
        "（`selected` 不能由 `rank <= k` 推断；`reason` 为 `selected` / `not_selected_score` / `unaffordable` / `blocked_buy`） |",
        "| `positions.csv` | 期末未平仓持仓：`code, shares, entry_date, entry_price, last_close, market_value, holding_days` |",
        "| `yearly.csv` | 年度表现（8 列；即使为空也保留表头） |",
        "| `report.md` | 本中文报告 |",
        "",
        "> 所有日期在 CSV 中为 ISO `YYYY-MM-DD`；CSV 列顺序与模拟器输出表列顺序一致；"
        "CSV 数值为程序原值（本报告正文显示为四舍五入）；`summary.json` 未被本模块增删字段。",
        "",
        "## 10. 局限与未验证事项",
        "",
        "1. **样本内回测**：全部结果来自本地历史数据（实际区间见第 1 节）；未做样本外 / 滚动 / 前瞻验证，"
        "不构成收益承诺或投资建议。",
        "2. **前复权近似**：价格为本地前收盘价链式前复权（近似 qfq，末日锚定，不单独派现），与交易所原始价 / "
        "baostock 前复权并非逐分一致；除权除息、分红再投资与税费差异未建模，不复权误差未量化。",
        "3. **成本假设**：按 `bubble.cost.DEFAULT_PARAMS` 计费（佣金 3‰、双向、每笔最低 5 元；印花税 0.5‰、仅卖出；"
        "过户费 0.01‰、双向；滑点 0.1%、双向）；未按券商实际费率 / 最低收费变化调整；成本明细仅为成交费用金额，"
        "不含管理费、数据费、税费差异等。",
        "4. **无 API / 无实时数据**：离线读取本地 CSV，不联网、不接行情 API、不接实盘；数据时点以本地文件为准，"
        "不是实时行情；无法反映运行日之后的市场变化。",
        "5. **K 线分仅用于排序、未验证**：K线分（`bonus_score`）来自 `bubble.patterns.detect_patterns`（0/1/2），"
        "只作为资金不足时选择 k 与排序的排序键并记录审计，**未验证**其选股有效性，不宣称 alpha；不作为买入前提。",
        "6. **无盘口 / 无冲击成本**：不建模盘口、排队、成交量 / 流动性约束与冲击成本；成交价按收盘价（买入 / 止损）"
        "或日内 `high / low / open` 区间（`close_condition` / `take_profit`）的规则假设成交，真实成交可能偏离。",
        "7. **成交与约束近似**：T+1、100 股整手、涨停不买 / 跌停不卖、停牌不交易、退市整理不新买；ST / 退市按逐行名称"
        "与板块阈值近似；创业板 2020-08-24 前后阈值不同；不建模 IPO 首日无涨跌幅、临时停牌等；不保证与实盘逐笔一致。",
        "8. **不强制期末平仓**：期末持仓按最后可用收盘价估值（未扣尚未发生的卖出费用）；若数据提前终止，按最后收盘"
        "继续估值并列为“期末无近期行情持仓”；退市整理 / 长期停牌持仓可能无法退出。",
        "9. **资金使用**：不加仓、不调平、不部分止盈、不做空 / 融资 / 杠杆；卖出回款当日可用于买入；未用完现金留存"
        "（现金拖累未另计）；无分红再投资。",
        "10. **非有限算术**：有效数据上的算术非有限（如除以零、无穷、<=0 的目标价等）按“不触发”处理并计数"
        "（`counts[\"nonfinite_events\"]`、`nonfinite_by_rule`、`nonfinite_examples`），语义详见第 7.4 节："
        "目标价非有限不消费退出路径；止损 OR 任一有限真值即卖；入场 nonfinite 计全部已加载股票 ready 行、"
        "退出 nonfinite 仅计实际评估的持有行；`--strict-nonfinite` 时存在事件即硬失败；原始数据缺失 / 非法则硬失败，不静默填补。",
        "11. **广度数据近似**：若使用 `up_count` / `limit_down_count`，沿用 `data/derived/breadth.csv` 的旧固定阈值口径、"
        "未重算（`limit_down_count` 不含 ST、创业板阈值未做日期感知）；本次是否使用见第 6 节。",
        "12. **相关报告口径**：ETF 买入持有对比由 `etf-backtest` 单独输出；ETF 净卖出假设（持有期权益未扣卖出费用、"
        "“若期末按收盘价卖出并扣卖出费用”为假设口径）仅用于 ETF 报告，本股票报告不混用；ETF 报告也不套用本报告的"
        "股票成交约束。",
        "13. **未验证事项**：K 线分有效性、样本外表现、参数稳健性、成本 / 滑点敏感性、真实盘口与流动性、"
        "实盘可执行性、数据长期质量等均未验证；不应据此做出投资决策。",
        "14. **不构成投资建议**：本报告仅供研究 / 审计，不构成投资建议，不应作为投资决策依据。",
        "15. **范围与旧路径**：当前仅提供 CLI / 后端与 JSON / CSV / Markdown 产物，**无 UI**（无图形界面、无定时任务、"
        "无实盘接入）；本轮**不接 TuShare**、不接其它行情 API / 实时数据（仅离线本地 CSV）。**旧 paper/pipeline 已迁移**"
        "至收盘成交规则（legacy 语义保留，见 `docs/rule-corrections.md`）；本 Stage 4 为独立包，不改旧账本、无真实旧账本；"
        "阶段 3 的 `permanent.py` / `household.py` / `risk_study.py` 未改。",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 股票：入口
# ---------------------------------------------------------------------------


def _validate_stock_result(result: Any) -> Mapping[str, Any]:
    for attribute in ("summary", "daily", "trades", "candidates", "positions"):
        if not hasattr(result, attribute):
            raise TypeError(
                f"result 必须是 SimulationResult（缺少属性 {attribute}），收到 {type(result).__name__}"
            )
    summary = result.summary
    if not isinstance(summary, Mapping):
        raise TypeError(f"result.summary 必须是 dict，收到 {type(summary).__name__}")
    missing_keys = [key for key in _STOCK_REQUIRED_SUMMARY_KEYS if key not in summary]
    if missing_keys:
        raise ValueError(f"result.summary 缺少必需键：{', '.join(missing_keys)}（应由 run_stock_simulation 生成）")
    for section in ("metrics", "trade_stats", "counts", "data_summary"):
        if not isinstance(summary.get(section), Mapping):
            raise ValueError(f"result.summary['{section}'] 必须是 dict，收到 {type(summary.get(section)).__name__}")
    missing_counts = [key for key, _ in _STOCK_COUNT_KEYS if key not in summary["counts"]]
    if missing_counts:
        raise ValueError(f"result.summary['counts'] 缺少键：{', '.join(missing_counts)}")
    if not isinstance(summary.get("yearly"), list):
        raise ValueError(f"result.summary['yearly'] 必须是 list，收到 {type(summary.get('yearly')).__name__}")
    if not isinstance(summary.get("warnings"), list):
        raise ValueError(f"result.summary['warnings'] 必须是 list，收到 {type(summary.get('warnings')).__name__}")
    for frame_name in ("daily", "trades", "candidates", "positions"):
        if not isinstance(getattr(result, frame_name), pd.DataFrame):
            raise TypeError(
                f"result.{frame_name} 必须是 pandas.DataFrame，收到 {type(getattr(result, frame_name)).__name__}"
            )
    return summary


def _stock_output_texts(result: Any, *, codes: Sequence[str] | None = None) -> dict[str, str]:
    """先在内存中序列化全部产物（任何严格 JSON / 表列错误都在落盘前暴露）。"""
    summary = _validate_stock_result(result)
    files: dict[str, str] = {}
    files["summary.json"] = _dump_json(summary, label="summary.json")
    for filename, columns in STOCK_TABLE_COLUMNS.items():
        files[filename] = _table_csv(getattr(result, _frame_name_for(filename)), columns=columns, label=filename)
    files["yearly.csv"] = _yearly_csv(summary)
    files["report.md"] = _stock_report_markdown(result, summary, codes=codes)
    # 固定输出顺序（与 STOCK_OUTPUT_FILES 一致）。
    return {name: files[name] for name in STOCK_OUTPUT_FILES}


def _frame_name_for(filename: str) -> str:
    return {
        "daily_equity.csv": "daily",
        "trades.csv": "trades",
        "candidates.csv": "candidates",
        "positions.csv": "positions",
    }[filename]


def write_stock_outputs(
    result: Any, out_dir: str | Path, *, codes: Sequence[str] | None = None
) -> Path:
    """写出股票选股模拟产物（7 个文件）并返回输出目录。

    Args:
        result: :class:`bubble.stage4.simulator.SimulationResult`（由 ``run_stock_simulation`` 生成）。
        out_dir: 输出目录；必须不存在或为空目录（非空目录抛 ``FileExistsError``，不覆盖）。
        codes: 可选（keyword-only，默认 ``None`` = 全市场口径）；本次 ``--codes`` 子集时由 CLI 传入，
            仅用于 ``report.md`` 的范围说明（明确标注“非全市场、结果仅代表该子集”）。**不写入**
            ``summary.json``（仍严格等于 ``result.summary``），不改变任何指标 / CSV；传空序列报错。

    Returns:
        实际写出产物的目录 ``Path(out_dir)``。

    Raises:
        TypeError / ValueError: ``result`` 结构或 summary 不符合约定、``codes`` 类型/空值非法、含非有限值
            或非 JSON 类型、表缺列等（均在创建任何输出之前失败）。
        FileExistsError / OSError: 输出目录非空 / 被文件占用 / 写盘失败；失败时清理本次已写文件。
    """
    out = _coerce_out_dir(out_dir)
    scope_codes = _normalize_scope_codes(codes)
    files = _stock_output_texts(result, codes=scope_codes)
    _write_text_files(out, files)
    return out


# ---------------------------------------------------------------------------
# ETF：比较表 / 信封 / 报告正文
# ---------------------------------------------------------------------------


def _req(mapping: Mapping[str, Any], key: str, *, where: str) -> Any:
    if key not in mapping:
        raise ValueError(f"ETF 结果缺少字段 {where}.{key}（请确认由 run_etf_buy_hold 生成）")
    return mapping[key]


def _validate_etf_results(results: Any) -> list[Any]:
    if results is None or isinstance(results, (str, bytes, Mapping)):
        raise TypeError(f"results 必须是 EtfResult 序列（list/tuple 等），收到 {type(results).__name__}")
    try:
        items = list(results)
    except TypeError as exc:
        raise TypeError(f"results 必须是 EtfResult 序列（list/tuple 等），收到 {type(results).__name__}") from exc
    if not items:
        raise ValueError("results 不能为空：至少需要 1 只 ETF 的结果")
    seen: list[str] = []
    for index, item in enumerate(items):
        for attribute in ("code", "summary", "metrics", "net_after_sell", "daily", "trades"):
            if not hasattr(item, attribute):
                raise TypeError(
                    f"results[{index}] 必须是 EtfResult（缺少属性 {attribute}），收到 {type(item).__name__}"
                )
        code = item.code
        if not isinstance(code, str):
            raise TypeError(f"results[{index}].code 必须是字符串，收到 {type(code).__name__}")
        if not _ETF_CODE_RE.fullmatch(code):
            raise ValueError(
                f"results[{index}].code={code!r} 不能安全用于输出文件名（应为 sh/sz/bj + 6 位数字，如 sh510300）"
            )
        if code in seen:
            raise ValueError(f"results 中 ETF 代码重复：{code}（每个代码只能出现一次，否则输出文件会互相覆盖）")
        seen.append(code)
        for attribute in ("summary", "metrics", "net_after_sell"):
            if not isinstance(getattr(item, attribute), Mapping):
                raise TypeError(
                    f"results[{index}].{attribute} 必须是 dict，收到 {type(getattr(item, attribute)).__name__}"
                )
        for attribute in ("daily", "trades"):
            if not isinstance(getattr(item, attribute), pd.DataFrame):
                raise TypeError(
                    f"results[{index}].{attribute} 必须是 pandas.DataFrame，"
                    f"收到 {type(getattr(item, attribute)).__name__}"
                )
    return items


def _comparison_row(result: Any, *, requested_start: str, requested_end: str, capital: float) -> dict[str, Any]:
    summary = result.summary
    metrics = result.metrics
    net = result.net_after_sell
    code = result.code
    where = f"ETF {code}"

    def s(key: str) -> Any:
        return _req(summary, key, where=f"{where}.summary")

    def m(key: str) -> Any:
        return _req(metrics, key, where=f"{where}.metrics")

    def n(key: str) -> Any:
        return _req(net, key, where=f"{where}.net_after_sell")

    return {
        "code": code,
        "requested_start": requested_start,
        "requested_end": requested_end,
        "start_date": s("start_date"),
        "end_date": s("end_date"),
        "initial_capital": s("initial_capital"),
        "buy_date": s("buy_date"),
        "buy_price": s("buy_price"),
        "shares": s("shares"),
        "buy_amount": s("buy_amount"),
        "buy_cost": s("buy_cost"),
        "leftover_cash": s("leftover_cash"),
        "final_close": s("final_close"),
        # 持有期口径（未扣卖出费用）：与 metrics.final_equity 相同。
        "final_equity": s("final_equity"),
        "total_return": m("total_return"),
        "annualized_return": m("annualized_return"),
        "max_drawdown": m("max_drawdown"),
        "max_drawdown_peak_date": m("max_drawdown_peak_date") or "",
        "max_drawdown_trough_date": m("max_drawdown_trough_date") or "",
        "annualized_volatility": m("annualized_volatility"),
        "calmar": m("calmar"),
        "trading_days": s("trading_days"),
        "calendar_days": s("calendar_days"),
        # 净口径（若期末按收盘价卖出并扣卖出费用；仅期末一次性假设）。
        "sell_date": n("sell_date"),
        "sell_price": n("sell_price"),
        "sell_shares": n("sell_shares"),
        "sell_amount": n("sell_amount"),
        "sell_cost": n("sell_cost"),
        "final_equity_after_sell": n("final_equity"),
        "net_total_return": n("total_return"),
        "net_annualized_return": n("annualized_return"),
    }


def _etf_report_markdown(results: Sequence[Any], *, start: str, end: str, capital: float) -> str:
    codes = [result.code for result in results]
    effective_start = min(result.summary["start_date"] for result in results)
    effective_end = max(result.summary["end_date"] for result in results)
    coverage = "；".join(
        f"{result.code}：{result.summary['start_date']} ~ {result.summary['end_date']}"
        f"（{result.summary['trading_days']} 个交易日）"
        for result in results
    )

    lines: list[str] = [
        "# Stage 4 ETF 买入持有对比报告",
        "",
        "> **重要声明**：本报告为**历史样本内**回测，仅比较本地前复权 ETF 缓存上的单标的买入持有表现，"
        "不构成收益承诺或投资建议；不做“哪只更好”的推荐；详见文末“局限与未验证事项”。",
        "",
        "## 1. 参数与覆盖",
        "",
        "| 项目 | 值 |",
        "|---|---|",
        f"| 请求区间（含端点） | {start} ~ {end} |",
        f"| 初始资金（每只 ETF 独立起算，元） | {_fmt_money(capital)} |",
        f"| ETF 数量 / 顺序 | {len(codes)} 只：{_md('、'.join(codes))} |",
        f"| 实际覆盖（各结果最早 / 最晚） | {effective_start} ~ {effective_end} |",
        f"| 各 ETF 实际覆盖 / 交易日数 | {_md(coverage)} |",
        "",
        "> 参数来源：`summary.json` 的 `requested`（请求参数）与 `effective`（实际首 / 末交易日与各 ETF 交易日数）。",
        "",
        "## 2. 对比表：持有期口径（未扣卖出费用）",
        "",
        "> 口径：`metrics` / `summary[\"final_equity\"]`。买入费用已扣，**未扣尚未发生的卖出费用**；"
        "总收益、年化、最大回撤、年化波动率、Calmar 均基于该持有期权益曲线（年度同）；"
        "最大回撤以初始资金为起始基线，年化按自然日 365 天。",
        "",
        "| 代码 | 买入日 | 买入价 | 股数 | 买入费用（元） | 余钱（元） | 期末收盘 | 期末权益（未扣卖出费用，元） | 总收益 | 年化收益 | 最大回撤 | 年化波动率 | Calmar | 交易日数 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for result in results:
        summary = result.summary
        metrics = result.metrics
        lines.append(
            f"| {result.code} | {_md(summary['buy_date'])} | {_fmt_ratio(summary['buy_price'], 4)} | "
            f"{_fmt_int(summary['shares'])} | {_fmt_money(summary['buy_cost'])} | {_fmt_money(summary['leftover_cash'])} | "
            f"{_fmt_ratio(summary['final_close'], 4)} | {_fmt_money(summary['final_equity'])} | "
            f"{_fmt_pct(metrics.get('total_return'))} | {_fmt_pct(metrics.get('annualized_return'))} | "
            f"{_fmt_pct(metrics.get('max_drawdown'))} | {_fmt_pct(metrics.get('annualized_volatility'))} | "
            f"{_fmt_ratio(metrics.get('calmar'), 4)} | {_fmt_int(summary['trading_days'])} |"
        )

    lines += [
        "",
        "> 注：买入费用已从现金扣除；`leftover_cash` 为买入后留存现金；`shares` 恒为 100 股整手；"
        "`summary[\"final_equity\"]`（= `metrics[\"final_equity\"]`）**不等于**扣卖出费用后的净权益，"
        "后者见下一节与 `net_after_sell`。",
        "",
        "## 3. 对比表：若期末按收盘价卖出并扣卖出费用（净口径，假设）",
        "",
        "> 口径：`net_after_sell` / `summary[\"final_equity_after_sell\"]`。按末日收盘价卖出全部份额并扣 "
        "`DEFAULT_PARAMS` 卖出费用（含印花税）的**期末一次性假设**；`trades_<code>.csv` **不写卖出成交行**，"
        "也不计算卖出后的逐日净值；本表**不与**持有期口径混用。",
        "",
        "| 代码 | 卖出假设日 | 卖出价 | 卖出份额 | 卖出成交额（元） | 卖出费用（元） | 净期末权益（扣卖出费用，元） | 净总收益 | 净年化收益 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for result in results:
        net = result.net_after_sell
        lines.append(
            f"| {result.code} | {_md(net['sell_date'])} | {_fmt_ratio(net['sell_price'], 4)} | "
            f"{_fmt_int(net['sell_shares'])} | {_fmt_money(net['sell_amount'])} | {_fmt_money(net['sell_cost'])} | "
            f"{_fmt_money(net['final_equity'])} | {_fmt_pct(net.get('total_return'))} | "
            f"{_fmt_pct(net.get('annualized_return'))} |"
        )

    lines += [
        "",
        "## 4. 年度表现（持有期口径，未扣卖出费用）",
        "",
        "> 每只 ETF 的 `yearly`（来自 `yearly_performance`）；年度收益以年初权益（首年为初始资金）为基数；"
        "年内最大回撤以年初权益为起始基线；不做年化；未扣尚未发生的卖出费用。",
        "",
    ]
    any_yearly = False
    yearly_header_written = False
    for result in results:
        yearly = result.summary.get("yearly") or []
        if not yearly:
            continue
        any_yearly = True
        if not yearly_header_written:
            lines += [
                "| 代码 | 年份 | 起始日 | 结束日 | 起始权益（元） | 期末权益（元） | 年度收益 | 年内最大回撤 | 交易日数 |",
                "|---|---:|---|---|---:|---:|---:|---:|---:|",
            ]
            yearly_header_written = True
        for item in yearly:
            lines.append(
                f"| {result.code} | {_fmt_int(item.get('year'))} | {_md(item.get('start_date', ''))} | "
                f"{_md(item.get('end_date', ''))} | {_fmt_money(item.get('start_equity'))} | "
                f"{_fmt_money(item.get('end_equity'))} | {_fmt_pct(item.get('return'))} | "
                f"{_fmt_pct(item.get('max_drawdown'))} | {_fmt_int(item.get('trading_days'))} |"
            )
    if not any_yearly:
        lines.append("无年度数据（`yearly` 为空）。")
    lines.append("")

    lines += [
        "## 5. 成本与口径说明",
        "",
        "- **买入 / 持有**：首个有效交易日收盘价买入、100 股整手、含买入费用；不中途加减仓；"
        "`market_value = shares × close`，`equity = cash + market_value`。",
        "- **持有期口径（未扣卖出费用）**：`metrics`、`summary[\"final_equity\"]`、"
        "`etf_comparison.csv` 的 `final_equity` 均为**未扣尚未发生的卖出费用**；总收益 / 年化 / 最大回撤 / "
        "年化波动率 / Calmar 基于该口径，回撤曲线不混入卖出费用。",
        "- **净口径（若期末卖出假设）**：`net_after_sell`、`summary[\"final_equity_after_sell\"]`、"
        "`etf_comparison.csv` 的 `final_equity_after_sell` 为**扣卖出费用后**；"
        "`net_after_sell[\"final_equity\"]` 与 `summary[\"final_equity_after_sell\"]` 相等；"
        "`trades_<code>.csv` 只含买入成交（`reason=buy_and_hold`），不写卖出成交行。",
        "- **禁止混用**：`summary[\"final_equity\"]`（持有期、未扣卖出费用）与 "
        "`net_after_sell[\"final_equity\"]`（扣卖出费用后）语义不同，两者相差 `sell_cost`；"
        "`etf_comparison.csv` 同时保留 `final_equity` 与 `final_equity_after_sell` 两列，分别对应上述口径。",
        "- **成本假设**：`bubble.cost.DEFAULT_PARAMS`：佣金 3‰（双向、每笔最低 5 元）、印花税 0.5‰（仅卖出）、"
        "过户费 0.01‰（双向）、滑点 0.1%（双向）；ETF 按统一保守成本模型处理（**假设卖出计印花税**，"
        "未按 ETF 实际免印花税等规则调整）。",
        "- **年化 / 回撤**：年化按自然日 365 天：`(1+total)^(365/calendar_days)-1`（`1+total<=0` 时为 -1，溢出时为不可用）；"
        "`calendar_days = 末-首自然日差 + 1`；最大回撤为正幅度，以初始资金（年度为年初权益）为起始基线。",
        "- **请求 vs 实际**：`requested_start` / `requested_end` 为 ISO 规范化后的请求日期；"
        "`start_date` / `end_date` 为各 ETF 区间内实际首 / 末缓存交易日；请求区间必须落在缓存覆盖内（不静默缩短）。",
        "",
        "## 6. 输出文件",
        "",
        "| 文件 | 内容 |",
        "|---|---|",
        "| `summary.json` | 机器可读信封：`requested`（请求参数）、`effective`（实际覆盖）、`results`（逐 ETF 的 `summary` / `metrics` / `net_after_sell`）、`warnings`、`limitations`、`files`、`metadata`；严格 JSON |",
        "| `etf_comparison.csv` | 每只 ETF 一行：持有期指标（`final_equity` 未扣卖出费用）与净卖出指标（`final_equity_after_sell` 扣卖出费用）并列，列名与 summary / metrics / net_after_sell 键对应 |",
        "| `daily_<code>.csv` | 每只 ETF 每个交易日一行：`date, cash, market_value, equity`（持有期口径，未扣卖出费用） |",
        "| `trades_<code>.csv` | 每只 ETF 仅 1 行买入成交：`date, code, side, price, shares, cost, reason`（`side=buy`、`reason=buy_and_hold`；不写卖出成交行） |",
        "| `report.md` | 本中文报告 |",
        "",
        "> 输出目录另含 `summary.json` 的 `files` 映射（逐代码文件名）；`etf_comparison.csv` 同时含两种口径的列，"
        "读取时请按列名区分，不要把 `final_equity` 当作扣卖出费用后的净权益。",
        "",
        "本次实际生成的文件："
        + "、".join(
            [
                "`summary.json`",
                "`etf_comparison.csv`",
                *[f"`daily_{result.code}.csv`" for result in results],
                *[f"`trades_{result.code}.csv`" for result in results],
                "`report.md`",
            ]
        )
        + "。",
        "",
        "## 7. 局限与未验证事项",
        "",
    ]
    for index, text in enumerate(_ETF_LIMITATIONS, 1):
        lines.append(f"{index}. {_md(text)}")
    lines.append("")
    return "\n".join(lines)


def _etf_envelope(
    results: Sequence[Any], *, start: str, end: str, capital: float, generated_at: str
) -> dict[str, Any]:
    daily_files = {result.code: f"daily_{result.code}.csv" for result in results}
    trades_files = {result.code: f"trades_{result.code}.csv" for result in results}
    payload: dict[str, Any] = {
        "schema_version": 1,
        "kind": "etf_backtest",
        "requested": {
            "codes": [result.code for result in results],
            "start": start,
            "end": end,
            "initial_capital": capital,
        },
        "effective": {
            "codes": [result.code for result in results],
            "start_date": min(result.summary["start_date"] for result in results),
            "end_date": max(result.summary["end_date"] for result in results),
            "trading_days": {result.code: result.summary["trading_days"] for result in results},
        },
        "results": [
            {
                "code": result.code,
                "summary": result.summary,
                "metrics": result.metrics,
                "net_after_sell": result.net_after_sell,
            }
            for result in results
        ],
        "warnings": [],
        "limitations": list(_ETF_LIMITATIONS),
        "files": {
            "summary": "summary.json",
            "comparison": "etf_comparison.csv",
            "report": "report.md",
            "daily": daily_files,
            "trades": trades_files,
        },
        "metadata": {
            "generator": "bubble.stage4.report",
            "generated_at": generated_at,
            "python_version": platform.python_version(),
            "pandas_version": pd.__version__,
            "numpy_version": np.__version__,
            "note": "本地离线回测审计产物；无 API / 无实时数据；不构成投资建议。",
        },
    }
    return payload


def _etf_output_texts(results: Sequence[Any], *, start: str, end: str, capital: float) -> dict[str, str]:
    """先在内存中序列化全部 ETF 产物（严格 JSON 失败时不会创建任何输出）。"""
    generated_at = datetime.now().astimezone().isoformat(timespec="seconds")
    rows = [
        _comparison_row(result, requested_start=start, requested_end=end, capital=capital)
        for result in results
    ]
    comparison = pd.DataFrame(rows, columns=list(ETF_COMPARISON_COLUMNS))
    files: dict[str, str] = {
        "summary.json": _dump_json(
            _etf_envelope(results, start=start, end=end, capital=capital, generated_at=generated_at),
            label="summary.json",
        ),
        "etf_comparison.csv": _table_csv(comparison, columns=ETF_COMPARISON_COLUMNS, label="etf_comparison.csv"),
    }
    for result in results:
        files[f"daily_{result.code}.csv"] = _table_csv(
            result.daily, columns=ETF_DAILY_COLUMNS, label=f"daily_{result.code}.csv"
        )
    for result in results:
        files[f"trades_{result.code}.csv"] = _table_csv(
            result.trades, columns=ETF_TRADES_COLUMNS, label=f"trades_{result.code}.csv"
        )
    files["report.md"] = _etf_report_markdown(results, start=start, end=end, capital=capital)
    return files


def write_etf_outputs(
    results: Sequence[Any],
    *,
    out_dir: str | Path,
    start: str,
    end: str,
    initial_capital: float,
) -> Path:
    """写出 ETF 买入持有对比产物（summary / comparison / 逐代码 daily+trades / report）并返回目录。

    Args:
        results: :class:`bubble.stage4.etf.EtfResult` 序列（保序；每只代码唯一）。
        out_dir: 输出目录；必须不存在或为空目录（非空目录抛 ``FileExistsError``，不覆盖）。
        start / end: 请求区间（``YYYYMMDD`` 或 ``YYYY-MM-DD``）；在信封 ``requested`` 中规范化为 ISO；
            必须与各结果 ``summary.requested_start`` / ``requested_end`` 一致（结果含该键时校验），
            避免把“实际首/末交易日”误当请求区间或混用不同请求参数。
        initial_capital: 每只 ETF 的初始资金；须为有限正数且与各结果一致。

    Returns:
        实际写出产物的目录 ``Path(out_dir)``。

    Raises:
        TypeError / ValueError: 参数 / 结果结构错误、含非有限值、代码重复或不能安全用于文件名等
            （均在创建任何输出之前失败）。
        FileExistsError / OSError: 输出目录非空 / 被文件占用 / 写盘失败；失败时清理本次已写文件。
    """
    out = _coerce_out_dir(out_dir)
    items = _validate_etf_results(results)
    capital = _validate_capital(initial_capital)
    start_iso = _normalize_date(start, label="start")
    end_iso = _normalize_date(end, label="end")
    if start_iso > end_iso:
        raise ValueError(f"start（{start_iso}）不能晚于 end（{end_iso}）")
    for result in items:
        result_summary = result.summary
        result_capital = result_summary.get("initial_capital")
        try:
            matches = result_capital is not None and math.isclose(
                float(result_capital), capital, rel_tol=1e-12, abs_tol=1e-9
            )
        except (TypeError, ValueError):
            matches = False
        if not matches:
            raise ValueError(
                f"initial_capital={capital!r} 与 ETF {result.code} 结果中的 "
                f"initial_capital={result_capital!r} 不一致；请使用生成结果时的资金，避免口径混用"
            )
        recorded_start = result_summary.get("requested_start")
        recorded_end = result_summary.get("requested_end")
        if recorded_start is not None or recorded_end is not None:
            try:
                recorded_start_iso = (
                    _normalize_date(recorded_start, label=f"ETF {result.code}.summary.requested_start")
                    if recorded_start is not None
                    else None
                )
                recorded_end_iso = (
                    _normalize_date(recorded_end, label=f"ETF {result.code}.summary.requested_end")
                    if recorded_end is not None
                    else None
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(f"ETF {result.code} 结果中的请求区间无法校验：{exc}") from exc
            if (recorded_start_iso is not None and recorded_start_iso != start_iso) or (
                recorded_end_iso is not None and recorded_end_iso != end_iso
            ):
                raise ValueError(
                    f"start/end（{start_iso} ~ {end_iso}）与 ETF {result.code} 结果中的请求区间"
                    f"（{recorded_start_iso or '?'} ~ {recorded_end_iso or '?'}）不一致；"
                    "请传入生成结果时的请求区间（YYYYMMDD / YYYY-MM-DD 均可），避免请求 / 实际口径混用"
                )
    files = _etf_output_texts(items, start=start_iso, end=end_iso, capital=capital)
    _write_text_files(out, files)
    return out
