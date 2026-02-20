#!/usr/bin/env python3
"""Analyze symbol performance to identify problematic coins"""

import json
from collections import defaultdict

# Load risk state
with open('data/risk_state.json', 'r') as f:
    data = json.load(f)

trade_history = data['trade_history']

# Group by symbol
symbol_stats = defaultdict(lambda: {
    'trades': [],
    'wins': 0,
    'losses': 0,
    'total_pnl': 0,
    'total_fees': 0,
    'total_pnl_raw': 0,
})

for trade in trade_history:
    symbol = trade['symbol']
    pnl = trade['pnl']

    symbol_stats[symbol]['trades'].append(trade)
    symbol_stats[symbol]['total_pnl'] += pnl
    symbol_stats[symbol]['total_fees'] += trade['fees']
    symbol_stats[symbol]['total_pnl_raw'] += trade['pnl_raw']

    if pnl > 0:
        symbol_stats[symbol]['wins'] += 1
    else:
        symbol_stats[symbol]['losses'] += 1

# Calculate metrics
results = []
for symbol, stats in symbol_stats.items():
    total_trades = len(stats['trades'])
    if total_trades == 0:
        continue

    win_rate = (stats['wins'] / total_trades) * 100
    avg_fee = stats['total_fees'] / total_trades

    # Fee-to-PnL ratio (how much of raw PnL is eaten by fees)
    if abs(stats['total_pnl_raw']) > 0.01:
        fee_ratio = (stats['total_fees'] / abs(stats['total_pnl_raw'])) * 100
    else:
        fee_ratio = 0

    # Find largest loss
    largest_loss = min([t['pnl'] for t in stats['trades']])

    # Calculate variance (how unpredictable)
    pnls = [t['pnl'] for t in stats['trades']]
    avg_pnl = sum(pnls) / len(pnls)
    variance = sum((x - avg_pnl) ** 2 for x in pnls) / len(pnls)
    std_dev = variance ** 0.5

    results.append({
        'symbol': symbol,
        'trades': total_trades,
        'win_rate': win_rate,
        'total_pnl': stats['total_pnl'],
        'avg_fee': avg_fee,
        'fee_ratio': fee_ratio,
        'largest_loss': largest_loss,
        'std_dev': std_dev,
        'wins': stats['wins'],
        'losses': stats['losses'],
    })

# Sort by total PnL (worst first)
results.sort(key=lambda x: x['total_pnl'])

print("=" * 100)
print("SYMBOL PERFORMANCE ANALYSIS")
print("=" * 100)
print()

# Worst performers (negative PnL, min 2 trades)
print("🔴 WORST PERFORMERS (Negative PnL, min 2 trades):")
print("-" * 100)
print(f"{'Symbol':<15} {'Trades':>6} {'WR %':>6} {'Total PnL':>10} {'Avg Fee':>10} {'Fee %':>7} {'Largest Loss':>12}")
print("-" * 100)
for r in results:
    if r['total_pnl'] < 0 and r['trades'] >= 2:
        print(f"{r['symbol']:<15} {r['trades']:>6} {r['win_rate']:>6.1f} ${r['total_pnl']:>9.2f} ${r['avg_fee']:>9.4f} {r['fee_ratio']:>6.1f}% ${r['largest_loss']:>11.2f}")

print()
print("⚠️  HIGH FEE SYMBOLS (Fee-to-PnL ratio > 50%, or avg fee > $0.20):")
print("-" * 100)
print(f"{'Symbol':<15} {'Trades':>6} {'Total PnL':>10} {'Avg Fee':>10} {'Fee Ratio':>10} {'Status':<10}")
print("-" * 100)
high_fee_symbols = sorted([r for r in results if r['fee_ratio'] > 50 or r['avg_fee'] > 0.20],
                          key=lambda x: x['fee_ratio'], reverse=True)
for r in high_fee_symbols[:15]:
    status = "NEGATIVE" if r['total_pnl'] < 0 else "positive"
    print(f"{r['symbol']:<15} {r['trades']:>6} ${r['total_pnl']:>9.2f} ${r['avg_fee']:>9.4f} {r['fee_ratio']:>9.1f}% {status:<10}")

print()
print("📊 LOW WIN RATE SYMBOLS (< 40%, min 3 trades):")
print("-" * 100)
print(f"{'Symbol':<15} {'Trades':>6} {'W-L':>8} {'WR %':>6} {'Total PnL':>10} {'Avg Fee':>10}")
print("-" * 100)
low_wr = sorted([r for r in results if r['win_rate'] < 40 and r['trades'] >= 3],
                key=lambda x: x['win_rate'])
for r in low_wr:
    print(f"{r['symbol']:<15} {r['trades']:>6} {r['wins']:>2}-{r['losses']:<4} {r['win_rate']:>6.1f} ${r['total_pnl']:>9.2f} ${r['avg_fee']:>9.4f}")

print()
print("🎯 RECOMMENDED BLACKLIST ADDITIONS:")
print("-" * 100)

# Criteria for blacklist:
# 1. Negative PnL with min 3 trades
# 2. Win rate < 35% OR
# 3. High fee ratio (> 80%) with negative PnL OR
# 4. Large losses (< -$5 per trade on average) with negative total PnL

blacklist_candidates = []
for r in results:
    reasons = []

    if r['trades'] >= 3 and r['total_pnl'] < -2:
        if r['win_rate'] < 35:
            reasons.append(f"Low WR ({r['win_rate']:.1f}%)")

        if r['fee_ratio'] > 80:
            reasons.append(f"High fees ({r['fee_ratio']:.0f}%)")

        avg_pnl = r['total_pnl'] / r['trades']
        if avg_pnl < -2:
            reasons.append(f"Avg loss ${avg_pnl:.2f}/trade")

    if reasons:
        blacklist_candidates.append({
            'symbol': r['symbol'],
            'reasons': reasons,
            'total_pnl': r['total_pnl'],
            'trades': r['trades'],
            'win_rate': r['win_rate'],
        })

blacklist_candidates.sort(key=lambda x: x['total_pnl'])

for bc in blacklist_candidates:
    print(f"  {bc['symbol']:<15} ({bc['trades']} trades, {bc['win_rate']:.1f}% WR, ${bc['total_pnl']:.2f} PnL)")
    print(f"                  Reasons: {', '.join(bc['reasons'])}")

print()
print("✅ BEST PERFORMERS (Top 10 by total PnL):")
print("-" * 100)
print(f"{'Symbol':<15} {'Trades':>6} {'W-L':>8} {'WR %':>6} {'Total PnL':>10} {'Avg Fee':>10}")
print("-" * 100)
best = sorted(results, key=lambda x: x['total_pnl'], reverse=True)[:10]
for r in best:
    print(f"{r['symbol']:<15} {r['trades']:>6} {r['wins']:>2}-{r['losses']:<4} {r['win_rate']:>6.1f} ${r['total_pnl']:>9.2f} ${r['avg_fee']:>9.4f}")

print()
print("=" * 100)
print(f"Total symbols analyzed: {len(results)}")
print(f"Total trades: {len(trade_history)}")
print(f"Overall PnL: ${sum(r['total_pnl'] for r in results):.2f}")
print("=" * 100)
