#!/usr/bin/env python3
"""Strict realized ROI verifier.

ROI is reported only when:
1) Initial capital is explicitly supplied.
2) All closed trades in scope have valid realized PnL in USD.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

DEFAULT_TRADES = Path("trade_history.json")
OUT_REPORT = Path("strategy_lab/realized_roi_report.json")


def parse_time(x: Any) -> pd.Timestamp:
    if x is None:
        return pd.NaT
    return pd.to_datetime(x, utc=True, errors="coerce")


def as_float(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except Exception:
        return None
    if pd.isna(v):
        return None
    return v


def normalize_records(raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for r in raw:
        # Format A (trade snapshot): exit_time + pnl_usd
        if "exit_time" in r and ("pnl_usd" in r or "realized_pnl_usd" in r):
            pnl = as_float(r.get("pnl_usd", r.get("realized_pnl_usd")))
            rows.append(
                {
                    "trade_id": r.get("id"),
                    "symbol": r.get("symbol"),
                    "entry_time": parse_time(r.get("entry_time")),
                    "exit_time": parse_time(r.get("exit_time")),
                    "pnl_usd": pnl,
                    "is_closed": parse_time(r.get("exit_time")) is not pd.NaT,
                    "source": "trade_snapshot",
                }
            )
            continue

        # Format B (event log): action CLOSE with pnl
        action = str(r.get("action", "")).upper()
        if action == "CLOSE":
            pnl = as_float(r.get("pnl", r.get("pnl_usd")))
            rows.append(
                {
                    "trade_id": r.get("id"),
                    "symbol": r.get("symbol"),
                    "entry_time": pd.NaT,
                    "exit_time": parse_time(r.get("timestamp", r.get("time"))),
                    "pnl_usd": pnl,
                    "is_closed": True,
                    "source": "event_close",
                }
            )
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trades", default=str(DEFAULT_TRADES), help="Path to JSON trade history")
    ap.add_argument("--initial-capital", type=float, default=None, help="Initial capital in USD")
    ap.add_argument("--from", dest="from_ts", default=None, help="Start time (UTC or ISO8601)")
    ap.add_argument("--to", dest="to_ts", default=None, help="End time (UTC or ISO8601)")
    ap.add_argument("--out", default=str(OUT_REPORT), help="Output JSON report path")
    args = ap.parse_args()

    trades_path = Path(args.trades)
    out_path = Path(args.out)
    if not trades_path.exists():
        raise FileNotFoundError(f"Trade file not found: {trades_path}")

    raw = json.loads(trades_path.read_text())
    if not isinstance(raw, list):
        raise RuntimeError("Trade JSON must be a list of records")

    rows = normalize_records(raw)
    df = pd.DataFrame(rows)
    if df.empty:
        report = {
            "status": "no_trade_records",
            "roi_reported": False,
            "reason": "No normalized trade records found.",
            "source_file": str(trades_path),
        }
        out_path.write_text(json.dumps(report, indent=2))
        print(json.dumps(report, indent=2))
        print(f"Saved: {out_path}")
        return

    df = df[df["is_closed"] == True].copy()
    if "exit_time" in df.columns:
        df = df[df["exit_time"].notna()]

    from_ts = parse_time(args.from_ts) if args.from_ts else pd.NaT
    to_ts = parse_time(args.to_ts) if args.to_ts else pd.NaT
    if pd.notna(from_ts):
        df = df[df["exit_time"] >= from_ts]
    if pd.notna(to_ts):
        df = df[df["exit_time"] <= to_ts]

    missing_pnl = int(df["pnl_usd"].isna().sum())
    valid_df = df[df["pnl_usd"].notna()].copy()
    realized_pnl = float(valid_df["pnl_usd"].sum()) if not valid_df.empty else 0.0

    roi_reported = False
    roi_pct = None
    roi_reason = None

    if args.initial_capital is None:
        roi_reason = "initial_capital_missing"
    elif args.initial_capital <= 0:
        roi_reason = "initial_capital_invalid"
    elif missing_pnl > 0:
        roi_reason = "missing_realized_pnl_in_closed_trades"
    else:
        roi_reported = True
        roi_pct = (realized_pnl / float(args.initial_capital)) * 100.0

    period_start = None
    period_end = None
    if not valid_df.empty:
        period_start = valid_df["exit_time"].min().isoformat()
        period_end = valid_df["exit_time"].max().isoformat()

    report = {
        "status": "ok",
        "source_file": str(trades_path),
        "filters": {
            "from": args.from_ts,
            "to": args.to_ts,
        },
        "counts": {
            "records_total_raw": int(len(raw)),
            "records_normalized": int(len(rows)),
            "closed_records_in_scope": int(len(df)),
            "closed_records_with_valid_pnl": int(len(valid_df)),
            "closed_records_missing_pnl": missing_pnl,
        },
        "realized": {
            "pnl_usd": round(realized_pnl, 6),
            "period_start_exit_time_utc": period_start,
            "period_end_exit_time_utc": period_end,
        },
        "roi": {
            "reported": roi_reported,
            "roi_pct": round(roi_pct, 6) if roi_pct is not None else None,
            "confidence": "certain" if roi_reported else "not_reported",
            "reason_if_not_reported": roi_reason,
            "initial_capital_used": args.initial_capital,
        },
        "rule": "ROI is only reported when initial capital is provided and all closed trades have valid realized PnL.",
    }

    out_path.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print(f"Saved: {out_path}")


if __name__ == "__main__":
    main()
