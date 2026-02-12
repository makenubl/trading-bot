#!/usr/bin/env python3
"""
HEAD-TO-HEAD BACKTEST: multifactor_v3 (current bot) vs v4 momentum-short (proven)

Uses the SAME data, SAME fee model, SAME time period.
Answers: "Does our complex strategy beat the simple proven one?"

Run: source venv/bin/activate && python test_head_to_head.py
"""
import sys, os, math, json
from pathlib import Path
from typing import Dict, List, Tuple, Optional
from collections import defaultdict

import numpy as np
import pandas as pd
import ta as ta_lib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ============================================================
# CONFIG
# ============================================================
CACHE_DIR = Path("backtest_cache")
UNIVERSE = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]

# Cost model (matches v4 profile)
FEE_PER_SIDE = 0.0004      # 0.04% taker
SLIPPAGE_PER_SIDE = 0.0003  # 0.03% slippage
ALLOC = 0.10                # 10% of equity per trade (compounding)
MAX_HOLD = 96               # 96 bars = 24 hours

# Time periods
IS_START  = pd.Timestamp("2025-08-01", tz="UTC")
IS_END    = pd.Timestamp("2025-11-30 23:45", tz="UTC")
OOS_START = pd.Timestamp("2025-12-01", tz="UTC")
OOS_END   = pd.Timestamp("2026-02-08", tz="UTC")

# v4 bad hours
BAD_HOURS = {0, 3, 4, 8, 9, 10, 14, 18, 20, 21}

# ============================================================
# DATA LOADING
# ============================================================
def load_15m(symbol: str) -> Optional[pd.DataFrame]:
    files = sorted(CACHE_DIR.glob(f"{symbol}_15m_*.parquet"))
    if not files:
        return None
    df = pd.read_parquet(files[0])
    if "open_time" in df.columns:
        df["open_time"] = pd.to_datetime(df["open_time"], utc=True, errors="coerce")
        df = df.set_index("open_time")
    elif isinstance(df.index, pd.DatetimeIndex):
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        else:
            df.index = df.index.tz_convert("UTC")
    df = df[["open","high","low","close","volume"]].dropna().sort_index()
    return df

def add_v4_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Minimal indicators for v4 momentum-short strategy."""
    d = df.copy()
    d["ema50"] = d["close"].ewm(span=50, adjust=False).mean()
    d["ret12"] = d["close"].pct_change(12)
    d["vol_z"] = (d["volume"] - d["volume"].rolling(50).mean()) / d["volume"].rolling(50).std().replace(0, np.nan)
    pc = d["close"].shift(1)
    tr = pd.concat([(d["high"]-d["low"]).abs(), (d["high"]-pc).abs(), (d["low"]-pc).abs()], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
    return d.replace([np.inf, -np.inf], np.nan).dropna()

def add_multifactor_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Full indicator set matching multifactor_v3 strategy."""
    d = df.copy()
    # EMAs
    d["ema_fast"] = ta_lib.trend.ema_indicator(d["close"], window=9)
    d["ema_medium"] = ta_lib.trend.ema_indicator(d["close"], window=21)
    d["ema_slow"] = ta_lib.trend.ema_indicator(d["close"], window=50)
    # RSI
    d["rsi"] = ta_lib.momentum.rsi(d["close"], window=14)
    # MACD
    d["macd"] = ta_lib.trend.macd(d["close"], window_fast=12, window_slow=26)
    d["macd_signal"] = ta_lib.trend.macd_signal(d["close"], window_fast=12, window_slow=26, window_sign=9)
    d["macd_hist"] = ta_lib.trend.macd_diff(d["close"], window_fast=12, window_slow=26, window_sign=9)
    # Bollinger Bands
    bb = ta_lib.volatility.BollingerBands(d["close"], window=20, window_dev=2.0)
    d["bb_upper"] = bb.bollinger_hband()
    d["bb_lower"] = bb.bollinger_lband()
    d["bb_middle"] = bb.bollinger_mavg()
    d["bb_width"] = (d["bb_upper"] - d["bb_lower"]) / d["bb_middle"]
    d["bb_position"] = (d["close"] - d["bb_lower"]) / (d["bb_upper"] - d["bb_lower"])
    # ATR
    d["atr"] = ta_lib.volatility.average_true_range(d["high"], d["low"], d["close"], window=14)
    d["atr_pct"] = d["atr"] / d["close"] * 100
    # ADX
    d["adx"] = ta_lib.trend.adx(d["high"], d["low"], d["close"], window=14)
    # Stochastic
    stoch = ta_lib.momentum.StochasticOscillator(d["high"], d["low"], d["close"], window=14, smooth_window=3)
    d["stoch_k"] = stoch.stoch()
    d["stoch_d"] = stoch.stoch_signal()
    # Volume
    d["volume_ma"] = d["volume"].rolling(20).mean()
    d["volume_ratio"] = d["volume"] / d["volume_ma"]
    # OBV
    d["obv"] = ta_lib.volume.on_balance_volume(d["close"], d["volume"])
    d["obv_ema"] = d["obv"].ewm(span=20).mean()
    # Trend
    d["trend"] = np.where(
        (d["ema_fast"] > d["ema_medium"]) & (d["ema_medium"] > d["ema_slow"]), 1,
        np.where((d["ema_fast"] < d["ema_medium"]) & (d["ema_medium"] < d["ema_slow"]), -1, 0)
    )
    # For v4 compatibility
    d["ema50"] = d["ema_slow"]
    d["ret12"] = d["close"].pct_change(12)
    d["vol_z"] = (d["volume"] - d["volume"].rolling(50).mean()) / d["volume"].rolling(50).std().replace(0, np.nan)
    return d.replace([np.inf, -np.inf], np.nan).dropna()

