#!/usr/bin/env python3
"""
Phase 2: OOS Weakness Analysis
================================
Deep-dive into WHY OOS (Jan 5 - Feb 8, 2026) PF = 0.38
while IS (Aug 1 - Jan 5) PF = 1.01.

Questions to answer:
1. Which coins lose most in OOS? Is it concentrated or broad?
2. What % of OOS trades are SL vs TP exits?
3. Are there specific weeks/patterns where shorts get destroyed?
4. What does BTC price action look like during OOS? (bounce/recovery?)
5. Would a trailing stop or early exit on reversal signals help?
6. What about partial TP (take 50% at 1.5%, let rest run)?
7. Is there a simple filter that would have avoided the worst trades?
"""
import sys
import os
import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List

import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_fix_validation import (
    fetch_klines, add_all_indicators, detect_regime_at,
    generate_signal, validate_against_htf, detect_divergence,
    BacktestConfig, Trade, CORRELATED_GROUPS, CACHE_DIR
)

from binance.client import Client
from dotenv import load_dotenv
load_dotenv()


def run_backtest_detailed(config, data_15m, data_4h, btc_daily, start_date, end_date,
                          starting_capital=50.0, fee_rate=0.0002):
    """Run backtest returning detailed per-trade info for analysis"""
    capital = starting_capital
    peak_capital = capital
    max_drawdown = 0.0
    open_positions = {}
    all_trades = []
    daily_trades = defaultdict(int)
    last_trade_time = {}
    regime_cache = {}

    all_times = set()
    for sym, df in data_15m.items():
        mask = (df.index >= start_date) & (df.index <= end_date)
        all_times.update(df[mask].index.tolist())
    all_times = sorted(all_times)
    if not all_times:
        return []

    symbols = list(data_15m.keys())
    leverage = 5
    risk_pct = 0.005

    for candle_time in all_times:
        date_str = candle_time.strftime('%Y-%m-%d')
        utc_hour = candle_time.hour
        weekday = candle_time.weekday()

        # Check SL/TP
        for sym in list(open_positions.keys()):
            trade = open_positions[sym]
            if sym not in data_15m:
                continue
            df = data_15m[sym]
            if candle_time not in df.index:
                continue
            candle = df.loc[candle_time]
            high, low = candle['high'], candle['low']
            hit_sl = hit_tp = False

            if trade.side == 'SHORT':
                if high >= trade.sl_price: hit_sl = True
                if low <= trade.tp_price: hit_tp = True
            else:
                if low <= trade.sl_price: hit_sl = True
                if high >= trade.tp_price: hit_tp = True

            if hit_sl and hit_tp:
                hit_tp = False

            if hit_sl:
                trade.exit_price = trade.sl_price
                trade.exit_time = candle_time
                trade.exit_reason = 'SL'
            elif hit_tp:
                trade.exit_price = trade.tp_price
                trade.exit_time = candle_time
                trade.exit_reason = 'TP'

            if hit_sl or hit_tp:
                if trade.side == 'LONG':
                    raw_pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                else:
                    raw_pnl = (trade.entry_price - trade.exit_price) * trade.quantity
                entry_fee = trade.entry_price * trade.quantity * fee_rate
                exit_fee = trade.exit_price * trade.quantity * fee_rate
                trade.pnl = raw_pnl - entry_fee - exit_fee
                capital += trade.pnl
                all_trades.append(trade)
                del open_positions[sym]
                if capital > peak_capital:
                    peak_capital = capital
                dd = (peak_capital - capital) / peak_capital * 100 if peak_capital > 0 else 0
                max_drawdown = max(max_drawdown, dd)

        # Also track max favorable/adverse excursion for open positions
        for sym in list(open_positions.keys()):
            trade = open_positions[sym]
            if sym not in data_15m:
                continue
            df = data_15m[sym]
            if candle_time not in df.index:
                continue
            candle = df.loc[candle_time]
            
            if trade.side == 'SHORT':
                # For shorts: profit when price goes down
                unrealized_pct = (trade.entry_price - candle['close']) / trade.entry_price * 100
            else:
                unrealized_pct = (candle['close'] - trade.entry_price) / trade.entry_price * 100
            
            if not hasattr(trade, 'max_favorable'):
                trade.max_favorable = 0.0
                trade.max_adverse = 0.0
            trade.max_favorable = max(trade.max_favorable, unrealized_pct)
            trade.max_adverse = min(trade.max_adverse, unrealized_pct)

        # Filters
        if weekday in config.bad_days: continue
        if utc_hour in config.bad_hours: continue
        if daily_trades[date_str] >= config.max_daily_trades: continue
        if len(open_positions) >= config.max_positions: continue
        if capital < starting_capital * 0.95: continue

        # Regime
        if config.regime_enabled:
            day_date = candle_time.strftime('%Y-%m-%d')
            if day_date not in regime_cache:
                regime_cache[day_date] = detect_regime_at(btc_daily, candle_time)
            regime, allow_longs, allow_shorts, size_mult = regime_cache[day_date]
            if not allow_shorts and not allow_longs: continue
        else:
            allow_longs, allow_shorts, size_mult = False, True, 1.0

        for sym in symbols:
            if sym in open_positions: continue
            if len(open_positions) >= config.max_positions: break
            if daily_trades[date_str] >= config.max_daily_trades: break

            if sym in last_trade_time:
                mins = (candle_time - last_trade_time[sym]).total_seconds() / 60
                if mins < config.cooldown_minutes: continue

            skip_corr = False
            for group in CORRELATED_GROUPS:
                if sym in group:
                    for existing in open_positions:
                        if existing in group:
                            skip_corr = True
                            break
                if skip_corr: break
            if skip_corr: continue

            df = data_15m[sym]
            if candle_time not in df.index: continue
            idx = df.index.get_loc(candle_time)
            if idx < 50: continue

            signal = generate_signal(df, idx, sym, funding_rate=0.0)
            if signal is None: continue
            sig_type, strength, sl_pct_raw, reasons = signal

            if sig_type == 'LONG' and not allow_longs: continue
            if sig_type == 'SHORT' and not allow_shorts: continue

            htf_df = data_4h.get(sym)
            if htf_df is not None:
                if not validate_against_htf(sig_type, htf_df, candle_time): continue

            entry_price = df.iloc[idx]['close']
            if idx + 1 < len(df):
                next_c = df.iloc[idx + 1]
                if sig_type == 'LONG':
                    cp = entry_price * 1.0015
                    if next_c['high'] < cp: continue
                    entry_price = cp
                else:
                    cp = entry_price * 0.9985
                    if next_c['low'] > cp: continue
                    entry_price = cp
            else:
                continue

            tp_pct = config.tp_pct / 100
            if sig_type == 'LONG':
                sl_price = entry_price * (1 - sl_pct_raw)
                tp_price = entry_price * (1 + tp_pct)
            else:
                sl_price = entry_price * (1 + sl_pct_raw)
                tp_price = entry_price * (1 - tp_pct)

            risk_amount = capital * risk_pct
            stop_distance = abs(entry_price - sl_price)
            if stop_distance > 0:
                position_value = risk_amount / (stop_distance / entry_price)
            else:
                position_value = risk_amount / 0.008
            max_pos = capital * 0.15 * leverage
            position_value = min(position_value, max_pos)
            position_value *= size_mult
            if position_value < 5: continue
            quantity = position_value / entry_price

            # Store extra info for analysis
            trade = Trade(symbol=sym, side=sig_type, entry_price=entry_price,
                          entry_time=candle_time, sl_price=sl_price, tp_price=tp_price,
                          quantity=quantity)
            trade.signal_strength = strength
            trade.signal_reasons = reasons
            trade.sl_pct_raw = sl_pct_raw
            trade.max_favorable = 0.0
            trade.max_adverse = 0.0
            
            # Get BTC price at entry for context
            btc_mask = btc_daily.index <= candle_time
            if btc_mask.any():
                trade.btc_price = btc_daily[btc_mask].iloc[-1]['close']
            else:
                trade.btc_price = 0
            
            open_positions[sym] = trade
            daily_trades[date_str] += 1
            last_trade_time[sym] = candle_time

    # Close remaining
    for sym, trade in open_positions.items():
        df = data_15m[sym]
        if len(df) > 0:
            trade.exit_price = df.iloc[-1]['close']
            trade.exit_time = df.index[-1]
            trade.exit_reason = 'EOD'
            if trade.side == 'LONG':
                raw_pnl = (trade.exit_price - trade.entry_price) * trade.quantity
            else:
                raw_pnl = (trade.entry_price - trade.exit_price) * trade.quantity
            entry_fee = trade.entry_price * trade.quantity * fee_rate
            exit_fee = trade.exit_price * trade.quantity * fee_rate
            trade.pnl = raw_pnl - entry_fee - exit_fee
            capital += trade.pnl
            all_trades.append(trade)

    return all_trades


