"""Merge multi-stage stock hits, dedupe, weight, and choose the owner stage."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

__all__ = ["CandidateError", "Candidate", "merge_candidates", "K_PATTERN_COLUMNS"]

K_PATTERN_COLUMNS = ("bullish_engulfing", "harami", "harami_cross")


class CandidateError(ValueError):
    pass


@dataclass(frozen=True)
class Candidate:
    code: str
    name: str
    stage_ids: tuple[str, ...]
    hit_count: int
    k_hit: bool
    weight: float
    owner_stage: str
    close: float


def merge_candidates(
    stage_hits: Mapping[str, Sequence[str]],
    pattern_rows: Mapping[str, Mapping[str, bool]],
    priorities: Mapping[str, int],
    quotes: Mapping[str, object],
) -> list[Candidate]:
    per_code: dict[str, set[str]] = {}
    for stage_id, codes in stage_hits.items():
        for code in codes:
            per_code.setdefault(code, set()).add(stage_id)
    out: list[Candidate] = []
    for code, stage_ids in per_code.items():
        quote = quotes.get(code)
        if quote is None:
            raise CandidateError(f"{code}: 候选缺少行情，无法计算价格/名称")
        flags = pattern_rows.get(code, {}) or {}
        k_hit = any(bool(flags.get(name, False)) for name in K_PATTERN_COLUMNS)
        ordered = tuple(sorted(stage_ids, key=lambda s: (int(priorities.get(s, 10**9)), s)))
        m = len(stage_ids)
        weight = round(1.0 * m + 0.3 * (1 if k_hit else 0), 10)
        owner = ordered[0]
        out.append(Candidate(
            code=code, name=str(getattr(quote, "name", code)),
            stage_ids=ordered, hit_count=m, k_hit=k_hit, weight=weight,
            owner_stage=owner, close=float(getattr(quote, "close")),
        ))
    out.sort(key=lambda x: (-x.weight, -x.hit_count, int(priorities.get(x.owner_stage, 10**9)), x.code))
    return out