# ============================================================
# STRATEGY A: v4 Momentum-Short (PROVEN)
# ============================================================
def v4_signal(row, cfg) -> int:
    """Returns -1 for short, 0 for no signal. v4 is short-only."""
    ret12 = float(row["ret12"])
    vol_z = float(row["vol_z"])
    close = float(row["close"])
    ema50 = float(row["ema50"])
    if not (math.isfinite(ret12) and math.isfinite(vol_z)):
        return 0
    if ret12 <= -cfg["ret"] and vol_z >= cfg["vol"] and close < ema50:
        return -1
    return 0

V4_CFG = {"ret": 0.012, "vol": 0.8, "sl": 1.2, "tp": 2.0}

# ============================================================
# STRATEGY B: multifactor_v3 (CURRENT BOT — simplified for backtest)
# ============================================================
def multifactor_signal(df: pd.DataFrame, idx: int, symbol: str) -> Tuple[int, float, float]:
    """
    Replicate MultiFactorStrategy.analyze() signal generation.
    Returns (direction, strength, sl_pct).
    direction: 1=long, -1=short, 0=neutral
    """
    if idx < 50:
        return 0, 0.0, 0.0
    
    window = df.iloc[max(0, idx-200):idx+1]
    if len(window) < 50:
        return 0, 0.0, 0.0
    
    latest = window.iloc[-1]
    prev = window.iloc[-2]
    
    rsi = latest["rsi"]
    if pd.isna(rsi) or rsi in (0.0, 100.0):
        return 0, 0.0, 0.0
    
    volume_ratio = latest.get("volume_ratio", 1.0)
    if pd.isna(volume_ratio):
        volume_ratio = 1.0
    
    long_score = 0.0
    short_score = 0.0
    confirmations_long = 0
    confirmations_short = 0
    
    # 1. MOMENTUM (1h = 4 candles on 15m)
    if len(window) >= 4:
        price_1h_ago = window.iloc[-4]["close"]
        pch = ((latest["close"] - price_1h_ago) / price_1h_ago) * 100
        if abs(pch) > 3.0:
            if pch > 0: long_score += 0.35; confirmations_long += 1
            else: short_score += 0.35; confirmations_short += 1
        elif abs(pch) > 1.5:
            if pch > 0: long_score += 0.20; confirmations_long += 1
            else: short_score += 0.20; confirmations_short += 1
        elif abs(pch) > 0.5:
            if pch > 0: long_score += 0.10
            else: short_score += 0.10
    
    # 2. TREND (EMA alignment)
    trend = latest["trend"]
    if trend == 1:
        long_score += 0.25; confirmations_long += 1
    elif trend == -1:
        short_score += 0.25; confirmations_short += 1
    
    if latest["close"] > latest["ema_fast"] > latest["ema_medium"]:
        long_score += 0.05
    elif latest["close"] < latest["ema_fast"] < latest["ema_medium"]:
        short_score += 0.05
    
    # 3. RSI (using v4.0 thresholds: 35/65)
    RSI_OVERSOLD = 35
    RSI_OVERBOUGHT = 65
    if rsi < RSI_OVERSOLD:
        long_score += 0.15; confirmations_long += 1
    elif rsi > RSI_OVERBOUGHT:
        short_score += 0.15; confirmations_short += 1
    elif 40 <= rsi <= 60:
        if trend == 1: long_score += 0.05
        elif trend == -1: short_score += 0.05
    
    # RSI divergence
    if latest["close"] > prev["close"] and latest["rsi"] < prev["rsi"]:
        short_score += 0.05
    elif latest["close"] < prev["close"] and latest["rsi"] > prev["rsi"]:
        long_score += 0.05
    
    # 4. MACD
    macd_hist = latest["macd_hist"]
    prev_macd_hist = prev["macd_hist"]
    if not pd.isna(macd_hist) and not pd.isna(prev_macd_hist):
        if macd_hist > 0 and macd_hist > prev_macd_hist:
            long_score += 0.10; confirmations_long += 1
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            short_score += 0.10; confirmations_short += 1
    
    if not pd.isna(prev["macd"]) and not pd.isna(latest["macd"]):
        if prev["macd"] < prev["macd_signal"] and latest["macd"] > latest["macd_signal"]:
            long_score += 0.10; confirmations_long += 1
        elif prev["macd"] > prev["macd_signal"] and latest["macd"] < latest["macd_signal"]:
            short_score += 0.10; confirmations_short += 1
    
    # 5. BOLLINGER BANDS
    bb_pos = latest["bb_position"]
    if not pd.isna(bb_pos):
        if bb_pos < 0.1:
            long_score += 0.15; confirmations_long += 1
        elif bb_pos > 0.9:
            short_score += 0.15; confirmations_short += 1
    
    bb_w = latest["bb_width"]
    if not pd.isna(bb_w):
        avg_bb = window["bb_width"].rolling(20).mean().iloc[-1]
        if not pd.isna(avg_bb) and bb_w < avg_bb * 0.7:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05
    
    # 6. VOLUME
    if volume_ratio >= 0.5:
        if long_score > short_score: long_score += 0.10
        elif short_score > long_score: short_score += 0.10
    
    if latest["obv"] > latest["obv_ema"]:
        long_score += 0.03
    else:
        short_score += 0.03
    
    # 7. STOCHASTIC
    sk = latest["stoch_k"]
    sd = latest["stoch_d"]
    if not pd.isna(sk) and not pd.isna(sd):
        if sk < 20 and sk > sd:
            long_score += 0.10; confirmations_long += 1
        elif sk > 80 and sk < sd:
            short_score += 0.10; confirmations_short += 1
    
    # 8. DIVERGENCE (simplified)
    lookback = min(10, len(window) - 2)
    if lookback > 3:
        recent = window.tail(lookback)
        min_idx_loc = recent["close"].idxmin()
        max_idx_loc = recent["close"].idxmax()
        rsi_at_min = recent.loc[min_idx_loc, "rsi"]
        rsi_at_max = recent.loc[max_idx_loc, "rsi"]
        if latest["close"] <= recent["close"].min() * 1.01 and latest["rsi"] > rsi_at_min + 5:
            div_str = min(1.0, (latest["rsi"] - rsi_at_min) / 20)
            long_score += 0.25 * div_str; confirmations_long += 1
        if latest["close"] >= recent["close"].max() * 0.99 and latest["rsi"] < rsi_at_max - 5:
            div_str = min(1.0, (rsi_at_max - latest["rsi"]) / 20)
            short_score += 0.25 * div_str; confirmations_short += 1
    
    # ADX filter (v4.0 threshold = 22)
    adx = latest["adx"] if not pd.isna(latest["adx"]) else 20.0
    MIN_ADX = 22
    if adx < MIN_ADX:
        long_score = 0.0
        short_score = 0.0
        return 0, 0.0, 0.0
    elif adx < 20:
        long_score *= 0.7
        short_score *= 0.7
    elif adx > 40:
        long_score *= 1.15
        short_score *= 1.15
    
    # Bear market protection
    if latest["ema_fast"] < latest["ema_medium"] < latest["ema_slow"] and latest["close"] < latest["ema_slow"]:
        long_score *= 0.3
        short_score *= 1.1
    
    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)
    
    # Confluence gate (MIN_CONFIRMATIONS = 3)
    MIN_CONFIRMATIONS = 3
    MIN_STRENGTH = 0.67
    
    # Dynamic SL
    atr_pct = latest["atr_pct"] if not pd.isna(latest.get("atr_pct", float("nan"))) else 1.0
    sl_pct = 0.008
    if atr_pct < 0.8:
        sl_pct = 0.006
    elif atr_pct < 1.5:
        sl_pct = 0.008
    else:
        sl_pct = 0.015
    
    if long_score > short_score and long_score >= MIN_STRENGTH and confirmations_long >= MIN_CONFIRMATIONS:
        return 1, long_score, sl_pct
    elif short_score > long_score and short_score >= MIN_STRENGTH and confirmations_short >= MIN_CONFIRMATIONS:
        return -1, short_score, sl_pct
    
    return 0, max(long_score, short_score), sl_pct

