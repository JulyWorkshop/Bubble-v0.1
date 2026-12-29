"""Daily Scenario wrapper: reuse the approved Stage 2 A/B/C/D rules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import pandas as pd

from bubble.scenario import evaluate_scenario_frame

__all__ = ["ScenarioDay", "evaluate_scenario", "select_stages"]


@dataclass(frozen=True)
class ScenarioDay:
    date: str
    state: str
    A: bool | None
    B: bool | None
    C: bool | None
    D: bool | None


def _b(value: Any) -> bool | None:
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return bool(value)


def evaluate_scenario(index: pd.DataFrame, breadth: pd.DataFrame, config: Any = None) -> ScenarioDay:
    frame = evaluate_scenario_frame(index, breadth, config)
    row = frame.iloc[-1]
    return ScenarioDay(
        date=pd.Timestamp(row["date"]).strftime("%Y-%m-%d"),
        state=str(row["state"]), A=_b(row["A"]), B=_b(row["B"]),
        C=_b(row["C"]), D=_b(row["D"]),
    )


def select_stages(entries: Iterable[Any], state: str) -> list[Any]:
    """Return stage entries whose scenarios contain current state."""
    if state == "insufficient":
        return []
    return [e for e in entries if state in tuple(e.scenarios)]
