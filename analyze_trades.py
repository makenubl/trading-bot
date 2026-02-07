"""
Trade Analysis Script - Evaluate each closed trade against actual Binance data
"""
import json
from datetime import datetime, timedelta
from binance.client import Client
import pandas as pd
from config import settings

# Initialize Binance client
client = Client(settings.BINANCE_API_KEY, settings.BINANCE_API_SECRET)

# Load trade history
with open('data/risk_state.json', 'r') as f:
    data = json.load(f)

trades = data['trade_history']

print("=" * 100)
print("TRADE-BY-TRADE ANALYSIS - What happened vs What should have happened")
print("=" * 100)

SL_PCT = 0.8
TP_PCT = 1.6
LEVERAGE = 5

total_pnl = 0
wins = 0
losses = 0
missed_tp_count = 0
sl_failure_count = 0
good_exits = 0

for i, trade in enumerate(trades):
    symbol = trade['symbol']
    side = trade['side']
    entry = trade['entry_price']
    exit_price = trade['exit_price']
    pnl = trade['pnl']
    pnl_pct = trade['pnl_pct']
    opened_at = datetime.fromisoformat(trade['opened_at'])
    closed_at = datetime.fromisoformat(trade['closed_at'])
    duration = closed_at - opened_at
    
    if side == 'LONG':
        expected_sl = entry * (1 - SL_PCT/100)
        expected_tp = entry * (1 + TP_PCT/100)
    else:
        expected_sl = entry * (1 + SL_PCT/100)
        expected_tp = entry * (1 - TP_PCT/100)
    
    start_ts = int((opened_at - timedelta(minutes=15)).timestamp() * 1000)
    end_ts = int((closed_at + timedelta(hours=2)).timestamp() * 1000)
    
    try:
        klines = client.futures_klines(symbol=symbol, interval='1m', startTime=start_ts, endTime=end_ts, limit=500)
        df = pd.DataFrame(klines, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'quote_volume', 'trades', 'taker_buy_base', 'taker_buy_quote', 'ignore'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        df['high'] = df['high'].astype(float)
        df['low'] = df['low'].astype(float)
        df['close'] = df['close'].astype(float)
        
        trade_mask = (df['timestamp'] >= opened_at) & (df['timestamp'] <= closed_at)
        during_trade = df[trade_mask]
        
        high_during = during_trade['high'].max() if len(during_trade) > 0 else max(entry, exit_price)
        low_during = during_trade['low'].min() if len(during_trade) > 0 else min(entry, exit_price)
        
        after_mask = df['timestamp'] > closed_at
        after_trade = df[after_mask]
        high_after = after_trade['high'].max() if len(after_trade) > 0 else exit_price
        low_after = after_trade['low'].min() if len(after_trade) > 0 else exit_price
        
    except Exception as e:
        print(f"Error fetching {symbol}: {e}")
        continue
    
    print(f"\n{'='*80}")
    print(f"TRADE #{i+1}: {symbol} {side}")
    print(f"Entry: ${entry:.6f} | Exit: ${exit_price:.6f} | Duration: {duration}")
    print(f"Expected SL: ${expected_sl:.6f} | Expected TP: ${expected_tp:.6f}")
    print(f"PnL: ${pnl:.4f} ({pnl_pct:.2f}%)")
    
    if side == 'SHORT':
        move_against = ((high_during - entry) / entry) * 100
        move_favor = ((entry - low_during) / entry) * 100
        would_hit_sl = high_during >= expected_sl
        would_hit_tp = low_during <= expected_tp
    else:
        move_against = ((entry - low_during) / entry) * 100
        move_favor = ((high_during - entry) / entry) * 100
        would_hit_sl = low_during <= expected_sl
        would_hit_tp = high_during >= expected_tp
    
    print(f"During: High=${high_during:.6f} Low=${low_during:.6f}")
    print(f"Max adverse: {move_against:.2f}% | Max favorable: {move_favor:.2f}%")
    print(f"Would hit SL? {would_hit_sl} | Would hit TP? {would_hit_tp}")
    
    if pnl > 0:
        wins += 1
        result = "WIN"
    else:
        losses += 1
        result = "LOSS"
    
    if side == 'SHORT':
        if low_after < exit_price:
            missed_pct = ((exit_price - low_after) / exit_price) * 100
            print(f"AFTER: Price dropped {missed_pct:.2f}% more - MISSED PROFIT!")
            if missed_pct > 0.5: missed_tp_count += 1
        else:
            good_exits += 1
            print(f"AFTER: Price bounced - GOOD EXIT")
    else:
        if high_after > exit_price:
            missed_pct = ((high_after - exit_price) / exit_price) * 100
            print(f"AFTER: Price rose {missed_pct:.2f}% more - MISSED PROFIT!")
            if missed_pct > 0.5: missed_tp_count += 1
        else:
            good_exits += 1
            print(f"AFTER: Price dropped - GOOD EXIT")
    
    if pnl < 0 and abs(pnl_pct) > 5:
        print(f"!! SL FAILURE: Lost {abs(pnl_pct):.1f}% instead of max 4%")
        sl_failure_count += 1
    
    print(f"VERDICT: {result}")
    total_pnl += pnl

avg_win = sum(t['pnl'] for t in trades if t['pnl'] > 0) / wins if wins > 0 else 0
avg_loss = sum(t['pnl'] for t in trades if t['pnl'] < 0) / losses if losses > 0 else 0

print("\n" + "=" * 100)
print("SUMMARY")
print(f"Trades: {len(trades)} | Wins: {wins} | Losses: {losses} | Win Rate: {wins/len(trades)*100:.1f}%")
print(f"Total PnL: ${total_pnl:.2f}")
print(f"Missed TPs: {missed_tp_count} | SL Failures: {sl_failure_count} | Good Exits: {good_exits}")
print(f"Avg Win: ${avg_win:.4f} | Avg Loss: ${avg_loss:.4f}")
if avg_loss != 0:
    print(f"R:R Ratio: {abs(avg_win/avg_loss):.2f}:1")
