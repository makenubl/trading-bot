#!/usr/bin/env python3
"""
V4+ Daily Profit Analysis + Full 6-Month Validation
1. Daily/weekly/monthly profit breakdown
2. Full period test (6 months) to check consistency
"""
import sys, os, math
from pathlib import Path
from collections import defaultdict
import numpy as np
import pandas as pd
import ta as ta_lib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CACHE_DIR = Path("backtest_cache")
UNIVERSE = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]
FEE_PER_SIDE = 0.0004
SLIPPAGE_PER_SIDE = 0.0003

FULL_START = pd.Timestamp("2025-08-01", tz="UTC")
FULL_END   = pd.Timestamp("2026-02-08", tz="UTC")
IS_START   = pd.Timestamp("2025-08-01", tz="UTC")
IS_END     = pd.Timestamp("2025-11-30 23:45", tz="UTC")
OOS_START  = pd.Timestamp("2025-12-01", tz="UTC")
OOS_END    = pd.Timestamp("2026-02-08", tz="UTC")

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
    return d.replace([np.inf, -np.inf], np.nan).dropna()

def simulate(data, cfg, start, end):
    """Returns list of trades with timestamps and net returns."""
    trades = []
    bad_hours = set(cfg.get("bad_hours", set()))
    max_hold = cfg.get("max_hold", 96)
    
    for symbol, df in data.items():
        d = df[(df.index >= start) & (df.index <= end)]
        if len(d) < 260: continue
        pos = 0; ep = 0.0; ent_i = 0; ent_ts = None
        day_count = {}
        
        for i in range(220, len(d) - 1):
            ts = d.index[i]
            row = d.iloc[i]
            nxt = d.iloc[i+1]
            
            if pos == 0:
                if ts.hour in bad_hours: continue
                day = ts.date().isoformat()
                if day_count.get(day, 0) >= 1: continue
                ret12 = float(row["ret12"]); vol_z = float(row["vol_z"])
                close = float(row["close"]); ema50 = float(row["ema50"])
                if not (math.isfinite(ret12) and math.isfinite(vol_z)): continue
                if not (ret12 <= -cfg["ret"] and vol_z >= cfg["vol"] and close < ema50): continue
                ep = float(nxt["open"]) * (1 - SLIPPAGE_PER_SIDE)
                pos = -1; ent_i = i + 1; ent_ts = nxt.name
                day_count[day] = day_count.get(day, 0) + 1
                continue
            
            bars = i - ent_i
            a = float(row["atr"])
            if not math.isfinite(a) or a <= 0: a = float(row["close"]) * 0.01
            sl = ep + cfg["sl"] * a; tp = ep - cfg["tp"] * a
            hsl = float(row["high"]) >= sl; htp = float(row["low"]) <= tp
            
            if hsl and htp: xr = sl; et = "SL"
            elif hsl: xr = sl; et = "SL"
            elif htp: xr = tp; et = "TP"
            elif bars >= max_hold: xr = float(nxt["open"]); et = "TO"
            else: continue
            
            ex = xr * (1 + SLIPPAGE_PER_SIDE)
            net = (ep / ex) - 1.0 - 2 * FEE_PER_SIDE
            trades.append({
                "symbol": symbol, "entry_time": ent_ts, "exit_time": ts,
                "net": net, "net_pct": net * 100, "exit": et,
                "entry_date": ent_ts.date(), "exit_date": ts.date(),
                "week": ent_ts.isocalendar()[1], "month": f"{ent_ts.year}-{ent_ts.month:02d}",
            })
            pos = 0
    return trades

def compound_equity(trades, alloc=0.10, start_capital=50.0):
    """Returns equity curve as list of (date, equity) and summary stats."""
    if not trades:
        return [], {"trades":0,"ret":0,"pf":0,"wr":0,"dd":0,"eq":start_capital}
    
    eq = start_capital; peak = eq; dd = 0.0
    wins = []; losses = []; curve = []
    daily_pnl = defaultdict(float)
    
    for t in sorted(trades, key=lambda x: x["entry_time"]):
        pnl = eq * alloc * t["net"]
        eq += pnl
        if pnl > 0: wins.append(pnl)
        else: losses.append(pnl)
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100)
        curve.append((t["exit_time"], eq))
        daily_pnl[t["exit_date"]] += pnl
    
    gp = sum(wins); gl = abs(sum(losses))
    pf = gp / gl if gl > 0 else (999 if gp > 0 else 0)
    
    return curve, {
        "trades": len(trades), "ret": (eq / start_capital - 1) * 100,
        "pf": pf, "wr": 100 * len(wins) / len(trades),
        "dd": dd, "eq": eq, "daily_pnl": daily_pnl,
    }

