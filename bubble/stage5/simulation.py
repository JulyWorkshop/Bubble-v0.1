"""Daily multi-stock simulation ledger for Bubble v0.1 (simulation only).

The main account merges all eligible stages (weighted allocation).  Each
stage's validation subledger is the same engine running one stage with
equal-weight allocation.  No broker, no real orders.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from bubble.cost import DEFAULT_PARAMS, trade_cost

from bubble.stage5 import allocation as alloc_mod
from bubble.stage5.candidates import Candidate

__all__ = [
    "Position", "Trade", "DayResult", "SimAccount", "run_day",
    "screen_stage_hits", "build_frame",
]


@dataclass
class Position:
    code: str
    shares: int
    entry_price: float
    entry_date: str
    owner_stage: str
    stage_ids: tuple[str, ...]
    entry_cost: float


@dataclass
class Trade:
    date: str
    side: str
    code: str
    price: float
    shares: int
    fees: float
    total: float
    stage_id: str = ""


@dataclass(frozen=True)
class DayResult:
    date: str
    buys: tuple[Trade, ...] = ()
    sells: tuple[Trade, ...] = ()
    errors: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    equity: float = 0.0


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class SimAccount:
    def __init__(
        self, root: str | Path, kind: str, stage_id: str | None = None,
        initial_cash: float = 100_000.0,
    ):
        self.root = Path(root)
        self.kind = kind
        self.stage_id = stage_id
        self.initial_cash = float(initial_cash)
        self.cash = float(initial_cash)
        self.positions: dict[str, Position] = {}
        self.trades: list[Trade] = []
        self.processed_dates: list[str] = []
        self.errors: list[str] = []
        self.notes: list[str] = []
        self.equity_history: list[dict[str, Any]] = []
        self.started_at: str = ""

    @classmethod
    def create(cls, root: str | Path, kind: str, stage_id: str | None = None,
               initial_cash: float = 100_000.0) -> "SimAccount":
        if kind not in ("main", "validation"):
            raise ValueError(f"未知模拟账户类型：{kind}")
        if initial_cash <= 0 or not math.isfinite(initial_cash):
            raise ValueError("初始资金必须为正有限数")
        acct = cls(root, kind, stage_id=stage_id, initial_cash=initial_cash)
        acct.started_at = _now()
        if kind == "validation" and not stage_id:
            raise ValueError("验证子账本必须指定 stage_id")
        acct.save()
        return acct

    def _dir(self) -> Path:
        if self.kind == "main":
            return self.root / "sim" / "main"
        return self.root / "sim" / "validation" / str(self.stage_id)

    def _path(self) -> Path:
        return self._dir() / "account.json"

    def save(self) -> None:
        self._dir().mkdir(parents=True, exist_ok=True)
        data = {
            "version": 1, "kind": self.kind, "stage_id": self.stage_id,
            "initial_cash": self.initial_cash, "cash": self.cash,
            "positions": [asdict(p) for p in self.positions.values()],
            "trades": [asdict(t) for t in self.trades],
            "processed_dates": self.processed_dates, "errors": self.errors,
            "notes": self.notes,
            "equity_history": self.equity_history, "started_at": self.started_at,
        }
        path = self._path()
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    @classmethod
    def load(cls, root: str | Path, kind: str, stage_id: str | None = None) -> "SimAccount":
        probe = cls(root, kind, stage_id=stage_id)
        path = probe._path()
        if not path.exists():
            raise FileNotFoundError(f"模拟账户不存在：{path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        a = cls(root, data["kind"], stage_id=data.get("stage_id"),
                initial_cash=float(data["initial_cash"]))
        a.cash = float(data["cash"])
        a.positions = {
            p["code"]: Position(
                code=p["code"], shares=int(p["shares"]), entry_price=float(p["entry_price"]),
                entry_date=p["entry_date"], owner_stage=p["owner_stage"],
                stage_ids=tuple(p.get("stage_ids", ())), entry_cost=float(p.get("entry_cost", 0.0)),
            ) for p in data.get("positions", [])
        }
        a.trades = [Trade(**{k: t.get(k) for k in ("date", "side", "code", "price", "shares", "fees", "total", "stage_id")}) for t in data.get("trades", [])]
        a.processed_dates = list(data.get("processed_dates", []))
        a.errors = list(data.get("errors", []))
        a.notes = list(data.get("notes", []))
        a.equity_history = list(data.get("equity_history", []))
        a.started_at = str(data.get("started_at", ""))
        return a

    @classmethod
    def load_or_create(cls, root: str | Path, kind: str, stage_id: str | None = None,
                       initial_cash: float = 100_000.0) -> "SimAccount":
        try:
            return cls.load(root, kind, stage_id=stage_id)
        except FileNotFoundError:
            return cls.create(root, kind, stage_id=stage_id, initial_cash=initial_cash)


def _price_at(p: Position, current_close: float) -> float:
    return float(current_close)


def _current_frame(
    frame: pd.DataFrame, quote: Any, date: str, entry_price: float,
    holding_days: int, *, market_close: float | None = None,
    up_count: float | None = None, limit_down_count: float | None = None,
    market_frame: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Return a frame ending at ``date`` using quote's current OHLCV."""
    f = frame.copy()
    if "date" in f.columns and len(f):
        f = f[pd.to_datetime(f["date"], errors="coerce") <= pd.Timestamp(date)].reset_index(drop=True)
    if "date" not in f.columns:
        f.insert(0, "date", [""] * len(f))
    row = {
        "date": date, "open": float(quote.open), "high": float(quote.high),
        "low": float(quote.low), "close": float(quote.close),
        "volume": float(quote.volume), "amount": float(quote.amount),
    }
    if len(f) and str(f["date"].iloc[-1]) == date:
        for k, v in row.items():
            f.loc[f.index[-1], k] = v
    else:
        f = pd.concat([f, pd.DataFrame([row])], ignore_index=True)
    closes = pd.to_numeric(f["close"], errors="coerce")
    f["prev_close"] = closes.shift(1)
    f.loc[f.index[-1], "prev_close"] = float(quote.prev_close)
    if market_frame is not None and not market_frame.empty:
        m = market_frame.copy()
        m["date"] = m["date"].astype(str)
        if "market_close" in m.columns:
            f["date"] = f["date"].astype(str)
            f = f.drop(columns=[c for c in ("market_close",) if c in f.columns])
            f = f.merge(m[["date", "market_close"]], on="date", how="left")
    if "market_close" not in f.columns:
        f["market_close"] = closes.values
    if market_close is not None:
        f.loc[f.index[-1], "market_close"] = float(market_close)
    for col in ("up_count", "limit_down_count"):
        if col not in f.columns:
            f[col] = 0.0
        f.loc[f.index[-1], col] = 0.0 if (up_count if col == "up_count" else limit_down_count) is None else float(up_count if col == "up_count" else limit_down_count)
    for name, value in {
        "entry_price": entry_price, "holding_days": holding_days,
    }.items():
        f[name] = value
    return f


