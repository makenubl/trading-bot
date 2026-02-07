#!/usr/bin/env python3
"""Resume SS40 sweep — only run remaining 16 configs, combine with 19 completed."""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))

from test_ss40_sweep import (
    CONFIGS, run_config, add_all_indicators, classify_btc_regime,
    TEST_COINS, M8_SL_TIERS
)
import pandas as pd
import json
from datetime import datetime, timedelta

# Already completed results
COMPLETED = {
    'A00':   {'pnl': 556.78, 'pf': 2.26, 'wr': 16.0, 'dd': 33.3, 'neg': 0, 'trades': 860},
    'A18':   {'pnl': 587.72, 'pf': 2.23, 'wr': 16.3, 'dd': 30.4, 'neg': 0, 'trades': 832},
    'A20':   {'pnl': 554.38, 'pf': 2.24, 'wr': 16.3, 'dd': 31.1, 'neg': 0, 'trades': 827},
    'A22':   {'pnl': 515.38, 'pf': 2.20, 'wr': 16.4, 'dd': 33.3, 'neg': 0, 'trades': 805},
    'A23':   {'pnl': 603.34, 'pf': 2.28, 'wr': 17.0, 'dd': 28.3, 'neg': 0, 'trades': 782},
    'A24':   {'pnl': 556.49, 'pf': 2.34, 'wr': 17.0, 'dd': 32.6, 'neg': 0, 'trades': 764},
    'BL_M8': {'pnl': 425.35, 'pf': 2.23, 'wr': 16.7, 'dd': 31.1, 'neg': 0, 'trades': 737},
    'BL_SS': {'pnl': 562.52, 'pf': 2.39, 'wr': 17.2, 'dd': 31.8, 'neg': 0, 'trades': 749},
    'D030':  {'pnl': 440.15, 'pf': 2.08, 'wr': 16.2, 'dd': 29.7, 'neg': 0, 'trades': 790},
    'D045':  {'pnl': 448.15, 'pf': 2.19, 'wr': 16.4, 'dd': 33.3, 'neg': 0, 'trades': 774},
    'D050':  {'pnl': 562.52, 'pf': 2.39, 'wr': 17.2, 'dd': 31.8, 'neg': 0, 'trades': 749},
    'D090':  {'pnl': 298.76, 'pf': 2.04, 'wr': 15.8, 'dd': 29.1, 'neg': 1, 'trades': 709},
    'P4':    {'pnl': 329.28, 'pf': 2.28, 'wr': 16.3, 'dd': 30.3, 'neg': 1, 'trades': 668},
    'P6':    {'pnl': 547.72, 'pf': 2.29, 'wr': 16.9, 'dd': 31.8, 'neg': 0, 'trades': 798},
    'P7':    {'pnl': 457.54, 'pf': 2.15, 'wr': 16.1, 'dd': 32.2, 'neg': 0, 'trades': 836},
    'S01':   {'pnl': 508.93, 'pf': 2.22, 'wr': 17.0, 'dd': 33.7, 'neg': 0, 'trades': 766},
    'S02':   {'pnl': 577.50, 'pf': 2.39, 'wr': 17.2, 'dd': 33.3, 'neg': 0, 'trades': 762},
    'S03':   {'pnl': 574.84, 'pf': 2.38, 'wr': 17.2, 'dd': 33.3, 'neg': 0, 'trades': 763},
    'S04':   {'pnl': 616.64, 'pf': 2.43, 'wr': 17.4, 'dd': 32.6, 'neg': 0, 'trades': 753},
}

