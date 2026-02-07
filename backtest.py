#!/usr/bin/env python3
"""
Backtest Strategy with Historical Data
Tests the current strategy with fixes against last 7 days
"""
import sys
sys.path.insert(0, '/Users/ubl/trading-bot')

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from binance.client import Client
from config import settings
from indicators import TechnicalIndicators

# Settings
SYMBOLS = ['SOLUSDT', 'SUIUSDT', 'ARBUSDT', 'AVAXUSDT', 'NEARUSDT', 'LINKUSDT', 'XRPUSDT', 'BNBUSDT']
DAYS_BACK = 7
SL_PCT = 0.8 / 100  # 0.8%
TP_PCT = 1.6 / 100  # 1.6%
CAPITAL = 47.0
LEVERAGE = 5
POSITION_SIZE_PCT = 0.10  # 10% per trade

def fetch_historical(symbol, days=7):
    """Fetch historical 15m candles"""
    client = Client(settings.BINANCE_API_KEY, settings.BINANCE_API_SECRET)
    klines = client.futures_klines(
        symbol=symbol,
        interval='15m',
        limit=days * 24 * 4  # 4 candles per hour
    )
    df = pd.DataFrame(klines, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume',
                                        'close_time', 'quote_volume', 'trades', 'taker_buy_base',
                                        'taker_buy_quote', 'ignore'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df.set_index('timestamp', inplace=True)
    for col in ['open', 'high', 'low', 'close', 'volume']:
        df[col] = df[col].astype(float)
    return df

def generate_signal(df, idx):
    """Generate signal at specific index using current strategy logic"""
    if idx < 50:
        return None
    
    window = df.iloc[:idx+1].copy()
    window = TechnicalIndicators.add_all_indicators(window)
    
    latest = window.iloc[-1]
    prev = window.iloc[-2]
    
    long_score = 0.0
    short_score = 0.0
    
    # Price momentum (1h)
    if idx >= 4:
        price_1h_ago = window.iloc[-4]['close']
        price_change_1h = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        if abs(price_change_1h) > 3.0:
            if price_change_1h > 0: long_score += 0.35
            else: short_score += 0.35
        elif abs(price_change_1h) > 1.5:
            if price_change_1h > 0: long_score += 0.20
            else: short_score += 0.20
    
    # Trend
    trend = latest['trend']
    if trend == 1: long_score += 0.25
    elif trend == -1: short_score += 0.25
    
    # RSI
    rsi = latest['rsi']
    if rsi < 30: long_score += 0.15
    elif rsi > 70: short_score += 0.15
    
    # MACD
    if latest['macd_hist'] > 0 and latest['macd_hist'] > prev['macd_hist']:
        long_score += 0.10
    elif latest['macd_hist'] < 0 and latest['macd_hist'] < prev['macd_hist']:
        short_score += 0.10
    
    # BB
    if latest['bb_position'] < 0.1: long_score += 0.15
    elif latest['bb_position'] > 0.9: short_score += 0.15
    
    # ADX penalty
    if latest['adx'] < 20:
        long_score *= 0.7
        short_score *= 0.7
    
    # SAFETY FILTER (the fix we applied)
    if rsi < 35:
        short_score = 0  # Block SHORT when oversold
    elif rsi > 65:
        long_score = 0  # Block LONG when overbought
    
    min_strength = 0.50
    
    if long_score > short_score and long_score >= min_strength:
        return ('LONG', long_score, latest['close'])
    elif short_score > long_score and short_score >= min_strength:
        return ('SHORT', short_score, latest['close'])
    return None

def simulate_trade(df, entry_idx, side, entry_price):
    """Simulate trade outcome with SL/TP"""
    sl_price = entry_price * (1 - SL_PCT) if side == 'LONG' else entry_price * (1 + SL_PCT)
    tp_price = entry_price * (1 + TP_PCT) if side == 'LONG' else entry_price * (1 - TP_PCT)
    
    for i in range(entry_idx + 1, min(entry_idx + 48, len(df))):  # Max 12 hours
        high = df.iloc[i]['high']
        low = df.iloc[i]['low']
        
        if side == 'LONG':
            if low <= sl_price:
                return -SL_PCT * 100, 'SL'
            if high >= tp_price:
                return TP_PCT * 100, 'TP'
        else:  # SHORT
            if high >= sl_price:
                return -SL_PCT * 100, 'SL'
            if low <= tp_price:
                return TP_PCT * 100, 'TP'
    
    # Timeout - close at current price
    exit_price = df.iloc[min(entry_idx + 48, len(df) - 1)]['close']
    if side == 'LONG':
        pnl = ((exit_price - entry_price) / entry_price) * 100
    else:
        pnl = ((entry_price - exit_price) / entry_price) * 100
    return pnl, 'TIMEOUT'

def run_backtest():
    print("=" * 60)
    print(f"BACKTEST - Last {DAYS_BACK} Days")
    print(f"Strategy: Fixed SL/TP ({SL_PCT*100:.1f}%/{TP_PCT*100:.1f}%), RSI Safety Filter")
    print("=" * 60)
    
    all_trades = []
    
    for symbol in SYMBOLS:
        print(f"\nFetching {symbol}...")
        try:
            df = fetch_historical(symbol, DAYS_BACK)
        except Exception as e:
            print(f"  Error: {e}")
            continue
        
        trades = []
        last_trade_idx = 0
        
        for i in range(50, len(df) - 48, 4):  # Every hour, leave room for trade
            if i < last_trade_idx + 4:  # Min 1 hour between trades
                continue
                
            signal = generate_signal(df, i)
            if signal:
                side, strength, entry = signal
                pnl, exit_type = simulate_trade(df, i, side, entry)
                trades.append({
                    'symbol': symbol,
                    'side': side,
                    'entry': entry,
                    'pnl_pct': pnl,
                    'exit_type': exit_type,
                    'time': df.index[i]
                })
                last_trade_idx = i
        
        if trades:
            wins = sum(1 for t in trades if t['pnl_pct'] > 0)
            total_pnl = sum(t['pnl_pct'] for t in trades)
            print(f"  {symbol}: {len(trades)} trades, {wins}/{len(trades)} wins ({100*wins/len(trades):.0f}%), PnL: {total_pnl:.2f}%")
            all_trades.extend(trades)
    
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    
    if not all_trades:
        print("No trades generated")
        return
    
    total_trades = len(all_trades)
    wins = sum(1 for t in all_trades if t['pnl_pct'] > 0)
    losses = total_trades - wins
    
    total_pnl_pct = sum(t['pnl_pct'] for t in all_trades)
    avg_win = np.mean([t['pnl_pct'] for t in all_trades if t['pnl_pct'] > 0]) if wins else 0
    avg_loss = np.mean([t['pnl_pct'] for t in all_trades if t['pnl_pct'] <= 0]) if losses else 0
    
    tp_exits = sum(1 for t in all_trades if t['exit_type'] == 'TP')
    sl_exits = sum(1 for t in all_trades if t['exit_type'] == 'SL')
    timeout_exits = sum(1 for t in all_trades if t['exit_type'] == 'TIMEOUT')
    
    # Calculate actual $ return
    position_value = CAPITAL * POSITION_SIZE_PCT * LEVERAGE
    total_dollar_pnl = sum((t['pnl_pct'] / 100) * position_value for t in all_trades)
    daily_pnl = total_dollar_pnl / DAYS_BACK
    daily_roi = (daily_pnl / CAPITAL) * 100
    
    print(f"Total Trades: {total_trades}")
    print(f"Win Rate: {wins}/{total_trades} = {100*wins/total_trades:.1f}%")
    print(f"Avg Win: +{avg_win:.2f}%")
    print(f"Avg Loss: {avg_loss:.2f}%")
    print(f"R:R Ratio: {abs(avg_win/avg_loss) if avg_loss else 0:.2f}:1")
    print(f"")
    print(f"Exit Types: TP={tp_exits}, SL={sl_exits}, Timeout={timeout_exits}")
    print(f"")
    print(f"Total PnL: {total_pnl_pct:.2f}% ({DAYS_BACK} days)")
    print(f"Est. $ PnL: ${total_dollar_pnl:.2f}")
    print(f"Daily Avg: ${daily_pnl:.2f}/day = {daily_roi:.1f}%/day")
    print(f"")
    print(f"Projected Monthly: {daily_roi * 30:.0f}%")

if __name__ == '__main__':
    run_backtest()
