#!/usr/bin/env python3
"""
Full Strategy Backtest - Uses actual strategy logic with all indicators
"""
import sys
sys.path.insert(0, '/Users/ubl/trading-bot')

import pandas as pd
import numpy as np
from binance.client import Client
from config import settings
from indicators import TechnicalIndicators
from strategies.strategy import MultiFactorStrategy, SignalType

# Config
SYMBOLS = ['1000BONKUSDT', '1000PEPEUSDT', 'WIFUSDT', 'SUIUSDT', 'SOLUSDT', 
           'ARBUSDT', 'SEIUSDT', 'AVAXUSDT', 'NEARUSDT', 'HYPEUSDT', 
           'ENAUSDT', 'ZECUSDT', 'XRPUSDT', 'LINKUSDT']
DAYS_BACK = 7
SL_PCT = 0.8 / 100
TP_PCT = 1.6 / 100
CAPITAL = 47.0
LEVERAGE = 5

client = Client(settings.BINANCE_API_KEY, settings.BINANCE_API_SECRET)
strategy = MultiFactorStrategy()

def fetch_data(symbol, days=7):
    klines = client.futures_klines(symbol=symbol, interval='15m', limit=days*24*4)
    df = pd.DataFrame(klines, columns=['timestamp','open','high','low','close','volume',
                                        'close_time','quote_volume','trades','taker_buy_base',
                                        'taker_buy_quote','ignore'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df.set_index('timestamp', inplace=True)
    for col in ['open','high','low','close','volume']:
        df[col] = df[col].astype(float)
    return df

def simulate_trade(df, entry_idx, side, entry_price):
    sl = entry_price * (1 - SL_PCT) if side == 'LONG' else entry_price * (1 + SL_PCT)
    tp = entry_price * (1 + TP_PCT) if side == 'LONG' else entry_price * (1 - TP_PCT)
    
    for i in range(entry_idx + 1, min(entry_idx + 48, len(df))):
        high, low = df.iloc[i]['high'], df.iloc[i]['low']
        if side == 'LONG':
            if low <= sl: return -SL_PCT * LEVERAGE * 100, 'SL'
            if high >= tp: return TP_PCT * LEVERAGE * 100, 'TP'
        else:
            if high >= sl: return -SL_PCT * LEVERAGE * 100, 'SL'
            if low <= tp: return TP_PCT * LEVERAGE * 100, 'TP'
    
    exit_price = df.iloc[min(entry_idx + 48, len(df) - 1)]['close']
    pnl = ((exit_price - entry_price) / entry_price) if side == 'LONG' else ((entry_price - exit_price) / entry_price)
    return pnl * LEVERAGE * 100, 'TIMEOUT'

def run():
    print("=" * 60)
    print(f"FULL STRATEGY BACKTEST - {DAYS_BACK} Days")
    print(f"SL: {SL_PCT*100:.1f}% | TP: {TP_PCT*100:.1f}% | Leverage: {LEVERAGE}x")
    print("=" * 60)
    
    all_trades = []
    
    for symbol in SYMBOLS:
        print(f"\n{symbol}...", end=" ")
        try:
            df = fetch_data(symbol, DAYS_BACK)
            df = TechnicalIndicators.add_all_indicators(df)
        except Exception as e:
            print(f"Error: {e}")
            continue
        
        trades = []
        last_idx = 0
        
        for i in range(60, len(df) - 48, 4):
            if i < last_idx + 8: continue
            
            window = df.iloc[:i+1].copy()
            latest = window.iloc[-1]
            
            # Use actual strategy scoring
            signal = strategy.analyze(window, symbol)
            if signal and signal.signal_type != SignalType.NEUTRAL:
                side = 'LONG' if signal.signal_type == SignalType.LONG else 'SHORT'
                pnl, exit_type = simulate_trade(df, i, side, latest['close'])
                trades.append({'symbol': symbol, 'side': side, 'pnl': pnl, 'exit': exit_type,
                              'strength': signal.strength, 'time': df.index[i]})
                last_idx = i
        
        if trades:
            wins = len([t for t in trades if t['pnl'] > 0])
            pnl = sum(t['pnl'] for t in trades)
            print(f"{len(trades)} trades, {wins} wins ({100*wins/len(trades):.0f}%), PnL: {pnl:.1f}%")
            all_trades.extend(trades)
        else:
            print("0 trades")
    
    if not all_trades:
        print("\nNo trades generated")
        return
    
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    
    wins = [t for t in all_trades if t['pnl'] > 0]
    losses = [t for t in all_trades if t['pnl'] <= 0]
    
    total_pnl = sum(t['pnl'] for t in all_trades)
    avg_win = np.mean([t['pnl'] for t in wins]) if wins else 0
    avg_loss = np.mean([t['pnl'] for t in losses]) if losses else 0
    
    longs = [t for t in all_trades if t['side'] == 'LONG']
    shorts = [t for t in all_trades if t['side'] == 'SHORT']
    
    tp_count = len([t for t in all_trades if t['exit'] == 'TP'])
    sl_count = len([t for t in all_trades if t['exit'] == 'SL'])
    
    print(f"Total Trades: {len(all_trades)}")
    print(f"Win Rate: {len(wins)}/{len(all_trades)} = {100*len(wins)/len(all_trades):.1f}%")
    print(f"")
    print(f"Avg Win: +{avg_win:.1f}%")
    print(f"Avg Loss: {avg_loss:.1f}%")
    print(f"R:R Ratio: {abs(avg_win/avg_loss) if avg_loss else 0:.2f}:1")
    print(f"")
    print(f"LONGs: {len(longs)} ({len([t for t in longs if t['pnl']>0])} wins)")
    print(f"SHORTs: {len(shorts)} ({len([t for t in shorts if t['pnl']>0])} wins)")
    print(f"")
    print(f"Exits: TP={tp_count}, SL={sl_count}")
    print(f"")
    print(f"Total PnL: {total_pnl:.1f}% over {DAYS_BACK} days")
    print(f"Daily: {total_pnl/DAYS_BACK:.1f}%/day")
    print(f"Monthly projection: {total_pnl/DAYS_BACK*30:.0f}%")

if __name__ == '__main__':
    import logging
    logging.disable(logging.INFO)  # Suppress strategy debug logs
    run()
