#!/usr/bin/env python3
"""
Hybrid ATR Filter Test v1.0
============================
Takes v2.9.0 EXACT signal + filter chain and adds ATR-based improvements.
Tests multiple configurations to find what beats the $360.70 baseline.

Configs tested:
  A: v2.9.0 BASELINE (exact replica for validation)
  B: ATR floor filter — skip trades when ATR% < 0.5% (too calm, TP won't hit)
  C: ATR ceiling filter — skip when ATR% > 2.5% (too wild, SL whipsawed)
  D: ATR band filter — skip when ATR% < 0.5% OR > 2.5%
  E: ATR-scaled position sizing — bigger positions in moderate vol, smaller in extremes
  F: ATR + wider SL in high vol — 0.8% SL when ATR normal, 1.2% SL when ATR high
  G: ATR + tighter TP in low vol — TP 5% when ATR < 0.8%, TP 8% normal
  H: COMBO: ATR band (D) + scaled sizing (E)
  I: ATR band (D) + wider SL in high vol (F)
  J: BEST COMBO: ATR band + scaled sizing + dynamic SL

Usage:
  python test_hybrid_atr.py        # Run all configs
  python test_hybrid_atr.py A      # Run single config
  python test_hybrid_atr.py A B C  # Run specific configs
"""

import pandas as pd
import numpy as np
import os
import sys
import json
import bisect
import math
from datetime import datetime, timedelta
from collections import defaultdict

# ============================================================================
# EXACT v2.9.0 PRODUCTION SETTINGS (from backtest_v231.py)
# ============================================================================
LEVERAGE = 5
STOP_LOSS_PCT = 0.8
TAKE_PROFIT_PCT = 8.0
BREAKEVEN_ACTIVATION_PCT = 99.0
BREAKEVEN_BUFFER_PCT = 0.1
MIN_SIGNAL_STRENGTH = 0.45
MIN_SIGNAL_STRENGTH_VOLATILE = 0.40
STARTING_CAPITAL = 40.0
RISK_PER_TRADE_PCT = 0.5
MAX_POSITION_SIZE_PCT = 15
TRADING_FEE_PCT = 0.04
TRADE_COOLDOWN_MINUTES = 60
MAX_OPEN_POSITIONS = 5
MIN_ADX_THRESHOLD = 25
MIN_VOLUME_RATIO = 0.5
RSI_OVERSOLD = 45
RSI_OVERBOUGHT = 55

BAD_TRADING_HOURS = [0, 3, 4, 6, 20, 21]
BAD_TRADING_DAYS = [0, 2, 4, 6]
REGIME_DETECTION_ENABLED = True
REGIME_BULL_ACTION = 'pause'

BLACKLISTED_PAIRS = [
    "1000SHIBUSDT", "STXUSDT", "LINKUSDT", "ADAUSDT", "INJUSDT",
    "TIAUSDT", "SENTUSDT", "BTCUSDT", "ETHUSDT", "LUNAUSDT",
    "USTCUSDT", "AVAXUSDT", "RENDERUSDT", "APTUSDT", "BNBUSDT",
    "LTCUSDT", "ARBUSDT", "SEIUSDT",
    "ENAUSDT", "SUIUSDT", "FETUSDT",
    "OPUSDT", "AAVEUSDT", "TRXUSDT", "1000BONKUSDT",
    "DOTUSDT", "NEARUSDT",
]

FUNDING_SKIP_SHORTS_ENABLED = True
FUNDING_SKIP_SHORTS_THRESHOLD = -0.0001

TEST_COINS = [
    'DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT', 'WIFUSDT',
    'XRPUSDT', 'NEARUSDT', 'DOTUSDT', 'ALGOUSDT',
]
TEST_COINS = [c for c in TEST_COINS if c not in BLACKLISTED_PAIRS]

VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'ALPACA',
                  'BNX', 'ALPHA', 'PORT3', 'BSW', 'NEIRO', 'VIDT', 'TANSSI', 'EPT']


