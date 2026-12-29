import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import candidates as cand_mod
from bubble.stage5 import schema as s5
from bubble.stage5 import simulation as sim
from bubble.stage5.data import Quote


def quote(code, name="测试", close=10.0, high=10.1, low=9.9):
    return Quote(code=code, name=name, close=close, prev_close=close, open=close,
                 high=high, low=low, volume=1e6, amount=1e7, limit_up=close * 1.1,
                 limit_down=close * 0.9, date="2026-01-05", as_of="2026-01-05 15:00:00")


def stage(stage_id="s1", stop="close < entry_price * 0.95", tp="entry_price * 1.10"):
    data = {
        "schema_version": 2, "stage_id": stage_id, "name": stage_id,
        "scenarios": ["bull"], "open_condition": ["1 == 1"],
        "buy_condition": ["close > ma(close, 2)"],
        "stop_loss": [stop],
        "close_condition": {"direction": "down", "price": "entry_price * 0.50"},
        "take_profit": {"direction": "up", "price": tp},
    }
    return s5.load_stage_dict(data)


def cand(code, stage_ids=("s1",), weight=1.0, owner="s1", close=10.0):
    return cand_mod.Candidate(code=code, name=code, stage_ids=tuple(stage_ids),
                              hit_count=len(stage_ids), k_hit=False, weight=weight,
                              owner_stage=owner, close=close)


def frames(code, closes, high=None, low=None):
    import pandas as pd
    n = len(closes)
    dates = pd.bdate_range("2026-01-01", periods=n).strftime("%Y-%m-%d").tolist()
    closes = list(closes)
    highs = high if high is not None else [c * 1.01 for c in closes]
    lows = low if low is not None else [c * 0.99 for c in closes]
    return pd.DataFrame({"date": dates, "open": closes, "high": highs,
                         "low": lows, "close": closes, "volume": [1e6] * n,
                         "amount": [1e7] * n, "prev_close": [None] + closes[:-1]})


def test_main_account_buy_dedupe_fees_and_idempotent(tmp_path):
    acct = sim.SimAccount.create(tmp_path / "run", "main", initial_cash=100_000.0)
    f = {"sh600000": frames("sh600000", [10.0]), "sh600001": frames("sh600001", [10.0])}
    q = {"sh600000": quote("sh600000"), "sh600001": quote("sh600001")}
    cs = [cand("sh600000", weight=2.0), cand("sh600001", weight=1.0)]
    r = sim.run_day(acct, "2026-01-05", candidates=cs, frames=f, quotes=q,
                    stage_specs={"s1": stage()}, main=True)
    assert len(r.buys) == 2
    assert len(acct.positions) == 2
    assert acct.positions["sh600000"].shares > acct.positions["sh600001"].shares
    assert acct.cash + sum(p.shares * 10.0 for p in acct.positions.values()) <= 100_000.0 + 1e-6
    assert sum(t.side == "buy" for t in acct.trades) == 2
    cash = acct.cash
    # same date rerun = no-op
    r2 = sim.run_day(acct, "2026-01-05", candidates=cs, frames=f, quotes=q,
                     stage_specs={"s1": stage()}, main=True)
    assert r2.buys == ()
    assert acct.cash == cash
    assert sum(t.side == "buy" for t in acct.trades) == 2


