#!/usr/bin/env python3
"""
REFINED BACKTEST - Testing Coin Selection Hypothesis
=====================================================
Tests: Only trade coins that showed positive results in initial backtest

Hypothesis: Coin selection matters more than strategy optimization
"""

import os
import sys
import time
from datetime import datetime, timedelta
from collections import defaultdict
from typing import Dict, List, Optional, Tuple
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from binance.client import Client
from dotenv import load_dotenv

load_dotenv()

# =============================================================================
# CONFIGURATION
# =============================================================================

# ONLY the coins that showed profit in initial backtest
WINNING_COINS = [
    'FETUSDT',      # +$20.21 (38.7% WR) - BEST
    'XRPUSDT',      # +$14.62 (41.1% WR) - SECOND BEST
    'NEARUSDT',     # +$3.52  (38.1% WR)
    'APTUSDT',      # +$3.13  (35.8% WR)
    'WIFUSDT',      # +$0.12  (35.8% WR)
    '1000BONKUSDT', # +$1.01  (34.4% WR)
]

# Test different configurations
CONFIGS = {
    'BASELINE': {
        'name': 'Baseline (Current Strategy)',
        'sl_pct': 1.5,
        'tp_pct': 3.0,
        'min_strength': 0.40,
        'leverage': 3,
        'cooldown': 120,
        'max_daily': 25,
    },
    'HIGHER_THRESHOLD': {
        'name': 'Higher Threshold (0.55)',
        'sl_pct': 1.5,
        'tp_pct': 3.0,
        'min_strength': 0.55,
        'leverage': 3,
        'cooldown': 120,
        'max_daily': 15,
    },
    'SCALP_ULTIMATE_LIKE': {
        'name': 'Scalp Ultimate Style (0.70)',
        'sl_pct': 1.05,
        'tp_pct': 0.9,
        'min_strength': 0.70,
        'leverage': 5,
        'cooldown': 60,
        'max_daily': 30,
    },
    'TIGHT_SL': {
        'name': 'Tight SL (1.0/3.0 = 3:1 R:R)',
        'sl_pct': 1.0,
        'tp_pct': 3.0,
        'min_strength': 0.50,
        'leverage': 3,
        'cooldown': 120,
        'max_daily': 20,
    },
    'PATIENT': {
        'name': 'Patient (Very Selective)',
        'sl_pct': 2.0,
        'tp_pct': 4.0,
        'min_strength': 0.60,
        'leverage': 2,
        'cooldown': 240,
        'max_daily': 10,
    },
}

# Fees and slippage
SLIPPAGE_PCT = 0.05
TAKER_FEE_PCT = 0.04


def download_data(client, coins, days=180):
    """Download historical data"""
    print("Downloading data...")
    data = {}
    end_date = datetime.now()
    start_date = end_date - timedelta(days=days)
    
    for symbol in coins:
        try:
            all_klines = []
            start_ts = int(start_date.timestamp() * 1000)
            end_ts = int(end_date.timestamp() * 1000)
            
            while start_ts < end_ts:
                klines = client.futures_klines(
                    symbol=symbol, interval='15m',
                    startTime=start_ts, endTime=end_ts, limit=1500
                )
                if not klines:
                    break
                all_klines.extend(klines)
                start_ts = klines[-1][0] + 1
                time.sleep(0.05)
            
            if all_klines:
                df = pd.DataFrame(all_klines, columns=[
                    'open_time', 'open', 'high', 'low', 'close', 'volume',
                    'close_time', 'quote_volume', 'trades', 'taker_buy_base',
                    'taker_buy_quote', 'ignore'
                ])
                df['open_time'] = pd.to_datetime(df['open_time'], unit='ms')
                for col in ['open', 'high', 'low', 'close', 'volume']:
                    df[col] = df[col].astype(float)
                df.set_index('open_time', inplace=True)
                df = add_indicators(df)
                data[symbol] = df
                print(f"  {symbol}: {len(df)} candles")
        except Exception as e:
            print(f"  {symbol}: Failed - {e}")
    
    return data


