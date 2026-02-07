#!/usr/bin/env python3
"""
5-Minute Candle Enhancement Test
==================================
Tests whether incorporating 5m candle data into the v3.0.0 signal assessment
improves performance. v3.0.0 baseline (S04): $+617, PF 2.43, 0 neg months.

Currently the bot uses:
  - 15m candles for signal generation (primary)
  - 1h candles for HTF validation
  - BTC 1d for regime detection

This test adds 5m candles for micro-structure confirmation:

SECTION 1: 5m Momentum Confirmation (6 configs)
  - Only enter if 5m momentum aligns with signal direction
  - Test different lookback windows and thresholds

SECTION 2: 5m RSI Micro-Filter (5 configs)
  - Use 5m RSI to avoid entering at micro extremes
  - E.g., don't go SHORT if 5m RSI is already <25

SECTION 3: 5m Volume Surge (4 configs)
  - Require 5m volume spike to confirm entry timing

SECTION 4: 5m Trend Alignment (4 configs)
  - Use 5m EMA alignment as entry timing filter

SECTION 5: Combined Best (6 configs)
  - Best combos from above sections

Total: ~25 configs

Note: 5m data must be downloaded first (not in cache).
"""

import pandas as pd
import numpy as np
import os, sys, json, bisect, time
from datetime import datetime, timedelta
from collections import defaultdict

# ============================================================================
# v3.0.0 PRODUCTION SETTINGS (S04 winner)
# ============================================================================
LEVERAGE = 5
TAKE_PROFIT_PCT = 8.0
BREAKEVEN_ACTIVATION_PCT = 99.0
STARTING_CAPITAL = 40.0
RISK_PER_TRADE_PCT = 0.5
MAX_POSITION_SIZE_PCT = 15
TRADING_FEE_PCT = 0.04
MIN_VOLUME_RATIO = 0.5
RSI_OVERSOLD = 45
RSI_OVERBOUGHT = 55
BAD_TRADING_HOURS = [0, 3, 4, 6, 20, 21]
BAD_TRADING_DAYS = [0, 2, 4, 6]
REGIME_BULL_ACTION = 'pause'
FUNDING_SKIP_SHORTS_ENABLED = True
FUNDING_SKIP_SHORTS_THRESHOLD = -0.0001

# v3.0.0 S04 winner settings
MIN_SIGNAL_STRENGTH = 0.39
MIN_SIGNAL_STRENGTH_VOLATILE = 0.34
MIN_ADX_THRESHOLD = 25
M8_SL_TIERS = [(0, 0.8, 0.6), (0.8, 1.5, 0.8), (1.5, 99, 1.5)]
COOLDOWN_MINUTES = 60
MAX_POSITIONS = 5

BLACKLISTED_PAIRS = [
    "1000SHIBUSDT", "STXUSDT", "LINKUSDT", "ADAUSDT", "INJUSDT",
    "TIAUSDT", "SENTUSDT", "BTCUSDT", "ETHUSDT", "LUNAUSDT",
    "USTCUSDT", "AVAXUSDT", "RENDERUSDT", "APTUSDT", "BNBUSDT",
    "LTCUSDT", "ARBUSDT", "SEIUSDT",
    "ENAUSDT", "SUIUSDT", "FETUSDT",
    "OPUSDT", "AAVEUSDT", "TRXUSDT", "1000BONKUSDT",
    "DOTUSDT", "NEARUSDT",
]
TEST_COINS = [
    'DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT', 'WIFUSDT',
    'XRPUSDT', 'NEARUSDT', 'DOTUSDT', 'ALGOUSDT',
]
TEST_COINS = [c for c in TEST_COINS if c not in BLACKLISTED_PAIRS]

VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'ALPACA',
                  'BNX', 'ALPHA', 'PORT3', 'BSW', 'NEIRO', 'VIDT', 'TANSSI', 'EPT']


# ============================================================================
# INDICATORS (exact v3.0.0 production)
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


def add_5m_indicators(df):
    """Lightweight indicators for 5m data (only what we need for filters)"""
    df = df.copy()
    # EMAs for micro-trend
    df['ema_fast'] = df['close'].ewm(span=9, adjust=False).mean()
    df['ema_medium'] = df['close'].ewm(span=21, adjust=False).mean()
    df['ema_slow'] = df['close'].ewm(span=50, adjust=False).mean()
    df['trend'] = 0
    df.loc[(df['ema_fast'] > df['ema_medium']) & (df['ema_medium'] > df['ema_slow']), 'trend'] = 1
    df.loc[(df['ema_fast'] < df['ema_medium']) & (df['ema_medium'] < df['ema_slow']), 'trend'] = -1
    # RSI
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / loss
    df['rsi'] = 100 - (100 / (1 + rs))
    # Volume
    df['volume_ma'] = df['volume'].rolling(20).mean()
    df['volume_ratio'] = df['volume'] / df['volume_ma']
    # MACD
    exp1 = df['close'].ewm(span=12, adjust=False).mean()
    exp2 = df['close'].ewm(span=26, adjust=False).mean()
    df['macd'] = exp1 - exp2
    df['macd_signal'] = df['macd'].ewm(span=9, adjust=False).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    return df


