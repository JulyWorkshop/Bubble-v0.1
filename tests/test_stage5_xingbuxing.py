import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import xingbuxing as xb


def _rows():
    return [
        {"date": "2026-01-02", "code": "a", "name": "A", "close_1430": 10.0,
         "returns": {"930": 0.10, "1": 0.05}},
        {"date": "2026-01-03", "code": "b", "name": "B", "close_1430": 20.0,
         "returns": {"930": -0.05, "1": 0.02}},
    ]


def test_compute_curve_sequential_compounding():
    r = xb.compute_signal_curve(_rows(), "930", initial_cash=100_000.0)
    assert r["signals"] == 2
    assert r["final_equity"] == pytest.approx(100_000 * 1.10 * 0.95)
    assert r["total_return"] == pytest.approx(1.10 * 0.95 - 1.0)
    assert r["win_rate"] == pytest.approx(0.5)
    assert r["max_drawdown"] == pytest.approx((110_000 - 104_500) / 110_000)


def test_compute_curve_unknown_rule():
    with pytest.raises(ValueError):
        xb.compute_signal_curve(_rows(), "bad")


def test_read_signal_csv_missing():
    with pytest.raises(FileNotFoundError):
        xb.read_signal_csv(Path(ROOT) / "build" / "no-such-project")
