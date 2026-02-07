#!/usr/bin/env python3
"""
M8+ Deep Sweep — Dynamic TP + Other Parameters on top of M8 winner
====================================================================
M8 baseline: 3-Tier SL (ATR<0.8%→0.6%, 0.8-1.5%→0.8%, >1.5%→1.5%)
             $+425.35, PF 2.23, 0 neg months

Now test on top of M8:
  SECTION 1: Dynamic TP (ATR-based, 12 configs)
  SECTION 2: Cooldown variations (4 configs)
  SECTION 3: Max positions (3 configs)
  SECTION 4: Signal strength thresholds (4 configs)
  SECTION 5: ADX minimum (4 configs)  
  SECTION 6: Best combos (6 configs)

Usage:
  python test_m8_sweep.py
"""

import pandas as pd
import numpy as np
import os
import sys
import json
import bisect
from datetime import datetime, timedelta
from collections import defaultdict

# ============================================================================
# EXACT v2.9.0 SETTINGS
# ============================================================================
LEVERAGE = 5
TAKE_PROFIT_PCT = 8.0
BREAKEVEN_ACTIVATION_PCT = 99.0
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
REGIME_BULL_ACTION = 'pause'
FUNDING_SKIP_SHORTS_ENABLED = True
FUNDING_SKIP_SHORTS_THRESHOLD = -0.0001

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

# M8 winner SL tiers
M8_SL_TIERS = [(0, 0.8, 0.6), (0.8, 1.5, 0.8), (1.5, 99, 1.5)]


# ============================================================================
# INDICATORS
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
        if regime == 'BEAR': allow_longs, allow_shorts, size_mult = False, True, 1.0
        elif regime == 'BULL':
            if REGIME_BULL_ACTION == 'pause': allow_longs, allow_shorts, size_mult = False, False, 0.0
            else: allow_longs, allow_shorts, size_mult = False, False, 0.0
        elif regime == 'SIDEWAYS': allow_longs, allow_shorts, size_mult = False, True, 1.0
        elif regime == 'VOLATILE': allow_longs, allow_shorts, size_mult = False, True, 0.5
        else: allow_longs, allow_shorts, size_mult = False, True, 1.0
        date_key = idx.date() if hasattr(idx, 'date') else idx
        regimes[date_key] = {'regime': regime, 'allow_longs': allow_longs, 'allow_shorts': allow_shorts, 'size_multiplier': size_mult}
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
# SIGNAL GENERATION (exact v2.9.0)
# ============================================================================
def detect_divergence(df, lookback=10):
    if len(df) < lookback + 2: return {'bullish': False, 'bearish': False, 'strength': 0}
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

def generate_signal(df, symbol, min_str=None, min_str_vol=None, min_adx=None):
    """v2.9.0 signal with overridable thresholds"""
    _min_str = min_str if min_str is not None else MIN_SIGNAL_STRENGTH
    _min_str_vol = min_str_vol if min_str_vol is not None else MIN_SIGNAL_STRENGTH_VOLATILE
    _min_adx = min_adx if min_adx is not None else MIN_ADX_THRESHOLD
    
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
    if _min_adx > 0 and adx < _min_adx: long_score = 0.0; short_score = 0.0
    is_volatile = any(v in symbol for v in VOLATILE_COINS)
    min_strength = _min_str_vol if is_volatile else _min_str
    if long_score > short_score and long_score >= min_strength: return 'LONG', long_score, latest['close']
    elif short_score > long_score and short_score >= min_strength: return 'SHORT', short_score, latest['close']
    return None, max(long_score, short_score), latest['close']


# ============================================================================
# CONFIG DEFINITIONS
# ============================================================================
def get_sl_for_atr(sl_tiers, atr_pct):
    for atr_min, atr_max, sl in sl_tiers:
        if atr_min <= atr_pct < atr_max:
            return sl
    return 0.8

def get_tp_for_atr(tp_tiers, atr_pct):
    if tp_tiers is None:
        return TAKE_PROFIT_PCT
    for atr_min, atr_max, tp in tp_tiers:
        if atr_min <= atr_pct < atr_max:
            return tp
    return TAKE_PROFIT_PCT