# ============================================================================
# CONFIG DEFINITIONS
# ============================================================================
CONFIGS = {
    'A': {
        'name': 'v2.9.0 BASELINE (exact)',
        'atr_min': None,          # No ATR filter
        'atr_max': None,
        'atr_scale_sizing': False,
        'dynamic_sl': False,
        'dynamic_tp': False,
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
    },
    'B': {
        'name': 'ATR floor (skip < 0.5%)',
        'atr_min': 0.5,
        'atr_max': None,
        'atr_scale_sizing': False,
        'dynamic_sl': False,
        'dynamic_tp': False,
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
    },
    'C': {
        'name': 'ATR ceiling (skip > 2.5%)',
        'atr_min': None,
        'atr_max': 2.5,
        'atr_scale_sizing': False,
        'dynamic_sl': False,
        'dynamic_tp': False,
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
    },
    'D': {
        'name': 'ATR band (0.5% - 2.5%)',
        'atr_min': 0.5,
        'atr_max': 2.5,
        'atr_scale_sizing': False,
        'dynamic_sl': False,
        'dynamic_tp': False,
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
    },
    'E': {
        'name': 'ATR-scaled sizing',
        'atr_min': None,
        'atr_max': None,
        'atr_scale_sizing': True,   # Scale position size by inverse ATR
        'dynamic_sl': False,
        'dynamic_tp': False,
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
    },
    'F': {
        'name': 'Dynamic SL (0.8% norm, 1.2% high vol)',
        'atr_min': None,
        'atr_max': None,
        'atr_scale_sizing': False,
        'dynamic_sl': True,         # Widen SL when ATR high
        'dynamic_tp': False,
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
        'sl_high_vol': 1.2,         # SL when ATR > 1.5%
        'sl_atr_threshold': 1.5,
    },
    'G': {
        'name': 'Dynamic TP (5% low vol, 8% norm)',
        'atr_min': None,
        'atr_max': None,
        'atr_scale_sizing': False,
        'dynamic_sl': False,
        'dynamic_tp': True,         # Tighter TP when ATR low
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
        'tp_low_vol': 5.0,          # TP when ATR < 0.8%
        'tp_atr_threshold': 0.8,
    },
    'H': {
        'name': 'COMBO: ATR band + scaled sizing',
        'atr_min': 0.5,
        'atr_max': 2.5,
        'atr_scale_sizing': True,
        'dynamic_sl': False,
        'dynamic_tp': False,
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
    },
    'I': {
        'name': 'COMBO: ATR band + dynamic SL',
        'atr_min': 0.5,
        'atr_max': 2.5,
        'atr_scale_sizing': False,
        'dynamic_sl': True,
        'dynamic_tp': False,
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
        'sl_high_vol': 1.2,
        'sl_atr_threshold': 1.5,
    },
    'J': {
        'name': 'FULL COMBO: band + sizing + dyn SL',
        'atr_min': 0.5,
        'atr_max': 2.5,
        'atr_scale_sizing': True,
        'dynamic_sl': True,
        'dynamic_tp': False,
        'sl_pct': STOP_LOSS_PCT,
        'tp_pct': TAKE_PROFIT_PCT,
        'sl_high_vol': 1.2,
        'sl_atr_threshold': 1.5,
    },
}


# ============================================================================
# INDICATORS (exact copy from backtest_v231.py)
# ============================================================================
def add_all_indicators(df):
    df = df.copy()
    df['ema_fast'] = df['close'].ewm(span=9, adjust=False).mean()
    df['ema_medium'] = df['close'].ewm(span=21, adjust=False).mean()
    df['ema_slow'] = df['close'].ewm(span=50, adjust=False).mean()

    df['trend'] = 0
    df.loc[(df['ema_fast'] > df['ema_medium']) & (df['ema_medium'] > df['ema_slow']), 'trend'] = 1
    df.loc[(df['ema_fast'] < df['ema_medium']) & (df['ema_medium'] < df['ema_slow']), 'trend'] = -1

    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / loss
    df['rsi'] = 100 - (100 / (1 + rs))

    exp1 = df['close'].ewm(span=12, adjust=False).mean()
    exp2 = df['close'].ewm(span=26, adjust=False).mean()
    df['macd'] = exp1 - exp2
    df['macd_signal'] = df['macd'].ewm(span=9, adjust=False).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']

    df['bb_mid'] = df['close'].rolling(20).mean()
    df['bb_std'] = df['close'].rolling(20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * df['bb_std']
    df['bb_lower'] = df['bb_mid'] - 2 * df['bb_std']
    df['bb_width'] = (df['bb_upper'] - df['bb_lower']) / df['bb_mid']
    df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])

    df['volume_ma'] = df['volume'].rolling(20).mean()
    df['volume_ratio'] = df['volume'] / df['volume_ma']

    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    df['atr_pct'] = (df['atr'] / df['close']) * 100

    plus_dm = df['high'].diff()
    minus_dm = -df['low'].diff()
    plus_dm[plus_dm < 0] = 0
    minus_dm[minus_dm < 0] = 0
    tr14 = tr.rolling(14).sum()
    plus_di = 100 * (plus_dm.rolling(14).sum() / tr14)
    minus_di = 100 * (minus_dm.rolling(14).sum() / tr14)
    dx = 100 * np.abs(plus_di - minus_di) / (plus_di + minus_di)
    df['adx'] = dx.rolling(14).mean()

    low_14 = df['low'].rolling(14).min()
    high_14 = df['high'].rolling(14).max()
    df['stoch_k'] = 100 * (df['close'] - low_14) / (high_14 - low_14)
    df['stoch_d'] = df['stoch_k'].rolling(3).mean()

    df['obv'] = (np.sign(df['close'].diff()) * df['volume']).fillna(0).cumsum()
    df['obv_ema'] = df['obv'].ewm(span=20, adjust=False).mean()

    return df


