"""回测结果输出：资金曲线 CSV/PNG + Markdown 报告。

消费 Task 4 的 ``BacktestResult``（固定字段 ``daily_equity, trades,
equity_curve, max_drawdown, final_amount``）与 Task 5 的成本模型。所有产物写入
``output/<code>_backtest/``；测试可通过 ``output_root`` 重定向到临时目录。

报告必须自证口径（避免"看起来赚钱"的误导）：
  - 前复权基准日（qfq base date）；
  - 数据快照日期（snapshot date）；
  - 全部成本费率（佣金含最低 5 元、印花税、过户费、滑点）；
  - 成交时点规则（Stage 4：仅收盘成交、盘中止盈、弃用盘中止损价、T+1、
    整手、涨跌停）。

无真实交易、无网络依赖；PNG 使用 matplotlib Agg 后端，适合无头环境。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from .cost import CostParams, DEFAULT_PARAMS, apply_costs
from .engine import INITIAL_CAPITAL, LIMIT_THRESHOLDS, BacktestResult

__all__ = [
    "ReportMeta",
    "equity_csv_text",
    "write_equity_csv",
    "write_equity_png",
    "write_report",
    "render_report",
    "default_output_dir",
    "export_backtest",
]

_TIMING_DESC = {
    "收盘": "T 日收盘价成交",
}


@dataclass(frozen=True)
class ReportMeta:
    """报告元数据：口径声明由调用方显式提供，报告层不猜测。"""

    code: str
    qfq_base_date: Any
    snapshot_date: Any
    entry_timing: str
    exit_timing: str
    signal_depends_on_close: bool | None = None
    cost_applied: bool = True
    cost_params: CostParams | Mapping[str, float] | None = None
    initial_capital: float = INITIAL_CAPITAL
    limit_threshold: float | None = None
    board: str = "main"
    board_source: str = "默认"
    requested_start: Any = None
    requested_end: Any = None
    data_start: Any = None
    data_end: Any = None
    # 以下为可选扩展字段：全部保持默认时不改变既有报告输出
    strategy_name: str | None = None
    signal_spec: str | None = None
    data_source: str | None = None
    breadth_note: str | None = None
    warmup_note: str | None = None
    unevaluated_rules: tuple[str, ...] = ()
    exit_rules_note: str | None = None
    classification: str | None = None
    classification_detail: str | None = None


def _resolve_params(
    params: CostParams | Mapping[str, float] | None,
) -> CostParams:
    """把 None / dict / CostParams 统一成 CostParams（不复用 cost 私有函数）。"""
    if params is None:
        return DEFAULT_PARAMS
    if isinstance(params, CostParams):
        return params
    if isinstance(params, Mapping):
        return replace(DEFAULT_PARAMS, **params)
    raise TypeError(
        f"cost_params 必须是 CostParams / dict / None，收到 {type(params).__name__}"
    )


def _fmt_date(value: Any) -> str:
    if value is None:
        return "未知"
    try:
        if pd.isna(value):
            return "未知"
    except (TypeError, ValueError):
        pass
    try:
        return pd.Timestamp(value).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return str(value)


def _rate(value: float, digits: int) -> str:
    """固定小数位输出费率，避免 0.00001 被 Python 写成 1e-05。"""
    return f"{float(value):.{digits}f}"


def _effective_timing(timing: str) -> str:
    """报告实际生效时点：Stage 4 收盘成交，声明依赖收盘价不再触发回退。"""
    return timing


def equity_csv_text(result: BacktestResult) -> str:
    """资金曲线 CSV 文本，列顺序沿用 engine 的 ``daily_equity``。"""
    return result.daily_equity.to_csv(index=False)


def write_equity_csv(result: BacktestResult, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(equity_csv_text(result), encoding="utf-8")
    return target


def write_equity_png(result: BacktestResult, path: str | Path) -> Path:
    """绘制资金曲线 PNG（Agg 后端，英文标签规避缺字体告警）。"""
    import matplotlib

    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    curve = result.equity_curve
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(curve.index, curve.to_numpy(dtype=float), color="#1f77b4", lw=1.6)
    ax.set_title("Equity Curve")
    ax.set_xlabel("Date")
    ax.set_ylabel("Equity (CNY)")
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(target, dpi=120)
    plt.close(fig)
    return target


def write_report(text: str, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _render_cost_table(params: CostParams) -> list[str]:
    commission = _rate(params.commission_rate, 3)
    stamp = _rate(params.stamp_duty_rate, 4)
    transfer = _rate(params.transfer_fee_rate, 5)
    slippage = _rate(params.slippage_rate, 3)
    return [
        "| 项目 | 费率 | 方向 | 说明 |",
        "|---|---|---|---|",
        f"| 佣金 | {commission}（{params.commission_rate * 1000:g}‰） | 买卖双向 | "
        f"每笔最低 {float(params.commission_min):.1f} 元 |",
        f"| 印花税 | {stamp}（{params.stamp_duty_rate * 1000:g}‰） | 卖出单边 | 买入为 0 |",
        f"| 过户费 | {transfer}（{params.transfer_fee_rate * 1000:g}‰） | 买卖双向 | 按成交额 |",
        f"| 滑点 | {slippage}（{params.slippage_rate * 100:g}%） | 买卖双向 | "
        "独立可加成本，不改写成交价 |",
    ]


def _render_trade_table(result: BacktestResult, params: CostParams) -> list[str]:
    enriched = apply_costs(result.trades, params)
    if not enriched:
        return ["（本次回测无成交）"]
    # 组合层成交带 code；任一笔带 code 时追加「标的」列，否则保持既有表头不变
    has_code = any("code" in trade for trade in enriched)
    if has_code:
        lines = [
            "| 日期 | 标的 | 方向 | 价格 | 股数 | 成交额 | 佣金 | 印花税 | 过户费 | 滑点 | 合计 |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    else:
        lines = [
            "| 日期 | 方向 | 价格 | 股数 | 成交额 | 佣金 | 印花税 | 过户费 | 滑点 | 合计 |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    for trade in enriched:
        cost = trade["cost"]
        turnover = float(trade["price"]) * float(trade["shares"])
        side = "买入" if trade["side"] == "buy" else "卖出"
        code_cell = (
            f" {trade.get('code', '')} |" if has_code else ""
        )
        lines.append(
            f"| {_fmt_date(trade['date'])} |{code_cell} {side} | "
            f"{float(trade['price']):.2f} | "
            f"{int(trade['shares'])} | {turnover:,.2f} | "
            f"{cost['commission']:,.2f} | {cost['stamp_duty']:,.2f} | "
            f"{cost['transfer_fee']:,.2f} | {cost['slippage']:,.2f} | "
            f"{cost['total']:,.2f} |"
        )
    return lines


def render_report(result: BacktestResult, meta: ReportMeta) -> str:
    """生成 Markdown 报告文本；口径取自 meta，数值取自 result。"""
    params = _resolve_params(meta.cost_params)
    entry_effective = _effective_timing(meta.entry_timing)
    exit_effective = _effective_timing(meta.exit_timing)
    total_cost = sum(
        trade["cost"]["total"] for trade in apply_costs(result.trades, params)
    )
    curve = result.equity_curve
    period = (
        f"{_fmt_date(curve.index[0])} ~ {_fmt_date(curve.index[-1])}"
        if not curve.empty else "无数据"
    )
    # 有效涨跌停阈值：显式覆盖 > 板块档位；报告必须写明实际生效值与来源
    if meta.limit_threshold is not None:
        effective_threshold = float(meta.limit_threshold)
        threshold_source = (
            f"命令行 --limit-threshold 覆盖（板块 {meta.board}：{meta.board_source}）"
        )
    else:
        effective_threshold = float(
            LIMIT_THRESHOLDS.get(meta.board, LIMIT_THRESHOLDS["main"])
        )
        threshold_source = meta.board_source
    # 未生效档位按阈值表顺序列出并排除当前板块档（main 档输出保持原文不变）
    other_tiers_text = " / ".join(
        f"{name} {float(value):.2%}"
        for name, value in LIMIT_THRESHOLDS.items()
        if name != meta.board
    ) or "无"
    coverage_lines = (
        [
            f"- 请求区间：{_fmt_date(meta.requested_start)} ~ "
            f"{_fmt_date(meta.requested_end)}",
            f"- 数据实际覆盖：{_fmt_date(meta.data_start)} ~ "
            f"{_fmt_date(meta.data_end)}",
        ]
        if meta.requested_start is not None and meta.requested_end is not None
        else []
    )
    # 可选扩展行：仅在对应字段非默认时出现
    summary_extra = [
        line
        for line in (
            f"- 策略名称：{meta.strategy_name}" if meta.strategy_name else None,
            f"- 策略归类：{meta.classification}" if meta.classification else None,
            f"- 归类依据：{meta.classification_detail}"
            if meta.classification_detail
            else None,
        )
        if line is not None
    ]
    provenance_extra = [
        line
        for line in (
            f"- 数据来源：{meta.data_source}" if meta.data_source else None,
            f"- 市场宽度表：{meta.breadth_note}" if meta.breadth_note else None,
            f"- 预热：{meta.warmup_note}" if meta.warmup_note else None,
        )
        if line is not None
    ]
    rules_lines: list[str] = []
    if meta.signal_spec or meta.exit_rules_note or meta.unevaluated_rules:
        rules_lines = ["## 8. 策略规则与未评估项", ""]
        if meta.signal_spec:
            rules_lines.append(f"- 信号定义：{meta.signal_spec}")
        if meta.exit_rules_note:
            rules_lines.append(f"- 盘中止盈止损口径：{meta.exit_rules_note}")
        if meta.unevaluated_rules:
            rules_lines.append("- 未评估规则（因缺数据本版不参与计算）：")
            rules_lines.extend(
                f"  {index}. {rule}"
                for index, rule in enumerate(meta.unevaluated_rules, start=1)
            )
        rules_lines.append("")

    lines: list[str] = [
        f"# {meta.code} 回测报告",
        "",
        "## 1. 摘要",
        "",
        f"- 回测区间：{period}",
        f"- 初始资金：{float(meta.initial_capital):,.2f} 元",
        f"- 最终金额：{float(result.final_amount):,.2f} 元",
        f"- 最大回撤：{float(result.max_drawdown):.2%}",
        f"- 成交笔数：{len(result.trades)}",
        f"- 估算总成本：{total_cost:,.2f} 元（按下列费率对成交明细计算）",
        f"- 成本是否已扣减：{'是' if meta.cost_applied else '否'}",
        *summary_extra,
        "",
        "## 2. 数据口径与可复现性",
        "",
        f"- 前复权基准日：{_fmt_date(meta.qfq_base_date)}",
        f"- 数据快照日期：{_fmt_date(meta.snapshot_date)}",
        *coverage_lines,
        "- 复权方式：前复权（qfq），基准日价格保持不变，历史价向下调整；"
        "分红送转已体现在价格序列中。",
        "- 前复权序列会随新的分红送转变化，复现本报告须同时锁定基准日与快照日期。",
        *provenance_extra,
        "",
        "## 3. 成本假设",
        "",
        "以下为按现行政策上限的保守费率，未调低以美化结果；"
        "成交额 turnover = price × shares。",
        "",
        *_render_cost_table(params),
        "",
        "## 4. 成交时点规则",
        "",
        f"- 入场时点：{meta.entry_timing}（{_TIMING_DESC.get(meta.entry_timing, '未定义')}）",
        f"- 出场时点：{meta.exit_timing}（{_TIMING_DESC.get(meta.exit_timing, '未定义')}）",
        f"- 信号是否依赖当日收盘价：{'是' if meta.signal_depends_on_close else '否'}",
        f"- 实际生效时点：入场 {entry_effective} / 出场 {exit_effective}",
        "- 成交规则：T 日收盘后评估；signal=1 于 T 日收盘价买入，signal=0 于 "
        "T 日收盘价卖出（盘后固定价格交易，信号可依赖当日收盘价）；"
        "止损由收盘信号承担、按 T 日收盘价成交；不设隔夜委托。",
        "- 盘中止盈：若提供 take_profit_price 列，日内 high >= 挂单价触发，"
        "成交价 max(open, 挂单价)；stop_loss_price 已弃用，不执行盘中止损。",
        "- 撮合约束：整手 100 股；T+1（买入当日不可卖，先买先卖）；"
        "停牌不成交；失败订单当日作废不顺延。",
        f"- 涨跌停不成交：本次有效阈值 {effective_threshold:.2%}"
        f"（板块 {meta.board}，来源：{threshold_source}）；"
        f"其他档位（未生效）：{other_tiers_text}。",
        "",
        "## 5. 资金曲线",
        "",
        "![资金曲线](equity_curve.png)",
        "",
        "逐日数据见 [equity_curve.csv](equity_curve.csv)。",
        "",
        "## 6. 成交明细",
        "",
        *_render_trade_table(result, params),
        "",
        "## 7. 口径声明",
        "",
        "- 本报告为历史回测，不构成投资建议，不含真实交易。",
        "- 信号由调用方提供（1=买入意图，0=卖出意图）；stage 条件字段为声明式元数据。",
        "- 滑点按独立可加成本建模，不改写 canonical 成交价。",
        "",
        *rules_lines,
    ]
    return "\n".join(lines)


def default_output_dir(
    code: str, *, root: str | Path | None = None
) -> Path:
    """返回 ``output/<code>_backtest/``；``root`` 用于测试重定向。"""
    base = (
        Path(root)
        if root is not None
        else Path(__file__).resolve().parent.parent / "output"
    )
    return base / f"{str(code).strip()}_backtest"


def export_backtest(
    result: BacktestResult,
    meta: ReportMeta,
    *,
    output_root: str | Path | None = None,
) -> dict[str, Path]:
    """写出资金曲线 CSV/PNG 与 Markdown 报告，返回 ``{kind: path}``。"""
    out_dir = default_output_dir(meta.code, root=output_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    return {
        "csv": write_equity_csv(result, out_dir / "equity_curve.csv"),
        "png": write_equity_png(result, out_dir / "equity_curve.png"),
        "report": write_report(
            render_report(result, meta), out_dir / "report.md"
        ),
    }