def _eval_condition(parsed: Any, frame: pd.DataFrame) -> bool:
    n = len(frame)
    if n == 0:
        return False
    columns = {}
    for name in parsed.required_columns:
        if name not in frame.columns:
            raise ValueError(f"缺少列 {name}")
        columns[name] = pd.to_numeric(frame[name], errors="coerce").to_numpy(dtype="float64")
    ev = parsed.evaluate(columns, length=n)
    if not bool(ev.ready[-1]) or bool(ev.nonfinite[-1]):
        return False
    return bool(ev.values[-1])


def _eval_price(parsed: Any, frame: pd.DataFrame, entry_price: float) -> float | None:
    n = len(frame)
    columns = {"entry_price": np.full(n, float(entry_price), dtype="float64")}
    for name in parsed.required_columns:
        if name == "entry_price":
            continue
        if name not in frame.columns:
            return None
        columns[name] = pd.to_numeric(frame[name], errors="coerce").to_numpy(dtype="float64")
    try:
        ev = parsed.evaluate(columns, length=n)
    except ValueError:
        return None
    if not bool(ev.ready[-1]) or bool(ev.nonfinite[-1]):
        return None
    value = float(ev.values[-1])
    return value if math.isfinite(value) and value > 0 else None


def _exit_price(
    pos: Position, frame: pd.DataFrame, quote: Any, date: str, spec: Any,
    holding_days: int, *, market_close: float | None = None,
    up_count: float | None = None, limit_down_count: float | None = None,
    market_frame: pd.DataFrame | None = None,
) -> tuple[float, str] | None:
    f = _current_frame(frame, quote, date, pos.entry_price, holding_days,
                       market_close=market_close, up_count=up_count,
                       limit_down_count=limit_down_count, market_frame=market_frame)
    # Stage4 order: fixed-price close_condition / take_profit are evaluated on
    # the day's high/low before the close-based stop_loss; a gap through the
    # target fills at the open (not at the better target).
    for rule, side in ((spec.spec.close_condition, "close_condition"), (spec.spec.take_profit, "take_profit")):
        target = _eval_price(rule.price, f, pos.entry_price)
        if target is None:
            continue
        if rule.direction == "up":
            if float(quote.open) >= target:
                return float(quote.open), side
            if float(quote.high) >= target:
                return float(target), side
        else:
            if float(quote.open) <= target:
                return float(quote.open), side
            if float(quote.low) <= target:
                return float(target), side
    for expr in spec.spec.stop_loss:
        if _eval_condition(expr, f):
            return float(quote.close), "stop_loss"
    return None


