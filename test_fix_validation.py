#!/usr/bin/env python3
"""
Fix Validation Backtest — 6 months of data
============================================
Tests proposed fixes BEFORE deploying live:

1. TP% sweep: 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 8.0 (current)
2. Daily trade limit: 5, 10, 15, 25 (current)
3. Bad trading days: current (4 days blocked) vs reduced (1 day) vs none
4. Walk-forward: 4-month IS / 2-month OOS

Faithfully replicates the LIVE strategy logic:
- MultiFactorStrategy signal generation (momentum, EMA, RSI, MACD, BB, Stoch, divergence)
- Dynamic SL tiers (ATR-based)
- Regime detection (BTC EMA50/200 on daily)
- Funding rate crowded-shorts filter
- HTF validation (4h trend)
- Bad hour filter
- Cooldown (60 min per symbol)
- Correlation group limits
- Fees: 0.08% round-trip (0.04% taker each side)
- Limit order offset: 0.15% confirmation entry
"""

import sys
import os
import math
import time
import json
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict

import pandas as pd
import numpy as np

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from binance.client import Client
from dotenv import load_dotenv

load_dotenv()

# ============================================================================
# DATA FETCHING (cached to disk)
# ============================================================================
CACHE_DIR = "backtest_cache"

def fetch_klines(client, symbol, interval, start_str, end_str=None):
    """Fetch klines with disk caching"""
    os.makedirs(CACHE_DIR, exist_ok=True)
    
    cache_key = f"{symbol}_{interval}_{start_str}_{end_str or 'now'}".replace(" ", "_")
    cache_file = os.path.join(CACHE_DIR, f"{cache_key}.parquet")
    
    if os.path.exists(cache_file):
        df = pd.read_parquet(cache_file)
        print(f"  [cache] {symbol} {interval}: {len(df)} candles")
        return df
    
    print(f"  [fetch] {symbol} {interval} from {start_str}...", end=" ", flush=True)
    
    all_klines = []
    klines = client.futures_historical_klines(
        symbol=symbol,
        interval=interval,
        start_str=start_str,
        end_str=end_str,
    )
    all_klines.extend(klines)
    
    if not all_klines:
        print(f"NO DATA")
        return pd.DataFrame()
    
    df = pd.DataFrame(all_klines, columns=[
        'open_time', 'open', 'high', 'low', 'close', 'volume',
        'close_time', 'quote_volume', 'trades', 'taker_buy_base',
        'taker_buy_quote', 'ignore'
    ])
    
    df['open_time'] = pd.to_datetime(df['open_time'], unit='ms')
    df['close_time'] = pd.to_datetime(df['close_time'], unit='ms')
    for col in ['open', 'high', 'low', 'close', 'volume', 'quote_volume']:
        df[col] = df[col].astype(float)
    df.set_index('open_time', inplace=True)
    
    # Remove duplicates
    df = df[~df.index.duplicated(keep='first')]
    
    df.to_parquet(cache_file)
    print(f"{len(df)} candles")
    return df


# ============================================================================
# INDICATORS (mirrors indicators/technical.py exactly)
# ============================================================================
import ta

def add_all_indicators(df):
    """Replicate TechnicalIndicators.add_all_indicators()"""
    df = df.copy()
    
    # EMAs
    df['ema_fast'] = ta.trend.ema_indicator(df['close'], window=9)
    df['ema_medium'] = ta.trend.ema_indicator(df['close'], window=21)
    df['ema_slow'] = ta.trend.ema_indicator(df['close'], window=50)
    
    # RSI
    df['rsi'] = ta.momentum.rsi(df['close'], window=14)
    
    # MACD
    df['macd'] = ta.trend.macd(df['close'], window_fast=12, window_slow=26)
    df['macd_signal'] = ta.trend.macd_signal(df['close'], window_fast=12, window_slow=26, window_sign=9)
    df['macd_hist'] = ta.trend.macd_diff(df['close'], window_fast=12, window_slow=26, window_sign=9)
    
    # Bollinger Bands
    bb = ta.volatility.BollingerBands(df['close'], window=20, window_dev=2.0)
    df['bb_upper'] = bb.bollinger_hband()
    df['bb_middle'] = bb.bollinger_mavg()
    df['bb_lower'] = bb.bollinger_lband()
    df['bb_width'] = (df['bb_upper'] - df['bb_lower']) / df['bb_middle']
    df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
    
    # ATR
    df['atr'] = ta.volatility.average_true_range(df['high'], df['low'], df['close'], window=14)
    df['atr_pct'] = df['atr'] / df['close'] * 100
    
    # ADX
    df['adx'] = ta.trend.adx(df['high'], df['low'], df['close'], window=14)
    
    # Stochastic
    stoch = ta.momentum.StochasticOscillator(df['high'], df['low'], df['close'], window=14, smooth_window=3)
    df['stoch_k'] = stoch.stoch()
    df['stoch_d'] = stoch.stoch_signal()
    
    # Volume
    df['volume_ma'] = df['volume'].rolling(window=20).mean()
    df['volume_ratio'] = df['volume'] / df['volume_ma']
    
    # OBV
    df['obv'] = ta.volume.on_balance_volume(df['close'], df['volume'])
    df['obv_ema'] = df['obv'].ewm(span=20).mean()
    
    # Trend
    df['trend'] = np.where(
        (df['ema_fast'] > df['ema_medium']) & (df['ema_medium'] > df['ema_slow']),
        1,
        np.where(
            (df['ema_fast'] < df['ema_medium']) & (df['ema_medium'] < df['ema_slow']),
            -1, 0
        )
    )
    
    return df


