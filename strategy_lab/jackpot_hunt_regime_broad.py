#!/usr/bin/env python3
"""Broader-universe regime-adaptive hunt with walk-forward validation."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

CACHE_DIR = Path("backtest_cache")
BTC_PATH = Path("data/cache/BTCUSDT_15m.parquet")

OUT_STAGE1 = Path("strategy_lab/jackpot_stage1_candidates.csv")
OUT_FOLDS = Path("strategy_lab/jackpot_walkforward_folds.csv")
OUT_SUMMARY = Path("strategy_lab/jackpot_hunt_summary.json")
OUT_RECOMMENDED = Path("strategy_lab/jackpot_recommended_profile.json")

BASE_COST = (0.0004, 0.0003)
STRESS_COST = (0.0006, 0.0005)
ALLOC = 0.10
MAX_HOLD = 96
BAD_HOURS = {0, 3, 4, 8, 9, 10, 14, 18, 20, 21}

GLOBAL_TRAIN_START = pd.Timestamp("2025-08-01", tz="UTC")
GLOBAL_TRAIN_END = pd.Timestamp("2025-11-30 23:45", tz="UTC")
GLOBAL_OOS_START = pd.Timestamp("2025-12-01", tz="UTC")
GLOBAL_OOS_END = pd.Timestamp("2026-02-08 00:00", tz="UTC")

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

STATIC_V3 = {
    "policy": "always_short",
    "regime_col": "reg_ema",
    "ret": 0.012,
    "vol": 0.8,
    "sl": 1.2,
    "tp": 2.0,
    "max_day": 1,
    "hours": "avoid_bad",
    "n_symbols": 4,
}
STATIC_V3_UNIVERSE = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]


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


def load_btc_regimes() -> pd.DataFrame:
    btc = pd.read_parquet(BTC_PATH)
    if "timestamp" in btc.columns:
        btc["timestamp"] = pd.to_datetime(btc["timestamp"], utc=True, errors="coerce")
        btc = btc.set_index("timestamp")
    elif isinstance(btc.index, pd.DatetimeIndex):
        btc.index = pd.to_datetime(btc.index, utc=True, errors="coerce")
    else:
        raise RuntimeError("BTC parquet has unsupported time index")

    btc = btc[["close"]].dropna().sort_index()
    btc["ema200"] = ema(btc["close"], 200)
    btc["ret96"] = btc["close"].pct_change(96)

    btc["reg_ema"] = np.where(btc["close"] > btc["ema200"], 1, -1)
    btc["reg_ema_ret"] = np.select(
        [
            (btc["close"] > btc["ema200"]) & (btc["ret96"] > 0),
            (btc["close"] < btc["ema200"]) & (btc["ret96"] < 0),
        ],
        [1, -1],
        default=0,
    )
    return btc[["reg_ema", "reg_ema_ret"]]


def load_data() -> Dict[str, pd.DataFrame]:
    regimes = load_btc_regimes()
    out: Dict[str, pd.DataFrame] = {}

    for p in sorted(CACHE_DIR.glob("*_15m_*.parquet")):
        sym = p.name.split("_15m_")[0]
        df = pd.read_parquet(p)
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

        df = df.join(regimes, how="left")
        df[["reg_ema", "reg_ema_ret"]] = df[["reg_ema", "reg_ema_ret"]].ffill().bfill()

        df = df.replace([np.inf, -np.inf], np.nan).dropna()
        if len(df) >= 700:
            out[sym] = df
    return out


def ts(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz="UTC")


def allow_hour(h: int, mode: str) -> bool:
    if mode == "all":
        return True
    if mode == "avoid_bad":
        return h not in BAD_HOURS
    if mode == "eu_us":
        return 7 <= h <= 22
    return True


def allow_direction(policy: str, regime: int) -> Tuple[bool, bool]:
    if policy == "always_short":
        return False, True
    if policy == "short_bear":
        return False, regime == -1
    if policy == "short_bear_long_bull":
        return regime == 1, regime == -1
    return False, False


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
            if not allow_hour(t.hour, cfg["hours"]):
                continue

            day = t.date().isoformat()
            if day_count.get(day, 0) >= cfg["max_day"]:
                continue

            regime = int(r[cfg["regime_col"]]) if cfg["policy"] != "always_short" else -1
            allow_long, allow_short = allow_direction(cfg["policy"], regime)

            long_sig = (r.ret12 >= cfg["ret"]) and (r.vol_z >= cfg["vol"]) and (r.close > r.ema50)
            short_sig = (r.ret12 <= -cfg["ret"]) and (r.vol_z >= cfg["vol"]) and (r.close < r.ema50)

            sig = 0
            if allow_long and long_sig:
                sig = 1
            elif allow_short and short_sig:
                sig = -1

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
        "ret": (eq - 1.0) * 100.0,
        "pf": pf,
        "wr": 100.0 * len(wins) / len(rets),
        "dd": dd,
    }


def cfg_key(cfg: dict) -> Tuple:
    return (
        cfg["policy"],
        cfg["regime_col"],
        cfg["ret"],
        cfg["vol"],
        cfg["sl"],
        cfg["tp"],
        cfg["max_day"],
        cfg["hours"],
        cfg["n_symbols"],
    )


def eval_cfg(
    data: Dict[str, pd.DataFrame],
    universe: List[str],
    cfg: dict,
    start: pd.Timestamp,
    end: pd.Timestamp,
    fee: float,
    slip: float,
    cache: Dict[Tuple, dict],
) -> dict:
    key = (tuple(sorted(universe)), cfg_key(cfg), int(start.value), int(end.value), fee, slip)
    if key in cache:
        return cache[key]

    stats = []
    for s in universe:
        rets = run_symbol(data[s], cfg, start, end, fee, slip)
        stats.append(summarize(rets))

    if not stats:
        out = {"trades": 0, "ret": 0.0, "pf": 0.0, "wr": 0.0, "dd": 0.0}
    else:
        arr = pd.DataFrame(stats)
        out = {
            "trades": int(arr["trades"].sum()),
            "ret": float(arr["ret"].mean()),
            "pf": float(arr["pf"].mean()),
            "wr": float(arr["wr"].mean()),
            "dd": float(arr["dd"].mean()),
        }
    cache[key] = out
    return out


def train_score(m: dict, n_symbols: int) -> float:
    min_trades = n_symbols * 18
    penalty = 0.0
    if m["trades"] < min_trades:
        penalty += (min_trades - m["trades"]) * 0.03
    if m["pf"] < 1.0:
        penalty += (1.0 - m["pf"]) * 12.0
    return m["ret"] + (m["pf"] - 1.0) * 10.0 - 0.45 * m["dd"] - penalty


def metric_row(prefix: str, m: dict) -> Dict[str, float]:
    return {
        f"{prefix}_trades": int(m["trades"]),
        f"{prefix}_ret": r6(m["ret"]),
        f"{prefix}_pf": r6(m["pf"]),
        f"{prefix}_wr": r6(m["wr"]),
        f"{prefix}_dd": r6(m["dd"]),
    }


def build_candidates() -> List[dict]:
    out = []
    for n in [8, 12]:
        # always-short baseline candidates (regime column irrelevant, keep one value for key stability)
        for ret in [0.010, 0.012]:
            for vol in [0.6, 0.8]:
                for tp in [2.0, 2.4]:
                    out.append(
                        {
                            "policy": "always_short",
                            "regime_col": "reg_ema",
                            "ret": ret,
                            "vol": vol,
                            "sl": 1.2,
                            "tp": tp,
                            "max_day": 1,
                            "hours": "avoid_bad",
                            "n_symbols": n,
                        }
                    )

        for policy in ["short_bear", "short_bear_long_bull"]:
            for regime_col in ["reg_ema", "reg_ema_ret"]:
                for ret in [0.010, 0.012]:
                    for vol in [0.6, 0.8]:
                        for tp in [2.0, 2.4]:
                            out.append(
                                {
                                    "policy": policy,
                                    "regime_col": regime_col,
                                    "ret": ret,
                                    "vol": vol,
                                    "sl": 1.2,
                                    "tp": tp,
                                    "max_day": 1,
                                    "hours": "avoid_bad",
                                    "n_symbols": n,
                                }
                            )
    return out


def top_liquid_symbols(
    data: Dict[str, pd.DataFrame], start: pd.Timestamp, end: pd.Timestamp, n: int
) -> List[str]:
    rows = []
    for sym, df in data.items():
        d = df[(df.index >= start) & (df.index <= end)]
        if len(d) < 300:
            continue
        dv = (d["close"] * d["volume"]).dropna()
        if len(dv) < 300:
            continue
        rows.append((sym, float(dv.median())))
    rows.sort(key=lambda x: x[1], reverse=True)
    return [x[0] for x in rows[:n]]


def main() -> None:
    data = load_data()
    if len(data) < 12:
        raise RuntimeError(f"Need >=12 symbols, got {len(data)}")

    cands = build_candidates()
    eval_cache: Dict[Tuple, dict] = {}

    # Stage 1: shortlist by global train
    liq_cache_global = {
        n: top_liquid_symbols(data, GLOBAL_TRAIN_START, GLOBAL_TRAIN_END, n) for n in [8, 12]
    }
    stage_rows = []
    for cfg in cands:
        universe = liq_cache_global[cfg["n_symbols"]]
        tr = eval_cfg(
            data, universe, cfg, GLOBAL_TRAIN_START, GLOBAL_TRAIN_END, *BASE_COST, cache=eval_cache
        )
        oos = eval_cfg(
            data, universe, cfg, GLOBAL_OOS_START, GLOBAL_OOS_END, *BASE_COST, cache=eval_cache
        )
        stress = eval_cfg(
            data, universe, cfg, GLOBAL_OOS_START, GLOBAL_OOS_END, *STRESS_COST, cache=eval_cache
        )
        row = {
            "cfg": json.dumps(cfg, sort_keys=True),
            "universe": ",".join(universe),
            "train_score": r6(train_score(tr, cfg["n_symbols"])),
            **metric_row("train", tr),
            **metric_row("oos", oos),
            "stress_ret": r6(stress["ret"]),
            "stress_pf": r6(stress["pf"]),
        }
        stage_rows.append(row)

    stage_df = pd.DataFrame(stage_rows).sort_values(["train_score", "oos_ret"], ascending=False)
    stage_df.to_csv(OUT_STAGE1, index=False)

    top_k = 12
    shortlisted = [json.loads(x) for x in stage_df.head(top_k)["cfg"].tolist()]

    # Walk-forward on shortlisted only
    fold_rows = []
    walk_eq_base = 1.0
    walk_eq_stress = 1.0
    static_eq_base = 1.0
    static_eq_stress = 1.0
    oracle_eq_base = 1.0
    oracle_eq_stress = 1.0
    selected_counter: Dict[str, int] = {}

    for fold in FOLDS:
        tr_s, tr_e = ts(fold["train_start"]), ts(fold["train_end"])
        te_s, te_e = ts(fold["test_start"]), ts(fold["test_end"])

        liq_cache_fold = {
            n: top_liquid_symbols(data, tr_s, tr_e, n) for n in sorted({c["n_symbols"] for c in shortlisted})
        }

        scored = []
        for cfg in shortlisted:
            universe = liq_cache_fold[cfg["n_symbols"]]
            train_m = eval_cfg(data, universe, cfg, tr_s, tr_e, *BASE_COST, cache=eval_cache)
            test_base = eval_cfg(data, universe, cfg, te_s, te_e, *BASE_COST, cache=eval_cache)
            scored.append(
                {
                    "cfg": cfg,
                    "universe": universe,
                    "train": train_m,
                    "train_score": train_score(train_m, cfg["n_symbols"]),
                    "test_base": test_base,
                }
            )

        scored.sort(key=lambda x: x["train_score"], reverse=True)
        selected = scored[0]
        selected_cfg = selected["cfg"]
        selected_uni = selected["universe"]
        selected_train = selected["train"]
        selected_test_base = selected["test_base"]
        selected_test_stress = eval_cfg(
            data, selected_uni, selected_cfg, te_s, te_e, *STRESS_COST, cache=eval_cache
        )

        oracle = max(scored, key=lambda x: x["test_base"]["ret"])
        oracle_cfg = oracle["cfg"]
        oracle_uni = oracle["universe"]
        oracle_test_base = oracle["test_base"]
        oracle_test_stress = eval_cfg(
            data, oracle_uni, oracle_cfg, te_s, te_e, *STRESS_COST, cache=eval_cache
        )

        v3_uni = [s for s in STATIC_V3_UNIVERSE if s in data]
        v3_test_base = eval_cfg(data, v3_uni, STATIC_V3, te_s, te_e, *BASE_COST, cache=eval_cache)
        v3_test_stress = eval_cfg(
            data, v3_uni, STATIC_V3, te_s, te_e, *STRESS_COST, cache=eval_cache
        )

        walk_eq_base *= 1.0 + selected_test_base["ret"] / 100.0
        walk_eq_stress *= 1.0 + selected_test_stress["ret"] / 100.0
        static_eq_base *= 1.0 + v3_test_base["ret"] / 100.0
        static_eq_stress *= 1.0 + v3_test_stress["ret"] / 100.0
        oracle_eq_base *= 1.0 + oracle_test_base["ret"] / 100.0
        oracle_eq_stress *= 1.0 + oracle_test_stress["ret"] / 100.0

        sel_key = json.dumps(selected_cfg, sort_keys=True)
        selected_counter[sel_key] = selected_counter.get(sel_key, 0) + 1

        fold_rows.append(
            {
                "fold": fold["name"],
                "train_window": f"{fold['train_start']} -> {fold['train_end']}",
                "test_window": f"{fold['test_start']} -> {fold['test_end']}",
                "selected_cfg": sel_key,
                "selected_universe": ",".join(selected_uni),
                "selected_train_score": r6(selected["train_score"]),
                **metric_row("selected_train", selected_train),
                **metric_row("selected_test_base", selected_test_base),
                "selected_test_stress_ret": r6(selected_test_stress["ret"]),
                "selected_test_stress_pf": r6(selected_test_stress["pf"]),
                "v3_test_base_ret": r6(v3_test_base["ret"]),
                "v3_test_base_pf": r6(v3_test_base["pf"]),
                "v3_test_stress_ret": r6(v3_test_stress["ret"]),
                "v3_test_stress_pf": r6(v3_test_stress["pf"]),
                "oracle_cfg": json.dumps(oracle_cfg, sort_keys=True),
                "oracle_universe": ",".join(oracle_uni),
                "oracle_test_base_ret": r6(oracle_test_base["ret"]),
                "oracle_test_base_pf": r6(oracle_test_base["pf"]),
                "oracle_test_stress_ret": r6(oracle_test_stress["ret"]),
                "oracle_test_stress_pf": r6(oracle_test_stress["pf"]),
            }
        )

    folds = pd.DataFrame(fold_rows)
    folds.to_csv(OUT_FOLDS, index=False)

    summary = {
        "symbols_loaded": int(len(data)),
        "candidate_count_stage1": int(len(cands)),
        "shortlist_count": int(len(shortlisted)),
        "stage1_best_train": json.loads(stage_df.iloc[0]["cfg"]),
        "walkforward": {
            "compound_ret_base": r6((walk_eq_base - 1.0) * 100.0),
            "compound_ret_stress": r6((walk_eq_stress - 1.0) * 100.0),
            "positive_folds_base": int((folds["selected_test_base_ret"] > 0).sum()),
            "positive_folds_stress": int((folds["selected_test_stress_ret"] > 0).sum()),
            "avg_fold_ret_base": r6(folds["selected_test_base_ret"].mean()),
            "avg_fold_ret_stress": r6(folds["selected_test_stress_ret"].mean()),
        },
        "static_v3": {
            "compound_ret_base": r6((static_eq_base - 1.0) * 100.0),
            "compound_ret_stress": r6((static_eq_stress - 1.0) * 100.0),
            "avg_fold_ret_base": r6(folds["v3_test_base_ret"].mean()),
            "avg_fold_ret_stress": r6(folds["v3_test_stress_ret"].mean()),
        },
        "oracle_upper_bound": {
            "compound_ret_base": r6((oracle_eq_base - 1.0) * 100.0),
            "compound_ret_stress": r6((oracle_eq_stress - 1.0) * 100.0),
            "avg_fold_ret_base": r6(folds["oracle_test_base_ret"].mean()),
            "avg_fold_ret_stress": r6(folds["oracle_test_stress_ret"].mean()),
        },
        "gaps": {
            "walkforward_vs_v3_base": r6((walk_eq_base - static_eq_base) * 100.0),
            "walkforward_vs_v3_stress": r6((walk_eq_stress - static_eq_stress) * 100.0),
            "oracle_minus_walkforward_base": r6((oracle_eq_base - walk_eq_base) * 100.0),
            "oracle_minus_walkforward_stress": r6((oracle_eq_stress - walk_eq_stress) * 100.0),
        },
        "money_examples": {
            "walkforward_base_on_50": r6(50.0 * (walk_eq_base - 1.0)),
            "walkforward_stress_on_50": r6(50.0 * (walk_eq_stress - 1.0)),
            "v3_base_on_50": r6(50.0 * (static_eq_base - 1.0)),
            "v3_stress_on_50": r6(50.0 * (static_eq_stress - 1.0)),
        },
        "selection_frequency": [
            {"cfg": k, "folds_selected": v}
            for k, v in sorted(selected_counter.items(), key=lambda x: x[1], reverse=True)
        ],
        "files": {
            "stage1": str(OUT_STAGE1),
            "folds": str(OUT_FOLDS),
        },
    }
    OUT_SUMMARY.write_text(json.dumps(summary, indent=2))

    # Save the most frequently selected config as practical recommendation.
    if summary["selection_frequency"]:
        rec_cfg = json.loads(summary["selection_frequency"][0]["cfg"])
        rec = {
            "name": "jackpot_regime_candidate_v1",
            "objective": "maximize robust fold-level returns with broad liquid universe and regime-aware directions",
            "config": rec_cfg,
            "notes": [
                "Selected by most fold wins in walk-forward shortlist test.",
                "Use only after additional forward-paper validation.",
            ],
        }
        OUT_RECOMMENDED.write_text(json.dumps(rec, indent=2))

    print("=== JACKPOT HUNT (BROAD + REGIME) ===")
    print(f"Symbols loaded: {len(data)}")
    print(f"Stage1 candidates: {len(cands)}; shortlist: {len(shortlisted)}")
    print(
        f"Walkforward compound ret base/stress: "
        f"{summary['walkforward']['compound_ret_base']}% / {summary['walkforward']['compound_ret_stress']}%"
    )
    print(
        f"Static v3 compound ret base/stress: "
        f"{summary['static_v3']['compound_ret_base']}% / {summary['static_v3']['compound_ret_stress']}%"
    )
    print(
        f"Oracle compound ret base/stress: "
        f"{summary['oracle_upper_bound']['compound_ret_base']}% / {summary['oracle_upper_bound']['compound_ret_stress']}%"
    )
    print(
        f"$50 walkforward base/stress: "
        f"${summary['money_examples']['walkforward_base_on_50']} / ${summary['money_examples']['walkforward_stress_on_50']}"
    )
    print(
        f"$50 v3 base/stress: "
        f"${summary['money_examples']['v3_base_on_50']} / ${summary['money_examples']['v3_stress_on_50']}"
    )
    print("\nTop 10 stage1 by train score:")
    print(stage_df.head(10).to_string(index=False))
    print("\nFold results:")
    print(folds.to_string(index=False))
    print(f"\nSaved: {OUT_STAGE1}")
    print(f"Saved: {OUT_FOLDS}")
    print(f"Saved: {OUT_SUMMARY}")
    if OUT_RECOMMENDED.exists():
        print(f"Saved: {OUT_RECOMMENDED}")


if __name__ == "__main__":
    main()