def analyze_trades(trades, label, fee_rate=0.0002):
    """Deep analysis of trade list"""
    if not trades:
        print(f"\n{'='*80}")
        print(f"  {label}: NO TRADES")
        return
    
    print(f"\n{'='*90}")
    print(f"  {label}: {len(trades)} trades")
    print(f"{'='*90}")
    
    # Basic stats
    winners = [t for t in trades if t.pnl > 0]
    losers = [t for t in trades if t.pnl <= 0]
    gross_profit = sum(t.pnl for t in winners) if winners else 0
    gross_loss = abs(sum(t.pnl for t in losers)) if losers else 0.001
    total_pnl = sum(t.pnl for t in trades)
    
    print(f"\n  OVERVIEW:")
    print(f"    PnL: ${total_pnl:.2f} | WR: {len(winners)/len(trades)*100:.1f}% | PF: {gross_profit/gross_loss:.2f}")
    print(f"    Winners: {len(winners)} (${gross_profit:.2f}) | Losers: {len(losers)} (${gross_loss:.2f})")
    
    # Exit type breakdown
    sl_trades = [t for t in trades if t.exit_reason == 'SL']
    tp_trades = [t for t in trades if t.exit_reason == 'TP']
    eod_trades = [t for t in trades if t.exit_reason == 'EOD']
    
    print(f"\n  EXIT BREAKDOWN:")
    print(f"    SL: {len(sl_trades)} ({len(sl_trades)/len(trades)*100:.0f}%) → Avg PnL: ${np.mean([t.pnl for t in sl_trades]):.4f}" if sl_trades else "    SL: 0")
    print(f"    TP: {len(tp_trades)} ({len(tp_trades)/len(trades)*100:.0f}%) → Avg PnL: ${np.mean([t.pnl for t in tp_trades]):.4f}" if tp_trades else "    TP: 0")
    print(f"    EOD: {len(eod_trades)}" if eod_trades else "    EOD: 0")
    
    # Per-coin breakdown
    coins = defaultdict(list)
    for t in trades:
        coins[t.symbol].append(t)
    
    print(f"\n  PER-COIN BREAKDOWN:")
    print(f"    {'Symbol':<14} {'#':>4} {'WR%':>6} {'PnL':>9} {'AvgPnL':>9} {'SL':>4} {'TP':>4}")
    for sym in sorted(coins.keys(), key=lambda s: sum(t.pnl for t in coins[s])):
        ct = coins[sym]
        cw = sum(1 for t in ct if t.pnl > 0)
        cpnl = sum(t.pnl for t in ct)
        csl = sum(1 for t in ct if t.exit_reason == 'SL')
        ctp = sum(1 for t in ct if t.exit_reason == 'TP')
        print(f"    {sym:<14} {len(ct):>4} {cw/len(ct)*100:>5.1f}% ${cpnl:>8.3f} ${cpnl/len(ct):>8.4f} {csl:>4} {ctp:>4}")
    
    # Weekly breakdown
    weekly = defaultdict(list)
    for t in trades:
        week = t.entry_time.strftime('%Y-W%U')
        weekly[week].append(t)
    
    print(f"\n  WEEKLY BREAKDOWN:")
    print(f"    {'Week':<12} {'#':>4} {'WR%':>6} {'PnL':>9} {'SL':>4} {'TP':>4}")
    for week in sorted(weekly.keys()):
        wt = weekly[week]
        ww = sum(1 for t in wt if t.pnl > 0)
        wpnl = sum(t.pnl for t in wt)
        wsl = sum(1 for t in wt if t.exit_reason == 'SL')
        wtp = sum(1 for t in wt if t.exit_reason == 'TP')
        marker = "✅" if wpnl > 0 else "❌"
        print(f"    {week:<12} {len(wt):>4} {ww/len(wt)*100:>5.1f}% ${wpnl:>8.3f} {wsl:>4} {wtp:>4} {marker}")
    
    # MFE/MAE analysis (max favorable/adverse excursion)
    mfe_available = hasattr(trades[0], 'max_favorable')
    if mfe_available:
        mfes = [t.max_favorable for t in trades if hasattr(t, 'max_favorable')]
        maes = [t.max_adverse for t in trades if hasattr(t, 'max_adverse')]
        
        if mfes and maes:
            print(f"\n  EXCURSION ANALYSIS (MFE/MAE):")
            print(f"    Avg MFE (max profit seen): {np.mean(mfes):.3f}%")
            print(f"    Avg MAE (max loss seen):   {np.mean(maes):.3f}%")
            
            # How many winners went negative first?
            winners_dipped = [t for t in winners if hasattr(t, 'max_adverse') and t.max_adverse < -0.3]
            print(f"    Winners that dipped >0.3%: {len(winners_dipped)}/{len(winners)}")
            
            # How many losers were profitable at some point?
            losers_were_up = [t for t in losers if hasattr(t, 'max_favorable') and t.max_favorable > 0.5]
            print(f"    Losers that were >0.5% up: {len(losers_were_up)}/{len(losers)} ← TRAILING STOP OPPORTUNITY")
            
            # Trailing stop simulation: if we closed at 50% of MFE
            print(f"\n  TRAILING STOP SIMULATION:")
            for trail_pct in [0.3, 0.5, 0.7]:
                trail_pnl = 0
                trail_wins = 0
                for t in trades:
                    if not hasattr(t, 'max_favorable'):
                        trail_pnl += t.pnl
                        continue
                    mfe = t.max_favorable
                    if mfe >= 1.0:  # Only activate trailing if we saw 1%+ profit
                        # Would have captured trail_pct of MFE
                        captured = mfe * trail_pct
                        # This is the % move captured, convert to PnL
                        notional = t.entry_price * t.quantity
                        simulated_pnl = notional * (captured / 100) - notional * fee_rate * 2
                        trail_pnl += simulated_pnl
                        if simulated_pnl > 0:
                            trail_wins += 1
                    else:
                        trail_pnl += t.pnl
                        if t.pnl > 0:
                            trail_wins += 1
                
                wr = trail_wins / len(trades) * 100
                print(f"    Trail@{trail_pct*100:.0f}% of MFE (activate >1%): PnL ${trail_pnl:.3f} | WR {wr:.1f}%")
    
    # Partial TP simulation
    print(f"\n  PARTIAL TP SIMULATION:")
    for partial_pct in [1.0, 1.5]:
        partial_pnl = 0
        partial_wins = 0
        for t in trades:
            if not hasattr(t, 'max_favorable'):
                partial_pnl += t.pnl
                continue
            mfe = t.max_favorable
            notional = t.entry_price * t.quantity
            fees = notional * fee_rate * 2
            
            if mfe >= partial_pct:
                # Take 50% at partial_pct, other 50% runs to original outcome
                first_half_pnl = (notional * 0.5) * (partial_pct / 100) - fees * 0.5
                # Second half: same exit as original but half size
                if t.side == 'LONG':
                    second_half_pct = (t.exit_price - t.entry_price) / t.entry_price * 100
                else:
                    second_half_pct = (t.entry_price - t.exit_price) / t.entry_price * 100
                second_half_pnl = (notional * 0.5) * (second_half_pct / 100) - fees * 0.5
                trade_pnl = first_half_pnl + second_half_pnl
            else:
                trade_pnl = t.pnl
            
            partial_pnl += trade_pnl
            if trade_pnl > 0:
                partial_wins += 1
        
        wr = partial_wins / len(trades) * 100
        print(f"    50% exit at {partial_pct}%, 50% runs: PnL ${partial_pnl:.3f} | WR {wr:.1f}%")
    
    # Signal strength analysis: do stronger signals perform better?
    if hasattr(trades[0], 'signal_strength'):
        print(f"\n  SIGNAL STRENGTH vs OUTCOME:")
        strength_bins = [(0.34, 0.45), (0.45, 0.55), (0.55, 0.65), (0.65, 1.0)]
        for lo, hi in strength_bins:
            bin_trades = [t for t in trades if hasattr(t, 'signal_strength') and lo <= t.signal_strength < hi]
            if bin_trades:
                bw = sum(1 for t in bin_trades if t.pnl > 0)
                bpnl = sum(t.pnl for t in bin_trades)
                print(f"    Strength {lo:.2f}-{hi:.2f}: {len(bin_trades):>4} trades | WR {bw/len(bin_trades)*100:>5.1f}% | PnL ${bpnl:>8.3f}")
    
    # Time-of-day analysis
    print(f"\n  HOURLY ANALYSIS (UTC):")
    hourly = defaultdict(list)
    for t in trades:
        h = t.entry_time.hour
        hourly[h].append(t)
    
    print(f"    {'Hour':>4} {'#':>4} {'WR%':>6} {'PnL':>9}")
    for h in sorted(hourly.keys()):
        ht = hourly[h]
        hw = sum(1 for t in ht if t.pnl > 0)
        hpnl = sum(t.pnl for t in ht)
        marker = "✅" if hpnl > 0 else "❌"
        print(f"    {h:>4} {len(ht):>4} {hw/len(ht)*100:>5.1f}% ${hpnl:>8.3f} {marker}")
    
    # BTC price context
    if hasattr(trades[0], 'btc_price') and trades[0].btc_price > 0:
        print(f"\n  BTC CONTEXT:")
        btc_at_start = trades[0].btc_price
        btc_at_end = trades[-1].btc_price
        btc_change = (btc_at_end - btc_at_start) / btc_at_start * 100
        print(f"    BTC at period start: ${btc_at_start:,.0f}")
        print(f"    BTC at period end:   ${btc_at_end:,.0f} ({btc_change:+.1f}%)")
        
        # Winning trades vs BTC direction
        btc_up_trades = [t for t in trades if hasattr(t, 'btc_price') and t.btc_price > btc_at_start]
        btc_dn_trades = [t for t in trades if hasattr(t, 'btc_price') and t.btc_price <= btc_at_start]
        if btc_up_trades:
            buw = sum(1 for t in btc_up_trades if t.pnl > 0)
            bupnl = sum(t.pnl for t in btc_up_trades)
            print(f"    Trades when BTC > start: {len(btc_up_trades)} | WR {buw/len(btc_up_trades)*100:.1f}% | PnL ${bupnl:.3f}")
        if btc_dn_trades:
            bdw = sum(1 for t in btc_dn_trades if t.pnl > 0)
            bdpnl = sum(t.pnl for t in btc_dn_trades)
            print(f"    Trades when BTC < start: {len(btc_dn_trades)} | WR {bdw/len(btc_dn_trades)*100:.1f}% | PnL ${bdpnl:.3f}")
    
    # Top 10 biggest losers
    print(f"\n  TOP 10 BIGGEST LOSERS:")
    worst = sorted(trades, key=lambda t: t.pnl)[:10]
    for t in worst:
        mfe_str = f"MFE={t.max_favorable:.2f}%" if hasattr(t, 'max_favorable') else ""
        reasons_str = ', '.join(t.signal_reasons[:3]) if hasattr(t, 'signal_reasons') else ""
        print(f"    {t.symbol:<12} {t.side:<5} Entry={t.entry_time.strftime('%m/%d %H:%M')} "
              f"PnL=${t.pnl:.4f} Exit={t.exit_reason} {mfe_str} [{reasons_str}]")


