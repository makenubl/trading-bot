#!/usr/bin/env python3
"""
BREAKOUT STRATEGY BACKTEST
==========================
Tests the new momentum-based strategy on 180 days of data.

Key difference from old strategy:
- OLD: Try to predict reversals (RSI oversold = buy)
- NEW: Follow momentum (breakout = buy)
"""

import os
import sys
import time
from datetime import datetime, timedelta
from collections import defaultdict
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from binance.client import Client
from dotenv import load_dotenv

load_dotenv()

# =============================================================================
# CONFIGURATION
# =============================================================================

COINS = [
    'BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'DOGEUSDT',
    'ADAUSDT', 'AVAXUSDT', 'LINKUSDT', 'NEARUSDT', 'APTUSDT',
]

# Fees
SLIPPAGE_PCT = 0.05
TAKER_FEE_PCT = 0.04


def download_data(client, coins, days=180, timeframe='1h'):
    """Download historical data"""
    print(f"Downloading {timeframe} data for {len(coins)} coins...")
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
                    symbol=symbol, interval=timeframe,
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


def add_indicators(df, lookback=20, atr_period=14, adx_period=14):
    """Add breakout strategy indicators"""
    df = df.copy()
    
    # Breakout levels
    df['high_20'] = df['high'].rolling(lookback).max().shift(1)
    df['low_20'] = df['low'].rolling(lookback).min().shift(1)
    
    # ATR
    high = df['high']
    low = df['low']
    close = df['close'].shift(1)
    tr1 = high - low
    tr2 = abs(high - close)
    tr3 = abs(low - close)
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    df['atr'] = tr.rolling(atr_period).mean()
    
    # ADX
    plus_dm = high.diff()
    minus_dm = -low.diff()
    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0)
    
    atr_smooth = df['atr']
    plus_di = 100 * (plus_dm.rolling(adx_period).mean() / atr_smooth)
    minus_di = 100 * (minus_dm.rolling(adx_period).mean() / atr_smooth)
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 0.0001)
    df['adx'] = dx.rolling(adx_period).mean()
    
    # Volume
    df['volume_ma'] = df['volume'].rolling(20).mean()
    df['volume_spike'] = df['volume'] > df['volume_ma'] * 1.5
    
    # Momentum
    df['momentum'] = df['close'].pct_change(5) * 100
    
    return df


def generate_breakout_signal(df, idx, adx_threshold=20, atr_sl_mult=1.5, atr_tp_mult=3.0):
    """Generate breakout signal at given index"""
    if idx < 21:
        return None, None, None, None
    
    row = df.iloc[idx]
    prev = df.iloc[idx - 1]
    
    if pd.isna(row['atr']) or row['atr'] == 0 or pd.isna(row['adx']):
        return None, None, None, None
    
    # Check for breakout
    is_long_breakout = row['close'] > row['high_20'] and prev['close'] <= prev['high_20']
    is_short_breakout = row['close'] < row['low_20'] and prev['close'] >= prev['low_20']
    
    # ADX filter
    is_trending = row['adx'] > adx_threshold
    
    if not is_trending:
        return None, None, None, None
    
    entry = row['close']
    atr = row['atr']
    
    if is_long_breakout:
        sl = entry - (atr * atr_sl_mult)
        tp = entry + (atr * atr_tp_mult)
        return 'LONG', entry, sl, tp
    elif is_short_breakout:
        sl = entry + (atr * atr_sl_mult)
        tp = entry - (atr * atr_tp_mult)
        return 'SHORT', entry, sl, tp
    
    return None, None, None, None