# ============================================================================
# BTC REGIME DETECTION (exact copy from backtest_v231.py)
# ============================================================================
def classify_btc_regime(btc_daily_df):
    df = btc_daily_df.copy()
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
    df['ema200'] = df['close'].ewm(span=200, adjust=False).mean()

    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    df['avg_atr'] = df['atr'].rolling(20).mean()
    df['atr_ratio'] = df['atr'] / df['avg_atr']

    plus_dm = df['high'].diff()
    minus_dm = -df['low'].diff()
    plus_dm[plus_dm < 0] = 0
    minus_dm[minus_dm < 0] = 0
    tr14 = tr.rolling(14).sum()
    plus_di = 100 * (plus_dm.rolling(14).sum() / tr14)
    minus_di = 100 * (minus_dm.rolling(14).sum() / tr14)
    dx = 100 * np.abs(plus_di - minus_di) / (plus_di + minus_di)
    df['adx'] = dx.rolling(14).mean()

    regimes = {}
    for idx in df.index:
        row = df.loc[idx]
        ema50, ema200, price = row['ema50'], row['ema200'], row['close']
        adx = row['adx'] if not pd.isna(row['adx']) else 20.0
        atr_ratio = row['atr_ratio'] if not pd.isna(row['atr_ratio']) else 1.0

        if atr_ratio > 1.8 and adx > 30:
            regime = 'VOLATILE'
        elif ema50 > ema200 and price > ema200:
            regime = 'BULL'
        elif ema50 < ema200 and price < ema200:
            regime = 'BEAR'
        else:
            regime = 'SIDEWAYS'

        if regime == 'BEAR':
            allow_longs, allow_shorts, size_mult = False, True, 1.0
        elif regime == 'BULL':
            if REGIME_BULL_ACTION == 'pause':
                allow_longs, allow_shorts, size_mult = False, False, 0.0
            elif REGIME_BULL_ACTION == 'longs_only':
                allow_longs, allow_shorts, size_mult = True, False, 0.5
            elif REGIME_BULL_ACTION == 'reduced_shorts':
                allow_longs, allow_shorts, size_mult = False, True, 0.3
            else:
                allow_longs, allow_shorts, size_mult = False, False, 0.0
        elif regime == 'SIDEWAYS':
            allow_longs, allow_shorts, size_mult = False, True, 1.0
        elif regime == 'VOLATILE':
            allow_longs, allow_shorts, size_mult = False, True, 0.5
        else:
            allow_longs, allow_shorts, size_mult = False, True, 1.0

        date_key = idx.date() if hasattr(idx, 'date') else idx
        regimes[date_key] = {
            'regime': regime, 'allow_longs': allow_longs,
            'allow_shorts': allow_shorts, 'size_multiplier': size_mult,
        }
    return regimes


def get_regime_at(regimes_dict, timestamp):
    if not regimes_dict:
        return {'regime': 'BEAR', 'allow_longs': False, 'allow_shorts': True, 'size_multiplier': 1.0}
    target_date = timestamp.date() if hasattr(timestamp, 'date') else timestamp
    available_dates = sorted(regimes_dict.keys())
    best = None
    for d in available_dates:
        if d <= target_date:
            best = d
    if best:
        return regimes_dict[best]
    return {'regime': 'BEAR', 'allow_longs': False, 'allow_shorts': True, 'size_multiplier': 1.0}


