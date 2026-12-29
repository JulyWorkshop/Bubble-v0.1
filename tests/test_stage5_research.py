import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import research, schema


def _frame(n=20, start=10.0):
    dates = pd.bdate_range("2026-01-01", periods=n).strftime("%Y-%m-%d").tolist()
    closes = [start + i * 0.05 for i in range(n)]
    return pd.DataFrame({
        "date": dates, "open": closes, "high": [x * 1.01 for x in closes],
        "low": [x * 0.99 for x in closes], "close": closes,
        "volume": [1e6] * n, "amount": [1e7] * n,
    })


def _stage():
    return schema.load_stage_dict({
        "schema_version": 2, "stage_id": "demo", "name": "demo",
        "scenarios": ["bull", "oscillation", "bear"],
        "open_condition": ["1==1"], "buy_condition": ["close > ma(close,2)"],
        "stop_loss": ["close < entry_price * 0.9"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.5"},
        "take_profit": {"direction": "up", "price": "entry_price * 1.2"},
    })


def test_approximate_breadth_and_research_replay_smoke():
    h = {f"sh60000{i}": _frame(20, 10 + i) for i in range(5)}
    idx = _frame(20, 3000)
    b = research.approximate_breadth(h, idx["date"].tolist())
    assert len(b) == 20
    assert (b["up_count"].iloc[1:] == 5).all()
    r = research.run_research_replay(
        _stage(), stage_id="demo", histories=h, all_histories=h,
        pool=frozenset({"main"}), index_history=idx, days=5,
    )
    assert r["trading_days"] == 5
    assert r["start_date"] < r["end_date"]
    assert "研究" in r["note"]
    assert r["trades"] >= 1
    assert r["candidates"] >= 4  # 每个回放日都有候选；修复前只有最后一天
    # research must not mutate a registry; function has no registry argument by design


def test_research_replay_has_multi_day_round_trips():
    h = {f"sh60000{i}": _frame(20, 10 + i) for i in range(5)}
    idx = _frame(20, 3000)
    st = schema.load_stage_dict({
        "schema_version": 2, "stage_id": "hold_one", "name": "hold_one",
        "scenarios": ["bull", "oscillation", "bear"],
        "open_condition": ["1==1"], "buy_condition": ["close > ma(close,2)"],
        "stop_loss": ["holding_days >= 1"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.5"},
        "take_profit": {"direction": "up", "price": "entry_price * 1.2"},
    })
    r = research.run_research_replay(
        st, stage_id="hold_one", histories=h, all_histories=h,
        pool=frozenset({"main"}), index_history=idx, days=5,
    )
    assert r["candidates"] >= 4
    assert r["closed_trades"] >= 1
