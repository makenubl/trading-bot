#!/usr/bin/env python3
"""Walk-forward robustness report for momentum family strategies."""
from __future__ import annotations

import itertools
import json
import math
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

CACHE_DIR = Path("backtest_cache")
OUT_CSV = Path("strategy_lab/walkforward_fold_results.csv")
OUT_JSON = Path("strategy_lab/walkforward_robustness_report.json")

POOL = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT", "SOLUSDT", "UNIUSDT"]

BASE_COST = (0.0004, 0.0003)
STRESS_COST = (0.0006, 0.0005)
ALLOC = 0.10
MAX_HOLD = 96

FOLDS = [
    {
        "name": "F1",
        "train_start": "2025-08-01",
        "train_end": "2025-09-30 23:45",
        "test_start": "2025-10-01",
        "test_end": "2025-10-31 23:45",
    },
    {
        "name": "F2",
        "train_start": "2025-09-01",
        "train_end": "2025-10-31 23:45",
        "test_start": "2025-11-01",
        "test_end": "2025-11-30 23:45",
    },
    {
        "name": "F3",
        "train_start": "2025-10-01",
        "train_end": "2025-11-30 23:45",
        "test_start": "2025-12-01",
        "test_end": "2025-12-31 23:45",
    },
    {
        "name": "F4",
        "train_start": "2025-11-01",
        "train_end": "2025-12-31 23:45",
        "test_start": "2026-01-01",
        "test_end": "2026-01-31 23:45",
    },
    {
        "name": "F5",
        "train_start": "2025-12-01",
        "train_end": "2026-01-31 23:45",
        "test_start": "2026-02-01",
        "test_end": "2026-02-08 00:00",
    },
]

BAD_HOURS = {0, 3, 4, 8, 9, 10, 14, 18, 20, 21}

STATIC_V3 = {
    "direction": "short",
    "hours": "avoid_bad",
    "max_day": 1,
    "ret": 0.012,
    "vol": 0.8,
    "sl": 1.2,
    "tp": 2.0,
}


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


def load_data() -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for sym in POOL:
        files = sorted(CACHE_DIR.glob(f"{sym}_15m_*.parquet"))
        if not files:
            continue

        df = pd.read_parquet(files[0])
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
        if len(df) < 700:
            continue

        df["ema50"] = ema(df["close"], 50)
        df["ret12"] = df["close"].pct_change(12)
        df["vol_z"] = (
            (df["volume"] - df["volume"].rolling(50).mean())
            / df["volume"].rolling(50).std().replace(0, np.nan)
        )
        df["atr"] = atr(df, 14)
        df = df.replace([np.inf, -np.inf], np.nan).dropna()
        if len(df) >= 700:
            out[sym] = df
    return out


def allow_hour(ts: pd.Timestamp, mode: str) -> bool:
    h = ts.hour
    if mode == "all":
        return True
    if mode == "avoid_bad":
        return h not in BAD_HOURS
    if mode == "eu_us":
        return 7 <= h <= 22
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
            if not allow_hour(t, cfg["hours"]):
                continue
            day = t.date().isoformat()
            if day_count.get(day, 0) >= cfg["max_day"]:
                continue

            long_sig = (r.ret12 >= cfg["ret"]) and (r.vol_z >= cfg["vol"]) and (r.close > r.ema50)
            short_sig = (r.ret12 <= -cfg["ret"]) and (r.vol_z >= cfg["vol"]) and (r.close < r.ema50)

            sig = 0
            if cfg["direction"] == "long":
                sig = 1 if long_sig else 0
            elif cfg["direction"] == "short":
                sig = -1 if short_sig else 0
            else:
                sig = 1 if long_sig else (-1 if short_sig else 0)

            if sig == 0:
                continue

            op = float(n.open)
            ep = op * (1 + slip if sig == 1 else 1 - slip)
            pos = sig
            ent_i = i + 1
            day_count[day] = day_count.get(day, 0) + 1
            continue

        bars = i - ent_i
        a = float(r.atr)
        if not math.isfinite(a) or a <= 0:
            a = float(r.close) * 0.01

        if pos == 1:
            sl = ep - cfg["sl"] * a
            tp = ep + cfg["tp"] * a
            hit_sl = float(r.low) <= sl
            hit_tp = float(r.high) >= tp
            if hit_sl and hit_tp:
                xr = sl
            elif hit_sl:
                xr = sl
            elif hit_tp:
                xr = tp
            elif bars >= MAX_HOLD:
                xr = float(n.open)
            else:
                continue
            ex = xr * (1 - slip)
            gross = ex / ep - 1.0
        else:
            sl = ep + cfg["sl"] * a
            tp = ep - cfg["tp"] * a
            hit_sl = float(r.high) >= sl
            hit_tp = float(r.low) <= tp
            if hit_sl and hit_tp:
                xr = sl
            elif hit_sl:
                xr = sl
            elif hit_tp:
                xr = tp
            elif bars >= MAX_HOLD:
                xr = float(n.open)
            else:
                continue
            ex = xr * (1 + slip)
            gross = ep / ex - 1.0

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
        "wr": 100.0 * len(wins) / len(rets),
        "dd": dd,
    }


