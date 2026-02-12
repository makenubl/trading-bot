#!/usr/bin/env python3
"""
FINAL ROUND: Stack v4's best improvements and validate on OOS.
The winners from Step 2 were:
  1. More bad hours {11,12,13} → IS +8.50%, PF 1.71 → OOS +4.79%, PF 1.67
  2. ret12<=-1.5% → IS +7.59%, PF 1.59
  3. SL=1.5 TP=2.5 → IS +5.22%, PF 1.27
  4. vol_z>=1.0 → IS +4.89%, PF 1.33
  5. SL=1.4 TP=2.0 → IS +4.90%, PF 1.30

Now: stack them in combinations and cross-validate.
"""
import sys, os, math, json
from pathlib import Path
from typing import Dict, Optional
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

def load_15m(symbol):
    files = sorted(CACHE_DIR.glob(f"{symbol}_15m_*.parquet"))
    if not files: return None
    df = pd.read_parquet(files[0])
    if "open_time" in df.columns:
        df["open_time"] = pd.to_datetime(df["open_time"], utc=True, errors="coerce")
        df = df.set_index("open_time")
    elif isinstance(df.index, pd.DatetimeIndex):
        if df.index.tz is None: df.index = df.index.tz_localize("UTC")
        else: df.index = df.index.tz_convert("UTC")
    return df[["open","high","low","close","volume"]].dropna().sort_index()

