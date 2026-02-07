#!/usr/bin/env python3
"""
CHECK RECENT TRADES
===================
Quick script to view trade history and performance
"""

import json
import os
from datetime import datetime, timedelta
from collections import defaultdict

def load_trades(log_file='trade_history.json'):
    """Load trades from log file"""
    if not os.path.exists(log_file):
        print(f"❌ No trade history found at {log_file}")
        print("   Trades will be logged once you start trading with adaptive_router.py")
        return []
    
    with open(log_file, 'r') as f:
        return json.load(f)


def analyze_trades(trades):
    """Analyze trade performance"""
    if not trades:
        return
    
    # Filter closed trades
    closed = [t for t in trades if t.get('exit_time')]
    open_trades = [t for t in trades if not t.get('exit_time')]
    
    print("\n" + "=" * 70)
    print("📊 TRADE PERFORMANCE ANALYSIS")
    print("=" * 70)
    
    # Open positions
    if open_trades:
        print(f"\n📌 OPEN POSITIONS: {len(open_trades)}")
        for t in open_trades:
            print(f"   {t['symbol']} | {t['direction']} | Entry: ${t['entry_price']:.4f}")
            print(f"      Strategy: {t['strategy']} | Regime: {t['regime']}")
    
    if not closed:
        print("\n❌ No closed trades yet")
        return
    
    # Overall stats
    total_pnl = sum(t.get('pnl_usd', 0) for t in closed)
    wins = sum(1 for t in closed if t.get('pnl_usd', 0) > 0)
    wr = wins / len(closed) * 100 if closed else 0
    
    print(f"\n📈 OVERALL ({len(closed)} trades)")
    print(f"   Win Rate: {wr:.1f}% ({wins}W / {len(closed)-wins}L)")
    print(f"   Total PnL: ${total_pnl:.2f}")
    print(f"   Avg Trade: ${total_pnl/len(closed):.2f}")
    
    # By strategy
    print(f"\n📊 BY STRATEGY:")
    by_strat = defaultdict(list)
    for t in closed:
        by_strat[t['strategy']].append(t)
    
    for strat, strat_trades in sorted(by_strat.items(), key=lambda x: sum(t.get('pnl_usd', 0) for t in x[1]), reverse=True):
        pnl = sum(t.get('pnl_usd', 0) for t in strat_trades)
        w = sum(1 for t in strat_trades if t.get('pnl_usd', 0) > 0)
        wr = w / len(strat_trades) * 100
        print(f"   {strat}: {len(strat_trades)} trades, {wr:.0f}% WR, ${pnl:.2f}")
    
    # By coin
    print(f"\n🪙 BY COIN:")
    by_coin = defaultdict(list)
    for t in closed:
        by_coin[t['symbol']].append(t)
    
    for coin, coin_trades in sorted(by_coin.items(), key=lambda x: sum(t.get('pnl_usd', 0) for t in x[1]), reverse=True):
        pnl = sum(t.get('pnl_usd', 0) for t in coin_trades)
        w = sum(1 for t in coin_trades if t.get('pnl_usd', 0) > 0)
        wr = w / len(coin_trades) * 100
        print(f"   {coin}: {len(coin_trades)} trades, {wr:.0f}% WR, ${pnl:.2f}")
    
    # By regime
    print(f"\n🌡️ BY REGIME:")
    by_regime = defaultdict(list)
    for t in closed:
        by_regime[t['regime']].append(t)
    
    for regime, regime_trades in sorted(by_regime.items(), key=lambda x: sum(t.get('pnl_usd', 0) for t in x[1]), reverse=True):
        pnl = sum(t.get('pnl_usd', 0) for t in regime_trades)
        w = sum(1 for t in regime_trades if t.get('pnl_usd', 0) > 0)
        wr = w / len(regime_trades) * 100
        print(f"   {regime}: {len(regime_trades)} trades, {wr:.0f}% WR, ${pnl:.2f}")
    
    # Recent trades
    print(f"\n📜 LAST 10 TRADES:")
    recent = closed[-10:]
    print(f"{'Time':<20} {'Coin':<10} {'Dir':<6} {'Strategy':<10} {'Exit':<5} {'PnL':<10}")
    print("-" * 70)
    for t in recent:
        exit_time = t['exit_time'][:16] if t.get('exit_time') else 'N/A'
        pnl = t.get('pnl_usd', 0)
        emoji = "✅" if pnl > 0 else "❌"
        print(f"{exit_time:<20} {t['symbol']:<10} {t['direction']:<6} {t['strategy']:<10} "
              f"{t.get('exit_reason', 'N/A'):<5} {emoji} ${pnl:+.2f}")
    
    # Time analysis
    print(f"\n⏰ PERFORMANCE BY HOUR:")
    by_hour = defaultdict(list)
    for t in closed:
        if t.get('entry_time'):
            hour = t['entry_time'][11:13]
            by_hour[hour].append(t)
    
    best_hour = max(by_hour.items(), key=lambda x: sum(t.get('pnl_usd', 0) for t in x[1]), default=(None, []))
    worst_hour = min(by_hour.items(), key=lambda x: sum(t.get('pnl_usd', 0) for t in x[1]), default=(None, []))
    
    if best_hour[0]:
        print(f"   Best hour: {best_hour[0]}:00 - ${sum(t.get('pnl_usd', 0) for t in best_hour[1]):.2f}")
    if worst_hour[0]:
        print(f"   Worst hour: {worst_hour[0]}:00 - ${sum(t.get('pnl_usd', 0) for t in worst_hour[1]):.2f}")
    
    # Recommendations
    print(f"\n💡 RECOMMENDATIONS:")
    
    # Best performing coin
    best_coin = max(by_coin.items(), key=lambda x: sum(t.get('pnl_usd', 0) for t in x[1]))
    best_coin_pnl = sum(t.get('pnl_usd', 0) for t in best_coin[1])
    if best_coin_pnl > 0:
        print(f"   ✅ Keep trading {best_coin[0]} - best performer (${best_coin_pnl:.2f})")
    
    # Worst performing coin
    worst_coin = min(by_coin.items(), key=lambda x: sum(t.get('pnl_usd', 0) for t in x[1]))
    worst_coin_pnl = sum(t.get('pnl_usd', 0) for t in worst_coin[1])
    if worst_coin_pnl < 0:
        print(f"   ⚠️ Consider disabling {worst_coin[0]} - losing money (${worst_coin_pnl:.2f})")
    
    # Best strategy
    best_strat = max(by_strat.items(), key=lambda x: sum(t.get('pnl_usd', 0) for t in x[1]))
    best_strat_pnl = sum(t.get('pnl_usd', 0) for t in best_strat[1])
    if best_strat_pnl > 0:
        print(f"   ✅ Best strategy: {best_strat[0]} (${best_strat_pnl:.2f})")


def main():
    print("=" * 70)
    print("🔍 TRADE HISTORY CHECK")
    print("=" * 70)
    
    # Check for trade logs
    trades = load_trades()
    
    if trades:
        analyze_trades(trades)
    
    # Also check the text log file
    if os.path.exists('trades.log'):
        print(f"\n📄 Trade log file: trades.log")
        print(f"   Size: {os.path.getsize('trades.log')} bytes")
        
        # Show last few lines
        with open('trades.log', 'r') as f:
            lines = f.readlines()
            if lines:
                print(f"\n📝 Last 5 log entries:")
                for line in lines[-5:]:
                    print(f"   {line.strip()}")
    
    print("\n" + "=" * 70)


if __name__ == '__main__':
    main()
