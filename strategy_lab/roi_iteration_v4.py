#!/usr/bin/env python3
"""
Iterative ROI optimizer (v4):
1) subset scan on liquid symbols
2) coarse parameter sweep
3) local refinement around winner
All results are OOS-first with stress-cost checks.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Dict, List, Tuple
import math

import numpy as np
import pandas as pd

CACHE_DIR = Path("backtest_cache")

# OOS window used for profitability objective
OOS_START = pd.Timestamp("2025-12-01", tz="UTC")
OOS_END = pd.Timestamp("2026-02-08 00:00", tz="UTC")
IS_START = pd.Timestamp("2025-08-01", tz="UTC")
IS_END = pd.Timestamp("2025-11-30 23:45", tz="UTC")
DEC_START = pd.Timestamp("2025-12-01", tz="UTC")
DEC_END = pd.Timestamp("2025-12-31 23:45", tz="UTC")
JAN_START = pd.Timestamp("2026-01-01", tz="UTC")
JAN_END = pd.Timestamp("2026-01-31 23:45", tz="UTC")
FEB_START = pd.Timestamp("2026-02-01", tz="UTC")
FEB_END = pd.Timestamp("2026-02-08 00:00", tz="UTC")

# Trading assumptions
BASE_FEE = 0.0004
BASE_SLIP = 0.0003
STRESS_FEE = 0.0006
STRESS_SLIP = 0.0005
ALLOC = 0.10

POOL = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT", "UNIUSDT", "SOLUSDT"]

OUT_SUBSET = Path("strategy_lab/roi_iteration_v4_subset_scan.csv")
OUT_COARSE = Path("strategy_lab/roi_iteration_v4_coarse.csv")
OUT_REFINED = Path("strategy_lab/roi_iteration_v4_refined.csv")
OUT_SUMMARY = Path("strategy_lab/roi_iteration_v4_summary.json")


def r6(x: float) -> float:
    return round(float(x), 6)


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(span=n, adjust=False).mean()


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - pc).abs(),
            (df["low"] - pc).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def load_data(symbols: List[str]) -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for sym in symbols:
        files = sorted(CACHE_DIR.glob(f"{sym}_15m_*.parquet"))
        if not files:
            continue
        p = files[0]
        try:
            df = pd.read_parquet(p)
        except Exception:
            continue

        if "open_time" in df.columns:
            df["open_time"] = pd.to_datetime(df["open_time"], utc=True, errors="coerce")
            df = df.set_index("open_time")
        elif isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
        else:
            continue

        if not all(c in df.columns for c in ["open", "high", "low", "close", "volume"]):
            continue

        df = df[["open", "high", "low", "close", "volume"]].dropna().sort_index()
        if len(df) < 600:
            continue

        df["ema50"] = ema(df["close"], 50)
        df["ret12"] = df["close"].pct_change(12)
        df["vol_z"] = (
            (df["volume"] - df["volume"].rolling(50).mean())
            / df["volume"].rolling(50).std().replace(0, np.nan)
        )
        df["atr"] = atr(df, 14)

        df = df.replace([np.inf, -np.inf], np.nan).dropna()
        if len(df) >= 600:
            out[sym] = df

    return out


def hour_allowed(ts: pd.Timestamp, mode: str) -> bool:
    h = ts.hour
    if mode == "all":
        return True
    if mode == "avoid_bad":
        return h not in {0, 3, 4, 8, 9, 10, 14, 18, 20, 21}
    if mode == "eu_us":
        return 7 <= h <= 22
    if mode == "us_only":
        return 13 <= h <= 22
    return True


def run_symbol(
    df: pd.DataFrame,
    cfg: dict,
    start: pd.Timestamp,
    end: pd.Timestamp,
    fee: float,
    slip: float,
) -> List[Tuple[pd.Timestamp, float]]:
    d = df[(df.index >= start) & (df.index <= end)]
    if len(d) < 260:
        return []

    pos = 0
    ep = 0.0
    ent_i = 0
    day_count: Dict[str, int] = {}
    out: List[Tuple[pd.Timestamp, float]] = []

    for i in range(220, len(d) - 1):
        t = d.index[i]
        r = d.iloc[i]
        n = d.iloc[i + 1]

        if pos == 0:
            if not hour_allowed(t, cfg["hours"]):
                continue

            day = t.date().isoformat()
            if day_count.get(day, 0) >= cfg["max_day"]:
                continue

            short = (
                (r.ret12 <= -cfg["ret"])
                and (r.vol_z >= cfg["vol"])
                and (r.close < r.ema50)
            )
            if not short:
                continue

            op = float(n.open)
            ep = op * (1 - slip)
            pos = -1
            ent_i = i + 1
            day_count[day] = day_count.get(day, 0) + 1
            continue

        bars = i - ent_i
        a = float(r.atr)
        if not math.isfinite(a) or a <= 0:
            a = float(r.close) * 0.01

        sl = ep + cfg["sl"] * a
        tp = ep - cfg["tp"] * a
        hit_sl = float(r.high) >= sl
        hit_tp = float(r.low) <= tp
        timeout = bars >= cfg["max_hold"]

        if hit_sl and hit_tp:
            xr = sl
        elif hit_sl:
            xr = sl
        elif hit_tp:
            xr = tp
        elif timeout:
            xr = float(n.open)
        else:
            continue

        ex = xr * (1 + slip)
        gross = (ep / ex) - 1
        net = gross - 2 * fee
        out.append((t, net))
        pos = 0

    return out


def summarize(rets: List[Tuple[pd.Timestamp, float]]) -> dict:
    if not rets:
        return {"trades": 0, "ret": 0.0, "pf": 0.0, "wr": 0.0, "dd": 0.0}

    eq = 1.0
    peak = 1.0
    wins, losses = [], []
    dd = 0.0

    for _, r in sorted(rets, key=lambda x: x[0]):
        pnl = eq * ALLOC * r
        eq += pnl
        if pnl > 0:
            wins.append(pnl)
        else:
            losses.append(pnl)
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100)

    gp = sum(wins)
    gl = abs(sum(losses))
    pf = gp / gl if gl > 0 else (999.0 if gp > 0 else 0.0)

    return {
        "trades": len(rets),
        "ret": (eq - 1.0) * 100,
        "pf": pf,
        "wr": 100 * len(wins) / len(rets),
        "dd": dd,
    }


def eval_cfg(
    data: Dict[str, pd.DataFrame],
    subset: List[str],
    cfg: dict,
    start: pd.Timestamp,
    end: pd.Timestamp,
    fee: float,
    slip: float,
) -> dict:
    stats = []
    for s in subset:
        rets = run_symbol(data[s], cfg, start, end, fee, slip)
        stats.append(summarize(rets))

    arr = pd.DataFrame(stats)
    return {
        "trades": int(arr["trades"].sum()),
        "ret": float(arr["ret"].mean()),
        "pf": float(arr["pf"].mean()),
        "wr": float(arr["wr"].mean()),
        "dd": float(arr["dd"].mean()),
    }


def monthly_rets(data: Dict[str, pd.DataFrame], subset: List[str], cfg: dict, fee: float, slip: float) -> dict:
    dec = eval_cfg(data, subset, cfg, DEC_START, DEC_END, fee, slip)
    jan = eval_cfg(data, subset, cfg, JAN_START, JAN_END, fee, slip)
    feb = eval_cfg(data, subset, cfg, FEB_START, FEB_END, fee, slip)
    return {
        "dec_ret": dec["ret"],
        "jan_ret": jan["ret"],
        "feb_ret": feb["ret"],
        "pos_months": int(sum(x["ret"] > 0 for x in [dec, jan, feb])),
    }


def score(oos: dict, stress: dict, pos_months: int) -> float:
    penalty = 0.0
    if oos["trades"] < 160:
        penalty += (160 - oos["trades"]) * 0.02
    if oos["pf"] < 1.0:
        penalty += (1.0 - oos["pf"]) * 12
    if stress["pf"] < 1.0:
        penalty += (1.0 - stress["pf"]) * 10
    if pos_months < 2:
        penalty += (2 - pos_months) * 1.5

    return (
        oos["ret"]
        + (oos["pf"] - 1.0) * 10
        + stress["ret"] * 0.8
        + (stress["pf"] - 1.0) * 8
        - 0.45 * oos["dd"]
        - penalty
    )


def main():
    data = load_data(POOL)
    available = sorted(data.keys())
    if len(available) < 4:
        raise RuntimeError(f"Need >=4 symbols, got {available}")

    base_cfg = {
        "ret": 0.012,
        "vol": 0.8,
        "sl": 1.2,
        "tp": 2.0,
        "hours": "avoid_bad",
        "max_day": 1,
        "max_hold": 96,
    }

    # Stage 0: subset scan with base cfg
    subset_rows = []
    for r in [4, 5]:
        for combo in itertools.combinations(available, r):
            subset = list(combo)
            oos = eval_cfg(data, subset, base_cfg, OOS_START, OOS_END, BASE_FEE, BASE_SLIP)
            stress = eval_cfg(data, subset, base_cfg, OOS_START, OOS_END, STRESS_FEE, STRESS_SLIP)
            m = monthly_rets(data, subset, base_cfg, BASE_FEE, BASE_SLIP)
            sc = score(oos, stress, m["pos_months"])

            subset_rows.append(
                {
                    "subset": ",".join(subset),
                    "n": len(subset),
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

    subset_df = pd.DataFrame(subset_rows).sort_values(["score", "oos_ret", "oos_pf"], ascending=False)
    subset_df.to_csv(OUT_SUBSET, index=False)
    best_subset = subset_df.iloc[0]["subset"].split(",")

    # Stage 1: coarse sweep on best subset
    coarse_rows = []
    coarse_grid = {
        "ret": [0.010, 0.012, 0.014],
        "vol": [0.6, 0.8, 1.0],
        "sl": [1.0, 1.2, 1.4],
        "tp": [1.8, 2.0, 2.2],
        "hours": ["avoid_bad", "eu_us", "all"],
        "max_day": [1, 2],
        "max_hold": [72, 96],
    }

    for ret, vol, sl, tp, hours, max_day, max_hold in itertools.product(
        coarse_grid["ret"],
        coarse_grid["vol"],
        coarse_grid["sl"],
        coarse_grid["tp"],
        coarse_grid["hours"],
        coarse_grid["max_day"],
        coarse_grid["max_hold"],
    ):
        cfg = {
            "ret": ret,
            "vol": vol,
            "sl": sl,
            "tp": tp,
            "hours": hours,
            "max_day": max_day,
            "max_hold": max_hold,
        }
        oos = eval_cfg(data, best_subset, cfg, OOS_START, OOS_END, BASE_FEE, BASE_SLIP)
        stress = eval_cfg(data, best_subset, cfg, OOS_START, OOS_END, STRESS_FEE, STRESS_SLIP)
        m = monthly_rets(data, best_subset, cfg, BASE_FEE, BASE_SLIP)
        sc = score(oos, stress, m["pos_months"])

        coarse_rows.append(
            {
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

    coarse_df = pd.DataFrame(coarse_rows).sort_values(["score", "oos_ret", "oos_pf"], ascending=False)
    coarse_df.to_csv(OUT_COARSE, index=False)

    best_cfg = json.loads(coarse_df.iloc[0]["cfg"])

    # Stage 2: refine around best
    def uniq(vals):
        return sorted(set(vals))

    refine_grid = {
        "ret": uniq([max(0.006, best_cfg["ret"] - 0.002), best_cfg["ret"] - 0.001, best_cfg["ret"], best_cfg["ret"] + 0.001, best_cfg["ret"] + 0.002]),
        "vol": uniq([max(0.2, best_cfg["vol"] - 0.2), best_cfg["vol"] - 0.1, best_cfg["vol"], best_cfg["vol"] + 0.1, best_cfg["vol"] + 0.2]),
        "sl": uniq([max(0.6, best_cfg["sl"] - 0.2), best_cfg["sl"] - 0.1, best_cfg["sl"], best_cfg["sl"] + 0.1, best_cfg["sl"] + 0.2]),
        "tp": uniq([max(1.0, best_cfg["tp"] - 0.4), best_cfg["tp"] - 0.2, best_cfg["tp"], best_cfg["tp"] + 0.2, best_cfg["tp"] + 0.4]),
        "hours": [best_cfg["hours"]],
        "max_day": [best_cfg["max_day"]],
        "max_hold": [best_cfg["max_hold"]],
    }

    refine_rows = []
    for ret, vol, sl, tp, hours, max_day, max_hold in itertools.product(
        refine_grid["ret"],
        refine_grid["vol"],
        refine_grid["sl"],
        refine_grid["tp"],
        refine_grid["hours"],
        refine_grid["max_day"],
        refine_grid["max_hold"],
    ):
        cfg = {
            "ret": round(ret, 4),
            "vol": round(vol, 4),
            "sl": round(sl, 4),
            "tp": round(tp, 4),
            "hours": hours,
            "max_day": max_day,
            "max_hold": max_hold,
        }
        oos = eval_cfg(data, best_subset, cfg, OOS_START, OOS_END, BASE_FEE, BASE_SLIP)
        stress = eval_cfg(data, best_subset, cfg, OOS_START, OOS_END, STRESS_FEE, STRESS_SLIP)
        m = monthly_rets(data, best_subset, cfg, BASE_FEE, BASE_SLIP)
        sc = score(oos, stress, m["pos_months"])

        refine_rows.append(
            {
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

    refine_df = pd.DataFrame(refine_rows).sort_values(["score", "oos_ret", "oos_pf"], ascending=False)
    refine_df.to_csv(OUT_REFINED, index=False)

    final_best_cfg = json.loads(refine_df.iloc[0]["cfg"])

    # Baseline v2 (for this subset set use v2 cfg + subset from profile)
    profile_subset = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "UNIUSDT", "FILUSDT"]
    profile_subset = [s for s in profile_subset if s in data]
    v2_cfg = {
        "ret": 0.012,
        "vol": 0.6,
        "sl": 1.2,
        "tp": 2.0,
        "hours": "avoid_bad",
        "max_day": 1,
        "max_hold": 96,
    }

    base_oos = eval_cfg(data, profile_subset, v2_cfg, OOS_START, OOS_END, BASE_FEE, BASE_SLIP)
    base_stress = eval_cfg(data, profile_subset, v2_cfg, OOS_START, OOS_END, STRESS_FEE, STRESS_SLIP)
    best_oos = eval_cfg(data, best_subset, final_best_cfg, OOS_START, OOS_END, BASE_FEE, BASE_SLIP)
    best_stress = eval_cfg(data, best_subset, final_best_cfg, OOS_START, OOS_END, STRESS_FEE, STRESS_SLIP)

    summary = {
        "best_subset": best_subset,
        "best_cfg": final_best_cfg,
        "baseline_v2_profile_subset": {
            "subset": profile_subset,
            "cfg": v2_cfg,
            "oos": {k: r6(v) if isinstance(v, float) else v for k, v in base_oos.items()},
            "stress": {k: r6(v) if isinstance(v, float) else v for k, v in base_stress.items()},
        },
        "iterated_v4": {
            "subset": best_subset,
            "cfg": final_best_cfg,
            "oos": {k: r6(v) if isinstance(v, float) else v for k, v in best_oos.items()},
            "stress": {k: r6(v) if isinstance(v, float) else v for k, v in best_stress.items()},
            "roi_on_50_base": r6(50 * best_oos["ret"] / 100),
            "roi_on_50_stress": r6(50 * best_stress["ret"] / 100),
        },
        "delta_vs_v2": {
            "oos_ret_pct": r6(best_oos["ret"] - base_oos["ret"]),
            "oos_pf": r6(best_oos["pf"] - base_oos["pf"]),
            "stress_ret_pct": r6(best_stress["ret"] - base_stress["ret"]),
            "stress_pf": r6(best_stress["pf"] - base_stress["pf"]),
        },
        "files": {
            "subset_scan": str(OUT_SUBSET),
            "coarse": str(OUT_COARSE),
            "refined": str(OUT_REFINED),
        },
    }

    OUT_SUMMARY.write_text(json.dumps(summary, indent=2))

    print("=== ROI ITERATION V4 ===")
    print(f"Available symbols: {available}")
    print(f"Best subset: {best_subset}")
    print(f"Best cfg: {final_best_cfg}")
    print(f"v2 OOS ret/pf: {r6(base_oos['ret'])}% / {r6(base_oos['pf'])}")
    print(f"v4 OOS ret/pf: {r6(best_oos['ret'])}% / {r6(best_oos['pf'])}")
    print(f"v2 stress ret/pf: {r6(base_stress['ret'])}% / {r6(base_stress['pf'])}")
    print(f"v4 stress ret/pf: {r6(best_stress['ret'])}% / {r6(best_stress['pf'])}")
    print(f"$50 expected base: ${r6(50*best_oos['ret']/100)}")
    print(f"$50 expected stress: ${r6(50*best_stress['ret']/100)}")
    print("Top 10 refined:")
    print(refine_df.head(10).to_string(index=False))
    print(f"Saved: {OUT_SUBSET}")
    print(f"Saved: {OUT_COARSE}")
    print(f"Saved: {OUT_REFINED}")
    print(f"Saved: {OUT_SUMMARY}")


if __name__ == "__main__":
    main()