CONFIGS = {}

# ---- M8 BASELINE ----
CONFIGS['M8'] = {
    'name': 'M8 BASELINE (3T SL only)',
    'sl_tiers': M8_SL_TIERS,
    'tp_tiers': None,  # Fixed 8%
    'cooldown': 60, 'max_pos': 5,
    'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
}

# ---- v2.9.0 BASELINE for reference ----
CONFIGS['V29'] = {
    'name': 'v2.9.0 BASELINE (fixed 0.8% SL)',
    'sl_tiers': [(0, 99, 0.8)],
    'tp_tiers': None,
    'cooldown': 60, 'max_pos': 5,
    'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
}

# ============================================================================
# SECTION 1: DYNAMIC TP (on top of M8 SL)
# ============================================================================
# 2-tier TP: different TP for calm vs volatile
tp_2tier = [
    # (atr_thresh, tp_calm, tp_volatile)
    (1.0, 6.0, 8.0),    # TP1: calmer → 6%, volatile → 8%
    (1.0, 6.0, 10.0),   # TP2: calmer → 6%, volatile → 10%
    (1.0, 8.0, 10.0),   # TP3: calmer → 8%, volatile → 10%
    (1.0, 8.0, 12.0),   # TP4: calmer → 8%, volatile → 12%
    (1.5, 6.0, 8.0),    # TP5
    (1.5, 6.0, 10.0),   # TP6
    (1.5, 8.0, 10.0),   # TP7
    (1.5, 8.0, 12.0),   # TP8
]
for i, (thresh, tp_calm, tp_vol) in enumerate(tp_2tier):
    key = f'TP{i+1}'
    CONFIGS[key] = {
        'name': f'M8 + TP: ATR<{thresh}%→{tp_calm}% | >{thresh}%→{tp_vol}%',
        'sl_tiers': M8_SL_TIERS,
        'tp_tiers': [(0, thresh, tp_calm), (thresh, 99, tp_vol)],
        'cooldown': 60, 'max_pos': 5,
        'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
    }

# 3-tier TP matching SL tiers
tp_3tier = [
    # (calm_tp, normal_tp, volatile_tp)
    (5.0, 8.0, 10.0),   # TP9
    (6.0, 8.0, 10.0),   # TP10
    (6.0, 8.0, 12.0),   # TP11
    (8.0, 8.0, 10.0),   # TP12 — only change volatile
]
for i, (tp_c, tp_n, tp_v) in enumerate(tp_3tier):
    key = f'TP{i+9}'
    CONFIGS[key] = {
        'name': f'M8 + 3T-TP: <0.8%→{tp_c}% | 0.8-1.5%→{tp_n}% | >1.5%→{tp_v}%',
        'sl_tiers': M8_SL_TIERS,
        'tp_tiers': [(0, 0.8, tp_c), (0.8, 1.5, tp_n), (1.5, 99, tp_v)],
        'cooldown': 60, 'max_pos': 5,
        'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
    }

# ============================================================================
# SECTION 2: COOLDOWN VARIATIONS (on M8)
# ============================================================================
for cd in [30, 45, 90, 120]:
    CONFIGS[f'CD{cd}'] = {
        'name': f'M8 + cooldown {cd}min',
        'sl_tiers': M8_SL_TIERS, 'tp_tiers': None,
        'cooldown': cd, 'max_pos': 5,
        'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
    }

# ============================================================================
# SECTION 3: MAX POSITIONS (on M8)
# ============================================================================
for mp in [3, 4, 7]:
    CONFIGS[f'MP{mp}'] = {
        'name': f'M8 + max {mp} positions',
        'sl_tiers': M8_SL_TIERS, 'tp_tiers': None,
        'cooldown': 60, 'max_pos': mp,
        'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
    }

# ============================================================================
# SECTION 4: SIGNAL STRENGTH (on M8)
# ============================================================================
for ss, sv in [(0.40, 0.35), (0.50, 0.45), (0.55, 0.50), (0.35, 0.30)]:
    CONFIGS[f'SS{int(ss*100)}'] = {
        'name': f'M8 + signal {ss}/{sv}',
        'sl_tiers': M8_SL_TIERS, 'tp_tiers': None,
        'cooldown': 60, 'max_pos': 5,
        'min_str': ss, 'min_str_vol': sv, 'min_adx': 25,
    }