# ============================================================================
# SIGNAL GENERATION (exact copy from backtest_v231.py — v2.9.0 production)
# ============================================================================
def detect_divergence(df, lookback=10):
    if len(df) < lookback + 2:
        return {'bullish': False, 'bearish': False, 'strength': 0}
    recent = df.tail(lookback)
    current = df.iloc[-1]
    min_idx = recent['close'].idxmin()
    max_idx = recent['close'].idxmax()
    rsi_at_min = recent.loc[min_idx, 'rsi']
    rsi_at_max = recent.loc[max_idx, 'rsi']
    bullish = bearish = False
    strength = 0.0
    if not pd.isna(rsi_at_min) and not pd.isna(current['rsi']):
        if current['close'] <= recent['close'].min() * 1.01:
            if current['rsi'] > rsi_at_min + 5:
                bullish = True
                strength = min(1.0, (current['rsi'] - rsi_at_min) / 20)
    if not pd.isna(rsi_at_max) and not pd.isna(current['rsi']):
        if current['close'] >= recent['close'].max() * 0.99:
            if current['rsi'] < rsi_at_max - 5:
                bearish = True
                strength = min(1.0, (rsi_at_max - current['rsi']) / 20)
    return {'bullish': bullish, 'bearish': bearish, 'strength': strength}


def validate_htf(signal_type, signal_strength, df_htf):
    if df_htf is None or len(df_htf) < 50:
        return True, None
    htf_latest = df_htf.iloc[-1]
    htf_prev = df_htf.iloc[-2]
    higher_trend = htf_latest['trend']
    htf_rsi = htf_latest['rsi']
    htf_rsi_prev = htf_prev['rsi']
    if pd.isna(htf_rsi) or pd.isna(htf_rsi_prev):
        return True, None
    if signal_type == 'LONG':
        if higher_trend == -1:
            return False, "HTF downtrend"
        if htf_rsi < htf_rsi_prev and htf_rsi < 45:
            return False, f"Declining RSI ({htf_rsi:.1f})"
    elif signal_type == 'SHORT':
        if higher_trend == 1:
            return False, "HTF uptrend"
        if htf_rsi > htf_rsi_prev and htf_rsi > 55:
            return False, f"Rising RSI ({htf_rsi:.1f})"
    return True, None


def generate_signal(df, symbol):
    """EXACT replica of MultiFactorStrategy.analyze() from production"""
    if len(df) < 50:
        return None, 0, 0

    latest = df.iloc[-1]
    prev = df.iloc[-2]

    long_score = 0.0
    short_score = 0.0
    volume_ratio = latest['volume_ratio'] if not pd.isna(latest.get('volume_ratio', np.nan)) else 1.0

    # MOMENTUM
    if len(df) >= 4:
        price_1h_ago = df.iloc[-4]['close']
        price_change_1h = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        if abs(price_change_1h) > 3.0:
            if price_change_1h > 0: long_score += 0.35
            else: short_score += 0.35
        elif abs(price_change_1h) > 1.5:
            if price_change_1h > 0: long_score += 0.20
            else: short_score += 0.20
        elif abs(price_change_1h) > 0.5:
            if price_change_1h > 0: long_score += 0.10
            else: short_score += 0.10

    # TREND
    trend = latest['trend']
    if trend == 1: long_score += 0.25
    elif trend == -1: short_score += 0.25
    if latest['close'] > latest['ema_fast'] > latest['ema_medium']: long_score += 0.05
    elif latest['close'] < latest['ema_fast'] < latest['ema_medium']: short_score += 0.05

    # RSI
    rsi = latest['rsi']
    if not pd.isna(rsi):
        if rsi < RSI_OVERSOLD: long_score += 0.15
        elif rsi > RSI_OVERBOUGHT: short_score += 0.15
        elif 40 <= rsi <= 60:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05

    # RSI divergence
    if not pd.isna(rsi) and not pd.isna(prev.get('rsi', np.nan)):
        if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']: short_score += 0.05
        elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']: long_score += 0.05

    # MACD
    macd_hist = latest['macd_hist']
    prev_macd_hist = prev['macd_hist']
    if not pd.isna(macd_hist) and not pd.isna(prev_macd_hist):
        if macd_hist > 0 and macd_hist > prev_macd_hist: long_score += 0.10
        elif macd_hist < 0 and macd_hist < prev_macd_hist: short_score += 0.10
        if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
            long_score += 0.10
        elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
            short_score += 0.10

    # BOLLINGER BANDS
    bb_position = latest.get('bb_position', np.nan)
    if not pd.isna(bb_position):
        if bb_position < 0.1: long_score += 0.15
        elif bb_position > 0.9: short_score += 0.15

    bb_width = latest.get('bb_width', np.nan)
    if not pd.isna(bb_width) and len(df) > 20:
        avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1]
        if not pd.isna(avg_bb_width) and bb_width < avg_bb_width * 0.7:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05

    # VOLUME
    if volume_ratio >= MIN_VOLUME_RATIO:
        if long_score > short_score: long_score += 0.10
        elif short_score > long_score: short_score += 0.10

    obv = latest.get('obv', np.nan)
    obv_ema = latest.get('obv_ema', np.nan)
    if not pd.isna(obv) and not pd.isna(obv_ema):
        if obv > obv_ema: long_score += 0.03
        else: short_score += 0.03

    # STOCHASTIC
    stoch_k = latest.get('stoch_k', np.nan)
    stoch_d = latest.get('stoch_d', np.nan)
    if not pd.isna(stoch_k) and not pd.isna(stoch_d):
        if stoch_k < 20 and stoch_k > stoch_d: long_score += 0.10
        elif stoch_k > 80 and stoch_k < stoch_d: short_score += 0.10

    # DIVERGENCE
    divergence = detect_divergence(df)
    if divergence['bullish']: long_score += 0.25 * divergence['strength']
    if divergence['bearish']: short_score += 0.25 * divergence['strength']

    # ADX modifiers
    adx = latest['adx'] if not pd.isna(latest.get('adx', np.nan)) else 25
    bb_width_val = latest.get('bb_width', 0.02) if not pd.isna(latest.get('bb_width', np.nan)) else 0.02
    avg_bb_w = df['bb_width'].rolling(20).mean().iloc[-1] if len(df) > 20 else bb_width_val
    if adx < 20 and bb_width_val < avg_bb_w * 0.8:
        long_score *= 0.5
        short_score *= 0.5
    elif adx < 20:
        long_score *= 0.7
        short_score *= 0.7
    elif adx > 40:
        long_score *= 1.15
        short_score *= 1.15

    # BEAR MARKET PROTECTION
    if latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow']:
        if latest['close'] < latest['ema_slow']:
            long_score *= 0.3
            short_score *= 1.1

    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)

    # ADX MINIMUM FILTER
    if MIN_ADX_THRESHOLD > 0 and adx < MIN_ADX_THRESHOLD:
        long_score = 0.0
        short_score = 0.0

    # Dynamic threshold for volatile coins
    is_volatile = any(v in symbol for v in VOLATILE_COINS)
    min_strength = MIN_SIGNAL_STRENGTH_VOLATILE if is_volatile else MIN_SIGNAL_STRENGTH

    if long_score > short_score and long_score >= min_strength:
        return 'LONG', long_score, latest['close']
    elif short_score > long_score and short_score >= min_strength:
        return 'SHORT', short_score, latest['close']
    return None, max(long_score, short_score), latest['close']


