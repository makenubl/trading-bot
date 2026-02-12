#!/usr/bin/env python3
"""Report generator for v5 forward-paper results."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd


DEFAULT_STATE = Path("strategy_lab/v5_forward_state.json")
DEFAULT_TRADES = Path("strategy_lab/v5_forward_trades.json")
DEFAULT_OUT = Path("strategy_lab/v5_forward_report.json")


def f6(x: Any) -> float:
    return round(float(x), 6)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build summary report for v5 forward paper run")
    ap.add_argument("--state", default=str(DEFAULT_STATE))
    ap.add_argument("--trades", default=str(DEFAULT_TRADES))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    state_path = Path(args.state)
    trades_path = Path(args.trades)
    out_path = Path(args.out)

    if not state_path.exists():
        raise FileNotFoundError(f"State not found: {state_path}")

    state = json.loads(state_path.read_text())
    if trades_path.exists():
        raw = json.loads(trades_path.read_text())
        if not isinstance(raw, list):
            raw = []
    else:
        raw = []

    df = pd.DataFrame(raw) if raw else pd.DataFrame()
    init_cap = float(state["meta"]["initial_capital"])
    equity = float(state["meta"]["equity"])
    roi_pct = ((equity / init_cap) - 1.0) * 100.0 if init_cap > 0 else 0.0

    if df.empty:
        report = {
            "status": "ok",
            "summary": {
                "initial_capital_usd": f6(init_cap),
                "equity_usd": f6(equity),
                "roi_pct": f6(roi_pct),
                "trades_closed": 0,
            },
            "note": "No closed trades yet.",
        }
    else:
        df["pnl_usd"] = pd.to_numeric(df["pnl_usd"], errors="coerce")
        df["net_ret"] = pd.to_numeric(df["net_ret"], errors="coerce")
        wins = (df["pnl_usd"] > 0).sum()
        losses = (df["pnl_usd"] <= 0).sum()
        gp = df.loc[df["pnl_usd"] > 0, "pnl_usd"].sum()
        gl = abs(df.loc[df["pnl_usd"] <= 0, "pnl_usd"].sum())
        pf = (gp / gl) if gl > 0 else (999.0 if gp > 0 else 0.0)
        wr = (wins / len(df) * 100.0) if len(df) > 0 else 0.0

        report = {
            "status": "ok",
            "summary": {
                "initial_capital_usd": f6(init_cap),
                "equity_usd": f6(equity),
                "roi_pct": f6(roi_pct),
                "trades_closed": int(len(df)),
                "wins": int(wins),
                "losses": int(losses),
                "win_rate_pct": f6(wr),
                "profit_factor": f6(pf),
                "pnl_total_usd": f6(df["pnl_usd"].sum()),
                "avg_pnl_usd": f6(df["pnl_usd"].mean()),
                "avg_net_ret_per_trade": f6(df["net_ret"].mean()),
            },
            "latest_trade": df.iloc[-1].to_dict(),
        }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print(f"Saved: {out_path}")


if __name__ == "__main__":
    main()
