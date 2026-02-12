#!/usr/bin/env python3
"""Position-sizing optimization for money-focused deployment."""
from __future__ import annotations

import json
import itertools
from pathlib import Path

import pandas as pd

import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import strategy_lab.profitable_strategy_hunt_targeted as t

OUT_ALL = Path("strategy_lab/jackpot_position_sizing_all.csv")
OUT_ROBUST = Path("strategy_lab/jackpot_position_sizing_robust.csv")
OUT_SUMMARY = Path("strategy_lab/jackpot_position_sizing_summary.json")

SYMS = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]
IS_START = pd.Timestamp("2025-08-01", tz="UTC")
IS_END = pd.Timestamp("2025-11-30 23:45", tz="UTC")
OOS_START = pd.Timestamp("2025-12-01", tz="UTC")
OOS_END = pd.Timestamp("2026-02-08 00:00", tz="UTC")


def r6(x: float) -> float:
    return round(float(x), 6)


def main() -> None:
    all_data = t.load_data()
    data = {s: all_data[s] for s in SYMS if s in all_data}
    if len(data) < 4:
        raise RuntimeError(f"Need 4 symbols, found {list(data.keys())}")

    cfgs = [
        (
            "v3",
            {
                "kind": "momentum",
                "hours": "avoid_bad",
                "max_day": 1,
                "ret": 0.012,
                "vol": 0.8,
                "sl": 1.2,
                "tp": 2.0,
            },
        ),
        (
            "alt_ret10",
            {
                "kind": "momentum",
                "hours": "avoid_bad",
                "max_day": 1,
                "ret": 0.010,
                "vol": 0.8,
                "sl": 1.2,
                "tp": 2.0,
            },
        ),
        (
            "alt_sl10",
            {
                "kind": "momentum",
                "hours": "avoid_bad",
                "max_day": 1,
                "ret": 0.012,
                "vol": 0.8,
                "sl": 1.0,
                "tp": 2.0,
            },
        ),
        (
            "alt_tp24",
            {
                "kind": "momentum",
                "hours": "avoid_bad",
                "max_day": 1,
                "ret": 0.012,
                "vol": 0.8,
                "sl": 1.2,
                "tp": 2.4,
            },
        ),
    ]
    alloc_grid = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0]

    rows = []
    for name, cfg in cfgs:
        for alloc in alloc_grid:
            t.ALLOC = alloc

            t.FEE, t.SLIP = 0.0004, 0.0003
            is_m = t.eval_cfg(data, cfg, IS_START, IS_END)
            o = t.eval_cfg(data, cfg, OOS_START, OOS_END)

            t.FEE, t.SLIP = 0.0006, 0.0005
            s = t.eval_cfg(data, cfg, OOS_START, OOS_END)

            score = s["ret"] + (s["pf"] - 1.0) * 8.0 - 0.35 * s["dd"] + 0.2 * is_m["ret"]
            rows.append(
                {
                    "profile": name,
                    "config": json.dumps(cfg, sort_keys=True),
                    "alloc": alloc,
                    "is_ret": r6(is_m["ret"]),
                    "is_pf": r6(is_m["pf"]),
                    "is_dd": r6(is_m["dd"]),
                    "oos_ret": r6(o["ret"]),
                    "oos_pf": r6(o["pf"]),
                    "oos_dd": r6(o["dd"]),
                    "stress_ret": r6(s["ret"]),
                    "stress_pf": r6(s["pf"]),
                    "stress_dd": r6(s["dd"]),
                    "score": r6(score),
                }
            )

    all_df = pd.DataFrame(rows).sort_values(["score", "stress_ret"], ascending=False)
    all_df.to_csv(OUT_ALL, index=False)

    robust = all_df[
        (all_df["is_ret"] > 0)
        & (all_df["oos_ret"] > 0)
        & (all_df["stress_ret"] > 0)
        & (all_df["stress_pf"] > 1.05)
        & (all_df["stress_dd"] <= 12.0)
    ].copy()
    robust = robust.sort_values(["stress_ret", "stress_pf", "score"], ascending=False)
    robust.to_csv(OUT_ROBUST, index=False)

    if robust.empty:
        top = all_df.iloc[0].to_dict()
        status = "no robust candidate passed strict filter; showing best overall by score"
    else:
        top = robust.iloc[0].to_dict()
        status = "robust candidate selected (stress_pf>1.05, stress_dd<=12, positive IS/OOS/stress returns)"

    summary = {
        "status": status,
        "symbols": list(data.keys()),
        "rows_total": int(len(all_df)),
        "rows_robust": int(len(robust)),
        "best_candidate": {
            "profile": top["profile"],
            "config": json.loads(top["config"]),
            "alloc": r6(top["alloc"]),
            "is_ret": r6(top["is_ret"]),
            "oos_ret": r6(top["oos_ret"]),
            "oos_pf": r6(top["oos_pf"]),
            "oos_dd": r6(top["oos_dd"]),
            "stress_ret": r6(top["stress_ret"]),
            "stress_pf": r6(top["stress_pf"]),
            "stress_dd": r6(top["stress_dd"]),
            "score": r6(top["score"]),
            "money_on_50_base": r6(50.0 * float(top["oos_ret"]) / 100.0),
            "money_on_50_stress": r6(50.0 * float(top["stress_ret"]) / 100.0),
        },
        "v3_reference_alloc_1": {},
        "files": {
            "all": str(OUT_ALL),
            "robust": str(OUT_ROBUST),
        },
    }

    ref = all_df[(all_df["profile"] == "v3") & (all_df["alloc"] == 1.0)]
    if not ref.empty:
        r = ref.iloc[0]
        summary["v3_reference_alloc_1"] = {
            "oos_ret": r6(r["oos_ret"]),
            "oos_pf": r6(r["oos_pf"]),
            "oos_dd": r6(r["oos_dd"]),
            "stress_ret": r6(r["stress_ret"]),
            "stress_pf": r6(r["stress_pf"]),
            "stress_dd": r6(r["stress_dd"]),
            "money_on_50_base": r6(50.0 * float(r["oos_ret"]) / 100.0),
            "money_on_50_stress": r6(50.0 * float(r["stress_ret"]) / 100.0),
        }

    OUT_SUMMARY.write_text(json.dumps(summary, indent=2))

    print("=== JACKPOT POSITION SIZING SWEEP ===")
    print(status)
    print(f"Rows total: {len(all_df)} | robust: {len(robust)}")
    print("Best candidate:")
    print(json.dumps(summary["best_candidate"], indent=2))
    print("Top robust:")
    print(robust.head(12).to_string(index=False) if not robust.empty else "(none)")
    print(f"Saved: {OUT_ALL}")
    print(f"Saved: {OUT_ROBUST}")
    print(f"Saved: {OUT_SUMMARY}")


if __name__ == "__main__":
    main()
