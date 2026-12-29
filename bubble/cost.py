"""A 股交易成本模型：按现行政策上限刻意保守的费率（Task 5）。

费率（默认值不可调低以美化回测结果）
------------------------------------
- 佣金：3‰（万30），买卖双向，最低 5 元；
- 印花税：0.5‰，卖出单边；
- 过户费：0.01‰，买卖双向；
- 滑点：0.1%，买卖双向。

所有费用按成交额 ``turnover = price * shares`` 计算，滑点作为独立的可加成本，
不改写 canonical trade 的固定字段 ``date, side, price, shares``。

太平洋费率对比的边界口径（Controller 裁定）
------------------------------------------
brief 要求"本模型成本高于太平洋证券费率"。佣金按 ``max(turnover * rate, min)``
计费，"严格更高"仅在**佣金进入比例计费区间**后成立：

- 当 ``turnover <= commission_min / 本模型费率``（默认 5/0.003 ≈ 1666.67 元），
  两档佣金均触底 5 元（监管最低收费），成本相等。这**不算违反**"更高"要求。
- 当 ``turnover >= commission_min / 太平洋费率``（5/0.00010 = 50000 元；
  5/0.00009 ≈ 55555.56 元），两档佣金均按比例计费，本模型佣金严格更高。
- 两者之间，本模型佣金已按比例计费（> 5 元）而太平洋仍触底 5 元，本模型亦严格更高。

印花税/过户费/滑点为政策或市场费率，与券商无关，对比时保持一致，故总成本差额
完全来自佣金。临界成交额由 ``commission_floor_turnover`` 给出，避免硬编码。

与撮合引擎的契约
----------------
``engine.run_backtest(cost_hook=...)`` 会把每笔成交的**副本**传给钩子，钩子返回
一个 float 供引擎从现金中扣减。本模块提供：

- ``apply_costs(trades, params)``：对回测产出的 canonical trades 做后处理，
  返回**新**的 dict 列表，保留固定字段并新增 ``cost`` 明细；不修改原列表。
- ``make_cost_hook(params)``：返回与上述契约兼容的回调 ``(trade_copy) -> float``，
  供 ``run_backtest`` 直接接入。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

__all__ = [
    "CostParams",
    "DEFAULT_PARAMS",
    "trade_cost",
    "commission_floor_turnover",
    "apply_costs",
    "make_cost_hook",
]

_VALID_SIDES = frozenset({"buy", "sell"})


@dataclass(frozen=True)
class CostParams:
    """可配置费率；默认值锁定为 brief 规定的保守上限。"""

    commission_rate: float = 0.003   # 3‰，双向
    commission_min: float = 5.0      # 每笔最低 5 元（双向）
    stamp_duty_rate: float = 0.0005  # 0.5‰，卖出单边
    transfer_fee_rate: float = 0.00001  # 0.01‰，双向
    slippage_rate: float = 0.001     # 0.1%，双向


DEFAULT_PARAMS = CostParams()


def _resolve(params: CostParams | Mapping[str, float] | None) -> CostParams:
    """把 None / dict / CostParams 统一成 CostParams。"""
    if params is None:
        return DEFAULT_PARAMS
    if isinstance(params, CostParams):
        return params
    if isinstance(params, Mapping):
        return replace(DEFAULT_PARAMS, **params)
    raise TypeError(f"params 必须是 CostParams / dict / None，收到 {type(params).__name__}")


def commission_floor_turnover(
    params: CostParams | Mapping[str, float] | None = None,
) -> float:
    """返回佣金触及 ``commission_min`` 的临界成交额 ``commission_min / rate``。

    ``turnover`` 小于等于该值时佣金按最低 5 元收取。用于界定太平洋费率对比的
    两种边界（见模块文档"太平洋费率对比的边界口径"）。
    """
    p = _resolve(params)
    return p.commission_min / p.commission_rate


def trade_cost(
    trade: Mapping[str, Any],
    params: CostParams | Mapping[str, float] | None = None,
) -> dict[str, float]:
    """计算单笔成交的成本明细，不改动 ``trade``。

    Returns:
        ``commission / stamp_duty / transfer_fee / slippage / total`` 的 float dict。
    """
    p = _resolve(params)
    side = trade.get("side")
    if side not in _VALID_SIDES:
        raise ValueError(f"trade.side 必须是 'buy'/'sell'，收到 {side!r}")

    turnover = float(trade["price"]) * float(trade["shares"])
    commission = max(turnover * p.commission_rate, p.commission_min)
    stamp_duty = turnover * p.stamp_duty_rate if side == "sell" else 0.0
    transfer_fee = turnover * p.transfer_fee_rate
    slippage = turnover * p.slippage_rate
    total = commission + stamp_duty + transfer_fee + slippage
    return {
        "commission": float(commission),
        "stamp_duty": float(stamp_duty),
        "transfer_fee": float(transfer_fee),
        "slippage": float(slippage),
        "total": float(total),
    }


def apply_costs(
    trades: Iterable[Mapping[str, Any]],
    params: CostParams | Mapping[str, float] | None = None,
) -> list[dict[str, Any]]:
    """对 canonical trades 做后处理，返回带成本明细的新 dict 列表。

    固定字段 ``date, side, price, shares`` 原样保留；成本明细置于新增的
    ``cost`` 键中。输入 dict 一律浅拷贝，绝不原地修改。
    """
    p = _resolve(params)
    out: list[dict[str, Any]] = []
    for trade in trades:
        enriched = dict(trade)  # 浅拷贝，保护原对象
        enriched["cost"] = trade_cost(trade, p)
        out.append(enriched)
    return out


def make_cost_hook(
    params: CostParams | Mapping[str, float] | None = None,
) -> Callable[[Mapping[str, Any]], float]:
    """返回与 ``engine.run_backtest(cost_hook=...)`` 兼容的回调。

    钩子收到成交记录的副本，返回总成本 float；引擎据此从现金中扣减。
    """
    p = _resolve(params)

    def hook(trade_copy: Mapping[str, Any]) -> float:
        return trade_cost(trade_copy, p)["total"]

    return hook