def run_backtest(data, config, starting_capital=200):
    """Run backtest with given config"""
    capital = starting_capital
    peak = starting_capital
    max_dd = 0
    
    trades = []
    open_positions = {}
    last_trade_time = {}
    
    adx_threshold = config.get('adx_threshold', 20)
    atr_sl_mult = config.get('atr_sl_mult', 1.5)
    atr_tp_mult = config.get('atr_tp_mult', 3.0)
    cooldown = config.get('cooldown', 60)  # minutes
    risk_pct = config.get('risk_pct', 0.5)  # % of capital per trade
    leverage = config.get('leverage', 3)
    max_positions = config.get('max_positions', 3)
    
    # Get all timestamps
    all_times = set()
    for df in data.values():
        all_times.update(df.index.tolist())
    all_times = sorted(all_times)
    
    for current_time in all_times:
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
                    'entry': trade['entry'],
                    'exit': exit_price,
                    'duration': (current_time - trade['entry_time']).total_seconds() / 3600
                })
                del open_positions[symbol]
        
        # Update drawdown
        if capital > peak:
            peak = capital
        dd = (peak - capital) / peak * 100
        max_dd = max(max_dd, dd)
        
        # Skip if too many positions
        if len(open_positions) >= max_positions:
            continue
        
        # Check for new signals
        for symbol, df in data.items():
            if current_time not in df.index:
                continue
            if symbol in open_positions:
                continue
            
            # Cooldown
            if symbol in last_trade_time:
                mins = (current_time - last_trade_time[symbol]).total_seconds() / 60
                if mins < cooldown:
                    continue
            
            idx = df.index.get_loc(current_time)
            signal, entry, sl, tp = generate_breakout_signal(
                df, idx, adx_threshold, atr_sl_mult, atr_tp_mult
            )
            
            if signal:
                # Apply slippage
                if signal == 'LONG':
                    entry *= (1 + SLIPPAGE_PCT / 100)
                else:
                    entry *= (1 - SLIPPAGE_PCT / 100)
                
                # Position sizing
                sl_dist = abs(entry - sl)
                risk_amt = capital * (risk_pct / 100)
                qty = (risk_amt / sl_dist) * leverage if sl_dist > 0 else 0
                
                if qty > 0:
                    open_positions[symbol] = {
                        'side': signal,
                        'entry': entry,
                        'sl': sl,
                        'tp': tp,
                        'qty': qty,
                        'entry_time': current_time,
                    }
                    last_trade_time[symbol] = current_time
    
    # Close remaining positions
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
            trades.append({
                'symbol': symbol, 'side': trade['side'], 'pnl': pnl, 
                'exit_reason': 'CLOSE', 'duration': 0
            })
    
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
        'sl_hits': len([t for t in trades if t.get('exit_reason') == 'SL']),
        'tp_hits': len([t for t in trades if t.get('exit_reason') == 'TP']),
        'avg_win': np.mean([t['pnl'] for t in wins]) if wins else 0,
        'avg_loss': np.mean([t['pnl'] for t in losses]) if losses else 0,
        'final_capital': capital,
    }


