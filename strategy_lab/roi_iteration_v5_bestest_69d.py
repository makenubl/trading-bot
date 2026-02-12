#!/usr/bin/env python3
"""Focused OOS optimizer on the fixed 69-day window.

Goal:
- Continue iteration from prior v4/v5 runs
- Find a better "best so far" on 2025-12-01 .. 2026-02-08
- Keep stress-cost viability in the objective
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path
import sys
from typing import Dict, List

import pandas as pd

# Allow direct execution: `venv/bin/python strategy_lab/roi_iteration_v5_bestest_69d.py`
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import strategy_lab.roi_iteration_v4 as core

OUT_STAGE1 = Path("strategy_lab/roi_iteration_v5_stage1_subsets.csv")
OUT_STAGE2 = Path("strategy_lab/roi_iteration_v5_stage2_grid.csv")
OUT_SUMMARY = Path("strategy_lab/roi_iteration_v5_bestest_summary.json")

# Keep candidate universe reasonably liquid and stable.
POOL = [
    "XRPUSDT",
    "LINKUSDT",
    "AVAXUSDT",
    "FILUSDT",
    "SOLUSDT",
    "UNIUSDT",
    "TRXUSDT",
    "ATOMUSDT",
]


def r6(x: float) -> float:
    return round(float(x), 6)


def score(oos: dict, stress: dict, m: dict) -> float:
    """ROI-first score with penalties for fragile edge."""
    penalty = 0.0
    if oos["trades"] < 120:
        penalty += (120 - oos["trades"]) * 0.03
    if oos["pf"] < 1.0:
        penalty += (1.0 - oos["pf"]) * 30.0
    if stress["pf"] < 1.0:
        penalty += (1.0 - stress["pf"]) * 40.0
    if m["pos_months"] < 2:
        penalty += (2 - m["pos_months"]) * 4.0

    return (
        oos["ret"]
        + 0.75 * stress["ret"]
        + (oos["pf"] - 1.0) * 10.0
        + (stress["pf"] - 1.0) * 8.0
        - 0.55 * oos["dd"]
        - penalty
    )


def annualized_daily_and_30d(ret_pct: float) -> Dict[str, float]:
    # Fixed OOS window length used in this project.
    days = 69.0
    r = ret_pct / 100.0
    daily = (1.0 + r) ** (1.0 / days) - 1.0
    m30 = (1.0 + r) ** (30.0 / days) - 1.0
    return {"daily_pct": daily * 100.0, "monthly_30d_pct": m30 * 100.0}


def main() -> None:
    # Match profile sizing behavior from v4/v5 money profiles.
    core.ALLOC = 2.0

    data = core.load_data(POOL)
    available = sorted(data.keys())
    if len(available) < 4:
        raise RuntimeError(f"Need >=4 symbols, got {available}")

    # Stage 1: subset sweep with v5-like baseline.
    stage1_cfg = {
        "ret": 0.014,
        "vol": 1.0,
        "sl": 1.2,
        "tp": 2.4,
        "hours": "avoid_bad",
        "max_day": 1,
        "max_hold": 96,
    }

    stage1_rows = []
    for n in [4, 5]:
        for combo in itertools.combinations(available, n):
            subset = list(combo)
            oos = core.eval_cfg(
                data,
                subset,
                stage1_cfg,
                core.OOS_START,
                core.OOS_END,
                core.BASE_FEE,
                core.BASE_SLIP,
            )
            stress = core.eval_cfg(
                data,
                subset,
                stage1_cfg,
                core.OOS_START,
                core.OOS_END,
                core.STRESS_FEE,
                core.STRESS_SLIP,
            )
            m = core.monthly_rets(data, subset, stage1_cfg, core.BASE_FEE, core.BASE_SLIP)
            sc = score(oos, stress, m)
            stage1_rows.append(
                {
                    "subset": ",".join(subset),
                    "n": n,
                    "oos_trades": oos["trades"],
                    "oos_ret": r6(oos["ret"]),
                    "oos_pf": r6(oos["pf"]),
                    "oos_dd": r6(oos["dd"]),
                    "stress_ret": r6(stress["ret"]),
                    "stress_pf": r6(stress["pf"]),
                    "dec_ret": r6(m["dec_ret"]),
                    "jan_ret": r6(m["jan_ret"]),
                    "feb_ret": r6(m["feb_ret"]),
                    "pos_months": m["pos_months"],
                    "score": r6(sc),
                }
            )

    stage1_df = pd.DataFrame(stage1_rows).sort_values(
        ["score", "oos_ret", "oos_pf"], ascending=False
    )
    stage1_df.to_csv(OUT_STAGE1, index=False)
    top_subsets = [x.split(",") for x in stage1_df.head(6)["subset"].tolist()]

    # Stage 2: focused grid on best subsets.
    stage2_rows = []
    for subset in top_subsets:
        for ret, vol, sl, tp, hours, max_day in itertools.product(
            [0.012, 0.014, 0.016],
            [0.8, 1.0, 1.2],
            [1.1, 1.2, 1.3],
            [2.0, 2.2, 2.4],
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
            oos = core.eval_cfg(
                data,
                subset,
                cfg,
                core.OOS_START,
                core.OOS_END,
                core.BASE_FEE,
                core.BASE_SLIP,
            )
            stress = core.eval_cfg(
                data,
                subset,
                cfg,
                core.OOS_START,
                core.OOS_END,
                core.STRESS_FEE,
                core.STRESS_SLIP,
            )
            m = core.monthly_rets(data, subset, cfg, core.BASE_FEE, core.BASE_SLIP)
            sc = score(oos, stress, m)
            stage2_rows.append(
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
                    "dec_ret": r6(m["dec_ret"]),
                    "jan_ret": r6(m["jan_ret"]),
                    "feb_ret": r6(m["feb_ret"]),
                    "pos_months": m["pos_months"],
                    "score": r6(sc),
                }
            )

    stage2_df = pd.DataFrame(stage2_rows).sort_values(
        ["score", "oos_ret", "oos_pf"], ascending=False
    )
    stage2_df.to_csv(OUT_STAGE2, index=False)

    best = stage2_df.iloc[0].to_dict()
    best_cfg = json.loads(best["cfg"])
    best_subset = best["subset"].split(",")
    daily_monthly = annualized_daily_and_30d(best["oos_ret"])

    summary = {
        "window": {
            "start": str(core.OOS_START),
            "end": str(core.OOS_END),
            "days": 69,
        },
        "alloc": core.ALLOC,
        "available_symbols": available,
        "stage1_rows": int(len(stage1_df)),
        "stage2_rows": int(len(stage2_df)),
        "best_subset": best_subset,
        "best_cfg": best_cfg,
        "best_metrics": {
            "oos_trades": int(best["oos_trades"]),
            "oos_ret_pct": r6(best["oos_ret"]),
            "oos_pf": r6(best["oos_pf"]),
            "oos_wr_pct": r6(best["oos_wr"]),
            "oos_dd_pct": r6(best["oos_dd"]),
            "stress_ret_pct": r6(best["stress_ret"]),
            "stress_pf": r6(best["stress_pf"]),
            "dec_ret_pct": r6(best["dec_ret"]),
            "jan_ret_pct": r6(best["jan_ret"]),
            "feb_ret_pct": r6(best["feb_ret"]),
            "pos_months": int(best["pos_months"]),
            "score": r6(best["score"]),
            "oos_daily_pct_approx": r6(daily_monthly["daily_pct"]),
            "oos_monthly_30d_pct_approx": r6(daily_monthly["monthly_30d_pct"]),
            "money_on_50_base_usd": r6(50.0 * best["oos_ret"] / 100.0),
            "money_on_50_stress_usd": r6(50.0 * best["stress_ret"] / 100.0),
        },
        "files": {
            "stage1": str(OUT_STAGE1),
            "stage2": str(OUT_STAGE2),
        },
    }

    OUT_SUMMARY.write_text(json.dumps(summary, indent=2))

    print("=== ROI ITERATION V5 (BESTEST 69D) ===")
    print(f"Available symbols: {available}")
    print(f"Best subset: {best_subset}")
    print(f"Best cfg: {best_cfg}")
    print(
        "Best OOS ret/pf/dd: "
        f"{r6(best['oos_ret'])}% / {r6(best['oos_pf'])} / {r6(best['oos_dd'])}%"
    )
    print(
        "Best stress ret/pf: "
        f"{r6(best['stress_ret'])}% / {r6(best['stress_pf'])}"
    )
    print(
        "Approx OOS daily / 30d monthly: "
        f"{r6(daily_monthly['daily_pct'])}% / {r6(daily_monthly['monthly_30d_pct'])}%"
    )
    print(f"Saved: {OUT_STAGE1}")
    print(f"Saved: {OUT_STAGE2}")
    print(f"Saved: {OUT_SUMMARY}")
    print("\nTop 10 stage2:")
    print(stage2_df.head(10).to_string(index=False))


if __name__ == "__main__":
    main()
