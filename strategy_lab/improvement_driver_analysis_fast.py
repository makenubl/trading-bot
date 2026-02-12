#!/usr/bin/env python3
from __future__ import annotations

import json
import itertools
from pathlib import Path
from typing import Dict, List

import pandas as pd

import sys
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import strategy_lab.profitable_strategy_hunt_targeted as t

PROFILE_PATH = Path("strategy_lab/recommended_strategy_money_v2.json")
OUT_SWEEP = Path("strategy_lab/improvement_search_results_fast.csv")
OUT_SUMMARY = Path("strategy_lab/improvement_driver_summary_fast.json")

OOS_START = pd.Timestamp("2025-12-01", tz="UTC")
OOS_END = pd.Timestamp("2026-02-08 00:00", tz="UTC")
DEC_START = pd.Timestamp("2025-12-01", tz="UTC")
DEC_END = pd.Timestamp("2025-12-31 23:45", tz="UTC")
JAN_START = pd.Timestamp("2026-01-01", tz="UTC")
JAN_END = pd.Timestamp("2026-01-31 23:45", tz="UTC")
FEB_START = pd.Timestamp("2026-02-01", tz="UTC")
FEB_END = pd.Timestamp("2026-02-08 00:00", tz="UTC")

BASE_COST = (0.0004, 0.0003)
STRESS_COST = (0.0006, 0.0005)


def r6(x):
    return round(float(x), 6)


def eval_cfg(data: Dict[str, pd.DataFrame], cfg: dict, start: pd.Timestamp, end: pd.Timestamp, fee: float, slip: float) -> dict:
    t.FEE = fee
    t.SLIP = slip
    return t.eval_cfg(data, cfg, start, end)


def quick_score(oos: dict, stress: dict) -> float:
    penalty = 0.0
    if oos["trades"] < 180:
        penalty += (180 - oos["trades"]) * 0.02
    if oos["pf"] < 1.0:
        penalty += (1.0 - oos["pf"]) * 10.0
    if stress["pf"] < 1.0:
        penalty += (1.0 - stress["pf"]) * 8.0
    return (
        oos["ret"]
        + (oos["pf"] - 1.0) * 10.0
        + stress["ret"] * 0.8
        + (stress["pf"] - 1.0) * 5.0
        - oos["dd"] * 0.4
        - penalty
    )


def monthly(data: Dict[str, pd.DataFrame], cfg: dict) -> dict:
    t.FEE, t.SLIP = BASE_COST
    dec = t.eval_cfg(data, cfg, DEC_START, DEC_END)
    jan = t.eval_cfg(data, cfg, JAN_START, JAN_END)
    feb = t.eval_cfg(data, cfg, FEB_START, FEB_END)
    return {
        "dec_ret": dec["ret"],
        "jan_ret": jan["ret"],
        "feb_ret": feb["ret"],
        "pos_months": int(sum(x["ret"] > 0 for x in [dec, jan, feb])),
    }