def _sell(account: SimAccount, pos: Position, price: float, date: str, reason: str) -> Trade:
    if not math.isfinite(price) or price <= 0:
        raise ValueError(f"{pos.code}: 拒绝以非正价格卖出（price={price}）")
    gross = price * pos.shares
    cost = trade_cost({"side": "sell", "price": price, "shares": pos.shares}, DEFAULT_PARAMS)
    fees = float(cost["total"])
    total = gross - fees
    tr = Trade(date=date, side="sell", code=pos.code, price=price, shares=pos.shares,
               fees=fees, total=total, stage_id=pos.owner_stage)
    account.cash += total
    account.trades.append(tr)
    return tr


def run_day(
    account: SimAccount,
    date: str,
    *,
    candidates: Sequence[Candidate],
    frames: Mapping[str, pd.DataFrame],
    quotes: Mapping[str, Any],
    stage_specs: Mapping[str, Any],
    main: bool = True,
    risk_state: str = "normal",
    market_close: float | None = None,
    up_count: float | None = None,
    limit_down_count: float | None = None,
    market_frame: pd.DataFrame | None = None,
) -> DayResult:
    date = str(date)
    if date in account.processed_dates:
        return DayResult(date=date, equity=account.equity_history[-1]["equity"] if account.equity_history else account.cash)
    errors: list[str] = []
    notes: list[str] = []
    sells: list[Trade] = []
    buys: list[Trade] = []

    # --- exits for existing positions (T+1; entry day cannot exit)
    for code in list(account.positions):
        pos = account.positions[code]
        spec = stage_specs.get(pos.owner_stage)
        q = quotes.get(code)
        if spec is None or q is None:
            errors.append(f"{code}: 缺少 owner stage 或行情，无法评估退出")
            continue
        if q.volume <= 0 or q.high <= 0 or q.low <= 0:
            notes.append(f"{code}: 停牌/无有效行情，卖出延迟")
            continue
        if pos.entry_date == date:
            continue
        try:
            holding_days = sum(1 for d in list(account.processed_dates) + [date] if pos.entry_date < d <= date)
            result = _exit_price(pos, frames.get(code, pd.DataFrame()), q, date, spec, holding_days,
                                 market_close=market_close, up_count=up_count,
                                 limit_down_count=limit_down_count, market_frame=market_frame)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{code}: 退出评估失败：{exc}")
            continue
        if result is not None:
            price, _reason = result
            if getattr(q, "limit_down", 0) > 0 and float(q.close) <= float(q.limit_down) + 1e-9:
                notes.append(f"{code}: 跌停不可卖，止/平仓延迟")
                continue
            sells.append(_sell(account, pos, price, date, _reason))
            del account.positions[code]

    # risk clear: liquidate remaining active stocks at current close
    if risk_state in ("clear", "defensive"):
        for code in list(account.positions):
            pos = account.positions[code]
            q = quotes.get(code)
            if q is None:
                errors.append(f"{code}: 风控清仓缺少行情")
                continue
            if q.volume <= 0 or q.high <= 0 or q.low <= 0:
                notes.append(f"{code}: 停牌/无有效行情，风控清仓延迟")
                continue
            if getattr(q, "limit_down", 0) > 0 and float(q.close) <= float(q.limit_down) + 1e-9:
                notes.append(f"{code}: 风控清仓遇跌停/停牌不可卖，延迟")
                continue
            sells.append(_sell(account, pos, float(q.close), date, "risk_clear"))
            del account.positions[code]

    # --- new buys (risk reduce/clear/insufficient blocks new buys)
    if risk_state not in ("normal",) or True:
        may_buy = risk_state == "normal"
        if may_buy:
            today_sold = {t.code for t in sells}
            fresh = [c for c in candidates if c.code not in account.positions and c.code not in today_sold]
            if not main:
                fresh = [Candidate(code=c.code, name=c.name, stage_ids=c.stage_ids, hit_count=c.hit_count,
                                   k_hit=c.k_hit, weight=1.0, owner_stage=c.owner_stage, close=c.close)
                         for c in fresh]
            alloc = alloc_mod.allocate(fresh, account.cash)
            for item in alloc.selected:
                q = quotes.get(item.code)
                if q is None:
                    errors.append(f"{item.code}: 买入缺少行情")
                    continue
                price = float(q.close)
                if getattr(q, "limit_up", 0) > 0 and price >= float(q.limit_up) - 1e-9:
                    notes.append(f"{item.code}: 涨停不可买，跳过")
                    continue
                cost = trade_cost({"side": "buy", "price": price, "shares": item.shares}, DEFAULT_PARAMS)
                fees = float(cost["total"])
                total_cost = price * item.shares + fees
                if total_cost > account.cash + 1e-9:
                    notes.append(f"{item.code}: 资金不足，跳过买入")
                    continue
                account.cash -= total_cost
                c = next((x for x in fresh if x.code == item.code), None)
                if c is None:
                    continue
                pos = Position(code=item.code, shares=item.shares, entry_price=price,
                               entry_date=date, owner_stage=c.owner_stage,
                               stage_ids=c.stage_ids, entry_cost=total_cost)
                account.positions[item.code] = pos
                tr = Trade(date=date, side="buy", code=item.code, price=price, shares=item.shares,
                           fees=fees, total=total_cost, stage_id=c.owner_stage)
                account.trades.append(tr)
                buys.append(tr)

    equity = account.cash
    for code, pos in account.positions.items():
        q = quotes.get(code)
        equity += pos.shares * (float(q.close) if q is not None else pos.entry_price)
    account.equity_history.append({"date": date, "equity": round(equity, 2), "cash": round(account.cash, 2)})
    account.processed_dates.append(date)
    account.errors.extend(f"{date}: {e}" for e in errors)
    account.notes.extend(f"{date}: {n}" for n in notes)
    account.save()
    return DayResult(date=date, buys=tuple(buys), sells=tuple(sells), errors=tuple(errors),
                     notes=tuple(notes), equity=equity)