def add_indicators(df):
    """Add technical indicators"""
    df = df.copy()
    
    # EMAs
    df['ema_9'] = df['close'].ewm(span=9).mean()
    df['ema_21'] = df['close'].ewm(span=21).mean()
    df['ema_50'] = df['close'].ewm(span=50).mean()
    
    # RSI
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / loss
    df['rsi'] = 100 - (100 / (1 + rs))
    
    # MACD
    exp1 = df['close'].ewm(span=12).mean()
    exp2 = df['close'].ewm(span=26).mean()
    df['macd'] = exp1 - exp2
    df['macd_signal'] = df['macd'].ewm(span=9).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    
    # Bollinger
    df['bb_mid'] = df['close'].rolling(20).mean()
    bb_std = df['close'].rolling(20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * bb_std
    df['bb_lower'] = df['bb_mid'] - 2 * bb_std
    df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
    
    # Volume
    df['volume_ma'] = df['volume'].rolling(20).mean()
    df['volume_ratio'] = df['volume'] / df['volume_ma']
    
    # Trend
    df['trend'] = np.where(
        (df['ema_9'] > df['ema_21']) & (df['ema_21'] > df['ema_50']), 1,
        np.where((df['ema_9'] < df['ema_21']) & (df['ema_21'] < df['ema_50']), -1, 0)
    )
    
    # Candle type
    df['bullish'] = df['close'] > df['open']
    df['bearish'] = df['close'] < df['open']
    
    return df


def generate_signal(df, config):
    """Generate signal with configurable threshold"""
    if len(df) < 50:
        return None, 0
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    long_score = 0.0
    short_score = 0.0
    
    # Momentum
    if len(df) >= 4:
        price_1h_ago = df.iloc[-4]['close']
        pct_change = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        if pct_change > 2.0:
            long_score += 0.25
        elif pct_change < -2.0:
            short_score += 0.25
    
    # Trend
    if latest['trend'] == 1:
        long_score += 0.20
    elif latest['trend'] == -1:
        short_score += 0.20
    
    # RSI (using scalp_ultimate style: 40/60)
    if latest['rsi'] < 40 and latest['rsi'] > prev['rsi']:
        long_score += 0.20
    elif latest['rsi'] > 60 and latest['rsi'] < prev['rsi']:
        short_score += 0.20
    
    # MACD
    if latest['macd_hist'] > 0 and latest['macd_hist'] > prev['macd_hist']:
        long_score += 0.15
    elif latest['macd_hist'] < 0 and latest['macd_hist'] < prev['macd_hist']:
        short_score += 0.15
    
    # Bollinger
    if latest['bb_position'] < 0.2:
        long_score += 0.10
    elif latest['bb_position'] > 0.8:
        short_score += 0.10
    
    # Volume
    if latest['volume_ratio'] > 1.5:
        if long_score > short_score:
            long_score += 0.10
        else:
            short_score += 0.10
    
    # Candle confirmation
    if latest['bullish'] and long_score > short_score:
        long_score += 0.05
    elif latest['bearish'] and short_score > long_score:
        short_score += 0.05
    
    min_strength = config['min_strength']
    
    if long_score > short_score and long_score >= min_strength:
        return 'LONG', long_score
    elif short_score > long_score and short_score >= min_strength:
        return 'SHORT', short_score
    
    return None, max(long_score, short_score)


def run_backtest(data, config, starting_capital=200):
    """Run backtest with given config"""
    capital = starting_capital
    peak = starting_capital
    max_dd = 0
    
    trades = []
    open_positions = {}
    last_trade_time = {}
    daily_trades = defaultdict(int)
    
    all_times = set()
    for df in data.values():
        all_times.update(df.index.tolist())
    all_times = sorted(all_times)
    
    for current_time in all_times:
        date_str = current_time.strftime('%Y-%m-%d')
        
        # Check open positions
        for symbol in list(open_positions.keys()):
            if symbol not in data or current_time not in data[symbol].index:
                continue
            
            row = data[symbol].loc[current_time]
            trade = open_positions[symbol]
            
            exit_price = None
            exit_reason = ""
            
            if trade['side'] == 'LONG':
                if row['low'] <= trade['sl']:
                    exit_price = trade['sl'] * (1 - SLIPPAGE_PCT / 100)
                    exit_reason = "SL"
                elif row['high'] >= trade['tp']:
                    exit_price = trade['tp'] * (1 - SLIPPAGE_PCT / 100)
                    exit_reason = "TP"
            else:
                if row['high'] >= trade['sl']:
                    exit_price = trade['sl'] * (1 + SLIPPAGE_PCT / 100)
                    exit_reason = "SL"
                elif row['low'] <= trade['tp']:
                    exit_price = trade['tp'] * (1 + SLIPPAGE_PCT / 100)
                    exit_reason = "TP"
            
            if exit_price:
                if trade['side'] == 'LONG':
                    pnl = (exit_price - trade['entry']) * trade['qty']
                else:
                    pnl = (trade['entry'] - exit_price) * trade['qty']
                
                fees = (trade['entry'] + exit_price) * trade['qty'] * (TAKER_FEE_PCT / 100)
                pnl -= fees
                
                capital += pnl
                trades.append({
                    'symbol': symbol,
                    'side': trade['side'],
                    'pnl': pnl,
                    'exit_reason': exit_reason,
                    'duration': (current_time - trade['entry_time']).total_seconds() / 3600
                })
                del open_positions[symbol]
        
        # Update drawdown
        if capital > peak:
            peak = capital
        dd = (peak - capital) / peak * 100
        max_dd = max(max_dd, dd)
        
        # New signals
        if len(open_positions) >= 3:
            continue
        if daily_trades[date_str] >= config['max_daily']:
            continue
        
        for symbol, df in data.items():
            if current_time not in df.index:
                continue
            if symbol in open_positions:
                continue
            
            # Cooldown
            if symbol in last_trade_time:
                mins = (current_time - last_trade_time[symbol]).total_seconds() / 60
                if mins < config['cooldown']:
                    continue
            
            df_slice = df.loc[:current_time].tail(100)
            if len(df_slice) < 50:
                continue
            
            signal, strength = generate_signal(df_slice, config)
            
            if signal:
                entry = df.loc[current_time, 'close']
                entry *= (1 + SLIPPAGE_PCT / 100) if signal == 'LONG' else (1 - SLIPPAGE_PCT / 100)
                
                risk_amt = capital * 0.005  # 0.5% risk
                sl_dist = entry * (config['sl_pct'] / 100)
                qty = risk_amt / sl_dist * config['leverage']
                
                if signal == 'LONG':
                    sl = entry * (1 - config['sl_pct'] / 100)
                    tp = entry * (1 + config['tp_pct'] / 100)
                else:
                    sl = entry * (1 + config['sl_pct'] / 100)
                    tp = entry * (1 - config['tp_pct'] / 100)
                
                open_positions[symbol] = {
                    'side': signal,
                    'entry': entry,
                    'sl': sl,
                    'tp': tp,
                    'qty': qty,
                    'entry_time': current_time,
                }
                last_trade_time[symbol] = current_time
                daily_trades[date_str] += 1
    
    # Close remaining
    for symbol, trade in open_positions.items():
        if symbol in data:
            exit_price = data[symbol].iloc[-1]['close']
            if trade['side'] == 'LONG':
                pnl = (exit_price - trade['entry']) * trade['qty']
            else:
                pnl = (trade['entry'] - exit_price) * trade['qty']
            fees = (trade['entry'] + exit_price) * trade['qty'] * (TAKER_FEE_PCT / 100)
            pnl -= fees
            capital += pnl
            trades.append({'symbol': symbol, 'side': trade['side'], 'pnl': pnl, 'exit_reason': 'CLOSE', 'duration': 0})
    
    # Stats
    if not trades:
        return {'trades': 0, 'wr': 0, 'pnl_pct': 0, 'max_dd': 0, 'pf': 0}
    
    wins = [t for t in trades if t['pnl'] > 0]
    losses = [t for t in trades if t['pnl'] <= 0]
    wr = len(wins) / len(trades) * 100
    
    gross_profit = sum(t['pnl'] for t in wins)
    gross_loss = abs(sum(t['pnl'] for t in losses))
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    pnl_pct = (capital - starting_capital) / starting_capital * 100
    
    # Per coin stats
    coin_stats = defaultdict(lambda: {'trades': 0, 'pnl': 0, 'wins': 0})
    for t in trades:
        coin_stats[t['symbol']]['trades'] += 1
        coin_stats[t['symbol']]['pnl'] += t['pnl']
        if t['pnl'] > 0:
            coin_stats[t['symbol']]['wins'] += 1
    
    return {
        'trades': len(trades),
        'wr': wr,
        'pnl_pct': pnl_pct,
        'max_dd': max_dd,
        'pf': pf,
        'coin_stats': dict(coin_stats),
        'sl_hits': len([t for t in trades if t['exit_reason'] == 'SL']),
        'tp_hits': len([t for t in trades if t['exit_reason'] == 'TP']),
    }


def main():
    print("=" * 80)
    print("REFINED BACKTEST - Winning Coins Only")
    print("=" * 80)
    print(f"Testing on: {', '.join(WINNING_COINS)}")
    print()
    
    api_key = os.getenv('BINANCE_API_KEY', '')
    api_secret = os.getenv('BINANCE_API_SECRET', '')
    client = Client(api_key, api_secret)
    
    # Download data
    data = download_data(client, WINNING_COINS, days=180)
    
    if not data:
        print("No data downloaded!")
        return
    
    # Run backtests
    print("\n" + "=" * 80)
    print("RUNNING BACKTESTS")
    print("=" * 80)
    
    results = {}
    for key, config in CONFIGS.items():
        print(f"\n  Testing: {config['name']}...")
        result = run_backtest(data, config)
        results[key] = result
        print(f"    Trades: {result['trades']}, WR: {result['wr']:.1f}%, PnL: {result['pnl_pct']:+.1f}%")
    
    # Summary
    print("\n" + "=" * 100)
    print("RESULTS - WINNING COINS ONLY (6 coins, 180 days)")
    print("=" * 100)
    print(f"{'Config':<35} {'Trades':>8} {'WR%':>8} {'PnL%':>10} {'MaxDD%':>10} {'PF':>8} {'SL/TP':>10}")
    print("-" * 100)
    
    for key, result in sorted(results.items(), key=lambda x: x[1]['pnl_pct'], reverse=True):
        config = CONFIGS[key]
        sl_tp = f"{result['sl_hits']}/{result['tp_hits']}"
        print(f"{config['name']:<35} {result['trades']:>8} {result['wr']:>7.1f}% "
              f"{result['pnl_pct']:>+9.1f}% {result['max_dd']:>9.1f}% "
              f"{result['pf']:>7.2f} {sl_tp:>10}")
    
    # Best result details
    best_key = max(results, key=lambda k: results[k]['pnl_pct'])
    best = results[best_key]
    
    print("\n" + "=" * 80)
    print(f"BEST CONFIG: {CONFIGS[best_key]['name']}")
    print("=" * 80)
    print(f"  PnL: {best['pnl_pct']:+.1f}%")
    print(f"  Win Rate: {best['wr']:.1f}%")
    print(f"  Max Drawdown: {best['max_dd']:.1f}%")
    
    if 'coin_stats' in best:
        print("\n  Per-Coin Performance:")
        for coin, stats in sorted(best['coin_stats'].items(), key=lambda x: x[1]['pnl'], reverse=True):
            wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
            print(f"    {coin:<15}: {stats['trades']:>4} trades, {wr:>5.1f}% WR, ${stats['pnl']:>+8.2f}")


if __name__ == '__main__':
    main()
