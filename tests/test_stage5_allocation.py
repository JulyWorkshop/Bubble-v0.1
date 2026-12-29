import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import allocation as al
from bubble.stage5.candidates import Candidate


def cand(code, weight, price=10.0):
    return Candidate(code=code, name=code, stage_ids=("s",), hit_count=1, k_hit=False,
                     weight=weight, owner_stage="s", close=price)


def test_equal_weights_degenerate_to_equal_cash_allocation():
    cs = [cand("sh600000", 1.0), cand("sh600001", 1.0)]
    res = al.allocate(cs, 20_000.0)
    assert len(res.selected) == 2
    # 每只约 10,000 元（10 元 * 900 股 + 费用），不是固定 100 股
    assert all(item.shares >= 100 for item in res.selected)
    assert abs(res.selected[0].shares - res.selected[1].shares) <= 100
    assert res.cash_left >= 0
    assert res.total_cost <= 20_000.0
    assert (res.total_cost + res.cash_left) == pytest.approx(20_000.0)


def test_higher_weight_gets_more_money():
    res = al.allocate([cand("sh600000", 2.0), cand("sh600001", 1.0)], 30_000.0)
    by = {i.code: i for i in res.selected}
    assert by["sh600000"].shares > by["sh600001"].shares
    assert by["sh600000"].target == pytest.approx(20_000.0, abs=2000)


def test_cannot_afford_one_lot_returns_empty():
    res = al.allocate([cand("sh600000", 1.0, price=1000.0)], 500.0)
    assert not res.selected
    assert res.cash_left == 500.0


def test_high_priced_stock_dropped_k_reduces():
    cs = [cand("sh600000", 2.0, price=10.0), cand("sh600001", 1.0, price=5000.0)]
    res = al.allocate(cs, 30_000.0)
    assert [i.code for i in res.selected] == ["sh600000"]
    assert res.total_cost <= 30_000.0


def test_total_cost_conservation_and_no_duplicate_codes():
    cs = [cand("sh600000", 2.3), cand("sh600001", 1.0), cand("sh600002", 1.3)]
    res = al.allocate(cs, 100_000.0)
    assert len({i.code for i in res.selected}) == len(res.selected)
    assert res.cash_left + res.total_cost == pytest.approx(100_000.0)
    assert all(i.shares % 100 == 0 and i.shares >= 100 for i in res.selected)
