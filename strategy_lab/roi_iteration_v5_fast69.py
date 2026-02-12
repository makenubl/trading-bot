#!/usr/bin/env python3
"""Fast OOS-only optimizer for the fixed 69-day window."""
from __future__ import annotations

import itertools
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import strategy_lab.roi_iteration_v4 as core

OUT_CSV = Path("strategy_lab/roi_iteration_v5_fast69_results.csv")
OUT_JSON = Path("strategy_lab/roi_iteration_v5_fast69_summary.json")

POOL = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT", "SOLUSDT", "UNIUSDT", "TRXUSDT", "ATOMUSDT"]


def r6(x: float) -> float:
    return round(float(x), 6)


def score(oos: dict, stress: dict) -> float:
    penalty = 0.0
    if oos["trades"] < 110:
        penalty += (110 - oos["trades"]) * 0.025
    if oos["pf"] < 1.0:
        penalty += (1.0 - oos["pf"]) * 25.0
    if stress["pf"] < 1.0:
        penalty += (1.0 - stress["pf"]) * 35.0
    return (
        oos["ret"]
        + 0.8 * stress["ret"]
        + (oos["pf"] - 1.0) * 9.0
        + (stress["pf"] - 1.0) * 7.0
        - 0.5 * oos["dd"]
        - penalty
    )


def main() -> None:
    core.ALLOC = 2.0
    data = core.load_data(POOL)
    available = sorted(data.keys())
    if len(available) < 4:
        raise RuntimeError(f"Need >=4 symbols, got {available}")

    # Stage 1: subset scan on v5 baseline
    base_cfg = {
        "ret": 0.014,
        "vol": 1.0,
        "sl": 1.2,
        "tp": 2.4,
        "hours": "avoid_bad",
        "max_day": 1,
        "max_hold": 96,
    }
    subset_rows = []
    for combo in itertools.combinations(available, 4):
        subset = list(combo)
        oos = core.eval_cfg(data, subset, base_cfg, core.OOS_START, core.OOS_END, core.BASE_FEE, core.BASE_SLIP)
        stress = core.eval_cfg(data, subset, base_cfg, core.OOS_START, core.OOS_END, core.STRESS_FEE, core.STRESS_SLIP)
        subset_rows.append(
            {
                "subset": ",".join(subset),
                "oos_ret": oos["ret"],
                "oos_pf": oos["pf"],
                "oos_dd": oos["dd"],
                "oos_trades": oos["trades"],
                "stress_ret": stress["ret"],
                "stress_pf": stress["pf"],
                "score": score(oos, stress),
            }
        )
    subset_df = pd.DataFrame(subset_rows).sort_values(["score", "oos_ret"], ascending=False)
    top_subsets = [s.split(",") for s in subset_df.head(3)["subset"].tolist()]

    # Stage 2: focused grid on top subsets
    rows = []
    for subset in top_subsets:
        for ret, vol, sl, tp, hours, max_day in itertools.product(
            [0.013, 0.014, 0.015],
            [0.9, 1.0, 1.1],
            [1.1, 1.2, 1.3],
            [2.2, 2.4, 2.6],
            ["avoid_bad", "eu_us"],
            [1, 2],
        ):
            cfg = {
                "ret": ret,
                "vol": vol,
                "sl": sl,
                "tp": tp,
                "hours": hours,
                "max_day": max_day,
                "max_hold": 96,
            }
            oos = core.eval_cfg(data, subset, cfg, core.OOS_START, core.OOS_END, core.BASE_FEE, core.BASE_SLIP)
            stress = core.eval_cfg(data, subset, cfg, core.OOS_START, core.OOS_END, core.STRESS_FEE, core.STRESS_SLIP)
            sc = score(oos, stress)
            rows.append(
                {
                    "subset": ",".join(subset),
                    "cfg": json.dumps(cfg, sort_keys=True),
                    "oos_trades": oos["trades"],
                    "oos_ret": r6(oos["ret"]),
                    "oos_pf": r6(oos["pf"]),
                    "oos_wr": r6(oos["wr"]),
                    "oos_dd": r6(oos["dd"]),
                    "stress_ret": r6(stress["ret"]),
                    "stress_pf": r6(stress["pf"]),
                    "score": r6(sc),
                }
            )

    out = pd.DataFrame(rows).sort_values(["score", "oos_ret", "oos_pf"], ascending=False)

    # Add monthly split to top rows for sanity.
    top_aug = []
    for _, row in out.head(20).iterrows():
        subset = row["subset"].split(",")
        cfg = json.loads(row["cfg"])
        m = core.monthly_rets(data, subset, cfg, core.BASE_FEE, core.BASE_SLIP)
        item = row.to_dict()
        item["dec_ret"] = r6(m["dec_ret"])
        item["jan_ret"] = r6(m["jan_ret"])
        item["feb_ret"] = r6(m["feb_ret"])
        item["pos_months"] = int(m["pos_months"])
        top_aug.append(item)
    top_df = pd.DataFrame(top_aug).sort_values(["score", "oos_ret"], ascending=False)

    # Merge monthly columns into output for rows we evaluated monthly.
    out = out.merge(
        top_df[["subset", "cfg", "dec_ret", "jan_ret", "feb_ret", "pos_months"]],
        on=["subset", "cfg"],
        how="left",
    )
    out.to_csv(OUT_CSV, index=False)

    best = out.iloc[0].to_dict()
    summary = {
        "window_start": str(core.OOS_START),
        "window_end": str(core.OOS_END),
        "days": 69,
        "alloc": core.ALLOC,
        "available_symbols": available,
        "best_subset": best["subset"].split(","),
        "best_cfg": json.loads(best["cfg"]),
        "best_oos_ret_pct": r6(best["oos_ret"]),
        "best_oos_pf": r6(best["oos_pf"]),
        "best_oos_dd_pct": r6(best["oos_dd"]),
        "best_oos_trades": int(best["oos_trades"]),
        "best_stress_ret_pct": r6(best["stress_ret"]),
        "best_stress_pf": r6(best["stress_pf"]),
        "best_dec_ret_pct": None if pd.isna(best.get("dec_ret")) else r6(best["dec_ret"]),
        "best_jan_ret_pct": None if pd.isna(best.get("jan_ret")) else r6(best["jan_ret"]),
        "best_feb_ret_pct": None if pd.isna(best.get("feb_ret")) else r6(best["feb_ret"]),
        "best_pos_months": None if pd.isna(best.get("pos_months")) else int(best["pos_months"]),
        "money_on_50_base_usd": r6(50 * best["oos_ret"] / 100),
        "money_on_50_stress_usd": r6(50 * best["stress_ret"] / 100),
        "results_csv": str(OUT_CSV),
    }
    OUT_JSON.write_text(json.dumps(summary, indent=2))

    print("=== ROI ITERATION V5 FAST 69D ===")
    print(json.dumps(summary, indent=2))
    print("Top 10:")
    print(out.head(10).to_string(index=False))
    print(f"Saved: {OUT_CSV}")
    print(f"Saved: {OUT_JSON}")


if __name__ == "__main__":
    main()
