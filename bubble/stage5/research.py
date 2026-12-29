"""v0.1 research backtest (single stage, recent online K-line window).

This is a *research* replay, not forward validation evidence: historical
breadth is approximated from K-line moves (no historical ST/limit-price
snapshots), so results are labelled approximate and never promote a stage.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

import pandas as pd

from bubble.stage4.metrics import performance_metrics
from bubble.scenario import evaluate_scenario_frame

from bubble.stage5 import candidates as cand_mod
from bubble.stage5 import universe as uni
from bubble.stage5.data import Quote
from bubble.stage5.simulation import (
    SimAccount, build_frame, pattern_flags, run_day, screen_stage_hits,
)

__all__ = ["ResearchError", "ResearchResult", "approximate_breadth", "run_research_replay"]


class ResearchError(ValueError):
    pass


@dataclass(frozen=True)
class ResearchResult:
    stage_id: str
    start_date: str
    end_date: str
    trading_days: int
    initial_cash: float
    final_equity: float
    total_return: float
    max_drawdown: float
    trades: int
    candidates: int
    error: str = ""
    note: str = "研究回测（在线 K 线近似历史广度；非前向验证证据，不改变验证状态）"


def approximate_breadth(all_histories: Mapping[str, pd.DataFrame], index_dates: Sequence[str]) -> pd.DataFrame:
    """Approximate historical breadth from close-to-close moves.

    Not authoritative: historical limit prices / ST status are unavailable.
    Uses board move thresholds (-9.5% main, -19.5% ChiNext/STAR).
    """
    series: dict[str, pd.Series] = {}
    for code, h in all_histories.items():
        if h is None or h.empty:
            continue
        s = h.set_index(h["date"].astype(str))["close"].astype(float)
        series[code] = s
    if not series:
        raise ResearchError("没有可用于估算广度的历史数据")
    closes = pd.DataFrame(series).sort_index()
    ret = closes.pct_change()
    up = (ret > 0).sum(axis=1)
    down = 0
    main_cols = [c for c in closes.columns if uni.classify_board(c) == "main"]
    growth_cols = [c for c in closes.columns if uni.classify_board(c) in ("chinext", "star")]
    if main_cols:
        down = down + (ret[main_cols] <= -0.095).sum(axis=1)
    if growth_cols:
        down = down + (ret[growth_cols] <= -0.195).sum(axis=1)
    total = closes.notna().sum(axis=1)
    out = pd.DataFrame({"date": closes.index.astype(str), "up_count": up.astype(int).values,
                        "limit_down_count": down.astype(int).values, "total": total.astype(int).values})
    return out[out["date"].isin(set(map(str, index_dates)))].reset_index(drop=True)


def _quote_for(code: str, hist: pd.DataFrame, date: str) -> Quote | None:
    rows = hist[hist["date"].astype(str) == date]
    if rows.empty:
        return None
    r = rows.iloc[-1]
    prior = hist[hist["date"].astype(str) < date]
    prev = float(prior.iloc[-1]["close"]) if not prior.empty else float(r["close"])
    board = uni.classify_board(code)
    ratio = 1.2 if board in ("chinext", "star") else 1.1
    close = float(r["close"])
    return Quote(code=code, name=code, close=close, prev_close=prev, open=float(r["open"]),
                 high=float(r["high"]), low=float(r["low"]), volume=float(r["volume"]),
                 amount=float(r["amount"]), limit_up=round(prev * ratio, 2),
                 limit_down=round(prev * (2 - ratio), 2), date=date, as_of=f"{date} 15:00:00")


def run_research_replay(
    stage: Any, *, stage_id: str, histories: Mapping[str, pd.DataFrame],
    all_histories: Mapping[str, pd.DataFrame], pool: frozenset[str],
    index_history: pd.DataFrame, days: int = 20, initial_cash: float = 100_000.0,
) -> dict[str, Any]:
    idx = index_history.copy()
    idx["date"] = idx["date"].astype(str)
    idx = idx.sort_values("date").reset_index(drop=True)
    dates = idx["date"].tolist()
    if len(dates) < 12:
        raise ResearchError("研究回测需要至少 12 个交易日的指数历史")
    breadth = approximate_breadth(all_histories, dates)
    breadth = breadth[breadth["date"].isin(dates)].reset_index(drop=True)
    idx = idx[idx["date"].isin(set(breadth["date"]))].reset_index(drop=True)
    if len(idx) < 12:
        raise ResearchError("研究回测历史/广度覆盖不足")
    idx_frame = idx[["date", "close"]].rename(columns={"close": "market_close"}).copy()
    states = evaluate_scenario_frame(idx_frame, breadth)
    state_by_date = dict(zip(idx_frame["date"].astype(str), states["state"].astype(str)))
    replay_dates = [d for d in idx_frame["date"].astype(str).tolist()[-max(1, int(days)):] if state_by_date.get(d) != "insufficient"]
    if not replay_dates:
        raise ResearchError("所选日期范围内没有可回放的 Scenario（预热不足）")
    pool_codes = [c for c in histories if uni.eligible(c, c, pool) and c in all_histories]
    if not pool_codes:
        raise ResearchError("股票池为空")
    bmap = {str(r["date"]): r for _, r in breadth.iterrows()}
    with tempfile.TemporaryDirectory(prefix="bubble-research-") as td:
        acct = SimAccount.create(td, "main", initial_cash=initial_cash)
        total_candidates = 0
        for d in replay_dates:
            st = state_by_date.get(d, "insufficient")
            b = bmap.get(d)
            if b is None:
                continue
            quotes = {}
            for code in pool_codes:
                q = _quote_for(code, histories[code], d)
                if q is not None and q.volume > 0 and q.high > 0 and q.low > 0:
                    quotes[code] = q
            br = SimpleNamespace(up_count=int(b["up_count"]), limit_down_count=int(b["limit_down_count"]))
            cands: list[cand_mod.Candidate] = []
            if st in stage.scenarios and quotes:
                hits = screen_stage_hits(stage, histories=histories, quotes=quotes,
                                         index_frame=idx_frame, breadth=br, pool=pool, as_of=d)
                patterns = {}
                for c in hits:
                    f = build_frame(histories[c], quotes[c], index_frame=idx_frame, breadth=br, as_of=d)
                    patterns[c] = pattern_flags(f, as_of=d)
                cands = cand_mod.merge_candidates({stage_id: hits}, patterns, {stage_id: 1}, quotes)
                total_candidates += len(cands)
            mkt_close = float(idx_frame.loc[idx_frame["date"] == d, "market_close"].iloc[0])
            run_day(acct, d, candidates=cands, frames=histories, quotes=quotes,
                    stage_specs={stage_id: stage}, main=False,
                    market_close=mkt_close, up_count=float(b["up_count"]),
                    limit_down_count=float(b["limit_down_count"]), market_frame=idx_frame)
        daily = pd.DataFrame(acct.equity_history)
        if daily.empty:
            raise ResearchError("回放没有产生净值")
        daily["date"] = pd.to_datetime(daily["date"])
        m = performance_metrics(daily, initial_cash)
        return {
            "stage_id": stage_id, "start_date": replay_dates[0], "end_date": replay_dates[-1],
            "trading_days": len(replay_dates), "initial_cash": initial_cash,
            "final_equity": float(m["final_equity"]), "total_return": float(m["total_return"]),
            "max_drawdown": float(m["max_drawdown"]), "trades": len(acct.trades),
            "candidates": total_candidates, "closed_trades": sum(1 for t in acct.trades if t.side == "sell"),
            "scenario_counts": {k: sum(1 for d in replay_dates if state_by_date.get(d) == k)
                                for k in ("bull", "oscillation", "bear")},
            "note": "研究回测（在线 K 线近似历史广度；单 stage；非前向验证证据，不改变验证状态）",
        }
