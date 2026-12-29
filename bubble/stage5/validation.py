"""Stage promotion gate (3-month forward paper validation)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import pandas as pd

from bubble.stage4.metrics import performance_metrics

from bubble.stage5.registry import StageRegistry

__all__ = ["GateResult", "evaluate_gate", "promote_stage"]


@dataclass(frozen=True)
class GateResult:
    passed: bool
    checks: dict[str, bool]
    metrics: dict[str, Any]
    reasons: tuple[str, ...] = ()


def _annualized_benchmark(benchmark: Mapping[str, float], dates: Sequence[str]) -> float | None:
    try:
        ordered = sorted((str(d), float(benchmark[str(d)])) for d in dates if str(d) in benchmark)
    except (KeyError, TypeError, ValueError):
        return None
    if len(ordered) < 2 or ordered[0][1] <= 0:
        return None
    first, last = ordered[0][1], ordered[-1][1]
    n = len(ordered) - 1
    try:
        return (last / first) ** (242.0 / max(1, n)) - 1.0
    except (OverflowError, ZeroDivisionError):
        return None


def evaluate_gate(account: Any, benchmark: Mapping[str, float]) -> GateResult:
    """Evaluate the approved promotion thresholds on a simulation subledger.

    Only days actually processed by this account count.  Historical replay or
    pre-registration data must not be fed here; callers create the validation
    account when the stage is activated.
    """
    daily_rows = list(getattr(account, "equity_history", []) or [])
    daily = pd.DataFrame(daily_rows)
    if daily.empty:
        return GateResult(False, {"trading_days": False}, {"trading_days": 0}, ("没有模拟净值记录",))
    if not {"date", "equity"}.issubset(daily.columns):
        raise ValueError("equity_history 需要 date/equity 列")
    daily["date"] = pd.to_datetime(daily["date"])
    daily = daily.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    metrics = performance_metrics(daily, float(account.initial_cash))
    dates = [d.strftime("%Y-%m-%d") for d in daily["date"]]
    trades = list(getattr(account, "trades", []) or [])
    closed = sum(1 for t in trades if (t.get("side") if isinstance(t, Mapping) else getattr(t, "side", None)) == "sell")
    bench_ann = _annualized_benchmark(benchmark, dates)
    ordered_bench = sorted((str(d), float(benchmark[str(d)])) for d in dates if str(d) in benchmark)
    bench_total = (ordered_bench[-1][1] / ordered_bench[0][1] - 1.0) if len(ordered_bench) >= 2 and ordered_bench[0][1] > 0 else None
    total_return = float(metrics["total_return"])
    ann = float(metrics["annualized_return"])
    mdd = float(metrics["max_drawdown"])
    calmar = float(metrics["calmar"]) if metrics.get("calmar") is not None else float("-inf")
    calmar_ok = (mdd <= 1e-12 and total_return > 0) or (calmar >= 1.0)
    errors = list(getattr(account, "errors", []) or [])
    span_days = (daily["date"].iloc[-1] - daily["date"].iloc[0]).days if len(daily) > 1 else 0
    max_gap = int(daily["date"].diff().dt.days.fillna(0).max()) if len(daily) > 1 else 0
    checks = {
        "trading_days": len(dates) >= 60,
        "forward_window": len(dates) >= 2 and span_days <= 130 and max_gap <= 14,
        "closed_trades": closed >= 5,
        "return_positive": total_return > 0,
        "outperform_benchmark": bench_total is not None and total_return > bench_total,
        "mdd": mdd <= 0.15 + 1e-12,
        "calmar": calmar_ok,
        "no_errors": len(errors) == 0,
    }
    reasons = [k for k, ok in checks.items() if not ok]
    out_metrics = dict(metrics)
    out_metrics.update({
        "closed_trades": closed, "trading_days": len(dates),
        "benchmark_annualized_return": bench_ann, "benchmark_total_return": bench_total,
        "span_calendar_days": span_days, "max_gap_days": max_gap,
        "start_date": dates[0], "end_date": dates[-1],
    })
    return GateResult(passed=all(checks.values()), checks=checks, metrics=out_metrics, reasons=tuple(reasons))


def promote_stage(
    registry: StageRegistry, stage_id: str, result: GateResult, account: Any,
    *, note: str = "",
) -> Any:
    if not isinstance(result, GateResult) or not result.passed:
        raise ValueError("未通过 3 个月/晋级门槛的 stage 不能 promote；只能保留 unvalidated 或人工特批")
    entry = registry.get(stage_id)
    m = dict(result.metrics)
    evidence = {
        "trading_days": int(m.get("trading_days", 0)),
        "closed_trades": int(m.get("closed_trades", 0)),
        "total_return": float(m.get("total_return", 0.0)),
        "annualized_return": float(m.get("annualized_return", 0.0)),
        "max_drawdown": float(m.get("max_drawdown", 0.0)),
        "calmar": m.get("calmar"),
        "benchmark_annualized_return": m.get("benchmark_annualized_return"),
        "start_date": m.get("start_date"),
        "end_date": m.get("end_date"),
        "stage_hash": entry.stage_hash,
        "pool_hash": registry.pool_hash,
        "promoted_at": str(pd.Timestamp.now().isoformat(timespec="seconds")),
        "note": str(note),
        "forward_only": True,
    }
    return registry.record_validation(stage_id, evidence)
