#!/usr/bin/env python3
"""Quick Backtest for Current MultiFactorStrategy"""
import os
import sys
import pandas as pd
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from binance.client import Client
from strategies.strategy import MultiFactorStrategy

TEST_PAIRS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT']
INITIAL_CAPITAL = 23.0
LEVERAGE = 5
SIGNAL_THRESHOLD = 0.60

def fetch_data(client, symbol):
    print(f"  Fetching {symbol}...")
    try:
        klines = client.futures_klines(symbol=symbol, interval='15m', limit=1000)
        df = pd.DataFrame(klines, columns=['timestamp','open','high','low','close','volume','close_time','quote_volume','trades','taker_buy_base','taker_buy_quote','ignore'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        for col in ['open','high','low','close','volume']:
            df[col] = df[col].astype(float)
        return df
    except Exception as e:
        print(f"  Error: {e}")
        return None

def simulate(strategy, df, symbol):
    trades = []
    position = None
    for i in range(100, len(df) - 10):
        history = df.iloc[:i+1].copy()
        price = df.iloc[i]['close']
        try:
            signal = strategy.analyze(history, symbol)
        except:
            continue
        if position is None and signal.signal_type.name in ['LONG','SHORT'] and signal.strength >= SIGNAL_THRESHOLD:
            position = {'side': signal.signal_type.name, 'entry': price, 'idx': i, 'time': df.iloc[i]['timestamp'], 'str': signal.strength}
        elif position:
            if position['side'] == 'LONG':
                pnl = (price - position['entry']) / position['entry'] * 100
            else:
                pnl = (position['entry'] - price) / position['entry'] * 100
            exit_reason = None
            if pnl >= 2.0: exit_reason = 'TP'
            elif pnl <= -1.0: exit_reason = 'SL'
            elif i - position['idx'] > 40: exit_reason = 'TIMEOUT'
            if exit_reason:
                trades.append({'symbol': symbol, 'side': position['side'], 'pnl': pnl, 'reason': exit_reason, 'str': position['str']})
                position = None
    return trades

def run():
    print("\n" + "="*50)
    print("  BACKTEST - MultiFactorStrategy")
    print("="*50)
    client = Client(os.environ.get('BINANCE_API_KEY'), os.environ.get('BINANCE_API_SECRET'))
    strategy = MultiFactorStrategy()
    all_trades = []
    print("\nFetching data...")
    for symbol in TEST_PAIRS:
        df = fetch_data(client, symbol)
        if df is not None and len(df) > 200:
            trades = simulate(strategy, df, symbol)
            all_trades.extend(trades)
            print(f"  {symbol}: {len(trades)} trades")
    print("\n" + "="*50)
    print("  RESULTS")
    print("="*50)
    if not all_trades:
        print("\nNo trades - strategy waiting for strong signals")
        return
    wins = [t for t in all_trades if t['pnl'] > 0]
    losses = [t for t in all_trades if t['pnl'] <= 0]
    win_rate = len(wins)/len(all_trades)*100
    avg_win = sum(t['pnl'] for t in wins)/len(wins) if wins else 0
    avg_loss = sum(t['pnl'] for t in losses)/len(losses) if losses else 0
    total_pnl = sum(t['pnl'] for t in all_trades)
    print(f"\nTotal: {len(all_trades)} | Wins: {len(wins)} ({win_rate:.1f}%) | Losses: {len(losses)}")
    print(f"Avg Win: +{avg_win:.2f}% | Avg Loss: {avg_loss:.2f}%")
    print(f"Total PnL: {total_pnl:+.2f}%")
    print(f"\nEstimated $ PnL: ${total_pnl/100 * INITIAL_CAPITAL * LEVERAGE * 0.01:.2f}")
    print("\nLast 10 trades:")
    for t in all_trades[-10:]:
        e = "✅" if t['pnl'] > 0 else "❌"
        print(f"  {e} {t['symbol']} {t['side']} {t['pnl']:+.2f}% ({t['reason']})")

if __name__ == '__main__':
    run()