# ============================================================================
# BTC REGIME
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
        if atr_ratio > 1.8 and adx > 30: regime = 'VOLATILE'
        elif ema50 > ema200 and price > ema200: regime = 'BULL'
        elif ema50 < ema200 and price < ema200: regime = 'BEAR'
        else: regime = 'SIDEWAYS'
        if regime == 'BEAR': al, ash, sm = False, True, 1.0
        elif regime == 'BULL': al, ash, sm = False, False, 0.0
        elif regime == 'SIDEWAYS': al, ash, sm = False, True, 1.0
        elif regime == 'VOLATILE': al, ash, sm = False, True, 0.5
        else: al, ash, sm = False, True, 1.0
        date_key = idx.date() if hasattr(idx, 'date') else idx
        regimes[date_key] = {'regime': regime, 'allow_longs': al, 'allow_shorts': ash, 'size_multiplier': sm}
    return regimes


def get_regime_at(regimes_dict, timestamp):
    if not regimes_dict:
        return {'regime': 'BEAR', 'allow_longs': False, 'allow_shorts': True, 'size_multiplier': 1.0}
    target_date = timestamp.date() if hasattr(timestamp, 'date') else timestamp
    available_dates = sorted(regimes_dict.keys())
    best = None
    for d in available_dates:
        if d <= target_date: best = d
    if best: return regimes_dict[best]
    return {'regime': 'BEAR', 'allow_longs': False, 'allow_shorts': True, 'size_multiplier': 1.0}


# ============================================================================
# SIGNAL (exact v3.0.0 S04)
# ============================================================================
def detect_divergence(df, lookback=10):
    if len(df) < lookback + 2: return {'bullish': False, 'bearish': False, 'strength': 0}
    recent = df.tail(lookback); current = df.iloc[-1]
    min_idx = recent['close'].idxmin(); max_idx = recent['close'].idxmax()
    rsi_at_min = recent.loc[min_idx, 'rsi']; rsi_at_max = recent.loc[max_idx, 'rsi']
    bullish = bearish = False; strength = 0.0
    if not pd.isna(rsi_at_min) and not pd.isna(current['rsi']):
        if current['close'] <= recent['close'].min() * 1.01:
            if current['rsi'] > rsi_at_min + 5: bullish = True; strength = min(1.0, (current['rsi'] - rsi_at_min) / 20)
    if not pd.isna(rsi_at_max) and not pd.isna(current['rsi']):
        if current['close'] >= recent['close'].max() * 0.99:
            if current['rsi'] < rsi_at_max - 5: bearish = True; strength = min(1.0, (rsi_at_max - current['rsi']) / 20)
    return {'bullish': bullish, 'bearish': bearish, 'strength': strength}


def validate_htf(signal_type, signal_strength, df_htf):
    if df_htf is None or len(df_htf) < 50: return True, None
    htf_latest = df_htf.iloc[-1]; htf_prev = df_htf.iloc[-2]
    htf_rsi = htf_latest['rsi']; htf_rsi_prev = htf_prev['rsi']
    if pd.isna(htf_rsi) or pd.isna(htf_rsi_prev): return True, None
    if signal_type == 'LONG':
        if htf_latest['trend'] == -1: return False, "HTF downtrend"
        if htf_rsi < htf_rsi_prev and htf_rsi < 45: return False, "Declining RSI"
    elif signal_type == 'SHORT':
        if htf_latest['trend'] == 1: return False, "HTF uptrend"
        if htf_rsi > htf_rsi_prev and htf_rsi > 55: return False, "Rising RSI"
    return True, None