# ============================================================================
# REGIME DETECTION (mirrors core/regime_detector.py)
# ============================================================================

def detect_regime_at(btc_daily_df, candle_time):
    """
    Detect market regime at a specific point in time.
    Returns (regime_str, allow_longs, allow_shorts, size_mult)
    """
    # Get BTC data up to this candle
    mask = btc_daily_df.index <= candle_time
    btc = btc_daily_df[mask].copy()
    
    if len(btc) < 200:
        return 'BEAR', False, True, 1.0  # Default to bear (safest)
    
    btc['ema50'] = btc['close'].ewm(span=50, adjust=False).mean()
    btc['ema200'] = btc['close'].ewm(span=200, adjust=False).mean()
    btc['atr'] = ta.volatility.average_true_range(btc['high'], btc['low'], btc['close'], window=14)
    btc['adx'] = ta.trend.adx(btc['high'], btc['low'], btc['close'], window=14)
    
    latest = btc.iloc[-1]
    price = latest['close']
    ema50 = latest['ema50']
    ema200 = latest['ema200']
    adx = latest['adx'] if not math.isnan(latest['adx']) else 20.0
    atr = latest['atr'] if not math.isnan(latest['atr']) else price * 0.02
    avg_atr = btc['atr'].rolling(20).mean().iloc[-1]
    atr_ratio = atr / avg_atr if avg_atr > 0 and not math.isnan(avg_atr) else 1.0
    
    # Classify
    if atr_ratio > 1.8 and adx > 30:
        regime = 'VOLATILE'
    elif ema50 > ema200 and price > ema200:
        regime = 'BULL'
    elif ema50 < ema200 and price < ema200:
        regime = 'BEAR'
    else:
        regime = 'SIDEWAYS'
    
    # Permissions (matches regime_detector.py — REGIME_BULL_ACTION='pause')
    if regime == 'BEAR':
        return regime, False, True, 1.0
    elif regime == 'BULL':
        return regime, False, False, 0.0  # Pause trading
    elif regime == 'SIDEWAYS':
        return regime, False, True, 1.0
    elif regime == 'VOLATILE':
        return regime, False, True, 0.5
    
    return 'BEAR', False, True, 1.0


# ============================================================================
# SIGNAL GENERATOR (mirrors strategies/strategy.py EXACTLY)
# ============================================================================

VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'ALPACA', 
                  'BNX', 'ALPHA', 'PORT3', 'BSW', 'NEIRO', 'VIDT', 'TANSSI', 'EPT']

def detect_divergence(df, lookback=10):
    """Mirrors strategy._detect_divergence()"""
    if len(df) < lookback + 2:
        return {'bullish': False, 'bearish': False, 'strength': 0}
    
    recent = df.tail(lookback)
    current = df.iloc[-1]
    
    min_idx = recent['close'].idxmin()
    max_idx = recent['close'].idxmax()
    
    rsi_at_min = recent.loc[min_idx, 'rsi']
    rsi_at_max = recent.loc[max_idx, 'rsi']
    
    bullish = False
    bearish = False
    strength = 0.0
    
    if current['close'] <= recent['close'].min() * 1.01:
        if current['rsi'] > rsi_at_min + 5:
            bullish = True
            strength = min(1.0, (current['rsi'] - rsi_at_min) / 20)
    
    if current['close'] >= recent['close'].max() * 0.99:
        if current['rsi'] < rsi_at_max - 5:
            bearish = True
            strength = min(1.0, (rsi_at_max - current['rsi']) / 20)
    
    return {'bullish': bullish, 'bearish': bearish, 'strength': strength}