def main():
    print("=" * 80)
    print("BREAKOUT STRATEGY BACKTEST")
    print("=" * 80)
    print("Testing momentum-following strategy vs reversal strategy")
    print()
    
    api_key = os.getenv('BINANCE_API_KEY', '')
    api_secret = os.getenv('BINANCE_API_SECRET', '')
    client = Client(api_key, api_secret)
    
    # Test on 1H timeframe first (matches scalp_ultimate SWING_1H claims)
    data = download_data(client, COINS, days=180, timeframe='1h')
    
    if not data:
        print("No data downloaded!")
        return
    
    # Test configurations
    configs = {
        'BREAKOUT_CONSERVATIVE': {
            'name': 'Breakout Conservative',
            'adx_threshold': 25,
            'atr_sl_mult': 1.5,
            'atr_tp_mult': 3.0,  # 2:1 R:R
            'cooldown': 120,
            'risk_pct': 0.5,
            'leverage': 3,
            'max_positions': 2,
        },
        'BREAKOUT_BALANCED': {
            'name': 'Breakout Balanced',
            'adx_threshold': 20,
            'atr_sl_mult': 1.5,
            'atr_tp_mult': 3.0,
            'cooldown': 60,
            'risk_pct': 1.0,
            'leverage': 3,
            'max_positions': 3,
        },
        'BREAKOUT_AGGRESSIVE': {
            'name': 'Breakout Aggressive',
            'adx_threshold': 15,
            'atr_sl_mult': 1.0,
            'atr_tp_mult': 2.5,
            'cooldown': 30,
            'risk_pct': 1.5,
            'leverage': 5,
            'max_positions': 4,
        },
        'TIGHT_RR': {
            'name': 'Tight 3:1 R:R',
            'adx_threshold': 25,
            'atr_sl_mult': 1.0,
            'atr_tp_mult': 3.0,  # 3:1 R:R
            'cooldown': 60,
            'risk_pct': 1.0,
            'leverage': 3,
            'max_positions': 3,
        },
        'WIDE_STOPS': {
            'name': 'Wide Stops',
            'adx_threshold': 20,
            'atr_sl_mult': 2.0,
            'atr_tp_mult': 4.0,
            'cooldown': 120,
            'risk_pct': 0.5,
            'leverage': 2,
            'max_positions': 2,
        },
    }
    
    print("\n" + "=" * 80)
    print("RUNNING BACKTESTS (1H Timeframe)")
    print("=" * 80)
    
    results = {}
    for key, config in configs.items():
        print(f"\n  Testing: {config['name']}...")
        result = run_backtest(data, config)
        results[key] = result
        rr = abs(result['avg_win'] / result['avg_loss']) if result['avg_loss'] != 0 else 0
        print(f"    Trades: {result['trades']}, WR: {result['wr']:.1f}%, "
              f"PnL: {result['pnl_pct']:+.1f}%, R:R: {rr:.2f}")
    
    # Summary
    print("\n" + "=" * 110)
    print("RESULTS - BREAKOUT STRATEGY (1H, 180 days, 10 coins)")
    print("=" * 110)
    print(f"{'Config':<25} {'Trades':>8} {'WR%':>8} {'PnL%':>10} {'MaxDD%':>10} "
          f"{'PF':>8} {'R:R':>8} {'Final$':>10}")
    print("-" * 110)
    
    for key, result in sorted(results.items(), key=lambda x: x[1]['pnl_pct'], reverse=True):
        config = configs[key]
        rr = abs(result['avg_win'] / result['avg_loss']) if result['avg_loss'] != 0 else 0
        print(f"{config['name']:<25} {result['trades']:>8} {result['wr']:>7.1f}% "
              f"{result['pnl_pct']:>+9.1f}% {result['max_dd']:>9.1f}% "
              f"{result['pf']:>7.2f} {rr:>7.2f} ${result['final_capital']:>9.2f}")
    
    # Best result details
    best_key = max(results, key=lambda k: results[k]['pnl_pct'])
    best = results[best_key]
    
    if best['pnl_pct'] > 0:
        print("\n" + "=" * 80)
        print(f"✅ PROFITABLE: {configs[best_key]['name']}")
        print("=" * 80)
    else:
        print("\n" + "=" * 80)
        print(f"BEST CONFIG: {configs[best_key]['name']}")
        print("=" * 80)
    
    print(f"  Final Capital: ${best['final_capital']:.2f} (started with $200)")
    print(f"  PnL: {best['pnl_pct']:+.1f}%")
    print(f"  Win Rate: {best['wr']:.1f}%")
    print(f"  Profit Factor: {best['pf']:.2f}")
    print(f"  Max Drawdown: {best['max_dd']:.1f}%")
    
    rr = abs(best['avg_win'] / best['avg_loss']) if best['avg_loss'] != 0 else 0
    print(f"  Avg Win: ${best['avg_win']:.2f} | Avg Loss: ${best['avg_loss']:.2f} | R:R: {rr:.2f}")
    
    if 'coin_stats' in best and best['coin_stats']:
        print("\n  Per-Coin Performance:")
        for coin, stats in sorted(best['coin_stats'].items(), key=lambda x: x[1]['pnl'], reverse=True):
            wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
            print(f"    {coin:<15}: {stats['trades']:>4} trades, {wr:>5.1f}% WR, ${stats['pnl']:>+8.2f}")
    
    # Compare to old strategy
    print("\n" + "=" * 80)
    print("COMPARISON: Breakout vs Old RSI Reversal Strategy")
    print("=" * 80)
    print("""
  OLD STRATEGY (RSI Reversal):
    • Win Rate: 32-34%
    • PnL: -41% to -99%
    • Problem: Fighting the trend

  NEW STRATEGY (Breakout):
    • Win Rate: See above
    • PnL: See above
    • Approach: Following the trend
    """)
    
    if best['pnl_pct'] > 0:
        print("  ✅ BREAKOUT STRATEGY IS PROFITABLE!")
        print("  → Consider switching to this strategy")
    else:
        print("  ⚠️ Neither strategy is profitable on this data")
        print("  → May need different approach or market conditions")


if __name__ == '__main__':
    main()