def generate_signal(df, symbol):
    """Generate signal - exact v3.0.0 S04 (sig 0.39/0.34, ADX 25)"""
    if len(df) < 50: return None, 0, 0
    latest = df.iloc[-1]; prev = df.iloc[-2]
    long_score = 0.0; short_score = 0.0
    volume_ratio = latest['volume_ratio'] if not pd.isna(latest.get('volume_ratio', np.nan)) else 1.0
    if len(df) >= 4:
        price_1h_ago = df.iloc[-4]['close']
        pch = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        if abs(pch) > 3.0:
            if pch > 0: long_score += 0.35
            else: short_score += 0.35
        elif abs(pch) > 1.5:
            if pch > 0: long_score += 0.20
            else: short_score += 0.20
        elif abs(pch) > 0.5:
            if pch > 0: long_score += 0.10
            else: short_score += 0.10
    trend = latest['trend']
    if trend == 1: long_score += 0.25
    elif trend == -1: short_score += 0.25
    if latest['close'] > latest['ema_fast'] > latest['ema_medium']: long_score += 0.05
    elif latest['close'] < latest['ema_fast'] < latest['ema_medium']: short_score += 0.05
    rsi = latest['rsi']
    if not pd.isna(rsi):
        if rsi < RSI_OVERSOLD: long_score += 0.15
        elif rsi > RSI_OVERBOUGHT: short_score += 0.15
        elif 40 <= rsi <= 60:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05
    if not pd.isna(rsi) and not pd.isna(prev.get('rsi', np.nan)):
        if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']: short_score += 0.05
        elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']: long_score += 0.05
    macd_hist = latest['macd_hist']; prev_macd_hist = prev['macd_hist']
    if not pd.isna(macd_hist) and not pd.isna(prev_macd_hist):
        if macd_hist > 0 and macd_hist > prev_macd_hist: long_score += 0.10
        elif macd_hist < 0 and macd_hist < prev_macd_hist: short_score += 0.10
        if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']: long_score += 0.10
        elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']: short_score += 0.10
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
    if volume_ratio >= MIN_VOLUME_RATIO:
        if long_score > short_score: long_score += 0.10
        elif short_score > long_score: short_score += 0.10
    obv = latest.get('obv', np.nan); obv_ema = latest.get('obv_ema', np.nan)
    if not pd.isna(obv) and not pd.isna(obv_ema):
        if obv > obv_ema: long_score += 0.03
        else: short_score += 0.03
    stoch_k = latest.get('stoch_k', np.nan); stoch_d = latest.get('stoch_d', np.nan)
    if not pd.isna(stoch_k) and not pd.isna(stoch_d):
        if stoch_k < 20 and stoch_k > stoch_d: long_score += 0.10
        elif stoch_k > 80 and stoch_k < stoch_d: short_score += 0.10
    divergence = detect_divergence(df)
    if divergence['bullish']: long_score += 0.25 * divergence['strength']
    if divergence['bearish']: short_score += 0.25 * divergence['strength']
    adx = latest['adx'] if not pd.isna(latest.get('adx', np.nan)) else 25
    bb_width_val = latest.get('bb_width', 0.02) if not pd.isna(latest.get('bb_width', np.nan)) else 0.02
    avg_bb_w = df['bb_width'].rolling(20).mean().iloc[-1] if len(df) > 20 else bb_width_val
    if adx < 20 and bb_width_val < avg_bb_w * 0.8: long_score *= 0.5; short_score *= 0.5
    elif adx < 20: long_score *= 0.7; short_score *= 0.7
    elif adx > 40: long_score *= 1.15; short_score *= 1.15
    if latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow']:
        if latest['close'] < latest['ema_slow']: long_score *= 0.3; short_score *= 1.1
    long_score = min(1.0, long_score); short_score = min(1.0, short_score)
    if MIN_ADX_THRESHOLD > 0 and adx < MIN_ADX_THRESHOLD: long_score = 0.0; short_score = 0.0
    is_volatile = any(v in symbol for v in VOLATILE_COINS)
    ms = MIN_SIGNAL_STRENGTH_VOLATILE if is_volatile else MIN_SIGNAL_STRENGTH
    if long_score > short_score and long_score >= ms: return 'LONG', long_score, latest['close']
    elif short_score > long_score and short_score >= ms: return 'SHORT', short_score, latest['close']
    return None, max(long_score, short_score), latest['close']


# ============================================================================
# 5m FILTERS - The new stuff to test
# ============================================================================
def check_5m_momentum(df_5m, signal, current_time, lookback=3, threshold=0.1):
    """
    Check if 5m micro-momentum aligns with signal direction.
    lookback: number of 5m candles to check (3 = last 15 mins)
    threshold: minimum price change % to confirm
    """
    if df_5m is None or len(df_5m) < lookback + 1:
        return True  # Pass if no data

    # Find 5m candles at or before current_time
    mask = df_5m.index <= current_time
    recent = df_5m[mask].tail(lookback + 1)
    if len(recent) < lookback + 1:
        return True

    price_now = recent.iloc[-1]['close']
    price_ago = recent.iloc[-(lookback + 1)]['close']
    change_pct = ((price_now - price_ago) / price_ago) * 100

    if signal == 'LONG':
        return change_pct > threshold  # Price should be moving up
    elif signal == 'SHORT':
        return change_pct < -threshold  # Price should be moving down
    return True


def check_5m_rsi(df_5m, signal, current_time, long_max=75, short_min=25):
    """
    Check 5m RSI to avoid entering at micro-extremes.
    Don't go LONG if 5m RSI already >75 (overbought micro)
    Don't go SHORT if 5m RSI already <25 (oversold micro)
    """
    if df_5m is None or len(df_5m) < 20:
        return True

    mask = df_5m.index <= current_time
    recent = df_5m[mask].tail(1)
    if len(recent) < 1:
        return True

    rsi = recent.iloc[-1].get('rsi', np.nan)
    if pd.isna(rsi):
        return True

    if signal == 'LONG' and rsi > long_max:
        return False  # Already overbought on micro
    if signal == 'SHORT' and rsi < short_min:
        return False  # Already oversold on micro
    return True


def check_5m_volume_surge(df_5m, current_time, min_ratio=1.5):
    """
    Check if there's a 5m volume surge (confirms institutional activity).
    """
    if df_5m is None or len(df_5m) < 25:
        return True

    mask = df_5m.index <= current_time
    recent = df_5m[mask].tail(1)
    if len(recent) < 1:
        return True

    vol_ratio = recent.iloc[-1].get('volume_ratio', np.nan)
    if pd.isna(vol_ratio):
        return True

    return vol_ratio >= min_ratio