# ============================================================================
# SIMULATION ENGINE
# ============================================================================
def run_config(config_key, config, coin_data, regimes, funding_data, test_times, days):
    """Run one configuration"""
    print(f"\n  [{config_key}] {config['name']}")
    
    all_trades = []
    open_positions = []
    cooldowns = {}
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0
    equity_curve = []
    
    stats = {
        'total_signals': 0, 'blocked_regime': 0, 'blocked_blacklist': 0,
        'blocked_hours': 0, 'blocked_days': 0, 'blocked_cooldown': 0,
        'blocked_direction': 0, 'blocked_htf': 0, 'blocked_funding': 0,
        'blocked_atr': 0, 'passed': 0,
    }
    
    for step, current_time in enumerate(test_times):
        if step % 10000 == 0 and step > 0:
            pnl = sum(t['pnl'] for t in all_trades)
            print(f"      Step {step}/{len(test_times)}: {len(all_trades)} trades, ${pnl:+.2f}")
        
        # ---- Check exits ----
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            if sym not in coin_data or current_time not in coin_data[sym]['15m'].index:
                continue
            candle = coin_data[sym]['15m'].loc[current_time]
            
            exit_price = None
            exit_reason = None
            
            if pos['side'] == 'LONG':
                if candle['low'] <= pos['stop_loss']:
                    exit_price, exit_reason = pos['stop_loss'], 'SL'
                elif candle['high'] >= pos['take_profit']:
                    exit_price, exit_reason = pos['take_profit'], 'TP'
            else:
                if candle['high'] >= pos['stop_loss']:
                    exit_price, exit_reason = pos['stop_loss'], 'SL'
                elif candle['low'] <= pos['take_profit']:
                    exit_price, exit_reason = pos['take_profit'], 'TP'
            
            if exit_price:
                if pos['side'] == 'LONG':
                    pnl_pct = ((exit_price - pos['entry_price']) / pos['entry_price']) * 100
                else:
                    pnl_pct = ((pos['entry_price'] - exit_price) / pos['entry_price']) * 100
                
                fee_cost = pos['position_value'] * (TRADING_FEE_PCT / 100) * 2
                pnl = pos['position_value'] * (pnl_pct / 100) - fee_cost
                margin = pos['position_value'] / LEVERAGE
                pnl_pct_display = (pnl / margin) * 100 if margin > 0 else 0
                
                trade = {
                    'symbol': sym, 'side': pos['side'],
                    'entry_price': pos['entry_price'], 'exit_price': exit_price,
                    'entry_time': pos['entry_time'], 'exit_time': current_time,
                    'exit_reason': exit_reason, 'pnl': pnl, 'pnl_pct': pnl_pct_display,
                    'position_value': pos['position_value'],
                }
                all_trades.append(trade)
                capital += pnl
                cooldowns[sym] = current_time
                positions_to_close.append(pos)
        
        for pos in positions_to_close:
            open_positions.remove(pos)
        
        # Track equity
        if step % 96 == 0:
            equity_curve.append({'time': current_time, 'equity': capital})
            if capital > peak_capital: peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown: max_drawdown = dd
        
        # ---- New entries ----
        if len(open_positions) >= MAX_OPEN_POSITIONS or capital <= 0:
            continue
        
        regime_info = get_regime_at(regimes, current_time)
        
        for symbol in coin_data:
            if len(open_positions) >= MAX_OPEN_POSITIONS:
                break
            if any(p['symbol'] == symbol for p in open_positions):
                continue
            
            df_15m = coin_data[symbol]['15m']
            if current_time not in df_15m.index:
                continue
            
            loc = df_15m.index.get_loc(current_time)
            if loc < 50:
                continue
            window = df_15m.iloc[max(0, loc - 100):loc + 1]
            
            signal, strength, price = generate_signal(window, symbol)
            if signal is None:
                continue
            
            stats['total_signals'] += 1
            
            # ---- FULL FILTER CHAIN (exact v2.9.0) ----
            
            # 1. Blacklist
            if symbol in BLACKLISTED_PAIRS:
                stats['blocked_blacklist'] += 1
                continue
            
            # 2. Bad hours
            if current_time.hour in BAD_TRADING_HOURS:
                stats['blocked_hours'] += 1
                continue
            
            # 3. Bad days
            if current_time.weekday() in BAD_TRADING_DAYS:
                stats['blocked_days'] += 1
                continue
            
            # 4. Cooldown
            if symbol in cooldowns:
                mins = (current_time - cooldowns[symbol]).total_seconds() / 60
                if mins < TRADE_COOLDOWN_MINUTES:
                    stats['blocked_cooldown'] += 1
                    continue
            
            # 5. Direction
            if signal == 'LONG' and not regime_info['allow_longs']:
                stats['blocked_direction'] += 1
                continue
            if signal == 'SHORT' and not regime_info['allow_shorts']:
                stats['blocked_direction'] += 1
                continue
            
            # 5b. Funding rate filter
            if FUNDING_SKIP_SHORTS_ENABLED and signal == 'SHORT' and symbol in funding_data:
                fr_list = funding_data[symbol]
                idx = bisect.bisect_right(fr_list, (current_time,)) - 1
                if idx >= 0:
                    current_fr = fr_list[idx][1]
                    if current_fr < FUNDING_SKIP_SHORTS_THRESHOLD:
                        stats['blocked_funding'] += 1
                        continue
            
            # 6. Regime paused
            if regime_info['size_multiplier'] <= 0:
                stats['blocked_regime'] += 1
                continue
            
            # 7. HTF validation
            df_1h = coin_data[symbol].get('1h')
            if df_1h is not None and len(df_1h) > 50:
                htf_before = df_1h[df_1h.index <= current_time].tail(50)
                if len(htf_before) >= 50:
                    htf_valid, htf_reason = validate_htf(signal, strength, htf_before)
                    if not htf_valid:
                        stats['blocked_htf'] += 1
                        continue
            
            # ===== NEW: ATR FILTER (config-dependent) =====
            latest = window.iloc[-1]
            atr_pct = latest.get('atr_pct', np.nan)
            if pd.isna(atr_pct):
                atr_pct = 1.0  # default
            
            # ATR floor filter
            if config['atr_min'] is not None and atr_pct < config['atr_min']:
                stats['blocked_atr'] += 1
                continue
            
            # ATR ceiling filter
            if config['atr_max'] is not None and atr_pct > config['atr_max']:
                stats['blocked_atr'] += 1
                continue
            
            # ---- ALL FILTERS PASSED — ENTER TRADE ----
            stats['passed'] += 1
            entry_price = price
            
            # Position sizing
            risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
            
            # Determine SL/TP for this trade
            trade_sl_pct = config['sl_pct']
            trade_tp_pct = config['tp_pct']
            
            # Dynamic SL: widen SL when ATR is high
            if config.get('dynamic_sl', False):
                if atr_pct > config.get('sl_atr_threshold', 1.5):
                    trade_sl_pct = config.get('sl_high_vol', 1.2)
            
            # Dynamic TP: tighter TP when ATR is low
            if config.get('dynamic_tp', False):
                if atr_pct < config.get('tp_atr_threshold', 0.8):
                    trade_tp_pct = config.get('tp_low_vol', 5.0)
            
            stop_distance = trade_sl_pct / 100
            position_value = risk_amount / stop_distance if stop_distance > 0 else risk_amount * 10
            max_position_value = capital * (MAX_POSITION_SIZE_PCT / 100) * LEVERAGE
            position_value = min(position_value, max_position_value)
            position_value *= regime_info['size_multiplier']
            
            # ATR-scaled sizing: reduce in extreme vol, full size in moderate
            if config.get('atr_scale_sizing', False):
                # Ideal ATR band: 0.8% - 1.5% = full size
                # Below 0.8% or above 1.5% = scale down proportionally
                if atr_pct < 0.8:
                    scale = max(0.5, atr_pct / 0.8)  # Min 50% size
                elif atr_pct > 1.5:
                    scale = max(0.5, 1.5 / atr_pct)   # Min 50% size
                else:
                    scale = 1.0
                position_value *= scale
            
            if signal == 'LONG':
                sl = entry_price * (1 - trade_sl_pct / 100)
                tp = entry_price * (1 + trade_tp_pct / 100)
            else:
                sl = entry_price * (1 + trade_sl_pct / 100)
                tp = entry_price * (1 - trade_tp_pct / 100)
            
            open_positions.append({
                'symbol': symbol, 'side': signal,
                'entry_price': entry_price, 'entry_time': current_time,
                'stop_loss': sl, 'take_profit': tp,
                'strength': strength, 'position_value': position_value,
            })
    
    # ---- Compute results ----
    result = compute_result(config_key, config['name'], all_trades, max_drawdown, capital, stats)
    return result


