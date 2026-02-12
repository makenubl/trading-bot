#!/usr/bin/env python3
"""
Parameter sweep for new strategies on real Binance cache data.
No production code imports.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import Dict, List

import math
import numpy as np
import pandas as pd

CACHE_DIR = Path("backtest_cache")
FEE_RATE = 0.0004
SLIPPAGE = 0.0003
SYMBOL_LIMIT = 20
POSITION_FRACTION = 0.10
MAX_HOLD_BARS = 96
MIN_OOS_TRADES = 200


@dataclass
class Trade:
    symbol: str
    net_ret: float
    exit_time: pd.Timestamp


def load_data() -> Dict[str, pd.DataFrame]:
    files = sorted(CACHE_DIR.glob("*_15m_*.parquet"))
    data = {}
    for p in files:
        s = p.name.split("_15m_")[0]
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

        if not all(c in df.columns for c in ["open", "high", "low", "close", "volume"]):
            continue
        df = df[["open", "high", "low", "close", "volume"]].copy().sort_index().dropna()
        if len(df) < 600:
            continue
        data[s] = df

    majors = [
        "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "LINKUSDT", "AVAXUSDT", "TRXUSDT",
        "ATOMUSDT", "UNIUSDT", "FILUSDT", "AAVEUSDT", "WIFUSDT", "SEIUSDT", "1000PEPEUSDT", "1000BONKUSDT",
    ]
    ordered = {}
    for s in majors:
        if s in data:
            ordered[s] = data[s]
    for s in sorted(data):
        if s not in ordered:
            ordered[s] = data[s]
    return dict(list(ordered.items())[:SYMBOL_LIMIT])


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(span=n, adjust=False).mean()


def rsi(x: pd.Series, n: int = 14) -> pd.Series:
    d = x.diff()
    up = d.where(d > 0, 0.0)
    dn = -d.where(d < 0, 0.0)
    au = up.ewm(alpha=1 / n, adjust=False).mean()
    ad = dn.ewm(alpha=1 / n, adjust=False).mean()
    rs = au / ad.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat(
        [(df["high"] - df["low"]).abs(), (df["high"] - pc).abs(), (df["low"] - pc).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = ((up > down) & (up > 0)) * up
    minus_dm = ((down > up) & (down > 0)) * down

    pc = df["close"].shift(1)
    tr = pd.concat(
        [(df["high"] - df["low"]).abs(), (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1
    ).max(axis=1)

    atr_s = tr.ewm(alpha=1 / n, adjust=False).mean().replace(0, np.nan)
    plus_di = 100 * plus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_s
    minus_di = 100 * minus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_s
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di)).replace([np.inf, -np.inf], np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    o = df.copy()
    o["ema20"] = ema(o["close"], 20)
    o["ema50"] = ema(o["close"], 50)
    o["ema200"] = ema(o["close"], 200)
    o["rsi"] = rsi(o["close"], 14)
    o["atr"] = atr(o, 14)
    o["adx"] = adx(o, 14)
    m = o["close"].rolling(20).mean()
    s = o["close"].rolling(20).std()
    o["bb_up"] = m + 2 * s
    o["bb_dn"] = m - 2 * s
    o["ret12"] = o["close"].pct_change(12)
    o["vol_z"] = (o["volume"] - o["volume"].rolling(50).mean()) / o["volume"].rolling(50).std().replace(0, np.nan)
    return o.replace([np.inf, -np.inf], np.nan).dropna()


def signal(row: pd.Series, cfg: dict) -> int:
    kind = cfg["kind"]

    if kind == "trend":
        if row["adx"] >= cfg["adx"] and row["ema20"] > row["ema50"] > row["ema200"] and row["rsi"] > cfg["rsi_long"]:
            return 1
        if row["adx"] >= cfg["adx"] and row["ema20"] < row["ema50"] < row["ema200"] and row["rsi"] < cfg["rsi_short"]:
            return -1
        return 0

    if kind == "reversion":
        if row["adx"] <= cfg["adx"] and row["rsi"] <= cfg["rsi_low"] and row["close"] < row["bb_dn"]:
            return 1
        if row["adx"] <= cfg["adx"] and row["rsi"] >= cfg["rsi_high"] and row["close"] > row["bb_up"]:
            return -1
        return 0

    if kind == "momentum":
        if row["ret12"] >= cfg["ret"] and row["vol_z"] >= cfg["vol"] and row["close"] > row["ema50"]:
            return 1
        if row["ret12"] <= -cfg["ret"] and row["vol_z"] >= cfg["vol"] and row["close"] < row["ema50"]:
            return -1
        return 0

    return 0


def backtest(df: pd.DataFrame, cfg: dict, start: pd.Timestamp, end: pd.Timestamp, symbol: str) -> List[Trade]:
    d = df[(df.index >= start) & (df.index <= end)]
    if len(d) < 300:
        return []

    trades = []
    pos = 0
    ep = 0.0
    ent_i = 0

    for i in range(220, len(d) - 1):
        r = d.iloc[i]
        n = d.iloc[i + 1]

        if pos == 0:
            s = signal(r, cfg)
            if s == 0:
                continue
            open_n = float(n["open"])
            ep = open_n * (1 + SLIPPAGE) if s == 1 else open_n * (1 - SLIPPAGE)
            pos = s
            ent_i = i + 1
            continue

        bars = i - ent_i
        atrv = float(r["atr"])
        if not math.isfinite(atrv) or atrv <= 0:
            atrv = float(r["close"]) * 0.01

        sl_mult = cfg["sl"]
        tp_mult = cfg["tp"]

        if pos == 1:
            sl = ep - sl_mult * atrv
            tp = ep + tp_mult * atrv
            hit_sl = float(r["low"]) <= sl
            hit_tp = float(r["high"]) >= tp
        else:
            sl = ep + sl_mult * atrv
            tp = ep - tp_mult * atrv
            hit_sl = float(r["high"]) >= sl
            hit_tp = float(r["low"]) <= tp

        rev = signal(r, cfg) == -pos
        tmo = bars >= MAX_HOLD_BARS

        if hit_sl and hit_tp:
            exit_raw = sl
        elif hit_sl:
            exit_raw = sl
        elif hit_tp:
            exit_raw = tp
        elif rev or tmo:
            exit_raw = float(n["open"])
        else:
            continue

        if pos == 1:
            ex = exit_raw * (1 - SLIPPAGE)
            gross = (ex / ep) - 1
        else:
            ex = exit_raw * (1 + SLIPPAGE)
            gross = (ep / ex) - 1

        net = gross - 2 * FEE_RATE
        trades.append(Trade(symbol=symbol, net_ret=net, exit_time=d.index[i]))
        pos = 0

    return trades


def summarize(trades: List[Trade]) -> dict:
    if not trades:
        return {"trades": 0, "ret": 0.0, "pf": 0.0, "wr": 0.0, "dd": 0.0}

    eq = 1.0
    peak = 1.0
    wins, losses = [], []
    dd = 0.0

    for t in sorted(trades, key=lambda x: x.exit_time):
        pnl = eq * POSITION_FRACTION * t.net_ret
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
        "trades": len(trades),
        "ret": (eq - 1.0) * 100,
        "pf": pf,
        "wr": 100 * len(wins) / len(trades),
        "dd": dd,
    }


def portfolio_stats(data: Dict[str, pd.DataFrame], cfg: dict, start: pd.Timestamp, end: pd.Timestamp) -> dict:
    per_symbol = []
    all_trades = []
    for sym, df in data.items():
        t = backtest(df, cfg, start, end, sym)
        all_trades.extend(t)
        per_symbol.append(summarize(t))

    if not per_symbol:
        return {"trades": 0, "ret": 0.0, "pf": 0.0, "wr": 0.0, "dd": 0.0}

    return {
        "trades": int(sum(x["trades"] for x in per_symbol)),
        "ret": float(np.mean([x["ret"] for x in per_symbol])),
        "pf": float(np.mean([x["pf"] for x in per_symbol])),
        "wr": float(np.mean([x["wr"] for x in per_symbol])),
        "dd": float(np.mean([x["dd"] for x in per_symbol])),
    }


def build_candidates() -> List[dict]:
    cands = []

    for adx_t, rsi_l, rsi_s, sl, tp in product([18, 22, 26], [52, 55, 58], [48, 45, 42], [1.2, 1.5], [2.0, 2.5, 3.0]):
        cands.append({"kind": "trend", "adx": adx_t, "rsi_long": rsi_l, "rsi_short": rsi_s, "sl": sl, "tp": tp})

    for adx_t, rsi_lo, rsi_hi, sl, tp in product([14, 16, 18], [22, 25, 28], [72, 75, 78], [1.0, 1.2], [1.5, 2.0]):
        cands.append({"kind": "reversion", "adx": adx_t, "rsi_low": rsi_lo, "rsi_high": rsi_hi, "sl": sl, "tp": tp})

    for ret, vol, sl, tp in product([0.012, 0.015, 0.02], [0.6, 0.9, 1.2], [1.2, 1.5], [2.0, 2.5]):
        cands.append({"kind": "momentum", "ret": ret, "vol": vol, "sl": sl, "tp": tp})

    return cands


def main():
    data = load_data()
    prepared = {s: prepare(df) for s, df in data.items()}

    all_start = min(df.index.min() for df in prepared.values())
    all_end = max(df.index.max() for df in prepared.values())

    split = pd.Timestamp("2025-12-01", tz="UTC")
    is_start, is_end = all_start, split - pd.Timedelta(minutes=15)
    oos_start, oos_end = split, all_end

    rows = []
    for cfg in build_candidates():
        is_m = portfolio_stats(prepared, cfg, is_start, is_end)
        oos_m = portfolio_stats(prepared, cfg, oos_start, oos_end)

        # robust ranking: OOS first, with minimum trade floor
        penalty = 0.0
        if oos_m["trades"] < MIN_OOS_TRADES:
            penalty = (MIN_OOS_TRADES - oos_m["trades"]) * 0.02

        score = (oos_m["ret"] * 1.0) + ((oos_m["pf"] - 1.0) * 10.0) - (oos_m["dd"] * 0.5) - penalty

        rows.append(
            {
                "kind": cfg["kind"],
                "cfg": str(cfg),
                "is_trades": is_m["trades"],
                "is_ret": round(is_m["ret"], 3),
                "is_pf": round(is_m["pf"], 3),
                "oos_trades": oos_m["trades"],
                "oos_ret": round(oos_m["ret"], 3),
                "oos_pf": round(oos_m["pf"], 3),
                "oos_wr": round(oos_m["wr"], 2),
                "oos_dd": round(oos_m["dd"], 3),
                "score": round(score, 3),
            }
        )

    df = pd.DataFrame(rows).sort_values(["score", "oos_ret", "oos_pf"], ascending=False)
    out = Path("strategy_lab/new_strategy_grid_results.csv")
    df.to_csv(out, index=False)

    print("=== NEW STRATEGY GRID SEARCH (REAL BINANCE CACHE) ===")
    print(f"Symbols: {len(prepared)}")
    print(f"Date range: {all_start} -> {all_end}")
    print(f"IS: {is_start} -> {is_end}")
    print(f"OOS: {oos_start} -> {oos_end}")
    print(f"Candidates: {len(df)}")
    print(f"Assumptions: fee={FEE_RATE*100:.03f}%/side, slippage={SLIPPAGE*100:.03f}%/side, alloc={POSITION_FRACTION*100:.0f}%")
    print()
    print(df.head(15).to_string(index=False))
    print()
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