def check_5m_trend(df_5m, signal, current_time):
    """
    Check if 5m EMA trend aligns with the signal direction.
    """
    if df_5m is None or len(df_5m) < 55:
        return True

    mask = df_5m.index <= current_time
    recent = df_5m[mask].tail(1)
    if len(recent) < 1:
        return True

    trend = recent.iloc[-1].get('trend', 0)

    if signal == 'LONG' and trend == -1:
        return False  # Micro downtrend, don't go long
    if signal == 'SHORT' and trend == 1:
        return False  # Micro uptrend, don't go short
    return True


def check_5m_macd(df_5m, signal, current_time):
    """
    Check if 5m MACD histogram aligns with signal.
    """
    if df_5m is None or len(df_5m) < 30:
        return True

    mask = df_5m.index <= current_time
    recent = df_5m[mask].tail(1)
    if len(recent) < 1:
        return True

    macd_hist = recent.iloc[-1].get('macd_hist', np.nan)
    if pd.isna(macd_hist):
        return True

    if signal == 'LONG' and macd_hist < 0:
        return False  # 5m MACD bearish, don't go long
    if signal == 'SHORT' and macd_hist > 0:
        return False  # 5m MACD bullish, don't go short
    return True


# ============================================================================
# HELPERS
# ============================================================================
def get_sl_for_atr(atr_pct):
    for atr_min, atr_max, sl in M8_SL_TIERS:
        if atr_min <= atr_pct < atr_max: return sl
    return 0.8


# ============================================================================
# CONFIG DEFINITIONS
# ============================================================================
CONFIGS = {}

# ---- BASELINE: v3.0.0 without 5m (for comparison) ----
CONFIGS['BL'] = {
    'name': 'v3.0.0 S04 baseline (no 5m)',
    'use_5m': False,
    'filters': [],
}

# ============================================================================
# SECTION 1: 5m MOMENTUM CONFIRMATION (6 configs)
# Different lookback windows and thresholds
# ============================================================================
# 3-candle lookback (15 min micro window)
CONFIGS['M01'] = {
    'name': '5m momentum 3c/0.05%',
    'use_5m': True,
    'filters': [{'type': 'momentum', 'lookback': 3, 'threshold': 0.05}],
}
CONFIGS['M02'] = {
    'name': '5m momentum 3c/0.10%',
    'use_5m': True,
    'filters': [{'type': 'momentum', 'lookback': 3, 'threshold': 0.10}],
}
CONFIGS['M03'] = {
    'name': '5m momentum 3c/0.20%',
    'use_5m': True,
    'filters': [{'type': 'momentum', 'lookback': 3, 'threshold': 0.20}],
}
# 6-candle lookback (30 min micro window)
CONFIGS['M04'] = {
    'name': '5m momentum 6c/0.10%',
    'use_5m': True,
    'filters': [{'type': 'momentum', 'lookback': 6, 'threshold': 0.10}],
}
CONFIGS['M05'] = {
    'name': '5m momentum 6c/0.20%',
    'use_5m': True,
    'filters': [{'type': 'momentum', 'lookback': 6, 'threshold': 0.20}],
}
# 1-candle (last 5m only - immediate direction)
CONFIGS['M06'] = {
    'name': '5m momentum 1c/0.02%',
    'use_5m': True,
    'filters': [{'type': 'momentum', 'lookback': 1, 'threshold': 0.02}],
}

# ============================================================================
# SECTION 2: 5m RSI MICRO-FILTER (5 configs)
# Avoid entering at micro-extremes
# ============================================================================
CONFIGS['R01'] = {
    'name': '5m RSI filter 75/25',
    'use_5m': True,
    'filters': [{'type': 'rsi', 'long_max': 75, 'short_min': 25}],
}
CONFIGS['R02'] = {
    'name': '5m RSI filter 70/30',
    'use_5m': True,
    'filters': [{'type': 'rsi', 'long_max': 70, 'short_min': 30}],
}
CONFIGS['R03'] = {
    'name': '5m RSI filter 80/20',
    'use_5m': True,
    'filters': [{'type': 'rsi', 'long_max': 80, 'short_min': 20}],
}
CONFIGS['R04'] = {
    'name': '5m RSI filter 65/35',
    'use_5m': True,
    'filters': [{'type': 'rsi', 'long_max': 65, 'short_min': 35}],
}
CONFIGS['R05'] = {
    'name': '5m RSI filter 60/40',
    'use_5m': True,
    'filters': [{'type': 'rsi', 'long_max': 60, 'short_min': 40}],
}

# ============================================================================
# SECTION 3: 5m VOLUME SURGE (4 configs)
# Require 5m volume spike to confirm timing
# ============================================================================
CONFIGS['V01'] = {
    'name': '5m vol surge > 1.2x',
    'use_5m': True,
    'filters': [{'type': 'volume', 'min_ratio': 1.2}],
}
CONFIGS['V02'] = {
    'name': '5m vol surge > 1.5x',
    'use_5m': True,
    'filters': [{'type': 'volume', 'min_ratio': 1.5}],
}
CONFIGS['V03'] = {
    'name': '5m vol surge > 2.0x',
    'use_5m': True,
    'filters': [{'type': 'volume', 'min_ratio': 2.0}],
}
CONFIGS['V04'] = {
    'name': '5m vol surge > 1.0x',
    'use_5m': True,
    'filters': [{'type': 'volume', 'min_ratio': 1.0}],
}

