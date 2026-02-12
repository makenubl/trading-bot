#!/usr/bin/env python3
"""
Deep Research: WHY is the scalper losing money?
================================================
Analyze every aspect of the 3270 trades from the v2.0 backtest.
Find what works, what doesn't, and what the optimal parameters are.
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from datetime import datetime
import time as _time
import json
from collections import defaultdict

# Reuse everything from the backtest
from test_scalper_backtest import (
    CACHE_DIR, SCALPER_COINS, VOLATILE_COINS, STARTING_CAPITAL,
    LEVERAGE, TRADING_FEE_PCT, MAX_HOLD_CANDLES,
    load_scalper_data, add_scalper_indicators, add_5m_indicators,
    generate_scalp_signal_at, load_funding_rates, build_funding_lookup,
    get_funding_at_time,
)

np.set_printoptions(precision=4)


def deep_analysis():
    t_start = _time.time()
    
    print("=" * 140)
    print("  🔬 DEEP RESEARCH: Why is Scalper v2.0 Losing Money?")
    print("=" * 140)
    
    # Load data
    print("\n📊 Loading data...")
    coin_data = {}
    for symbol in SCALPER_COINS:
        df_1m = load_scalper_data(symbol, '1m')
        df_5m = load_scalper_data(symbol, '5m')
        if df_1m is None or df_5m is None: continue
        df_1m = add_scalper_indicators(df_1m)
        df_5m = add_5m_indicators(df_5m)
        coin_data[symbol] = {'df_1m': df_1m, 'df_5m': df_5m}
        print(f"  ✅ {symbol}: {len(df_1m):,} × 1m")
    
    # =========================================================================
    # RESEARCH 1: What does price actually DO after a signal fires?
    # Track max favorable excursion (MFE) and max adverse excursion (MAE)
    # over various time horizons
    # =========================================================================
    print("\n" + "=" * 140)
    print("  📊 RESEARCH 1: Price Behavior After Signal (MFE/MAE Analysis)")
    print("=" * 140)
    
    horizons = [1, 2, 3, 5, 8, 10, 15, 20, 30, 45, 60]
    
    all_signals = []
    
    for symbol, data in coin_data.items():
        df_1m = data['df_1m']
        df_5m = data['df_5m']
        
        for idx in range(30, len(df_1m) - 60):  # Leave 60 candles for forward analysis
            timestamp = df_1m.index[idx]
            df_5m_at = df_5m[df_5m.index <= timestamp]
            if len(df_5m_at) < 20: continue
            latest_5m = df_5m_at.iloc[-1]
            
            sig = generate_scalp_signal_at(df_1m, idx, latest_5m, symbol)
            if sig is None: continue
            
            entry = sig['entry']
            sl_dist = abs(sig['sl'] - entry)
            tp_dist = abs(sig['tp'] - entry)
            atr = sig['atr']
            
            # Track forward price behavior
            mfe = {}  # max favorable excursion at each horizon
            mae = {}  # max adverse excursion at each horizon
            pnl_at = {}  # PnL at each horizon
            
            for h in horizons:
                if idx + h >= len(df_1m): break
                future = df_1m.iloc[idx+1:idx+h+1]
                
                if sig['side'] == 'LONG':
                    max_profit = (future['high'].max() - entry) / entry * 100
                    max_loss = (entry - future['low'].min()) / entry * 100
                    close_pnl = (df_1m.iloc[idx+h]['close'] - entry) / entry * 100
                else:
                    max_profit = (entry - future['low'].min()) / entry * 100
                    max_loss = (future['high'].max() - entry) / entry * 100
                    close_pnl = (entry - df_1m.iloc[idx+h]['close']) / entry * 100
                
                mfe[h] = max_profit
                mae[h] = max_loss
                pnl_at[h] = close_pnl
            
            # Did price hit various SL/TP levels?
            sl_pct = sl_dist / entry * 100
            tp_pct = tp_dist / entry * 100
            
            all_signals.append({
                'symbol': symbol,
                'side': sig['side'],
                'mode': sig['mode'],
                'strength': sig['strength'],
                'entry': entry,
                'atr': atr,
                'atr_pct': atr / entry * 100,
                'sl_pct': sl_pct,
                'tp_pct': tp_pct,
                'hour': timestamp.hour,
                'weekday': timestamp.weekday(),
                'mfe': mfe,
                'mae': mae,
                'pnl_at': pnl_at,
            })
    
    print(f"\n  Total signals analyzed: {len(all_signals):,}")
    
    # === MFE/MAE summary ===
    print(f"\n  {'Horizon':>8} | {'Avg MFE':>8} | {'Avg MAE':>8} | {'MFE>MAE':>8} | {'Avg PnL':>8} | {'WR(close)':>9} | {'Med MFE':>8} | {'Med MAE':>8}")
    print(f"  {'─'*100}")
    for h in horizons:
        mfes = [s['mfe'][h] for s in all_signals if h in s['mfe']]
        maes = [s['mae'][h] for s in all_signals if h in s['mae']]
        pnls = [s['pnl_at'][h] for s in all_signals if h in s['pnl_at']]
        if not mfes: continue
        mfe_gt = sum(1 for m, a in zip(mfes, maes) if m > a) / len(mfes) * 100
        wr = sum(1 for p in pnls if p > 0) / len(pnls) * 100
        print(f"  {h:>6}m | {np.mean(mfes):>7.4f}% | {np.mean(maes):>7.4f}% | {mfe_gt:>7.1f}% | {np.mean(pnls):>+7.4f}% | {wr:>8.1f}% | {np.median(mfes):>7.4f}% | {np.median(maes):>7.4f}%")
    
    # === Optimal TP analysis ===
    print(f"\n\n  📊 RESEARCH 2: What TP level maximizes profit?")
    print(f"  (Simulating fixed SL=0.15% with various TP levels, including fees)")
    print(f"  {'─'*100}")
    
    fee_pct = TRADING_FEE_PCT * 2  # round trip
    sl_levels = [0.10, 0.12, 0.15, 0.20, 0.25, 0.30]
    tp_levels = [0.08, 0.10, 0.12, 0.15, 0.18, 0.20, 0.25, 0.30, 0.40, 0.50, 0.60, 0.80, 1.00]
    
    print(f"\n  {'SL':>6} | {'TP':>6} | {'R:R':>5} | {'WR':>6} | {'PF':>6} | {'Exp/Trade':>10} | {'Trades Hit':>10}")
    print(f"  {'─'*75}")
    
    best_expectancy = -999
    best_combo = None
    
    for sl in sl_levels:
        for tp in tp_levels:
            wins = 0; losses = 0; total_pnl = 0
            
            for s in all_signals:
                # Simulate: does price hit TP or SL first within 30 candles?
                hit_tp = False; hit_sl = False
                for h in range(1, min(31, max(s['mfe'].keys()) + 1)):
                    if h not in s['mfe']: break
                    if s['mfe'][h] >= tp and not hit_tp:
                        # Check if SL was hit first (using MAE at each step)
                        # Need candle-by-candle check
                        if s['mae'][h] >= sl:
                            # Both could have been hit — use which came first
                            # Approximate: if MAE at previous horizon was < SL, SL hit this candle
                            prev_h = max(k for k in s['mae'] if k < h) if any(k < h for k in s['mae']) else 0
                            prev_mae = s['mae'].get(prev_h, 0) if prev_h > 0 else 0
                            if prev_mae >= sl:
                                hit_sl = True; break  # SL was hit earlier
                            else:
                                # Ambiguous — conservative: SL first
                                hit_sl = True; break
                        hit_tp = True; break
                    elif s['mae'][h] >= sl:
                        hit_sl = True; break
                
                if hit_tp:
                    wins += 1
                    total_pnl += tp - fee_pct
                elif hit_sl:
                    losses += 1
                    total_pnl += -(sl + fee_pct)
                # else: no hit within 30 candles — scratch (no P/L)
            
            total_trades = wins + losses
            if total_trades < 100: continue
            wr = wins / total_trades * 100
            pf = (wins * (tp - fee_pct)) / (losses * (sl + fee_pct)) if losses > 0 else 0
            expectancy = total_pnl / total_trades
            
            if expectancy > best_expectancy:
                best_expectancy = expectancy
                best_combo = (sl, tp, wr, pf, expectancy, total_trades)
            
            if tp in [0.10, 0.15, 0.20, 0.30, 0.50] or (sl == 0.15 and tp <= 0.30):
                rr = f"1:{tp/sl:.1f}"
                print(f"  {sl:>5.2f}% | {tp:>5.2f}% | {rr:>5} | {wr:>5.1f}% | {pf:>5.2f} | {expectancy:>+9.5f}% | {total_trades:>10}")
    
    if best_combo:
        sl, tp, wr, pf, exp, n = best_combo
        print(f"\n  🏆 BEST COMBO: SL={sl:.2f}% TP={tp:.2f}% → WR={wr:.1f}%, PF={pf:.2f}, Exp={exp:+.5f}%/trade ({n} trades)")
    
    # === RESEARCH 3: Signal Strength Bucketing ===
    print(f"\n\n  📊 RESEARCH 3: Signal Strength vs Outcome")
    print(f"  {'─'*80}")
    
    strength_buckets = [(0.45, 0.50), (0.50, 0.55), (0.55, 0.60), (0.60, 0.65),
                        (0.65, 0.70), (0.70, 0.80), (0.80, 1.01)]
    
    print(f"  {'Strength':>12} | {'Count':>6} | {'WR@5m':>7} | {'WR@10m':>7} | {'WR@20m':>7} | {'MFE@5m':>8} | {'MAE@5m':>8} | {'Avg PnL@10m':>11}")
    print(f"  {'─'*100}")
    
    for lo, hi in strength_buckets:
        bucket = [s for s in all_signals if lo <= s['strength'] < hi]
        if len(bucket) < 20: continue
        
        wr5 = sum(1 for s in bucket if 5 in s['pnl_at'] and s['pnl_at'][5] > 0) / max(1, sum(1 for s in bucket if 5 in s['pnl_at'])) * 100
        wr10 = sum(1 for s in bucket if 10 in s['pnl_at'] and s['pnl_at'][10] > 0) / max(1, sum(1 for s in bucket if 10 in s['pnl_at'])) * 100
        wr20 = sum(1 for s in bucket if 20 in s['pnl_at'] and s['pnl_at'][20] > 0) / max(1, sum(1 for s in bucket if 20 in s['pnl_at'])) * 100
        mfe5 = np.mean([s['mfe'][5] for s in bucket if 5 in s['mfe']])
        mae5 = np.mean([s['mae'][5] for s in bucket if 5 in s['mae']])
        pnl10 = np.mean([s['pnl_at'][10] for s in bucket if 10 in s['pnl_at']])
        
        print(f"  {lo:.2f}-{hi:.2f}   | {len(bucket):>6} | {wr5:>6.1f}% | {wr10:>6.1f}% | {wr20:>6.1f}% | {mfe5:>7.4f}% | {mae5:>7.4f}% | {pnl10:>+10.5f}%")
    
    # === RESEARCH 4: MOM vs MR ===
    print(f"\n\n  📊 RESEARCH 4: Momentum vs Mean-Reversion Mode")
    print(f"  {'─'*100}")
    
    for mode in ['MOM', 'MR']:
        bucket = [s for s in all_signals if s['mode'] == mode]
        if not bucket: continue
        
        print(f"\n  MODE: {mode} ({len(bucket)} signals)")
        wr5 = sum(1 for s in bucket if 5 in s['pnl_at'] and s['pnl_at'][5] > 0) / max(1, sum(1 for s in bucket if 5 in s['pnl_at'])) * 100
        wr10 = sum(1 for s in bucket if 10 in s['pnl_at'] and s['pnl_at'][10] > 0) / max(1, sum(1 for s in bucket if 10 in s['pnl_at'])) * 100
        mfe5 = np.mean([s['mfe'][5] for s in bucket if 5 in s['mfe']])
        mae5 = np.mean([s['mae'][5] for s in bucket if 5 in s['mae']])
        avg_pnl10 = np.mean([s['pnl_at'][10] for s in bucket if 10 in s['pnl_at']])
        avg_str = np.mean([s['strength'] for s in bucket])
        
        print(f"    Avg strength: {avg_str:.3f}")
        print(f"    WR@5m: {wr5:.1f}%, WR@10m: {wr10:.1f}%")
        print(f"    MFE@5m: {mfe5:.4f}%, MAE@5m: {mae5:.4f}%")
        print(f"    Avg PnL@10m: {avg_pnl10:+.5f}%")
        
        # Direction breakdown
        for side in ['LONG', 'SHORT']:
            sub = [s for s in bucket if s['side'] == side]
            if not sub: continue
            wr5s = sum(1 for s in sub if 5 in s['pnl_at'] and s['pnl_at'][5] > 0) / max(1, sum(1 for s in sub if 5 in s['pnl_at'])) * 100
            pnl10s = np.mean([s['pnl_at'][10] for s in sub if 10 in s['pnl_at']])
            print(f"      {side}: {len(sub)} signals, WR@5m={wr5s:.1f}%, PnL@10m={pnl10s:+.5f}%")
    
    # === RESEARCH 5: Per-Coin Analysis ===
    print(f"\n\n  📊 RESEARCH 5: Per-Coin Performance")
    print(f"  {'─'*100}")
    
    print(f"  {'Coin':<18} | {'Count':>6} | {'WR@5m':>7} | {'WR@10m':>7} | {'MFE@5m':>8} | {'MAE@5m':>8} | {'PnL@10m':>10}")
    print(f"  {'─'*80}")
    for coin in SCALPER_COINS:
        bucket = [s for s in all_signals if s['symbol'] == coin]
        if not bucket: continue
        wr5 = sum(1 for s in bucket if 5 in s['pnl_at'] and s['pnl_at'][5] > 0) / max(1, sum(1 for s in bucket if 5 in s['pnl_at'])) * 100
        wr10 = sum(1 for s in bucket if 10 in s['pnl_at'] and s['pnl_at'][10] > 0) / max(1, sum(1 for s in bucket if 10 in s['pnl_at'])) * 100
        mfe5 = np.mean([s['mfe'][5] for s in bucket if 5 in s['mfe']])
        mae5 = np.mean([s['mae'][5] for s in bucket if 5 in s['mae']])
        pnl10 = np.mean([s['pnl_at'][10] for s in bucket if 10 in s['pnl_at']])
        print(f"  {coin:<18} | {len(bucket):>6} | {wr5:>6.1f}% | {wr10:>6.1f}% | {mfe5:>7.4f}% | {mae5:>7.4f}% | {pnl10:>+9.5f}%")
    
    # === RESEARCH 6: Hour of Day ===
    print(f"\n\n  📊 RESEARCH 6: Time-of-Day Performance")
    print(f"  {'─'*100}")
    
    print(f"  {'Hour':>6} | {'Count':>6} | {'WR@5m':>7} | {'WR@10m':>7} | {'PnL@10m':>10} | {'MFE@5m':>8}")
    print(f"  {'─'*60}")
    hour_data = defaultdict(list)
    for s in all_signals:
        hour_data[s['hour']].append(s)
    
    for hour in sorted(hour_data.keys()):
        bucket = hour_data[hour]
        if len(bucket) < 30: continue
        wr5 = sum(1 for s in bucket if 5 in s['pnl_at'] and s['pnl_at'][5] > 0) / max(1, sum(1 for s in bucket if 5 in s['pnl_at'])) * 100
        wr10 = sum(1 for s in bucket if 10 in s['pnl_at'] and s['pnl_at'][10] > 0) / max(1, sum(1 for s in bucket if 10 in s['pnl_at'])) * 100
        pnl10 = np.mean([s['pnl_at'][10] for s in bucket if 10 in s['pnl_at']])
        mfe5 = np.mean([s['mfe'][5] for s in bucket if 5 in s['mfe']])
        marker = "🟢" if pnl10 > 0 else "🔴"
        print(f"  {marker} {hour:>4}h | {len(bucket):>6} | {wr5:>6.1f}% | {wr10:>6.1f}% | {pnl10:>+9.5f}% | {mfe5:>7.4f}%")
    
    # === RESEARCH 7: ATR-relative SL/TP sweep ===
    print(f"\n\n  📊 RESEARCH 7: ATR-Relative SL/TP Sweep (the real optimization)")
    print(f"  Simulating SL = X * ATR, TP = Y * ATR, with 30-candle max hold")
    print(f"  {'─'*100}")
    
    sl_atrs = [0.5, 0.8, 1.0, 1.2, 1.5, 2.0, 2.5, 3.0]
    tp_atrs = [0.5, 0.8, 1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0]
    
    best_atr_exp = -999
    best_atr_combo = None
    results_grid = []
    
    for sl_mult in sl_atrs:
        for tp_mult in tp_atrs:
            wins = 0; losses = 0; scratches = 0; total_pnl = 0
            
            for s in all_signals:
                atr_pct = s['atr_pct']
                if atr_pct <= 0: continue
                
                sl_target = atr_pct * sl_mult
                tp_target = atr_pct * tp_mult
                
                hit_tp = False; hit_sl = False
                for h in sorted(s['mfe'].keys()):
                    if h > 30: break
                    
                    if s['mae'][h] >= sl_target and s['mfe'][h] >= tp_target:
                        # Both hit — conservative: SL first
                        hit_sl = True; break
                    elif s['mae'][h] >= sl_target:
                        hit_sl = True; break
                    elif s['mfe'][h] >= tp_target:
                        hit_tp = True; break
                
                if hit_tp:
                    wins += 1; total_pnl += tp_target - fee_pct
                elif hit_sl:
                    losses += 1; total_pnl += -(sl_target + fee_pct)
                else:
                    scratches += 1  # No exit within 30 candles
            
            total_trades = wins + losses
            if total_trades < 100: continue
            wr = wins / total_trades * 100
            pf = (wins * (tp_target - fee_pct)) / (losses * (sl_target + fee_pct)) if losses > 0 else 0
            expectancy = total_pnl / total_trades
            
            results_grid.append({
                'sl': sl_mult, 'tp': tp_mult, 'wr': wr, 'pf': pf,
                'exp': expectancy, 'trades': total_trades, 'scratches': scratches,
            })
            
            if expectancy > best_atr_exp:
                best_atr_exp = expectancy
                best_atr_combo = (sl_mult, tp_mult, wr, pf, expectancy, total_trades, scratches)
    
    # Print top 20
    results_grid.sort(key=lambda x: x['exp'], reverse=True)
    
    print(f"\n  TOP 20 ATR COMBOS:")
    print(f"  {'SL(xATR)':>8} | {'TP(xATR)':>8} | {'R:R':>5} | {'WR':>6} | {'PF':>6} | {'Exp/Trade':>10} | {'Trades':>7} | {'Scratch':>7}")
    print(f"  {'─'*80}")
    for r in results_grid[:20]:
        rr = f"1:{r['tp']/r['sl']:.1f}"
        marker = "🏆" if r == results_grid[0] else "  "
        print(f"{marker} {r['sl']:>7.1f}x | {r['tp']:>7.1f}x | {rr:>5} | {r['wr']:>5.1f}% | {r['pf']:>5.2f} | {r['exp']:>+9.5f}% | {r['trades']:>7} | {r['scratches']:>7}")
    
    # === RESEARCH 8: Directional bias in signals ===
    print(f"\n\n  📊 RESEARCH 8: LONG vs SHORT Distribution")
    print(f"  {'─'*60}")
    longs = [s for s in all_signals if s['side'] == 'LONG']
    shorts = [s for s in all_signals if s['side'] == 'SHORT']
    
    print(f"  LONG:  {len(longs):>6} ({len(longs)/len(all_signals)*100:.1f}%)")
    print(f"  SHORT: {len(shorts):>6} ({len(shorts)/len(all_signals)*100:.1f}%)")
    
    for side, bucket in [('LONG', longs), ('SHORT', shorts)]:
        if not bucket: continue
        wr5 = sum(1 for s in bucket if 5 in s['pnl_at'] and s['pnl_at'][5] > 0) / max(1, sum(1 for s in bucket if 5 in s['pnl_at'])) * 100
        wr10 = sum(1 for s in bucket if 10 in s['pnl_at'] and s['pnl_at'][10] > 0) / max(1, sum(1 for s in bucket if 10 in s['pnl_at'])) * 100
        mfe5 = np.mean([s['mfe'][5] for s in bucket if 5 in s['mfe']])
        mae5 = np.mean([s['mae'][5] for s in bucket if 5 in s['mae']])
        pnl10 = np.mean([s['pnl_at'][10] for s in bucket if 10 in s['pnl_at']])
        print(f"    {side}: WR@5m={wr5:.1f}%, WR@10m={wr10:.1f}%, MFE@5m={mfe5:.4f}%, MAE@5m={mae5:.4f}%, PnL@10m={pnl10:+.5f}%")
    
    # === RESEARCH 9: Min strength filter ===
    print(f"\n\n  📊 RESEARCH 9: Effect of Raising MIN_SIGNAL_STRENGTH")
    print(f"  {'─'*100}")
    
    if best_atr_combo:
        bsl, btp = best_atr_combo[0], best_atr_combo[1]
    else:
        bsl, btp = 1.2, 2.0
    
    print(f"  Using ATR combo: SL={bsl}x, TP={btp}x")
    print(f"  {'Threshold':>10} | {'Signals':>7} | {'WR':>6} | {'PF':>6} | {'Exp/Trade':>10} | {'Trades':>7}")
    print(f"  {'─'*60}")
    
    for thresh in [0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80]:
        filtered = [s for s in all_signals if s['strength'] >= thresh]
        if len(filtered) < 30: continue
        
        wins = 0; losses = 0; total_pnl = 0
        for s in filtered:
            atr_pct = s['atr_pct']
            if atr_pct <= 0: continue
            sl_target = atr_pct * bsl
            tp_target = atr_pct * btp
            
            hit_tp = False; hit_sl = False
            for h in sorted(s['mfe'].keys()):
                if h > 30: break
                if s['mae'][h] >= sl_target and s['mfe'][h] >= tp_target:
                    hit_sl = True; break
                elif s['mae'][h] >= sl_target:
                    hit_sl = True; break
                elif s['mfe'][h] >= tp_target:
                    hit_tp = True; break
            
            if hit_tp:
                wins += 1; total_pnl += tp_target - fee_pct
            elif hit_sl:
                losses += 1; total_pnl += -(sl_target + fee_pct)
        
        total_trades = wins + losses
        if total_trades < 10: continue
        wr = wins / total_trades * 100
        pf = (wins * (atr_pct * btp - fee_pct)) / (losses * (atr_pct * bsl + fee_pct)) if losses > 0 else 0
        exp = total_pnl / total_trades
        
        print(f"  {thresh:>9.2f} | {len(filtered):>7} | {wr:>5.1f}% | {pf:>5.2f} | {exp:>+9.5f}% | {total_trades:>7}")
    
    # === RESEARCH 10: Optimal Max Hold ===
    print(f"\n\n  📊 RESEARCH 10: Optimal Hold Time (exit at close after N candles)")
    print(f"  {'─'*80}")
    
    print(f"  {'Max Hold':>8} | {'WR':>6} | {'Avg PnL':>10} | {'Med PnL':>10} | {'Count':>6}")
    print(f"  {'─'*55}")
    
    for hold in [3, 5, 8, 10, 15, 20, 30, 45, 60]:
        pnls = [s['pnl_at'][hold] for s in all_signals if hold in s['pnl_at']]
        if not pnls: continue
        wr = sum(1 for p in pnls if p > 0) / len(pnls) * 100
        avg = np.mean(pnls)
        med = np.median(pnls)
        print(f"  {hold:>6}m | {wr:>5.1f}% | {avg:>+9.5f}% | {med:>+9.5f}% | {len(pnls):>6}")
    
    # === FINAL SUMMARY ===
    print(f"\n\n" + "=" * 140)
    print(f"  🎯 RESEARCH CONCLUSIONS")
    print(f"=" * 140)
    
    if best_atr_combo:
        sl, tp, wr, pf, exp, n, scr = best_atr_combo
        print(f"\n  🏆 Best ATR SL/TP combo: SL={sl}x ATR, TP={tp}x ATR")
        print(f"     WR={wr:.1f}%, PF={pf:.2f}, Expectancy={exp:+.5f}%/trade, {n} trades")
    
    # Overall edge detection
    if best_atr_exp > 0:
        print(f"\n  ✅ There IS a positive expectancy combination!")
        print(f"     The current v2.0 settings (SL=1.2x, TP=2.0x) are suboptimal.")
    else:
        print(f"\n  ❌ No positive expectancy found in any ATR SL/TP combo.")
        print(f"     The signals themselves may lack edge — need better entry logic.")
    
    elapsed = _time.time() - t_start
    print(f"\n  ⏱️  Research completed in {elapsed:.1f}s")
    print("=" * 140)


if __name__ == '__main__':
    deep_analysis()
