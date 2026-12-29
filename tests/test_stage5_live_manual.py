import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import live_manual as lm


def test_default_and_summarize_95_5():
    d = lm.manual_real_default()
    d["allocation"] = {
        "permanent_stock": 20_000, "permanent_bond": 25_000,
        "permanent_gold": 25_000, "permanent_cash": 25_000,
        "active_stock": 5_000, "active_cash": 0, "other": 0,
    }
    s = lm.manual_real_summarize(d)
    assert s["allocation"]["permanent"] == 95_000
    assert s["allocation"]["active"] == 5_000
    assert s["ratio"]["permanent_actual"] == 0.95
    assert s["ratio"]["active_actual"] == 0.05
    assert s["ratio"]["stock_actual"] == 0.20
    assert s["ratio"]["bond_actual"] == 0.25


def test_validate_rejects_negative_and_duplicate():
    d = lm.manual_real_default()
    d["overview"]["total_assets"] = -1
    errs = lm.manual_real_validate(d)
    assert any("total_assets" in e for e in errs)
    d["overview"]["total_assets"] = 100_000
    d["holdings"] = [
        {"code": "sh600000", "name": "浦发银行", "shares": 100, "cost_price": 10, "current_price": 11},
        {"code": "sh600000", "name": "重复", "shares": 100, "cost_price": 10, "current_price": 11},
    ]
    assert any("重复" in e for e in lm.manual_real_validate(d))


def test_with_timestamp_and_holdings_summary():
    d = lm.manual_real_default()
    d["overview"] = {"total_assets": 100_000, "available_cash": 50_000, "today_pnl": 1000, "date": "2026-12-29", "note": "x"}
    d["holdings"] = [{"code": "sh600519", "name": "贵州茅台", "shares": 100, "cost_price": 1500, "current_price": 1600}]
    out = lm.manual_real_with_timestamp(d)
    assert out["saved_at"]
    s = lm.manual_real_summarize(out)
    assert s["position_value"] == 160_000
    assert s["position_pnl"] == 10_000
    assert s["positions"][0]["pnl_pct"] == 0.066667