# ============================================================================
# SECTION 4: 5m TREND ALIGNMENT (4 configs)
# Use 5m EMA/MACD alignment as entry timing
# ============================================================================
CONFIGS['T01'] = {
    'name': '5m EMA trend align',
    'use_5m': True,
    'filters': [{'type': 'trend'}],
}
CONFIGS['T02'] = {
    'name': '5m MACD align',
    'use_5m': True,
    'filters': [{'type': 'macd'}],
}
CONFIGS['T03'] = {
    'name': '5m trend + MACD',
    'use_5m': True,
    'filters': [{'type': 'trend'}, {'type': 'macd'}],
}
CONFIGS['T04'] = {
    'name': '5m trend + momentum 3c/0.05%',
    'use_5m': True,
    'filters': [{'type': 'trend'}, {'type': 'momentum', 'lookback': 3, 'threshold': 0.05}],
}

# ============================================================================
# SECTION 5: COMBINED BEST (6 configs - educated combos)
# ============================================================================
CONFIGS['C01'] = {
    'name': '5m RSI75 + momentum 3c/0.10%',
    'use_5m': True,
    'filters': [
        {'type': 'rsi', 'long_max': 75, 'short_min': 25},
        {'type': 'momentum', 'lookback': 3, 'threshold': 0.10},
    ],
}
CONFIGS['C02'] = {
    'name': '5m RSI70 + trend align',
    'use_5m': True,
    'filters': [
        {'type': 'rsi', 'long_max': 70, 'short_min': 30},
        {'type': 'trend'},
    ],
}
CONFIGS['C03'] = {
    'name': '5m momentum 3c/0.05% + vol 1.2x',
    'use_5m': True,
    'filters': [
        {'type': 'momentum', 'lookback': 3, 'threshold': 0.05},
        {'type': 'volume', 'min_ratio': 1.2},
    ],
}
CONFIGS['C04'] = {
    'name': '5m RSI75 + trend + momentum',
    'use_5m': True,
    'filters': [
        {'type': 'rsi', 'long_max': 75, 'short_min': 25},
        {'type': 'trend'},
        {'type': 'momentum', 'lookback': 3, 'threshold': 0.05},
    ],
}
CONFIGS['C05'] = {
    'name': '5m MACD + vol 1.5x',
    'use_5m': True,
    'filters': [
        {'type': 'macd'},
        {'type': 'volume', 'min_ratio': 1.5},
    ],
}
CONFIGS['C06'] = {
    'name': '5m RSI80 + vol 1.2x',
    'use_5m': True,
    'filters': [
        {'type': 'rsi', 'long_max': 80, 'short_min': 20},
        {'type': 'volume', 'min_ratio': 1.2},
    ],
}


# ============================================================================
# SIMULATION ENGINE
# ============================================================================
def apply_5m_filters(config, signal, df_5m, current_time):
    """Apply all 5m filters in config. Returns True if all pass."""
    if not config.get('use_5m', False):
        return True

    for filt in config.get('filters', []):
        ftype = filt['type']

        if ftype == 'momentum':
            if not check_5m_momentum(df_5m, signal, current_time,
                                     lookback=filt.get('lookback', 3),
                                     threshold=filt.get('threshold', 0.1)):
                return False

        elif ftype == 'rsi':
            if not check_5m_rsi(df_5m, signal, current_time,
                                long_max=filt.get('long_max', 75),
                                short_min=filt.get('short_min', 25)):
                return False

        elif ftype == 'volume':
            if not check_5m_volume_surge(df_5m, current_time,
                                         min_ratio=filt.get('min_ratio', 1.5)):
                return False

        elif ftype == 'trend':
            if not check_5m_trend(df_5m, signal, current_time):
                return False

        elif ftype == 'macd':
            if not check_5m_macd(df_5m, signal, current_time):
                return False

    return True


