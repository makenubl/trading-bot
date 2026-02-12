#!/usr/bin/env python3
"""Forward-paper runner for v5 momentum-short profile.

This script is isolated from production strategy execution and is designed to
measure forward drift versus backtest assumptions for the v5 profile.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.exchange import BinanceExchange


PROFILE_PATH = Path("strategy_lab/recommended_strategy_money_v5_jackpot.json")
STATE_PATH = Path("strategy_lab/v5_forward_state.json")
TRADES_PATH = Path("strategy_lab/v5_forward_trades.json")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ts_utc(x: pd.Timestamp) -> pd.Timestamp:
    if x.tzinfo is None:
        return x.tz_localize("UTC")
    return x.tz_convert("UTC")


def is_finite(v: float) -> bool:
    return v is not None and math.isfinite(v)


@dataclass
class V5Config:
    symbols: list[str]
    ret: float
    vol: float
    sl: float
    tp: float
    max_hold: int
    max_day_per_symbol: int
    alloc: float
    fee: float
    slip: float
    bad_hours: set[int]


def load_profile(path: Path) -> V5Config:
    p = json.loads(path.read_text())
    return V5Config(
        symbols=list(p["universe"]),
        ret=float(p["signals"]["ret_12_threshold"]),
        vol=float(p["signals"]["volume_z_threshold"]),
        sl=float(p["risk"]["sl_atr_multiplier"]),
        tp=float(p["risk"]["tp_atr_multiplier"]),
        max_hold=int(p["risk"]["max_hold_bars"]),
        max_day_per_symbol=int(p["risk"]["max_trades_per_symbol_per_day"]),
        alloc=float(p["risk"]["position_fraction"]),
        fee=float(p["execution"]["assumed_fee_per_side"]),
        slip=float(p["execution"]["assumed_slippage_per_side"]),
        bad_hours=set(int(h) for h in p["execution"]["bad_hours_utc"]),
    )


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d["ema50"] = d["close"].ewm(span=50, adjust=False).mean()
    d["ret12"] = d["close"].pct_change(12)
    d["vol_z"] = (
        (d["volume"] - d["volume"].rolling(50).mean())
        / d["volume"].rolling(50).std().replace(0, pd.NA)
    )
    pc = d["close"].shift(1)
    tr = pd.concat(
        [
            (d["high"] - d["low"]).abs(),
            (d["high"] - pc).abs(),
            (d["low"] - pc).abs(),
        ],
        axis=1,
    ).max(axis=1)
    d["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    d = d.replace([float("inf"), float("-inf")], pd.NA).dropna()
    return d


def entry_signal_short(row: pd.Series, cfg: V5Config) -> bool:
    return (
        is_finite(float(row["ret12"]))
        and is_finite(float(row["vol_z"]))
        and float(row["ret12"]) <= -cfg.ret
        and float(row["vol_z"]) >= cfg.vol
        and float(row["close"]) < float(row["ema50"])
    )


def default_state(initial_capital: float) -> dict:
    return {
        "meta": {
            "created_at": utc_now_iso(),
            "updated_at": utc_now_iso(),
            "initial_capital": float(initial_capital),
            "equity": float(initial_capital),
            "loops": 0,
        },
        "positions": {},
        "day_count_by_symbol": {},
        "last_signal_bar_utc_by_symbol": {},
        "trade_seq": 0,
    }


def load_state(path: Path, initial_capital: float) -> dict:
    if not path.exists():
        return default_state(initial_capital)
    s = json.loads(path.read_text())
    if "meta" not in s:
        s = default_state(initial_capital)
    return s


def save_state(path: Path, state: dict) -> None:
    state["meta"]["updated_at"] = utc_now_iso()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2))


def append_trade(trades_path: Path, trade: dict) -> None:
    trades_path.parent.mkdir(parents=True, exist_ok=True)
    if trades_path.exists():
        arr = json.loads(trades_path.read_text())
        if not isinstance(arr, list):
            arr = []
    else:
        arr = []
    arr.append(trade)
    trades_path.write_text(json.dumps(arr, indent=2))


def day_key(ts: pd.Timestamp) -> str:
    return ts_utc(ts).date().isoformat()


def clean_old_day_counts(state: dict, today_key_utc: str) -> None:
    # Keep only today's key and future-safe entries; old dates are irrelevant.
    for sym in list(state["day_count_by_symbol"].keys()):
        raw = state["day_count_by_symbol"][sym]
        if not isinstance(raw, dict):
            state["day_count_by_symbol"][sym] = {}
            continue
        keep = {}
        for d, v in raw.items():
            if d >= today_key_utc:
                keep[d] = int(v)
        state["day_count_by_symbol"][sym] = keep


def to_utc_df(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.index = pd.to_datetime(out.index, utc=True, errors="coerce")
    out = out.dropna(subset=["open", "high", "low", "close", "volume"])
    out = out[~out.index.duplicated(keep="first")]
    out = out.sort_index()
    return out


def process_symbol(
    ex: BinanceExchange,
    symbol: str,
    cfg: V5Config,
    state: dict,
    global_max_day: Optional[int],
) -> Dict[str, int]:
    stats = {"opened": 0, "closed": 0, "skipped_same_bar": 0, "errors": 0}
    try:
        raw = ex.get_klines(symbol=symbol, interval="15m", limit=350)
        d = add_indicators(to_utc_df(raw))
        if len(d) < 260:
            return stats

        # Use closed bar as signal/exit evaluation row; next bar open as entry reference.
        sig_idx = len(d) - 2
        if sig_idx < 220:
            return stats
        row = d.iloc[sig_idx]
        nxt = d.iloc[sig_idx + 1]
        bar_time = ts_utc(d.index[sig_idx])
        bar_key = bar_time.isoformat()

        if state["last_signal_bar_utc_by_symbol"].get(symbol) == bar_key:
            stats["skipped_same_bar"] = 1
            return stats
        state["last_signal_bar_utc_by_symbol"][symbol] = bar_key

        pos = state["positions"].get(symbol)
        if pos is not None:
            # Exit logic (matches backtest semantics for short side).
            ep = float(pos["entry_price"])
            entry_time = pd.Timestamp(pos["entry_time_utc"])
            bars_held = int((bar_time - entry_time).total_seconds() // (15 * 60))
            a = float(row["atr"])
            if not is_finite(a) or a <= 0:
                a = float(row["close"]) * 0.01

            sl = ep + cfg.sl * a
            tp = ep - cfg.tp * a
            hit_sl = float(row["high"]) >= sl
            hit_tp = float(row["low"]) <= tp
            timeout = bars_held >= cfg.max_hold

            exit_reason = None
            exit_raw = None
            if hit_sl and hit_tp:
                exit_reason = "SL"
                exit_raw = sl
            elif hit_sl:
                exit_reason = "SL"
                exit_raw = sl
            elif hit_tp:
                exit_reason = "TP"
                exit_raw = tp
            elif timeout:
                # Timeout uses current mark price as practical live proxy.
                exit_reason = "TIME"
                exit_raw = float(ex.get_current_price(symbol))

            if exit_reason is None:
                return stats

            ex_price = float(exit_raw) * (1 + cfg.slip)
            gross = (ep / ex_price) - 1.0
            net = gross - 2 * cfg.fee
            eq = float(state["meta"]["equity"])
            pnl_usd = eq * cfg.alloc * net
            state["meta"]["equity"] = eq + pnl_usd

            state["trade_seq"] += 1
            trade = {
                "id": int(state["trade_seq"]),
                "symbol": symbol,
                "side": "SHORT",
                "entry_time_utc": pos["entry_time_utc"],
                "exit_time_utc": utc_now_iso(),
                "signal_bar_time_utc": pos["signal_bar_time_utc"],
                "entry_price": round(ep, 10),
                "exit_price": round(ex_price, 10),
                "exit_reason": exit_reason,
                "bars_held": bars_held,
                "gross_ret": round(gross, 8),
                "net_ret": round(net, 8),
                "alloc": cfg.alloc,
                "pnl_usd": round(pnl_usd, 8),
                "equity_after_usd": round(float(state["meta"]["equity"]), 8),
                "sl_atr": cfg.sl,
                "tp_atr": cfg.tp,
                "fee_per_side": cfg.fee,
                "slippage_per_side": cfg.slip,
            }
            append_trade(TRADES_PATH, trade)
            del state["positions"][symbol]
            stats["closed"] = 1
            return stats

        # Entry logic (short only profile).
        if bar_time.hour in cfg.bad_hours:
            return stats

        dk = day_key(bar_time)
        sym_map = state["day_count_by_symbol"].setdefault(symbol, {})
        sym_today = int(sym_map.get(dk, 0))
        if sym_today >= cfg.max_day_per_symbol:
            return stats

        if global_max_day is not None:
            total_today = 0
            for _, m in state["day_count_by_symbol"].items():
                if isinstance(m, dict):
                    total_today += int(m.get(dk, 0))
            if total_today >= int(global_max_day):
                return stats

        if not entry_signal_short(row, cfg):
            return stats

        op = float(nxt["open"])
        ep = op * (1 - cfg.slip)
        state["positions"][symbol] = {
            "side": "SHORT",
            "entry_time_utc": ts_utc(nxt.name).isoformat(),
            "signal_bar_time_utc": bar_time.isoformat(),
            "entry_price": float(ep),
            "signal_ret12": float(row["ret12"]),
            "signal_vol_z": float(row["vol_z"]),
        }
        sym_map[dk] = sym_today + 1
        stats["opened"] = 1
        return stats
    except Exception:
        stats["errors"] = 1
        return stats


def print_status(state: dict, loop_stats: dict, cfg: V5Config) -> None:
    meta = state["meta"]
    eq = float(meta["equity"])
    init = float(meta["initial_capital"])
    ret_pct = ((eq / init) - 1.0) * 100.0 if init > 0 else 0.0
    print(
        f"[{utc_now_iso()}] loops={meta['loops']} equity={eq:.6f} "
        f"ret={ret_pct:.4f}% open={len(state['positions'])} "
        f"opened={loop_stats['opened']} closed={loop_stats['closed']} "
        f"errors={loop_stats['errors']} symbols={len(cfg.symbols)}"
    )


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Forward-paper runner for v5 profile")
    ap.add_argument("--profile", default=str(PROFILE_PATH), help="Path to profile JSON")
    ap.add_argument("--state", default=str(STATE_PATH), help="Path to state JSON")
    ap.add_argument("--trades", default=str(TRADES_PATH), help="Path to trade log JSON")
    ap.add_argument("--initial-capital", type=float, default=50.0, help="Initial paper capital")
    ap.add_argument("--interval-seconds", type=int, default=30, help="Loop interval")
    ap.add_argument("--once", action="store_true", help="Run one loop and exit")
    ap.add_argument(
        "--global-max-day",
        type=int,
        default=None,
        help="Optional global total entries/day cap across all symbols",
    )
    return ap.parse_args()


def main() -> None:
    args = parse_args()
    profile = load_profile(Path(args.profile))
    state_path = Path(args.state)
    trades_path = Path(args.trades)

    # Bind global output path selected by args.
    global TRADES_PATH
    TRADES_PATH = trades_path

    state = load_state(state_path, args.initial_capital)
    try:
        ex = BinanceExchange()
    except Exception as e:
        raise RuntimeError(
            "Failed to initialize Binance client. Check internet access, DNS, and Binance API env vars."
        ) from e

    while True:
        state["meta"]["loops"] = int(state["meta"].get("loops", 0)) + 1
        clean_old_day_counts(state, datetime.now(timezone.utc).date().isoformat())

        loop_stats = {"opened": 0, "closed": 0, "errors": 0}
        for sym in profile.symbols:
            s = process_symbol(ex, sym, profile, state, args.global_max_day)
            loop_stats["opened"] += int(s["opened"])
            loop_stats["closed"] += int(s["closed"])
            loop_stats["errors"] += int(s["errors"])

        save_state(state_path, state)
        print_status(state, loop_stats, profile)

        if args.once:
            break
        time.sleep(max(1, int(args.interval_seconds)))


if __name__ == "__main__":
    main()