def main():
    print("=" * 90)
    print("  V4+ DAILY PROFIT ANALYSIS + 6-MONTH FULL TEST")
    print("=" * 90)
    
    data = {}
    for sym in UNIVERSE:
        df = load_15m(sym)
        if df is None: continue
        data[sym] = add_indicators(df)
    
    BH_BASE = {0,3,4,8,9,10,14,18,20,21}
    BH_PLUS = {0,3,4,8,9,10,11,12,13,14,18,20,21}
    
    configs = {
        "v4 baseline":    {"ret":0.012,"vol":0.8,"sl":1.2,"tp":2.0,"max_hold":96,"bad_hours":BH_BASE},
        "v4+ (block 11-13)": {"ret":0.012,"vol":0.8,"sl":1.2,"tp":2.0,"max_hold":96,"bad_hours":BH_PLUS},
    }
    
    for strat_name, cfg in configs.items():
        print(f"\n{'='*90}")
        print(f"  {strat_name}")
        print(f"{'='*90}")
        
        # ============================================================
        # FULL 6-MONTH TEST
        # ============================================================
        trades = simulate(data, cfg, FULL_START, FULL_END)
        curve, stats = compound_equity(trades, alloc=0.10, start_capital=50.0)
        
        total_days = (FULL_END - FULL_START).days
        
        print(f"\n  📊 FULL 6-MONTH RESULTS ({FULL_START.date()} → {FULL_END.date()}, {total_days} days)")
        print(f"     Trades: {stats['trades']}  |  Return: {stats['ret']:+.2f}%  |  PF: {stats['pf']:.2f}  |  WR: {stats['wr']:.1f}%  |  DD: {stats['dd']:.1f}%")
        print(f"     $50.00 → ${stats['eq']:.2f}  (net profit: ${stats['eq']-50:.2f})")
        
        # ============================================================
        # DAILY METRICS
        # ============================================================
        df_trades = pd.DataFrame(trades)
        if df_trades.empty:
            continue
        
        # Daily PnL from compounding
        daily_pnl = stats["daily_pnl"]
        trading_days = len(daily_pnl)
        total_profit = stats["eq"] - 50.0
        
        avg_daily = total_profit / total_days if total_days > 0 else 0
        avg_trading_day = total_profit / trading_days if trading_days > 0 else 0
        
        # Count winning/losing days
        win_days = sum(1 for v in daily_pnl.values() if v > 0)
        lose_days = sum(1 for v in daily_pnl.values() if v <= 0)
        no_trade_days = total_days - trading_days
        
        daily_vals = list(daily_pnl.values())
        best_day = max(daily_vals) if daily_vals else 0
        worst_day = min(daily_vals) if daily_vals else 0
        
        print(f"\n  💰 DAILY PROFIT BREAKDOWN")
        print(f"     Calendar days: {total_days}  |  Trading days: {trading_days}  |  No-trade days: {no_trade_days}")
        print(f"     Avg profit per calendar day:  ${avg_daily:.4f}")
        print(f"     Avg profit per trading day:   ${avg_trading_day:.4f}")
        print(f"     Winning days: {win_days}  |  Losing days: {lose_days}  |  Day WR: {100*win_days/max(1,trading_days):.0f}%")
        print(f"     Best day:  ${best_day:+.4f}")
        print(f"     Worst day: ${worst_day:+.4f}")
        
        # ============================================================
        # WEEKLY METRICS
        # ============================================================
        weekly = defaultdict(float)
        weekly_trades_count = defaultdict(int)
        for t in trades:
            wk = f"{t['entry_time'].year}-W{t['entry_time'].isocalendar()[1]:02d}"
            weekly_trades_count[wk] += 1
        
        # Approximate weekly PnL by grouping daily PnL
        week_pnl = defaultdict(float)
        for date, pnl in daily_pnl.items():
            yr, wk, _ = date.isocalendar()
            key = f"{yr}-W{wk:02d}"
            week_pnl[key] += pnl
        
        weeks = sorted(week_pnl.keys())
        win_weeks = sum(1 for v in week_pnl.values() if v > 0)
        total_weeks = len(weeks)
        avg_weekly = total_profit / total_weeks if total_weeks > 0 else 0
        
        print(f"\n  📅 WEEKLY PROFIT BREAKDOWN")
        print(f"     Total weeks: {total_weeks}  |  Winning weeks: {win_weeks} ({100*win_weeks/max(1,total_weeks):.0f}%)")
        print(f"     Avg profit per week: ${avg_weekly:.4f}")
        
        # ============================================================
        # MONTHLY METRICS
        # ============================================================
        monthly_pnl = defaultdict(float)
        monthly_trades = defaultdict(int)
        for t in trades:
            m = t["month"]
            monthly_trades[m] += 1
        
        for date, pnl in daily_pnl.items():
            m = f"{date.year}-{date.month:02d}"
            monthly_pnl[m] += pnl
        
        months = sorted(monthly_pnl.keys())
        print(f"\n  📆 MONTHLY BREAKDOWN")
        print(f"     {'Month':<10} {'Trades':>7} {'Profit $':>10} {'Cum $':>10}")
        print(f"     {'-'*10} {'-'*7} {'-'*10} {'-'*10}")
        
        cum = 50.0
        win_months = 0
        for m in months:
            t_count = monthly_trades[m]
            pnl = monthly_pnl[m]
            cum += pnl
            marker = "✅" if pnl > 0 else "❌"
            if pnl > 0: win_months += 1
            print(f"     {marker} {m:<8} {t_count:>7} {pnl:>+9.4f} {cum:>9.2f}")
        
        print(f"\n     Winning months: {win_months}/{len(months)} ({100*win_months/max(1,len(months)):.0f}%)")
        
        # ============================================================
        # TRADES PER DAY
        # ============================================================
        trades_per_day = defaultdict(int)
        for t in trades:
            trades_per_day[t["entry_date"]] += 1
        
        avg_trades_day = len(trades) / total_days
        max_trades_day = max(trades_per_day.values()) if trades_per_day else 0
        
        print(f"\n  📈 TRADE FREQUENCY")
        print(f"     Avg trades/calendar day: {avg_trades_day:.1f}")
        print(f"     Avg trades/trading day:  {len(trades)/max(1,trading_days):.1f}")
        print(f"     Max trades in a day:     {max_trades_day}")
        
        # ============================================================
        # STREAK ANALYSIS
        # ============================================================
        sorted_trades = sorted(trades, key=lambda x: x["entry_time"])
        max_win_streak = 0; max_lose_streak = 0
        curr_win = 0; curr_lose = 0
        for t in sorted_trades:
            if t["net"] > 0:
                curr_win += 1; curr_lose = 0
                max_win_streak = max(max_win_streak, curr_win)
            else:
                curr_lose += 1; curr_win = 0
                max_lose_streak = max(max_lose_streak, curr_lose)
        
        print(f"\n  🔥 STREAKS")
        print(f"     Max winning streak: {max_win_streak} trades")
        print(f"     Max losing streak:  {max_lose_streak} trades")
        
        # ============================================================
        # PROJECTED ANNUAL (from 6-month data)
        # ============================================================
        monthly_ret_pct = stats["ret"] / (total_days / 30.44)  # avg months
        annual_ret = (1 + stats["ret"]/100) ** (365/total_days) - 1
        
        print(f"\n  🔮 PROJECTIONS (from {total_days}-day data)")
        print(f"     Monthly avg return: {monthly_ret_pct:.2f}%")
        print(f"     Projected annual (compound): {annual_ret*100:.1f}%")
        print(f"     Projected $50 after 12 months: ${50 * (1 + annual_ret):.2f}")
    
    # ============================================================
    # IS vs OOS COMPARISON
    # ============================================================
    print(f"\n{'='*90}")
    print(f"  IS vs OOS CONSISTENCY CHECK (v4+)")
    print(f"{'='*90}")
    
    cfg = configs["v4+ (block 11-13)"]
    for period_name, s, e in [("IN-SAMPLE (Aug-Nov)", IS_START, IS_END), 
                               ("OUT-OF-SAMPLE (Dec-Feb)", OOS_START, OOS_END),
                               ("FULL 6 MONTHS", FULL_START, FULL_END)]:
        trades = simulate(data, cfg, s, e)
        _, stats = compound_equity(trades, start_capital=50.0)
        days = (e - s).days
        print(f"\n  {period_name} ({days} days)")
        print(f"    {stats['trades']}T  ret={stats['ret']:+.2f}%  pf={stats['pf']:.2f}  wr={stats['wr']:.1f}%  dd={stats['dd']:.1f}%  $50→${stats['eq']:.2f}")
        print(f"    Daily avg: ${(stats['eq']-50)/days:.4f}  Monthly avg: ${(stats['eq']-50)/(days/30.44):.3f}")
    
    print()

if __name__ == "__main__":
    main()
