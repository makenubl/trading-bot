#!/usr/bin/env python3
"""Run a validation suite for the recommended money-focused strategy."""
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

DEFAULT_PROFILE_PATH = Path("strategy_lab/recommended_strategy_money_v1.json")


def rounded(d: Dict) -> Dict:
    out = {}
    for k, v in d.items():
        if isinstance(v, float):
            out[k] = round(v, 6)
        else:
            out[k] = v
    return out


def eval_period(data: Dict[str, pd.DataFrame], cfg: Dict, start: str, end: str, fee: float, slip: float) -> Dict:
    t.FEE = fee
    t.SLIP = slip
    return t.eval_cfg(data, cfg, pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC"))


def symbol_breakdown(data: Dict[str, pd.DataFrame], cfg: Dict, start: str, end: str, fee: float, slip: float) -> pd.DataFrame:
    t.FEE = fee
    t.SLIP = slip
    st = pd.Timestamp(start, tz="UTC")
    en = pd.Timestamp(end, tz="UTC")

    rows: List[Dict] = []
    for sym, df in data.items():
        rets = t.run_symbol(df, cfg, st, en)
        s = t.summarize(rets)
        rows.append({
            "symbol": sym,
            "trades": s["trades"],
            "ret_pct": round(s["ret"], 6),
            "pf": round(s["pf"], 6),
            "win_rate_pct": round(s["wr"], 6),
            "max_dd_pct": round(s["dd"], 6),
        })
    return pd.DataFrame(rows).sort_values(["ret_pct", "pf"], ascending=False)


def monthly_breakdown(data: Dict[str, pd.DataFrame], cfg: Dict, fee: float, slip: float) -> pd.DataFrame:
    t.FEE = fee
    t.SLIP = slip

    months = [
        ("2025-08", "2025-08-01", "2025-08-31 23:45"),
        ("2025-09", "2025-09-01", "2025-09-30 23:45"),
        ("2025-10", "2025-10-01", "2025-10-31 23:45"),
        ("2025-11", "2025-11-01", "2025-11-30 23:45"),
        ("2025-12", "2025-12-01", "2025-12-31 23:45"),
        ("2026-01", "2026-01-01", "2026-01-31 23:45"),
        ("2026-02p", "2026-02-01", "2026-02-08 00:00"),
    ]

    rows = []
    for label, st, en in months:
        m = t.eval_cfg(data, cfg, pd.Timestamp(st, tz="UTC"), pd.Timestamp(en, tz="UTC"))
        rows.append({
            "period": label,
            "trades": m["trades"],
            "ret_pct": round(m["ret"], 6),
            "pf": round(m["pf"], 6),
            "win_rate_pct": round(m["wr"], 6),
            "max_dd_pct": round(m["dd"], 6),
        })

    return pd.DataFrame(rows)


def main() -> None:
    profile_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PROFILE_PATH
    if not profile_path.exists():
        raise FileNotFoundError(f"Missing profile: {profile_path}")

    profile = json.loads(profile_path.read_text())

    stem = profile_path.stem
    out_json = Path(f"strategy_lab/{stem}_test_report.json")
    out_symbol_csv = Path(f"strategy_lab/{stem}_symbol_breakdown.csv")
    out_monthly_csv = Path(f"strategy_lab/{stem}_monthly_breakdown.csv")

    raw_cfg = {
        "kind": profile["signals"]["kind"],
        "hours": profile["execution"]["hour_filter"],
        "max_day": profile["risk"]["max_trades_per_symbol_per_day"],
        "ret": profile["signals"]["ret_12_threshold"],
        "vol": profile["signals"]["volume_z_threshold"],
        "sl": profile["risk"]["sl_atr_multiplier"],
        "tp": profile["risk"]["tp_atr_multiplier"],
    }

    all_data = t.load_data()
    universe = [s for s in profile["universe"] if s in all_data]
    if len(universe) < 3:
        raise RuntimeError(f"Not enough symbols found from profile universe. Found: {universe}")

    data = {s: all_data[s] for s in universe}

    oos_start = "2025-12-01"
    oos_end = "2026-02-08 00:00"
    is_start = "2025-08-01"
    is_end = "2025-11-30 23:45"

    base = (0.0004, 0.0003)
    stress = (0.0006, 0.0005)
    maker = (0.0002, 0.0002)

    report = {
        "profile": profile["name"],
        "universe_used": universe,
        "config": raw_cfg,
        "is_base": rounded(eval_period(data, raw_cfg, is_start, is_end, *base)),
        "oos_base": rounded(eval_period(data, raw_cfg, oos_start, oos_end, *base)),
        "oos_stress": rounded(eval_period(data, raw_cfg, oos_start, oos_end, *stress)),
        "oos_makerish": rounded(eval_period(data, raw_cfg, oos_start, oos_end, *maker)),
    }

    sym_df = symbol_breakdown(data, raw_cfg, oos_start, oos_end, *base)
    mon_df = monthly_breakdown(data, raw_cfg, *base)

    report["oos_positive_symbols"] = int((sym_df["ret_pct"] > 0).sum())
    report["oos_negative_symbols"] = int((sym_df["ret_pct"] <= 0).sum())
    report["oos_positive_months"] = int((mon_df["ret_pct"] > 0).sum())
    report["oos_negative_months"] = int((mon_df["ret_pct"] <= 0).sum())

    out_json.write_text(json.dumps(report, indent=2))
    sym_df.to_csv(out_symbol_csv, index=False)
    mon_df.to_csv(out_monthly_csv, index=False)

    print("=== RECOMMENDED STRATEGY TEST ===")
    print(json.dumps(report, indent=2))
    print(f"Saved: {out_json}")
    print(f"Saved: {out_symbol_csv}")
    print(f"Saved: {out_monthly_csv}")


if __name__ == "__main__":
    main()