# ============================================================================
# SECTION 5: ADX MINIMUM (on M8)
# ============================================================================
for adx_min in [20, 22, 28, 30]:
    CONFIGS[f'ADX{adx_min}'] = {
        'name': f'M8 + ADX min {adx_min}',
        'sl_tiers': M8_SL_TIERS, 'tp_tiers': None,
        'cooldown': 60, 'max_pos': 5,
        'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': adx_min,
    }

# ============================================================================
# SECTION 6: BEST COMBOS (filled after sections 1-5 insights)
# Preloaded with likely winners
# ============================================================================
# Combo 1: M8 SL + volatile TP boost (10%)
CONFIGS['C1'] = {
    'name': 'COMBO: M8 + TP 10% in high vol',
    'sl_tiers': M8_SL_TIERS,
    'tp_tiers': [(0, 1.5, 8.0), (1.5, 99, 10.0)],
    'cooldown': 60, 'max_pos': 5,
    'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
}

# Combo 2: M8 SL + 3T TP + shorter cooldown
CONFIGS['C2'] = {
    'name': 'COMBO: M8 + 3T-TP(6/8/10) + CD45',
    'sl_tiers': M8_SL_TIERS,
    'tp_tiers': [(0, 0.8, 6.0), (0.8, 1.5, 8.0), (1.5, 99, 10.0)],
    'cooldown': 45, 'max_pos': 5,
    'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
}

# Combo 3: M8 SL + TP 10% high vol + max 4 pos
CONFIGS['C3'] = {
    'name': 'COMBO: M8 + TP10% hv + MP4',
    'sl_tiers': M8_SL_TIERS,
    'tp_tiers': [(0, 1.5, 8.0), (1.5, 99, 10.0)],
    'cooldown': 60, 'max_pos': 4,
    'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
}

# Combo 4: M8 SL + TP 12% high vol (let winners run more)
CONFIGS['C4'] = {
    'name': 'COMBO: M8 + TP12% in high vol',
    'sl_tiers': M8_SL_TIERS,
    'tp_tiers': [(0, 1.5, 8.0), (1.5, 99, 12.0)],
    'cooldown': 60, 'max_pos': 5,
    'min_str': 0.45, 'min_str_vol': 0.40, 'min_adx': 25,
}

# Combo 5: M8 SL + lower signal threshold (more trades)
CONFIGS['C5'] = {
    'name': 'COMBO: M8 + signal 0.40/0.35',
    'sl_tiers': M8_SL_TIERS,
    'tp_tiers': None,
    'cooldown': 60, 'max_pos': 5,
    'min_str': 0.40, 'min_str_vol': 0.35, 'min_adx': 25,
}

# Combo 6: Full — M8 SL + 3T TP + CD45 + signal 0.40
CONFIGS['C6'] = {
    'name': 'FULL: M8 + 3T-TP + CD45 + sig0.40',
    'sl_tiers': M8_SL_TIERS,
    'tp_tiers': [(0, 0.8, 6.0), (0.8, 1.5, 8.0), (1.5, 99, 10.0)],
    'cooldown': 45, 'max_pos': 5,
    'min_str': 0.40, 'min_str_vol': 0.35, 'min_adx': 25,
}


