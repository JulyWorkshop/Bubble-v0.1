"""v0.1 simulation-only risk guard: trend filter on the index.

Deliberately small and auditable.  No broker, no real orders.  If the index
is not above its MA20 or MA20 is not above MA120, the active sleeve is
defensive (no new buys; existing active positions are liquidated in the
simulation only).  This is a *redesigned* v0.1 rule, not the old Stage 3
overlay; see docs/stage5-risk-validation-*.md for its validation evidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

__all__ = [
    "RiskConfig", "RiskState", "load_risk_config", "evaluate_risk", "latest_risk",
    "CrashGuardConfig", "evaluate_crash_guard", "latest_crash_guard", "load_crash_guard_config",
]

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class RiskConfig:
    short_ma: int = 20
    long_ma: int = 120
    name: str = "v01_trend_guard_ma20_ma120"

    def __post_init__(self) -> None:
        if self.short_ma < 1 or self.long_ma < 1:
            raise ValueError("短/长均线窗口必须 >= 1")
        if self.short_ma >= self.long_ma:
            raise ValueError("short_ma 必须小于 long_ma")


@dataclass(frozen=True)
class RiskState:
    state: str  # normal | defensive | insufficient
    as_of: str
    close: float | None = None
    short_ma: float | None = None
    long_ma: float | None = None


def load_risk_config(path: str | Path | None = None) -> RiskConfig:
    p = Path(path) if path is not None else _PROJECT_ROOT / "config" / "v01_risk_rules.json"
    if not p.exists():
        return RiskConfig()
    data = json.loads(p.read_text(encoding="utf-8"))
    return RiskConfig(
        short_ma=int(data.get("short_ma", 20)), long_ma=int(data.get("long_ma", 120)),
        name=str(data.get("name", "v01_trend_guard")),
    )


def evaluate_risk(index: pd.DataFrame, config: RiskConfig | None = None) -> pd.DataFrame:
    cfg = config or RiskConfig()
    if not isinstance(index, pd.DataFrame) or index.empty:
        raise ValueError("风险评估需要非空 index DataFrame")
    if not {"date", "close"}.issubset(index.columns):
        raise ValueError("风险评估需要 date/close 列")
    df = index[["date", "close"]].copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)
    close = pd.to_numeric(df["close"], errors="coerce")
    if close.isna().any():
        raise ValueError("指数 close 含缺失/非数值")
    short = close.rolling(cfg.short_ma, min_periods=cfg.short_ma).mean()
    long = close.rolling(cfg.long_ma, min_periods=cfg.long_ma).mean()
    states: list[str] = []
    for c, s, l in zip(close, short, long):
        if pd.isna(l):
            states.append("insufficient")
        elif c > s and s > l:
            states.append("normal")
        else:
            states.append("defensive")
    return pd.DataFrame({
        "date": df["date"], "close": close, "short_ma": short,
        "long_ma": long, "state": states,
    })


def latest_risk(index: pd.DataFrame, config: RiskConfig | None = None) -> RiskState:
    out = evaluate_risk(index, config)
    row = out.iloc[-1]
    return RiskState(
        state=str(row["state"]), as_of=pd.Timestamp(row["date"]).strftime("%Y-%m-%d"),
        close=float(row["close"]),
        short_ma=float(row["short_ma"]) if pd.notna(row["short_ma"]) else None,
        long_ma=float(row["long_ma"]) if pd.notna(row["long_ma"]) else None,
    )


# ---------------------------------------------------------------- crash guard
@dataclass(frozen=True)
class CrashGuardConfig:
    crash_return: float = -0.045
    recover_ma: int = 40
    name: str = "v01_crash_guard_4_5pct_ma40"

    def __post_init__(self) -> None:
        if not (-0.5 <= self.crash_return < 0):
            raise ValueError("crash_return 必须在 [-0.5, 0)")
        if self.recover_ma < 2:
            raise ValueError("recover_ma 必须 >= 2")


def load_crash_guard_config() -> CrashGuardConfig:
    p = _PROJECT_ROOT / "config" / "v01_risk_rules.json"
    if not p.exists():
        return CrashGuardConfig()
    d = json.loads(p.read_text(encoding="utf-8"))
    return CrashGuardConfig(
        crash_return=float(d.get("crash_return", -0.045)),
        recover_ma=int(d.get("recover_ma", 40)),
        name=str(d.get("name", "v01_crash_guard_4_5pct_ma40")),
    )


def evaluate_crash_guard(index: pd.DataFrame, config: CrashGuardConfig | None = None) -> pd.DataFrame:
    """Event-driven crash guard (candidate accepted for v0.1 simulation).

    * defensive is entered when the index 1-day return <= crash_return;
    * it is held until index close > MA(recover_ma);
    * insufficient before MA is formed.
    """
    cfg = config or CrashGuardConfig()
    if not isinstance(index, pd.DataFrame) or index.empty:
        raise ValueError("风险评估需要非空 index DataFrame")
    if not {"date", "close"}.issubset(index.columns):
        raise ValueError("风险评估需要 date/close 列")
    df = index[["date", "close"]].copy()
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").reset_index(drop=True)
    close = pd.to_numeric(df["close"], errors="coerce")
    if close.isna().any():
        raise ValueError("指数 close 含缺失/非数值")
    ma = close.rolling(cfg.recover_ma, min_periods=cfg.recover_ma).mean()
    ret = close.pct_change()
    off = False
    states: list[str] = []
    for i in range(len(df)):
        if pd.isna(ma.iloc[i]):
            states.append("insufficient")
            continue
        if off:
            if close.iloc[i] > ma.iloc[i]:
                off = False
        elif i > 0 and pd.notna(ret.iloc[i]) and ret.iloc[i] <= cfg.crash_return:
            off = True
        states.append("defensive" if off else "normal")
    return pd.DataFrame({
        "date": df["date"], "close": close, "recover_ma": ma,
        "ret_1d": ret, "state": states,
    })


def latest_crash_guard(index: pd.DataFrame, config: CrashGuardConfig | None = None) -> RiskState:
    out = evaluate_crash_guard(index, config)
    row = out.iloc[-1]
    return RiskState(
        state=str(row["state"]), as_of=pd.Timestamp(row["date"]).strftime("%Y-%m-%d"),
        close=float(row["close"]),
        short_ma=None,
        long_ma=float(row["recover_ma"]) if pd.notna(row["recover_ma"]) else None,
    )
