#!/usr/bin/env python3
"""A/B test: 15m baseline vs 15m+1m entry confirmation.

Uses:
- 15m data from `backtest_cache` via strategy_lab.profitable_strategy_hunt_targeted
- 1m data from `data/cache/*_1m_scalper.parquet`

The 1m overlay rule tested here:
- Signal still comes from 15m bar close (same as baseline)
- Entry bar is the next 15m block
- Enter at first bearish 1m candle close within N minutes (short-only setup)
- If `strict=False`, fallback to next 15m open when no bearish 1m appears
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import strategy_lab.profitable_strategy_hunt_targeted as t


def normalize_index(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    idx = pd.to_datetime(out.index, errors="coerce")
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_convert(None)
    out.index = idx
    out = out[~out.index.isna()].sort_index()
    return out


def load_profile(profile_path: Path) -> Dict:
    profile = json.loads(profile_path.read_text())
    cfg = {
        "kind": profile["signals"]["kind"],
        "hours": profile["execution"]["hour_filter"],
        "max_day": profile["risk"]["max_trades_per_symbol_per_day"],
        "ret": profile["signals"]["ret_12_threshold"],
        "vol": profile["signals"]["volume_z_threshold"],
        "sl": profile["risk"]["sl_atr_multiplier"],
        "tp": profile["risk"]["tp_atr_multiplier"],
    }
    return {"raw": profile, "cfg": cfg}


def load_15m_data() -> Dict[str, pd.DataFrame]:
    return {sym: normalize_index(df) for sym, df in t.load_data().items()}


def load_1m_scalper(symbol: str) -> Optional[pd.DataFrame]:
    p = Path("data/cache") / f"{symbol}_1m_scalper.parquet"
    if not p.exists():
        return None
    df = pd.read_parquet(p)
    if not isinstance(df.index, pd.DatetimeIndex):
        if "timestamp" not in df.columns:
            return None
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
        df = df.set_index("timestamp")
    df = normalize_index(df)
    required = ["open", "high", "low", "close", "volume"]
    if not all(c in df.columns for c in required):
        return None
    return df[required].dropna()


def run_symbol_overlay(
    df15: pd.DataFrame,
    df1: pd.DataFrame,
    cfg: Dict,
    st: pd.Timestamp,
    en: pd.Timestamp,
    confirm_minutes: int,
    strict: bool,
) -> List[Tuple[pd.Timestamp, float]]:
    d = df15[(df15.index >= st) & (df15.index <= en)]
    if len(d) < 260:
        return []

    pos = 0
    entry_price = 0.0
    entry_i = 0
    rets: List[Tuple[pd.Timestamp, float]] = []
    day_count: Dict[str, int] = {}

    for i in range(220, len(d) - 1):
        ts = d.index[i]
        r = d.iloc[i]
        n = d.iloc[i + 1]

        if pos == 0:
            if not t.allow_hour(ts.hour, cfg["hours"]):
                continue

            day = ts.date().isoformat()
            if day_count.get(day, 0) >= cfg["max_day"]:
                continue

            if t.sig(r, cfg) == 0:
                continue

            # Signal is on 15m close; inspect next-15m micro window for entry.
            entry_ts = d.index[i + 1]
            win_end = entry_ts + pd.Timedelta(minutes=confirm_minutes)
            w = df1[(df1.index >= entry_ts) & (df1.index < win_end)]
            if len(w) == 0:
                continue

            bearish = w[w["close"] < w["open"]]
            if len(bearish) > 0:
                micro_entry = float(bearish.iloc[0]["close"])
            else:
                if strict:
                    continue
                micro_entry = float(n.open)

            entry_price = micro_entry * (1 - t.SLIP)
            pos = -1
            entry_i = i + 1
            day_count[day] = day_count.get(day, 0) + 1
            continue

        bars = i - entry_i
        a = float(r.atr)
        if not math.isfinite(a) or a <= 0:
            a = float(r.close) * 0.01

        sl = entry_price + cfg["sl"] * a
        tp = entry_price - cfg["tp"] * a
        hsl = float(r.high) >= sl
        htp = float(r.low) <= tp
        tmo = bars >= t.MAX_HOLD

        if hsl and htp:
            exit_raw = sl
        elif hsl:
            exit_raw = sl
        elif htp:
            exit_raw = tp
        elif tmo:
            exit_raw = float(n.open)
        else:
            continue

        exit_price = exit_raw * (1 + t.SLIP)
        gross = (entry_price / exit_price) - 1
        net = gross - 2 * t.FEE
        rets.append((ts, net))
        pos = 0

    return rets


def aggregate(stats: List[Dict]) -> Dict:
    return {
        "symbols": len(stats),
        "trades": int(sum(x["trades"] for x in stats)),
        "ret": float(np.mean([x["ret"] for x in stats])),
        "pf": float(np.mean([x["pf"] for x in stats])),
        "wr": float(np.mean([x["wr"] for x in stats])),
        "dd": float(np.mean([x["dd"] for x in stats])),
    }


def eval_basket(
    symbols: List[str],
    data_15m: Dict[str, pd.DataFrame],
    data_1m: Dict[str, pd.DataFrame],
    cfg: Dict,
    st: pd.Timestamp,
    en: pd.Timestamp,
    mode: str,
    confirm_minutes: int = 1,
    strict: bool = True,
) -> Tuple[Dict, Dict[str, Dict]]:
    per: Dict[str, Dict] = {}
    sstats: List[Dict] = []
    for sym in symbols:
        if mode == "baseline":
            rets = t.run_symbol(data_15m[sym], cfg, st, en)
        else:
            rets = run_symbol_overlay(
                data_15m[sym], data_1m[sym], cfg, st, en, confirm_minutes, strict
            )
        sm = t.summarize(rets)
        sm = {k: float(v) for k, v in sm.items()}
        per[sym] = sm
        sstats.append(sm)
    return aggregate(sstats), per


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--profile",
        default="strategy_lab/recommended_strategy_money_v5_jackpot.json",
        help="Profile JSON path",
    )
    args = parser.parse_args()

    profile_path = Path(args.profile)
    loaded = load_profile(profile_path)
    profile = loaded["raw"]
    cfg = loaded["cfg"]

    t.FEE = float(profile["execution"]["assumed_fee_per_side"])
    t.SLIP = float(profile["execution"]["assumed_slippage_per_side"])
    t.ALLOC = float(profile["risk"]["position_fraction"])

    data_15m = load_15m_data()
    data_1m: Dict[str, pd.DataFrame] = {}
    for sym in data_15m.keys():
        d1 = load_1m_scalper(sym)
        if d1 is not None and len(d1) > 1000:
            data_1m[sym] = d1

    broad = sorted([s for s in data_1m.keys() if s in data_15m])
    v5_intersection = [s for s in profile["universe"] if s in broad]
    if not broad:
        raise RuntimeError("No symbols with both 15m and 1m data.")

    starts = [data_1m[s].index.min() for s in broad]
    ends = [data_1m[s].index.max() for s in broad]
    st = max(pd.Timestamp("2025-12-01 00:00:00"), min(starts))
    en = min(pd.Timestamp("2026-02-08 00:00:00"), max(ends))

    rows = []

    # Baseline
    b_agg, _ = eval_basket(broad, data_15m, data_1m, cfg, st, en, mode="baseline")
    rows.append({"basket": "broad", "mode": "baseline", "cm": 0, "strict": None, **b_agg})
    if v5_intersection:
        v_agg, _ = eval_basket(
            v5_intersection, data_15m, data_1m, cfg, st, en, mode="baseline"
        )
        rows.append({"basket": "v5", "mode": "baseline", "cm": 0, "strict": None, **v_agg})

    # Overlay sweep
    for cm in [1, 3, 5, 10, 15]:
        for strict in [True, False]:
            ob_agg, _ = eval_basket(
                broad, data_15m, data_1m, cfg, st, en, mode="overlay", confirm_minutes=cm, strict=strict
            )
            rows.append(
                {"basket": "broad", "mode": "overlay", "cm": cm, "strict": strict, **ob_agg}
            )

            if v5_intersection:
                ov_agg, _ = eval_basket(
                    v5_intersection,
                    data_15m,
                    data_1m,
                    cfg,
                    st,
                    en,
                    mode="overlay",
                    confirm_minutes=cm,
                    strict=strict,
                )
                rows.append(
                    {"basket": "v5", "mode": "overlay", "cm": cm, "strict": strict, **ov_agg}
                )

    out_df = pd.DataFrame(rows)
    out_csv = Path("strategy_lab/v5_1m_overlay_sweep.csv")
    out_df.to_csv(out_csv, index=False)

    report = {
        "profile": profile["name"],
        "window": {
            "start": str(st),
            "end": str(en),
            "note": "Limited by locally available 1m cache in data/cache.",
        },
        "config": cfg,
        "cost_model": {"fee_per_side": t.FEE, "slip_per_side": t.SLIP, "alloc": t.ALLOC},
        "universes": {
            "v5_universe": profile["universe"],
            "v5_with_1m": v5_intersection,
            "broad_with_1m": broad,
        },
    }
    out_json = Path("strategy_lab/v5_1m_overlay_sweep_report.json")
    out_json.write_text(json.dumps(report, indent=2))

    print("Saved:", out_csv)
    print("Saved:", out_json)
    print("\nBROAD (sorted by ret):")
    print(out_df[out_df["basket"] == "broad"].sort_values("ret", ascending=False).to_string(index=False))
    if v5_intersection:
        print("\nV5 INTERSECTION (sorted by ret):")
        print(out_df[out_df["basket"] == "v5"].sort_values("ret", ascending=False).to_string(index=False))


if __name__ == "__main__":
    main()