# ============================================================================
# SIMULATION
# ============================================================================
def run_config(config_key, config, coin_data, regimes, funding_data, test_times):
    all_trades = []
    open_positions = []
    cooldowns = {}
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0

    cooldown_min = config['cooldown']
    max_pos = config['max_pos']

    for step, current_time in enumerate(test_times):
        # ---- Exits ----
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
                capital += pnl
                cooldowns[sym] = current_time
                positions_to_close.append(pos)
        for pos in positions_to_close: open_positions.remove(pos)

        if step % 96 == 0:
            if capital > peak_capital: peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown: max_drawdown = dd

        if len(open_positions) >= max_pos or capital <= 0: continue
        regime_info = get_regime_at(regimes, current_time)

        for symbol in coin_data:
            if len(open_positions) >= max_pos: break
            if any(p['symbol'] == symbol for p in open_positions): continue
            df_15m = coin_data[symbol]['15m']
            if current_time not in df_15m.index: continue
            loc = df_15m.index.get_loc(current_time)
            if loc < 50: continue
            window = df_15m.iloc[max(0, loc - 100):loc + 1]

            signal, strength, price = generate_signal(
                window, symbol,
                min_str=config['min_str'],
                min_str_vol=config['min_str_vol'],
                min_adx=config['min_adx']
            )
            if signal is None: continue

            if symbol in BLACKLISTED_PAIRS: continue
            if current_time.hour in BAD_TRADING_HOURS: continue
            if current_time.weekday() in BAD_TRADING_DAYS: continue
            if symbol in cooldowns:
                if (current_time - cooldowns[symbol]).total_seconds() / 60 < cooldown_min: continue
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

            # ---- Dynamic SL/TP based on ATR ----
            latest = window.iloc[-1]
            atr_pct = latest.get('atr_pct', np.nan)
            if pd.isna(atr_pct): atr_pct = 1.0

            trade_sl_pct = get_sl_for_atr(config['sl_tiers'], atr_pct)
            trade_tp_pct = get_tp_for_atr(config.get('tp_tiers'), atr_pct)

            entry_price = price
            risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
            stop_distance = trade_sl_pct / 100
            position_value = risk_amount / stop_distance if stop_distance > 0 else risk_amount * 10
            max_pv = capital * (MAX_POSITION_SIZE_PCT / 100) * LEVERAGE
            position_value = min(position_value, max_pv)
            position_value *= regime_info['size_multiplier']

            if signal == 'LONG':
                sl = entry_price * (1 - trade_sl_pct / 100)
                tp = entry_price * (1 + trade_tp_pct / 100)
            else:
                sl = entry_price * (1 + trade_sl_pct / 100)
                tp = entry_price * (1 - trade_tp_pct / 100)

            open_positions.append({'symbol': symbol, 'side': signal,
                'entry_price': entry_price, 'entry_time': current_time,
                'stop_loss': sl, 'take_profit': tp,
                'strength': strength, 'position_value': position_value})

    # Results
    if not all_trades:
        return {'key': config_key, 'name': config['name'], 'pnl': 0, 'trades': 0,
                'win_rate': 0, 'pf': 0, 'dd': 0, 'neg_months': 0, 'tp': 0, 'sl': 0}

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
            'total_months': len(monthly), 'tp': tp_hits, 'sl': sl_hits, 'monthly': dict(monthly)}


