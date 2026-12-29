"""人工实盘账本（v0.1 过渡）：券商/账户状态无法自动读取时，由用户手工录入。

只负责记录与展示，绝不接券商、不下单、不自动调仓；也不提供 JSON 导入/导出。
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any

ALLOCATION_KEYS = (
    "permanent_stock", "permanent_bond", "permanent_gold", "permanent_cash",
    "active_stock", "active_cash", "other",
)


def manual_real_default() -> dict[str, Any]:
    return {
        "overview": {
            "broker": "", "account": "", "total_assets": None, "available_cash": None,
            "today_pnl": None, "date": "", "note": "",
        },
        "holdings": [],  # [{code,name,shares,cost_price,current_price,note}]
        "allocation": {k: None for k in ALLOCATION_KEYS},
        "saved_at": "",
    }


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def manual_real_validate(data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["数据必须是对象"]
    ov = data.get("overview") or {}
    for key in ("total_assets", "available_cash", "today_pnl"):
        v = _num(ov.get(key))
        if v is not None and v < 0:
            errors.append(f"账户概况.{key} 不能为负")
    holdings = data.get("holdings") or []
    if not isinstance(holdings, list):
        errors.append("持仓必须是数组")
    else:
        seen: set[str] = set()
        for i, h in enumerate(holdings):
            if not isinstance(h, dict):
                errors.append(f"持仓第 {i + 1} 行不是对象")
                continue
            code = str(h.get("code", "")).strip()
            if not code:
                errors.append(f"持仓第 {i + 1} 行缺少代码")
            elif code in seen:
                errors.append(f"持仓代码重复：{code}")
            seen.add(code)
            for key in ("shares", "cost_price", "current_price"):
                v = _num(h.get(key))
                if v is not None and v < 0:
                    errors.append(f"持仓 {code} 的 {key} 不能为负")
    alloc = data.get("allocation") or {}
    for k in ALLOCATION_KEYS:
        v = _num(alloc.get(k))
        if v is not None and v < 0:
            errors.append(f"资金桶 {k} 不能为负")
    return errors


def _or_zero(v: float | None) -> float:
    return v if v is not None else 0.0


def manual_real_summarize(data: dict[str, Any]) -> dict[str, Any]:
    ov = data.get("overview") or {}
    holdings = data.get("holdings") or []
    alloc = data.get("allocation") or {}

    position_rows: list[dict[str, Any]] = []
    position_value = 0.0
    position_pnl = 0.0
    for h in holdings:
        if not isinstance(h, dict):
            continue
        shares = _or_zero(_num(h.get("shares")))
        cost = _num(h.get("cost_price"))
        price = _num(h.get("current_price"))
        if price is None:
            price = cost
        cost_v = _or_zero(cost)
        price_v = _or_zero(price)
        mv = shares * price_v
        pnl = (price_v - cost_v) * shares
        pnl_pct = (price_v / cost_v - 1.0) if cost_v > 0 else None
        position_value += mv
        position_pnl += pnl
        position_rows.append({
            "code": str(h.get("code", "")).strip(),
            "name": str(h.get("name", "")).strip(),
            "shares": shares, "cost_price": cost_v, "current_price": price_v,
            "market_value": round(mv, 2), "pnl": round(pnl, 2),
            "pnl_pct": (round(pnl_pct, 6) if pnl_pct is not None else None),
            "note": str(h.get("note", "")).strip(),
        })

    total_assets = _num(ov.get("total_assets"))
    available_cash = _num(ov.get("available_cash"))
    today_pnl = _num(ov.get("today_pnl"))

    permanent = sum(_or_zero(_num(alloc.get(k))) for k in
                    ("permanent_stock", "permanent_bond", "permanent_gold", "permanent_cash"))
    active = sum(_or_zero(_num(alloc.get(k))) for k in ("active_stock", "active_cash"))
    other = _or_zero(_num(alloc.get("other")))
    alloc_total = permanent + active + other

    p_stock = _or_zero(_num(alloc.get("permanent_stock")))
    p_bond = _or_zero(_num(alloc.get("permanent_bond")))
    p_gold = _or_zero(_num(alloc.get("permanent_gold")))
    p_cash = _or_zero(_num(alloc.get("permanent_cash")))

    def pct(v: float, base: float) -> float | None:
        return (v / base) if base > 0 else None

    # 95/5 目标：永久 95%（内部 股票20/债券25/黄金25/现金25），主动 5%。
    total_for_target = alloc_total if alloc_total > 0 else (total_assets if total_assets else None)
    target_total = total_for_target if total_for_target else 1.0

    return {
        "broker": str(ov.get("broker", "")).strip(),
        "account": str(ov.get("account", "")).strip(),
        "date": str(ov.get("date", "")).strip(),
        "note": str(ov.get("note", "")).strip(),
        "saved_at": str(data.get("saved_at", "")),
        "total_assets": total_assets,
        "available_cash": available_cash,
        "today_pnl": today_pnl,
        "position_value": round(position_value, 2),
        "position_pnl": round(position_pnl, 2),
        "position_ratio": pct(position_value, total_assets) if total_assets else None,
        "positions": position_rows,
        "allocation": {
            "permanent_stock": p_stock, "permanent_bond": p_bond,
            "permanent_gold": p_gold, "permanent_cash": p_cash,
            "active_stock": _or_zero(_num(alloc.get("active_stock"))),
            "active_cash": _or_zero(_num(alloc.get("active_cash"))),
            "other": other,
            "permanent": round(permanent, 2), "active": round(active, 2),
            "total": round(alloc_total, 2),
        },
        "ratio": {
            "permanent_actual": pct(permanent, alloc_total),
            "active_actual": pct(active, alloc_total),
            "permanent_target": 0.95, "active_target": 0.05,
            "stock_actual": pct(p_stock, alloc_total),
            "bond_actual": pct(p_bond, alloc_total),
            "gold_actual": pct(p_gold, alloc_total),
            "cash_actual": pct(p_cash, alloc_total),
            "stock_target": 0.20, "bond_target": 0.25,
            "gold_target": 0.25, "cash_target": 0.25,
        },
    }


def manual_real_with_timestamp(data: dict[str, Any]) -> dict[str, Any]:
    """Return a sanitized copy with saved_at set to now."""
    out = manual_real_default()
    ov = data.get("overview") or {}
    out["overview"] = {
        "broker": str(ov.get("broker", "")).strip(),
        "account": str(ov.get("account", "")).strip(),
        "total_assets": _num(ov.get("total_assets")),
        "available_cash": _num(ov.get("available_cash")),
        "today_pnl": _num(ov.get("today_pnl")),
        "date": str(ov.get("date", "")).strip(),
        "note": str(ov.get("note", "")).strip(),
    }
    out["holdings"] = [{
        "code": str(h.get("code", "")).strip(),
        "name": str(h.get("name", "")).strip(),
        "shares": _num(h.get("shares")),
        "cost_price": _num(h.get("cost_price")),
        "current_price": _num(h.get("current_price")),
        "note": str(h.get("note", "")).strip(),
    } for h in (data.get("holdings") or []) if isinstance(h, dict)]
    alloc = data.get("allocation") or {}
    out["allocation"] = {k: _num(alloc.get(k)) for k in ALLOCATION_KEYS}
    out["saved_at"] = datetime.now().isoformat(timespec="seconds")
    return out
