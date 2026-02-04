#!/usr/bin/env python3
"""
Daily Trading Performance Tracker
Track scalp + swing trades in real-time
"""
import json
import os
from datetime import datetime
from pathlib import Path

def get_today_trades():
    """Get trades for today"""
    os.makedirs('data', exist_ok=True)
    journal_file = 'data/daily_trading_journal.json'
    
    if os.path.exists(journal_file):
        with open(journal_file, 'r') as f:
            journal = json.load(f)
    else:
        journal = {
            'date': datetime.now().strftime('%Y-%m-%d'),
            'trades': [],
            'summary': {}
        }
    
    return journal

def add_trade(trade_type, symbol, entry, exit_price, outcome, profit):
    """Add a trade to today's journal"""
    journal = get_today_trades()
    
    trade = {
        'timestamp': datetime.now().isoformat(),
        'type': trade_type,
        'symbol': symbol,
        'entry': entry,
        'exit': exit_price,
        'outcome': outcome,
        'profit': profit,
        'duration_minutes': None
    }
    
    journal['trades'].append(trade)
    
    os.makedirs('data', exist_ok=True)
    with open('data/daily_trading_journal.json', 'w') as f:
        json.dump(journal, f, indent=2)
    
    return trade

def get_daily_summary():
    """Get today's summary"""
    journal = get_today_trades()
    trades = journal.get('trades', [])
    
    if not trades:
        return None
    
    scalp_trades = [t for t in trades if t['type'] == 'SCALP']
    swing_trades = [t for t in trades if t['type'] == 'SWING']
    
    scalp_wins = sum(1 for t in scalp_trades if t['outcome'] == 'WIN')
    swing_wins = sum(1 for t in swing_trades if t['outcome'] == 'WIN')
    
    scalp_profit = sum(t['profit'] for t in scalp_trades)
    swing_profit = sum(t['profit'] for t in swing_trades)
    total_profit = scalp_profit + swing_profit
    
    summary = {
        'date': journal['date'],
        'total_trades': len(trades),
        'scalp_trades': len(scalp_trades),
        'scalp_wins': scalp_wins,
        'scalp_win_rate': (scalp_wins / len(scalp_trades) * 100) if scalp_trades else 0,
        'scalp_profit': scalp_profit,
        'swing_trades': len(swing_trades),
        'swing_wins': swing_wins,
        'swing_win_rate': (swing_wins / len(swing_trades) * 100) if swing_trades else 0,
        'swing_profit': swing_profit,
        'total_profit': total_profit,
        'best_trade': max(trades, key=lambda x: x['profit']) if trades else None,
        'worst_trade': min(trades, key=lambda x: x['profit']) if trades else None
    }
    
    return summary

def print_daily_report():
    """Print today's trading report"""
    journal = get_today_trades()
    summary = get_daily_summary()
    
    if not summary:
        print("No trades today yet")
        return
    
    print("\n" + "=" * 80)
    print(f"📊 DAILY TRADING REPORT - {summary['date']}")
    print("=" * 80 + "\n")
    
    print(f"Total Trades:      {summary['total_trades']}\n")
    
    print(f"⚡ SCALPING ({summary['scalp_trades']} trades):")
    print(f"   Wins:           {summary['scalp_wins']}")
    print(f"   Win Rate:       {summary['scalp_win_rate']:.0f}%")
    print(f"   Total P/L:      ${summary['scalp_profit']:+.4f}\n")
    
    print(f"📈 SWING TRADING ({summary['swing_trades']} trades):")
    print(f"   Wins:           {summary['swing_wins']}")
    print(f"   Win Rate:       {summary['swing_win_rate']:.0f}%")
    print(f"   Total P/L:      ${summary['swing_profit']:+.4f}\n")
    
    print(f"💰 TOTAL P/L:       ${summary['total_profit']:+.4f}")
    
    if summary['best_trade']:
        print(f"\n✅ Best Trade:      {summary['best_trade']['symbol']} {summary['best_trade']['type']} +${summary['best_trade']['profit']:.4f}")
    
    if summary['worst_trade']:
        print(f"❌ Worst Trade:     {summary['worst_trade']['symbol']} {summary['worst_trade']['type']} -${abs(summary['worst_trade']['profit']):.4f}")
    
    print("\n" + "=" * 80 + "\n")

if __name__ == "__main__":
    print("\nDaily Trading Tracker")
    print("=" * 80)
    print("\nUsage:\n")
    print("1. To add a SCALP WIN:")
    print("   python3 -c \"from track_daily_trading import add_trade; add_trade('SCALP', 'DOGEUSDT', 0.102, 0.1027, 'WIN', 0.0438)\"")
    print("\n2. To add a SWING LOSS:")
    print("   python3 -c \"from track_daily_trading import add_trade; add_trade('SWING', 'SOLUSDT', 91, 86.5, 'LOSS', -0.5476)\"")
    print("\n3. To view daily summary:")
    print("   python3 -c \"from track_daily_trading import print_daily_report; print_daily_report()\"")
    print()
