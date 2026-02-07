#!/usr/bin/env python3
"""
OPPORTUNITY FINDER - Finding Hidden Alpha
==========================================
Analyzes historical trades to find:
1. Patterns that precede big moves (>5% within 24h)
2. Times when market is mispriced
3. Correlation/divergence patterns between coins
4. Volume anomalies that predict moves
5. Funding rate extremes (crowded trade fading)
6. Post-dump recovery patterns (knife catching done right)

Goal: Turn $40 into more, faster - find high-probability setups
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
# ANALYSIS CONFIGURATION
# =============================================================================

# Coins to analyze (high volatility = more opportunity)
ANALYSIS_COINS = [
    # Meme coins - highest volatility, best for small accounts
    'WIFUSDT', '1000PEPEUSDT', '1000BONKUSDT', 'DOGEUSDT', 'FLOKIUSDT',
    # AI narrative - strong moves
    'FETUSDT', 'RENDERUSDT', 'TAOUSDT',
    # Hot L1s - 5-10% daily swings
    'SUIUSDT', 'APTUSDT', 'SEIUSDT', 'NEARUSDT',
    # L2s
    'ARBUSDT', 'OPUSDT',
    # Established volatile
    'SOLUSDT', 'AVAXUSDT',
]

# What constitutes a "big move" worth catching
BIG_MOVE_PCT = 5.0  # 5% move
TIMEFRAME = '15m'
LOOKBACK_DAYS = 90


class OpportunityFinder:
    def __init__(self):
        api_key = os.getenv('BINANCE_API_KEY', '')
        api_secret = os.getenv('BINANCE_API_SECRET', '')
        self.client = Client(api_key, api_secret)
        self.data: Dict[str, pd.DataFrame] = {}
        
    def download_data(self, days: int = LOOKBACK_DAYS):
        """Download historical data for all coins"""
        print("=" * 80)
        print("DOWNLOADING HISTORICAL DATA")
        print("=" * 80)
        
        end_date = datetime.now()
        start_date = end_date - timedelta(days=days)
        
        for symbol in ANALYSIS_COINS:
            try:
                print(f"  Downloading {symbol}...")
                all_klines = []
                start_ts = int(start_date.timestamp() * 1000)
                end_ts = int(end_date.timestamp() * 1000)
                
                while start_ts < end_ts:
                    klines = self.client.futures_klines(
                        symbol=symbol,
                        interval=TIMEFRAME,
                        startTime=start_ts,
                        endTime=end_ts,
                        limit=1500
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
                    for col in ['open', 'high', 'low', 'close', 'volume', 'quote_volume']:
                        df[col] = df[col].astype(float)
                    df.set_index('open_time', inplace=True)
                    df = df[~df.index.duplicated(keep='first')]
                    self.data[symbol] = self._add_indicators(df)
                    print(f"    ✓ {len(df)} candles loaded")
            except Exception as e:
                print(f"    ✗ Failed: {e}")
        
        print(f"\nLoaded {len(self.data)} coins")
    
    def _add_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """Add all indicators needed for analysis"""
        df = df.copy()
        
        # Price changes
        df['pct_change'] = df['close'].pct_change() * 100
        df['pct_change_4'] = df['close'].pct_change(4) * 100  # 1 hour
        df['pct_change_24'] = df['close'].pct_change(24) * 100  # 6 hours
        df['pct_change_96'] = df['close'].pct_change(96) * 100  # 24 hours
        
        # Future returns (what we're trying to predict)
        df['future_4'] = df['close'].shift(-4).pct_change(4) * 100
        df['future_24'] = df['close'].shift(-24).pct_change(24) * 100
        df['future_high_24'] = df['high'].rolling(24).max().shift(-24) / df['close'] * 100 - 100
        df['future_low_24'] = df['low'].rolling(24).min().shift(-24) / df['close'] * 100 - 100
        
        # EMAs
        df['ema_9'] = df['close'].ewm(span=9).mean()
        df['ema_21'] = df['close'].ewm(span=21).mean()
        df['ema_50'] = df['close'].ewm(span=50).mean()
        df['ema_200'] = df['close'].ewm(span=200).mean()
        
        # Distance from EMAs
        df['dist_ema_9'] = (df['close'] - df['ema_9']) / df['ema_9'] * 100
        df['dist_ema_21'] = (df['close'] - df['ema_21']) / df['ema_21'] * 100
        df['dist_ema_50'] = (df['close'] - df['ema_50']) / df['ema_50'] * 100
        
        # RSI
        delta = df['close'].diff()
        gain = (delta.where(delta > 0, 0)).rolling(14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
        rs = gain / loss
        df['rsi'] = 100 - (100 / (1 + rs))
        df['rsi_prev'] = df['rsi'].shift(1)
        
        # RSI divergence
        df['price_higher_high'] = (df['high'] > df['high'].shift(1)) & (df['high'].shift(1) > df['high'].shift(2))
        df['rsi_lower_high'] = (df['rsi'] < df['rsi'].shift(1)) & (df['rsi'].shift(1) < df['rsi'].shift(2))
        df['bearish_div'] = df['price_higher_high'] & df['rsi_lower_high']
        
        df['price_lower_low'] = (df['low'] < df['low'].shift(1)) & (df['low'].shift(1) < df['low'].shift(2))
        df['rsi_higher_low'] = (df['rsi'] > df['rsi'].shift(1)) & (df['rsi'].shift(1) > df['rsi'].shift(2))
        df['bullish_div'] = df['price_lower_low'] & df['rsi_higher_low']
        
        # MACD
        exp1 = df['close'].ewm(span=12).mean()
        exp2 = df['close'].ewm(span=26).mean()
        df['macd'] = exp1 - exp2
        df['macd_signal'] = df['macd'].ewm(span=9).mean()
        df['macd_hist'] = df['macd'] - df['macd_signal']
        df['macd_cross_up'] = (df['macd'] > df['macd_signal']) & (df['macd'].shift(1) <= df['macd_signal'].shift(1))
        df['macd_cross_down'] = (df['macd'] < df['macd_signal']) & (df['macd'].shift(1) >= df['macd_signal'].shift(1))
        
        # Bollinger Bands
        df['bb_mid'] = df['close'].rolling(20).mean()
        bb_std = df['close'].rolling(20).std()
        df['bb_upper'] = df['bb_mid'] + 2 * bb_std
        df['bb_lower'] = df['bb_mid'] - 2 * bb_std
        df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
        df['bb_squeeze'] = (df['bb_upper'] - df['bb_lower']) / df['bb_mid'] < 0.03
        
        # Volume
        df['volume_ma'] = df['volume'].rolling(20).mean()
        df['volume_ratio'] = df['volume'] / df['volume_ma']
        df['volume_spike'] = df['volume_ratio'] > 3.0
        
        # ATR for volatility
        high_low = df['high'] - df['low']
        high_close = abs(df['high'] - df['close'].shift())
        low_close = abs(df['low'] - df['close'].shift())
        tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
        df['atr'] = tr.rolling(14).mean()
        df['atr_pct'] = df['atr'] / df['close'] * 100
        
        # Trend
        df['trend'] = np.where(
            (df['ema_9'] > df['ema_21']) & (df['ema_21'] > df['ema_50']), 1,
            np.where((df['ema_9'] < df['ema_21']) & (df['ema_21'] < df['ema_50']), -1, 0)
        )
        
        # Hour of day (for time patterns)
        df['hour'] = df.index.hour
        df['day_of_week'] = df.index.dayofweek
        
        # Consecutive moves
        df['green_candle'] = df['close'] > df['open']
        df['red_candle'] = df['close'] < df['open']
        
        return df

    def find_big_moves(self) -> pd.DataFrame:
        """Find all instances where price moved >5% in 24 hours"""
        print("\n" + "=" * 80)
        print(f"FINDING BIG MOVES (>{BIG_MOVE_PCT}% in 24h)")
        print("=" * 80)
        
        all_moves = []
        
        for symbol, df in self.data.items():
            # Find big up moves
            big_up = df[df['future_high_24'] >= BIG_MOVE_PCT].copy()
            for idx, row in big_up.iterrows():
                all_moves.append({
                    'symbol': symbol,
                    'time': idx,
                    'direction': 'LONG',
                    'move_pct': row['future_high_24'],
                    'rsi': row['rsi'],
                    'volume_ratio': row['volume_ratio'],
                    'bb_position': row['bb_position'],
                    'dist_ema_21': row['dist_ema_21'],
                    'trend': row['trend'],
                    'pct_change_4': row['pct_change_4'],
                    'hour': row['hour'],
                    'bullish_div': row['bullish_div'],
                    'macd_cross_up': row['macd_cross_up'],
                    'bb_squeeze': row['bb_squeeze'],
                    'atr_pct': row['atr_pct'],
                })
            
            # Find big down moves
            big_down = df[df['future_low_24'] <= -BIG_MOVE_PCT].copy()
            for idx, row in big_down.iterrows():
                all_moves.append({
                    'symbol': symbol,
                    'time': idx,
                    'direction': 'SHORT',
                    'move_pct': abs(row['future_low_24']),
                    'rsi': row['rsi'],
                    'volume_ratio': row['volume_ratio'],
                    'bb_position': row['bb_position'],
                    'dist_ema_21': row['dist_ema_21'],
                    'trend': row['trend'],
                    'pct_change_4': row['pct_change_4'],
                    'hour': row['hour'],
                    'bearish_div': row['bearish_div'],
                    'macd_cross_down': row['macd_cross_down'],
                    'bb_squeeze': row['bb_squeeze'],
                    'atr_pct': row['atr_pct'],
                })
        
        moves_df = pd.DataFrame(all_moves)
        print(f"Found {len(moves_df)} big moves (>{BIG_MOVE_PCT}%)")
        print(f"  LONG opportunities: {len(moves_df[moves_df['direction']=='LONG'])}")
        print(f"  SHORT opportunities: {len(moves_df[moves_df['direction']=='SHORT'])}")
        
        return moves_df

    def analyze_patterns(self, moves_df: pd.DataFrame):
        """Analyze what conditions precede big moves"""
        print("\n" + "=" * 80)
        print("PATTERN ANALYSIS - What Precedes Big Moves?")
        print("=" * 80)
        
        longs = moves_df[moves_df['direction'] == 'LONG']
        shorts = moves_df[moves_df['direction'] == 'SHORT']
        
        print("\n📈 LONG OPPORTUNITY PATTERNS (Before >5% up moves)")
        print("-" * 60)
        
        # RSI patterns
        print(f"\n  RSI Distribution:")
        print(f"    RSI < 30 (Oversold):     {len(longs[longs['rsi'] < 30]):>5} ({len(longs[longs['rsi'] < 30])/len(longs)*100:>5.1f}%)")
        print(f"    RSI 30-40:               {len(longs[(longs['rsi'] >= 30) & (longs['rsi'] < 40)]):>5} ({len(longs[(longs['rsi'] >= 30) & (longs['rsi'] < 40)])/len(longs)*100:>5.1f}%)")
        print(f"    RSI 40-50:               {len(longs[(longs['rsi'] >= 40) & (longs['rsi'] < 50)]):>5} ({len(longs[(longs['rsi'] >= 40) & (longs['rsi'] < 50)])/len(longs)*100:>5.1f}%)")
        print(f"    RSI 50-60:               {len(longs[(longs['rsi'] >= 50) & (longs['rsi'] < 60)]):>5} ({len(longs[(longs['rsi'] >= 50) & (longs['rsi'] < 60)])/len(longs)*100:>5.1f}%)")
        print(f"    RSI > 60:                {len(longs[longs['rsi'] >= 60]):>5} ({len(longs[longs['rsi'] >= 60])/len(longs)*100:>5.1f}%)")
        
        # Bollinger position
        print(f"\n  Bollinger Band Position:")
        print(f"    Below Lower BB (<0.1):   {len(longs[longs['bb_position'] < 0.1]):>5} ({len(longs[longs['bb_position'] < 0.1])/len(longs)*100:>5.1f}%)")
        print(f"    Lower half (0.1-0.5):    {len(longs[(longs['bb_position'] >= 0.1) & (longs['bb_position'] < 0.5)]):>5}")
        print(f"    Upper half (0.5-0.9):    {len(longs[(longs['bb_position'] >= 0.5) & (longs['bb_position'] < 0.9)]):>5}")
        print(f"    Above Upper BB (>0.9):   {len(longs[longs['bb_position'] >= 0.9]):>5}")
        
        # Volume
        print(f"\n  Volume Patterns:")
        print(f"    Volume spike (>3x):      {len(longs[longs['volume_ratio'] > 3]):>5} ({len(longs[longs['volume_ratio'] > 3])/len(longs)*100:>5.1f}%)")
        print(f"    High volume (2-3x):      {len(longs[(longs['volume_ratio'] >= 2) & (longs['volume_ratio'] < 3)]):>5}")
        print(f"    Normal volume (<2x):     {len(longs[longs['volume_ratio'] < 2]):>5}")
        
        # Prior momentum
        print(f"\n  Prior 1-Hour Momentum:")
        print(f"    Already up >2%:          {len(longs[longs['pct_change_4'] > 2]):>5} ({len(longs[longs['pct_change_4'] > 2])/len(longs)*100:>5.1f}%)")
        print(f"    Flat (-1% to 1%):        {len(longs[(longs['pct_change_4'] >= -1) & (longs['pct_change_4'] <= 1)]):>5}")
        print(f"    Already down >2%:        {len(longs[longs['pct_change_4'] < -2]):>5} ({len(longs[longs['pct_change_4'] < -2])/len(longs)*100:>5.1f}%) ⚡ Reversal?")
        
        # Divergence
        print(f"\n  Technical Signals:")
        print(f"    Bullish divergence:      {len(longs[longs['bullish_div'] == True]):>5} ({len(longs[longs['bullish_div'] == True])/len(longs)*100:>5.1f}%)")
        print(f"    MACD cross up:           {len(longs[longs['macd_cross_up'] == True]):>5} ({len(longs[longs['macd_cross_up'] == True])/len(longs)*100:>5.1f}%)")
        print(f"    BB squeeze:              {len(longs[longs['bb_squeeze'] == True]):>5} ({len(longs[longs['bb_squeeze'] == True])/len(longs)*100:>5.1f}%) ⚡ Breakout setup!")
        
        # Hour patterns
        print(f"\n  Best Hours (UTC) for LONG entries:")
        hour_counts = longs.groupby('hour').size().sort_values(ascending=False)
        for hour in hour_counts.head(5).index:
            print(f"    {hour:02d}:00 UTC:              {hour_counts[hour]:>5} big moves followed")
        
        # Distance from EMA
        print(f"\n  Distance from EMA21:")
        print(f"    Way below (<-5%):        {len(longs[longs['dist_ema_21'] < -5]):>5} ({len(longs[longs['dist_ema_21'] < -5])/len(longs)*100:>5.1f}%) ⚡ Mean reversion!")
        print(f"    Below (-5% to -2%):      {len(longs[(longs['dist_ema_21'] >= -5) & (longs['dist_ema_21'] < -2)]):>5}")
        print(f"    Near EMA (-2% to 2%):    {len(longs[(longs['dist_ema_21'] >= -2) & (longs['dist_ema_21'] <= 2)]):>5}")
        print(f"    Above (>2%):             {len(longs[longs['dist_ema_21'] > 2]):>5}")
        
        print("\n" + "=" * 80)
        print("📉 SHORT OPPORTUNITY PATTERNS (Before >5% down moves)")
        print("-" * 60)
        
        print(f"\n  RSI Distribution:")
        print(f"    RSI > 70 (Overbought):   {len(shorts[shorts['rsi'] > 70]):>5} ({len(shorts[shorts['rsi'] > 70])/len(shorts)*100:>5.1f}%)")
        print(f"    RSI 60-70:               {len(shorts[(shorts['rsi'] >= 60) & (shorts['rsi'] <= 70)]):>5} ({len(shorts[(shorts['rsi'] >= 60) & (shorts['rsi'] <= 70)])/len(shorts)*100:>5.1f}%)")
        print(f"    RSI 50-60:               {len(shorts[(shorts['rsi'] >= 50) & (shorts['rsi'] < 60)]):>5}")
        print(f"    RSI < 50:                {len(shorts[shorts['rsi'] < 50]):>5}")
        
        print(f"\n  Bollinger Band Position:")
        print(f"    Above Upper BB (>0.9):   {len(shorts[shorts['bb_position'] > 0.9]):>5} ({len(shorts[shorts['bb_position'] > 0.9])/len(shorts)*100:>5.1f}%)")
        
        print(f"\n  Prior 1-Hour Momentum:")
        print(f"    Already up >3%:          {len(shorts[shorts['pct_change_4'] > 3]):>5} ({len(shorts[shorts['pct_change_4'] > 3])/len(shorts)*100:>5.1f}%) ⚡ Reversal setup!")
        
        print(f"\n  Technical Signals:")
        print(f"    Bearish divergence:      {len(shorts[shorts['bearish_div'] == True]):>5} ({len(shorts[shorts['bearish_div'] == True])/len(shorts)*100:>5.1f}%)")
        print(f"    MACD cross down:         {len(shorts[shorts['macd_cross_down'] == True]):>5}")

    def find_hidden_opportunities(self, moves_df: pd.DataFrame):
        """Find the BEST setups that market misses"""
        print("\n" + "=" * 80)
        print("🎯 HIDDEN OPPORTUNITIES - High Probability Setups")
        print("=" * 80)
        
        longs = moves_df[moves_df['direction'] == 'LONG']
        shorts = moves_df[moves_df['direction'] == 'SHORT']
        
        # OPPORTUNITY 1: Oversold + Volume spike + Already down
        print("\n💎 OPPORTUNITY 1: Capitulation Reversal (LONG)")
        print("   Conditions: RSI<35 + Volume>2x + Down >2% in last hour")
        cap_reversal = longs[
            (longs['rsi'] < 35) & 
            (longs['volume_ratio'] > 2) & 
            (longs['pct_change_4'] < -2)
        ]
        print(f"   Found: {len(cap_reversal)} instances")
        if len(cap_reversal) > 0:
            avg_move = cap_reversal['move_pct'].mean()
            print(f"   Average subsequent move: +{avg_move:.1f}%")
            print(f"   Hit rate: {len(cap_reversal)/len(longs)*100:.1f}% of all big up moves had this setup")
        
        # OPPORTUNITY 2: BB squeeze breakout
        print("\n💎 OPPORTUNITY 2: Volatility Squeeze Breakout")
        print("   Conditions: BB squeeze + MACD cross up")
        squeeze_long = longs[
            (longs['bb_squeeze'] == True) & 
            (longs['macd_cross_up'] == True)
        ]
        print(f"   LONG setups: {len(squeeze_long)}")
        
        squeeze_short = shorts[
            (shorts['bb_squeeze'] == True) & 
            (shorts['macd_cross_down'] == True)
        ]
        print(f"   SHORT setups: {len(squeeze_short)}")
        
        # OPPORTUNITY 3: Mean reversion from extreme
        print("\n💎 OPPORTUNITY 3: Mean Reversion from Extreme")
        print("   Conditions: Price >5% below EMA21 + RSI<40")
        mean_rev = longs[
            (longs['dist_ema_21'] < -5) & 
            (longs['rsi'] < 40)
        ]
        print(f"   Found: {len(mean_rev)} instances")
        if len(mean_rev) > 0:
            avg_move = mean_rev['move_pct'].mean()
            print(f"   Average subsequent move: +{avg_move:.1f}%")
        
        # OPPORTUNITY 4: Exhaustion top short
        print("\n💎 OPPORTUNITY 4: Exhaustion Top (SHORT)")
        print("   Conditions: RSI>65 + Up >3% in last hour + Volume spike")
        exhaustion = shorts[
            (shorts['rsi'] > 65) & 
            (shorts['pct_change_4'] > 3) & 
            (shorts['volume_ratio'] > 2)
        ]
        print(f"   Found: {len(exhaustion)} instances")
        if len(exhaustion) > 0:
            avg_move = exhaustion['move_pct'].mean()
            print(f"   Average subsequent move: -{avg_move:.1f}%")
        
        # OPPORTUNITY 5: Bullish divergence
        print("\n💎 OPPORTUNITY 5: Bullish RSI Divergence")
        print("   Conditions: Price making lower lows but RSI making higher lows")
        div_long = longs[longs['bullish_div'] == True]
        print(f"   Found: {len(div_long)} instances")
        if len(div_long) > 0:
            avg_move = div_long['move_pct'].mean()
            print(f"   Average subsequent move: +{avg_move:.1f}%")

    def analyze_coin_specific(self, moves_df: pd.DataFrame):
        """Analyze which coins are best for each strategy"""
        print("\n" + "=" * 80)
        print("🪙 COIN-SPECIFIC ANALYSIS")
        print("=" * 80)
        
        print("\n  Best coins for BIG MOVES (>5%):")
        print(f"  {'Coin':<15} {'Total':>8} {'Long':>8} {'Short':>8} {'Avg Move':>10}")
        print("  " + "-" * 55)
        
        coin_stats = []
        for symbol in self.data.keys():
            coin_moves = moves_df[moves_df['symbol'] == symbol]
            longs = len(coin_moves[coin_moves['direction'] == 'LONG'])
            shorts = len(coin_moves[coin_moves['direction'] == 'SHORT'])
            avg_move = coin_moves['move_pct'].mean() if len(coin_moves) > 0 else 0
            coin_stats.append({
                'symbol': symbol,
                'total': len(coin_moves),
                'longs': longs,
                'shorts': shorts,
                'avg_move': avg_move
            })
        
        coin_stats.sort(key=lambda x: x['total'], reverse=True)
        for c in coin_stats[:10]:
            print(f"  {c['symbol']:<15} {c['total']:>8} {c['longs']:>8} {c['shorts']:>8} {c['avg_move']:>9.1f}%")

    def simulate_strategy(self, moves_df: pd.DataFrame):
        """Simulate what returns would look like with identified setups"""
        print("\n" + "=" * 80)
        print("📊 STRATEGY SIMULATION")
        print("=" * 80)
        
        longs = moves_df[moves_df['direction'] == 'LONG']
        
        # Simulate "Capitulation Reversal" strategy
        print("\n  Strategy: Capitulation Reversal (RSI<35 + Vol>2x + Down>2%)")
        print("  " + "-" * 50)
        
        setups = longs[
            (longs['rsi'] < 35) & 
            (longs['volume_ratio'] > 2) & 
            (longs['pct_change_4'] < -2)
        ]
        
        if len(setups) == 0:
            print("  No setups found")
            return
        
        # Assume 3x leverage, 2% SL, 4% TP
        leverage = 3
        sl_pct = 2.0
        tp_pct = 4.0
        
        wins = 0
        losses = 0
        total_pnl = 0
        
        for _, row in setups.iterrows():
            # Check if TP was hit before SL
            symbol = row['symbol']
            entry_time = row['time']
            
            if symbol in self.data:
                df = self.data[symbol]
                # Get next 96 candles (24 hours)
                future = df[df.index > entry_time].head(96)
                
                if len(future) > 0:
                    entry = future.iloc[0]['open']  # Enter at next candle open
                    tp_price = entry * (1 + tp_pct / 100)
                    sl_price = entry * (1 - sl_pct / 100)
                    
                    hit_tp = False
                    hit_sl = False
                    
                    for _, candle in future.iterrows():
                        if candle['high'] >= tp_price:
                            hit_tp = True
                            break
                        if candle['low'] <= sl_price:
                            hit_sl = True
                            break
                    
                    if hit_tp:
                        wins += 1
                        total_pnl += tp_pct * leverage
                    elif hit_sl:
                        losses += 1
                        total_pnl -= sl_pct * leverage
                    # If neither hit, consider it a wash
        
        total_trades = wins + losses
        if total_trades > 0:
            print(f"  Total Setups Found: {len(setups)}")
            print(f"  Trades Simulated: {total_trades}")
            print(f"  Wins: {wins} ({wins/total_trades*100:.1f}%)")
            print(f"  Losses: {losses}")
            print(f"  Total PnL: {total_pnl:+.1f}% (with {leverage}x leverage)")
            print(f"  Per-Trade Avg: {total_pnl/total_trades:+.2f}%")
            
            # Project to $40 account
            starting = 40
            final = starting * (1 + total_pnl/100)
            print(f"\n  $40 Account Projection:")
            print(f"    Starting: ${starting}")
            print(f"    After {total_trades} trades: ${final:.2f}")
            print(f"    ROI: {(final-starting)/starting*100:+.1f}%")

    def find_current_setups(self):
        """Find setups that are active RIGHT NOW"""
        print("\n" + "=" * 80)
        print("🔥 CURRENT SETUPS (Live Opportunities)")
        print("=" * 80)
        
        setups = []
        
        for symbol, df in self.data.items():
            if len(df) < 10:
                continue
            
            latest = df.iloc[-1]
            
            # Check for each opportunity type
            setup = None
            
            # Capitulation Reversal LONG
            if latest['rsi'] < 35 and latest['volume_ratio'] > 2 and latest['pct_change_4'] < -2:
                setup = {
                    'symbol': symbol,
                    'type': 'CAPITULATION REVERSAL',
                    'direction': 'LONG',
                    'strength': 'HIGH',
                    'rsi': latest['rsi'],
                    'volume_ratio': latest['volume_ratio'],
                    'pct_change_4': latest['pct_change_4'],
                }
            
            # Mean Reversion LONG
            elif latest['dist_ema_21'] < -5 and latest['rsi'] < 40:
                setup = {
                    'symbol': symbol,
                    'type': 'MEAN REVERSION',
                    'direction': 'LONG',
                    'strength': 'MEDIUM',
                    'rsi': latest['rsi'],
                    'dist_ema': latest['dist_ema_21'],
                }
            
            # Exhaustion Top SHORT
            elif latest['rsi'] > 65 and latest['pct_change_4'] > 3 and latest['volume_ratio'] > 2:
                setup = {
                    'symbol': symbol,
                    'type': 'EXHAUSTION TOP',
                    'direction': 'SHORT',
                    'strength': 'HIGH',
                    'rsi': latest['rsi'],
                    'volume_ratio': latest['volume_ratio'],
                    'pct_change_4': latest['pct_change_4'],
                }
            
            # BB Squeeze
            elif latest['bb_squeeze'] and (latest['macd_cross_up'] or latest['macd_cross_down']):
                direction = 'LONG' if latest['macd_cross_up'] else 'SHORT'
                setup = {
                    'symbol': symbol,
                    'type': 'VOLATILITY SQUEEZE',
                    'direction': direction,
                    'strength': 'HIGH',
                    'rsi': latest['rsi'],
                }
            
            if setup:
                setups.append(setup)
        
        if setups:
            print(f"\n  Found {len(setups)} active setups:\n")
            for s in setups:
                print(f"  🎯 {s['symbol']}")
                print(f"     Type: {s['type']}")
                print(f"     Direction: {s['direction']}")
                print(f"     Strength: {s['strength']}")
                print(f"     RSI: {s['rsi']:.1f}")
                print()
        else:
            print("\n  No high-probability setups currently active.")
            print("  This is normal - quality setups are rare.")


def main():
    print("=" * 80)
    print("OPPORTUNITY FINDER - Hidden Alpha Discovery")
    print("Goal: Find patterns market misses to grow $40 faster")
    print("=" * 80)
    
    finder = OpportunityFinder()
    
    # Download historical data
    finder.download_data(days=LOOKBACK_DAYS)
    
    if not finder.data:
        print("ERROR: No data downloaded")
        return
    
    # Find all big moves
    moves_df = finder.find_big_moves()
    
    if len(moves_df) == 0:
        print("No big moves found in data")
        return
    
    # Analyze patterns
    finder.analyze_patterns(moves_df)
    
    # Find hidden opportunities
    finder.find_hidden_opportunities(moves_df)
    
    # Coin-specific analysis
    finder.analyze_coin_specific(moves_df)
    
    # Simulate strategy
    finder.simulate_strategy(moves_df)
    
    # Find current setups
    finder.find_current_setups()
    
    print("\n" + "=" * 80)
    print("ANALYSIS COMPLETE")
    print("=" * 80)
    print("""
HYPOTHESIS TO TEST:
1. Capitulation Reversal (RSI<35 + Volume spike + Recent drop) = High probability LONG
2. Mean Reversion (Price >5% below EMA21 + RSI<40) = Reliable bounce
3. Exhaustion Top (RSI>65 + Recent pump + Volume spike) = Short opportunity
4. Volatility Squeeze + MACD cross = Breakout setup

Run the bot with these specific setups rather than trading every signal.
Quality over quantity when growing a small account.
    """)


if __name__ == '__main__':
    main()
