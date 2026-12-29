import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage4.schema import load_stage_dict
from bubble.stage4.simulator import run_stock_simulation


def test_stage4_allowed_dates_filters_new_buys_only():
    stage = load_stage_dict({
        "schema_version": 1, "stage_id": "all_buy", "name": "all_buy",
        "open_condition": ["1 == 1"], "buy_condition": ["close > 0"],
        "stop_loss": ["close < entry_price * 0.5"],
        "close_condition": {"direction": "down", "price": "entry_price * 0.1"},
        "take_profit": {"direction": "up", "price": "entry_price * 2"},
    })
    r = run_stock_simulation(
        stage, start="2024-01-01", end="2024-01-31", initial_capital=100000.0,
        codes=["sh600000", "sh600004"], allowed_dates=["2024-01-02", "2024-01-03"],
    )
    # Only the two allowed dates may open new positions; with 2 codes the first
    # day produces 2 candidates/buys, the second day is already held (0 new).
    assert r.summary["counts"]["candidates_total"] == 2
    assert r.summary["counts"]["buys"] == 2
