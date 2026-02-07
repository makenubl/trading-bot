#!/usr/bin/env python3
"""Resume M8+ sweep — only run the 5 remaining configs (TP5-TP8, V29)
and combine with the 30 already-completed results."""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))

# Import everything from the main sweep
from test_m8_sweep import (
    CONFIGS, run_config, add_all_indicators, classify_btc_regime,
    get_regime_at, TEST_COINS, M8_SL_TIERS,
    BLACKLISTED_PAIRS, FUNDING_SKIP_SHORTS_ENABLED
)
import pandas as pd
import json
from datetime import datetime, timedelta
from collections import defaultdict

# Already completed results (from the run output)
COMPLETED = {
    'ADX20': {'pnl': 470.89, 'pf': 2.11, 'wr': 16.0, 'dd': 29.7, 'neg': 0},
    'ADX22': {'pnl': 397.26, 'pf': 2.07, 'wr': 16.0, 'dd': 29.6, 'neg': 0},
    'ADX28': {'pnl': 329.99, 'pf': 2.15, 'wr': 16.2, 'dd': 30.0, 'neg': 1},
    'ADX30': {'pnl': 220.99, 'pf': 1.95, 'wr': 15.7, 'dd': 28.5, 'neg': 1},
    'C1':    {'pnl': 415.54, 'pf': 2.22, 'wr': 16.2, 'dd': 31.1, 'neg': 0},
    'C2':    {'pnl': 228.03, 'pf': 1.79, 'wr': 16.2, 'dd': 32.5, 'neg': 1},
    'C3':    {'pnl': 265.29, 'pf': 2.11, 'wr': 15.6, 'dd': 29.5, 'neg': 1},
    'C4':    {'pnl': 390.91, 'pf': 2.21, 'wr': 15.9, 'dd': 31.1, 'neg': 0},
    'C5':    {'pnl': 562.52, 'pf': 2.39, 'wr': 17.2, 'dd': 31.8, 'neg': 0},
    'C6':    {'pnl': 243.57, 'pf': 1.75, 'wr': 16.3, 'dd': 33.3, 'neg': 0},
    'CD120': {'pnl': 257.10, 'pf': 1.97, 'wr': 15.4, 'dd': 27.7, 'neg': 0},
    'CD30':  {'pnl': 397.36, 'pf': 2.08, 'wr': 16.1, 'dd': 30.9, 'neg': 0},
    'CD45':  {'pnl': 352.97, 'pf': 2.14, 'wr': 16.0, 'dd': 32.5, 'neg': 1},
    'CD90':  {'pnl': 267.61, 'pf': 1.97, 'wr': 15.6, 'dd': 29.4, 'neg': 1},
    'M8':    {'pnl': 425.35, 'pf': 2.23, 'wr': 16.7, 'dd': 31.1, 'neg': 0},
    'MP3':   {'pnl': 171.64, 'pf': 2.13, 'wr': 15.6, 'dd': 25.4, 'neg': 1},
    'MP4':   {'pnl': 276.48, 'pf': 2.12, 'wr': 16.0, 'dd': 29.5, 'neg': 1},
    'MP7':   {'pnl': 357.69, 'pf': 1.99, 'wr': 15.6, 'dd': 31.4, 'neg': 0},
    'SS35':  {'pnl': 487.93, 'pf': 2.15, 'wr': 16.8, 'dd': 34.0, 'neg': 0},
    'SS40':  {'pnl': 562.52, 'pf': 2.39, 'wr': 17.2, 'dd': 31.8, 'neg': 0},
    'SS50':  {'pnl': 245.92, 'pf': 1.95, 'wr': 15.4, 'dd': 29.7, 'neg': 0},
    'SS55':  {'pnl': 211.55, 'pf': 1.93, 'wr': 15.1, 'dd': 28.5, 'neg': 1},
    'TP1':   {'pnl': 292.52, 'pf': 1.86, 'wr': 18.1, 'dd': 28.5, 'neg': 0},
    'TP10':  {'pnl': 284.21, 'pf': 1.87, 'wr': 17.0, 'dd': 31.1, 'neg': 0},
    'TP11':  {'pnl': 266.92, 'pf': 1.85, 'wr': 16.6, 'dd': 31.1, 'neg': 0},
    'TP12':  {'pnl': 415.54, 'pf': 2.22, 'wr': 16.2, 'dd': 31.1, 'neg': 0},
    'TP2':   {'pnl': 205.65, 'pf': 1.80, 'wr': 16.6, 'dd': 29.0, 'neg': 1},
    'TP3':   {'pnl': 302.08, 'pf': 2.18, 'wr': 15.1, 'dd': 32.4, 'neg': 1},
    'TP4':   {'pnl': 239.35, 'pf': 2.08, 'wr': 14.2, 'dd': 36.4, 'neg': 1},
}

# Remaining configs to run
REMAINING = ['TP5', 'TP6', 'TP7', 'TP8', 'TP9', 'V29']