# ============================================================================
# MAIN
# ============================================================================
def main():
    print(f"\n📁 Loading cached data...")
    sys.path.insert(0, os.path.dirname(__file__))
    from download_data import load_cached

    btc_daily = load_cached('BTCUSDT', '1d')
    regimes = classify_btc_regime(btc_daily)
    print(f"   BTC regime: {len(regimes)} days")

    coin_data = {}
    for symbol in TEST_COINS:
        df_15m = load_cached(symbol, '15m')
        df_1h = load_cached(symbol, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None and len(df_1h) > 50: df_1h = add_all_indicators(df_1h)
            coin_data[symbol] = {'15m': df_15m, '1h': df_1h}
    print(f"   Loaded {len(coin_data)} coins")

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

    all_times = set()
    for sym, data in coin_data.items(): all_times.update(data['15m'].index)
    all_times = sorted(all_times)
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=365))
    test_times = [t for t in all_times if t >= cutoff]
    print(f"   Period: {test_times[0]} → {test_times[-1]} ({len(test_times)} steps)")

    total_configs = len(CONFIGS)
    print(f"\n{'='*80}")
    print(f"  M8+ PARAMETER SWEEP — {total_configs} configs")
    print(f"  M8 baseline: 3T SL (0.6/0.8/1.5%), fixed 8% TP, $+425.35")
    print(f"{'='*80}")

    results = []
    for i, (key, config) in enumerate(sorted(CONFIGS.items())):
        pct = (i / total_configs) * 100
        print(f"  [{key:<5}] {config['name']:<45} ({i+1}/{total_configs}, {pct:.0f}%)", end='', flush=True)
        r = run_config(key, config, coin_data, regimes, funding_data, test_times)
        print(f"  → ${r['pnl']:>+8.2f} | PF {r['pf']:.2f} | WR {r['win_rate']:.1f}% | DD {r['dd']:.1f}% | Neg {r['neg_months']}/{r.get('total_months','?')}")
        results.append(r)

    # Sort
    results.sort(key=lambda x: x['pnl'], reverse=True)
    m8_pnl = next((r['pnl'] for r in results if r['key'] == 'M8'), 425.35)

    print(f"\n{'='*80}")
    print(f"  TOP 15 RESULTS (sorted by PnL)")
    print(f"{'='*80}")
    print(f"\n  {'#':>3} {'Key':<6} {'Name':<45} {'PnL':>10} {'Δ vs M8':>10} {'PF':>6} {'WR%':>7} {'DD%':>7} {'Neg':>5} {'TP':>4}")
    print(f"  {'-'*3} {'-'*6} {'-'*45} {'-'*10} {'-'*10} {'-'*6} {'-'*7} {'-'*7} {'-'*5} {'-'*4}")

    for i, r in enumerate(results[:15]):
        delta = r['pnl'] - m8_pnl
        marker = "✅" if delta > 0 else ("  " if r['key'] == 'M8' else "")
        neg_str = f"{r['neg_months']}/{r.get('total_months', '?')}"
        print(f"  {i+1:>3} {r['key']:<6} {r['name']:<45} ${r['pnl']:>+8.2f} ${delta:>+8.2f} {r['pf']:>5.2f} {r['win_rate']:>6.1f}% {r['dd']:>6.1f}% {neg_str:>5} {r['tp']:>4} {marker}")

    # Best
    best = results[0]
    print(f"\n  🏆 BEST: [{best['key']}] {best['name']}")
    print(f"     PnL: ${best['pnl']:+.2f} (Δ ${best['pnl'] - m8_pnl:+.2f} vs M8)")
    print(f"     PF: {best['pf']:.2f} | WR: {best['win_rate']:.1f}% | DD: {best['dd']:.1f}% | Neg: {best['neg_months']}/{best.get('total_months','?')}")

    if 'monthly' in best:
        print(f"\n     Monthly PnL:")
        for m in sorted(best['monthly'].keys()):
            marker = "✅" if best['monthly'][m] >= 0 else "❌"
            print(f"       {m}: ${best['monthly'][m]:+.2f} {marker}")

    # Zero neg months
    zero_neg = [r for r in results if r['neg_months'] == 0]
    if zero_neg:
        best_z = zero_neg[0]
        print(f"\n  🌟 BEST WITH 0 NEG MONTHS: [{best_z['key']}] {best_z['name']}")
        print(f"     PnL: ${best_z['pnl']:+.2f} | PF: {best_z['pf']:.2f} | DD: {best_z['dd']:.1f}%")

    # By section
    sections = {
        'TP': [r for r in results if r['key'].startswith('TP')],
        'Cooldown': [r for r in results if r['key'].startswith('CD')],
        'Max Pos': [r for r in results if r['key'].startswith('MP')],
        'Signal': [r for r in results if r['key'].startswith('SS')],
        'ADX': [r for r in results if r['key'].startswith('ADX')],
        'Combo': [r for r in results if r['key'].startswith('C')],
    }
    print(f"\n  📊 BEST PER SECTION:")
    for section, items in sections.items():
        if items:
            best_s = max(items, key=lambda x: x['pnl'])
            delta = best_s['pnl'] - m8_pnl
            marker = "✅" if delta > 0 else "❌"
            print(f"     {section:<12} [{best_s['key']}] {best_s['name']:<40} ${best_s['pnl']:+.2f} (Δ${delta:+.2f}) {marker}")

    print(f"\n✅ Done! Tested {total_configs} configurations.")


if __name__ == '__main__':
    main()
