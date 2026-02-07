#!/usr/bin/env python3
"""Quick status check - deals, balance, and trend"""
import json

with open('data/risk_state.json', 'r') as f:
    data = json.load(f)

trades = data['trade_history']
capital = data['current_capital']

print("\n" + "="*70)
print("🤖 TRADING BOT STATUS")
print("="*70)

print(f"\n💰 Current Capital: ${capital:.2f}")

wins = [t for t in trades if t['pnl'] > 0]
losses = [t for t in trades if t['pnl'] <= 0]
total_pnl = sum(t['pnl'] for t in trades)

print(f"\n📊 TRADE SUMMARY ({len(trades)} trades)")
print("-"*40)
print(f"   Winners: {len(wins)} ({len(wins)/len(trades)*100:.1f}%)")
print(f"   Losers:  {len(losses)} ({len(losses)/len(trades)*100:.1f}%)")
print(f"   Net PnL: ${total_pnl:.2f}")

shorts = [t for t in trades if t['side'] == 'SHORT']
longs = [t for t in trades if t['side'] == 'LONG']
short_pnl = sum(t['pnl'] for t in shorts)
long_pnl = sum(t['pnl'] for t in longs)
short_wins = len([t for t in shorts if t['pnl'] > 0])
long_wins = len([t for t in longs if t['pnl'] > 0])

print(f"\n📉 SHORTS: {len(shorts)} trades | {short_wins}/{len(shorts)} wins | ${short_pnl:+.2f}")
print(f"📈 LONGS:  {len(longs)} trades | {long_wins}/{len(longs)} wins | ${long_pnl:+.2f}")

print(f"\n📈 BALANCE TREND (Last 15 trades)")
print("-"*55)
print(f"{'#':<3} {'Symbol':<14} {'Side':<6} {'PnL':>8} {'PnL%':>8} {'Balance':>10}")
print("-"*55)

running = 50.0
for i, t in enumerate(trades):
    running += t['pnl']

running = 50.0
start = max(0, len(trades) - 15)
for i, t in enumerate(trades[:start]):
    running += t['pnl']

for i, t in enumerate(trades[start:], start + 1):
    running += t['pnl']
    icon = "🟢" if t['pnl'] > 0 else "🔴"
    print(f"{i:<3} {t['symbol']:<14} {t['side']:<6} {icon}${t['pnl']:>+6.2f} {t['pnl_pct']:>+7.1f}% ${running:>8.2f}")

print(f"\n⚠️  BIG LOSSES (>4% loss = SL failure)")
print("-"*40)
big_losses = [t for t in trades if t['pnl_pct'] < -4]
if big_losses:
    for t in big_losses:
        print(f"   🔴 {t['symbol']} {t['side']}: {t['pnl_pct']:.1f}% (${t['pnl']:.2f})")
    print(f"   Total damage: ${sum(t['pnl'] for t in big_losses):.2f}")
else:
    print("   ✅ None! All stops working correctly.")

print("\n" + "="*70)
print(f"Last updated: {data['last_updated']}")
print("="*70 + "\n")