def run_config(config_key, config, coin_data, regimes, funding_data, test_times):
    all_trades = []
    open_positions = []
    cooldowns = {}
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0
    filtered_5m = 0  # Count how many trades blocked by 5m filter

    for step, current_time in enumerate(test_times):
        # ---- Check exits ----
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            if sym not in coin_data or current_time not in coin_data[sym]['15m'].index: continue
            candle = coin_data[sym]['15m'].loc[current_time]
            exit_price = exit_reason = None
            if pos['side'] == 'LONG':
                if candle['low'] <= pos['stop_loss']: exit_price, exit_reason = pos['stop_loss'], 'SL'
                elif candle['high'] >= pos['take_profit']: exit_price, exit_reason = pos['take_profit'], 'TP'
            else:
                if candle['high'] >= pos['stop_loss']: exit_price, exit_reason = pos['stop_loss'], 'SL'
                elif candle['low'] <= pos['take_profit']: exit_price, exit_reason = pos['take_profit'], 'TP'
            if exit_price:
                if pos['side'] == 'LONG': pnl_pct = ((exit_price - pos['entry_price']) / pos['entry_price']) * 100
                else: pnl_pct = ((pos['entry_price'] - exit_price) / pos['entry_price']) * 100
                fee_cost = pos['position_value'] * (TRADING_FEE_PCT / 100) * 2
                pnl = pos['position_value'] * (pnl_pct / 100) - fee_cost
                all_trades.append({'symbol': sym, 'side': pos['side'], 'entry_price': pos['entry_price'],
                    'exit_price': exit_price, 'entry_time': pos['entry_time'], 'exit_time': current_time,
                    'exit_reason': exit_reason, 'pnl': pnl, 'position_value': pos['position_value']})
                capital += pnl; cooldowns[sym] = current_time
                positions_to_close.append(pos)
        for pos in positions_to_close: open_positions.remove(pos)

        if step % 96 == 0:
            if capital > peak_capital: peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown: max_drawdown = dd

        if len(open_positions) >= MAX_POSITIONS or capital <= 0: continue
        regime_info = get_regime_at(regimes, current_time)

        for symbol in coin_data:
            if len(open_positions) >= MAX_POSITIONS: break
            if any(p['symbol'] == symbol for p in open_positions): continue
            df_15m = coin_data[symbol]['15m']
            if current_time not in df_15m.index: continue
            loc = df_15m.index.get_loc(current_time)
            if loc < 50: continue
            window = df_15m.iloc[max(0, loc - 100):loc + 1]

            signal, strength, price = generate_signal(window, symbol)
            if signal is None: continue

            # Standard filters
            if symbol in BLACKLISTED_PAIRS: continue
            if current_time.hour in BAD_TRADING_HOURS: continue
            if current_time.weekday() in BAD_TRADING_DAYS: continue
            if symbol in cooldowns:
                if (current_time - cooldowns[symbol]).total_seconds() / 60 < COOLDOWN_MINUTES: continue
            if signal == 'LONG' and not regime_info['allow_longs']: continue
            if signal == 'SHORT' and not regime_info['allow_shorts']: continue
            if FUNDING_SKIP_SHORTS_ENABLED and signal == 'SHORT' and symbol in funding_data:
                fr_list = funding_data[symbol]
                idx = bisect.bisect_right(fr_list, (current_time,)) - 1
                if idx >= 0 and fr_list[idx][1] < FUNDING_SKIP_SHORTS_THRESHOLD: continue
            if regime_info['size_multiplier'] <= 0: continue
            df_1h = coin_data[symbol].get('1h')
            if df_1h is not None and len(df_1h) > 50:
                htf_before = df_1h[df_1h.index <= current_time].tail(50)
                if len(htf_before) >= 50:
                    htf_valid, _ = validate_htf(signal, strength, htf_before)
                    if not htf_valid: continue

            # ========== 5m FILTER (the new stuff) ==========
            df_5m = coin_data[symbol].get('5m')
            if not apply_5m_filters(config, signal, df_5m, current_time):
                filtered_5m += 1
                continue

            # ---- ENTER TRADE ----
            latest = window.iloc[-1]
            atr_pct = latest.get('atr_pct', np.nan)
            if pd.isna(atr_pct): atr_pct = 1.0
            trade_sl_pct = get_sl_for_atr(atr_pct)

            entry_price = price
            risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
            stop_distance = trade_sl_pct / 100
            position_value = risk_amount / stop_distance if stop_distance > 0 else risk_amount * 10
            max_pv = capital * (MAX_POSITION_SIZE_PCT / 100) * LEVERAGE
            position_value = min(position_value, max_pv)
            position_value *= regime_info['size_multiplier']

            if signal == 'LONG':
                sl = entry_price * (1 - trade_sl_pct / 100)
                tp = entry_price * (1 + TAKE_PROFIT_PCT / 100)
            else:
                sl = entry_price * (1 + trade_sl_pct / 100)
                tp = entry_price * (1 - TAKE_PROFIT_PCT / 100)

            open_positions.append({'symbol': symbol, 'side': signal,
                'entry_price': entry_price, 'entry_time': current_time,
                'stop_loss': sl, 'take_profit': tp,
                'strength': strength, 'position_value': position_value})

    if not all_trades:
        return {'key': config_key, 'name': config['name'], 'pnl': 0, 'trades': 0,
                'win_rate': 0, 'pf': 0, 'dd': 0, 'neg_months': 0, 'total_months': 0,
                'tp': 0, 'sl': 0, 'filtered_5m': filtered_5m}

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
    for t in all_trades: monthly[t['entry_time'].strftime('%Y-%m')] += t['pnl']
    neg_months = sum(1 for v in monthly.values() if v < 0)

    return {'key': config_key, 'name': config['name'], 'pnl': total_pnl, 'trades': total,
            'win_rate': wr, 'pf': pf, 'dd': max_drawdown, 'neg_months': neg_months,
            'total_months': len(monthly), 'tp': tp_hits, 'sl': sl_hits,
            'filtered_5m': filtered_5m, 'monthly': dict(monthly)}


