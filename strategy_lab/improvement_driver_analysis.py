#!/usr/bin/env python3
"""
Improve current recommended strategy and explain performance drivers.
Standalone research script; does not touch production trading code.
"""
from __future__ import annotations

import json
import itertools
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd

import sys
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import strategy_lab.profitable_strategy_hunt_targeted as t

PROFILE_PATH = Path("strategy_lab/recommended_strategy_money_v2.json")
OUT_SWEEP = Path("strategy_lab/improvement_search_results.csv")
OUT_DRIVERS = Path("strategy_lab/improvement_driver_summary.json")
OUT_UNIVERSE = Path("strategy_lab/improvement_universe_impact.csv")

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


def r6(v: float) -> float:
    return round(float(v), 6)


def cfg_key(cfg: dict) -> str:
    return json.dumps(cfg, sort_keys=True)


def eval_cfg(data: Dict[str, pd.DataFrame], cfg: dict, start: pd.Timestamp, end: pd.Timestamp, fee: float, slip: float) -> dict:
    t.FEE = fee
    t.SLIP = slip
    m = t.eval_cfg(data, cfg, start, end)
    return m


def monthly_consistency(data: Dict[str, pd.DataFrame], cfg: dict, fee: float, slip: float) -> Tuple[float, float, float, int]:
    dec = eval_cfg(data, cfg, DEC_START, DEC_END, fee, slip)
    jan = eval_cfg(data, cfg, JAN_START, JAN_END, fee, slip)
    feb = eval_cfg(data, cfg, FEB_START, FEB_END, fee, slip)
    pos = sum(x["ret"] > 0 for x in [dec, jan, feb])
    return dec["ret"], jan["ret"], feb["ret"], pos


def robust_score(oos: dict, stress: dict, pos_months: int) -> float:
    penalty = 0.0
    if oos["trades"] < 180:
        penalty += (180 - oos["trades"]) * 0.02
    if oos["pf"] < 1.0:
        penalty += (1.0 - oos["pf"]) * 12.0
    if stress["pf"] < 1.0:
        penalty += (1.0 - stress["pf"]) * 10.0
    if pos_months < 2:
        penalty += (2 - pos_months) * 1.5

    score = (
        oos["ret"]
        + (oos["pf"] - 1.0) * 10.0
        + stress["ret"] * 0.8
        + (stress["pf"] - 1.0) * 6.0
        - oos["dd"] * 0.5
        - penalty
    )
    return score


