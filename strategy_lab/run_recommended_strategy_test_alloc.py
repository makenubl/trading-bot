#!/usr/bin/env python3
"""Run recommended strategy validation including position fraction from profile."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import strategy_lab.profitable_strategy_hunt_targeted as t

DEFAULT_PROFILE = Path("strategy_lab/recommended_strategy_money_v4_sizing.json")


def rounded(d: Dict) -> Dict:
    out = {}
    for k, v in d.items():
        out[k] = round(v, 6) if isinstance(v, float) else v
    return out


def eval_period(data: Dict[str, pd.DataFrame], cfg: Dict, start: str, end: str, fee: float, slip: float) -> Dict:
    t.FEE = fee
    t.SLIP = slip
    return t.eval_cfg(data, cfg, pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC"))


def symbol_breakdown(
    data: Dict[str, pd.DataFrame], cfg: Dict, start: str, end: str, fee: float, slip: float
) -> pd.DataFrame:
    t.FEE = fee
    t.SLIP = slip
    st = pd.Timestamp(start, tz="UTC")
    en = pd.Timestamp(end, tz="UTC")
    rows: List[Dict] = []
    for sym, df in data.items():
        rets = t.run_symbol(df, cfg, st, en)
        s = t.summarize(rets)
        rows.append(
            {
                "symbol": sym,
                "trades": s["trades"],
                "ret_pct": round(s["ret"], 6),
                "pf": round(s["pf"], 6),
                "win_rate_pct": round(s["wr"], 6),
                "max_dd_pct": round(s["dd"], 6),
            }
        )
    return pd.DataFrame(rows).sort_values(["ret_pct", "pf"], ascending=False)


def main() -> None:
    profile_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PROFILE
    if not profile_path.exists():
        raise FileNotFoundError(f"Profile not found: {profile_path}")

    profile = json.loads(profile_path.read_text())
    stem = profile_path.stem
    out_json = Path(f"strategy_lab/{stem}_test_report.json")
    out_sym = Path(f"strategy_lab/{stem}_symbol_breakdown.csv")

    cfg = {
        "kind": profile["signals"]["kind"],
        "hours": profile["execution"]["hour_filter"],
        "max_day": profile["risk"]["max_trades_per_symbol_per_day"],
        "ret": profile["signals"]["ret_12_threshold"],
        "vol": profile["signals"]["volume_z_threshold"],
        "sl": profile["risk"]["sl_atr_multiplier"],
        "tp": profile["risk"]["tp_atr_multiplier"],
    }

    t.ALLOC = float(profile["risk"]["position_fraction"])

    all_data = t.load_data()
    universe = [s for s in profile["universe"] if s in all_data]
    if len(universe) < 3:
        raise RuntimeError(f"Insufficient symbols available from profile: {universe}")
    data = {s: all_data[s] for s in universe}

    is_start = "2025-08-01"
    is_end = "2025-11-30 23:45"
    oos_start = "2025-12-01"
    oos_end = "2026-02-08 00:00"

    base = (0.0004, 0.0003)
    stress = (0.0006, 0.0005)

    report = {
        "profile": profile["name"],
        "alloc": t.ALLOC,
        "universe_used": universe,
        "config": cfg,
        "is_base": rounded(eval_period(data, cfg, is_start, is_end, *base)),
        "oos_base": rounded(eval_period(data, cfg, oos_start, oos_end, *base)),
        "oos_stress": rounded(eval_period(data, cfg, oos_start, oos_end, *stress)),
    }

    sym = symbol_breakdown(data, cfg, oos_start, oos_end, *base)
    report["oos_positive_symbols"] = int((sym["ret_pct"] > 0).sum())
    report["oos_negative_symbols"] = int((sym["ret_pct"] <= 0).sum())
    report["money_on_50_base_usd"] = round(50.0 * report["oos_base"]["ret"] / 100.0, 6)
    report["money_on_50_stress_usd"] = round(50.0 * report["oos_stress"]["ret"] / 100.0, 6)

    out_json.write_text(json.dumps(report, indent=2))
    sym.to_csv(out_sym, index=False)

    print("=== RECOMMENDED STRATEGY TEST (WITH ALLOC) ===")
    print(json.dumps(report, indent=2))
    print(f"Saved: {out_json}")
    print(f"Saved: {out_sym}")


if __name__ == "__main__":
    main()