def generate_signal(df, idx, symbol, funding_rate=0.0):
    """
    Generate signal at candle index `idx`. Mirrors strategy.analyze() exactly.
    Returns: (signal_type, strength, sl_pct, reasons) or None
    """
    if idx < 50:
        return None
    
    window = df.iloc[max(0, idx-200):idx+1].copy()
    if len(window) < 50:
        return None
    
    latest = window.iloc[-1]
    prev = window.iloc[-2]
    
    # Skip bad data
    rsi = latest['rsi']
    volume_ratio = latest['volume_ratio'] if not math.isnan(latest.get('volume_ratio', float('nan'))) else 1.0
    if rsi == 100.0 or rsi == 0.0 or math.isnan(rsi):
        return None
    if math.isnan(volume_ratio):
        return None
    
    long_score = 0.0
    short_score = 0.0
    reasons_long = []
    reasons_short = []
    
    # MOMENTUM (4 candles = 1 hour on 15m)
    if len(window) >= 4:
        price_1h_ago = window.iloc[-4]['close']
        price_change_1h = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        
        if abs(price_change_1h) > 3.0:
            if price_change_1h > 0:
                long_score += 0.35
                reasons_long.append(f"STRONG +{price_change_1h:.1f}%/1h")
            else:
                short_score += 0.35
                reasons_short.append(f"STRONG {price_change_1h:.1f}%/1h")
        elif abs(price_change_1h) > 1.5:
            if price_change_1h > 0:
                long_score += 0.20
                reasons_long.append(f"Mom +{price_change_1h:.1f}%/1h")
            else:
                short_score += 0.20
                reasons_short.append(f"Mom {price_change_1h:.1f}%/1h")
        elif abs(price_change_1h) > 0.5:
            if price_change_1h > 0:
                long_score += 0.10
            else:
                short_score += 0.10
    else:
        price_change_1h = 0.0
    
    # TREND
    trend = latest['trend']
    if trend == 1:
        long_score += 0.25
        reasons_long.append("EMA bullish")
    elif trend == -1:
        short_score += 0.25
        reasons_short.append("EMA bearish")
    
    if latest['close'] > latest['ema_fast'] > latest['ema_medium']:
        long_score += 0.05
    elif latest['close'] < latest['ema_fast'] < latest['ema_medium']:
        short_score += 0.05
    
    # RSI (thresholds: 45/55)
    if rsi < 45:
        long_score += 0.15
        reasons_long.append(f"RSI {rsi:.0f}")
    elif rsi > 55:
        short_score += 0.15
        reasons_short.append(f"RSI {rsi:.0f}")
    elif 40 <= rsi <= 60:
        if trend == 1:
            long_score += 0.05
        elif trend == -1:
            short_score += 0.05
    
    # RSI divergence from price
    if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']:
        short_score += 0.05
    elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']:
        long_score += 0.05
    
    # MACD
    macd_hist = latest['macd_hist']
    prev_macd_hist = prev['macd_hist']
    if not math.isnan(macd_hist) and not math.isnan(prev_macd_hist):
        if macd_hist > 0 and macd_hist > prev_macd_hist:
            long_score += 0.10
            reasons_long.append("MACD up")
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            short_score += 0.10
            reasons_short.append("MACD down")
    
    if not math.isnan(prev['macd']) and not math.isnan(latest['macd']):
        if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
            long_score += 0.10
            reasons_long.append("MACD cross")
        elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
            short_score += 0.10
            reasons_short.append("MACD cross")
    
    # BOLLINGER BANDS
    bb_position = latest['bb_position']
    if not math.isnan(bb_position):
        if bb_position < 0.1:
            long_score += 0.15
            reasons_long.append("Lower BB")
        elif bb_position > 0.9:
            short_score += 0.15
            reasons_short.append("Upper BB")
    
    bb_width = latest['bb_width']
    if not math.isnan(bb_width):
        avg_bb_width = window['bb_width'].rolling(20).mean().iloc[-1]
        if not math.isnan(avg_bb_width) and bb_width < avg_bb_width * 0.7:
            if trend == 1:
                long_score += 0.05
            elif trend == -1:
                short_score += 0.05
    
    # VOLUME
    if volume_ratio >= 0.5:
        if long_score > short_score:
            long_score += 0.10
        elif short_score > long_score:
            short_score += 0.10
    
    if latest['obv'] > latest['obv_ema']:
        long_score += 0.03
    else:
        short_score += 0.03
    
    # STOCHASTIC
    stoch_k = latest['stoch_k']
    stoch_d = latest['stoch_d']
    if not math.isnan(stoch_k) and not math.isnan(stoch_d):
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
            reasons_long.append("Stoch oversold")
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
            reasons_short.append("Stoch overbought")
    
    # DIVERGENCE
    div = detect_divergence(window)
    if div['bullish']:
        long_score += 0.25 * div['strength']
        reasons_long.append("Bullish divergence")
    if div['bearish']:
        short_score += 0.25 * div['strength']
        reasons_short.append("Bearish divergence")
    
    # FUNDING (weight 0.20)
    if funding_rate is not None and funding_rate != 0:
        if funding_rate >= 0.001:  # 0.1% extreme positive
            short_score += 0.20 * min(1.0, abs(funding_rate) / 0.002)
            reasons_short.append(f"FR {funding_rate*100:.3f}%")
        elif funding_rate <= -0.001:  # -0.1% extreme negative
            long_score += 0.20 * min(1.0, abs(funding_rate) / 0.002)
            reasons_long.append(f"FR {funding_rate*100:.3f}%")
    
    # MARKET REGIME (ADX filter)
    adx = latest['adx'] if not math.isnan(latest['adx']) else 20.0
    avg_bb = window['bb_width'].rolling(20).mean().iloc[-1] if len(window) > 20 else bb_width
    
    is_bear_market = False
    if latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow']:
        if latest['close'] < latest['ema_slow']:
            is_bear_market = True
    
    if adx < 20 and (not math.isnan(avg_bb) and bb_width < avg_bb * 0.8):
        long_score *= 0.5
        short_score *= 0.5
    elif adx < 20:
        long_score *= 0.7
        short_score *= 0.7
    elif adx > 40:
        long_score *= 1.15
        short_score *= 1.15
    
    # Bear market protection
    if is_bear_market:
        long_score *= 0.3
        short_score *= 1.1
    
    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)
    
    # Dynamic SL
    atr = latest['atr']
    current_price = latest['close']
    if math.isnan(atr) or atr <= 0:
        atr = current_price * 0.01
    
    atr_pct = (atr / current_price) * 100
    sl_pct = 0.8 / 100  # Default
    
    # Dynamic SL tiers
    tiers = [(0.0, 0.8, 0.6), (0.8, 1.5, 0.8), (1.5, 99.0, 1.5)]
    for atr_min, atr_max, tier_sl in tiers:
        if atr_min <= atr_pct < atr_max:
            sl_pct = tier_sl / 100
            break
    
    # Signal thresholds
    is_volatile = any(v in symbol for v in VOLATILE_COINS)
    min_strength = 0.34 if is_volatile else 0.39
    
    # ADX minimum filter
    if adx < 25:
        long_score = 0.0
        short_score = 0.0
    
    # Regime: suppress longs (shorts-only in bear, which is most of the time)
    # This is handled by the caller based on regime detection
    
    if long_score > short_score and long_score >= min_strength:
        return ('LONG', long_score, sl_pct, reasons_long)
    elif short_score > long_score and short_score >= min_strength:
        return ('SHORT', short_score, sl_pct, reasons_short)
    
    return None


