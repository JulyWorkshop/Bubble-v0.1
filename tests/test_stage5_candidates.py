import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.stage5 import candidates as c
from bubble.stage5.data import Quote


def q(code, name="测试", close=10.0):
    return Quote(code=code, name=name, close=close, prev_close=9.9, open=9.9, high=10.1,
                 low=9.8, volume=1e6, amount=1e7, limit_up=11.0, limit_down=9.0,
                 date="2026-12-24", as_of="2026-12-24 15:00:00")


def test_merge_weight_and_owner():
    hits = {"short": ["sh600000", "sz000001"], "mid": ["sh600000"], "long": ["sh600000"]}
    patterns = {"sh600000": {"bullish_engulfing": True, "harami": False, "harami_cross": False}}
    out = c.merge_candidates(hits, patterns, {"short": 1, "mid": 2, "long": 3},
                             {"sh600000": q("sh600000", "浦发银行"), "sz000001": q("sz000001")})
    by = {x.code: x for x in out}
    assert by["sh600000"].hit_count == 3
    assert by["sh600000"].k_hit is True
    assert by["sh600000"].weight == pytest.approx(3.3)
    assert by["sh600000"].owner_stage == "short"
    assert by["sh600000"].stage_ids == ("short", "mid", "long")
    assert by["sz000001"].weight == pytest.approx(1.0)
    assert by["sz000001"].k_hit is False
    assert by["sz000001"].owner_stage == "short"


def test_k_group_never_creates_candidate_and_is_bool_capped():
    out = c.merge_candidates({}, {"sh600000": {"harami": True, "harami_cross": True}},
                             {}, {"sh600000": q("sh600000")})
    assert out == []
    out = c.merge_candidates({"s": ["sh600000"]},
                             {"sh600000": {"harami": True, "harami_cross": True}},
                             {"s": 1}, {"sh600000": q("sh600000")})
    assert out[0].k_hit is True
    assert out[0].weight == pytest.approx(1.3)  # 不是 1.6


def test_same_stage_duplicate_code_counts_once():
    out = c.merge_candidates({"s": ["sh600000", "sh600000"]}, {}, {"s": 1}, {"sh600000": q("sh600000")})
    assert out[0].hit_count == 1
    assert out[0].weight == pytest.approx(1.0)


def test_sort_weight_then_count_then_code():
    hits = {"s1": ["sh600001", "sh600002"], "s2": ["sh600001"]}
    out = c.merge_candidates(hits, {}, {"s1": 1, "s2": 2},
                             {x: q(x) for x in ["sh600001", "sh600002"]})
    assert [x.code for x in out] == ["sh600001", "sh600002"]


def test_missing_quote_is_error():
    with pytest.raises(c.CandidateError):
        c.merge_candidates({"s": ["sh600000"]}, {}, {"s": 1}, {})