# ============================================================
# SIMULATION ENGINE (identical for both strategies)
# ============================================================
def run_strategy(data: Dict[str, pd.DataFrame], strategy: str, cfg: dict,
                 start: pd.Timestamp, end: pd.Timestamp) -> List[Tuple[pd.Timestamp, float]]:
    """Run strategy across all symbols, return list of (timestamp, net_return) per trade."""
    all_rets = []
    
    for symbol, df in data.items():
        d = df[(df.index >= start) & (df.index <= end)]
        if len(d) < 260:
            continue
        
        pos = 0      # 0=flat, 1=long, -1=short
        ep = 0.0     # entry price
        ent_i = 0    # entry bar index
        day_count: Dict[str, int] = {}
        sym_rets: List[Tuple[pd.Timestamp, float]] = []
        
        for i in range(220, len(d) - 1):
            ts = d.index[i]
            row = d.iloc[i]
            nxt = d.iloc[i + 1]
            
            if pos == 0:
                # Hour filter
                if ts.hour in BAD_HOURS:
                    continue
                # Max 1 trade per day per symbol
                day = ts.date().isoformat()
                if day_count.get(day, 0) >= 1:
                    continue
                
                # Generate signal based on strategy
                sig = 0
                if strategy == "v4":
                    sig = v4_signal(row, cfg)
                elif strategy == "multifactor":
                    direction, strength, sl_pct_raw = multifactor_signal(df, df.index.get_loc(ts), symbol)
                    sig = direction
                
                if sig == 0:
                    continue
                
                op = float(nxt["open"])
                if sig == 1:
                    ep = op * (1 + SLIPPAGE_PER_SIDE)
                else:
                    ep = op * (1 - SLIPPAGE_PER_SIDE)
                pos = sig
                ent_i = i + 1
                day_count[day] = day_count.get(day, 0) + 1
                continue
            
            # Exit logic (same for both strategies — ATR-based SL/TP)
            bars = i - ent_i
            a = float(row["atr"])
            if not math.isfinite(a) or a <= 0:
                a = float(row["close"]) * 0.01
            
            sl_mult = cfg.get("sl", 1.2)
            tp_mult = cfg.get("tp", 2.0)
            
            if pos == 1:  # Long
                sl = ep - sl_mult * a
                tp = ep + tp_mult * a
                hsl = float(row["low"]) <= sl
                htp = float(row["high"]) >= tp
                if hsl and htp:
                    xr = sl  # Conservative
                elif hsl:
                    xr = sl
                elif htp:
                    xr = tp
                elif bars >= MAX_HOLD:
                    xr = float(nxt["open"])
                else:
                    continue
                ex = xr * (1 - SLIPPAGE_PER_SIDE)
                gross = (ex / ep) - 1.0
            else:  # Short
                sl = ep + sl_mult * a
                tp = ep - tp_mult * a
                hsl = float(row["high"]) >= sl
                htp = float(row["low"]) <= tp
                if hsl and htp:
                    xr = sl
                elif hsl:
                    xr = sl
                elif htp:
                    xr = tp
                elif bars >= MAX_HOLD:
                    xr = float(nxt["open"])
                else:
                    continue
                ex = xr * (1 + SLIPPAGE_PER_SIDE)
                gross = (ep / ex) - 1.0
            
            net = gross - 2 * FEE_PER_SIDE
            sym_rets.append((ts, net))
            pos = 0
        
        all_rets.extend(sym_rets)
    
    return all_rets