# ============================================================================
# DATA DOWNLOADER (5m only -- 15m/1h/1d already cached)
# ============================================================================
def download_5m_data(coins, days=395):
    """Download 5m candle data for all coins and cache it"""
    from binance.client import Client
    from dotenv import load_dotenv
    load_dotenv()

    cache_dir = os.path.join(os.path.dirname(__file__), 'data', 'cache')
    os.makedirs(cache_dir, exist_ok=True)

    client = Client(os.getenv('BINANCE_API_KEY'), os.getenv('BINANCE_API_SECRET'))
    downloaded = 0

    for symbol in coins:
        cache_file = os.path.join(cache_dir, f"{symbol}_5m.parquet")

        # Skip if already cached and recent
        if os.path.exists(cache_file):
            existing = pd.read_parquet(cache_file)
            age_days = (datetime.now() - existing.index[-1].to_pydatetime().replace(tzinfo=None)).days
            if age_days < 2 and len(existing) > 10000:
                print(f"  {symbol} 5m: already cached ({len(existing)} candles, {age_days}d old)")
                continue

        print(f"  Downloading {symbol} 5m ({days}d)...", end='', flush=True)

        all_klines = []
        start_time = datetime.now() - timedelta(days=days + 30)
        current_start = int(start_time.timestamp() * 1000)
        end_ts = int(datetime.now().timestamp() * 1000)

        while current_start < end_ts:
            for attempt in range(5):
                try:
                    time.sleep(0.3)
                    klines = client.futures_klines(
                        symbol=symbol, interval='5m',
                        startTime=current_start, limit=1500
                    )
                    break
                except Exception as e:
                    if '1003' in str(e) or 'Too many' in str(e):
                        wait = 30 * (attempt + 1)
                        print(f" rate-limited({wait}s)", end='', flush=True)
                        time.sleep(wait)
                    elif '-1121' in str(e):
                        print(f" INVALID SYMBOL")
                        klines = []
                        break
                    else:
                        if attempt == 4: klines = []; break
                        time.sleep(5)
            else:
                klines = []

            if not klines: break
            all_klines.extend(klines)
            current_start = klines[-1][0] + 1
            if len(klines) < 1500: break

        if not all_klines:
            print(f" FAILED")
            continue

        df = pd.DataFrame(all_klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_volume', 'trades',
            'taker_buy_base', 'taker_buy_quote', 'ignore'
        ])
        df = df.drop_duplicates(subset=['timestamp'])
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = df[col].astype(float)
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        df.set_index('timestamp', inplace=True)
        df = df.sort_index()
        df = df[['open', 'high', 'low', 'close', 'volume']]

        df.to_parquet(cache_file)
        print(f" {len(df):,} candles ({os.path.getsize(cache_file)/1024:.0f}KB)")
        downloaded += 1

    return downloaded