def test_owner_stage_exit_and_t_plus_one(tmp_path):
    acct = sim.SimAccount.create(tmp_path / "run", "main", initial_cash=100_000.0)
    f1 = {"sh600000": frames("sh600000", [10.0])}
    q1 = {"sh600000": quote("sh600000", close=10.0, high=10.1, low=9.9)}
    cs = [cand("sh600000", stage_ids=("aa", "bb"), owner="aa", weight=2.0)]
    sim.run_day(acct, "2026-01-05", candidates=cs, frames=f1, quotes=q1,
                stage_specs={"aa": stage("aa", stop="close < entry_price * 0.95"),
                             "bb": stage("bb", stop="close < entry_price * 0.80")}, main=True)
    assert "sh600000" in acct.positions
    # T+1: sell not before next trading day; price drops 4% => owner a stop 5% not triggered
    f2 = {"sh600000": frames("sh600000", [10.0, 9.6])}
    q2 = {"sh600000": quote("sh600000", close=9.6, high=9.7, low=9.5)}
    sim.run_day(acct, "2026-01-06", candidates=[], frames=f2, quotes=q2,
                stage_specs={"aa": stage("aa"), "bb": stage("bb")}, main=True)
    assert "sh600000" in acct.positions
    # next day close 9.4 < 9.5 -> owner a stop triggers; b's 8.0 would not
    f3 = {"sh600000": frames("sh600000", [10.0, 9.6, 9.4])}
    q3 = {"sh600000": quote("sh600000", close=9.4, high=9.5, low=9.3)}
    r = sim.run_day(acct, "2026-01-07", candidates=[], frames=f3, quotes=q3,
                    stage_specs={"aa": stage("aa"), "bb": stage("bb")}, main=True)
    assert "sh600000" not in acct.positions
    assert any(t.side == "sell" and t.code == "sh600000" for t in acct.trades)


def test_existing_position_not_bought_twice(tmp_path):
    acct = sim.SimAccount.create(tmp_path / "run", "main", initial_cash=100_000.0)
    f = {"sh600000": frames("sh600000", [10.0])}
    q = {"sh600000": quote("sh600000")}
    cs = [cand("sh600000", weight=1.0)]
    sim.run_day(acct, "2026-01-05", candidates=cs, frames=f, quotes=q,
                stage_specs={"s1": stage()}, main=True)
    shares = acct.positions["sh600000"].shares
    f2 = {"sh600000": frames("sh600000", [10.0, 10.0])}
    q2 = {"sh600000": quote("sh600000")}
    # make date new by changing quote date (frames last date driven by bdate start not quote)
    r = sim.run_day(acct, "2026-01-06", candidates=cs, frames=f2, quotes=q2,
                    stage_specs={"s1": stage()}, main=True)
    assert r.buys == ()
    assert acct.positions["sh600000"].shares == shares


def test_single_stage_validation_account_uses_equal_weights(tmp_path):
    acct = sim.SimAccount.create(tmp_path / "run", "validation", stage_id="s1", initial_cash=100_000.0)
    f = {x: frames(x, [10.0]) for x in ("sh600000", "sh600001")}
    q = {x: quote(x) for x in f}
    cs = [cand("sh600000", weight=2.0), cand("sh600001", weight=1.0)]
    r = sim.run_day(acct, "2026-01-05", candidates=cs, frames=f, quotes=q,
                    stage_specs={"s1": stage()}, main=False)
    assert len(r.buys) == 2
    a, b = acct.positions["sh600000"].shares, acct.positions["sh600001"].shares
    assert abs(a - b) <= 100


def test_account_save_load_roundtrip(tmp_path):
    root = tmp_path / "run"
    acct = sim.SimAccount.create(root, "main", initial_cash=100_000.0)
    f = {"sh600000": frames("sh600000", [10.0])}
    q = {"sh600000": quote("sh600000")}
    sim.run_day(acct, "2026-01-05", candidates=[cand("sh600000")], frames=f, quotes=q,
                stage_specs={"s1": stage()}, main=True)
    acct.save()
    loaded = sim.SimAccount.load(root, "main")
    assert loaded.initial_cash == acct.initial_cash
    assert set(loaded.positions) == {"sh600000"}
    assert loaded.positions["sh600000"].shares == acct.positions["sh600000"].shares
    assert loaded.processed_dates == ["2026-01-05"]