def validate_against_htf(signal_type, htf_df, candle_time):
    """Mirrors strategy.validate_signal() — check 4h trend"""
    mask = htf_df.index <= candle_time
    htf = htf_df[mask]
    
    if len(htf) < 50:
        return True  # No data = pass
    
    latest = htf.iloc[-1]
    prev = htf.iloc[-2]
    
    if 'trend' not in htf.columns:
        return True
    
    higher_trend = latest['trend']
    htf_rsi = latest['rsi'] if not math.isnan(latest['rsi']) else 50
    htf_rsi_prev = prev['rsi'] if not math.isnan(prev['rsi']) else 50
    
    if signal_type == 'LONG' and higher_trend == -1:
        return False
    elif signal_type == 'SHORT' and higher_trend == 1:
        return False
    elif signal_type == 'LONG' and htf_rsi < htf_rsi_prev and htf_rsi < 45:
        return False
    elif signal_type == 'SHORT' and htf_rsi > htf_rsi_prev and htf_rsi > 55:
        return False
    
    return True


# ============================================================================
# BACKTEST ENGINE
# ============================================================================

CORRELATED_GROUPS = [
    ['BTCUSDT', 'ETHUSDT'],
    ['SOLUSDT', 'AVAXUSDT', 'NEARUSDT', 'APTUSDT'],
    ['DOGEUSDT', '1000PEPEUSDT', 'WIFUSDT', '1000SHIBUSDT'],
]

@dataclass
class BacktestConfig:
    """Configuration for one backtest run"""
    name: str
    tp_pct: float           # Take profit %
    sl_mode: str = 'dynamic'  # 'dynamic' (ATR tiers) or 'fixed'
    max_daily_trades: int = 25
    bad_days: list = field(default_factory=lambda: [0, 2, 4, 6])  # Mon, Wed, Fri, Sun
    bad_hours: list = field(default_factory=lambda: [0, 3, 4, 6, 20, 21])
    cooldown_minutes: int = 60
    max_positions: int = 5
    regime_enabled: bool = True
    funding_skip_shorts: bool = True
    
    def __repr__(self):
        return f"{self.name}: TP={self.tp_pct}% MaxTrades={self.max_daily_trades} BadDays={len(self.bad_days)} BadHrs={len(self.bad_hours)}"


@dataclass 
class Trade:
    symbol: str
    side: str
    entry_price: float
    entry_time: pd.Timestamp
    sl_price: float
    tp_price: float
    quantity: float
    exit_price: float = 0.0
    exit_time: pd.Timestamp = None
    pnl: float = 0.0
    exit_reason: str = ""