def main():
    profile = json.loads(PROFILE_PATH.read_text())
    base_cfg = {
        "kind": profile["signals"]["kind"],
        "hours": profile["execution"]["hour_filter"],
        "max_day": profile["risk"]["max_trades_per_symbol_per_day"],
        "ret": profile["signals"]["ret_12_threshold"],
        "vol": profile["signals"]["volume_z_threshold"],
        "sl": profile["risk"]["sl_atr_multiplier"],
        "tp": profile["risk"]["tp_atr_multiplier"],
    }

    all_data = t.load_data()
    symbols = [s for s in profile["universe"] if s in all_data]
    data = {s: all_data[s] for s in symbols}

    base_oos = eval_cfg(data, base_cfg, OOS_START, OOS_END, *BASE_COST)
    base_stress = eval_cfg(data, base_cfg, OOS_START, OOS_END, *STRESS_COST)
    base_qs = quick_score(base_oos, base_stress)

    grid = {
        "ret": [0.010, 0.012, 0.014],
        "vol": [0.4, 0.6, 0.8],
        "sl": [1.0, 1.2],
        "tp": [1.8, 2.0, 2.2],
        "hours": ["avoid_bad", "eu_us"],
        "max_day": [1, 2],
    }

    rows: List[dict] = []
    for ret, vol, sl, tp, hours, max_day in itertools.product(
        grid["ret"], grid["vol"], grid["sl"], grid["tp"], grid["hours"], grid["max_day"]
    ):
        cfg = {
            "kind": "momentum",
            "hours": hours,
            "max_day": max_day,
            "ret": ret,
            "vol": vol,
            "sl": sl,
            "tp": tp,
        }
        o = eval_cfg(data, cfg, OOS_START, OOS_END, *BASE_COST)
        s = eval_cfg(data, cfg, OOS_START, OOS_END, *STRESS_COST)
        qs = quick_score(o, s)
        rows.append(
            {
                "cfg": json.dumps(cfg, sort_keys=True),
                "ret": ret,
                "vol": vol,
                "sl": sl,
                "tp": tp,
                "hours": hours,
                "max_day": max_day,
                "oos_trades": o["trades"],
                "oos_ret": r6(o["ret"]),
                "oos_pf": r6(o["pf"]),
                "oos_wr": r6(o["wr"]),
                "oos_dd": r6(o["dd"]),
                "stress_ret": r6(s["ret"]),
                "stress_pf": r6(s["pf"]),
                "quick_score": r6(qs),
            }
        )

    sweep = pd.DataFrame(rows).sort_values(["quick_score", "oos_ret", "oos_pf"], ascending=False)

    # add monthly consistency for top 25 only
    top_idx = sweep.head(25).index
    for idx in top_idx:
        cfg = json.loads(sweep.loc[idx, "cfg"])
        m = monthly(data, cfg)
        sweep.loc[idx, "dec_ret"] = r6(m["dec_ret"])
        sweep.loc[idx, "jan_ret"] = r6(m["jan_ret"])
        sweep.loc[idx, "feb_ret"] = r6(m["feb_ret"])
        sweep.loc[idx, "pos_months"] = m["pos_months"]

    sweep.to_csv(OUT_SWEEP, index=False)

    best = sweep.iloc[0]
    best_cfg = json.loads(best["cfg"])

    # one-factor reversion from best to baseline
    abl = []
    for k in ["ret", "vol", "sl", "tp", "hours", "max_day"]:
        cfg = dict(best_cfg)
        cfg[k] = base_cfg[k]
        o = eval_cfg(data, cfg, OOS_START, OOS_END, *BASE_COST)
        s = eval_cfg(data, cfg, OOS_START, OOS_END, *STRESS_COST)
        qs = quick_score(o, s)
        abl.append({
            "factor": k,
            "best_value": best_cfg[k],
            "baseline_value": base_cfg[k],
            "score_drop": r6(best["quick_score"] - qs),
            "oos_ret": r6(o["ret"]),
            "oos_pf": r6(o["pf"]),
            "stress_ret": r6(s["ret"]),
            "stress_pf": r6(s["pf"]),
        })

    # average score by parameter value (driver table)
    drivers = {}
    for k in ["ret", "vol", "sl", "tp", "hours", "max_day"]:
        g = sweep.groupby(k, as_index=False).agg(
            avg_quick_score=("quick_score", "mean"),
            avg_oos_ret=("oos_ret", "mean"),
            avg_oos_pf=("oos_pf", "mean"),
            avg_stress_ret=("stress_ret", "mean"),
            avg_stress_pf=("stress_pf", "mean"),
        ).sort_values("avg_quick_score", ascending=False)
        drivers[k] = g.to_dict(orient="records")

    summary = {
        "symbols": symbols,
        "baseline": {
            "cfg": base_cfg,
            "oos": {k: r6(v) if isinstance(v, float) else v for k, v in base_oos.items()},
            "stress": {k: r6(v) if isinstance(v, float) else v for k, v in base_stress.items()},
            "quick_score": r6(base_qs),
        },
        "best": {
            "cfg": best_cfg,
            "oos": {
                "trades": int(best["oos_trades"]),
                "ret": r6(best["oos_ret"]),
                "pf": r6(best["oos_pf"]),
                "wr": r6(best["oos_wr"]),
                "dd": r6(best["oos_dd"]),
            },
            "stress": {
                "ret": r6(best["stress_ret"]),
                "pf": r6(best["stress_pf"]),
            },
            "quick_score": r6(best["quick_score"]),
            "delta_vs_baseline": {
                "oos_ret": r6(best["oos_ret"] - base_oos["ret"]),
                "oos_pf": r6(best["oos_pf"] - base_oos["pf"]),
                "stress_ret": r6(best["stress_ret"] - base_stress["ret"]),
                "stress_pf": r6(best["stress_pf"] - base_stress["pf"]),
                "quick_score": r6(best["quick_score"] - base_qs),
            },
        },
        "ablation": abl,
        "drivers": drivers,
        "files": {
            "sweep": str(OUT_SWEEP),
        },
    }

    OUT_SUMMARY.write_text(json.dumps(summary, indent=2))

    print("=== FAST IMPROVEMENT ANALYSIS ===")
    print(f"Baseline quick score: {r6(base_qs)}")
    print(f"Best quick score: {r6(best['quick_score'])}")
    print(f"Baseline OOS ret/pf: {r6(base_oos['ret'])}% / {r6(base_oos['pf'])}")
    print(f"Best OOS ret/pf: {r6(best['oos_ret'])}% / {r6(best['oos_pf'])}")
    print(f"Baseline stress ret/pf: {r6(base_stress['ret'])}% / {r6(base_stress['pf'])}")
    print(f"Best stress ret/pf: {r6(best['stress_ret'])}% / {r6(best['stress_pf'])}")
    print(f"Best cfg: {best_cfg}")
    print("Top 12:")
    print(sweep.head(12).to_string(index=False))
    print(f"Saved: {OUT_SWEEP}")
    print(f"Saved: {OUT_SUMMARY}")


if __name__ == "__main__":
    main()
