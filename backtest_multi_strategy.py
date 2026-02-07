#!/usr/bin/env python3
"""
MULTI-STRATEGY OPTIMIZER
========================
Tests different strategies on different coins to find the optimal combination.

Hypothesis: Different coins behave differently, so one strategy won't work for all.

Strategies to test:
1. BREAKOUT - For trending coins (BTC, ETH)
2. MEAN REVERSION - For ranging coins (stableish alts)
3. MOMENTUM - For volatile meme coins
4. SCALP - For high liquidity, low spread coins

Market Conditions:
1. TRENDING UP - Strong bullish momentum
2. TRENDING DOWN - Strong bearish momentum  
3. RANGING - Sideways, low volatility
4. VOLATILE - High volatility, no clear direction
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
# COIN CATEGORIES
# =============================================================================

COIN_CATEGORIES = {
    'LARGE_CAP': ['BTCUSDT', 'ETHUSDT'],           # Most liquid, trend followers
    'LAYER_1': ['SOLUSDT', 'AVAXUSDT', 'ADAUSDT'], # Alt L1s, follow BTC with lag
    'DEFI': ['LINKUSDT', 'AAVEUSDT', 'UNIUSDT'],   # DeFi tokens
    'MEME': ['DOGEUSDT', 'SHIBUSDT', '1000PEPEUSDT'], # High volatility memes
    'GAMING': ['AXSUSDT', 'SANDUSDT', 'MANAUSDT'],  # Gaming/Metaverse
    'NEW_ALTS': ['APTUSDT', 'SUIUSDT', 'SEIUSDT'],  # Newer L1s
}

# Flatten for testing
ALL_COINS = [
    'BTCUSDT', 'ETHUSDT',  # Large cap
    'SOLUSDT', 'AVAXUSDT', 'ADAUSDT',  # L1
    'XRPUSDT', 'LINKUSDT',  # Established alts
    'DOGEUSDT', 'SHIBUSDT',  # Memes
    'APTUSDT', 'NEARUSDT',  # New alts
]

# =============================================================================
# STRATEGY DEFINITIONS
# =============================================================================

def strategy_breakout(df, lookback=20, adx_threshold=20):
    """BREAKOUT: Trade when price breaks above/below range"""
    if len(df) < lookback + 10:
        return None, None, None, None
    
    row = df.iloc[-1]
    prev = df.iloc[-2]
    
    high_20 = df['high'].rolling(lookback).max().shift(1).iloc[-1]
    low_20 = df['low'].rolling(lookback).min().shift(1).iloc[-1]
    
    if pd.isna(row.get('adx')) or pd.isna(row.get('atr')):
        return None, None, None, None
    
    if row['adx'] < adx_threshold:
        return None, None, None, None
    
    atr = row['atr']
    
    if row['close'] > high_20 and prev['close'] <= df['high'].rolling(lookback).max().shift(1).iloc[-2]:
        sl = row['close'] - 2.0 * atr
        tp = row['close'] + 4.0 * atr
        return 'LONG', row['close'], sl, tp
    
    if row['close'] < low_20 and prev['close'] >= df['low'].rolling(lookback).min().shift(1).iloc[-2]:
        sl = row['close'] + 2.0 * atr
        tp = row['close'] - 4.0 * atr
        return 'SHORT', row['close'], sl, tp
    
    return None, None, None, None


def strategy_mean_reversion(df, bb_period=20, bb_std=2.0):
    """MEAN REVERSION: Trade bounces from Bollinger Bands"""
    if len(df) < bb_period + 5:
        return None, None, None, None
    
    row = df.iloc[-1]
    prev = df.iloc[-2]
    
    if pd.isna(row.get('bb_lower')) or pd.isna(row.get('atr')):
        return None, None, None, None
    
    # Only trade in ranging markets (low ADX)
    if row.get('adx', 30) > 25:
        return None, None, None, None
    
    atr = row['atr']
    
    # LONG: Price touches lower band and bounces
    if prev['low'] <= prev['bb_lower'] and row['close'] > row['bb_lower']:
        if row['rsi'] < 35:  # Confirmation
            sl = row['close'] - 1.5 * atr
            tp = row['bb_mid']  # Target middle band
            return 'LONG', row['close'], sl, tp
    
    # SHORT: Price touches upper band and drops
    if prev['high'] >= prev['bb_upper'] and row['close'] < row['bb_upper']:
        if row['rsi'] > 65:
            sl = row['close'] + 1.5 * atr
            tp = row['bb_mid']
            return 'SHORT', row['close'], sl, tp
    
    return None, None, None, None


def strategy_momentum(df, momentum_period=10):
    """MOMENTUM: Trade strong directional moves"""
    if len(df) < momentum_period + 5:
        return None, None, None, None
    
    row = df.iloc[-1]
    
    if pd.isna(row.get('atr')):
        return None, None, None, None
    
    # Calculate momentum
    momentum = (row['close'] - df.iloc[-momentum_period]['close']) / df.iloc[-momentum_period]['close'] * 100
    
    atr = row['atr']
    
    # Strong upward momentum
    if momentum > 3.0 and row['volume'] > row['volume_ma'] * 1.5:
        if row['rsi'] < 75:  # Not overbought
            sl = row['close'] - 1.0 * atr
            tp = row['close'] + 2.0 * atr
            return 'LONG', row['close'], sl, tp
    
    # Strong downward momentum
    if momentum < -3.0 and row['volume'] > row['volume_ma'] * 1.5:
        if row['rsi'] > 25:  # Not oversold
            sl = row['close'] + 1.0 * atr
            tp = row['close'] - 2.0 * atr
            return 'SHORT', row['close'], sl, tp
    
    return None, None, None, None


def strategy_scalp(df):
    """SCALP: Quick trades on RSI extremes with trend"""
    if len(df) < 30:
        return None, None, None, None
    
    row = df.iloc[-1]
    prev = df.iloc[-2]
    
    if pd.isna(row.get('atr')):
        return None, None, None, None
    
    atr = row['atr']
    
    # LONG: RSI oversold + rising + bullish candle + uptrend
    if row['rsi'] < 35 and row['rsi'] > prev['rsi'] and row['close'] > row['open']:
        if row['ema_9'] > row['ema_21']:  # Uptrend
            sl = row['close'] - 0.8 * atr
            tp = row['close'] + 1.2 * atr  # 1.5:1 R:R
            return 'LONG', row['close'], sl, tp
    
    # SHORT: RSI overbought + falling + bearish candle + downtrend
    if row['rsi'] > 65 and row['rsi'] < prev['rsi'] and row['close'] < row['open']:
        if row['ema_9'] < row['ema_21']:  # Downtrend
            sl = row['close'] + 0.8 * atr
            tp = row['close'] - 1.2 * atr
            return 'SHORT', row['close'], sl, tp
    
    return None, None, None, None


def strategy_trend_follow(df):
    """TREND FOLLOW: Only trade with the trend, never against"""
    if len(df) < 50:
        return None, None, None, None
    
    row = df.iloc[-1]
    prev = df.iloc[-2]
    
    if pd.isna(row.get('atr')) or pd.isna(row.get('adx')):
        return None, None, None, None
    
    # Need strong trend
    if row['adx'] < 30:
        return None, None, None, None
    
    atr = row['atr']
    
    # Strong uptrend + pullback to EMA
    if row['ema_9'] > row['ema_21'] > row['ema_50']:
        if abs(row['close'] - row['ema_21']) < 0.5 * atr:  # Near EMA21
            if row['close'] > row['open']:  # Bullish candle
                sl = row['ema_50'] - 0.5 * atr
                tp = row['close'] + 3.0 * atr
                return 'LONG', row['close'], sl, tp
    
    # Strong downtrend + pullback to EMA
    if row['ema_9'] < row['ema_21'] < row['ema_50']:
        if abs(row['close'] - row['ema_21']) < 0.5 * atr:
            if row['close'] < row['open']:  # Bearish candle
                sl = row['ema_50'] + 0.5 * atr
                tp = row['close'] - 3.0 * atr
                return 'SHORT', row['close'], sl, tp
    
    return None, None, None, None


# =============================================================================
# INDICATORS
# =============================================================================

def add_all_indicators(df):
    """Add all indicators needed by all strategies"""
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
    
    # Bollinger Bands
    df['bb_mid'] = df['close'].rolling(20).mean()
    bb_std = df['close'].rolling(20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * bb_std
    df['bb_lower'] = df['bb_mid'] - 2 * bb_std
    
    # ATR
    high = df['high']
    low = df['low']
    close = df['close'].shift(1)
    tr1 = high - low
    tr2 = abs(high - close)
    tr3 = abs(low - close)
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    
    # ADX
    plus_dm = high.diff()
    minus_dm = -low.diff()
    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0)
    atr_smooth = df['atr']
    plus_di = 100 * (plus_dm.rolling(14).mean() / atr_smooth)
    minus_di = 100 * (minus_dm.rolling(14).mean() / atr_smooth)
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 0.0001)
    df['adx'] = dx.rolling(14).mean()
    
    # Volume
    df['volume_ma'] = df['volume'].rolling(20).mean()
    
    return df


# =============================================================================
# BACKTEST ENGINE
# =============================================================================

SLIPPAGE_PCT = 0.05
TAKER_FEE_PCT = 0.04

def run_backtest_for_strategy(data, strategy_func, starting_capital=200, 
                               risk_pct=0.5, leverage=2, cooldown=120, max_positions=2):
    """Run backtest for a specific strategy"""
    capital = starting_capital
    trades = []
    open_positions = {}
    last_trade_time = {}
    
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
                    'symbol': symbol, 'side': trade['side'], 'pnl': pnl,
                    'exit_reason': exit_reason
                })
                del open_positions[symbol]
        
        if len(open_positions) >= max_positions:
            continue
        
        for symbol, df in data.items():
            if current_time not in df.index:
                continue
            if symbol in open_positions:
                continue
            
            if symbol in last_trade_time:
                mins = (current_time - last_trade_time[symbol]).total_seconds() / 60
                if mins < cooldown:
                    continue
            
            idx = df.index.get_loc(current_time)
            df_slice = df.iloc[:idx+1]
            
            signal, entry, sl, tp = strategy_func(df_slice)
            
            if signal and entry and sl and tp:
                if signal == 'LONG':
                    entry *= (1 + SLIPPAGE_PCT / 100)
                else:
                    entry *= (1 - SLIPPAGE_PCT / 100)
                
                sl_dist = abs(entry - sl)
                risk_amt = capital * (risk_pct / 100)
                qty = (risk_amt / sl_dist) * leverage if sl_dist > 0 else 0
                
                if qty > 0 and capital > 0:
                    open_positions[symbol] = {
                        'side': signal, 'entry': entry, 'sl': sl, 'tp': tp,
                        'qty': qty, 'entry_time': current_time,
                    }
                    last_trade_time[symbol] = current_time
    
    # Close remaining
    for symbol, trade in open_positions.items():
        if symbol in data:
            exit_price = data[symbol].iloc[-1]['close']
            if trade['side'] == 'LONG':
                pnl = (exit_price - trade['entry']) * trade['qty']
            else:
                pnl = (trade['entry'] - exit_price) * trade['qty']
            capital += pnl
            trades.append({'symbol': symbol, 'pnl': pnl, 'exit_reason': 'CLOSE'})
    
    if not trades:
        return {'trades': 0, 'wr': 0, 'pnl_pct': 0, 'pf': 0}
    
    wins = [t for t in trades if t['pnl'] > 0]
    losses = [t for t in trades if t['pnl'] <= 0]
    wr = len(wins) / len(trades) * 100 if trades else 0
    
    gross_profit = sum(t['pnl'] for t in wins)
    gross_loss = abs(sum(t['pnl'] for t in losses))
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    pnl_pct = (capital - starting_capital) / starting_capital * 100
    
    return {
        'trades': len(trades),
        'wr': wr,
        'pnl_pct': pnl_pct,
        'pf': pf,
        'final': capital,
    }


def download_data(client, coins, days=180, timeframe='1h'):
    """Download data"""
    print(f"Downloading {timeframe} data...")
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
                df = add_all_indicators(df)
                data[symbol] = df
                print(f"  {symbol}: {len(df)} candles")
        except Exception as e:
            print(f"  {symbol}: Failed - {e}")
    
    return data


def main():
    print("=" * 90)
    print("MULTI-STRATEGY OPTIMIZER")
    print("=" * 90)
    print("Testing which strategy works best for each coin...")
    print()
    
    api_key = os.getenv('BINANCE_API_KEY', '')
    api_secret = os.getenv('BINANCE_API_SECRET', '')
    client = Client(api_key, api_secret)
    
    # Download data
    data = download_data(client, ALL_COINS, days=180, timeframe='1h')
    
    if not data:
        print("No data!")
        return
    
    # Strategies to test
    strategies = {
        'BREAKOUT': strategy_breakout,
        'MEAN_REV': strategy_mean_reversion,
        'MOMENTUM': strategy_momentum,
        'SCALP': strategy_scalp,
        'TREND': strategy_trend_follow,
    }
    
    # Test each strategy on each coin
    print("\n" + "=" * 90)
    print("TESTING EACH STRATEGY ON EACH COIN")
    print("=" * 90)
    
    results = {}
    
    for coin in data.keys():
        coin_data = {coin: data[coin]}
        results[coin] = {}
        
        for strat_name, strat_func in strategies.items():
            result = run_backtest_for_strategy(coin_data, strat_func)
            results[coin][strat_name] = result
    
    # Find best strategy per coin
    print("\n" + "=" * 110)
    print(f"{'COIN':<15} {'BREAKOUT':>15} {'MEAN_REV':>15} {'MOMENTUM':>15} {'SCALP':>15} {'TREND':>15} {'BEST':>15}")
    print("=" * 110)
    
    best_per_coin = {}
    
    for coin in results:
        row = f"{coin:<15}"
        best_strat = None
        best_pnl = -float('inf')
        
        for strat in strategies:
            pnl = results[coin][strat]['pnl_pct']
            row += f"{pnl:>+14.1f}%"
            
            if pnl > best_pnl:
                best_pnl = pnl
                best_strat = strat
        
        best_per_coin[coin] = (best_strat, best_pnl)
        row += f"  {best_strat:>12}"
        print(row)
    
    # Summary
    print("\n" + "=" * 90)
    print("OPTIMAL STRATEGY PER COIN")
    print("=" * 90)
    
    # Group coins by best strategy
    strategy_groups = defaultdict(list)
    for coin, (strat, pnl) in best_per_coin.items():
        if pnl > 0:  # Only include profitable combinations
            strategy_groups[strat].append((coin, pnl))
    
    for strat, coins in sorted(strategy_groups.items()):
        coins_sorted = sorted(coins, key=lambda x: x[1], reverse=True)
        coin_list = ", ".join([f"{c[0]} ({c[1]:+.1f}%)" for c in coins_sorted])
        print(f"\n{strat}:")
        print(f"  {coin_list}")
    
    # Calculate combined portfolio
    print("\n" + "=" * 90)
    print("COMBINED PORTFOLIO SIMULATION")
    print("=" * 90)
    
    # Only use profitable coin-strategy combinations
    profitable_combos = [(coin, strat, pnl) for coin, (strat, pnl) in best_per_coin.items() if pnl > 0]
    
    if profitable_combos:
        total_pnl = sum([pnl for _, _, pnl in profitable_combos])
        avg_pnl = total_pnl / len(profitable_combos)
        
        print(f"\nProfitable combinations: {len(profitable_combos)}/{len(best_per_coin)}")
        print(f"Average PnL per combination: {avg_pnl:.1f}%")
        print(f"\nTop combinations:")
        
        for coin, strat, pnl in sorted(profitable_combos, key=lambda x: x[2], reverse=True)[:5]:
            print(f"  {coin:<12} + {strat:<12} = {pnl:>+7.1f}%")
    
    # Recommendation
    print("\n" + "=" * 90)
    print("RECOMMENDATION")
    print("=" * 90)
    
    print("""
Based on the analysis, implement a MULTI-STRATEGY ROUTER:

1. For each coin, use its BEST performing strategy
2. Only trade coins that are profitable with their best strategy
3. Skip coins where no strategy is profitable

This approach should significantly outperform single-strategy approach.
""")


if __name__ == '__main__':
    main()