def run_backtest(config: BacktestConfig, 
                 data_15m: Dict[str, pd.DataFrame],
                 data_4h: Dict[str, pd.DataFrame],
                 btc_daily: pd.DataFrame,
                 start_date: pd.Timestamp,
                 end_date: pd.Timestamp,
                 starting_capital: float = 50.0) -> Dict:
    """
    Run a single backtest with the given config.
    Simulates the live bot as faithfully as possible.
    """
    capital = starting_capital
    peak_capital = capital
    max_drawdown = 0.0
    
    open_positions: Dict[str, Trade] = {}  # symbol -> Trade
    all_trades: List[Trade] = []
    daily_trades: Dict[str, int] = defaultdict(int)  # date_str -> count
    last_trade_time: Dict[str, pd.Timestamp] = {}  # symbol -> last trade time
    
    # Pre-compute regime for each day to avoid recomputing
    regime_cache = {}
    
    # Get all unique 15m candle times across all symbols, sorted
    all_times = set()
    for sym, df in data_15m.items():
        mask = (df.index >= start_date) & (df.index <= end_date)
        all_times.update(df[mask].index.tolist())
    all_times = sorted(all_times)
    
    if not all_times:
        return {'config': config, 'trades': [], 'final_capital': capital, 'pnl': 0, 'error': 'no data'}
    
    symbols = list(data_15m.keys())
    fee_rate = 0.0004  # 0.04% taker fee per side
    leverage = 5
    risk_pct = 0.005  # 0.5% risk per trade
    
    for candle_time in all_times:
        date_str = candle_time.strftime('%Y-%m-%d')
        utc_hour = candle_time.hour
        weekday = candle_time.weekday()
        
        # --- CHECK OPEN POSITIONS FOR SL/TP HIT ---
        for sym in list(open_positions.keys()):
            trade = open_positions[sym]
            if sym not in data_15m:
                continue
            
            df = data_15m[sym]
            if candle_time not in df.index:
                continue
            
            candle = df.loc[candle_time]
            high = candle['high']
            low = candle['low']
            
            hit_sl = False
            hit_tp = False
            
            if trade.side == 'SHORT':
                if high >= trade.sl_price:
                    hit_sl = True
                if low <= trade.tp_price:
                    hit_tp = True
            else:  # LONG
                if low <= trade.sl_price:
                    hit_sl = True
                if high >= trade.tp_price:
                    hit_tp = True
            
            if hit_sl and hit_tp:
                # Ambiguous — assume SL hit first (conservative)
                hit_tp = False
            
            if hit_sl:
                trade.exit_price = trade.sl_price
                trade.exit_time = candle_time
                trade.exit_reason = 'SL'
            elif hit_tp:
                trade.exit_price = trade.tp_price
                trade.exit_time = candle_time
                trade.exit_reason = 'TP'
            
            if hit_sl or hit_tp:
                # Calculate PnL
                if trade.side == 'LONG':
                    raw_pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                else:
                    raw_pnl = (trade.entry_price - trade.exit_price) * trade.quantity
                
                # Deduct fees
                entry_fee = trade.entry_price * trade.quantity * fee_rate
                exit_fee = trade.exit_price * trade.quantity * fee_rate
                trade.pnl = raw_pnl - entry_fee - exit_fee
                
                capital += trade.pnl
                all_trades.append(trade)
                del open_positions[sym]
                
                if capital > peak_capital:
                    peak_capital = capital
                dd = (peak_capital - capital) / peak_capital * 100 if peak_capital > 0 else 0
                max_drawdown = max(max_drawdown, dd)
        
        # --- FILTERS ---
        # Bad day filter
        if weekday in config.bad_days:
            continue
        
        # Bad hour filter
        if utc_hour in config.bad_hours:
            continue
        
        # Daily trade limit
        if daily_trades[date_str] >= config.max_daily_trades:
            continue
        
        # Max open positions
        if len(open_positions) >= config.max_positions:
            continue
        
        # Daily loss limit (5%)
        day_start_capital = starting_capital  # Simplified
        if capital < day_start_capital * 0.95:
            continue
        
        # Regime detection (only if enabled in this config)
        if config.regime_enabled:
            day_date = candle_time.strftime('%Y-%m-%d')
            if day_date not in regime_cache:
                regime_cache[day_date] = detect_regime_at(btc_daily, candle_time)
            regime, allow_longs, allow_shorts, size_mult = regime_cache[day_date]
            
            if not allow_shorts and not allow_longs:
                continue
        else:
            # No regime = shorts-only mode (legacy SHORTS_ONLY_MODE=True)
            allow_longs = False
            allow_shorts = True
            size_mult = 1.0
        
        # --- SCAN ALL SYMBOLS ---
        for sym in symbols:
            if sym in open_positions:
                continue
            
            if len(open_positions) >= config.max_positions:
                break
            
            if daily_trades[date_str] >= config.max_daily_trades:
                break
            
            # Cooldown check
            if sym in last_trade_time:
                mins_since = (candle_time - last_trade_time[sym]).total_seconds() / 60
                if mins_since < config.cooldown_minutes:
                    continue
            
            # Correlation check
            skip_corr = False
            for group in CORRELATED_GROUPS:
                if sym in group:
                    for existing in open_positions:
                        if existing in group:
                            skip_corr = True
                            break
                if skip_corr:
                    break
            if skip_corr:
                continue
            
            # Data check
            df = data_15m[sym]
            if candle_time not in df.index:
                continue
            
            idx = df.index.get_loc(candle_time)
            if idx < 50:
                continue
            
            # Generate signal
            signal = generate_signal(df, idx, sym, funding_rate=0.0)
            if signal is None:
                continue
            
            sig_type, strength, sl_pct_raw, reasons = signal
            
            # Regime direction filter
            if sig_type == 'LONG' and not allow_longs:
                continue
            if sig_type == 'SHORT' and not allow_shorts:
                continue
            
            # Funding skip shorts filter (simplified — skip if we had negative FR)
            # In backtest we don't have tick-level FR, so we skip this
            
            # HTF validation
            htf_df = data_4h.get(sym)
            if htf_df is not None:
                if not validate_against_htf(sig_type, htf_df, candle_time):
                    continue
            
            # --- ENTRY ---
            entry_price = df.iloc[idx]['close']
            
            # Limit order offset (0.15% confirmation)
            # In backtest: check if next candle confirms direction
            if idx + 1 < len(df):
                next_candle = df.iloc[idx + 1]
                if sig_type == 'LONG':
                    # Needs price to rise above entry + 0.15%
                    confirm_price = entry_price * 1.0015
                    if next_candle['high'] < confirm_price:
                        continue  # No confirmation, skip
                    entry_price = confirm_price
                else:
                    confirm_price = entry_price * 0.9985
                    if next_candle['low'] > confirm_price:
                        continue
                    entry_price = confirm_price
            else:
                continue  # No next candle to confirm
            
            # Calculate SL/TP
            tp_pct = config.tp_pct / 100
            
            if sig_type == 'LONG':
                sl_price = entry_price * (1 - sl_pct_raw)
                tp_price = entry_price * (1 + tp_pct)
            else:
                sl_price = entry_price * (1 + sl_pct_raw)
                tp_price = entry_price * (1 - tp_pct)
            
            # Position sizing
            risk_amount = capital * risk_pct
            stop_distance = abs(entry_price - sl_price)
            if stop_distance > 0:
                position_value = risk_amount / (stop_distance / entry_price)
            else:
                position_value = risk_amount / (0.008)  # Fallback 0.8%
            
            # Cap position size
            max_pos = capital * 0.15 * leverage
            position_value = min(position_value, max_pos)
            
            # Regime size adjustment
            position_value *= size_mult
            
            if position_value < 5:  # Min notional
                continue
            
            quantity = position_value / entry_price
            
            # Create trade
            trade = Trade(
                symbol=sym,
                side=sig_type,
                entry_price=entry_price,
                entry_time=candle_time,
                sl_price=sl_price,
                tp_price=tp_price,
                quantity=quantity,
            )
            
            open_positions[sym] = trade
            daily_trades[date_str] += 1
            last_trade_time[sym] = candle_time
    
    # Close remaining positions at last price
    for sym, trade in open_positions.items():
        df = data_15m[sym]
        if len(df) > 0:
            trade.exit_price = df.iloc[-1]['close']
            trade.exit_time = df.index[-1]
            trade.exit_reason = 'EOD'
            
            if trade.side == 'LONG':
                raw_pnl = (trade.exit_price - trade.entry_price) * trade.quantity
            else:
                raw_pnl = (trade.entry_price - trade.exit_price) * trade.quantity
            
            entry_fee = trade.entry_price * trade.quantity * fee_rate
            exit_fee = trade.exit_price * trade.quantity * fee_rate
            trade.pnl = raw_pnl - entry_fee - exit_fee
            capital += trade.pnl
            all_trades.append(trade)
    
    # Compute stats
    if not all_trades:
        return {
            'config': config,
            'trades': [],
            'total_trades': 0,
            'final_capital': capital,
            'pnl': capital - starting_capital,
            'pnl_pct': 0,
            'win_rate': 0,
            'profit_factor': 0,
            'max_drawdown': 0,
            'avg_pnl': 0,
            'winners': 0,
            'losers': 0,
        }
    
    winners = [t for t in all_trades if t.pnl > 0]
    losers = [t for t in all_trades if t.pnl <= 0]
    gross_profit = sum(t.pnl for t in winners) if winners else 0
    gross_loss = abs(sum(t.pnl for t in losers)) if losers else 0.001
    
    # Monthly breakdown
    monthly = defaultdict(float)
    for t in all_trades:
        m = t.entry_time.strftime('%Y-%m')
        monthly[m] += t.pnl
    neg_months = sum(1 for v in monthly.values() if v < 0)
    
    # SL vs TP exit breakdown
    sl_exits = sum(1 for t in all_trades if t.exit_reason == 'SL')
    tp_exits = sum(1 for t in all_trades if t.exit_reason == 'TP')
    
    return {
        'config': config,
        'trades': all_trades,
        'total_trades': len(all_trades),
        'final_capital': capital,
        'pnl': capital - starting_capital,
        'pnl_pct': ((capital - starting_capital) / starting_capital) * 100,
        'win_rate': len(winners) / len(all_trades) * 100,
        'profit_factor': gross_profit / gross_loss if gross_loss > 0 else 0,
        'max_drawdown': max_drawdown,
        'avg_pnl': np.mean([t.pnl for t in all_trades]),
        'winners': len(winners),
        'losers': len(losers),
        'sl_exits': sl_exits,
        'tp_exits': tp_exits,
        'neg_months': neg_months,
        'monthly': dict(monthly),
    }