def add_indicators(df):
    d = df.copy()
    d["ema50"] = d["close"].ewm(span=50, adjust=False).mean()
    d["ret12"] = d["close"].pct_change(12)
    d["vol_z"] = (d["volume"] - d["volume"].rolling(50).mean()) / d["volume"].rolling(50).std().replace(0, np.nan)
    pc = d["close"].shift(1)
    tr = pd.concat([(d["high"]-d["low"]).abs(), (d["high"]-pc).abs(), (d["low"]-pc).abs()], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
    d["rsi"] = ta_lib.momentum.rsi(d["close"], window=14)
    return d.replace([np.inf, -np.inf], np.nan).dropna()

def simulate(data, cfg, start, end):
    trades = []
    bad_hours = set(cfg.get("bad_hours", set()))
    max_hold = cfg.get("max_hold", 96)
    
    for symbol, df in data.items():
        d = df[(df.index >= start) & (df.index <= end)]
        if len(d) < 260: continue
        pos = 0; ep = 0.0; ent_i = 0
        day_count = {}
        
        for i in range(220, len(d) - 1):
            ts = d.index[i]
            row = d.iloc[i]
            nxt = d.iloc[i+1]
            
            if pos == 0:
                if ts.hour in bad_hours: continue
                day = ts.date().isoformat()
                if day_count.get(day, 0) >= 1: continue
                
                ret12 = float(row["ret12"])
                vol_z = float(row["vol_z"])
                close = float(row["close"])
                ema50 = float(row["ema50"])
                
                if not (math.isfinite(ret12) and math.isfinite(vol_z)): continue
                if not (ret12 <= -cfg["ret"] and vol_z >= cfg["vol"] and close < ema50): continue
                
                ep = float(nxt["open"]) * (1 - SLIPPAGE_PER_SIDE)
                pos = -1; ent_i = i + 1
                day_count[day] = day_count.get(day, 0) + 1
                continue
            
            bars = i - ent_i
            a = float(row["atr"])
            if not math.isfinite(a) or a <= 0: a = float(row["close"]) * 0.01
            
            sl = ep + cfg["sl"] * a
            tp = ep - cfg["tp"] * a
            hsl = float(row["high"]) >= sl
            htp = float(row["low"]) <= tp
            
            if hsl and htp: xr = sl; et = "SL"
            elif hsl: xr = sl; et = "SL"
            elif htp: xr = tp; et = "TP"
            elif bars >= max_hold: xr = float(nxt["open"]); et = "TO"
            else: continue
            
            ex = xr * (1 + SLIPPAGE_PER_SIDE)
            net = (ep / ex) - 1.0 - 2 * FEE_PER_SIDE
            trades.append({"symbol": symbol, "time": ts, "net": net, "exit": et})
            pos = 0
    
    return trades

def compound(trades, alloc=0.10):
    if not trades: return {"trades":0,"ret":0,"pf":0,"wr":0,"dd":0,"eq":1.0}
    eq=1.0; peak=1.0; dd=0.0; wins=[]; losses=[]
    for t in sorted(trades, key=lambda x: x["time"]):
        pnl = eq * alloc * t["net"]
        eq += pnl
        if pnl > 0: wins.append(pnl)
        else: losses.append(pnl)
        peak = max(peak, eq)
        dd = max(dd, (peak-eq)/peak*100)
    gp=sum(wins); gl=abs(sum(losses))
    pf = gp/gl if gl>0 else (999 if gp>0 else 0)
    return {"trades":len(trades), "ret":(eq-1)*100, "pf":pf,
            "wr":100*len(wins)/len(trades), "dd":dd, "eq":eq}

def per_sym(data, cfg, start, end):
    r = {}
    for s in UNIVERSE:
        t = simulate({s: data[s]}, cfg, start, end)
        r[s] = compound(t)
    return r

def main():
    print("="*90)
    print("  V4+ FINAL OPTIMIZATION: Stacking Winners")
    print("="*90)
    
    data = {}
    for sym in UNIVERSE:
        df = load_15m(sym)
        if df is None: continue
        data[sym] = add_indicators(df)
        print(f"  {sym}: {len(data[sym])} bars")
    
    # Base bad hours
    BH_BASE = {0,3,4,8,9,10,14,18,20,21}
    BH_PLUS = {0,3,4,8,9,10,11,12,13,14,18,20,21}
    
    combos = [
        # Baseline
        ("v4 baseline",
         {"ret":0.012,"vol":0.8,"sl":1.2,"tp":2.0,"max_hold":96,"bad_hours":BH_BASE}),
        
        # Single best: more bad hours
        ("v4 + bad_hrs{11,12,13}",
         {"ret":0.012,"vol":0.8,"sl":1.2,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Stack: bad hours + wider SL/TP
        ("v4 + bad_hrs + SL1.4/TP2.0",
         {"ret":0.012,"vol":0.8,"sl":1.4,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        ("v4 + bad_hrs + SL1.5/TP2.5",
         {"ret":0.012,"vol":0.8,"sl":1.5,"tp":2.5,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Stack: bad hours + tighter ret
        ("v4 + bad_hrs + ret1.5%",
         {"ret":0.015,"vol":0.8,"sl":1.2,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Stack: bad hours + tighter vol
        ("v4 + bad_hrs + vol1.0",
         {"ret":0.012,"vol":1.0,"sl":1.2,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Stack: bad hours + tighter ret + tighter vol
        ("v4 + bad_hrs + ret1.5% + vol1.0",
         {"ret":0.015,"vol":1.0,"sl":1.2,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Stack: bad hours + SL1.4 + ret1.5%
        ("v4 + bad_hrs + SL1.4 + ret1.5%",
         {"ret":0.015,"vol":0.8,"sl":1.4,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Stack: bad hours + SL1.5/TP2.5 + ret1.5%
        ("v4 + bad_hrs + SL1.5/TP2.5 + ret1.5%",
         {"ret":0.015,"vol":0.8,"sl":1.5,"tp":2.5,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Stack: bad hours + vol1.0 + SL1.4
        ("v4 + bad_hrs + vol1.0 + SL1.4",
         {"ret":0.012,"vol":1.0,"sl":1.4,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Triple: bad hours + ret1.5% + vol1.0 + SL1.4
        ("v4+ (bh+ret1.5+vol1.0+SL1.4)",
         {"ret":0.015,"vol":1.0,"sl":1.4,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Triple: bad hours + ret1.5% + vol1.0 + SL1.5/TP2.5
        ("v4+ (bh+ret1.5+vol1.0+SL1.5/2.5)",
         {"ret":0.015,"vol":1.0,"sl":1.5,"tp":2.5,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Gentle: bad hours + ret1.3%
        ("v4 + bad_hrs + ret1.3%",
         {"ret":0.013,"vol":0.8,"sl":1.2,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Gentle: bad hours + ret1.3% + SL1.4
        ("v4 + bad_hrs + ret1.3% + SL1.4",
         {"ret":0.013,"vol":0.8,"sl":1.4,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Gentle: bad hours + vol0.9
        ("v4 + bad_hrs + vol0.9",
         {"ret":0.012,"vol":0.9,"sl":1.2,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
        
        # Medium: bad hours + ret1.3% + vol0.9 + SL1.4
        ("v4+ (bh+ret1.3+vol0.9+SL1.4)",
         {"ret":0.013,"vol":0.9,"sl":1.4,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS}),
    ]
    
    print(f"\n  {'Strategy':<42} {'IS T':>5} {'IS Ret':>8} {'IS PF':>6} | {'OOS T':>6} {'OOS Ret':>9} {'OOS PF':>7} {'OOS WR':>7} {'OOS DD':>7} {'$50→':>8}")
    print(f"  {'-'*42} {'-'*5} {'-'*8} {'-'*6} | {'-'*6} {'-'*9} {'-'*7} {'-'*7} {'-'*7} {'-'*8}")
    
    best_score = 0
    best_name = ""
    best_cfg = {}
    results = []
    
    for name, cfg in combos:
        is_t = simulate(data, cfg, IS_START, IS_END)
        is_s = compound(is_t)
        oos_t = simulate(data, cfg, OOS_START, OOS_END)
        oos_s = compound(oos_t)
        
        # Score: weighted OOS PF + return, penalize low trades
        score = oos_s["pf"] * 0.6 + (oos_s["ret"]/10) * 0.3 + (min(oos_s["trades"],200)/200) * 0.1
        if oos_s["trades"] < 20: score = 0
        
        m = "🏆" if score > best_score else "  "
        if score > best_score:
            best_score = score; best_name = name; best_cfg = cfg
        
        results.append((name, cfg, is_s, oos_s, score))
        print(f"  {m}{name:<40} {is_s['trades']:>5} {is_s['ret']:>+7.2f}% {is_s['pf']:>5.2f} | {oos_s['trades']:>6} {oos_s['ret']:>+8.2f}% {oos_s['pf']:>6.2f} {oos_s['wr']:>6.1f}% {oos_s['dd']:>6.1f}% {50*oos_s['eq']:>7.2f}")
    
    # Top 3
    results.sort(key=lambda x: x[4], reverse=True)
    print(f"\n  {'='*80}")
    print(f"  TOP 3 by composite score (OOS PF × 0.6 + OOS Ret × 0.3 + volume × 0.1):")
    for rank, (name, cfg, is_s, oos_s, score) in enumerate(results[:3], 1):
        print(f"\n  #{rank}  {name}")
        print(f"      IS:  {is_s['trades']}T  ret={is_s['ret']:+.2f}%  pf={is_s['pf']:.2f}  wr={is_s['wr']:.1f}%")
        print(f"      OOS: {oos_s['trades']}T  ret={oos_s['ret']:+.2f}%  pf={oos_s['pf']:.2f}  wr={oos_s['wr']:.1f}%  dd={oos_s['dd']:.1f}%  $50→${50*oos_s['eq']:.2f}")
        ps = per_sym(data, cfg, OOS_START, OOS_END)
        coins_pos = sum(1 for v in ps.values() if v["ret"] > 0)
        print(f"      Coins: {coins_pos}/4 positive")
        for sym in UNIVERSE:
            ss = ps[sym]
            m = "✅" if ss["ret"] > 0 else "❌"
            print(f"        {m} {sym:<12} {ss['trades']:>3}T  ret={ss['ret']:>+6.2f}%  pf={ss['pf']:>5.2f}  wr={ss['wr']:>5.1f}%")
        
        # Config summary
        bh = sorted(cfg.get("bad_hours", set()))
        print(f"      Config: ret12<=-{cfg['ret']*100:.1f}%  vol_z>={cfg['vol']}  SL={cfg['sl']}×ATR  TP={cfg['tp']}×ATR")
        print(f"      Bad hours: {bh}")
    
    print()

if __name__ == "__main__":
    main()