# ============================================================================
# MAIN
# ============================================================================
def main():
    start_time = time.time()

    print(f"\n{'='*80}")
    print(f"  5-MINUTE CANDLE ENHANCEMENT TEST")
    print(f"  v3.0.0 baseline (S04): sig 0.39/0.34, M8 dynamic SL")
    print(f"  Testing {len(CONFIGS)} configurations")
    print(f"{'='*80}")

    # ---- Step 1: Download 5m data if needed ----
    active_coins = [c for c in TEST_COINS if c not in BLACKLISTED_PAIRS]
    print(f"\n1. Checking 5m data for {len(active_coins)} coins...")
    n_downloaded = download_5m_data(active_coins)
    if n_downloaded > 0:
        print(f"   Downloaded 5m data for {n_downloaded} coins")

    # ---- Step 2: Load all data ----
    print(f"\n2. Loading cached data...")
    sys.path.insert(0, os.path.dirname(__file__))
    from download_data import load_cached

    btc_daily = load_cached('BTCUSDT', '1d')
    regimes = classify_btc_regime(btc_daily)
    print(f"   BTC regime: {len(regimes)} days")

    coin_data = {}
    for symbol in active_coins:
        df_15m = load_cached(symbol, '15m')
        df_1h = load_cached(symbol, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None and len(df_1h) > 50:
                df_1h = add_all_indicators(df_1h)

            # Load 5m data
            df_5m = load_cached(symbol, '5m')
            if df_5m is not None and len(df_5m) > 100:
                df_5m = add_5m_indicators(df_5m)
            else:
                df_5m = None

            coin_data[symbol] = {'15m': df_15m, '1h': df_1h, '5m': df_5m}

    print(f"   Loaded {len(coin_data)} coins")
    for sym, data in coin_data.items():
        has_5m = 'YES' if data.get('5m') is not None else 'NO'
        n5m = len(data['5m']) if data.get('5m') is not None else 0
        print(f"     {sym}: 15m={len(data['15m'])} | 1h={len(data['1h']) if data.get('1h') is not None else 0} | 5m={n5m} ({has_5m})")

    # Load funding data
    funding_data = {}
    fp = os.path.join(os.path.dirname(__file__), 'data', 'cache', 'funding_rates.json')
    if os.path.exists(fp):
        with open(fp, 'r') as f: raw = json.load(f)
        for symbol, records in raw.items():
            fr_list = []
            for rec in records:
                ts_key = 'fundingTime' if 'fundingTime' in rec else 'time'
                rate_key = 'fundingRate' if 'fundingRate' in rec else 'rate'
                ts = pd.Timestamp(rec[ts_key], unit='ms', tz='UTC').tz_localize(None)
                fr_list.append((ts, float(rec[rate_key])))
            fr_list.sort(key=lambda x: x[0])
            funding_data[symbol] = fr_list
        print(f"   Funding: {len(funding_data)} symbols")

    # Build timeline
    all_times = set()
    for sym, data in coin_data.items(): all_times.update(data['15m'].index)
    all_times = sorted(all_times)
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=365))
    test_times = [t for t in all_times if t >= cutoff]
    print(f"   Period: {test_times[0]} -> {test_times[-1]} ({len(test_times)} steps)")

    # ---- Step 3: Run all configs ----
    total_configs = len(CONFIGS)
    baseline_pnl = 616.64  # v3.0.0 S04

    print(f"\n3. Running {total_configs} configurations...")
    print(f"{'='*80}")

    results = []
    for i, (key, config) in enumerate(sorted(CONFIGS.items())):
        pct = (i / total_configs) * 100
        print(f"  [{key:<4}] {config['name']:<40} ({i+1}/{total_configs}, {pct:.0f}%)", end='', flush=True)
        r = run_config(key, config, coin_data, regimes, funding_data, test_times)
        delta = r['pnl'] - baseline_pnl
        f5m = r.get('filtered_5m', 0)
        print(f"  ${r['pnl']:>+8.2f} | D${delta:>+7.2f} | PF {r['pf']:.2f} | WR {r['win_rate']:.1f}% | T:{r['trades']} | 5mBlk:{f5m}")
        results.append(r)

    # ---- Step 4: Results ----
    results.sort(key=lambda x: x['pnl'], reverse=True)

    print(f"\n{'='*80}")
    print(f"  FULL RANKING - ALL {len(results)} configs")
    print(f"{'='*80}")
    print(f"\n  {'#':>3} {'Key':<5} {'Name':<42} {'PnL':>10} {'D v3.0':>9} {'PF':>6} {'WR%':>7} {'DD%':>7} {'Neg':>5} {'Trds':>5} {'5mBlk':>6}")
    print(f"  {'-'*3} {'-'*5} {'-'*42} {'-'*10} {'-'*9} {'-'*6} {'-'*7} {'-'*7} {'-'*5} {'-'*5} {'-'*6}")

    for i, r in enumerate(results):
        d = r['pnl'] - baseline_pnl
        neg_str = f"{r['neg_months']}/{r.get('total_months', '?')}"
        marker = " BEST" if i == 0 else (" +" if d > 0 else "")
        print(f"  {i+1:>3} {r['key']:<5} {r['name']:<42} ${r['pnl']:>+8.2f} ${d:>+7.2f} {r['pf']:>5.2f} {r['win_rate']:>6.1f}% {r['dd']:>6.1f}% {neg_str:>5} {r['trades']:>5} {r.get('filtered_5m',0):>6}{marker}")

    best = results[0]
    print(f"\n  BEST OVERALL: [{best['key']}] {best['name']}")
    print(f"     PnL: ${best['pnl']:+.2f} (D ${best['pnl'] - baseline_pnl:+.2f} vs v3.0.0)")
    print(f"     PF: {best['pf']:.2f} | WR: {best['win_rate']:.1f}% | DD: {best['dd']:.1f}% | Neg: {best['neg_months']}/{best.get('total_months','?')}")
    print(f"     Trades: {best['trades']} (TP: {best['tp']}, SL: {best['sl']}) | 5m blocked: {best.get('filtered_5m', 0)}")

    if 'monthly' in best:
        print(f"\n     Monthly PnL:")
        for m in sorted(best['monthly'].keys()):
            marker = "OK" if best['monthly'][m] >= 0 else "NEG"
            print(f"       {m}: ${best['monthly'][m]:+.2f} {marker}")

    # Section winners
    sections = {
        'Momentum':  [r for r in results if r['key'].startswith('M')],
        'RSI':       [r for r in results if r['key'].startswith('R')],
        'Volume':    [r for r in results if r['key'].startswith('V')],
        'Trend':     [r for r in results if r['key'].startswith('T')],
        'Combined':  [r for r in results if r['key'].startswith('C')],
    }
    print(f"\n  BEST PER SECTION:")
    for section, items in sections.items():
        if items:
            best_s = max(items, key=lambda x: x['pnl'])
            d = best_s['pnl'] - baseline_pnl
            marker = "+" if d > 0 else "-"
            print(f"     {section:<12} [{best_s['key']}] {best_s['name']:<38} ${best_s['pnl']:+.2f} (D${d:+.2f}) {marker}")

    # Summary
    improved = [r for r in results if r['pnl'] > baseline_pnl and r['key'] != 'BL']
    elapsed = time.time() - start_time
    print(f"\n  SUMMARY:")
    print(f"     Configs tested: {total_configs}")
    print(f"     Beat v3.0.0:   {len(improved)}/{total_configs - 1}")
    if improved:
        best_imp = max(improved, key=lambda x: x['pnl'])
        print(f"     Best 5m gain:  ${best_imp['pnl'] - baseline_pnl:+.2f} [{best_imp['key']}]")
    print(f"     Time elapsed:  {elapsed:.0f}s ({elapsed/60:.1f}m)")

    print(f"\nDone! Tested {total_configs} configurations.")


if __name__ == '__main__':
    main()