def main():
    print("=" * 90)
    print("PHASE 2: OOS WEAKNESS DEEP ANALYSIS")
    print("=" * 90)

    client = Client(os.getenv("BINANCE_API_KEY"), os.getenv("BINANCE_API_SECRET"))

    test_symbols = ['SOLUSDT', 'DOGEUSDT', 'XRPUSDT', 'WIFUSDT', 'TRXUSDT', 'FILUSDT', 'RUNEUSDT']
    start_str = "1 Aug, 2025"
    end_str = "8 Feb, 2026"

    # Load data
    print("\n📥 Loading cached data...")
    data_15m = {}
    data_4h = {}
    for sym in test_symbols:
        try:
            df = fetch_klines(client, sym, '15m', start_str, end_str)
            if len(df) > 100:
                df = add_all_indicators(df)
                data_15m[sym] = df
        except Exception as e:
            print(f"  ❌ {sym} 15m: {e}")
        try:
            df4h = fetch_klines(client, sym, '4h', start_str, end_str)
            if len(df4h) > 50:
                df4h = add_all_indicators(df4h)
                data_4h[sym] = df4h
        except Exception as e:
            print(f"  ❌ {sym} 4h: {e}")

    btc_daily_file = os.path.join(CACHE_DIR, 'BTCUSDT_1d_extended.parquet')
    btc_daily = pd.read_parquet(btc_daily_file)
    print(f"✅ Loaded {len(data_15m)} symbols")

    # v3.1.0 config
    config = BacktestConfig(
        name='v3.1.0', tp_pct=2.5, max_daily_trades=10,
        bad_days=[], bad_hours=[0, 3, 4, 20, 21], regime_enabled=True,
    )

    # Date ranges
    full_start = pd.Timestamp("2025-08-01")
    is_end = pd.Timestamp("2026-01-05")
    oos_start = pd.Timestamp("2026-01-05")
    full_end = pd.Timestamp("2026-02-08")

    # Run IS + OOS with detailed trade tracking
    print("\n🔬 Running IS backtest (detailed)...")
    is_trades = run_backtest_detailed(config, data_15m, data_4h, btc_daily, full_start, is_end)
    
    print("🔬 Running OOS backtest (detailed)...")
    oos_trades = run_backtest_detailed(config, data_15m, data_4h, btc_daily, oos_start, full_end)

    # Analyze both
    analyze_trades(is_trades, "IN-SAMPLE (Aug 1 - Jan 5)")
    analyze_trades(oos_trades, "OUT-OF-SAMPLE (Jan 5 - Feb 8)")

    # BTC price trajectory during OOS
    print(f"\n{'='*90}")
    print(f"  BTC DAILY PRICE DURING OOS PERIOD")
    print(f"{'='*90}")
    btc_oos = btc_daily[(btc_daily.index >= oos_start) & (btc_daily.index <= full_end)]
    for _, row in btc_oos.iterrows():
        date_str = row.name.strftime('%Y-%m-%d')
        price = row['close']
        # Simple bar chart
        bar_len = max(0, int((price - 60000) / 500))
        bar = "█" * min(bar_len, 40)
        print(f"    {date_str} ${price:>8,.0f} {bar}")

    # Compare IS vs OOS characteristics
    print(f"\n{'='*90}")
    print(f"  IS vs OOS COMPARISON")
    print(f"{'='*90}")
    
    if is_trades and oos_trades:
        is_sl_pct = sum(1 for t in is_trades if t.exit_reason == 'SL') / len(is_trades) * 100
        oos_sl_pct = sum(1 for t in oos_trades if t.exit_reason == 'SL') / len(oos_trades) * 100
        is_wr = sum(1 for t in is_trades if t.pnl > 0) / len(is_trades) * 100
        oos_wr = sum(1 for t in oos_trades if t.pnl > 0) / len(oos_trades) * 100
        
        print(f"    {'Metric':<25} {'IS':>10} {'OOS':>10}")
        print(f"    {'─'*45}")
        print(f"    {'Trades':<25} {len(is_trades):>10} {len(oos_trades):>10}")
        print(f"    {'Win Rate':<25} {is_wr:>9.1f}% {oos_wr:>9.1f}%")
        print(f"    {'SL Exit %':<25} {is_sl_pct:>9.1f}% {oos_sl_pct:>9.1f}%")
        print(f"    {'Avg PnL/trade':<25} ${sum(t.pnl for t in is_trades)/len(is_trades):>9.4f} ${sum(t.pnl for t in oos_trades)/len(oos_trades):>9.4f}")
        
        if hasattr(is_trades[0], 'max_favorable'):
            is_mfe = np.mean([t.max_favorable for t in is_trades if hasattr(t, 'max_favorable')])
            oos_mfe = np.mean([t.max_favorable for t in oos_trades if hasattr(t, 'max_favorable')])
            is_mae = np.mean([t.max_adverse for t in is_trades if hasattr(t, 'max_adverse')])
            oos_mae = np.mean([t.max_adverse for t in oos_trades if hasattr(t, 'max_adverse')])
            print(f"    {'Avg MFE':<25} {is_mfe:>9.3f}% {oos_mfe:>9.3f}%")
            print(f"    {'Avg MAE':<25} {is_mae:>9.3f}% {oos_mae:>9.3f}%")
    
    print(f"\n{'='*90}")
    print(f"  ACTIONABLE CONCLUSIONS")
    print(f"{'='*90}")
    print(f"  (Review output above to identify specific improvements)")
    print(f"  Look for:")
    print(f"    1. Coins with consistently negative OOS PnL → consider dropping")
    print(f"    2. High MFE on losers → trailing stop would help")
    print(f"    3. Specific weeks where ALL trades lose → regime/filter issue")
    print(f"    4. Signal strength correlation → raise threshold?")
    print(f"    5. Partial TP improvement → implement if significant")


if __name__ == "__main__":
    main()