def compute_result(key, name, all_trades, max_drawdown, final_capital, stats):
    """Compute and return result dict"""
    if not all_trades:
        print(f"      ❌ No trades! Stats: {stats}")
        return {
            'key': key, 'name': name, 'pnl': 0, 'trades': 0,
            'win_rate': 0, 'pf': 0, 'dd': 0, 'neg_months': 0,
            'tp_hits': 0, 'sl_hits': 0, 'blocked_atr': stats.get('blocked_atr', 0),
        }
    
    total = len(all_trades)
    winners = [t for t in all_trades if t['pnl'] > 0]
    losers = [t for t in all_trades if t['pnl'] <= 0]
    total_pnl = sum(t['pnl'] for t in all_trades)
    gross_profit = sum(t['pnl'] for t in winners) if winners else 0
    gross_loss = abs(sum(t['pnl'] for t in losers)) if losers else 0.01
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    wr = len(winners) / total * 100
    tp_hits = len([t for t in all_trades if t['exit_reason'] == 'TP'])
    sl_hits = len([t for t in all_trades if t['exit_reason'] == 'SL'])
    
    monthly = defaultdict(float)
    for t in all_trades:
        month = t['entry_time'].strftime('%Y-%m')
        monthly[month] += t['pnl']
    neg_months = sum(1 for v in monthly.values() if v < 0)
    
    # Compact output
    blocked_atr = stats.get('blocked_atr', 0)
    print(f"      ✅ {total} trades | WR {wr:.1f}% | PnL ${total_pnl:+.2f} | PF {pf:.2f} | DD {max_drawdown:.1f}% | Neg {neg_months}/{len(monthly)} | TP {tp_hits} SL {sl_hits} | ATR blocked: {blocked_atr}")
    
    return {
        'key': key, 'name': name, 'pnl': total_pnl, 'trades': total,
        'win_rate': wr, 'pf': pf, 'dd': max_drawdown, 'neg_months': neg_months,
        'total_months': len(monthly), 'tp_hits': tp_hits, 'sl_hits': sl_hits,
        'monthly': dict(monthly), 'blocked_atr': blocked_atr,
        'passed': stats['passed'], 'signals': stats['total_signals'],
    }