def eval_cfg(
    data: Dict[str, pd.DataFrame],
    cfg: dict,
    start: pd.Timestamp,
    end: pd.Timestamp,
    fee: float,
    slip: float,
) -> dict:
    stats = []
    for sym in sorted(data.keys()):
        rets = run_symbol(data[sym], cfg, start, end, fee, slip)
        stats.append(summarize(rets))
    arr = pd.DataFrame(stats)
    return {
        "trades": int(arr["trades"].sum()),
        "ret": float(arr["ret"].mean()),
        "pf": float(arr["pf"].mean()),
        "wr": float(arr["wr"].mean()),
        "dd": float(arr["dd"].mean()),
    }


def train_score(m: dict) -> float:
    penalty = 0.0
    if m["trades"] < 180:
        penalty += (180 - m["trades"]) * 0.02
    if m["pf"] < 1.0:
        penalty += (1.0 - m["pf"]) * 12.0
    return m["ret"] + (m["pf"] - 1.0) * 10.0 - 0.45 * m["dd"] - penalty


def cfg_space() -> List[dict]:
    out = []
    for direction, ret, vol, sl in itertools.product(
        ["short", "long", "both"],
        [0.010, 0.012],
        [0.6, 0.8],
        [1.0, 1.2],
    ):
        out.append(
            {
                "direction": direction,
                "hours": "avoid_bad",
                "max_day": 1,
                "ret": ret,
                "vol": vol,
                "sl": sl,
                "tp": 2.0,
            }
        )
    return out


def ts(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz="UTC")