REMAINING = ['S05', 'S06', 'S07', 'S08', 'S09', 'S10', 'S11', 'S12', 'X01', 'X02', 'X03', 'X04', 'X05', 'X06', 'X07', 'X08']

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

    to_run = {k: v for k, v in CONFIGS.items() if k in REMAINING}
    ss40_pnl = 562.52
    m8_pnl = 425.35

    print(f"\n{'='*80}")
    print(f"  RESUMING SS40 SWEEP — {len(to_run)} remaining configs")
    print(f"  Current leader: S04 (sig 0.39/0.34) = $+616.64, PF 2.43")
    print(f"{'='*80}")

    new_results = []
    for i, (key, config) in enumerate(sorted(to_run.items())):
        print(f"  [{key:<5}] {config['name']:<40} ({i+1}/{len(to_run)})", end='', flush=True)
        r = run_config(key, config, coin_data, regimes, funding_data, test_times)
        delta_ss = r['pnl'] - ss40_pnl
        print(f"  → ${r['pnl']:>+8.2f} | Δ${delta_ss:>+7.2f} | PF {r['pf']:.2f} | WR {r['win_rate']:.1f}% | DD {r['dd']:.1f}% | Neg {r['neg_months']}/{r.get('total_months','?')} | T:{r['trades']}")
        new_results.append(r)

    # Combine all
    all_results = []
    for key, data in COMPLETED.items():
        all_results.append({
            'key': key, 'name': CONFIGS[key]['name'],
            'pnl': data['pnl'], 'pf': data['pf'], 'win_rate': data['wr'],
            'dd': data['dd'], 'neg_months': data['neg'], 'total_months': 9,
            'tp': 0, 'sl': 0, 'trades': data['trades'],
        })
    all_results.extend(new_results)
    all_results.sort(key=lambda x: x['pnl'], reverse=True)

    print(f"\n{'='*80}")
    print(f"  FULL RANKING — ALL {len(all_results)} configs")
    print(f"{'='*80}")
    print(f"\n  {'#':>3} {'Key':<6} {'Name':<42} {'PnL':>10} {'Δ SS40':>9} {'Δ M8':>9} {'PF':>6} {'WR%':>7} {'DD%':>7} {'Neg':>5} {'Trades':>6}")
    print(f"  {'-'*3} {'-'*6} {'-'*42} {'-'*10} {'-'*9} {'-'*9} {'-'*6} {'-'*7} {'-'*7} {'-'*5} {'-'*6}")

    for i, r in enumerate(all_results):
        d_ss = r['pnl'] - ss40_pnl
        d_m8 = r['pnl'] - m8_pnl
        neg_str = f"{r['neg_months']}/{r.get('total_months', '?')}"
        marker = " 🏆" if i == 0 else (" ✅" if d_ss > 0 else "")
        print(f"  {i+1:>3} {r['key']:<6} {r['name']:<42} ${r['pnl']:>+8.2f} ${d_ss:>+7.2f} ${d_m8:>+7.2f} {r['pf']:>5.2f} {r['win_rate']:>6.1f}% {r['dd']:>6.1f}% {neg_str:>5} {r['trades']:>6}{marker}")

    best = all_results[0]
    print(f"\n  🏆 BEST OVERALL: [{best['key']}] {best['name']}")
    print(f"     PnL: ${best['pnl']:+.2f} (Δ ${best['pnl'] - ss40_pnl:+.2f} vs SS40, Δ ${best['pnl'] - m8_pnl:+.2f} vs M8)")
    print(f"     PF: {best['pf']:.2f} | WR: {best['win_rate']:.1f}% | DD: {best['dd']:.1f}% | Neg: {best['neg_months']}/{best.get('total_months','?')}")
    print(f"     Trades: {best.get('trades', '?')}")

    if 'monthly' in best:
        print(f"\n     Monthly PnL:")
        for m in sorted(best['monthly'].keys()):
            marker = "✅" if best['monthly'][m] >= 0 else "❌"
            print(f"       {m}: ${best['monthly'][m]:+.2f} {marker}")

    zero_neg = [r for r in all_results if r['neg_months'] == 0]
    if zero_neg:
        best_z = zero_neg[0]
        print(f"\n  🌟 BEST WITH 0 NEG MONTHS: [{best_z['key']}] {best_z['name']}")
        print(f"     PnL: ${best_z['pnl']:+.2f} | PF: {best_z['pf']:.2f} | DD: {best_z['dd']:.1f}%")

    sections = {
        'Signal Fine': [r for r in all_results if r['key'].startswith('S')],
        'ADX':         [r for r in all_results if r['key'].startswith('A')],
        'Cooldown':    [r for r in all_results if r['key'].startswith('D')],
        'Max Pos':     [r for r in all_results if r['key'].startswith('P')],
        'Combos':      [r for r in all_results if r['key'].startswith('X')],
    }
    print(f"\n  📊 BEST PER SECTION:")
    for section, items in sections.items():
        if items:
            best_s = max(items, key=lambda x: x['pnl'])
            d = best_s['pnl'] - ss40_pnl
            marker = "✅" if d > 0 else "❌"
            print(f"     {section:<14} [{best_s['key']}] {best_s['name']:<38} ${best_s['pnl']:+.2f} (Δ${d:+.2f} vs SS40) {marker}")

    print(f"\n✅ Done! All {len(all_results)} configs complete.")


if __name__ == '__main__':
    main()
