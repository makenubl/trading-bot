#!/usr/bin/env python3
"""
Standalone strategy shootout on real Binance futures OHLCV data.
Does not import or modify production strategy code.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

import math
import numpy as np
import pandas as pd

CACHE_DIR = Path("backtest_cache")
FEE_RATE = 0.0004
SLIPPAGE = 0.0003
MAX_HOLD_BARS = 96
SYMBOL_LIMIT = 24
POSITION_FRACTION = 0.10  # allocate 10% equity per trade in per-symbol simulation


@dataclass
class Trade:
    symbol: str
    side: int
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    entry_price: float
    exit_price: float
    net_ret: float
    reason: str


def load_symbols() -> Dict[str, pd.DataFrame]:
    files = sorted(CACHE_DIR.glob("*_15m_*.parquet"))
    if not files:
        raise RuntimeError("No 15m parquet files found in backtest_cache")

    data = {}
    for p in files:
        symbol = p.name.split("_15m_")[0]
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

        needed = ["open", "high", "low", "close", "volume"]
        if not all(c in df.columns for c in needed):
            continue

        df = df[needed].copy().sort_index().dropna()
        df = df[~df.index.duplicated(keep="first")]
        if len(df) < 600:
            continue
        data[symbol] = df

    preferred = [
        "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "LINKUSDT",
        "AVAXUSDT", "TRXUSDT", "ATOMUSDT", "UNIUSDT", "FILUSDT", "AAVEUSDT",
        "WIFUSDT", "SEIUSDT", "1000PEPEUSDT", "1000BONKUSDT",
    ]
    ordered = {}
    for s in preferred:
        if s in data:
            ordered[s] = data[s]
    for s in sorted(data):
        if s not in ordered:
            ordered[s] = data[s]

    out = dict(list(ordered.items())[:SYMBOL_LIMIT])
    if not out:
        raise RuntimeError("No usable symbols after filtering")
    return out


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - pc).abs(),
            (df["low"] - pc).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = ((up > down) & (up > 0)) * up
    minus_dm = ((down > up) & (down > 0)) * down

    pc = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - pc).abs(),
            (df["low"] - pc).abs(),
        ],
        axis=1,
    ).max(axis=1)

    atr_s = tr.ewm(alpha=1 / period, adjust=False).mean().replace(0, np.nan)
    plus_di = 100 * (plus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr_s)
    minus_di = 100 * (minus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr_s)
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di)).replace([np.inf, -np.inf], np.nan)
    return dx.ewm(alpha=1 / period, adjust=False).mean()


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["ema20"] = ema(out["close"], 20)
    out["ema50"] = ema(out["close"], 50)
    out["ema200"] = ema(out["close"], 200)
    out["rsi14"] = rsi(out["close"], 14)
    out["atr14"] = atr(out, 14)
    out["adx14"] = adx(out, 14)

    ma20 = out["close"].rolling(20).mean()
    std20 = out["close"].rolling(20).std()
    out["bb_up"] = ma20 + 2 * std20
    out["bb_dn"] = ma20 - 2 * std20

    out["donch_hi_20"] = out["high"].rolling(20).max().shift(1)
    out["donch_lo_20"] = out["low"].rolling(20).min().shift(1)

    out["ret_12"] = out["close"].pct_change(12)
    out["vol_z"] = (
        (out["volume"] - out["volume"].rolling(50).mean())
        / out["volume"].rolling(50).std().replace(0, np.nan)
    )
    return out


def signal(df: pd.DataFrame, i: int, name: str) -> int:
    r = df.iloc[i]

    if name == "trend_ema":
        if r["ema20"] > r["ema50"] > r["ema200"] and r["adx14"] > 22:
            return 1
        if r["ema20"] < r["ema50"] < r["ema200"] and r["adx14"] > 22:
            return -1
        return 0

    if name == "rsi_reversion":
        if r["rsi14"] < 24 and r["close"] < r["bb_dn"] and r["adx14"] < 18:
            return 1
        if r["rsi14"] > 76 and r["close"] > r["bb_up"] and r["adx14"] < 18:
            return -1
        return 0

    if name == "donchian_breakout":
        if r["close"] > r["donch_hi_20"] and r["adx14"] > 25 and r["vol_z"] > 0.2:
            return 1
        if r["close"] < r["donch_lo_20"] and r["adx14"] > 25 and r["vol_z"] > 0.2:
            return -1
        return 0

    if name == "momentum_volume":
        if r["ret_12"] > 0.02 and r["vol_z"] > 1.3 and r["close"] > r["ema50"]:
            return 1
        if r["ret_12"] < -0.02 and r["vol_z"] > 1.3 and r["close"] < r["ema50"]:
            return -1
        return 0

    if name == "hybrid_regime":
        if r["adx14"] >= 25:
            if r["ema20"] > r["ema50"] and r["rsi14"] > 55:
                return 1
            if r["ema20"] < r["ema50"] and r["rsi14"] < 45:
                return -1
            return 0
        if r["rsi14"] < 26 and r["close"] < r["bb_dn"]:
            return 1
        if r["rsi14"] > 74 and r["close"] > r["bb_up"]:
            return -1
        return 0

    raise ValueError(name)


def backtest_symbol(df: pd.DataFrame, strat: str, start: pd.Timestamp, end: pd.Timestamp, symbol: str) -> List[Trade]:
    d = df[(df.index >= start) & (df.index <= end)].copy()
    d = add_indicators(d)
    d = d.replace([np.inf, -np.inf], np.nan).dropna()
    if len(d) < 300:
        return []

    trades: List[Trade] = []
    pos = 0
    entry_price = 0.0
    entry_idx = 0

    for i in range(220, len(d) - 1):
        row = d.iloc[i]
        nxt = d.iloc[i + 1]

        if pos == 0:
            s = signal(d, i, strat)
            if s == 0:
                continue
            raw = float(nxt["open"])
            entry_price = raw * (1 + SLIPPAGE) if s == 1 else raw * (1 - SLIPPAGE)
            pos = s
            entry_idx = i + 1
            continue

        bars = i - entry_idx
        atr_v = float(row["atr14"])
        if not math.isfinite(atr_v) or atr_v <= 0:
            atr_v = float(row["close"]) * 0.01

        if pos == 1:
            sl = entry_price - 1.5 * atr_v
            tp = entry_price + 2.5 * atr_v
            stop_hit = float(row["low"]) <= sl
            tp_hit = float(row["high"]) >= tp
        else:
            sl = entry_price + 1.5 * atr_v
            tp = entry_price - 2.5 * atr_v
            stop_hit = float(row["high"]) >= sl
            tp_hit = float(row["low"]) <= tp

        reverse = signal(d, i, strat) == -pos
        timeout = bars >= MAX_HOLD_BARS

        if stop_hit and tp_hit:
            reason, exit_raw = "SL", sl
        elif stop_hit:
            reason, exit_raw = "SL", sl
        elif tp_hit:
            reason, exit_raw = "TP", tp
        elif reverse:
            reason, exit_raw = "REV", float(nxt["open"])
        elif timeout:
            reason, exit_raw = "TIME", float(nxt["open"])
        else:
            continue

        if pos == 1:
            ex = exit_raw * (1 - SLIPPAGE)
            gross = (ex / entry_price) - 1
        else:
            ex = exit_raw * (1 + SLIPPAGE)
            gross = (entry_price / ex) - 1

        net = gross - (2 * FEE_RATE)
        trades.append(Trade(symbol, pos, d.index[entry_idx], d.index[i], entry_price, ex, net, reason))
        pos = 0

    return trades


def summarize_symbol(trades: List[Trade]) -> Dict[str, float]:
    if not trades:
        return {"trades": 0, "ret_pct": 0.0, "win_rate": 0.0, "pf": 0.0, "dd_pct": 0.0}

    eq = 1.0
    peak = 1.0
    dd = 0.0
    wins, losses = [], []

    for t in sorted(trades, key=lambda x: x.exit_time):
        pnl = eq * POSITION_FRACTION * t.net_ret
        eq += pnl
        if pnl > 0:
            wins.append(pnl)
        else:
            losses.append(pnl)
        if eq > peak:
            peak = eq
        dd = max(dd, (peak - eq) / peak * 100)

    gp = sum(wins)
    gl = abs(sum(losses))
    pf = gp / gl if gl > 0 else (999.0 if gp > 0 else 0.0)

    return {
        "trades": len(trades),
        "ret_pct": (eq - 1.0) * 100,
        "win_rate": len(wins) / len(trades) * 100,
        "pf": pf,
        "dd_pct": dd,
    }


def aggregate_portfolio(symbol_stats: List[Dict[str, float]]) -> Dict[str, float]:
    if not symbol_stats:
        return {"trades": 0, "ret_pct": 0.0, "win_rate": 0.0, "pf": 0.0, "dd_pct": 0.0}

    return {
        "trades": int(sum(s["trades"] for s in symbol_stats)),
        "ret_pct": float(np.mean([s["ret_pct"] for s in symbol_stats])),
        "win_rate": float(np.mean([s["win_rate"] for s in symbol_stats])),
        "pf": float(np.mean([s["pf"] for s in symbol_stats])),
        "dd_pct": float(np.mean([s["dd_pct"] for s in symbol_stats])),
    }


def run_period(data: Dict[str, pd.DataFrame], strat: str, start: pd.Timestamp, end: pd.Timestamp) -> Dict[str, float]:
    symbol_stats = []
    for symbol, df in data.items():
        trades = backtest_symbol(df, strat, start, end, symbol)
        symbol_stats.append(summarize_symbol(trades))
    return aggregate_portfolio(symbol_stats)


def main():
    data = load_symbols()

    all_start = min(df.index.min() for df in data.values())
    all_end = max(df.index.max() for df in data.values())

    split = pd.Timestamp("2025-12-01", tz="UTC")
    is_start, is_end = all_start, split - pd.Timedelta(minutes=15)
    oos_start, oos_end = split, all_end

    strategies = [
        "trend_ema",
        "rsi_reversion",
        "donchian_breakout",
        "momentum_volume",
        "hybrid_regime",
    ]

    rows = []
    for s in strategies:
        is_m = run_period(data, s, is_start, is_end)
        oos_m = run_period(data, s, oos_start, oos_end)
        score = (oos_m["ret_pct"] * 0.7) + ((oos_m["pf"] - 1.0) * 25.0) - (oos_m["dd_pct"] * 0.5)

        rows.append(
            {
                "strategy": s,
                "symbols": len(data),
                "is_trades": int(is_m["trades"]),
                "is_ret_pct": round(is_m["ret_pct"], 2),
                "is_pf": round(is_m["pf"], 2),
                "is_dd_pct": round(is_m["dd_pct"], 2),
                "oos_trades": int(oos_m["trades"]),
                "oos_ret_pct": round(oos_m["ret_pct"], 2),
                "oos_pf": round(oos_m["pf"], 2),
                "oos_win_rate": round(oos_m["win_rate"], 1),
                "oos_dd_pct": round(oos_m["dd_pct"], 2),
                "score": round(score, 2),
            }
        )

    out = pd.DataFrame(rows).sort_values(["score", "oos_ret_pct", "oos_pf"], ascending=False)
    out_path = Path("strategy_lab/new_strategy_shootout_results.csv")
    out.to_csv(out_path, index=False)

    print("=== STRATEGY SHOOTOUT (REAL BINANCE CACHE) ===")
    print(f"Symbols: {len(data)}")
    print(f"Date range: {all_start} -> {all_end}")
    print(f"IS: {is_start} -> {is_end}")
    print(f"OOS: {oos_start} -> {oos_end}")
    print(f"Assumptions: fee={FEE_RATE*100:.03f}%/side, slippage={SLIPPAGE*100:.03f}%/side, alloc={POSITION_FRACTION*100:.0f}%")
    print()
    print(out.to_string(index=False))
    print()
    print(f"Saved: {out_path}")


if __name__ == "__main__":
    main()
