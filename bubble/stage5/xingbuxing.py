"""邢不行尾盘战法：项目定位、信号数据读取、卖出规则曲线（纯函数）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

RULE_COLUMNS: dict[str, str] = {
    "930": "次日930涨跌幅",
    "940": "次日940涨跌幅",
    "950": "次日950涨跌幅",
    "1000": "次日1000涨跌幅",
    "1": "1日后涨跌幅",
    "3": "3日后涨跌幅",
    "5": "5日后涨跌幅",
    "10": "10日后涨跌幅",
}

RULE_LABELS: dict[str, str] = {
    "930": "次日 9:30 卖出", "940": "次日 9:40 卖出",
    "950": "次日 9:50 卖出", "1000": "次日 10:00 卖出",
    "1": "持有 1 日", "3": "持有 3 日", "5": "持有 5 日", "10": "持有 10 日",
}

_PROJECT_CANDIDATES = [
    Path(r"C:\Users\July Workshop\Desktop\Target\AAA Investor\量化系统开发\邢不行\量化小讲堂136：邢不行——尾盘战法测试数据代码\邢不行尾盘战法测试数据代码"),
    Path(r"C:\Users\July Workshop\Desktop\Target\AAA Investor\邢不行量化\量化小讲堂136：邢不行——尾盘战法测试数据代码\邢不行尾盘战法测试数据代码"),
]


def find_xingbuxing_project(settings: dict[str, Any] | None = None) -> Path | None:
    import os
    env = os.environ.get("BUBBLE_V01_XINGBUXING_PROJECT")
    if env and Path(env).is_dir():
        return Path(env)
    if settings:
        rp = settings.get("research_project")
        if rp and Path(str(rp)).is_dir():
            return Path(str(rp))
    for p in _PROJECT_CANDIDATES:
        if p.is_dir():
            return p
    return None


def _to_float(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and x not in (float("inf"), float("-inf")) else None


def read_signal_csv(project: Path, limit: int = 200) -> dict[str, Any]:
    path = project / "尾盘数据分析.csv"
    if not path.exists():
        raise FileNotFoundError(f"未找到 {path}（请先运行 main.py 生成）")
    df = pd.read_csv(path, encoding="gbk")
    total = int(len(df))
    cols = ["交易日期", "股票代码", "股票名称", "1430收盘", "signal"] + list(RULE_COLUMNS.values())
    df = df[[c for c in cols if c in df.columns]]
    rows: list[dict[str, Any]] = []
    for _, r in df.head(limit).iterrows():
        returns = {}
        for rule, col in RULE_COLUMNS.items():
            v = _to_float(r.get(col))
            returns[rule] = v
        rows.append({
            "date": str(r.get("交易日期")),
            "code": str(r.get("股票代码")),
            "name": str(r.get("股票名称")),
            "close_1430": _to_float(r.get("1430收盘")),
            "signal": int(r.get("signal")) if r.get("signal") == r.get("signal") else None,
            "returns": returns,
        })
    return {"total": total, "rows": rows, "limit": limit, "rules": RULE_LABELS}


def compute_signal_curve(rows: list[dict[str, Any]], rule: str, initial_cash: float = 100_000.0) -> dict[str, Any]:
    if rule not in RULE_COLUMNS:
        raise ValueError(f"未知卖出规则：{rule}")
    ordered = [r for r in rows if isinstance(r, dict) and r.get("date")]
    ordered.sort(key=lambda r: str(r["date"]))
    equity = float(initial_cash)
    points: list[dict[str, Any]] = [{"date": str(ordered[0]["date"]) if ordered else "", "equity": round(equity, 2)}]
    rets: list[float] = []
    for r in ordered:
        v = (r.get("returns") or {}).get(rule)
        if v is None:
            continue
        ret = float(v)
        rets.append(ret)
        equity *= (1.0 + ret)
        points.append({"date": str(r["date"]), "equity": round(equity, 2)})
    # max drawdown
    peak = float(initial_cash)
    mdd = 0.0
    for p in points:
        peak = max(peak, float(p["equity"]))
        if peak > 0:
            mdd = max(mdd, (peak - float(p["equity"])) / peak)
    wins = sum(1 for r in rets if r > 0)
    return {
        "rule": rule,
        "rule_label": RULE_LABELS[rule],
        "initial_cash": float(initial_cash),
        "final_equity": round(equity, 2),
        "total_return": (equity / initial_cash - 1.0) if initial_cash else 0.0,
        "max_drawdown": mdd,
        "win_rate": (wins / len(rets)) if rets else 0.0,
        "avg_return": (sum(rets) / len(rets)) if rets else 0.0,
        "signals": len(rets),
        "points": points,
        "note": "信号按交易日期顺序复利（简化口径，非真实组合持仓）",
    }