def main() -> None:
    if not PROFILE_PATH.exists():
        raise FileNotFoundError(f"Missing profile: {PROFILE_PATH}")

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
    base_symbols = [s for s in profile["universe"] if s in all_data]
    if len(base_symbols) < 4:
        raise RuntimeError(f"Need >=4 symbols from profile. Found {base_symbols}")

    data = {s: all_data[s] for s in base_symbols}

    # Baseline metrics
    base_oos = eval_cfg(data, base_cfg, OOS_START, OOS_END, *BASE_COST)
    base_stress = eval_cfg(data, base_cfg, OOS_START, OOS_END, *STRESS_COST)
    b_dec, b_jan, b_feb, b_pos = monthly_consistency(data, base_cfg, *BASE_COST)
    base_score = robust_score(base_oos, base_stress, b_pos)

    # Parameter sweep around v2
    grid = {
        "ret": [0.010, 0.012, 0.014, 0.016],
        "vol": [0.4, 0.6, 0.8, 1.0],
        "sl": [1.0, 1.2, 1.4],
        "tp": [1.8, 2.0, 2.2, 2.5],
        "hours": ["avoid_bad", "eu_us", "all"],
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

        oos = eval_cfg(data, cfg, OOS_START, OOS_END, *BASE_COST)
        stress = eval_cfg(data, cfg, OOS_START, OOS_END, *STRESS_COST)
        dec_ret, jan_ret, feb_ret, pos_months = monthly_consistency(data, cfg, *BASE_COST)
        score = robust_score(oos, stress, pos_months)

        rows.append(
            {
                "cfg": cfg_key(cfg),
                "ret": ret,
                "vol": vol,
                "sl": sl,
                "tp": tp,
                "hours": hours,
                "max_day": max_day,
                "oos_trades": oos["trades"],
                "oos_ret": r6(oos["ret"]),
                "oos_pf": r6(oos["pf"]),
                "oos_wr": r6(oos["wr"]),
                "oos_dd": r6(oos["dd"]),
                "stress_ret": r6(stress["ret"]),
                "stress_pf": r6(stress["pf"]),
                "dec_ret": r6(dec_ret),
                "jan_ret": r6(jan_ret),
                "feb_ret": r6(feb_ret),
                "pos_months": pos_months,
                "score": r6(score),
            }
        )

    sweep = pd.DataFrame(rows).sort_values(["score", "oos_ret", "oos_pf"], ascending=False)
    sweep.to_csv(OUT_SWEEP, index=False)

    best_row = sweep.iloc[0]
    best_cfg = json.loads(best_row["cfg"])

    # One-factor-at-a-time ablation from best -> baseline value for that factor
    abl_rows = []
    for k in ["ret", "vol", "sl", "tp", "hours", "max_day"]:
        ab = dict(best_cfg)
        ab[k] = base_cfg[k]
        o = eval_cfg(data, ab, OOS_START, OOS_END, *BASE_COST)
        s = eval_cfg(data, ab, OOS_START, OOS_END, *STRESS_COST)
        _, _, _, p = monthly_consistency(data, ab, *BASE_COST)
        sc = robust_score(o, s, p)
        abl_rows.append(
            {
                "factor": k,
                "best_value": best_cfg[k],
                "baseline_value": base_cfg[k],
                "score_with_revert": r6(sc),
                "score_drop_vs_best": r6(best_row["score"] - sc),
                "oos_ret": r6(o["ret"]),
                "oos_pf": r6(o["pf"]),
                "stress_ret": r6(s["ret"]),
                "stress_pf": r6(s["pf"]),
            }
        )

    # Aggregate driver strength by parameter value
    driver_tables = {}
    for k in ["ret", "vol", "sl", "tp", "hours", "max_day"]:
        g = sweep.groupby(k, as_index=False).agg(
            avg_score=("score", "mean"),
            avg_oos_ret=("oos_ret", "mean"),
            avg_oos_pf=("oos_pf", "mean"),
            avg_stress_ret=("stress_ret", "mean"),
            avg_stress_pf=("stress_pf", "mean"),
        )
        g = g.sort_values("avg_score", ascending=False)
        driver_tables[k] = g.to_dict(orient="records")

    # Universe impact around base config
    others = [s for s in all_data.keys() if s not in base_symbols]
    uni_rows = []

    # Remove each base symbol
    for s in base_symbols:
        syms = [x for x in base_symbols if x != s]
        if len(syms) < 4:
            continue
        d = {x: all_data[x] for x in syms}
        o = eval_cfg(d, base_cfg, OOS_START, OOS_END, *BASE_COST)
        st = eval_cfg(d, base_cfg, OOS_START, OOS_END, *STRESS_COST)
        uni_rows.append(
            {
                "action": f"remove:{s}",
                "symbols": ",".join(syms),
                "n": len(syms),
                "oos_ret": r6(o["ret"]),
                "oos_pf": r6(o["pf"]),
                "stress_ret": r6(st["ret"]),
                "stress_pf": r6(st["pf"]),
                "delta_ret_vs_base": r6(o["ret"] - base_oos["ret"]),
            }
        )

    # Add top additional symbols one at a time
    for s in others:
        syms = base_symbols + [s]
        d = {x: all_data[x] for x in syms}
        o = eval_cfg(d, base_cfg, OOS_START, OOS_END, *BASE_COST)
        st = eval_cfg(d, base_cfg, OOS_START, OOS_END, *STRESS_COST)
        uni_rows.append(
            {
                "action": f"add:{s}",
                "symbols": ",".join(syms),
                "n": len(syms),
                "oos_ret": r6(o["ret"]),
                "oos_pf": r6(o["pf"]),
                "stress_ret": r6(st["ret"]),
                "stress_pf": r6(st["pf"]),
                "delta_ret_vs_base": r6(o["ret"] - base_oos["ret"]),
            }
        )

    uni = pd.DataFrame(uni_rows).sort_values(["oos_ret", "stress_ret"], ascending=False)
    uni.to_csv(OUT_UNIVERSE, index=False)

    summary = {
        "baseline": {
            "cfg": base_cfg,
            "symbols": base_symbols,
            "oos": {k: r6(v) if isinstance(v, float) else v for k, v in base_oos.items()},
            "stress": {k: r6(v) if isinstance(v, float) else v for k, v in base_stress.items()},
            "monthly_ret": {"dec": r6(b_dec), "jan": r6(b_jan), "feb": r6(b_feb)},
            "pos_months": b_pos,
            "score": r6(base_score),
        },
        "best": {
            "cfg": best_cfg,
            "symbols": base_symbols,
            "oos": {
                "trades": int(best_row["oos_trades"]),
                "ret": r6(best_row["oos_ret"]),
                "pf": r6(best_row["oos_pf"]),
                "wr": r6(best_row["oos_wr"]),
                "dd": r6(best_row["oos_dd"]),
            },
            "stress": {
                "ret": r6(best_row["stress_ret"]),
                "pf": r6(best_row["stress_pf"]),
            },
            "monthly_ret": {
                "dec": r6(best_row["dec_ret"]),
                "jan": r6(best_row["jan_ret"]),
                "feb": r6(best_row["feb_ret"]),
            },
            "pos_months": int(best_row["pos_months"]),
            "score": r6(best_row["score"]),
            "delta_vs_baseline": {
                "oos_ret": r6(best_row["oos_ret"] - base_oos["ret"]),
                "oos_pf": r6(best_row["oos_pf"] - base_oos["pf"]),
                "stress_ret": r6(best_row["stress_ret"] - base_stress["ret"]),
                "stress_pf": r6(best_row["stress_pf"] - base_stress["pf"]),
                "score": r6(best_row["score"] - base_score),
            },
        },
        "ablation": abl_rows,
        "driver_tables": driver_tables,
        "files": {
            "sweep": str(OUT_SWEEP),
            "universe": str(OUT_UNIVERSE),
        },
    }

    OUT_DRIVERS.write_text(json.dumps(summary, indent=2))

    print("=== IMPROVEMENT + DRIVER ANALYSIS ===")
    print(f"Baseline score: {r6(base_score)}")
    print(f"Best score: {r6(best_row['score'])}")
    print(f"Baseline OOS ret/pf: {r6(base_oos['ret'])}% / {r6(base_oos['pf'])}")
    print(f"Best OOS ret/pf: {r6(best_row['oos_ret'])}% / {r6(best_row['oos_pf'])}")
    print(f"Baseline stress ret/pf: {r6(base_stress['ret'])}% / {r6(base_stress['pf'])}")
    print(f"Best stress ret/pf: {r6(best_row['stress_ret'])}% / {r6(best_row['stress_pf'])}")
    print(f"Best cfg: {best_cfg}")
    print("Top 12 configs:")
    print(sweep.head(12).to_string(index=False))
    print()
    print(f"Saved: {OUT_SWEEP}")
    print(f"Saved: {OUT_UNIVERSE}")
    print(f"Saved: {OUT_DRIVERS}")


if __name__ == "__main__":
    main()