# ---------------------------------------------------------------- screening
def build_frame(
    history: pd.DataFrame, quote: Any, *, index_frame: pd.DataFrame | None = None,
    breadth: Any = None, as_of: str | None = None,
) -> pd.DataFrame:
    f = history.copy()
    f["date"] = f["date"].astype(str)
    if as_of is not None:
        f = f[f["date"] <= str(as_of)]
    f = f.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    current = {
        "date": quote.date, "open": float(quote.open), "high": float(quote.high),
        "low": float(quote.low), "close": float(quote.close),
        "volume": float(quote.volume), "amount": float(quote.amount),
    }
    if len(f) and f["date"].iloc[-1] != quote.date:
        raise ValueError(f"{quote.code}: K 线只到 {f['date'].iloc[-1]}，未覆盖 {quote.date}（拒绝用旧数据）")
    if len(f) and f["date"].iloc[-1] == quote.date:
        for k, v in current.items():
            f.loc[f.index[-1], k] = v
    else:
        f = pd.concat([f, pd.DataFrame([current])], ignore_index=True)
    closes = pd.to_numeric(f["close"], errors="coerce")
    f["prev_close"] = closes.shift(1)
    f.loc[f.index[-1], "prev_close"] = float(quote.prev_close)
    if index_frame is not None:
        m = index_frame.copy()
        m["date"] = m["date"].astype(str)
        f = f.merge(m[["date", "market_close"]], on="date", how="left")
    else:
        f["market_close"] = closes
    f["up_count"] = float(getattr(breadth, "up_count", 0)) if breadth is not None else 0.0
    f["limit_down_count"] = float(getattr(breadth, "limit_down_count", 0)) if breadth is not None else 0.0
    return f


def screen_stage_hits(
    stage: Any, *, histories: Mapping[str, pd.DataFrame], quotes: Mapping[str, Any],
    index_frame: pd.DataFrame, breadth: Any, pool: frozenset[str], as_of: str | None = None,
) -> list[str]:
    """Return codes passing open_condition + buy_condition for one stage."""
    from bubble.stage5.universe import eligible

    hits: list[str] = []
    for code, hist in histories.items():
        q = quotes.get(code)
        if q is None or q.volume <= 0 or q.high <= 0 or q.low <= 0 or not eligible(code, q.name, pool):
            continue
        try:
            h = hist
            if as_of is not None:
                h = hist[hist["date"].astype(str) <= str(as_of)]
            if h.empty or str(h["date"].iloc[-1]) != q.date:
                continue
            frame = build_frame(h, q, index_frame=index_frame, breadth=breadth, as_of=as_of)
            # require the index to cover the last row
            if pd.isna(frame["market_close"].iloc[-1]):
                continue
            for expr in (*stage.spec.open_conditions, *stage.spec.buy_conditions):
                if not _eval_condition(expr, frame):
                    break
            else:
                hits.append(code)
        except Exception:
            continue
    return hits


def pattern_flags(frame: pd.DataFrame, as_of: str | None = None) -> dict[str, bool]:
    from bubble.patterns import detect_patterns

    try:
        f = frame
        if as_of is not None and "date" in f.columns:
            f = f[pd.to_datetime(f["date"], errors="coerce") <= pd.Timestamp(as_of)]
        out = detect_patterns(f[["open", "high", "low", "close"]])
        row = out.iloc[-1]
        return {k: bool(row[k]) for k in ("bullish_engulfing", "harami", "harami_cross")}
    except Exception:
        return {"bullish_engulfing": False, "harami": False, "harami_cross": False}