def main() -> None:
    data = load_data()
    if len(data) < 4:
        raise RuntimeError(f"Need >=4 symbols, got {sorted(data.keys())}")

    cands = cfg_space()
    fold_rows = []
    walk_eq_base = 1.0
    walk_eq_stress = 1.0
    static_eq_base = 1.0
    static_eq_stress = 1.0
    oracle_eq_base = 1.0
    oracle_eq_stress = 1.0

    for fold in FOLDS:
        tr_s, tr_e = ts(fold["train_start"]), ts(fold["train_end"])
        te_s, te_e = ts(fold["test_start"]), ts(fold["test_end"])

        # Evaluate once per candidate for train+test base, then pick selected/oracle.
        scored = []
        for cfg in cands:
            train_m = eval_cfg(data, cfg, tr_s, tr_e, *BASE_COST)
            m_base = eval_cfg(data, cfg, te_s, te_e, *BASE_COST)
            scored.append(
                {
                    "cfg": cfg,
                    "train": train_m,
                    "train_score": train_score(train_m),
                    "test_base": m_base,
                }
            )

        scored.sort(key=lambda x: x["train_score"], reverse=True)
        selected = scored[0]
        selected_cfg = selected["cfg"]
        selected_train = selected["train"]
        sel_test_base = selected["test_base"]
        sel_test_stress = eval_cfg(data, selected_cfg, te_s, te_e, *STRESS_COST)

        oracle = max(scored, key=lambda x: x["test_base"]["ret"])
        oracle_cfg = oracle["cfg"]
        oracle_base = oracle["test_base"]
        oracle_stress = eval_cfg(data, oracle_cfg, te_s, te_e, *STRESS_COST)

        # Static v3 on same test fold
        st_test_base = eval_cfg(data, STATIC_V3, te_s, te_e, *BASE_COST)
        st_test_stress = eval_cfg(data, STATIC_V3, te_s, te_e, *STRESS_COST)

        walk_eq_base *= 1.0 + (sel_test_base["ret"] / 100.0)
        walk_eq_stress *= 1.0 + (sel_test_stress["ret"] / 100.0)
        static_eq_base *= 1.0 + (st_test_base["ret"] / 100.0)
        static_eq_stress *= 1.0 + (st_test_stress["ret"] / 100.0)
        oracle_eq_base *= 1.0 + (oracle_base["ret"] / 100.0)
        oracle_eq_stress *= 1.0 + (oracle_stress["ret"] / 100.0)

        fold_rows.append(
            {
                "fold": fold["name"],
                "train_window": f"{fold['train_start']} -> {fold['train_end']}",
                "test_window": f"{fold['test_start']} -> {fold['test_end']}",
                "selected_cfg": json.dumps(selected_cfg, sort_keys=True),
                "selected_train_score": r6(train_score(selected_train)),
                "selected_train_ret": r6(selected_train["ret"]),
                "selected_train_pf": r6(selected_train["pf"]),
                "selected_test_ret_base": r6(sel_test_base["ret"]),
                "selected_test_pf_base": r6(sel_test_base["pf"]),
                "selected_test_ret_stress": r6(sel_test_stress["ret"]),
                "selected_test_pf_stress": r6(sel_test_stress["pf"]),
                "static_v3_test_ret_base": r6(st_test_base["ret"]),
                "static_v3_test_pf_base": r6(st_test_base["pf"]),
                "static_v3_test_ret_stress": r6(st_test_stress["ret"]),
                "static_v3_test_pf_stress": r6(st_test_stress["pf"]),
                "oracle_cfg": json.dumps(oracle_cfg, sort_keys=True),
                "oracle_test_ret_base": r6(oracle_base["ret"]),
                "oracle_test_pf_base": r6(oracle_base["pf"]),
                "oracle_test_ret_stress": r6(oracle_stress["ret"]),
                "oracle_test_pf_stress": r6(oracle_stress["pf"]),
            }
        )

    folds = pd.DataFrame(fold_rows)
    folds.to_csv(OUT_CSV, index=False)

    summary = {
        "symbols": sorted(data.keys()),
        "fold_count": int(len(folds)),
        "candidate_count": int(len(cands)),
        "walkforward": {
            "compound_ret_base": r6((walk_eq_base - 1.0) * 100.0),
            "compound_ret_stress": r6((walk_eq_stress - 1.0) * 100.0),
            "positive_folds_base": int((folds["selected_test_ret_base"] > 0).sum()),
            "positive_folds_stress": int((folds["selected_test_ret_stress"] > 0).sum()),
            "avg_fold_ret_base": r6(folds["selected_test_ret_base"].mean()),
            "avg_fold_ret_stress": r6(folds["selected_test_ret_stress"].mean()),
            "median_fold_ret_base": r6(folds["selected_test_ret_base"].median()),
            "median_fold_ret_stress": r6(folds["selected_test_ret_stress"].median()),
        },
        "static_v3": {
            "compound_ret_base": r6((static_eq_base - 1.0) * 100.0),
            "compound_ret_stress": r6((static_eq_stress - 1.0) * 100.0),
            "positive_folds_base": int((folds["static_v3_test_ret_base"] > 0).sum()),
            "positive_folds_stress": int((folds["static_v3_test_ret_stress"] > 0).sum()),
            "avg_fold_ret_base": r6(folds["static_v3_test_ret_base"].mean()),
            "avg_fold_ret_stress": r6(folds["static_v3_test_ret_stress"].mean()),
        },
        "oracle_upper_bound": {
            "compound_ret_base": r6((oracle_eq_base - 1.0) * 100.0),
            "compound_ret_stress": r6((oracle_eq_stress - 1.0) * 100.0),
            "avg_fold_ret_base": r6(folds["oracle_test_ret_base"].mean()),
            "avg_fold_ret_stress": r6(folds["oracle_test_ret_stress"].mean()),
        },
        "gaps": {
            "walkforward_vs_static_base": r6(((walk_eq_base - static_eq_base) * 100.0)),
            "walkforward_vs_static_stress": r6(((walk_eq_stress - static_eq_stress) * 100.0)),
            "oracle_minus_walkforward_base": r6(((oracle_eq_base - walk_eq_base) * 100.0)),
            "oracle_minus_walkforward_stress": r6(((oracle_eq_stress - walk_eq_stress) * 100.0)),
        },
        "files": {"fold_results": str(OUT_CSV)},
    }
    OUT_JSON.write_text(json.dumps(summary, indent=2))

    print("=== WALKFORWARD ROBUSTNESS REPORT ===")
    print(f"Symbols: {summary['symbols']}")
    print(f"Candidates per fold: {summary['candidate_count']}")
    print("\nWalkforward compound return:")
    print(
        f"  base={summary['walkforward']['compound_ret_base']}% "
        f"stress={summary['walkforward']['compound_ret_stress']}%"
    )
    print("Static v3 compound return:")
    print(
        f"  base={summary['static_v3']['compound_ret_base']}% "
        f"stress={summary['static_v3']['compound_ret_stress']}%"
    )
    print("Oracle upper bound compound return:")
    print(
        f"  base={summary['oracle_upper_bound']['compound_ret_base']}% "
        f"stress={summary['oracle_upper_bound']['compound_ret_stress']}%"
    )
    print("\nFold results:")
    print(folds.to_string(index=False))
    print(f"\nSaved: {OUT_CSV}")
    print(f"Saved: {OUT_JSON}")


if __name__ == "__main__":
    main()