# ============================================================================
# MAIN
# ============================================================================
def main():
    configs_to_run = list(CONFIGS.keys())
    if len(sys.argv) > 1:
        configs_to_run = [c.upper() for c in sys.argv[1:]]
    
    days = 365
    
    # ---- Load data ----
    print(f"\n📁 Loading cached data...")
    try:
        sys.path.insert(0, os.path.dirname(__file__))
        from download_data import load_cached
    except ImportError:
        print("❌ Cannot import load_cached")
        sys.exit(1)
    
    btc_daily = load_cached('BTCUSDT', '1d')
    if btc_daily is None or len(btc_daily) < 200:
        print("❌ Need BTC daily data")
        sys.exit(1)
    regimes = classify_btc_regime(btc_daily)
    print(f"   BTC regime data: {len(regimes)} days")
    
    coin_data = {}
    for symbol in TEST_COINS:
        df_15m = load_cached(symbol, '15m')
        df_1h = load_cached(symbol, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None and len(df_1h) > 50:
                df_1h = add_all_indicators(df_1h)
            coin_data[symbol] = {'15m': df_15m, '1h': df_1h}
    print(f"   Loaded {len(coin_data)} coins")
    
    funding_data = {}
    funding_path = os.path.join(os.path.dirname(__file__), 'data', 'cache', 'funding_rates.json')
    if os.path.exists(funding_path):
        with open(funding_path, 'r') as f:
            raw = json.load(f)
        for symbol, records in raw.items():
            fr_list = []
            for rec in records:
                ts_key = 'fundingTime' if 'fundingTime' in rec else 'time'
                rate_key = 'fundingRate' if 'fundingRate' in rec else 'rate'
                ts = pd.Timestamp(rec[ts_key], unit='ms', tz='UTC').tz_localize(None)
                fr_list.append((ts, float(rec[rate_key])))
            fr_list.sort(key=lambda x: x[0])
            funding_data[symbol] = fr_list
        print(f"   Loaded funding rates for {len(funding_data)} symbols")
    
    # Time range
    all_times = set()
    for sym, data in coin_data.items():
        all_times.update(data['15m'].index)
    all_times = sorted(all_times)
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=days))
    test_times = [t for t in all_times if t >= cutoff]
    print(f"   Test period: {test_times[0]} → {test_times[-1]} ({len(test_times)} steps)")
    
    # ---- Run configs ----
    print(f"\n{'='*70}")
    print(f"  HYBRID ATR FILTER TEST — {len(configs_to_run)} configs")
    print(f"{'='*70}")
    
    results = []
    for key in configs_to_run:
        if key not in CONFIGS:
            print(f"  ⚠️ Unknown config: {key}")
            continue
        r = run_config(key, CONFIGS[key], coin_data, regimes, funding_data, test_times, days)
        results.append(r)
    
    # ---- Final comparison ----
    if results:
        print(f"\n{'='*70}")
        print(f"  COMPARISON TABLE")
        print(f"{'='*70}")
        print(f"\n  {'Config':<4} {'Name':<35} {'PnL':>10} {'Trades':>7} {'WR%':>7} {'PF':>7} {'DD%':>7} {'Neg':>5} {'TP':>5}")
        print(f"  {'-'*4} {'-'*35} {'-'*10} {'-'*7} {'-'*7} {'-'*7} {'-'*7} {'-'*5} {'-'*5}")
        
        baseline_pnl = None
        for r in results:
            if r['key'] == 'A':
                baseline_pnl = r['pnl']
            pnl_str = f"${r['pnl']:+.2f}"
            neg_str = f"{r['neg_months']}/{r.get('total_months', '?')}"
            print(f"  {r['key']:<4} {r['name']:<35} {pnl_str:>10} {r['trades']:>7} {r['win_rate']:>6.1f}% {r['pf']:>6.2f} {r['dd']:>6.1f}% {neg_str:>5} {r['tp_hits']:>5}")
        
        if baseline_pnl is not None:
            print(f"\n  📊 Delta vs Baseline (A):")
            for r in results:
                if r['key'] != 'A':
                    delta = r['pnl'] - baseline_pnl
                    marker = "✅" if delta > 0 else "❌"
                    print(f"     [{r['key']}] {r['name']:<35} {marker} ${delta:+.2f}")
        
        # Find best
        best = max(results, key=lambda x: x['pnl'])
        print(f"\n  🏆 BEST: [{best['key']}] {best['name']} — ${best['pnl']:+.2f}")
        
        # Check if any beat baseline with better DD
        if baseline_pnl:
            baseline_dd = next((r['dd'] for r in results if r['key'] == 'A'), 100)
            better = [r for r in results if r['key'] != 'A' and r['pnl'] > baseline_pnl * 0.9 and r['dd'] < baseline_dd]
            if better:
                print(f"\n  💡 LOWER DD CANDIDATES (PnL ≥ 90% of baseline, lower DD):")
                for r in better:
                    print(f"     [{r['key']}] {r['name']} — ${r['pnl']:+.2f}, DD {r['dd']:.1f}%")
    
    print(f"\n✅ Done!")


if __name__ == '__main__':
    main()