def summarize(rets: List[Tuple[pd.Timestamp, float]], alloc: float = ALLOC) -> dict:
    if not rets:
        return {"trades": 0, "ret": 0, "pf": 0, "wr": 0, "dd": 0}
    
    eq = 1.0
    peak = 1.0
    wins, losses = [], []
    dd = 0.0
    
    for _, r in sorted(rets, key=lambda x: x[0]):
        pnl = eq * alloc * r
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
        "wr": 100.0 * len(wins) / len(rets),
        "dd": dd,
        "equity_final": eq,
    }

def per_symbol(data, strategy, cfg, start, end):
    results = {}
    for sym in sorted(data.keys()):
        sym_data = {sym: data[sym]}
        rets = run_strategy(sym_data, strategy, cfg, start, end)
        results[sym] = summarize(rets)
    return results

# ============================================================
# MAIN
# ============================================================
def main():
    print("=" * 90)
    print("  HEAD-TO-HEAD BACKTEST: multifactor_v3 vs v4 momentum-short")
    print("  Same data, same fees, same universe, same time period")
    print("=" * 90)
    
    # Load data
    data = {}
    for sym in UNIVERSE:
        df = load_15m(sym)
        if df is None:
            print(f"  SKIP {sym}: no data")
            continue
        df = add_multifactor_indicators(df)  # Superset of v4 indicators
        data[sym] = df
        print(f"  Loaded {sym}: {len(df)} bars ({df.index[0].date()} → {df.index[-1].date()})")
    
    if len(data) < 3:
        print("Not enough data!")
        return
    
    # V4 config
    v4_cfg = {"ret": 0.012, "vol": 0.8, "sl": 1.2, "tp": 2.0}
    # V5 config (tighter filters, bigger TP)
    v5_cfg = {"ret": 0.014, "vol": 1.0, "sl": 1.2, "tp": 2.4}
    # Multifactor uses same SL/TP structure for fair comparison
    mf_cfg = {"sl": 1.2, "tp": 2.0}
    
    strategies = [
        ("v4 momentum-short", "v4", v4_cfg),
        ("v5 jackpot-short", "v4", v5_cfg),
        ("multifactor_v3", "multifactor", mf_cfg),
    ]
    
    periods = [
        ("IN-SAMPLE", IS_START, IS_END),
        ("OUT-OF-SAMPLE", OOS_START, OOS_END),
    ]
    
    for period_name, start, end in periods:
        print(f"\n{'=' * 90}")
        print(f"  {period_name}: {start.date()} → {end.date()}")
        print(f"{'=' * 90}")
        
        for strat_name, strat_key, cfg in strategies:
            rets = run_strategy(data, strat_key, cfg, start, end)
            s = summarize(rets)
            
            # Per-symbol
            ps = per_symbol(data, strat_key, cfg, start, end)
            
            coins_positive = sum(1 for v in ps.values() if v["ret"] > 0)
            
            marker = "✅" if s["ret"] > 0 and s["pf"] > 1.0 else "❌"
            print(f"\n  {marker} {strat_name}")
            print(f"    Trades: {s['trades']:>4}  |  Return: {s['ret']:>+7.2f}%  |  PF: {s['pf']:.2f}  |  WR: {s['wr']:.1f}%  |  DD: {s['dd']:.1f}%")
            print(f"    $50 → ${50 * s['equity_final']:.2f}  |  Coins +/-: {coins_positive}/{len(ps)}")
            
            for sym, ss in sorted(ps.items()):
                m = "+" if ss["ret"] > 0 else "-"
                print(f"      {m} {sym:<12} {ss['trades']:>3}T  ret={ss['ret']:>+7.2f}%  pf={ss['pf']:>5.2f}  wr={ss['wr']:>5.1f}%")
    
    # Final verdict
    print(f"\n{'=' * 90}")
    print("  VERDICT")
    print(f"{'=' * 90}")
    
    v4_oos = summarize(run_strategy(data, "v4", v4_cfg, OOS_START, OOS_END))
    v5_oos = summarize(run_strategy(data, "v4", v5_cfg, OOS_START, OOS_END))
    mf_oos = summarize(run_strategy(data, "multifactor", mf_cfg, OOS_START, OOS_END))
    
    results = [("v4", v4_oos), ("v5", v5_oos), ("multifactor_v3", mf_oos)]
    best = max(results, key=lambda x: (x[1]["pf"], x[1]["ret"]))
    
    print(f"\n  🏆 {best[0]} WINS on OOS")
    print(f"     ret={best[1]['ret']:+.2f}%  pf={best[1]['pf']:.2f}  wr={best[1]['wr']:.1f}%  dd={best[1]['dd']:.1f}%")
    for name, s in results:
        if name != best[0]:
            print(f"     vs {name}: ret={s['ret']:+.2f}%  pf={s['pf']:.2f}  wr={s['wr']:.1f}%  dd={s['dd']:.1f}%")
    
    print()

if __name__ == "__main__":
    main()
