#!/usr/bin/env python3
"""Sweep long/short/bidirectional momentum family on a fixed liquid universe."""
from __future__ import annotations

import itertools
import json
import math
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

CACHE_DIR = Path("backtest_cache")
POOL = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT", "SOLUSDT", "UNIUSDT"]

OOS_START = pd.Timestamp("2025-12-01", tz="UTC")
OOS_END = pd.Timestamp("2026-02-08 00:00", tz="UTC")

BAD_HOURS = {0, 3, 4, 8, 9, 10, 14, 18, 20, 21}
MAX_HOLD = 96
ALLOC = 0.10

BASE_COST = (0.0004, 0.0003)
STRESS_COST = (0.0006, 0.0005)

OUT_CSV = Path("strategy_lab/directional_momentum_family_sweep.csv")
OUT_JSON = Path("strategy_lab/directional_momentum_family_sweep_summary.json")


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


def run_symbol(df: pd.DataFrame, cfg: dict, fee: float, slip: float) -> List[Tuple[pd.Timestamp, float]]:
    d = df[(df.index >= OOS_START) & (df.index <= OOS_END)]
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
            if t.hour in BAD_HOURS:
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
        "wr": (100.0 * len(wins) / len(rets)) if rets else 0.0,
        "dd": dd,
    }


def eval_cfg(data: Dict[str, pd.DataFrame], cfg: dict, fee: float, slip: float) -> dict:
    stats = []
    for sym in data:
        rets = run_symbol(data[sym], cfg, fee, slip)
        stats.append(summarize(rets))
    arr = pd.DataFrame(stats)
    return {
        "trades": int(arr["trades"].sum()),
        "ret": float(arr["ret"].mean()),
        "pf": float(arr["pf"].mean()),
        "wr": float(arr["wr"].mean()),
        "dd": float(arr["dd"].mean()),
    }


def score(o: dict, s: dict) -> float:
    penalty = 0.0
    if o["trades"] < 200:
        penalty += (200 - o["trades"]) * 0.015
    if o["pf"] < 1.0:
        penalty += (1.0 - o["pf"]) * 12.0
    if s["pf"] < 1.0:
        penalty += (1.0 - s["pf"]) * 10.0
    return (
        o["ret"]
        + (o["pf"] - 1.0) * 8.0
        + s["ret"] * 0.8
        + (s["pf"] - 1.0) * 5.0
        - 0.4 * o["dd"]
        - penalty
    )


def main() -> None:
    data = load_data()
    if len(data) < 4:
        raise RuntimeError(f"Need >=4 symbols, got {sorted(data.keys())}")

    rows = []
    for direction, ret, vol, sl, tp in itertools.product(
        ["short", "long", "both"],
        [0.008, 0.010, 0.012],
        [0.4, 0.6, 0.8],
        [1.0, 1.2],
        [1.8, 2.0],
    ):
        cfg = {
            "direction": direction,
            "ret": ret,
            "vol": vol,
            "sl": sl,
            "tp": tp,
            "max_day": 1,
        }
        o = eval_cfg(data, cfg, *BASE_COST)
        s = eval_cfg(data, cfg, *STRESS_COST)
        sc = score(o, s)

        rows.append(
            {
                "cfg": json.dumps(cfg, sort_keys=True),
                "direction": direction,
                "ret_thr": ret,
                "vol_thr": vol,
                "sl": sl,
                "tp": tp,
                "oos_trades": o["trades"],
                "oos_ret": r6(o["ret"]),
                "oos_pf": r6(o["pf"]),
                "oos_wr": r6(o["wr"]),
                "oos_dd": r6(o["dd"]),
                "stress_ret": r6(s["ret"]),
                "stress_pf": r6(s["pf"]),
                "score": r6(sc),
            }
        )

    out = pd.DataFrame(rows).sort_values(["score", "oos_ret", "oos_pf"], ascending=False)
    out.to_csv(OUT_CSV, index=False)

    top = out.iloc[0].to_dict()
    direction_table = (
        out.groupby("direction", as_index=False)
        .agg(
            avg_score=("score", "mean"),
            avg_oos_ret=("oos_ret", "mean"),
            avg_oos_pf=("oos_pf", "mean"),
            best_oos_ret=("oos_ret", "max"),
            best_score=("score", "max"),
        )
        .sort_values("avg_score", ascending=False)
    )

    summary = {
        "symbols": sorted(data.keys()),
        "oos_window": {"start": str(OOS_START), "end": str(OOS_END)},
        "top_result": {
            "cfg": json.loads(top["cfg"]),
            "oos": {
                "trades": int(top["oos_trades"]),
                "ret": r6(top["oos_ret"]),
                "pf": r6(top["oos_pf"]),
                "wr": r6(top["oos_wr"]),
                "dd": r6(top["oos_dd"]),
            },
            "stress": {"ret": r6(top["stress_ret"]), "pf": r6(top["stress_pf"])},
            "score": r6(top["score"]),
        },
        "direction_table": direction_table.to_dict(orient="records"),
        "files": {"sweep": str(OUT_CSV)},
    }
    OUT_JSON.write_text(json.dumps(summary, indent=2))

    print("=== DIRECTIONAL MOMENTUM FAMILY SWEEP ===")
    print(f"Symbols: {sorted(data.keys())}")
    print(f"Top cfg: {summary['top_result']['cfg']}")
    print(f"Top OOS ret/pf: {summary['top_result']['oos']['ret']} / {summary['top_result']['oos']['pf']}")
    print(f"Top stress ret/pf: {summary['top_result']['stress']['ret']} / {summary['top_result']['stress']['pf']}")
    print("\nDirection summary:")
    print(direction_table.to_string(index=False))
    print("\nTop 12:")
    print(out.head(12).to_string(index=False))
    print(f"\nSaved: {OUT_CSV}")
    print(f"Saved: {OUT_JSON}")


if __name__ == "__main__":
    main()