def main():
    print(f"\n📁 Loading cached data...")
    from download_data import load_cached

    btc_daily = load_cached('BTCUSDT', '1d')
    regimes = classify_btc_regime(btc_daily)
    print(f"   BTC regime: {len(regimes)} days")

    coin_data = {}
    for symbol in TEST_COINS:
        df_15m = load_cached(symbol, '15m')
        df_1h = load_cached(symbol, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None and len(df_1h) > 50: df_1h = add_all_indicators(df_1h)
            coin_data[symbol] = {'15m': df_15m, '1h': df_1h}
    print(f"   Loaded {len(coin_data)} coins")

    funding_data = {}
    fp = os.path.join(os.path.dirname(__file__), 'data', 'cache', 'funding_rates.json')
    if os.path.exists(fp):
        with open(fp, 'r') as f: raw = json.load(f)
        for symbol, records in raw.items():
            fr_list = []
            for rec in records:
                ts_key = 'fundingTime' if 'fundingTime' in rec else 'time'
                rate_key = 'fundingRate' if 'fundingRate' in rec else 'rate'
                ts = pd.Timestamp(rec[ts_key], unit='ms', tz='UTC').tz_localize(None)
                fr_list.append((ts, float(rec[rate_key])))
            fr_list.sort(key=lambda x: x[0])
            funding_data[symbol] = fr_list
        print(f"   Funding: {len(funding_data)} symbols")

    all_times = set()
    for sym, data in coin_data.items(): all_times.update(data['15m'].index)
    all_times = sorted(all_times)
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=365))
    test_times = [t for t in all_times if t >= cutoff]
    print(f"   Period: {test_times[0]} → {test_times[-1]} ({len(test_times)} steps)")

    # Run only remaining configs
    to_run = {k: v for k, v in CONFIGS.items() if k in REMAINING}
    print(f"\n{'='*80}")
    print(f"  RESUMING — {len(to_run)} remaining configs")
    print(f"{'='*80}")

    new_results = []
    for i, (key, config) in enumerate(sorted(to_run.items())):
        print(f"  [{key:<5}] {config['name']:<45} ({i+1}/{len(to_run)})", end='', flush=True)
        r = run_config(key, config, coin_data, regimes, funding_data, test_times)
        print(f"  → ${r['pnl']:>+8.2f} | PF {r['pf']:.2f} | WR {r['win_rate']:.1f}% | DD {r['dd']:.1f}% | Neg {r['neg_months']}/{r.get('total_months','?')}")
        new_results.append(r)

    # Combine all results
    all_results = []
    # Add completed (without monthly detail)
    for key, data in COMPLETED.items():
        all_results.append({
            'key': key, 'name': CONFIGS[key]['name'],
            'pnl': data['pnl'], 'pf': data['pf'], 'win_rate': data['wr'],
            'dd': data['dd'], 'neg_months': data['neg'], 'total_months': 9,
            'tp': 0, 'sl': 0,  # not tracked in cached
        })
    # Add new
    all_results.extend(new_results)

    all_results.sort(key=lambda x: x['pnl'], reverse=True)
    m8_pnl = 425.35

    print(f"\n{'='*80}")
    print(f"  FULL RESULTS — ALL {len(all_results)} configs (sorted by PnL)")
    print(f"{'='*80}")
    print(f"\n  {'#':>3} {'Key':<6} {'Name':<50} {'PnL':>10} {'Δ vs M8':>10} {'PF':>6} {'WR%':>7} {'DD%':>7} {'Neg':>5}")
    print(f"  {'-'*3} {'-'*6} {'-'*50} {'-'*10} {'-'*10} {'-'*6} {'-'*7} {'-'*7} {'-'*5}")

    for i, r in enumerate(all_results):
        delta = r['pnl'] - m8_pnl
        marker = " ✅" if delta > 0 else (" ⭐" if r['key'] == 'M8' else "")
        neg_str = f"{r['neg_months']}/{r.get('total_months', '?')}"
        print(f"  {i+1:>3} {r['key']:<6} {r['name']:<50} ${r['pnl']:>+8.2f} ${delta:>+8.2f} {r['pf']:>5.2f} {r['win_rate']:>6.1f}% {r['dd']:>6.1f}% {neg_str:>5}{marker}")

    # Best overall
    best = all_results[0]
    print(f"\n  🏆 BEST OVERALL: [{best['key']}] {best['name']}")
    print(f"     PnL: ${best['pnl']:+.2f} (Δ ${best['pnl'] - m8_pnl:+.2f} vs M8)")
    print(f"     PF: {best['pf']:.2f} | WR: {best['win_rate']:.1f}% | DD: {best['dd']:.1f}% | Neg: {best['neg_months']}/{best.get('total_months','?')}")

    if 'monthly' in best:
        print(f"\n     Monthly PnL:")
        for m in sorted(best['monthly'].keys()):
            marker = "✅" if best['monthly'][m] >= 0 else "❌"
            print(f"       {m}: ${best['monthly'][m]:+.2f} {marker}")

    # Best with 0 neg months
    zero_neg = [r for r in all_results if r['neg_months'] == 0]
    if zero_neg:
        best_z = zero_neg[0]
        print(f"\n  🌟 BEST WITH 0 NEG MONTHS: [{best_z['key']}] {best_z['name']}")
        print(f"     PnL: ${best_z['pnl']:+.2f} | PF: {best_z['pf']:.2f} | DD: {best_z['dd']:.1f}%")

    # Section winners
    sections = {
        'Dynamic TP': [r for r in all_results if r['key'].startswith('TP')],
        'Cooldown':   [r for r in all_results if r['key'].startswith('CD')],
        'Max Pos':    [r for r in all_results if r['key'].startswith('MP')],
        'Signal':     [r for r in all_results if r['key'].startswith('SS')],
        'ADX':        [r for r in all_results if r['key'].startswith('ADX')],
        'Combo':      [r for r in all_results if r['key'].startswith('C')],
    }
    print(f"\n  📊 BEST PER SECTION:")
    for section, items in sections.items():
        if items:
            best_s = max(items, key=lambda x: x['pnl'])
            delta = best_s['pnl'] - m8_pnl
            marker = "✅" if delta > 0 else "❌"
            print(f"     {section:<12} [{best_s['key']}] ${best_s['pnl']:+.2f} (Δ${delta:+.2f}) {marker}")

    print(f"\n✅ Done! All {len(all_results)} configs complete.")


if __name__ == '__main__':
    main()
