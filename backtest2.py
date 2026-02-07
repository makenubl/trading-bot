#!/usr/bin/env python3
"""
Improved Backtest - Tests actual live trades from risk_state.json
"""
import json
from datetime import datetime

with open('/Users/ubl/trading-bot/data/risk_state.json') as f:
    data = json.load(f)

trades = data['trade_history']

print("=" * 60)
print("ACTUAL TRADE PERFORMANCE ANALYSIS")
print("=" * 60)

wins = [t for t in trades if t['pnl'] > 0]
losses = [t for t in trades if t['pnl'] <= 0]

total_pnl = sum(t['pnl'] for t in trades)
avg_win = sum(t['pnl'] for t in wins) / len(wins) if wins else 0
avg_loss = sum(t['pnl'] for t in losses) / len(losses) if losses else 0

# Categorize by side
longs = [t for t in trades if t['side'] == 'LONG']
shorts = [t for t in trades if t['side'] == 'SHORT']

long_pnl = sum(t['pnl'] for t in longs)
short_pnl = sum(t['pnl'] for t in shorts)

long_wins = len([t for t in longs if t['pnl'] > 0])
short_wins = len([t for t in shorts if t['pnl'] > 0])

print(f"\nTotal Trades: {len(trades)}")
print(f"Win Rate: {len(wins)}/{len(trades)} = {100*len(wins)/len(trades):.1f}%")
print(f"")
print(f"Avg Win: ${avg_win:.4f}")
print(f"Avg Loss: ${avg_loss:.4f}")
print(f"R:R Ratio: {abs(avg_win/avg_loss) if avg_loss else 0:.2f}:1")
print(f"")
print(f"LONG trades: {len(longs)}, {long_wins} wins, PnL: ${long_pnl:.4f}")
print(f"SHORT trades: {len(shorts)}, {short_wins} wins, PnL: ${short_pnl:.4f}")
print(f"")
print(f"Total PnL: ${total_pnl:.4f}")

# Find biggest winners and losers
sorted_trades = sorted(trades, key=lambda x: x['pnl'])
print(f"\n--- TOP 3 LOSSES ---")
for t in sorted_trades[:3]:
    print(f"  {t['symbol']} {t['side']}: ${t['pnl']:.4f} ({t['pnl_pct']:.1f}%)")

print(f"\n--- TOP 3 WINS ---")
for t in sorted_trades[-3:]:
    print(f"  {t['symbol']} {t['side']}: ${t['pnl']:.4f} ({t['pnl_pct']:.1f}%)")

# Calculate what the fixes would have prevented
big_losses = [t for t in trades if t['pnl_pct'] < -5]
print(f"\n--- TRADES THAT EXCEEDED 5% LOSS (would be blocked by new 0.8% SL) ---")
blocked_loss = 0
for t in big_losses:
    max_loss = 0.8 * 5  # 0.8% * 5x leverage = 4% max
    actual_loss = abs(t['pnl'])
    saved = actual_loss - (actual_loss * (4 / abs(t['pnl_pct'])))
    blocked_loss += saved
    print(f"  {t['symbol']} {t['side']}: Lost {t['pnl_pct']:.1f}%, would have lost ~4%")

print(f"\nWith fixed SL, you would have saved: ~${blocked_loss:.2f}")
print(f"Adjusted PnL: ${total_pnl + blocked_loss:.2f}")
