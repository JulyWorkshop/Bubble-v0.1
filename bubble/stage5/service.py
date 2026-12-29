"""Application service for the Bubble v0.1 desktop UI.

All v0.1 functionality is simulation-only.  There is deliberately no broker
or THS integration here; the real-account pages return a placeholder state.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from bubble.stage5 import candidates as cand_mod
from bubble.stage5 import data as md
from bubble.stage5 import hithink
from bubble.stage5 import live_manual
from bubble.stage5 import xingbuxing
from bubble.stage5 import schema as s5
from bubble.stage5 import scenario as sc
from bubble.stage5 import universe as uni
from bubble.stage5.registry import StageRegistry
from bubble.stage5.simulation import (
    SimAccount, build_frame, pattern_flags, run_day, screen_stage_hits,
)
from bubble.stage5.validation import evaluate_gate, promote_stage
from bubble.stage5.research import run_research_replay
from bubble.stage5.risk import latest_crash_guard, load_crash_guard_config

__all__ = ["Stage5Service", "default_root", "LIVE_PLACEHOLDER"]

LIVE_PLACEHOLDER = {
    "available": False,
    "message": "实盘下个版本开发 / 未接入",
    "detail": "v0.1 只做模拟盘；不连接券商、不登录、不提交任何真实订单。",
}
EXAMPLES_DIR = Path(__file__).with_name("examples")


def default_root() -> Path:
    env = os.environ.get("BUBBLE_V01_ROOT")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "BubbleData"
    return Path(__file__).resolve().parents[2] / "data" / "v01"


class Stage5Service:
    def __init__(self, root: str | Path | None = None, initial_cash: float = 100_000.0):
        self.root = Path(root) if root is not None else default_root()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "logs").mkdir(exist_ok=True)
        self.registry = StageRegistry(self.root)
        self.settings = self._load_settings(initial_cash)
        self.initial_cash = float(self.settings["initial_cash"])
        self.main = SimAccount.load_or_create(self.root, "main", initial_cash=self.initial_cash)
        self._lock = threading.RLock()
        self._shutdown_event = threading.Event()
        self._log_lock = threading.Lock()
        self._xing_runs: dict[str, Any] = {}
        self._xing_lock = threading.Lock()
        self._seed_examples()
        self.last_message = ""

    # ---------------- settings / seed
    def _settings_path(self) -> Path:
        return self.root / "settings.json"

    def _load_settings(self, initial_cash: float) -> dict[str, Any]:
        p = self._settings_path()
        defaults = {
            "initial_cash": float(initial_cash),
            "boards": sorted(uni.DEFAULT_BOARDS),
            "auto_time": "15:00",
        }
        if p.exists():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                defaults.update(d)
            except Exception:
                pass
        return defaults

    def _save_settings(self) -> None:
        tmp = self._settings_path().with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._settings_path())

    def _seed_examples(self) -> None:
        if self.registry.list_entries():
            return
        if not EXAMPLES_DIR.exists():
            return
        for p in sorted(EXAMPLES_DIR.glob("*.stage.json")):
            try:
                self.registry.import_stage(p)
            except Exception as exc:  # noqa: BLE001
                self._log("seed", f"示例 stage 导入失败 {p.name}: {exc}")
        self._log("seed", f"首次启动：导入 {len(self.registry.list_entries())} 个示例 stage（未验证）")

    # ---------------- logging
    def _log(self, kind: str, message: str) -> None:
        line = f"{datetime.now().isoformat(timespec='seconds')} [{kind}] {message}\n"
        try:
            with self._log_lock:
                with open(self.root / "logs" / "bubble.log", "a", encoding="utf-8") as fh:
                    fh.write(line)
        except OSError:
            pass
        self.last_message = message

    def log_client(self, message: str = "") -> dict[str, Any]:
        """Receive a browser-side error/notice so it lands in the same log file."""
        msg = str(message).replace("\r", " ").replace("\n", " | ")[:2000]
        self._log("client", msg or "(empty)")
        return {"ok": True}

    def logs(self, limit: int = 200) -> list[str]:
        p = self.root / "logs" / "bubble.log"
        if not p.exists():
            return []
        return p.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]

    # ---------------- stages
    def _entry_view(self, e: Any) -> dict[str, Any]:
        return {
            "stage_id": e.stage_id,
            "name": self._stage_name(e.stage_id) or e.stage_id,
            "stage_hash": e.stage_hash,
            "status": e.status,
            "category": e.category,
            "priority": e.priority,
            "scenario_list": list(e.scenario_list),
            "validation": e.validation,
            "manual_approval": e.manual_approval,
            "validation_progress": self._validation_progress(e.stage_id),
        }

    def _stage_name(self, stage_id: str) -> str | None:
        e = self.registry.get(stage_id)
        path = self.root / e.file
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            return d.get("name")
        except Exception:
            return None

    def _validation_progress(self, stage_id: str) -> dict[str, Any]:
        try:
            a = SimAccount.load(self.root, "validation", stage_id=stage_id)
        except FileNotFoundError:
            return {"trading_days": 0, "closed_trades": 0, "equity": 100_000.0, "started": False}
        closed = sum(1 for t in a.trades if t.side == "sell")
        eq = a.equity_history[-1]["equity"] if a.equity_history else a.initial_cash
        return {
            "trading_days": len(a.processed_dates),
            "closed_trades": closed,
            "equity": eq,
            "started": bool(a.processed_dates),
            "initial_cash": a.initial_cash,
        }

    def stages(self) -> list[dict[str, Any]]:
        self.registry.refresh_all()
        return [self._entry_view(e) for e in self.registry.list_entries()]

    def import_stage(self, path: str, *, overwrite: bool = False) -> dict[str, Any]:
        with self._lock:
            e = self.registry.import_stage(path, overwrite=overwrite)
            self._log("stage", f"导入 stage {e.stage_id}（未验证）")
            return self._entry_view(e)

    def import_stage_text(self, text: str, filename: str = "import.stage.json", overwrite: bool = False) -> dict[str, Any]:
        """Import stage JSON text coming from the UI file picker."""
        # ``overwrite`` is positional-or-keyword because the local HTTP bridge
        # forwards JSON args positionally: api('import_stage_text', text, name, true).
        with tempfile.TemporaryDirectory(prefix="bubble-stage-import-") as td:
            name = Path(filename).name
            if name.endswith(".stage.json"):
                pass
            elif name.endswith(".json"):
                name = name[:-5] + ".stage.json"
            else:
                name = name + ".stage.json"
            p = Path(td) / name
            p.write_text(text, encoding="utf-8")
            return self.import_stage(str(p), overwrite=overwrite)

    def set_category(self, stage_id: str, category: str) -> dict[str, Any]:
        return self._entry_view(self.registry.set_category(stage_id, category))

    def set_priority(self, stage_id: str, priority: int) -> dict[str, Any]:
        return self._entry_view(self.registry.set_priority(stage_id, priority))

    def manual_approve(self, stage_id: str, reason: str) -> dict[str, Any]:
        with self._lock:
            e = self.registry.mark_manual_approved(stage_id, reason)
            self._log("stage", f"人工特批 {stage_id}：{reason}（仅记录；v0.1 无实盘）")
            return self._entry_view(e)

    def delete_stage(self, stage_id: str) -> dict[str, Any]:
        """Delete a stage from the repository. Refuses if main-account positions
        still depend on it; removes stage file + validation sub-ledger; keeps
        historical main-account trades for audit."""
        with self._lock:
            self.registry.get(stage_id)  # raises KeyError if unknown
            try:
                main = SimAccount.load(self.root, "main")
            except FileNotFoundError:
                main = None
            if main is not None:
                blocking = sorted(
                    p.code for p in main.positions.values()
                    if p.owner_stage == stage_id or stage_id in p.stage_ids
                )
                if blocking:
                    raise ValueError(
                        f"stage {stage_id} 仍是主账户持仓的 owner/命中 stage（{', '.join(blocking[:8])}）；"
                        "请等这些持仓退出后再删除，避免退出规则丢失"
                    )
            self.registry.delete_stage(stage_id)
            self._log("stage", f"删除 stage {stage_id}（stage 文件 + 验证子账本 + 侧车；主账户历史成交保留；不可恢复）")
            return {
                "deleted": stage_id,
                "note": "已删除 stage 文件、验证子账本、全局注册；主账户历史成交保留审计；删除不可恢复。",
            }

    # ---------------- settings / accounts
    def set_pool(self, boards: list[str]) -> dict[str, Any]:
        with self._lock:
            chosen = uni.validate_boards(boards)
            self.registry.set_pool_boards(chosen)
            self.settings["boards"] = sorted(chosen)
            self._save_settings()
            self._log("settings", f"股票池改为 {sorted(chosen)}；旧验证已失效")
            return {"boards": sorted(chosen), "pool_hash": self.registry.pool_hash}

    def set_initial_cash(self, value: float) -> dict[str, Any]:
        """Change default initial cash for NEW accounts only; existing ledgers are untouched."""
        try:
            amount = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("初始资金必须是数字") from exc
        if amount <= 0 or amount != amount or amount in (float("inf"), float("-inf")):
            raise ValueError("初始资金必须是正数")
        self.settings["initial_cash"] = amount
        self.initial_cash = amount
        self._save_settings()
        self._log("settings", f"默认初始资金改为 {amount}（仅新建账户生效；已有账户不变）")
        return {"initial_cash": amount, "note": "仅新建主模拟/验证账户生效；已有账户不变"}

    def account(self, kind: str, stage_id: str | None = None) -> dict[str, Any]:
        if kind not in ("main", "validation"):
            raise ValueError("未知模拟账户类型")
        if kind == "validation":
            if not stage_id or stage_id not in {e.stage_id for e in self.registry.list_entries()}:
                raise ValueError("未知 stage_id")
        a = SimAccount.load(self.root, kind, stage_id=stage_id)
        closed = sum(1 for t in a.trades if t.side == "sell")
        return {
            "kind": kind, "stage_id": stage_id, "initial_cash": a.initial_cash,
            "cash": round(a.cash, 2),
            "market_value": round(sum(p.shares * p.entry_price for p in a.positions.values()), 2),
            "equity": a.equity_history[-1]["equity"] if a.equity_history else a.initial_cash,
            "processed_dates": list(a.processed_dates),
            "positions": [
                {"code": p.code, "shares": p.shares, "entry_price": p.entry_price,
                 "entry_date": p.entry_date, "owner_stage": p.owner_stage,
                 "stage_ids": list(p.stage_ids)}
                for p in a.positions.values()
            ],
            "trades": [
                {"date": t.date, "side": t.side, "code": t.code, "price": t.price,
                 "shares": t.shares, "fees": t.fees, "total": t.total, "stage_id": t.stage_id}
                for t in a.trades[-80:]
            ],
            "equity_history": a.equity_history[-120:],
            "errors": a.errors[-20:],
            "notes": a.notes[-20:],
            "closed_trades": closed,
        }

    def accounts(self) -> dict[str, Any]:
        vals = []
        for e in self.registry.list_entries():
            try:
                vals.append(self.account("validation", e.stage_id))
            except FileNotFoundError:
                pass
        return {"main": self.account("main"), "validations": vals}

    # ---------------- data + run
    def _universe_codes(self) -> list[str]:
        p = Path(__file__).with_name("universe_codes.json")
        codes = json.loads(p.read_text(encoding="utf-8"))
        return [str(c) for c in codes]

    def _read_last_run(self) -> dict[str, Any] | None:
        p = self.root / "last_run.json"
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _write_last_run(self, data: dict[str, Any]) -> None:
        tmp = self.root / "last_run.json.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.root / "last_run.json")

    def run_simulation(self, date: str | None = None) -> dict[str, Any]:
        """Fetch a complete current snapshot + recent K-lines and run v0.1 simulation."""
        with self._lock:
            started = datetime.now()
            today = started.strftime("%Y-%m-%d")
            if date is None:
                last = self._read_last_run()
                if last and last.get("date") == today and today in self.main.processed_dates:
                    # Same-day rerun is a no-op; do not overwrite the record
                    # that contains that day's actual buys.
                    # BUT if this record was produced by an older data source
                    # (e.g. Tencent 704/68), refresh its breadth/Scenario display
                    # from the official Hithink whole-A counts without trading.
                    return self.refresh_official_breadth() or last
            codes = self._universe_codes()
            self._log("run", f"开始拉取行情（{len(codes)} 只候选代码）")
            try:
                snap = md.fetch_market_snapshot(codes, strict=False)
            except Exception as exc:
                self._log("error", f"行情快照失败：{exc}")
                raise
            quotes = dict(snap.quotes)
            run_date = date or snap.date
            if date is None and snap.date != today:
                raise md.DataError(f"今日（{today}）没有新的收盘行情（快照日期 {snap.date}，可能非交易日）；当天不运行")
            # A manual run during the trading session would freeze partial-day
            # OHLCV as final; only accept a completed session (snapshot time >= 15:00).
            try:
                as_of_dt = datetime.strptime(snap.as_of, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                as_of_dt = None
            now = datetime.now()
            if run_date == now.strftime("%Y-%m-%d") and now.hour * 60 + now.minute < 15 * 60:
                raise md.DataError("尚未收盘（15:00 前）不能运行当日模拟；盘中数据不能冻结为收盘价")
            if as_of_dt is not None and run_date == as_of_dt.strftime("%Y-%m-%d") and as_of_dt.hour * 60 + as_of_dt.minute < 15 * 60:
                raise md.DataError(f"快照时间 {snap.as_of} 尚未收盘，不能当作当日收盘数据")
            pool = uni.validate_boards(self.settings.get("boards", ["main"]))
            pool_codes = [
                c for c in codes if c in quotes and uni.eligible(c, quotes[c].name, pool)
                and quotes[c].volume > 0 and quotes[c].high > 0 and quotes[c].low > 0
            ]
            held_codes = [c for c in self.main.positions if c not in pool_codes]
            fetch_codes = list(dict.fromkeys(pool_codes + held_codes))
            # fetch index history and the stock history we actually need
            try:
                raw = md.fetch_tencent_klines(["sh000001"], days=260, workers=1, strict=False)
                raw.update(md.fetch_tencent_klines(fetch_codes, days=260, workers=24, strict=False))
            except Exception as exc:
                self._log("error", f"K 线失败：{exc}")
                raise
            if "sh000001" not in raw:
                raise md.DataError("缺少上证指数 K 线，无法计算 Scenario")
            idx = raw.pop("sh000001")
            histories = {
                c: raw[c] for c in fetch_codes
                if c in raw and not raw[c].empty and str(raw[c]["date"].iloc[-1]) == run_date
            }
            # Coverage is required for the tradable pool only.  A held code
            # outside the pool (pool changed) or a suspended/delisted holding
            # may legitimately have no bar today; run_day will note/delay its
            # exit instead of aborting the whole daily run.
            missing = [c for c in pool_codes if c not in histories]
            if missing:
                raise md.DataError(
                    f"K 线不完整/未覆盖 {run_date}：{len(missing)}/{len(pool_codes)} 只缺失，例如 {missing[:5]}；当天不运行"
                )
            idx["date"] = idx["date"].astype(str)
            idx = idx.sort_values("date").reset_index(drop=True)
            if len(idx) and idx["date"].iloc[-1] != run_date:
                # fetch index snapshot and append if available
                try:
                    idxq = md.fetch_market_snapshot(["sh000001"], strict=True).quotes["sh000001"]
                    if idxq.date == run_date:
                        idx = pd.concat([idx, pd.DataFrame([{
                            "date": run_date, "open": idxq.open, "high": idxq.high,
                            "low": idxq.low, "close": idxq.close, "volume": idxq.volume,
                            "amount": idxq.amount,
                        }])], ignore_index=True)
                except Exception:
                    pass
            if idx.empty or idx["date"].iloc[-1] != run_date:
                raise md.DataError(f"指数数据未覆盖 {run_date}，不运行模拟")
            index_frame = idx[["date", "close"]].rename(columns={"close": "market_close"}).copy()
            index_frame["market_close"] = pd.to_numeric(index_frame["market_close"], errors="coerce")
            # Breadth: prefer the official Hithink whole-A snapshot + limit-down
            # pool (includes 北交所 & ST; matches 同花顺 client counts).  Fall
            # back to the Tencent snapshot (now including ST in limit-down) if
            # the key is missing/rate-limited/date mismatches.
            official_breadth = None
            hb_as_of = None
            try:
                hb = hithink.fetch_breadth()
                if hb["date"] != run_date:
                    raise ValueError(f"同花顺快照日期 {hb['date']} != 运行日 {run_date}")
                official_breadth = md.Breadth(
                    date=hb["date"], up_count=int(hb["up_count"]),
                    limit_down_count=int(hb["limit_down_count"]),
                    total=int(hb["total"]), source="hithink",
                )
                hb_as_of = hb.get("as_of")
                self._log("breadth", f"同花顺官方全A（含北交所/ST）：上涨 {official_breadth.up_count}，跌停 {official_breadth.limit_down_count}，有效 {official_breadth.total}（快照 {hb['quotes']} 只）")
            except Exception as exc:  # noqa: BLE001
                self._log("breadth", f"同花顺官方广度不可用，回退腾讯快照：{type(exc).__name__}: {exc}")
            breadth = official_breadth if official_breadth is not None else md.compute_breadth(quotes)
            if official_breadth is None:
                self._log("breadth", f"腾讯回退口径（含ST、不含北交所）：上涨 {breadth.up_count}，跌停 {breadth.limit_down_count}，有效 {breadth.total}")
            br = pd.DataFrame({
                "date": index_frame["date"].tolist(),
                "up_count": [breadth.up_count] * len(index_frame),
                "limit_down_count": [breadth.limit_down_count] * len(index_frame),
            })
            sday = sc.evaluate_scenario(index_frame, br)
            risk_cfg = load_crash_guard_config()
            # The validated harness acts on the PREVIOUS day's observed state
            # (signal at close t -> hold/defensive from next day), so today's
            # simulated action must use data up to the prior session only.
            try:
                risk_raw = md.fetch_tencent_klines(["sh510300"], days=260, workers=1, strict=False)
                risk_hist = risk_raw.get("sh510300")
                if risk_hist is None or risk_hist.empty or str(risk_hist["date"].iloc[-1]) != run_date:
                    raise ValueError("510300 风控参考 K 线未覆盖运行日")
                risk_hist = risk_hist.sort_values("date").reset_index(drop=True)
                risk_input = risk_hist.iloc[:-1] if len(risk_hist) > 1 else risk_hist
                risk_now = latest_crash_guard(risk_input, risk_cfg)
                risk_reference = "sh510300"
            except Exception as exc:
                risk_now = type("R", (), {"state": "insufficient"})()
                risk_reference = f"sh510300 unavailable: {exc}"
            risk_state = risk_now.state if risk_now.state in ("normal", "defensive") else "insufficient"
            self._log("scenario", f"{run_date} Scenario={sday.state} A={sday.A} B={sday.B} C={sday.C} D={sday.D} | Risk={risk_state}")
            stages = {e.stage_id: s5.load_stage_file(self.root / e.file) for e in self.registry.list_entries()}
            eligible = {e.stage_id: e for e in self.registry.list_entries() if sday.state in e.scenario_list}
            stage_hits: dict[str, list[str]] = {}
            all_patterns: dict[str, dict[str, bool]] = {}
            for sid in eligible:
                hits = screen_stage_hits(stages[sid], histories=histories, quotes=quotes,
                                         index_frame=index_frame, breadth=breadth, pool=pool)
                stage_hits[sid] = hits
                for code in hits:
                    if code not in all_patterns:
                        f = build_frame(histories[code], quotes[code], index_frame=index_frame, breadth=breadth)
                        all_patterns[code] = pattern_flags(f)
            priorities = {e.stage_id: e.priority for e in eligible.values()}
            merged = cand_mod.merge_candidates(stage_hits, all_patterns, priorities,
                                               {c: quotes[c] for c in {x for hits in stage_hits.values() for x in hits}})
            main_res = run_day(self.main, run_date, candidates=merged, frames=histories,
                               quotes=quotes, stage_specs=stages, main=True, risk_state=risk_state,
                               market_close=float(index_frame["market_close"].iloc[-1]),
                               up_count=float(breadth.up_count),
                               limit_down_count=float(breadth.limit_down_count),
                               market_frame=index_frame)
            # validation subledgers: one per registered stage, single-stage equal-weight
            for e in self.registry.list_entries():
                acct = SimAccount.load_or_create(self.root, "validation", stage_id=e.stage_id,
                                                 initial_cash=self.initial_cash)
                if run_date in acct.processed_dates:
                    continue
                if e.stage_id in stage_hits:
                    hits = stage_hits[e.stage_id]
                    pat = {c: all_patterns.get(c, {}) for c in hits}
                    vc = cand_mod.merge_candidates({e.stage_id: hits}, pat, {e.stage_id: e.priority},
                                                   {c: quotes[c] for c in hits})
                else:
                    vc = []
                run_day(acct, run_date, candidates=vc, frames=histories, quotes=quotes,
                        stage_specs=stages, main=False, risk_state=risk_state,
                        market_close=float(index_frame["market_close"].iloc[-1]),
                        up_count=float(breadth.up_count),
                        limit_down_count=float(breadth.limit_down_count),
                        market_frame=index_frame)
            data = {
                "date": run_date, "ran_at": started.isoformat(timespec="seconds"),
                "scenario": {"state": sday.state, "A": sday.A, "B": sday.B, "C": sday.C,
                             "D": sday.D, "date": sday.date},
                "risk": {"state": risk_state, "candidate": risk_cfg.name,
                         "validated_on": "510300 proxy 2014-2025; exploratory/post-hoc (not pre-registered)"},
                "risk_reference": risk_reference,
                "data": {"source": snap.source, "as_of": snap.as_of,
                         "quotes": len(quotes), "pool": len(pool_codes),
                         "histories": len(histories),
                         "scanned_codes": len(histories),
                          "breadth": {"up_count": breadth.up_count, "limit_down_count": breadth.limit_down_count,
                                      "total": breadth.total, "source": breadth.source,
                                      "as_of": hb_as_of or snap.as_of}},
                "index_history": [
                    {"date": str(r["date"]), "close": float(r["market_close"])}
                    for _, r in index_frame.tail(60).iterrows()
                ],
                "candidates": [
                    {"code": c.code, "name": c.name, "stage_ids": list(c.stage_ids),
                     "hit_count": c.hit_count, "k_hit": c.k_hit, "weight": c.weight,
                     "owner_stage": c.owner_stage, "close": c.close,
                     "take_profit": str(getattr(stages[c.owner_stage].spec.take_profit.price, "source", "")),
                     "stop_loss": [str(getattr(x, "source", "")) for x in stages[c.owner_stage].spec.stop_loss]}
                    for c in merged
                ],
                "bought": [t.code for t in main_res.buys],
                "errors": list(main_res.errors),
            }
            self._write_last_run(data)
            self._log("run", f"完成：Scenario={sday.state}，候选 {len(merged)}，主账户买入 {len(main_res.buys)}")
            return data

    def refresh_official_breadth(self) -> dict[str, Any] | None:
        """Refresh an existing last_run's breadth/Scenario from Hithink's official
        whole-A snapshot + limit-down pool. Does NOT trade or touch accounts.
        Used at startup / same-day rerun so old records (704/68) become the
        official counts (e.g. 735/90) without double-buying.
        """
        with self._lock:
            last = self._read_last_run()
            if not last:
                return None
            old = last.get("data", {}).get("breadth", {})
            if old.get("source") == "hithink" and old.get("as_of"):
                return last
            run_date = last.get("date")
            try:
                hb = hithink.fetch_breadth()
                if hb["date"] != run_date:
                    raise ValueError(f"同花顺快照日期 {hb['date']} != last_run 日期 {run_date}")
            except Exception as exc:  # noqa: BLE001
                self._log("breadth", f"刷新官方广度失败（保留旧值）：{type(exc).__name__}: {exc}")
                return last
            new_br = {"up_count": int(hb["up_count"]), "limit_down_count": int(hb["limit_down_count"]),
                      "total": int(hb["total"]), "source": "hithink", "as_of": hb.get("as_of")}
            last.setdefault("data", {})["breadth"] = new_br
            history = last.get("index_history") or []
            try:
                if history:
                    idx = pd.DataFrame(history).rename(columns={"close": "market_close"})
                    idx["date"] = idx["date"].astype(str)
                    idx = idx.sort_values("date").reset_index(drop=True)
                    br = pd.DataFrame({"date": idx["date"].tolist(),
                                       "up_count": [new_br["up_count"]] * len(idx),
                                       "limit_down_count": [new_br["limit_down_count"]] * len(idx)})
                    sday = sc.evaluate_scenario(idx, br)
                    last["scenario"] = {"state": sday.state, "A": sday.A, "B": sday.B,
                                        "C": sday.C, "D": sday.D, "date": sday.date}
            except Exception as exc:  # noqa: BLE001
                self._log("breadth", f"刷新 Scenario 失败（仅更新广度）：{type(exc).__name__}: {exc}")
            self._write_last_run(last)
            self._log("breadth", f"已把 last_run 的广度刷新为同花顺官方全A：上涨 {new_br['up_count']}，跌停 {new_br['limit_down_count']}，有效 {new_br['total']}；Scenario={last.get('scenario', {}).get('state')}（未交易）")
            return last

    def promote_stage(self, stage_id: str) -> dict[str, Any]:
        """Evaluate the 60-day gate against SSE benchmark and explicitly promote."""
        with self._lock:
            e = self.registry.get(stage_id)
            acct = SimAccount.load(self.root, "validation", stage_id=stage_id)
            idx = md.fetch_tencent_klines(["sh000001"], days=400, workers=1, strict=True)
            idx["date"] = idx["date"].astype(str)
            bench = {str(r["date"]): float(r["close"]) for _, r in idx.iterrows()}
            result = evaluate_gate(acct, bench)
            if not result.passed:
                raise ValueError("未通过晋级门槛：" + "、".join(result.reasons))
            out = promote_stage(self.registry, stage_id, result, acct, note="UI 提交晋级")
            self._log("stage", f"晋级成功 {stage_id}（60日/模拟验证通过）")
            return self._entry_view(out)

    def research_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        d = self.root / "research"
        if not d.exists():
            return []
        out = []
        for p in sorted(d.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                continue
        return out

    def _history_root(self) -> Path:
        """Where local Stage4 research data (stock data / index / breadth) lives."""
        env = os.environ.get("BUBBLE_V01_HISTORY_ROOT")
        candidates = []
        if env:
            candidates.append(Path(env))
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            candidates.append(exe_dir)
            # Running the portable exe from inside the project's dist tree:
            # walk up to find the project root's local history data.
            candidates.extend(list(exe_dir.parents)[:5])
        else:
            candidates.append(Path(__file__).resolve().parents[2])
        candidates.append(Path.cwd())
        candidates.extend([Path.cwd(), *list(Path.cwd().parents)[:4]])
        for p in candidates:
            if (p / "stock data").is_dir() and (p / "data" / "cache" / "index" / "sh000001.csv").exists() and (p / "data" / "derived" / "breadth.csv").exists():
                return p
        raise ValueError(
            "本地历史回测需要 stock data/、data/cache/index/sh000001.csv、data/derived/breadth.csv；"
            "便携 exe 请把历史数据放在 exe 同目录（或设置 BUBBLE_V01_HISTORY_ROOT），目前未找到"
        )

    def run_local_backtest(
        self, stage_id: str, start: str, end: str, *, codes: list[str] | None = None,
        initial_cash: float | None = None,
    ) -> dict[str, Any]:
        """Single-stage historical backtest on local Stage4 data, with Scenario date filter."""
        with self._lock:
            from bubble.scenario import evaluate_scenario_frame
            from bubble.stage4.simulator import run_stock_simulation

            e = self.registry.get(stage_id)
            stage = s5.load_stage_file(self.root / e.file)
            hist_root = self._history_root()
            boards = uni.validate_boards(self.settings.get("boards", ["main"]))
            if codes is None:
                all_codes = sorted(p.stem for p in (hist_root / "stock data").glob("*.csv"))
                codes = [c for c in all_codes if uni.eligible(c, "", boards)]
            if not codes:
                raise ValueError("回测股票池为空")
            idx = pd.read_csv(hist_root / "data" / "cache" / "index" / "sh000001.csv")
            idx["date"] = pd.to_datetime(idx["date"]).dt.strftime("%Y-%m-%d")
            idx = idx[["date", "close"]].rename(columns={"close": "market_close"}).sort_values("date")
            br = pd.read_csv(hist_root / "data" / "derived" / "breadth.csv")
            br["date"] = pd.to_datetime(br["date"]).dt.strftime("%Y-%m-%d")
            sc_all = evaluate_scenario_frame(idx, br[["date", "up_count", "limit_down_count"]])
            state_by_date = dict(zip(sc_all["date"].astype(str), sc_all["state"].astype(str)))
            allowed = [d for d, st in state_by_date.items() if st in stage.scenarios]
            if not allowed:
                raise ValueError("所选阶段 scenarios 在本地历史中没有任何匹配日期")
            res = run_stock_simulation(
                stage.spec, start=start, end=end, initial_capital=float(initial_cash or self.initial_cash),
                codes=list(codes),
                data_dir=hist_root / "stock data",
                index_path=hist_root / "data" / "cache" / "index" / "sh000001.csv",
                breadth_path=hist_root / "data" / "derived" / "breadth.csv",
                allowed_dates=allowed,
            )
            s = res.summary
            m = s["metrics"]
            def clean_records(df: pd.DataFrame, limit: int | None = None) -> list[dict[str, Any]]:
                d = df.copy()
                if limit is not None:
                    d = d.tail(limit)
                d = d.astype(object).where(pd.notna(d), None)
                return [{str(k): (str(v) if not isinstance(v, (str, int, float, bool, type(None))) else v) for k, v in row.items()} for row in d.to_dict("records")]
            eq_records = clean_records(res.daily[["date", "equity", "cash", "market_value"]]) if "date" in res.daily.columns else []
            trade_records = clean_records(res.trades, 500) if not res.trades.empty else []
            out = {
                "kind": "local_history", "stage_id": stage_id,
                "ran_at": datetime.now().isoformat(timespec="seconds"),
                "start_date": s["start_date"], "end_date": s["end_date"],
                "trading_days": int(m.get("trading_days", 0)),
                "initial_cash": float(s["initial_capital"]),
                "final_equity": float(m.get("final_equity", 0.0)),
                "total_return": float(m.get("total_return", 0.0)),
                "annualized_return": m.get("annualized_return"),
                "max_drawdown": float(m.get("max_drawdown", 0.0)),
                "calmar": m.get("calmar"),
                "trades": int(s["counts"].get("buys", 0)),
                "closed_trades": int(s.get("trade_stats", {}).get("round_trips", 0)),
                "candidates": int(s["counts"].get("candidates_total", 0)),
                "win_rate": s.get("trade_stats", {}).get("win_rate"),
                "trade_stats": s.get("trade_stats", {}),
                "counts": s["counts"], "yearly": s.get("yearly", []),
                "equity_curve": eq_records,
                "trade_records": trade_records,
                "scenario_dates_allowed": len(allowed),
                "universe_size": len(codes),
                "note": "本地历史回测：单 stage；应用 stage.scenarios 的 Scenario 日期过滤；按用户股票池板块；Stage4 精确成交/成本/T+1；非前向验证证据，不改变验证状态；不含多 stage 权重合并",
            }
            out_dir = self.root / "research"
            out_dir.mkdir(exist_ok=True)
            p = out_dir / f"local-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{stage_id}.json"
            p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
            self._log("research", f"本地历史回测 {stage_id} {out['start_date']}~{out['end_date']}：收益 {out['total_return']:.2%}，回撤 {out['max_drawdown']:.2%}，{out['universe_size']} 只")
            return out

    def run_local_backtest_multi(
        self, stage_ids: list[str], start: str, end: str,
        weights: list[float] | None = None, *,
        initial_cash: float | None = None, codes: list[str] | None = None,
    ) -> dict[str, Any]:
        """Multi-stage parallel capital-sleeve historical backtest (research approximation).

        Each selected stage runs Stage4's single-stage engine on its own
        capital sleeve (weights default equal); equity curves are summed into
        one portfolio.  This is NOT the v0.1 simulation A rule: it does not
        merge candidates, de-duplicate stocks, assign owner or apply the
        v0.1 W-weight allocation.  It is a research view of several stages.
        """
        with self._lock:
            from bubble.scenario import evaluate_scenario_frame
            from bubble.stage4.simulator import run_stock_simulation

            ids = list(dict.fromkeys(str(x) for x in stage_ids))
            if not (2 <= len(ids) <= 6):
                raise ValueError("多 stage 回测请选择 2–6 个 stage")
            if weights is None:
                ws = [1.0] * len(ids)
            else:
                if len(weights) != len(ids):
                    raise ValueError("权重数量必须与所选 stage 数量一致")
                ws = [float(w) for w in weights]
                if any((not math.isfinite(w)) or w <= 0 for w in ws):
                    raise ValueError("权重必须为正数")
            total_w = sum(ws)
            ws = [w / total_w for w in ws]
            cash_total = float(initial_cash or self.initial_cash)
            hist_root = self._history_root()
            boards = uni.validate_boards(self.settings.get("boards", ["main"]))
            if codes is None:
                all_codes = sorted(p.stem for p in (hist_root / "stock data").glob("*.csv"))
                codes = [c for c in all_codes if uni.eligible(c, "", boards)]
            if not codes:
                raise ValueError("回测股票池为空")
            idx = pd.read_csv(hist_root / "data" / "cache" / "index" / "sh000001.csv")
            idx["date"] = pd.to_datetime(idx["date"]).dt.strftime("%Y-%m-%d")
            idx = idx[["date", "close"]].rename(columns={"close": "market_close"}).sort_values("date")
            br = pd.read_csv(hist_root / "data" / "derived" / "breadth.csv")
            br["date"] = pd.to_datetime(br["date"]).dt.strftime("%Y-%m-%d")
            sc_all = evaluate_scenario_frame(idx, br[["date", "up_count", "limit_down_count"]])
            state_by_date = dict(zip(sc_all["date"].astype(str), sc_all["state"].astype(str)))

            def clean_records(df: pd.DataFrame, limit: int | None = None) -> list[dict[str, Any]]:
                d = df.copy()
                if limit is not None:
                    d = d.tail(limit)
                d = d.astype(object).where(pd.notna(d), None)
                return [{str(k): (str(v) if not isinstance(v, (str, int, float, bool, type(None))) else v) for k, v in row.items()} for row in d.to_dict("records")]

            sleeve_results: list[dict[str, Any]] = []
            all_trades: list[dict[str, Any]] = []
            eq_frames: list[pd.DataFrame] = []
            breakdown: list[dict[str, Any]] = []
            total_candidates = total_buys = total_closed = total_wins = 0
            for sid, w in zip(ids, ws):
                e = self.registry.get(sid)
                stage = s5.load_stage_file(self.root / e.file)
                allowed = [d for d, st in state_by_date.items() if st in stage.scenarios]
                if not allowed:
                    raise ValueError(f"{sid}: 所选 scenarios 在本地历史中没有任何匹配日期")
                sleeve_cash = cash_total * w
                res = run_stock_simulation(
                    stage.spec, start=start, end=end, initial_capital=sleeve_cash,
                    codes=list(codes), data_dir=hist_root / "stock data",
                    index_path=hist_root / "data" / "cache" / "index" / "sh000001.csv",
                    breadth_path=hist_root / "data" / "derived" / "breadth.csv",
                    allowed_dates=allowed,
                )
                s = res.summary
                m = s["metrics"]
                ts = s.get("trade_stats", {})
                buys = int(s["counts"].get("buys", 0))
                closed = int(ts.get("round_trips", 0))
                total_buys += buys
                total_closed += closed
                total_wins += int(ts.get("wins", 0))
                total_candidates += int(s["counts"].get("candidates_total", 0))
                breakdown.append({
                    "stage_id": sid, "weight": round(w, 6), "initial_cash": round(sleeve_cash, 2),
                    "final_equity": round(float(m.get("final_equity", 0.0)), 2),
                    "total_return": float(m.get("total_return", 0.0)),
                    "max_drawdown": float(m.get("max_drawdown", 0.0)),
                    "calmar": m.get("calmar"), "candidates": int(s["counts"].get("candidates_total", 0)),
                    "buys": buys, "closed_trades": closed, "win_rate": ts.get("win_rate"),
                    "profit_factor": ts.get("profit_factor"), "scenario_dates_allowed": len(allowed),
                })
                eq = res.daily[["date", "equity", "cash", "market_value"]].copy()
                eq["date"] = pd.to_datetime(eq["date"]).dt.strftime("%Y-%m-%d")
                eq = eq.set_index("date")
                eq_frames.append(eq)
                tr = clean_records(res.trades, 400)
                for row in tr:
                    row["stage_id"] = sid
                all_trades.extend(tr)
                sleeve_results.append({"stage_id": sid, "summary": s, "allowed": len(allowed)})

            combined = pd.concat(eq_frames, axis=1, keys=[f"s{i}" for i in range(len(eq_frames))])
            combined = combined.sort_index()
            combined["equity"] = sum(combined[(f"s{i}", "equity")].fillna(0) for i in range(len(eq_frames)))
            combined["cash"] = sum(combined[(f"s{i}", "cash")].fillna(0) for i in range(len(eq_frames)))
            combined["market_value"] = sum(combined[(f"s{i}", "market_value")].fillna(0) for i in range(len(eq_frames)))
            eq_df = combined[["equity", "cash", "market_value"]].reset_index()
            vals = eq_df["equity"].astype(float).tolist()
            final_eq = float(vals[-1]) if vals else cash_total
            total_ret = final_eq / cash_total - 1.0 if cash_total else 0.0
            n = max(1, len(vals))
            ann = (1 + total_ret) ** (252.0 / n) - 1 if (1 + total_ret) > 0 else -1.0
            peak = vals[0] if vals else cash_total
            mdd = 0.0
            for v in vals:
                peak = max(peak, v)
                if peak > 0:
                    mdd = max(mdd, (peak - v) / peak)
            calmar = (ann / mdd) if mdd > 1e-12 else None
            year_rows = []
            if vals:
                years = sorted({str(d)[:4] for d in eq_df["date"]})
                for y in years:
                    sub = eq_df[eq_df["date"].astype(str).str.startswith(y)]
                    if sub.empty:
                        continue
                    sv = sub["equity"].astype(float).tolist()
                    sy_start = float(sv[0])
                    sy_end = float(sv[-1])
                    sp = sy_start
                    smdd = 0.0
                    for v in sv:
                        sp = max(sp, v)
                        smdd = max(smdd, (sp - v) / sp if sp > 0 else 0)
                    year_rows.append({"year": int(y), "start_date": str(sub["date"].iloc[0]), "end_date": str(sub["date"].iloc[-1]),
                                      "start_equity": sy_start, "end_equity": sy_end,
                                      "return": (sy_end / sy_start - 1.0) if sy_start else 0.0,
                                      "max_drawdown": smdd, "trading_days": len(sv)})
            out = {
                "kind": "local_history_multi", "stage_ids": ids, "weight_mode": "custom" if weights is not None else "equal",
                "ran_at": datetime.now().isoformat(timespec="seconds"),
                "start_date": str(eq_df["date"].iloc[0]) if vals else start,
                "end_date": str(eq_df["date"].iloc[-1]) if vals else end,
                "trading_days": n, "initial_cash": cash_total, "final_equity": final_eq,
                "total_return": total_ret, "annualized_return": ann, "max_drawdown": mdd,
                "calmar": calmar, "trades": total_buys, "closed_trades": total_closed,
                "candidates": total_candidates, "win_rate": (total_wins / total_closed) if total_closed else None,
                "equity_curve": clean_records(eq_df), "trade_records": all_trades[-800:],
                "yearly": year_rows, "stage_breakdown": breakdown,
                "universe_size": len(codes),
                "note": "多 stage 并行分仓（研究近似）：资金按权重分给每个 stage 独立运行，合并权益；每个 stage 仍按自身 scenarios 过滤；不是 v0.1 模拟账户 A 规则（不做合并去重、owner、W 权重分配），不能替代模拟/前向验证；不改变验证状态。",
            }
            out_dir = self.root / "research"
            out_dir.mkdir(exist_ok=True)
            p = out_dir / f"multi-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{'+'.join(ids)}.json"
            p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
            self._log("research", f"多 stage 并行分仓回测 {','.join(ids)} {out['start_date']}~{out['end_date']}：收益 {out['total_return']:.2%}，回撤 {out['max_drawdown']:.2%}")
            return out

    def chart_data(self, symbol: str = "sh000001", days: int = 60) -> dict[str, Any]:
        """EOD-only chart data for index/ETF (never active stocks or 余额宝)."""
        allowed = {
            "sh000001": "上证指数", "sh000300": "沪深300",
            "sh510300": "沪深300ETF", "sh510880": "红利ETF",
            "sh511010": "国债ETF", "sh518880": "黄金ETF",
        }
        symbol = str(symbol).strip().lower()
        if symbol not in allowed:
            raise ValueError("行情图表只提供指数/ETF；不提供 5% 主动股票或余额宝")
        raw = md.fetch_tencent_klines([symbol], days=max(5, min(120, int(days))), workers=1, strict=True)
        h = raw[symbol]
        if len(h) and str(h["date"].iloc[-1]) == datetime.now().strftime("%Y-%m-%d") and datetime.now().hour * 60 + datetime.now().minute < 15 * 60:
            raise md.DataError("尚未收盘（15:00 前），不把盘中 K 线当作 EOD 图表")
        return {
            "symbol": symbol, "name": allowed[symbol],
            "source": "tencent", "note": "EOD 日线（拉取时最新）；非实时",
            "bars": [
                {"date": str(r["date"]), "open": float(r["open"]), "high": float(r["high"]),
                 "low": float(r["low"]), "close": float(r["close"]), "volume": float(r["volume"])}
                for _, r in h.iterrows()
            ],
        }

    def run_research(self, stage_id: str, days: int = 20) -> dict[str, Any]:
        """Single-stage research replay on recent online K-lines; never changes validation."""
        with self._lock:
            e = self.registry.get(stage_id)
            stage = s5.load_stage_file(self.root / e.file)
            self._log("research", f"开始研究回测 {stage_id}（最近 {days} 日，在线 K 线近似广度）")
            codes = self._universe_codes()
            snap = md.fetch_market_snapshot(codes, strict=False)
            valid_codes = [
                c for c in codes if c in snap.quotes
                and snap.quotes[c].volume > 0 and snap.quotes[c].high > 0 and snap.quotes[c].low > 0
            ]
            raw = md.fetch_tencent_klines(valid_codes, days=80, workers=24, strict=False)
            idx_raw = md.fetch_tencent_klines(["sh000001"], days=80, workers=1, strict=True)
            idx = idx_raw["sh000001"]
            idx["date"] = idx["date"].astype(str)
            idx = idx.sort_values("date").reset_index(drop=True)
            run_date = str(idx["date"].iloc[-1])
            now = datetime.now()
            if run_date == now.strftime("%Y-%m-%d") and now.hour * 60 + now.minute < 15 * 60:
                raise md.DataError("尚未收盘（15:00 前）不能运行研究回测（避免把盘中 K 线当收盘）")
            histories = {c: h for c, h in raw.items() if not h.empty and str(h["date"].iloc[-1]) == run_date}
            coverage = len([c for c in valid_codes if c in histories]) / max(1, len(valid_codes))
            if coverage < 0.95:
                raise md.DataError(f"研究 K 线覆盖不足：{coverage:.1%}（按当日有效交易 {len(valid_codes)} 只计），当天不做研究回测")
            pool = uni.validate_boards(self.settings.get("boards", ["main"]))
            res = run_research_replay(stage, stage_id=stage_id, histories=histories,
                                      all_histories=histories, pool=pool, index_history=idx,
                                      days=int(days), initial_cash=self.initial_cash)
            res["ran_at"] = datetime.now().isoformat(timespec="seconds")
            res["coverage"] = round(coverage, 4)
            out_dir = self.root / "research"
            out_dir.mkdir(exist_ok=True)
            p = out_dir / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{stage_id}.json"
            p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            self._log("research", f"完成 {stage_id}：{res['start_date']}~{res['end_date']}，收益 {res['total_return']:.2%}，回撤 {res['max_drawdown']:.2%}")
            return res

    # ---------------- manual real-account data (人工录入，不接券商)
    def _manual_real_path(self) -> Path:
        return self.root / "manual_real.json"

    def manual_real_get(self) -> dict[str, Any]:
        p = self._manual_real_path()
        if not p.exists():
            return live_manual.manual_real_default()
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return live_manual.manual_real_default()

    def manual_real_summary(self) -> dict[str, Any]:
        return live_manual.manual_real_summarize(self.manual_real_get())

    def manual_real_save(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            errors = live_manual.manual_real_validate(data)
            if errors:
                raise ValueError("；".join(errors))
            clean = live_manual.manual_real_with_timestamp(data)
            self._manual_real_path().write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
            self._log("manual", f"保存人工实盘数据（{len(clean.get('holdings', []))} 条持仓；{clean.get('saved_at')}）")
            return live_manual.manual_real_summarize(clean)

    def manual_real_clear(self) -> dict[str, Any]:
        with self._lock:
            try:
                self._manual_real_path().unlink(missing_ok=True)
            except OSError:
                pass
            self._log("manual", "清空人工实盘数据")
            return live_manual.manual_real_default()

    # ---------------- 邢不行尾盘战法运行器
    def xingbuxing_state(self) -> dict[str, Any]:
        project = xingbuxing.find_xingbuxing_project(self.settings)
        running = [rid for rid, st in self._xing_runs.items() if st.get("running")]
        return {
            "project": str(project) if project else "",
            "python": self._research_python(),
            "project_exists": bool(project and project.is_dir()),
            "main_exists": bool(project and (project / "main.py").exists()),
            "data_exists": bool(project and (project / "尾盘数据分析.csv").exists()),
            "running": running,
        }

    def xingbuxing_start(self, config: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._xing_lock:
            if any(st.get("running") for st in self._xing_runs.values()):
                raise ValueError("已有邢不行回测在运行，请等待结束或查看进度")
            cfg = config or {}
            project_raw = cfg.get("project") or self.settings.get("research_project")
            project = Path(str(project_raw)) if project_raw else xingbuxing.find_xingbuxing_project(self.settings)
            if not project or not project.is_dir() or not (project / "main.py").exists():
                raise ValueError("找不到邢不行项目（需包含 main.py 与 股票历史日线数据/）")
            python = cfg.get("python") or self._research_python()
            if not python or not Path(str(python)).is_file():
                raise ValueError("未找到可用 Python（例如 Anaconda 的 python.exe）")
            run_id = datetime.now().strftime("%Y%m%d%H%M%S")
            state: dict[str, Any] = {
                "run_id": run_id, "project": str(project), "python": str(python),
                "running": True, "started_at": datetime.now().isoformat(timespec="seconds"),
                "finished_at": None, "returncode": None, "lines": [],
            }
            self._xing_runs[run_id] = state
            self._log("xing", f"开始运行邢不行 main.py（{project}）run={run_id}")
            threading.Thread(target=self._xing_run_worker, args=(run_id, project, python), daemon=True).start()
            return {"run_id": run_id}

    def _xing_run_worker(self, run_id: str, project: Path, python: str) -> None:
        state = self._xing_runs.get(run_id)
        if state is None:
            return
        try:
            proc = subprocess.Popen(
                [python, "main.py"], cwd=str(project),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
            for line in proc.stdout:
                state["lines"].append(line.rstrip("\n"))
                if len(state["lines"]) > 5000:
                    del state["lines"][:1000]
            proc.wait()
            state["returncode"] = proc.returncode
        except Exception as exc:  # noqa: BLE001
            state["lines"].append(f"[Bubble] 启动失败：{type(exc).__name__}: {exc}")
            state["returncode"] = -1
        finally:
            state["running"] = False
            state["finished_at"] = datetime.now().isoformat(timespec="seconds")
            self._log("xing", f"邢不行 main.py 结束 run={run_id} exit={state.get('returncode')}，输出 {len(state['lines'])} 行")

    def xingbuxing_status(self, run_id: str) -> dict[str, Any]:
        state = self._xing_runs.get(run_id)
        if state is None:
            raise ValueError(f"未知运行 id：{run_id}")
        return {
            "run_id": run_id, "project": state["project"], "python": state["python"],
            "running": state["running"], "started_at": state["started_at"],
            "finished_at": state["finished_at"], "returncode": state["returncode"],
            "lines": list(state["lines"]),
        }

    def xingbuxing_data(self, limit: int = 200) -> dict[str, Any]:
        project = xingbuxing.find_xingbuxing_project(self.settings)
        if not project:
            raise ValueError("找不到邢不行项目")
        return xingbuxing.read_signal_csv(project, int(limit))

    def xingbuxing_curve(self, rule: str, initial_cash: float | None = None) -> dict[str, Any]:
        project = xingbuxing.find_xingbuxing_project(self.settings)
        if not project:
            raise ValueError("找不到邢不行项目")
        data = xingbuxing.read_signal_csv(project, limit=100000)
        cash = float(initial_cash or self.initial_cash)
        return xingbuxing.compute_signal_curve(data["rows"], rule, initial_cash=cash)

    # ---------------- UI state
    # ---------------- Spyder-like research IDE
    def _research_project(self) -> Path:
        """Configured research project directory (e.g. the 邢不行 Spyder project)."""
        raw = self.settings.get("research_project") or os.environ.get("BUBBLE_V01_RESEARCH_PROJECT")
        if raw:
            p = Path(str(raw)).expanduser()
            if p.is_dir():
                return p.resolve()
        candidates = [
            Path(r"C:\Users\July Workshop\Desktop\Target\AAA Investor\量化系统开发\邢不行\量化小讲堂136：邢不行——尾盘战法测试数据代码\邢不行尾盘战法测试数据代码"),
            Path(r"C:\Users\July Workshop\Desktop\Target\AAA Investor\邢不行量化\量化小讲堂136：邢不行——尾盘战法测试数据代码\邢不行尾盘战法测试数据代码"),
            Path.cwd(),
        ]
        for c in candidates:
            if c.is_dir():
                return c.resolve()
        raise ValueError("未配置研究项目目录；请在 IDE 顶部填写项目文件夹路径")

    def _research_python(self) -> str | None:
        raw = self.settings.get("research_python") or os.environ.get("BUBBLE_V01_RESEARCH_PYTHON")
        if raw and Path(str(raw)).is_file():
            return str(Path(str(raw)))
        candidates = [
            Path(r"C:\ProgramData\anaconda3\python.exe"),
            Path(r"C:\Users\July Workshop\anaconda3\python.exe"),
            Path(r"C:\Users\July Workshop\miniconda3\python.exe"),
        ]
        if not getattr(sys, "frozen", False):
            candidates.append(Path(sys.executable))
        for c in candidates:
            if c.is_file():
                return str(c)
        return None

    def _research_safe(self, rel: str, *, want_dir: bool = False) -> Path:
        project = self._research_project()
        target = (project / str(rel or "")).resolve()
        if target != project and project not in target.parents:
            raise ValueError("路径越界：只能访问当前研究项目目录内的文件")
        if want_dir and not target.is_dir():
            raise ValueError(f"目录不存在：{rel}")
        return target

    def _research_list_dir(self, rel_dir: str = "") -> dict[str, Any]:
        project = self._research_project()
        target = self._research_safe(rel_dir, want_dir=True)
        entries: list[dict[str, Any]] = []
        dirs: list[Path] = []
        files: list[Path] = []
        try:
            for p in target.iterdir():
                if p.name.startswith(".") or p.name == "__pycache__":
                    continue
                if p.is_dir():
                    dirs.append(p)
                elif p.suffix.lower() in (".py", ".txt", ".md", ".json", ".csv", ".ipynb"):
                    files.append(p)
        except PermissionError as exc:
            raise ValueError(f"无法读取目录：{exc}") from exc
        for p in sorted(dirs, key=lambda x: x.name.lower())[:120]:
            try:
                cnt = sum(1 for _ in p.iterdir())
            except OSError:
                cnt = -1
            entries.append({"name": p.name, "rel": str(p.relative_to(project)).replace("\\", "/"), "kind": "dir", "count": cnt})
        for p in sorted(files, key=lambda x: x.name.lower())[:300]:
            entries.append({"name": p.name, "rel": str(p.relative_to(project)).replace("\\", "/"), "kind": "file",
                            "size": p.stat().st_size, "editable": p.suffix.lower() == ".py"})
        rel_norm = "" if target == project else str(target.relative_to(project)).replace("\\", "/")
        parent = None
        if target != project:
            parent = str(target.parent.relative_to(project)).replace("\\", "/")
            if parent == ".":
                parent = ""
        return {"project": str(project), "dir": rel_norm, "parent": parent, "entries": entries,
                "truncated": len(entries) >= 300, "note": "" if len(entries) < 300 else "文件较多，仅显示前 300 项"}

    def research_ide_state(self) -> dict[str, Any]:
        prog = None
        try:
            prog = self._research_list_dir("")
        except Exception as exc:  # noqa: BLE001
            prog = {"project": str(self.settings.get("research_project", "")), "entries": [], "error": str(exc)}
        return {"project": prog.get("project"), "python": self._research_python(),
                "python_default": self._research_python(), "listing": prog,
                "note": "Spyder 风格研究工作台：外部 Python 直接运行项目里的 .py；不改变 stage 验证状态，不是前向验证证据。"}

    def set_research_project(self, path: str) -> dict[str, Any]:
        p = Path(str(path)).expanduser()
        if not p.is_dir():
            raise ValueError(f"项目目录不存在：{path}")
        self.settings["research_project"] = str(p.resolve())
        self._save_settings()
        self._log("ide", f"研究项目改为：{p.resolve()}")
        return self.research_ide_state()

    def set_research_python(self, path: str) -> dict[str, Any]:
        p = Path(str(path)).expanduser()
        if not p.is_file():
            raise ValueError(f"Python 不存在：{path}")
        self.settings["research_python"] = str(p.resolve())
        self._save_settings()
        self._log("ide", f"研究 Python 改为：{p.resolve()}")
        return self.research_ide_state()

    def research_list(self, rel_dir: str = "") -> dict[str, Any]:
        return self._research_list_dir(rel_dir)

    def research_read(self, rel_file: str) -> dict[str, Any]:
        target = self._research_safe(rel_file)
        if not target.is_file():
            raise ValueError(f"文件不存在：{rel_file}")
        size = target.stat().st_size
        if size > 500_000:
            raise ValueError(f"文件太大（{size/1024:.0f} KB）；CSV/数据请在代码里用 pandas 读取")
        data = target.read_bytes()
        text = None
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            text = data.decode("utf-8", errors="replace")
        rel = str(target.relative_to(self._research_project())).replace("\\", "/")
        if target.suffix.lower() == ".csv":
            text = "\n".join(text.splitlines()[:250])
        return {"rel": rel, "name": target.name, "text": text, "editable": target.suffix.lower() == ".py",
                "note": "CSV 只显示前 250 行预览" if target.suffix.lower() == ".csv" else ""}

    def research_save(self, rel_file: str, text: str) -> dict[str, Any]:
        target = self._research_safe(rel_file)
        if target.suffix.lower() != ".py":
            raise ValueError("只能保存 .py 脚本；CSV/数据文件请在代码中生成")
        if len(text) > 2_000_000:
            raise ValueError("脚本太大（>2MB）")
        target.write_text(str(text), encoding="utf-8")
        self._log("ide", f"保存脚本：{rel_file}（{len(text)} 字符）")
        return {"ok": True, "rel": rel_file, "bytes": len(text.encode("utf-8"))}

    def research_run(self, rel_file: str) -> dict[str, Any]:
        """Run a project .py with the configured external Python (e.g. Anaconda)."""
        target = self._research_safe(rel_file)
        if not target.is_file() or target.suffix.lower() != ".py":
            raise ValueError("只能运行项目内的 .py 脚本")
        python = self._research_python()
        if not python:
            raise ValueError("未找到可用 Python（例如 Anaconda 的 python.exe）；请在 IDE 顶部填写 Python 路径")
        project = self._research_project()
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["MPLBACKEND"] = "Agg"
        self._log("ide", f"运行脚本：{rel_file}（Python={python}，cwd={project}）")
        started = datetime.now()
        try:
            proc = subprocess.run(
                [python, str(target)], cwd=str(project), env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            out = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
            code = proc.returncode
        except subprocess.TimeoutExpired as exc:
            out = ((exc.stdout or "") if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace"))
            out += "\n\n[超时] 运行超过 900 秒，已终止。"
            code = -9
        elapsed = (datetime.now() - started).total_seconds()
        shown = out[-30000:] if len(out) > 30000 else out
        self._log("ide", f"脚本完成：{rel_file} exit={code} 用时 {elapsed:.1f}s 输出 {len(out)} 字符")
        return {"ok": code == 0, "exit_code": code, "elapsed": round(elapsed, 1), "output": shown,
                "output_truncated": len(out) > 30000, "rel": rel_file, "python": python,
                "note": "用外部 Python 直接运行脚本；输出为 stdout/stderr；不改 stage 验证状态。"}

    def state(self) -> dict[str, Any]:
        last = self._read_last_run()
        try:
            main = self.account("main")
        except Exception:
            main = None
        return {
            "app": {"name": "Bubble", "version": "v0.1 测试版", "mode": "simulation-only"},
            "root": str(self.root),
            "scenario": last.get("scenario") if last else None,
            "last_run": last,
            "stages": self.stages(),
            "accounts": self.accounts(),
            "main": main,
            "settings": dict(self.settings),
            "risk": {
                "status": "exploratory_candidate_applied_to_simulation",
                "candidate": (last or {}).get("risk", {}).get("candidate", "v01_crash_guard_4_5pct_ma40"),
                "state": (last or {}).get("risk", {}).get("state"),
                "enabled": True,
                "note": "探索性/事后门槛候选 3，仅用于模拟；不是预注册验证通过、不是真实资金风控；当前无真实订单",
            },
            "live": LIVE_PLACEHOLDER,
            "logs": self.logs(80),
        }

    def shutdown(self) -> dict[str, Any]:
        """Ask the desktop process to exit after responding to this request."""
        self._shutdown_event.set()
        # Safety net: hard-exit shortly after the response is sent, so lingering
        # HTTP/thread state can never keep the background Bubble process alive.
        threading.Timer(0.5, lambda: os._exit(0)).start()
        return {"ok": True}

    def bootstrap(self) -> dict[str, Any]:
        return self.state()

    def recent(self) -> dict[str, Any]:
        return self.state()


def auto_run_if_due(service: Stage5Service) -> None:
    """Called by the desktop scheduler thread: auto run once per trading day at/after 15:00."""
    now = datetime.now()
    if now.weekday() >= 5:
        return
    if now.strftime("%H:%M") < str(service.settings.get("auto_time", "15:00")):
        return
    last = service._read_last_run()
    if last and last.get("date") == now.strftime("%Y-%m-%d"):
        return
    today = now.strftime("%Y-%m-%d")
    if getattr(service, "_auto_attempted", None) == today:
        return
    service._auto_attempted = today
    try:
        service.run_simulation()
    except Exception as exc:  # noqa: BLE001
        service._log("error", f"15:00 自动模拟失败：{exc}")
        msg = str(exc)
        # Holiday/no new session: stop trying today.  Transient not-closed or
        # incomplete-data errors may retry until 16:30.
        if "没有新的收盘行情" not in msg and now.hour * 60 + now.minute <= 16 * 60 + 30:
            service._auto_attempted = None
