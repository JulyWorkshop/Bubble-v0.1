"""Weighted whole-lot allocation of the active sleeve's available cash."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from bubble.cost import DEFAULT_PARAMS, trade_cost

from bubble.stage5.candidates import Candidate

__all__ = ["AllocationError", "AllocationItem", "Allocation", "allocate"]


class AllocationError(ValueError):
    pass


@dataclass(frozen=True)
class AllocationItem:
    code: str
    weight: float
    target: float
    shares: int
    price: float
    buy_cost: float
    total_cost: float


@dataclass(frozen=True)
class Allocation:
    selected: tuple[AllocationItem, ...]
    cash_left: float
    total_cost: float


def _buy_cost(price: float, shares: int, params: Any) -> float:
    return price * shares + float(trade_cost({"side": "buy", "price": price, "shares": shares}, params)["total"])


def allocate(
    candidates: Sequence[Candidate], cash: float, *, lot_size: int = 100,
    params: Any = DEFAULT_PARAMS,
) -> Allocation:
    if not math.isfinite(cash) or cash < 0:
        raise AllocationError("可用资金必须是非负有限数")
    if lot_size < 1:
        raise AllocationError("lot_size 必须 >= 1")
    ordered = list(candidates)
    for k in range(len(ordered), 0, -1):
        chosen = ordered[:k]
        sum_w = sum(c.weight for c in chosen)
        if sum_w <= 0:
            continue
        items: list[AllocationItem] = []
        ok = True
        for c in chosen:
            target = cash * c.weight / sum_w
            price = c.close
            if not (math.isfinite(price) and price > 0):
                ok = False
                break
            shares = int(target // (price * lot_size)) * lot_size
            while shares >= lot_size and _buy_cost(price, shares, params) > target + 1e-9:
                shares -= lot_size
            if shares < lot_size:
                ok = False
                break
            total_cost = _buy_cost(price, shares, params)
            items.append(AllocationItem(
                code=c.code, weight=c.weight, target=target, shares=shares,
                price=price, buy_cost=total_cost - price * shares, total_cost=total_cost,
            ))
        if ok:
            total = sum(i.total_cost for i in items)
            if total > cash + 1e-6:
                continue
            return Allocation(selected=tuple(items), cash_left=cash - total, total_cost=total)
    return Allocation(selected=(), cash_left=cash, total_cost=0.0)
