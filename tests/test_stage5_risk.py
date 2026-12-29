import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import risk


def idx(n=130, close_fn=None):
    dates = pd.bdate_range("2025-01-01", periods=n)
    closes = [close_fn(i) if close_fn else 100.0 + i for i in range(n)]
    return pd.DataFrame({"date": dates, "close": closes})


def test_load_default_config():
    c = risk.load_risk_config()
    assert c.short_ma == 20 and c.long_ma == 120


def test_insufficient_before_long_ma_formed():
    out = risk.evaluate_risk(idx(130))
    assert out.iloc[0]["state"] == "insufficient"
    assert out.iloc[118]["state"] == "insufficient"
    assert out.iloc[119]["state"] == "normal"


def test_trend_up_normal():
    out = risk.evaluate_risk(idx(130))
    assert out.iloc[-1]["state"] == "normal"


def test_drop_below_short_ma_defensive():
    def close(i):
        return 100.0 + i if i <= 128 else 50.0
    out = risk.evaluate_risk(idx(130, close))
    assert out.iloc[129]["state"] == "defensive"


def test_latest_risk_no_future_and_insufficient():
    h = idx(130)
    state = risk.latest_risk(h)
    assert state.state == "normal"
    assert state.as_of == h.iloc[-1]["date"].strftime("%Y-%m-%d")
    with pytest.raises(ValueError):
        risk.evaluate_risk(h.iloc[:0])
    short = risk.latest_risk(h.iloc[:50])
    assert short.state == "insufficient"


def test_config_validation():
    with pytest.raises(ValueError):
        risk.RiskConfig(short_ma=0, long_ma=120)
    with pytest.raises(ValueError):
        risk.RiskConfig(short_ma=120, long_ma=20)


def test_crash_guard_enters_defensive_and_recovers_above_ma60():
    closes = [100.0 + i for i in range(70)]
    closes.append(closes[-1] * 0.93)  # -7% day -> defensive
    closes.append(closes[-1] * 1.15)  # recovery above MA60 -> normal
    d = idx(len(closes), lambda i: closes[i])
    out = risk.evaluate_crash_guard(d)
    assert out.iloc[69]["state"] == "normal"
    assert out.iloc[70]["state"] == "defensive"
    assert out.iloc[71]["state"] == "normal"
    assert risk.latest_crash_guard(d.iloc[:10]).state == "insufficient"


def test_crash_guard_config_validation():
    with pytest.raises(ValueError):
        risk.CrashGuardConfig(crash_return=0.1)
    with pytest.raises(ValueError):
        risk.CrashGuardConfig(recover_ma=1)
