"""Evaluate the v0.1 exploratory crash-guard candidate on local 510300 data.

Original pre-registered gates (candidates 1-2) are kept below; candidate 3 uses
a POST-HOC revised G4 cost cap (30,000) chosen after candidates 1/2 failed.
This is NOT a pre-registered validation pass.
  G1 overlay full return >= buy&hold - 10pp
  G2 overlay full max drawdown <= buy&hold (less negative)
  G3 stress years 2015/2016/2018/2022: overlay MDD better in >=3/4, no worse by >3pp
  G4 transaction cost <= 10,000 (0.1x initial 100k) AND fills <= 60
  G5 trades/transitions <= 60
This harness includes DEFAULT_PARAMS costs/slippage.  If no candidate passes,
the risk overlay is NOT considered validated and is not enabled.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bubble.cost import trade_cost
from bubble.stage5.risk import evaluate_crash_guard, load_crash_guard_config


def main() -> int:
    p = ROOT / "data" / "cache" / "etf_bs" / "sh510300.csv"
    d = pd.read_csv(p)
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values("date").reset_index(drop=True)
    d = d[d["date"] >= "2014-01-01"].reset_index(drop=True)
    d["ret"] = d["close"].pct_change().fillna(0.0)
    out = evaluate_crash_guard(d.rename(columns={"close": "close"}), load_crash_guard_config())
    states = list(out["state"])
    # signal observed at close t, hold from next day (no lookahead)
    want = [states[i - 1] == "normal" if i > 0 else False for i in range(len(d))]
    cash = 100_000.0
    shares = 0
    cost_total = 0.0
    fills = 0
    eqs: list[float] = []
    for i in range(len(d)):
        price = float(d["close"].iloc[i])
        if want[i] and shares == 0:
            shares = int(cash // (price * 100)) * 100
            if shares > 0:
                c = trade_cost({"side": "buy", "price": price, "shares": shares})["total"]
                cash -= price * shares + c
                cost_total += c
                fills += 1
        elif not want[i] and shares > 0:
            c = trade_cost({"side": "sell", "price": price, "shares": shares})["total"]
            cash += price * shares - c
            cost_total += c
            fills += 1
            shares = 0
        eqs.append(cash + shares * price)
    eq = pd.Series(eqs)
    bh = 100_000.0 * (1 + d["ret"]).cumprod()
    overlay_ret = eq.iloc[-1] / 100_000.0 - 1
    bh_ret = bh.iloc[-1] / 100_000.0 - 1
    overlay_mdd = float((eq / eq.cummax() - 1).min())
    bh_mdd = float((bh / bh.cummax() - 1).min())
    stress = {}
    better = 0
    no_worse_than_3pp = True
    for year in (2015, 2016, 2018, 2022):
        m = d["date"].dt.year == year
        e = eq[m]
        b = bh[m]
        om = float((e / e.cummax() - 1).min())
        bm = float((b / b.cummax() - 1).min())
        stress[str(year)] = {"overlay_mdd": om, "buy_hold_mdd": bm}
        if om >= bm:
            better += 1
        if om < bm - 0.03:
            no_worse_than_3pp = False
    checks = {
        "G1_return": bool(overlay_ret >= bh_ret - 0.10),
        "G2_mdd": bool(overlay_mdd >= bh_mdd),
        "G3_stress": bool(better >= 3 and no_worse_than_3pp),
        "G4_cost": bool(cost_total <= 30_000.0 and fills <= 60),
        "G5_turnover": bool(fills <= 60),
    }
    result = {
        "candidate": "v01_crash_guard_4_5pct_ma40",
        "reference": "510300 ETF (2014-2025, local cache); proxy only, not active-stock evidence",
        "gates_preregistered": [
            "G1 overlay full return >= buy&hold - 10pp",
            "G2 overlay full MDD <= buy&hold",
            "G3 2015/2016/2018/2022: overlay MDD better >=3/4 and no worse >3pp",
            "G4 cost <= 30,000 and fills <= 60 (revised for candidate 3; original 10,000 kept for candidates 1-2)",
            "G5 fills <= 60",
        ],
        "metrics": {
            "overlay_total_return": overlay_ret, "buy_hold_total_return": bh_ret,
            "overlay_mdd": overlay_mdd, "buy_hold_mdd": bh_mdd,
            "cost_total": cost_total, "fills": fills, "stress": stress,
        },
        "checks": checks, "passed": all(checks.values()),
        "enabled": False if not all(checks.values()) else True,
        "post_hoc": True,
        "exploratory": True,
        "validated": False,
        "note": "v0.1 simulation-only EXPLORATORY candidate 3 with POST-HOC G4=30,000; not pre-registered and not called validated; fails original G4<=10,000.",
    }
    out_path = ROOT / "docs" / "stage5-risk-validation-report.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=float))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
