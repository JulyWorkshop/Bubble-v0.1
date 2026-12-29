import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import scenario as sc


def frames(n=12, closes=None, up=2000, down=5):
    dates = pd.date_range("2026-01-01", periods=n, freq="B")
    closes = closes or [100 + i for i in range(n)]
    idx = pd.DataFrame({"date": dates, "market_close": closes})
    br = pd.DataFrame({"date": dates, "up_count": [up] * n, "limit_down_count": [down] * n})
    return idx, br


def test_bull_oscillation_bear_states():
    idx, br = frames(12, closes=[100 + i for i in range(12)], up=2000, down=5)
    assert sc.evaluate_scenario(idx, br).state == "bull"
    idx, br = frames(12, closes=[100 + i for i in range(12)], up=2000, down=15)
    assert sc.evaluate_scenario(idx, br).state == "oscillation"
    idx, br = frames(12, closes=[100 - i for i in range(12)], up=2000, down=5)
    assert sc.evaluate_scenario(idx, br).state == "bear"


def test_insufficient_short_history():
    idx, br = frames(3)
    assert sc.evaluate_scenario(idx, br).state == "insufficient"


def test_missing_breadth_row_is_hard_error():
    idx, br = frames(12)
    with pytest.raises(ValueError):
        sc.evaluate_scenario(idx, br.iloc[:-1])


def test_select_stages_filters_by_scenarios():
    class E:
        def __init__(self, sid, scenarios):
            self.stage_id = sid
            self.scenarios = tuple(scenarios)
    entries = [E("a", ["bull"]), E("b", ["bull", "oscillation"]), E("c", ["bear"])]
    assert [e.stage_id for e in sc.select_stages(entries, "bull")] == ["a", "b"]
    assert [e.stage_id for e in sc.select_stages(entries, "oscillation")] == ["b"]
    assert [e.stage_id for e in sc.select_stages(entries, "bear")] == ["c"]
    assert sc.select_stages(entries, "insufficient") == []