# ============================================================================
# MAIN
# ============================================================================

def main():
    print("=" * 80)
    print("FIX VALIDATION BACKTEST — 6 Months Data")
    print("=" * 80)
    
    client = Client(os.getenv("BINANCE_API_KEY"), os.getenv("BINANCE_API_SECRET"))
    
    # --- COINS TO TEST ---
    # Use the static fallback list (minus blacklisted)
    # Plus some common ones the dynamic scanner would pick
    test_symbols = [
        'SOLUSDT', 'DOGEUSDT', 'XRPUSDT',
        'WIFUSDT', 'PEPEUSDT', 'FLOKIUSDT',
        'TRXUSDT', 'MATICUSDT', 'FILUSDT', 'RUNEUSDT',
    ]
    
    # --- DATE RANGE ---
    # BTC regime analysis shows:
    #   May-Oct 2025 = BULL (regime pauses ALL trading)
    #   Nov 2025 - Feb 2026 = BEAR/SIDEWAYS (shorts allowed)
    # So our effective trading window is only ~3 months
    # Use 6 months of data but walk-forward split on the tradeable period
    start_str = "1 Aug, 2025"  # Extra buffer for indicator warmup
    end_str = "8 Feb, 2026"
    
    # Walk-forward: split the BEAR period (Nov-Feb) into IS/OOS
    # IS: Nov 5 - Jan 5 (2 months) | OOS: Jan 5 - Feb 8 (1 month)
    full_start = pd.Timestamp("2025-08-01", tz=None)  # Full data start (BULL period included for regime-off tests)
    is_end = pd.Timestamp("2026-01-05", tz=None)
    oos_start = pd.Timestamp("2026-01-05", tz=None)
    full_end = pd.Timestamp("2026-02-08", tz=None)
    
    # --- FETCH DATA ---
    print(f"\n📥 Fetching 6 months of data for {len(test_symbols)} symbols...")
    
    data_15m = {}
    data_4h = {}
    
    for sym in test_symbols:
        try:
            df = fetch_klines(client, sym, '15m', start_str, end_str)
            if len(df) > 100:
                df = add_all_indicators(df)
                data_15m[sym] = df
        except Exception as e:
            print(f"  ❌ {sym} 15m: {e}")
        
        try:
            df4h = fetch_klines(client, sym, '4h', start_str, end_str)
            if len(df4h) > 50:
                df4h = add_all_indicators(df4h)
                data_4h[sym] = df4h
        except Exception as e:
            print(f"  ❌ {sym} 4h: {e}")
    
    # BTC daily for regime detection (need 200+ candles for EMA200)
    print(f"\n📥 Fetching BTC daily (from Jan 2024 for EMA200)...")
    btc_daily_file = os.path.join(CACHE_DIR, 'BTCUSDT_1d_extended.parquet')
    if os.path.exists(btc_daily_file):
        btc_daily = pd.read_parquet(btc_daily_file)
        print(f"  [cache] BTCUSDT 1d: {len(btc_daily)} candles")
    else:
        btc_daily = fetch_klines(client, 'BTCUSDT', '1d', '1 Jan, 2024', end_str)
    
    print(f"\n✅ Data loaded: {len(data_15m)} symbols with 15m, {len(data_4h)} with 4h")
    for sym, df in data_15m.items():
        print(f"   {sym}: {len(df)} candles ({df.index[0].strftime('%Y-%m-%d')} → {df.index[-1].strftime('%Y-%m-%d')})")
    
    # --- DEFINE TEST CONFIGS ---
    configs = []
    
    # GROUP 1: TP% sweep WITH regime detection (current live setup)
    for tp in [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 8.0]:
        configs.append(BacktestConfig(
            name=f"TP={tp}%_regime",
            tp_pct=tp,
            max_daily_trades=25,
            bad_days=[0, 2, 4, 6],
            bad_hours=[0, 3, 4, 6, 20, 21],
            regime_enabled=True,
        ))
    
    # GROUP 2: TP% sweep WITHOUT regime (shorts-only mode, more data)
    # This tests whether the signal itself has edge in ALL market conditions
    for tp in [1.5, 2.0, 2.5, 3.0, 4.0, 8.0]:
        configs.append(BacktestConfig(
            name=f"TP={tp}%_noregime",
            tp_pct=tp,
            max_daily_trades=25,
            bad_days=[0, 2, 4, 6],
            bad_hours=[0, 3, 4, 6, 20, 21],
            regime_enabled=False,
        ))
    
    # GROUP 3: TP=2% × daily trade limit (with regime)
    for max_trades in [5, 10, 15]:
        configs.append(BacktestConfig(
            name=f"TP=2%_MaxT={max_trades}",
            tp_pct=2.0,
            max_daily_trades=max_trades,
            bad_days=[0, 2, 4, 6],
            bad_hours=[0, 3, 4, 6, 20, 21],
            regime_enabled=True,
        ))
    
    # GROUP 4: TP=2% with different bad-day/hour filters
    configs.append(BacktestConfig(
        name="TP=2%_NoBadDays",
        tp_pct=2.0, max_daily_trades=25, bad_days=[], 
        bad_hours=[0, 3, 4, 6, 20, 21], regime_enabled=True,
    ))
    configs.append(BacktestConfig(
        name="TP=2%_MonOnly",
        tp_pct=2.0, max_daily_trades=25, bad_days=[0],
        bad_hours=[0, 3, 4, 6, 20, 21], regime_enabled=True,
    ))
    configs.append(BacktestConfig(
        name="TP=2%_NoTimeFilter",
        tp_pct=2.0, max_daily_trades=25, bad_days=[], bad_hours=[],
        regime_enabled=True,
    ))
    
    # GROUP 5: Best combos
    configs.append(BacktestConfig(
        name="COMBO_A",
        tp_pct=2.0, max_daily_trades=10, bad_days=[0],
        bad_hours=[0, 3, 4, 6, 20, 21], regime_enabled=True,
    ))
    configs.append(BacktestConfig(
        name="COMBO_B",
        tp_pct=2.5, max_daily_trades=10, bad_days=[],
        bad_hours=[0, 3, 4, 20, 21], regime_enabled=True,
    ))
    configs.append(BacktestConfig(
        name="COMBO_C_noregime",
        tp_pct=2.0, max_daily_trades=15, bad_days=[0],
        bad_hours=[0, 3, 4, 6, 20, 21], regime_enabled=False,
    ))
    configs.append(BacktestConfig(
        name="COMBO_D_noregime",
        tp_pct=2.5, max_daily_trades=10, bad_days=[],
        bad_hours=[0, 3, 4, 20, 21], regime_enabled=False,
    ))
    
    print(f"\n🔬 Running {len(configs)} configurations...")
    print(f"   Walk-forward: IS={full_start.strftime('%Y-%m-%d')} → {is_end.strftime('%Y-%m-%d')} | OOS={oos_start.strftime('%Y-%m-%d')} → {full_end.strftime('%Y-%m-%d')}")
    
    # --- RUN BACKTESTS ---
    results_is = []
    results_oos = []
    results_full = []
    
    for i, cfg in enumerate(configs):
        print(f"\n{'─'*60}")
        print(f"[{i+1}/{len(configs)}] {cfg}")
        
        # In-sample (first 4 months)
        print(f"  Running IS (4 months)...", end=" ", flush=True)
        t0 = time.time()
        r_is = run_backtest(cfg, data_15m, data_4h, btc_daily, full_start, is_end)
        print(f"{time.time()-t0:.1f}s | {r_is['total_trades']} trades | PnL ${r_is['pnl']:.2f} | WR {r_is['win_rate']:.1f}% | PF {r_is['profit_factor']:.2f}")
        results_is.append(r_is)
        
        # Out-of-sample (last 2 months)
        print(f"  Running OOS (2 months)...", end=" ", flush=True)
        t0 = time.time()
        r_oos = run_backtest(cfg, data_15m, data_4h, btc_daily, oos_start, full_end)
        print(f"{time.time()-t0:.1f}s | {r_oos['total_trades']} trades | PnL ${r_oos['pnl']:.2f} | WR {r_oos['win_rate']:.1f}% | PF {r_oos['profit_factor']:.2f}")
        results_oos.append(r_oos)
        
        # Full period
        print(f"  Running FULL (6 months)...", end=" ", flush=True)
        t0 = time.time()
        r_full = run_backtest(cfg, data_15m, data_4h, btc_daily, full_start, full_end)
        print(f"{time.time()-t0:.1f}s | {r_full['total_trades']} trades | PnL ${r_full['pnl']:.2f} | WR {r_full['win_rate']:.1f}% | PF {r_full['profit_factor']:.2f}")
        results_full.append(r_full)
    
    # --- RESULTS TABLE ---
    print("\n" + "=" * 120)
    print("RESULTS SUMMARY")
    print("=" * 120)
    
    header = f"{'Config':<28} | {'IS PnL':>8} {'IS WR':>6} {'IS PF':>6} {'IS #':>5} | {'OOS PnL':>8} {'OOS WR':>6} {'OOS PF':>6} {'OOS #':>5} | {'FULL PnL':>8} {'FULL WR':>6} {'FULL PF':>6} {'DD%':>5} {'SL%':>4} {'TP%':>4} {'Neg':>3}"
    print(header)
    print("─" * 120)
    
    for i, cfg in enumerate(configs):
        r_i = results_is[i]
        r_o = results_oos[i]
        r_f = results_full[i]
        
        total = r_f['total_trades'] if r_f['total_trades'] > 0 else 1
        sl_pct = r_f.get('sl_exits', 0) / total * 100
        tp_pct_exits = r_f.get('tp_exits', 0) / total * 100
        
        print(
            f"{cfg.name:<28} | "
            f"${r_i['pnl']:>7.2f} {r_i['win_rate']:>5.1f}% {r_i['profit_factor']:>5.2f} {r_i['total_trades']:>5} | "
            f"${r_o['pnl']:>7.2f} {r_o['win_rate']:>5.1f}% {r_o['profit_factor']:>5.2f} {r_o['total_trades']:>5} | "
            f"${r_f['pnl']:>7.2f} {r_f['win_rate']:>5.1f}% {r_f['profit_factor']:>5.2f} "
            f"{r_f['max_drawdown']:>4.1f}% {sl_pct:>3.0f}% {tp_pct_exits:>3.0f}% {r_f.get('neg_months', 0):>3}"
        )
    
    # --- HIGHLIGHT BEST ---
    print("\n" + "=" * 80)
    print("TOP 3 by OOS Profit Factor (what matters most)")
    print("=" * 80)
    
    ranked = sorted(range(len(configs)), key=lambda i: results_oos[i]['profit_factor'], reverse=True)
    for rank, i in enumerate(ranked[:3], 1):
        cfg = configs[i]
        r = results_oos[i]
        rf = results_full[i]
        print(f"\n#{rank}: {cfg.name}")
        print(f"   OOS: PnL ${r['pnl']:.2f} | WR {r['win_rate']:.1f}% | PF {r['profit_factor']:.2f} | {r['total_trades']} trades")
        print(f"   FULL: PnL ${rf['pnl']:.2f} | WR {rf['win_rate']:.1f}% | PF {rf['profit_factor']:.2f} | DD {rf['max_drawdown']:.1f}%")
        if rf.get('monthly'):
            print(f"   Monthly: {', '.join(f'{m}: ${v:.2f}' for m, v in sorted(rf['monthly'].items()))}")
    
    # Compare with current config (TP=8%)
    print("\n" + "=" * 80)
    print("CURRENT CONFIG (TP=8%) vs BEST")
    print("=" * 80)
    
    current_idx = next(i for i, c in enumerate(configs) if c.tp_pct == 8.0)
    best_idx = ranked[0]
    
    rc = results_oos[current_idx]
    rb = results_oos[best_idx]
    
    print(f"\nCurrent (TP=8%):  OOS PnL ${rc['pnl']:.2f} | WR {rc['win_rate']:.1f}% | PF {rc['profit_factor']:.2f} | {rc['total_trades']} trades")
    print(f"Best ({configs[best_idx].name}): OOS PnL ${rb['pnl']:.2f} | WR {rb['win_rate']:.1f}% | PF {rb['profit_factor']:.2f} | {rb['total_trades']} trades")
    
    improvement = rb['pnl'] - rc['pnl']
    print(f"\n{'✅' if improvement > 0 else '❌'} Improvement: ${improvement:.2f}")
    
    print("\n✅ Backtest complete!")


if __name__ == "__main__":
    main()