def test_take_profit_priority_over_close_stop_and_gap_fill(tmp_path):
    acct = sim.SimAccount.create(tmp_path / "run", "main", initial_cash=100_000.0)
    f1 = {"sh600000": frames("sh600000", [10.0])}
    q1 = {"sh600000": quote("sh600000", close=10.0)}
    sim.run_day(acct, "2026-01-05", candidates=[cand("sh600000")], frames=f1, quotes=q1,
                stage_specs={"s1": stage()}, main=True)
    # high 11.0 hits take-profit 11.0; close 9.6 would hit stop 9.5. Stage4 fills TP first.
    f2 = {"sh600000": frames("sh600000", [10.0, 9.6])}
    q2 = {"sh600000": quote("sh600000", close=9.6, high=11.0, low=8.0)}
    r = sim.run_day(acct, "2026-01-06", candidates=[], frames=f2, quotes=q2,
                    stage_specs={"s1": stage()}, main=True)
    assert r.sells and r.sells[0].price == 11.0
    # gap through target: open 11.5 >= 11.0, fill at open (not at 11.0)
    acct2 = sim.SimAccount.create(tmp_path / "run2", "main", initial_cash=100_000.0)
    sim.run_day(acct2, "2026-01-05", candidates=[cand("sh600000")], frames=f1, quotes=q1,
                stage_specs={"s1": stage()}, main=True)
    q3 = {"sh600000": replace(quote("sh600000", close=11.4, high=11.6, low=11.2), open=11.5)}
    r2 = sim.run_day(acct2, "2026-01-06", candidates=[], frames=f2, quotes=q3,
                     stage_specs={"s1": stage()}, main=True)
    assert r2.sells and r2.sells[0].price == 11.5


def test_holding_days_counts_trading_days(tmp_path):
    acct = sim.SimAccount.create(tmp_path / "run", "main", initial_cash=100_000.0)
    f1 = {"sh600000": frames("sh600000", [10.0])}
    q1 = {"sh600000": quote("sh600000", close=10.0)}
    st = stage(stage_id="hold2", stop="holding_days >= 2")
    sim.run_day(acct, "2026-01-09", candidates=[cand("sh600000", stage_ids=("hold2",), owner="hold2")],
                frames=f1, quotes=q1, stage_specs={"hold2": st}, main=True)
    # Friday -> Monday = 1 trading day, must NOT trigger
    f2 = {"sh600000": frames("sh600000", [10.0, 10.0])}
    r1 = sim.run_day(acct, "2026-01-12", candidates=[], frames=f2, quotes=q1,
                     stage_specs={"hold2": st}, main=True)
    assert not r1.sells and "sh600000" in acct.positions
    # Monday -> Tuesday = 2 trading days -> stop triggers
    r2 = sim.run_day(acct, "2026-01-13", candidates=[], frames=f2, quotes=q1,
                     stage_specs={"hold2": st}, main=True)
    assert r2.sells and "sh600000" not in acct.positions


def test_suspended_quote_never_sells_at_zero(tmp_path):
    acct = sim.SimAccount.create(tmp_path / "run", "main", initial_cash=100_000.0)
    f1 = {"sh600000": frames("sh600000", [10.0])}
    q1 = {"sh600000": quote("sh600000", close=10.0)}
    sim.run_day(acct, "2026-01-05", candidates=[cand("sh600000")], frames=f1, quotes=q1,
                stage_specs={"s1": stage()}, main=True)
    q_susp = replace(q1["sh600000"], open=0.0, high=0.0, low=0.0, volume=0.0,
                     limit_down=-1.0, date="2026-01-06", as_of="2026-01-06 15:00:00")
    f2 = {"sh600000": frames("sh600000", [10.0, 10.0])}
    r = sim.run_day(acct, "2026-01-06", candidates=[], frames=f2, quotes={"sh600000": q_susp},
                    stage_specs={"s1": stage()}, main=True)
    assert "sh600000" in acct.positions
    assert not r.sells
    assert any("停牌" in n for n in r.notes)
    assert acct.positions["sh600000"].shares > 0
