#!/usr/bin/env python3
"""
Scalper Signal Diagnostic — WHERE is the edge being lost?
============================================================
v3.1 time-exit sweep: ALL 32 combos negative, ~23% WR, 0/5 coins+.
The signal itself has no edge. This script finds WHY.

Tests:
  1. How many raw signals does v3.0 generate? How many blocked by each filter?
  2. Strip all filters → measure raw VWAP+RSI signal accuracy
  3. Add filters back one-by-one → find which filter kills edge
  4. Compare signal accuracy: first 15 days vs last 15 days (regime shift?)
  5. Simple baseline: just trade RSI extremes, no other filter

Usage:
  python diagnose_scalper.py --skip-dl
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone
import time as _time
from collections import defaultdict

from scalper.scalper_strategy import add_scalper_indicators, add_5m_indicators
from scalper import scalper_config as cfg

CACHE_DIR = os.path.join(os.path.dirname(__file__), 'data', 'cache')
SCALPER_COINS = cfg.SCALPER_COINS
FEE_PCT = cfg.TRADING_FEE_PCT * 2  # round-trip


def load_data(symbol, tf):
    path = os.path.join(CACHE_DIR, f'{symbol}_{tf}_scalper.parquet')
    if os.path.exists(path):
        return pd.read_parquet(path)
    return None


def measure_forward(df_1m, idx, side, horizons=[3, 5, 7, 10, 15]):
    """Measure what happens after entry at idx over multiple horizons."""
    entry = df_1m.iloc[idx]['close']
    results = {}
    for h in horizons:
        if idx + h >= len(df_1m):
            break
        future_close = df_1m.iloc[idx + h]['close']
        if side == 'LONG':
            pnl_pct = (future_close - entry) / entry * 100
        else:
            pnl_pct = (entry - future_close) / entry * 100
        results[h] = pnl_pct - FEE_PCT  # net of fees
    return results


def main():
    t_start = _time.time()
    print("=" * 130)
    print("  🔬 SCALPER SIGNAL DIAGNOSTIC — Where is the edge being lost?")
    print("=" * 130)

    # Load data
    print("\n📊 Loading data + indicators...")
    coin_data = {}
    for symbol in SCALPER_COINS:
        df_1m = load_data(symbol, '1m')
        df_5m = load_data(symbol, '5m')
        if df_1m is None or df_5m is None:
            continue
        df_1m = add_scalper_indicators(df_1m)
        df_5m = add_5m_indicators(df_5m)
        coin_data[symbol] = {'df_1m': df_1m, 'df_5m': df_5m}
        print(f"  ✅ {symbol}: {len(df_1m):,}×1m")

    # =========================================================================
    # TEST 1: Filter funnel — where do signals get killed?
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 1: FILTER FUNNEL — How many candles pass each gate?")
    print(f"{'='*130}")

    total_candles = 0
    pass_time = 0
    pass_adx = 0
    pass_vwap = 0
    pass_rsi = 0
    pass_min_score = 0
    pass_exhaustion = 0
    full_signal = 0

    for symbol, data in coin_data.items():
        df_1m = data['df_1m']
        for idx in range(30, len(df_1m) - 15):
            total_candles += 1
            latest = df_1m.iloc[idx]
            timestamp = df_1m.index[idx]

            # Gate: Time filter
            hour = timestamp.hour
            if hour in cfg.BAD_HOURS:
                continue
            pass_time += 1

            # Gate: ADX
            adx = latest.get('adx', 20)
            if pd.isna(adx):
                adx = 20
            if adx > cfg.ADX_MAX_FOR_MR:
                continue
            pass_adx += 1

            # Gate: VWAP deviation
            vwap_atr_dist = latest.get('vwap_atr_dist', 0)
            if pd.isna(vwap_atr_dist):
                continue
            if abs(vwap_atr_dist) < cfg.VWAP_DEVIATION_ENTRY:
                continue
            pass_vwap += 1

            # Gate: RSI extreme
            rsi = latest.get('rsi', 50)
            if pd.isna(rsi):
                rsi = 50
            side = None
            if vwap_atr_dist < -cfg.VWAP_DEVIATION_ENTRY and rsi <= cfg.RSI_MR_OVERSOLD:
                side = 'LONG'
            elif vwap_atr_dist > cfg.VWAP_DEVIATION_ENTRY and rsi >= cfg.RSI_MR_OVERBOUGHT:
                side = 'SHORT'
            if side is None:
                continue
            pass_rsi += 1

            # Gate: exhaustion filter
            if side == 'LONG' and rsi > cfg.RSI_EXHAUSTION_LONG:
                continue
            if side == 'SHORT' and rsi < cfg.RSI_EXHAUSTION_SHORT:
                continue
            pass_exhaustion += 1

    print(f"  Total candles scanned:    {total_candles:>10,}")
    print(f"  Pass time filter:         {pass_time:>10,}  ({pass_time/total_candles*100:.1f}%)")
    print(f"  Pass ADX<{cfg.ADX_MAX_FOR_MR}:              {pass_adx:>10,}  ({pass_adx/total_candles*100:.1f}%)")
    print(f"  Pass VWAP>{cfg.VWAP_DEVIATION_ENTRY} ATR:       {pass_vwap:>10,}  ({pass_vwap/total_candles*100:.2f}%)")
    print(f"  Pass RSI extreme:         {pass_rsi:>10,}  ({pass_rsi/total_candles*100:.2f}%)")
    print(f"  Pass exhaustion filter:   {pass_exhaustion:>10,}  ({pass_exhaustion/total_candles*100:.2f}%)")
    print(f"\n  ⚠️  Funnel: {total_candles:,} → {pass_exhaustion:,} = {pass_exhaustion/total_candles*100:.2f}% pass rate")

    # =========================================================================
    # TEST 2: RAW signal accuracy — VWAP+RSI only, NO other filters
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 2: RAW MR SIGNAL — Just VWAP deviation + RSI extreme (no ADX/time/volume filters)")
    print(f"{'='*130}")

    horizons = [3, 5, 7, 10, 15]
    raw_signals = []

    for symbol, data in coin_data.items():
        df_1m = data['df_1m']
        for idx in range(30, len(df_1m) - 20):
            latest = df_1m.iloc[idx]
            vwap_atr_dist = latest.get('vwap_atr_dist', 0)
            rsi = latest.get('rsi', 50)
            if pd.isna(vwap_atr_dist) or pd.isna(rsi):
                continue

            side = None
            if vwap_atr_dist < -cfg.VWAP_DEVIATION_ENTRY and rsi <= cfg.RSI_MR_OVERSOLD:
                side = 'LONG'
            elif vwap_atr_dist > cfg.VWAP_DEVIATION_ENTRY and rsi >= cfg.RSI_MR_OVERBOUGHT:
                side = 'SHORT'
            if side is None:
                continue

            fwd = measure_forward(df_1m, idx, side, horizons)
            raw_signals.append({
                'symbol': symbol, 'side': side,
                'vwap_dist': abs(vwap_atr_dist), 'rsi': rsi,
                'adx': latest.get('adx', 20),
                'hour': df_1m.index[idx].hour,
                'day_num': (df_1m.index[idx] - df_1m.index[30]).days,
                'vol_ratio': latest.get('volume_ratio', 1.0),
                'bb_pct_b': latest.get('bb_pct_b', 0.5),
                'fwd': fwd,
            })

    print(f"  Raw MR signals (VWAP+RSI only): {len(raw_signals):,}")
    print(f"\n  {'Horizon':>8} | {'Signals':>7} | {'Avg PnL':>9} | {'WR':>6} | {'Med PnL':>9}")
    print(f"  {'─'*55}")
    for h in horizons:
        pnls = [s['fwd'].get(h) for s in raw_signals if h in s['fwd']]
        pnls = [p for p in pnls if p is not None]
        if not pnls:
            continue
        wr = sum(1 for p in pnls if p > 0) / len(pnls) * 100
        marker = "✅" if np.mean(pnls) > 0 else "❌"
        print(f"  {h:>6}m | {len(pnls):>7,} | {np.mean(pnls):>+8.4f}% | {wr:>5.1f}% | {np.median(pnls):>+8.4f}% {marker}")

    # =========================================================================
    # TEST 3: Add each filter one-by-one → which kills the edge?
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 3: FILTER ABLATION — Add one filter at a time, measure impact on 5-candle PnL")
    print(f"{'='*130}")

    eval_horizon = 5  # Use 5-candle forward PnL

    # Already have raw_signals with all metadata → just filter in-memory
    filters = {
        'RAW (VWAP+RSI only)':   lambda s: True,
        '+Time filter':          lambda s: s['hour'] not in cfg.BAD_HOURS,
        '+ADX<22':               lambda s: (s['adx'] if not pd.isna(s['adx']) else 20) <= cfg.ADX_MAX_FOR_MR,
        '+Time+ADX':             lambda s: s['hour'] not in cfg.BAD_HOURS and (s['adx'] if not pd.isna(s['adx']) else 20) <= cfg.ADX_MAX_FOR_MR,
        '+BB breach':            lambda s: (s['side'] == 'LONG' and s['bb_pct_b'] < 0.05) or (s['side'] == 'SHORT' and s['bb_pct_b'] > 0.95),
        '+Vol fading':           lambda s: (s['vol_ratio'] if not pd.isna(s['vol_ratio']) else 1.0) < cfg.MR_VOLUME_FADE_MAX,
        '+Time+ADX+BB':          lambda s: s['hour'] not in cfg.BAD_HOURS and (s['adx'] if not pd.isna(s['adx']) else 20) <= cfg.ADX_MAX_FOR_MR and ((s['side'] == 'LONG' and s['bb_pct_b'] < 0.05) or (s['side'] == 'SHORT' and s['bb_pct_b'] > 0.95)),
        '+ALL filters':          lambda s: s['hour'] not in cfg.BAD_HOURS and (s['adx'] if not pd.isna(s['adx']) else 20) <= cfg.ADX_MAX_FOR_MR and (s['vol_ratio'] if not pd.isna(s['vol_ratio']) else 1.0) < cfg.MR_VOLUME_FADE_MAX,
    }

    print(f"  {'Filter':<30} | {'Signals':>7} | {'Avg PnL@{0}m':>12} | {'WR':>6} | {'Med PnL':>9}".format(eval_horizon))
    print(f"  {'─'*80}")
    for name, filt in filters.items():
        subset = [s for s in raw_signals if filt(s) and eval_horizon in s['fwd']]
        if not subset:
            print(f"  {name:<30} | {'0':>7} | {'N/A':>12} | {'N/A':>6} | {'N/A':>9}")
            continue
        pnls = [s['fwd'][eval_horizon] for s in subset]
        wr = sum(1 for p in pnls if p > 0) / len(pnls) * 100
        marker = "✅" if np.mean(pnls) > 0 else "❌"
        print(f"  {name:<30} | {len(subset):>7,} | {np.mean(pnls):>+11.4f}% | {wr:>5.1f}% | {np.median(pnls):>+8.4f}% {marker}")

    # =========================================================================
    # TEST 4: Regime shift? First 15 days vs last 15 days
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 4: REGIME SHIFT — First half vs second half of data")
    print(f"{'='*130}")

    if raw_signals:
        max_day = max(s['day_num'] for s in raw_signals)
        mid = max_day // 2

        for period, label in [(lambda s: s['day_num'] <= mid, f'First half (days 0-{mid})'),
                              (lambda s: s['day_num'] > mid, f'Second half (days {mid+1}-{max_day})')]:
            subset = [s for s in raw_signals if period(s) and eval_horizon in s['fwd']]
            if not subset:
                continue
            pnls = [s['fwd'][eval_horizon] for s in subset]
            wr = sum(1 for p in pnls if p > 0) / len(pnls) * 100
            marker = "✅" if np.mean(pnls) > 0 else "❌"
            print(f"  {label:<35} | {len(subset):>6} signals | "
                  f"Avg PnL {np.mean(pnls):>+.4f}% | WR {wr:.1f}% | Med {np.median(pnls):>+.4f}% {marker}")

    # =========================================================================
    # TEST 5: Per-coin raw accuracy
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 5: PER-COIN RAW SIGNAL ACCURACY (@{eval_horizon}m, no filters)")
    print(f"{'='*130}")

    for sym in SCALPER_COINS:
        subset = [s for s in raw_signals if s['symbol'] == sym and eval_horizon in s['fwd']]
        if not subset:
            print(f"  {sym:<15} | 0 signals")
            continue
        pnls = [s['fwd'][eval_horizon] for s in subset]
        wr = sum(1 for p in pnls if p > 0) / len(pnls) * 100
        longs = [s for s in subset if s['side'] == 'LONG']
        shorts = [s for s in subset if s['side'] == 'SHORT']
        l_pnl = np.mean([s['fwd'][eval_horizon] for s in longs]) if longs else 0
        s_pnl = np.mean([s['fwd'][eval_horizon] for s in shorts]) if shorts else 0
        marker = "✅" if np.mean(pnls) > 0 else "❌"
        print(f"  {sym:<15} | {len(subset):>5} sig | Avg {np.mean(pnls):>+.4f}% | WR {wr:>5.1f}% | "
              f"LONG({len(longs)})={l_pnl:>+.4f}% SHORT({len(shorts)})={s_pnl:>+.4f}% {marker}")

    # =========================================================================
    # TEST 6: LONG vs SHORT accuracy
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 6: LONG vs SHORT accuracy (@{eval_horizon}m, raw signals)")
    print(f"{'='*130}")

    for side in ['LONG', 'SHORT']:
        subset = [s for s in raw_signals if s['side'] == side and eval_horizon in s['fwd']]
        if not subset:
            continue
        pnls = [s['fwd'][eval_horizon] for s in subset]
        wr = sum(1 for p in pnls if p > 0) / len(pnls) * 100
        marker = "✅" if np.mean(pnls) > 0 else "❌"
        print(f"  {side:<6} | {len(subset):>6} signals | Avg PnL {np.mean(pnls):>+.4f}% | "
              f"WR {wr:.1f}% | Med {np.median(pnls):>+.4f}% {marker}")

    # =========================================================================
    # TEST 7: Relaxed VWAP thresholds — is 1.2 ATR too strict?
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 7: VWAP THRESHOLD SWEEP — Is 1.2 ATR too strict or too loose?")
    print(f"{'='*130}")

    for vwap_thresh in [0.5, 0.8, 1.0, 1.2, 1.5, 2.0, 2.5]:
        sigs = []
        for symbol, data in coin_data.items():
            df_1m = data['df_1m']
            for idx in range(30, len(df_1m) - 20):
                latest = df_1m.iloc[idx]
                vwap_atr_dist = latest.get('vwap_atr_dist', 0)
                rsi = latest.get('rsi', 50)
                if pd.isna(vwap_atr_dist) or pd.isna(rsi):
                    continue
                if abs(vwap_atr_dist) < vwap_thresh:
                    continue
                side = None
                if vwap_atr_dist < -vwap_thresh and rsi <= 30:
                    side = 'LONG'
                elif vwap_atr_dist > vwap_thresh and rsi >= 70:
                    side = 'SHORT'
                if side is None:
                    continue
                fwd = measure_forward(df_1m, idx, side, [5])
                if 5 in fwd:
                    sigs.append(fwd[5])

        if not sigs:
            print(f"  VWAP>{vwap_thresh:.1f} ATR + RSI 30/70 | 0 signals")
            continue
        wr = sum(1 for p in sigs if p > 0) / len(sigs) * 100
        marker = "✅" if np.mean(sigs) > 0 else "❌"
        print(f"  VWAP>{vwap_thresh:.1f} ATR + RSI 30/70 | {len(sigs):>6} signals | "
              f"Avg {np.mean(sigs):>+.4f}% | WR {wr:.1f}% | Med {np.median(sigs):>+.4f}% {marker}")

    # =========================================================================
    # TEST 8: RSI-ONLY baseline (no VWAP requirement at all)
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 8: RSI-ONLY BASELINE (no VWAP) — Does RSI alone have ANY edge?")
    print(f"{'='*130}")

    for rsi_lo, rsi_hi in [(25, 75), (20, 80), (15, 85), (28, 72), (30, 70), (35, 65)]:
        sigs = []
        for symbol, data in coin_data.items():
            df_1m = data['df_1m']
            for idx in range(30, len(df_1m) - 20):
                latest = df_1m.iloc[idx]
                rsi = latest.get('rsi', 50)
                if pd.isna(rsi):
                    continue
                side = None
                if rsi <= rsi_lo:
                    side = 'LONG'
                elif rsi >= rsi_hi:
                    side = 'SHORT'
                if side is None:
                    continue
                fwd = measure_forward(df_1m, idx, side, [5])
                if 5 in fwd:
                    sigs.append(fwd[5])

        if not sigs:
            continue
        wr = sum(1 for p in sigs if p > 0) / len(sigs) * 100
        marker = "✅" if np.mean(sigs) > 0 else "❌"
        print(f"  RSI {rsi_lo}/{rsi_hi} | {len(sigs):>7} signals | "
              f"Avg {np.mean(sigs):>+.4f}% | WR {wr:.1f}% | Med {np.median(sigs):>+.4f}% {marker}")

    # =========================================================================
    # TEST 9: BB-ONLY baseline (no RSI, no VWAP)
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 9: BOLLINGER BAND ONLY — Price outside bands = revert?")
    print(f"{'='*130}")

    for bb_lo, bb_hi in [(0.0, 1.0), (-0.05, 1.05), (-0.1, 1.1), (-0.2, 1.2)]:
        sigs = []
        for symbol, data in coin_data.items():
            df_1m = data['df_1m']
            for idx in range(30, len(df_1m) - 20):
                latest = df_1m.iloc[idx]
                bb_b = latest.get('bb_pct_b', 0.5)
                if pd.isna(bb_b):
                    continue
                side = None
                if bb_b <= bb_lo:
                    side = 'LONG'
                elif bb_b >= bb_hi:
                    side = 'SHORT'
                if side is None:
                    continue
                fwd = measure_forward(df_1m, idx, side, [3, 5, 7, 10])
                if 5 in fwd:
                    sigs.append({'side': side, 'fwd': fwd})

        if not sigs:
            print(f"  BB%B<{bb_lo}/>{bb_hi} | 0 signals")
            continue
        pnls5 = [s['fwd'][5] for s in sigs]
        wr = sum(1 for p in pnls5 if p > 0) / len(pnls5) * 100
        marker = "✅" if np.mean(pnls5) > 0 else "❌"
        print(f"  BB%B<{bb_lo}/>{bb_hi} | {len(sigs):>7} signals | "
              f"Avg@5m {np.mean(pnls5):>+.4f}% | WR {wr:.1f}% {marker}")

    # =========================================================================
    # TEST 10: HOUR-OF-DAY raw accuracy (no other filters)
    # =========================================================================
    print(f"\n{'='*130}")
    print(f"  TEST 10: HOUR-OF-DAY — Raw MR signal accuracy by hour (UTC)")
    print(f"{'='*130}")

    hour_stats = defaultdict(list)
    for s in raw_signals:
        if eval_horizon in s['fwd']:
            hour_stats[s['hour']].append(s['fwd'][eval_horizon])

    print(f"  {'Hour':>4} | {'Signals':>7} | {'Avg PnL':>9} | {'WR':>6} | {'Status':>8}")
    print(f"  {'─'*50}")
    for h in range(24):
        pnls = hour_stats.get(h, [])
        if not pnls:
            print(f"  {h:>4} | {0:>7} |    N/A    |  N/A  |")
            continue
        wr = sum(1 for p in pnls if p > 0) / len(pnls) * 100
        avg = np.mean(pnls)
        label = "GOOD ✅" if avg > 0 else "BAD  ❌"
        in_bad = "⛔FILTERED" if h in cfg.BAD_HOURS else ""
        print(f"  {h:>4} | {len(pnls):>7} | {avg:>+8.4f}% | {wr:>5.1f}% | {label} {in_bad}")

    # =========================================================================
    # SUMMARY
    # =========================================================================
    total_time = _time.time() - t_start
    print(f"\n{'='*130}")
    print(f"  ⏱️  Diagnostic completed in {total_time:.1f}s")
    print(f"{'='*130}")


if __name__ == '__main__':
    main()
