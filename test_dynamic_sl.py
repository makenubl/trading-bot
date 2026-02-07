#!/usr/bin/env python3
"""
Config F Deep Sweep — Dynamic SL Optimization
===============================================
Tests all permutations of:
  - ATR threshold: when to widen SL (1.0%, 1.2%, 1.5%, 1.8%, 2.0%)
  - Widened SL: what to widen to (1.0%, 1.2%, 1.5%, 1.8%, 2.0%)
  - Also test 3-tier SL: different SL for low/mid/high ATR

Baseline: v2.9.0 = fixed 0.8% SL always
Config F winner: ATR > 1.5% → SL 1.2%

Usage:
  python test_dynamic_sl.py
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
STOP_LOSS_PCT = 0.8
TAKE_PROFIT_PCT = 8.0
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
        if htf_rsi < htf_rsi_prev and htf_rsi < 45: return False, f"Declining RSI"
    elif signal_type == 'SHORT':
        if htf_latest['trend'] == 1: return False, "HTF uptrend"
        if htf_rsi > htf_rsi_prev and htf_rsi > 55: return False, f"Rising RSI"
    return True, None

def generate_signal(df, symbol):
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
    min_strength = MIN_SIGNAL_STRENGTH_VOLATILE if is_volatile else MIN_SIGNAL_STRENGTH
    if long_score > short_score and long_score >= min_strength: return 'LONG', long_score, latest['close']
    elif short_score > long_score and short_score >= min_strength: return 'SHORT', short_score, latest['close']
    return None, max(long_score, short_score), latest['close']


# ============================================================================
# CONFIG DEFINITIONS — Dynamic SL Deep Sweep
# ============================================================================
CONFIGS = {}

# Baseline
CONFIGS['A0'] = {'name': 'v2.9.0 BASELINE (0.8% fixed)', 'tiers': [(0, 99, 0.8)]}

# ---- 2-TIER: ATR threshold × widened SL ----
# Format: (atr_threshold, widened_sl)
two_tier_params = [
    # ATR thresholds
    (1.0, 1.0), (1.0, 1.2), (1.0, 1.5), (1.0, 1.8),
    (1.2, 1.0), (1.2, 1.2), (1.2, 1.5), (1.2, 1.8),
    (1.5, 1.0), (1.5, 1.2), (1.5, 1.5), (1.5, 1.8), (1.5, 2.0),
    (1.8, 1.0), (1.8, 1.2), (1.8, 1.5), (1.8, 2.0),
    (2.0, 1.0), (2.0, 1.2), (2.0, 1.5), (2.0, 2.0),
]

for i, (thresh, sl) in enumerate(two_tier_params):
    key = f'T{i+1:02d}'
    CONFIGS[key] = {
        'name': f'ATR>{thresh}% → SL {sl}%',
        'tiers': [(0, thresh, 0.8), (thresh, 99, sl)],
    }

# ---- 3-TIER: low/mid/high ATR ----
three_tier_params = [
    # (low_max, low_sl, mid_max, mid_sl, high_sl) — low=calm, mid=normal, high=wild
    (0.8, 0.5, 1.5, 0.8, 1.2),   # Tighter SL in calm, wider in wild
    (0.8, 0.6, 1.5, 0.8, 1.2),
    (0.8, 0.8, 1.5, 0.8, 1.2),   # Same as 2-tier but explicit
    (1.0, 0.5, 1.8, 0.8, 1.5),
    (1.0, 0.6, 1.8, 0.8, 1.2),
    (1.0, 0.8, 2.0, 0.8, 1.5),
    (0.8, 0.5, 1.5, 0.8, 1.5),
    (0.8, 0.6, 1.5, 0.8, 1.5),
]

for i, (lm, ls, mm, ms, hs) in enumerate(three_tier_params):
    key = f'M{i+1}'
    CONFIGS[key] = {
        'name': f'3T: <{lm}%→{ls}% | {lm}-{mm}%→{ms}% | >{mm}%→{hs}%',
        'tiers': [(0, lm, ls), (lm, mm, ms), (mm, 99, hs)],
    }


def get_sl_for_atr(tiers, atr_pct):
    """Get SL% based on ATR% and tier config"""
    for atr_min, atr_max, sl in tiers:
        if atr_min <= atr_pct < atr_max:
            return sl
    return 0.8  # default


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

        if len(open_positions) >= MAX_OPEN_POSITIONS or capital <= 0: continue
        regime_info = get_regime_at(regimes, current_time)

        for symbol in coin_data:
            if len(open_positions) >= MAX_OPEN_POSITIONS: break
            if any(p['symbol'] == symbol for p in open_positions): continue
            df_15m = coin_data[symbol]['15m']
            if current_time not in df_15m.index: continue
            loc = df_15m.index.get_loc(current_time)
            if loc < 50: continue
            window = df_15m.iloc[max(0, loc - 100):loc + 1]

            signal, strength, price = generate_signal(window, symbol)
            if signal is None: continue

            if symbol in BLACKLISTED_PAIRS: continue
            if current_time.hour in BAD_TRADING_HOURS: continue
            if current_time.weekday() in BAD_TRADING_DAYS: continue
            if symbol in cooldowns:
                if (current_time - cooldowns[symbol]).total_seconds() / 60 < TRADE_COOLDOWN_MINUTES: continue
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

            # ---- DYNAMIC SL based on ATR ----
            latest = window.iloc[-1]
            atr_pct = latest.get('atr_pct', np.nan)
            if pd.isna(atr_pct): atr_pct = 1.0

            trade_sl_pct = get_sl_for_atr(config['tiers'], atr_pct)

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

    # Results
    if not all_trades:
        return {'key': config_key, 'name': config['name'], 'pnl': 0, 'trades': 0, 'win_rate': 0, 'pf': 0, 'dd': 0, 'neg_months': 0, 'tp': 0, 'sl': 0}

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
        monthly[t['entry_time'].strftime('%Y-%m')] += t['pnl']
    neg_months = sum(1 for v in monthly.values() if v < 0)

    return {'key': config_key, 'name': config['name'], 'pnl': total_pnl, 'trades': total,
            'win_rate': wr, 'pf': pf, 'dd': max_drawdown, 'neg_months': neg_months,
            'total_months': len(monthly), 'tp': tp_hits, 'sl': sl_hits,
            'monthly': dict(monthly)}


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

    # ---- Run all configs ----
    total_configs = len(CONFIGS)
    print(f"\n{'='*80}")
    print(f"  DYNAMIC SL DEEP SWEEP — {total_configs} configs")
    print(f"{'='*80}")

    results = []
    for i, (key, config) in enumerate(sorted(CONFIGS.items())):
        pct = (i / total_configs) * 100
        print(f"  [{key}] {config['name']:<45} ({i+1}/{total_configs}, {pct:.0f}%)", end='', flush=True)
        r = run_config(key, config, coin_data, regimes, funding_data, test_times)
        pnl_str = f"${r['pnl']:+.2f}"
        print(f"  → {pnl_str:>10} | PF {r['pf']:.2f} | WR {r['win_rate']:.1f}% | DD {r['dd']:.1f}% | Neg {r['neg_months']}/{r.get('total_months','?')}")
        results.append(r)

    # ---- Sort by PnL ----
    results.sort(key=lambda x: x['pnl'], reverse=True)
    baseline = next((r for r in results if r['key'] == 'A0'), None)
    baseline_pnl = baseline['pnl'] if baseline else 356.26

    print(f"\n{'='*80}")
    print(f"  TOP 15 RESULTS (sorted by PnL)")
    print(f"{'='*80}")
    print(f"\n  {'#':>3} {'Key':<5} {'Name':<45} {'PnL':>10} {'Δ':>10} {'PF':>6} {'WR%':>7} {'DD%':>7} {'Neg':>5} {'TP':>4} {'SL':>4}")
    print(f"  {'-'*3} {'-'*5} {'-'*45} {'-'*10} {'-'*10} {'-'*6} {'-'*7} {'-'*7} {'-'*5} {'-'*4} {'-'*4}")

    for i, r in enumerate(results[:15]):
        delta = r['pnl'] - baseline_pnl
        marker = "✅" if delta > 0 else "  "
        neg_str = f"{r['neg_months']}/{r.get('total_months', '?')}"
        print(f"  {i+1:>3} {r['key']:<5} {r['name']:<45} ${r['pnl']:>+8.2f} ${delta:>+8.2f} {r['pf']:>5.2f} {r['win_rate']:>6.1f}% {r['dd']:>6.1f}% {neg_str:>5} {r['tp']:>4} {r['sl']:>4} {marker}")

    # ---- Also show worst 5 ----
    print(f"\n  WORST 5:")
    for r in results[-5:]:
        delta = r['pnl'] - baseline_pnl
        neg_str = f"{r['neg_months']}/{r.get('total_months', '?')}"
        print(f"      {r['key']:<5} {r['name']:<45} ${r['pnl']:>+8.2f} ${delta:>+8.2f} PF {r['pf']:.2f}")

    # ---- Best overall ----
    best = results[0]
    print(f"\n  🏆 BEST: [{best['key']}] {best['name']}")
    print(f"     PnL: ${best['pnl']:+.2f} (Δ ${best['pnl'] - baseline_pnl:+.2f} vs baseline)")
    print(f"     PF: {best['pf']:.2f} | WR: {best['win_rate']:.1f}% | DD: {best['dd']:.1f}% | Neg months: {best['neg_months']}/{best.get('total_months','?')}")

    # Show monthly for best
    if 'monthly' in best:
        print(f"\n     Monthly PnL:")
        for m in sorted(best['monthly'].keys()):
            marker = "✅" if best['monthly'][m] >= 0 else "❌"
            print(f"       {m}: ${best['monthly'][m]:+.2f} {marker}")

    # ---- Best with 0 negative months ----
    zero_neg = [r for r in results if r['neg_months'] == 0]
    if zero_neg:
        best_zero = zero_neg[0]
        print(f"\n  🌟 BEST WITH 0 NEG MONTHS: [{best_zero['key']}] {best_zero['name']}")
        print(f"     PnL: ${best_zero['pnl']:+.2f} | PF: {best_zero['pf']:.2f} | DD: {best_zero['dd']:.1f}%")

    # ---- Best risk-adjusted (PnL / DD) ----
    for r in results:
        r['risk_adj'] = r['pnl'] / r['dd'] if r['dd'] > 0 else 0
    risk_sorted = sorted(results, key=lambda x: x['risk_adj'], reverse=True)
    best_risk = risk_sorted[0]
    print(f"\n  📐 BEST RISK-ADJUSTED (PnL/DD): [{best_risk['key']}] {best_risk['name']}")
    print(f"     PnL: ${best_risk['pnl']:+.2f} | DD: {best_risk['dd']:.1f}% | Ratio: {best_risk['risk_adj']:.2f}")

    print(f"\n✅ Done! Tested {total_configs} configurations.")


if __name__ == '__main__':
    main()
