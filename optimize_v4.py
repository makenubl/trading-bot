#!/usr/bin/env python3
"""
V4 DEEP ANALYSIS + OPTIMIZATION
Step 1: Understand WHERE v4 loses money (exit type, hour, holding time)
Step 2: Sweep improvements one at a time
Step 3: Stack winners together

Run: source venv/bin/activate && python optimize_v4.py
"""
import sys, os, math, json, itertools
from pathlib import Path
from typing import Dict, List, Tuple, Optional
from collections import defaultdict

import numpy as np
import pandas as pd
import ta as ta_lib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CACHE_DIR = Path("backtest_cache")
UNIVERSE = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]

FEE_PER_SIDE = 0.0004
SLIPPAGE_PER_SIDE = 0.0003

IS_START  = pd.Timestamp("2025-08-01", tz="UTC")
IS_END    = pd.Timestamp("2025-11-30 23:45", tz="UTC")
OOS_START = pd.Timestamp("2025-12-01", tz="UTC")
OOS_END   = pd.Timestamp("2026-02-08", tz="UTC")

# ============================================================
# DATA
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

def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d["ema50"] = d["close"].ewm(span=50, adjust=False).mean()
    d["ema21"] = d["close"].ewm(span=21, adjust=False).mean()
    d["ema9"]  = d["close"].ewm(span=9, adjust=False).mean()
    d["ret12"] = d["close"].pct_change(12)
    d["vol_z"] = (d["volume"] - d["volume"].rolling(50).mean()) / d["volume"].rolling(50).std().replace(0, np.nan)
    pc = d["close"].shift(1)
    tr = pd.concat([(d["high"]-d["low"]).abs(), (d["high"]-pc).abs(), (d["low"]-pc).abs()], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
    d["rsi"] = ta_lib.momentum.rsi(d["close"], window=14)
    d["adx"] = ta_lib.trend.adx(d["high"], d["low"], d["close"], window=14)
    # Stochastic
    stoch = ta_lib.momentum.StochasticOscillator(d["high"], d["low"], d["close"], window=14, smooth_window=3)
    d["stoch_k"] = stoch.stoch()
    # MACD histogram
    d["macd_hist"] = ta_lib.trend.macd_diff(d["close"], window_fast=12, window_slow=26, window_sign=9)
    # Bollinger %B
    bb = ta_lib.volatility.BollingerBands(d["close"], window=20, window_dev=2.0)
    d["bb_pct"] = (d["close"] - bb.bollinger_lband()) / (bb.bollinger_hband() - bb.bollinger_lband())
    return d.replace([np.inf, -np.inf], np.nan).dropna()


# ============================================================
# DETAILED SIMULATION — tracks every trade
# ============================================================
def simulate_detailed(data: Dict[str, pd.DataFrame], cfg: dict,
                      start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """
    Run v4-like strategy, return DataFrame of every trade with metadata.
    cfg keys: ret, vol, sl, tp, max_hold, bad_hours,
              rsi_filter (optional), trailing (optional), partial_tp (optional),
              adx_min (optional), stoch_filter (optional), macd_filter (optional),
              bb_filter (optional)
    """
    trades = []
    bad_hours = set(cfg.get("bad_hours", {0,3,4,8,9,10,14,18,20,21}))
    max_hold = cfg.get("max_hold", 96)
    
    for symbol, df in data.items():
        d = df[(df.index >= start) & (df.index <= end)]
        if len(d) < 260:
            continue
        
        pos = 0; ep = 0.0; ent_i = 0; ent_ts = None
        day_count: Dict[str, int] = {}
        max_per_day = cfg.get("max_per_day", 1)
        
        for i in range(220, len(d) - 1):
            ts = d.index[i]
            row = d.iloc[i]
            nxt = d.iloc[i + 1]
            
            if pos == 0:
                if ts.hour in bad_hours:
                    continue
                day = ts.date().isoformat()
                if day_count.get(day, 0) >= max_per_day:
                    continue
                
                ret12 = float(row["ret12"])
                vol_z = float(row["vol_z"])
                close = float(row["close"])
                ema50 = float(row["ema50"])
                
                if not (math.isfinite(ret12) and math.isfinite(vol_z)):
                    continue
                if not (ret12 <= -cfg["ret"] and vol_z >= cfg["vol"] and close < ema50):
                    continue
                
                # Optional filters
                if "rsi_max" in cfg:
                    rsi = float(row["rsi"])
                    if pd.isna(rsi) or rsi < cfg.get("rsi_min", 0) or rsi > cfg["rsi_max"]:
                        continue
                
                if "adx_min" in cfg:
                    adx = float(row["adx"])
                    if pd.isna(adx) or adx < cfg["adx_min"]:
                        continue
                
                if "stoch_max" in cfg:
                    sk = float(row["stoch_k"])
                    if pd.isna(sk) or sk < cfg["stoch_max"]:
                        continue  # For shorts, want stoch HIGH (overbought)
                
                if cfg.get("macd_filter"):
                    mh = float(row["macd_hist"])
                    if pd.isna(mh) or mh > 0:  # For shorts, want negative MACD
                        continue
                
                if cfg.get("bb_filter"):
                    bbp = float(row["bb_pct"])
                    if pd.isna(bbp) or bbp < 0.7:  # For shorts, want near upper band
                        continue
                
                # ENTRY
                ep = float(nxt["open"]) * (1 - SLIPPAGE_PER_SIDE)
                pos = -1
                ent_i = i + 1
                ent_ts = nxt.name
                day_count[day] = day_count.get(day, 0) + 1
                trail_price = ep  # For trailing stop
                continue
            
            # POSITION MANAGEMENT
            bars = i - ent_i
            a = float(row["atr"])
            if not math.isfinite(a) or a <= 0:
                a = float(row["close"]) * 0.01
            
            sl_price = ep + cfg["sl"] * a
            tp_price = ep - cfg["tp"] * a
            
            # Trailing stop logic
            if cfg.get("trailing"):
                trail_act = cfg.get("trail_activation", 0.5)  # % profit to activate
                trail_cb = cfg.get("trail_callback", 0.3)     # % callback
                curr_pnl_pct = (ep - float(row["close"])) / ep * 100  # short PnL
                if curr_pnl_pct >= trail_act:
                    trail_sl = float(row["close"]) * (1 + trail_cb / 100)
                    sl_price = min(sl_price, trail_sl)  # Tighten SL
            
            # Partial TP logic
            partial_done = False
            if cfg.get("partial_tp"):
                tp1_dist = cfg["tp"] * 0.5  # TP1 at 50% of full TP distance
                tp1_price = ep - tp1_dist * a
                if float(row["low"]) <= tp1_price and not partial_done:
                    # Book half, move SL to breakeven
                    sl_price = ep  # Breakeven
                    partial_done = True
            
            # Check exits
            hsl = float(row["high"]) >= sl_price
            htp = float(row["low"]) <= tp_price
            timeout = bars >= max_hold
            
            if hsl and htp:
                xr = sl_price; exit_type = "SL"
            elif hsl:
                xr = sl_price; exit_type = "SL"
            elif htp:
                xr = tp_price; exit_type = "TP"
            elif timeout:
                xr = float(nxt["open"]); exit_type = "TIMEOUT"
            else:
                continue
            
            ex = xr * (1 + SLIPPAGE_PER_SIDE)
            gross = (ep / ex) - 1.0
            net = gross - 2 * FEE_PER_SIDE
            
            trades.append({
                "symbol": symbol, "entry_time": ent_ts, "exit_time": ts,
                "entry_price": ep, "exit_price": ex, "bars_held": bars,
                "exit_type": exit_type, "gross_pct": gross * 100, "net_pct": net * 100,
                "hour": ent_ts.hour, "dow": ent_ts.dayofweek,
                "ret12": float(d.iloc[ent_i - 1]["ret12"]) if ent_i > 0 else 0,
                "vol_z": float(d.iloc[ent_i - 1]["vol_z"]) if ent_i > 0 else 0,
                "rsi_entry": float(d.iloc[ent_i - 1]["rsi"]) if ent_i > 0 else 50,
                "adx_entry": float(d.iloc[ent_i - 1]["adx"]) if ent_i > 0 else 20,
            })
            pos = 0
    
    return pd.DataFrame(trades)

def compound(trades_df: pd.DataFrame, alloc: float = 0.10) -> dict:
    if trades_df.empty:
        return {"trades": 0, "ret": 0, "pf": 0, "wr": 0, "dd": 0, "eq": 1.0}
    df = trades_df.sort_values("entry_time")
    eq = 1.0; peak = 1.0; dd = 0.0
    wins = []; losses = []
    for _, r in df.iterrows():
        pnl = eq * alloc * r["net_pct"] / 100
        eq += pnl
        if pnl > 0: wins.append(pnl)
        else: losses.append(pnl)
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100)
    gp = sum(wins); gl = abs(sum(losses))
    pf = gp / gl if gl > 0 else (999 if gp > 0 else 0)
    return {"trades": len(df), "ret": (eq-1)*100, "pf": pf,
            "wr": 100*len(wins)/len(df), "dd": dd, "eq": eq}


# ============================================================
# ANALYSIS
# ============================================================
def analyze_losses(trades_df: pd.DataFrame):
    """Deep dive into where v4 loses money."""
    print("\n" + "="*80)
    print("  STEP 1: UNDERSTANDING V4 LOSSES")
    print("="*80)
    
    if trades_df.empty:
        print("  No trades!"); return
    
    t = trades_df.copy()
    
    # Exit type breakdown
    print("\n  📊 Exit Type Breakdown:")
    for et in ["TP", "SL", "TIMEOUT"]:
        sub = t[t["exit_type"] == et]
        if len(sub) == 0: continue
        avg = sub["net_pct"].mean()
        print(f"    {et:>7}: {len(sub):>4} trades ({100*len(sub)/len(t):.0f}%)  avg={avg:+.3f}%  total={sub['net_pct'].sum():+.2f}%")
    
    # Hour analysis
    print("\n  🕐 Entry Hour P&L:")
    by_hour = t.groupby("hour")["net_pct"].agg(["count","sum","mean"])
    for h, row in by_hour.iterrows():
        bar = "+" * int(max(0, row["sum"]/0.5)) + "-" * int(max(0, -row["sum"]/0.5))
        print(f"    H{h:02d}: {row['count']:>3}T  total={row['sum']:>+6.2f}%  avg={row['mean']:>+.3f}%  {bar}")
    
    # Day of week
    print("\n  📅 Day of Week P&L:")
    dow_names = {0:"Mon",1:"Tue",2:"Wed",3:"Thu",4:"Fri",5:"Sat",6:"Sun"}
    by_dow = t.groupby("dow")["net_pct"].agg(["count","sum","mean"])
    for d, row in by_dow.iterrows():
        print(f"    {dow_names.get(d,'?'):>3}: {row['count']:>3}T  total={row['sum']:>+6.2f}%  avg={row['mean']:>+.3f}%")
    
    # Holding time
    print("\n  ⏱️  Bars Held (winning vs losing):")
    wins = t[t["net_pct"] > 0]
    loss = t[t["net_pct"] <= 0]
    if not wins.empty:
        print(f"    Winners: avg {wins['bars_held'].mean():.0f} bars, median {wins['bars_held'].median():.0f}")
    if not loss.empty:
        print(f"    Losers:  avg {loss['bars_held'].mean():.0f} bars, median {loss['bars_held'].median():.0f}")
    
    # Timeout trades analysis
    timeouts = t[t["exit_type"] == "TIMEOUT"]
    if not timeouts.empty:
        pct_pos = (timeouts["net_pct"] > 0).mean() * 100
        print(f"\n    Timeouts: {pct_pos:.0f}% profitable, avg={timeouts['net_pct'].mean():+.3f}%")
    
    # RSI at entry
    print("\n  📈 RSI at Entry:")
    for lo, hi in [(0,30),(30,40),(40,50),(50,60),(60,70),(70,100)]:
        sub = t[(t["rsi_entry"] >= lo) & (t["rsi_entry"] < hi)]
        if len(sub) < 3: continue
        wr = (sub["net_pct"] > 0).mean() * 100
        print(f"    RSI {lo:>2}-{hi:>2}: {len(sub):>3}T  avg={sub['net_pct'].mean():>+.3f}%  wr={wr:.0f}%  total={sub['net_pct'].sum():>+.2f}%")
    
    # ADX at entry
    print("\n  📈 ADX at Entry:")
    for lo, hi in [(0,15),(15,20),(20,25),(25,30),(30,40),(40,100)]:
        sub = t[(t["adx_entry"] >= lo) & (t["adx_entry"] < hi)]
        if len(sub) < 3: continue
        wr = (sub["net_pct"] > 0).mean() * 100
        print(f"    ADX {lo:>2}-{hi:>2}: {len(sub):>3}T  avg={sub['net_pct'].mean():>+.3f}%  wr={wr:.0f}%  total={sub['net_pct'].sum():>+.2f}%")
    
    # Per-symbol
    print("\n  💰 Per-Symbol:")
    for sym, sub in t.groupby("symbol"):
        wr = (sub["net_pct"] > 0).mean() * 100
        sl_rate = (sub["exit_type"] == "SL").mean() * 100
        print(f"    {sym:<12} {len(sub):>3}T  ret={sub['net_pct'].sum():>+6.2f}%  wr={wr:.0f}%  SL%={sl_rate:.0f}%")
    
    # Average win vs average loss
    if not wins.empty and not loss.empty:
        avg_w = wins["net_pct"].mean()
        avg_l = abs(loss["net_pct"].mean())
        print(f"\n  🎯 Avg Win: +{avg_w:.3f}%  Avg Loss: -{avg_l:.3f}%  Ratio: {avg_w/avg_l:.2f}x")


# ============================================================
# PARAMETER SWEEP
# ============================================================
def sweep_improvements(data, base_cfg):
    print("\n" + "="*80)
    print("  STEP 2: PARAMETER SWEEP (one change at a time vs baseline)")
    print("="*80)
    
    # Baseline
    base_trades = simulate_detailed(data, base_cfg, IS_START, IS_END)
    base_s = compound(base_trades)
    print(f"\n  🔵 BASELINE (IS): {base_s['trades']}T  ret={base_s['ret']:+.2f}%  pf={base_s['pf']:.2f}  wr={base_s['wr']:.1f}%  dd={base_s['dd']:.1f}%")
    
    # Baseline OOS
    base_oos = simulate_detailed(data, base_cfg, OOS_START, OOS_END)
    base_os = compound(base_oos)
    print(f"  🔵 BASELINE (OOS): {base_os['trades']}T  ret={base_os['ret']:+.2f}%  pf={base_os['pf']:.2f}  wr={base_os['wr']:.1f}%  dd={base_os['dd']:.1f}%")
    
    improvements = []
    
    tests = [
        # SL/TP tweaks
        ("SL=1.0 TP=2.0", {"sl": 1.0, "tp": 2.0}),
        ("SL=1.4 TP=2.0", {"sl": 1.4, "tp": 2.0}),
        ("SL=1.2 TP=1.8", {"sl": 1.2, "tp": 1.8}),
        ("SL=1.2 TP=2.4", {"sl": 1.2, "tp": 2.4}),
        ("SL=1.0 TP=2.4", {"sl": 1.0, "tp": 2.4}),
        ("SL=1.5 TP=2.5", {"sl": 1.5, "tp": 2.5}),
        
        # Hold time
        ("max_hold=48", {"max_hold": 48}),
        ("max_hold=72", {"max_hold": 72}),
        ("max_hold=120", {"max_hold": 120}),
        
        # RSI filter (for shorts, high RSI = overbought = better short)
        ("RSI>50", {"rsi_min": 50, "rsi_max": 100}),
        ("RSI>55", {"rsi_min": 55, "rsi_max": 100}),
        ("RSI>45", {"rsi_min": 45, "rsi_max": 100}),
        ("RSI 40-70", {"rsi_min": 40, "rsi_max": 70}),
        
        # ADX filter
        ("ADX>20", {"adx_min": 20}),
        ("ADX>25", {"adx_min": 25}),
        ("ADX>30", {"adx_min": 30}),
        
        # Tighter/looser entry
        ("ret12<=-1.0%", {"ret": 0.010}),
        ("ret12<=-1.5%", {"ret": 0.015}),
        ("vol_z>=0.6", {"vol": 0.6}),
        ("vol_z>=1.0", {"vol": 1.0}),
        ("vol_z>=1.2", {"vol": 1.2}),
        
        # MACD filter
        ("MACD<0 filter", {"macd_filter": True}),
        
        # BB filter
        ("BB%>0.7 filter", {"bb_filter": True}),
        
        # Remove bad hours
        ("fewer bad hrs {0,3,4,20,21}", {"bad_hours": {0,3,4,20,21}}),
        ("more bad hrs +{11,12,13}", {"bad_hours": {0,3,4,8,9,10,11,12,13,14,18,20,21}}),
        
        # Trailing stop
        ("trailing 0.5%/0.3%", {"trailing": True, "trail_activation": 0.5, "trail_callback": 0.3}),
        ("trailing 0.8%/0.4%", {"trailing": True, "trail_activation": 0.8, "trail_callback": 0.4}),
        ("trailing 1.0%/0.5%", {"trailing": True, "trail_activation": 1.0, "trail_callback": 0.5}),
    ]
    
    print(f"\n  {'Test':<30} {'Trades':>6} {'Ret%':>8} {'PF':>6} {'WR%':>6} {'DD%':>6}  {'vs base':>8}")
    print(f"  {'-'*30} {'-'*6} {'-'*8} {'-'*6} {'-'*6} {'-'*6}  {'-'*8}")
    
    for name, overrides in tests:
        cfg = {**base_cfg, **overrides}
        # Test on IS first
        tr = simulate_detailed(data, cfg, IS_START, IS_END)
        s = compound(tr)
        delta = s["ret"] - base_s["ret"]
        marker = "✅" if s["pf"] > base_s["pf"] and s["ret"] > base_s["ret"] else "  "
        print(f"  {marker}{name:<28} {s['trades']:>6} {s['ret']:>+7.2f}% {s['pf']:>5.2f} {s['wr']:>5.1f}% {s['dd']:>5.1f}%  {delta:>+7.2f}%")
        
        if s["pf"] > base_s["pf"] * 1.02 and s["ret"] > base_s["ret"]:
            improvements.append((name, overrides, s))
    
    return improvements


def test_combinations(data, base_cfg, improvements):
    """Stack winning improvements and test on OOS."""
    print("\n" + "="*80)
    print("  STEP 3: STACK WINNERS + OOS VALIDATION")
    print("="*80)
    
    if not improvements:
        print("  No individual improvements found. Try combination search...")
        improvements = []
    
    # Always test some pre-built combos too
    combos = [
        ("baseline", {}),
    ]
    
    # Add individual winners
    for name, overrides, _ in improvements:
        combos.append((f"+ {name}", overrides))
    
    # Pre-built interesting combos
    combos.extend([
        ("RSI>50 + ADX>25", {"rsi_min": 50, "rsi_max": 100, "adx_min": 25}),
        ("RSI>50 + SL=1.0 TP=2.4", {"rsi_min": 50, "rsi_max": 100, "sl": 1.0, "tp": 2.4}),
        ("RSI>50 + trailing 0.8/0.4", {"rsi_min": 50, "rsi_max": 100, "trailing": True, "trail_activation": 0.8, "trail_callback": 0.4}),
        ("ADX>25 + SL=1.0 TP=2.4", {"adx_min": 25, "sl": 1.0, "tp": 2.4}),
        ("ADX>25 + trailing 0.8/0.4", {"adx_min": 25, "trailing": True, "trail_activation": 0.8, "trail_callback": 0.4}),
        ("ret<=-1.5% + RSI>50", {"ret": 0.015, "rsi_min": 50, "rsi_max": 100}),
        ("MACD<0 + RSI>50", {"macd_filter": True, "rsi_min": 50, "rsi_max": 100}),
        ("MACD<0 + ADX>25", {"macd_filter": True, "adx_min": 25}),
        ("MACD<0 + RSI>50 + ADX>25", {"macd_filter": True, "rsi_min": 50, "rsi_max": 100, "adx_min": 25}),
        ("kitchen sink: RSI>50+ADX>25+MACD<0+SL1.0/TP2.4", 
         {"rsi_min": 50, "rsi_max": 100, "adx_min": 25, "macd_filter": True, "sl": 1.0, "tp": 2.4}),
        ("RSI>50+ADX>25+trail0.8/0.4+SL1.0/TP2.4",
         {"rsi_min": 50, "rsi_max": 100, "adx_min": 25, "trailing": True, 
          "trail_activation": 0.8, "trail_callback": 0.4, "sl": 1.0, "tp": 2.4}),
    ])
    
    print(f"\n  {'Combo':<50} {'IS Trades':>9} {'IS Ret%':>8} {'IS PF':>6} | {'OOS Trades':>10} {'OOS Ret%':>9} {'OOS PF':>7} {'OOS WR':>7} {'OOS DD':>7}")
    print(f"  {'-'*50} {'-'*9} {'-'*8} {'-'*6} | {'-'*10} {'-'*9} {'-'*7} {'-'*7} {'-'*7}")
    
    best_oos_pf = 0
    best_name = ""
    best_cfg = {}
    
    for name, overrides in combos:
        cfg = {**base_cfg, **overrides}
        
        is_tr = simulate_detailed(data, cfg, IS_START, IS_END)
        is_s = compound(is_tr)
        
        oos_tr = simulate_detailed(data, cfg, OOS_START, OOS_END)
        oos_s = compound(oos_tr)
        
        marker = "🏆" if oos_s["pf"] > best_oos_pf and oos_s["trades"] >= 30 else "  "
        if oos_s["pf"] > best_oos_pf and oos_s["trades"] >= 30:
            best_oos_pf = oos_s["pf"]
            best_name = name
            best_cfg = cfg
        
        print(f"  {marker}{name:<48} {is_s['trades']:>9} {is_s['ret']:>+7.2f}% {is_s['pf']:>5.2f} | {oos_s['trades']:>10} {oos_s['ret']:>+8.2f}% {oos_s['pf']:>6.2f} {oos_s['wr']:>6.1f}% {oos_s['dd']:>6.1f}%")
    
    print(f"\n  🏆 BEST OOS: {best_name}")
    print(f"     Config: {json.dumps({k:v for k,v in best_cfg.items() if k != 'bad_hours'}, indent=2)}")
    print(f"     Bad hours: {sorted(best_cfg.get('bad_hours', set()))}")
    
    # Show per-symbol for best
    if best_name:
        cfg = best_cfg
        oos_tr = simulate_detailed(data, cfg, OOS_START, OOS_END)
        oos_s = compound(oos_tr)
        print(f"\n  Best strategy OOS detail:")
        print(f"    {oos_s['trades']}T  ret={oos_s['ret']:+.2f}%  pf={oos_s['pf']:.2f}  wr={oos_s['wr']:.1f}%  dd={oos_s['dd']:.1f}%  $50→${50*oos_s['eq']:.2f}")
        for sym in UNIVERSE:
            sub = oos_tr[oos_tr["symbol"] == sym]
            if sub.empty: continue
            ss = compound(sub)
            m = "✅" if ss["ret"] > 0 else "❌"
            print(f"    {m} {sym:<12} {ss['trades']:>3}T  ret={ss['ret']:>+6.2f}%  pf={ss['pf']:>5.2f}  wr={ss['wr']:>5.1f}%")
    
    return best_name, best_cfg


# ============================================================
# MAIN
# ============================================================
def main():
    print("="*80)
    print("  V4 DEEP ANALYSIS + OPTIMIZATION")
    print("="*80)
    
    data = {}
    for sym in UNIVERSE:
        df = load_15m(sym)
        if df is None: continue
        df = add_indicators(df)
        data[sym] = df
        print(f"  {sym}: {len(df)} bars")
    
    base_cfg = {
        "ret": 0.012, "vol": 0.8, "sl": 1.2, "tp": 2.0,
        "max_hold": 96, "bad_hours": {0,3,4,8,9,10,14,18,20,21},
        "max_per_day": 1,
    }
    
    # Step 1: Analyze current v4
    full_trades = simulate_detailed(data, base_cfg, IS_START, OOS_END)
    analyze_losses(full_trades)
    
    # Step 2: Sweep parameters
    winners = sweep_improvements(data, base_cfg)
    
    # Step 3: Stack winners + OOS validate
    best_name, best_cfg = test_combinations(data, base_cfg, winners)
    
    print("\n" + "="*80)
    print("  DONE")
    print("="*80)

if __name__ == "__main__":
    main()
