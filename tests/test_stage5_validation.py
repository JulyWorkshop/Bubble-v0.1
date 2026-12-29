import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import registry as rg
from bubble.stage5 import validation as val


def dates(n=60):
    d = date(2026, 1, 5)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def acct(n=60, equity_start=100_000.0, equity_end=120_000.0, sells=5, errors=()):
    class P:
        pass
    a = P()
    ds = dates(n)
    vals = [equity_start + (equity_end - equity_start) * i / max(1, n - 1) for i in range(n)]
    if n >= 3:
        vals[1] = equity_start * 0.99  # 有微小回撤，calmar 不是 None
    a.initial_cash = equity_start
    a.equity_history = [{"date": d, "equity": v} for d, v in zip(ds, vals)]
    a.trades = [{"side": "sell" if i < sells else "buy", "code": "sh600000"} for i in range(max(sells, 1))]
    a.errors = list(errors)
    a.processed_dates = ds
    a.started_at = ds[0]
    return a, ds, vals


def benchmark(ds, start=3000.0, end=3060.0):
    return {d: start + (end - start) * i / max(1, len(ds) - 1) for i, d in enumerate(ds)}


def test_gate_passes_all_conditions_and_metrics_present():
    a, ds, _ = acct()
    res = val.evaluate_gate(a, benchmark(ds))
    assert res.passed
    assert res.checks["trading_days"] is True
    assert res.checks["closed_trades"] is True
    assert res.metrics["trading_days"] >= 60
    assert res.metrics["closed_trades"] == 5


def test_gate_fails_59_days():
    a, ds, _ = acct(n=59)
    res = val.evaluate_gate(a, benchmark(ds))
    assert not res.passed
    assert res.checks["trading_days"] is False


def test_gate_fails_fewer_than_5_closed_trades():
    a, ds, _ = acct(sells=4)
    # make exactly 4 sells
    a.trades = [{"side": "sell", "code": "sh600000"}] * 4 + [{"side": "buy", "code": "sh600000"}]
    res = val.evaluate_gate(a, benchmark(ds))
    assert res.checks["closed_trades"] is False
    assert not res.passed


def test_gate_fails_mdd_over_15_and_calmar_below_1():
    a, ds, _ = acct(equity_start=100_000.0, equity_end=80_000.0)
    # force a >15% drawdown within the curve
    a.equity_history[20]["equity"] = 40_000.0
    res = val.evaluate_gate(a, benchmark(ds, end=2500.0))
    assert res.checks["mdd"] is False
    assert res.checks["calmar"] is False
    assert not res.passed


def test_gate_fails_underperformance_and_errors():
    a, ds, _ = acct(equity_start=100_000.0, equity_end=101_000.0)
    res = val.evaluate_gate(a, benchmark(ds, start=3000, end=3600))
    assert res.checks["return_positive"] is True
    assert res.checks["outperform_benchmark"] is False
    a2, ds2, _ = acct(errors=("boom",))
    assert val.evaluate_gate(a2, benchmark(ds2)).checks["no_errors"] is False


def test_promote_requires_passed_and_explicit_call(tmp_path):
    root = tmp_path / "run"
    reg = rg.StageRegistry(root)
    p = tmp_path / "demo_v2.stage.json"
    d = {"schema_version": 2, "stage_id": "demo_v2", "name": "演示",
         "scenarios": ["bull"], "open_condition": ["1 == 1"],
         "buy_condition": ["close > ma(close, 5)"],
         "stop_loss": ["close < ma(close, 10)"],
         "close_condition": {"direction": "down", "price": "entry_price * 0.95"},
         "take_profit": {"direction": "up", "price": "entry_price * 1.10"}}
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    e = reg.import_stage(p)
    a, ds, _ = acct()
    res = val.evaluate_gate(a, benchmark(ds))
    assert reg.get("demo_v2").status == "unvalidated"
    with pytest.raises(ValueError):
        val.promote_stage(reg, "demo_v2", res.__class__(False, res.checks, res.metrics, res.reasons), a)
    out = val.promote_stage(reg, "demo_v2", res, a, note="用户确认晋级")
    assert out.status == "validated"
    assert out.validation["trading_days"] == 60
    assert out.validation["stage_hash"] == e.stage_hash
    assert out.validation["pool_hash"] == reg.pool_hash
    assert reg.is_live_eligible("demo_v2")
