#!/usr/bin/env python3
"""
v3.0.0 Production-Accurate Backtest
=======================================================
Tests the EXACT strategy + ALL filters running in production:

  ✅ MultiFactorStrategy signal logic (inline replica)
  ✅ HTF (1h) trend validation
  ✅ BTC Regime Detection (daily EMA50/EMA200) → shorts-only in BEAR
  ✅ Blacklist filter (27 coins)
  ✅ Bad hours filter [0, 3, 4, 6, 20, 21 UTC]
  ✅ Bad days filter [Mon, Wed, Fri, Sun]
  ✅ Trade cooldown (60 min per symbol)
  ✅ ADX minimum filter (< 25 = skip)
  ✅ Breakeven DISABLED (99%)
  ✅ Fee deduction 0.04% per side
  ✅ 5x leverage, Dynamic SL (0.6/0.8/1.5%), 8.0% TP
  ✅ Max 5 concurrent positions
  ✅ Funding rate filter (skip shorts when FR < -0.01%)
  ✅ v3.0.0: Dynamic SL based on ATR% tiers
  ✅ v3.0.0: Signal threshold 0.39/0.34
  ✅ Equity curve tracking & max drawdown

Usage:
  python backtest_v231.py 30      # 30-day backtest
  python backtest_v231.py 90      # 90-day backtest
  python backtest_v231.py 180     # 6-month backtest
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone
from binance.client import Client
import os
import sys
import math
import bisect
from dotenv import load_dotenv

load_dotenv()

# ============================================================================
# EXACT v2.3.1 PRODUCTION SETTINGS
# ============================================================================
LEVERAGE = 5
STOP_LOSS_PCT = 0.8          # % — fallback SL (v3.0.0 uses dynamic tiers)
TAKE_PROFIT_PCT = 8.0        # % — v2.8.0: Round 3 combo winner (was 6.0%)
BREAKEVEN_ACTIVATION_PCT = 99.0  # DISABLED — v2.5.0 OPTIMAL (was 2.0%)
BREAKEVEN_BUFFER_PCT = 0.1     # 0.1% buffer above entry
MIN_SIGNAL_STRENGTH = 0.39     # v3.0.0: lowered from 0.45 (1-year sweep winner)
MIN_SIGNAL_STRENGTH_VOLATILE = 0.34  # v3.0.0: lowered from 0.40
STARTING_CAPITAL = 40.0
RISK_PER_TRADE_PCT = 0.5      # 0.5% risk per trade (from settings.py)
MAX_POSITION_SIZE_PCT = 15    # Max 15% of capital per position
TRADING_FEE_PCT = 0.04       # 0.04% taker fee per side
TRADE_COOLDOWN_MINUTES = 60    # v2.5.0 OPTIMAL

# v3.0.0: Dynamic SL based on ATR% tiers (M8 winner from 30-config sweep)
DYNAMIC_SL_ENABLED = True
DYNAMIC_SL_TIERS = [
    (0.0, 0.8, 0.6),   # Calm: ATR < 0.8% → tight 0.6% SL
    (0.8, 1.5, 0.8),   # Normal: ATR 0.8-1.5% → standard 0.8% SL
    (1.5, 99.0, 1.5),  # Volatile: ATR > 1.5% → wide 1.5% SL
]
MAX_OPEN_POSITIONS = 5         # v2.5.0 OPTIMAL
MIN_ADX_THRESHOLD = 25         # v2.5.0 OPTIMAL
MIN_VOLUME_RATIO = 0.5

# RSI thresholds from settings.py
RSI_OVERSOLD = 45
RSI_OVERBOUGHT = 55

# v2.3.1 FILTERS
BAD_TRADING_HOURS = [0, 3, 4, 6, 20, 21]  # v2.6.0: added 00/03/04 UTC
BAD_TRADING_DAYS = [0, 2, 4, 6]    # v2.6.0: added Sunday (8.6% WR, -$9.19)
REGIME_DETECTION_ENABLED = True
REGIME_BULL_ACTION = 'pause'

BLACKLISTED_PAIRS = [
    "1000SHIBUSDT", "STXUSDT", "LINKUSDT", "ADAUSDT", "INJUSDT",
    "TIAUSDT", "SENTUSDT", "BTCUSDT", "ETHUSDT", "LUNAUSDT",
    "USTCUSDT", "AVAXUSDT", "RENDERUSDT", "APTUSDT", "BNBUSDT",
    "LTCUSDT", "ARBUSDT", "SEIUSDT",
    # v2.4.0 — 90-day backtest bleeders
    "ENAUSDT", "SUIUSDT", "FETUSDT",
    # v2.6.0 — deep analysis losers (150-day)
    "OPUSDT", "AAVEUSDT", "TRXUSDT", "1000BONKUSDT",
    # v2.7.0 — 1-year optimization (365d backtest, 17 configs tested)
    "DOTUSDT", "NEARUSDT",
]

# v2.9.0: Funding rate filter — skip shorts when funding < threshold (crowded shorts)
FUNDING_SKIP_SHORTS_ENABLED = True
FUNDING_SKIP_SHORTS_THRESHOLD = -0.0001  # Raw rate: -0.01% = -0.0001

# Coins to test — production static + dynamic scanner typical picks
# Excludes blacklisted coins
TEST_COINS = [
    # Static pairs (production) — fixed symbols for Binance futures
    'DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT', 'WIFUSDT',
    # Dynamic scanner typical picks (profitable in 90d backtest)
    'XRPUSDT', 'NEARUSDT', 'DOTUSDT',
    # Extra test coins for diversity
    'ALGOUSDT',
]

# Remove blacklisted from test list
TEST_COINS = [c for c in TEST_COINS if c not in BLACKLISTED_PAIRS]

VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'ALPACA',
                  'BNX', 'ALPHA', 'PORT3', 'BSW', 'NEIRO', 'VIDT', 'TANSSI', 'EPT']


# ============================================================================
# INDICATORS (exact copy from production)
# ============================================================================
def add_all_indicators(df):
    """Add all technical indicators — mirrors TechnicalIndicators.add_all_indicators"""
    # EMAs
    df['ema_fast'] = df['close'].ewm(span=9, adjust=False).mean()
    df['ema_medium'] = df['close'].ewm(span=21, adjust=False).mean()
    df['ema_slow'] = df['close'].ewm(span=50, adjust=False).mean()

    # Trend
    df['trend'] = 0
    df.loc[(df['ema_fast'] > df['ema_medium']) & (df['ema_medium'] > df['ema_slow']), 'trend'] = 1
    df.loc[(df['ema_fast'] < df['ema_medium']) & (df['ema_medium'] < df['ema_slow']), 'trend'] = -1

    # RSI
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / loss
    df['rsi'] = 100 - (100 / (1 + rs))

    # MACD
    exp1 = df['close'].ewm(span=12, adjust=False).mean()
    exp2 = df['close'].ewm(span=26, adjust=False).mean()
    df['macd'] = exp1 - exp2
    df['macd_signal'] = df['macd'].ewm(span=9, adjust=False).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']

    # Bollinger Bands
    df['bb_mid'] = df['close'].rolling(20).mean()
    df['bb_std'] = df['close'].rolling(20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * df['bb_std']
    df['bb_lower'] = df['bb_mid'] - 2 * df['bb_std']
    df['bb_width'] = (df['bb_upper'] - df['bb_lower']) / df['bb_mid']
    df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])

    # Volume
    df['volume_ma'] = df['volume'].rolling(20).mean()
    df['volume_ratio'] = df['volume'] / df['volume_ma']

    # ATR
    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()

    # ADX
    plus_dm = df['high'].diff()
    minus_dm = -df['low'].diff()
    plus_dm[plus_dm < 0] = 0
    minus_dm[minus_dm < 0] = 0
    tr14 = tr.rolling(14).sum()
    plus_di = 100 * (plus_dm.rolling(14).sum() / tr14)
    minus_di = 100 * (minus_dm.rolling(14).sum() / tr14)
    dx = 100 * np.abs(plus_di - minus_di) / (plus_di + minus_di)
    df['adx'] = dx.rolling(14).mean()

    # Stochastic
    low_14 = df['low'].rolling(14).min()
    high_14 = df['high'].rolling(14).max()
    df['stoch_k'] = 100 * (df['close'] - low_14) / (high_14 - low_14)
    df['stoch_d'] = df['stoch_k'].rolling(3).mean()

    # OBV
    df['obv'] = (np.sign(df['close'].diff()) * df['volume']).fillna(0).cumsum()
    df['obv_ema'] = df['obv'].ewm(span=20, adjust=False).mean()

    return df


# ============================================================================
# BTC REGIME DETECTION (exact replica of core/regime_detector.py)
# ============================================================================
def classify_btc_regime(btc_daily_df):
    """
    Classify market regime from BTC daily data.
    Returns dict with regime, allow_longs, allow_shorts, size_multiplier
    per each date so the backtest can look up regime at any point in time.
    """
    df = btc_daily_df.copy()
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
    df['ema200'] = df['close'].ewm(span=200, adjust=False).mean()

    # ATR for volatility
    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    df['avg_atr'] = df['atr'].rolling(20).mean()
    df['atr_ratio'] = df['atr'] / df['avg_atr']

    # ADX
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
        ema50 = row['ema50']
        ema200 = row['ema200']
        price = row['close']
        adx = row['adx'] if not pd.isna(row['adx']) else 20.0
        atr_ratio = row['atr_ratio'] if not pd.isna(row['atr_ratio']) else 1.0

        # Classify
        if atr_ratio > 1.8 and adx > 30:
            regime = 'VOLATILE'
        elif ema50 > ema200 and price > ema200:
            regime = 'BULL'
        elif ema50 < ema200 and price < ema200:
            regime = 'BEAR'
        else:
            regime = 'SIDEWAYS'

        # Trading permissions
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
            allow_longs, allow_shorts, size_mult = False, True, 1.0  # v2.8.0: full size
        elif regime == 'VOLATILE':
            allow_longs, allow_shorts, size_mult = False, True, 0.5
        else:
            allow_longs, allow_shorts, size_mult = False, True, 1.0

        # Store by date (for lookup from 15m candle timestamps)
        date_key = idx.date() if hasattr(idx, 'date') else idx
        regimes[date_key] = {
            'regime': regime,
            'allow_longs': allow_longs,
            'allow_shorts': allow_shorts,
            'size_multiplier': size_mult,
            'btc_price': price,
            'ema50': ema50,
            'ema200': ema200,
        }

    return regimes


def get_regime_at(regimes_dict, timestamp):
    """Look up regime for a given timestamp (uses the most recent daily close)"""
    if not regimes_dict:
        return {'regime': 'BEAR', 'allow_longs': False, 'allow_shorts': True, 'size_multiplier': 1.0}

    target_date = timestamp.date() if hasattr(timestamp, 'date') else timestamp
    # Find the most recent regime on or before this date
    available_dates = sorted(regimes_dict.keys())
    best = None
    for d in available_dates:
        if d <= target_date:
            best = d
    if best:
        return regimes_dict[best]
    # Default BEAR
    return {'regime': 'BEAR', 'allow_longs': False, 'allow_shorts': True, 'size_multiplier': 1.0}


# ============================================================================
# SIGNAL GENERATION (exact replica of MultiFactorStrategy.analyze())
# ============================================================================
def generate_signal(df, symbol):
    """Generate signal exactly like MultiFactorStrategy.analyze() v2.3.1"""
    if len(df) < 50:
        return None, 0, 0

    latest = df.iloc[-1]
    prev = df.iloc[-2]

    long_score = 0.0
    short_score = 0.0

    volume_ratio = latest['volume_ratio'] if not pd.isna(latest.get('volume_ratio', np.nan)) else 1.0
    price_change_1h = 0.0

    # MOMENTUM DETECTION (4 x 15m = 1 hour)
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
    if trend == 1:
        long_score += 0.25
    elif trend == -1:
        short_score += 0.25

    if latest['close'] > latest['ema_fast'] > latest['ema_medium']:
        long_score += 0.05
    elif latest['close'] < latest['ema_fast'] < latest['ema_medium']:
        short_score += 0.05

    # RSI
    rsi = latest['rsi']
    if not pd.isna(rsi):
        if rsi < RSI_OVERSOLD:
            long_score += 0.15
        elif rsi > RSI_OVERBOUGHT:
            short_score += 0.15
        elif 40 <= rsi <= 60:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05

    # RSI divergence (bearish/bullish)
    if not pd.isna(rsi) and not pd.isna(prev.get('rsi', np.nan)):
        if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']:
            short_score += 0.05
        elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']:
            long_score += 0.05

    # MACD
    macd_hist = latest['macd_hist']
    prev_macd_hist = prev['macd_hist']
    if not pd.isna(macd_hist) and not pd.isna(prev_macd_hist):
        if macd_hist > 0 and macd_hist > prev_macd_hist:
            long_score += 0.10
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            short_score += 0.10

        if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
            long_score += 0.10
        elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
            short_score += 0.10

    # BOLLINGER BANDS
    bb_position = latest.get('bb_position', np.nan)
    if not pd.isna(bb_position):
        if bb_position < 0.1:
            long_score += 0.15
        elif bb_position > 0.9:
            short_score += 0.15

    bb_width = latest.get('bb_width', np.nan)
    if not pd.isna(bb_width) and len(df) > 20:
        avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1]
        if not pd.isna(avg_bb_width) and bb_width < avg_bb_width * 0.7:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05

    # VOLUME
    if volume_ratio >= MIN_VOLUME_RATIO:
        if long_score > short_score:
            long_score += 0.10
        elif short_score > long_score:
            short_score += 0.10

    obv = latest.get('obv', np.nan)
    obv_ema = latest.get('obv_ema', np.nan)
    if not pd.isna(obv) and not pd.isna(obv_ema):
        if obv > obv_ema:
            long_score += 0.03
        else:
            short_score += 0.03

    # STOCHASTIC
    stoch_k = latest.get('stoch_k', np.nan)
    stoch_d = latest.get('stoch_d', np.nan)
    if not pd.isna(stoch_k) and not pd.isna(stoch_d):
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10

    # DIVERGENCE DETECTION
    divergence = detect_divergence(df)
    if divergence['bullish']:
        long_score += 0.25 * divergence['strength']
    if divergence['bearish']:
        short_score += 0.25 * divergence['strength']

    # ADX / MARKET REGIME modifiers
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

    # BEAR MARKET PROTECTION (per-coin EMAs)
    is_bear_market = False
    if latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow']:
        if latest['close'] < latest['ema_slow']:
            is_bear_market = True
            long_score *= 0.3
            short_score *= 1.1

    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)

    # ---- ADX MINIMUM FILTER (v2.3.1) ----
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


def detect_divergence(df, lookback=10):
    """Detect RSI divergence — mirrors production"""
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


# ============================================================================
# HTF VALIDATION (exact replica from production)
# ============================================================================
def validate_htf(signal_type, signal_strength, df_htf):
    """Validate signal against 1h higher timeframe"""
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


# ============================================================================
# DATA FETCHING (paginated for full history)
# ============================================================================
def fetch_data(client, symbol, interval, days):
    """Fetch historical klines with pagination and rate limiting"""
    import time as _time
    print(f"  📥 {symbol} {interval} ({days}d)...", end='', flush=True)

    all_klines = []
    start_time = datetime.now() - timedelta(days=days + 30)  # Extra for indicator warmup
    end_time = datetime.now()

    current_start = int(start_time.timestamp() * 1000)
    end_ts = int(end_time.timestamp() * 1000)

    while current_start < end_ts:
        for attempt in range(3):
            try:
                _time.sleep(0.3)  # Rate limit: max ~3 req/sec
                klines = client.futures_klines(
                    symbol=symbol,
                    interval=interval,
                    startTime=current_start,
                    limit=1500
                )
                break
            except Exception as e:
                if '1003' in str(e) or 'Too many' in str(e):
                    wait = 30 * (attempt + 1)
                    print(f" ⏳ rate limited, waiting {wait}s...", end='', flush=True)
                    _time.sleep(wait)
                else:
                    print(f" ❌ API error: {e}")
                    return None
        else:
            print(f" ❌ Failed after 3 retries")
            return None

        if not klines:
            break

        all_klines.extend(klines)
        current_start = klines[-1][0] + 1

        if len(klines) < 1500:
            break

    if not all_klines:
        print(" ❌ no data")
        return None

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

    print(f" ✅ {len(df)} candles")
    return df


# ============================================================================
# BACKTEST ENGINE
# ============================================================================
def run_backtest(days=90):
    """Run comprehensive v2.3.1 backtest with ALL production filters"""
    global FUNDING_SKIP_SHORTS_ENABLED

    print("=" * 70)
    print(f"  v3.0.0 PRODUCTION-ACCURATE BACKTEST")
    print(f"  Period: {days} days | Capital: ${STARTING_CAPITAL}")
    print(f"  Leverage: {LEVERAGE}x | SL: Dynamic {[t[2] for t in DYNAMIC_SL_TIERS]}% | TP: {TAKE_PROFIT_PCT}%")
    print(f"  Breakeven: {BREAKEVEN_ACTIVATION_PCT}% (buffer {BREAKEVEN_BUFFER_PCT}%)")
    print(f"  Regime: {'ON' if REGIME_DETECTION_ENABLED else 'OFF'} | Bull action: {REGIME_BULL_ACTION}")
    print(f"  Filters: blacklist({len(BLACKLISTED_PAIRS)}), hours{BAD_TRADING_HOURS}, days{BAD_TRADING_DAYS}")
    print(f"  ADX min: {MIN_ADX_THRESHOLD} | Cooldown: {TRADE_COOLDOWN_MINUTES}min")
    print(f"  Max positions: {MAX_OPEN_POSITIONS}")
    print(f"  v3.0.0 Funding filter: {'ON' if FUNDING_SKIP_SHORTS_ENABLED else 'OFF'} | Threshold: {FUNDING_SKIP_SHORTS_THRESHOLD*100:.2f}%")
    print("=" * 70)

    # ---- Try local cache first, fall back to API ----
    try:
        from download_data import load_cached
        use_cache = True
        print(f"\n📁 Using LOCAL CACHED data (instant load)")
    except ImportError:
        use_cache = False

    client = None
    if not use_cache:
        client = Client(os.getenv('BINANCE_API_KEY'), os.getenv('BINANCE_API_SECRET'))

    # ---- Fetch BTC daily for regime detection ----
    print(f"\n📊 Loading BTC daily data for regime detection...")
    if use_cache:
        btc_daily = load_cached('BTCUSDT', '1d')
        if btc_daily is not None:
            print(f"  📁 BTCUSDT 1d... ✅ {len(btc_daily)} candles (cached)")
    else:
        btc_daily = None

    if btc_daily is None or len(btc_daily) < 200:
        if client is None:
            client = Client(os.getenv('BINANCE_API_KEY'), os.getenv('BINANCE_API_SECRET'))
        btc_daily = fetch_data(client, 'BTCUSDT', '1d', days + 250)

    if btc_daily is None or len(btc_daily) < 200:
        print("❌ Cannot get enough BTC data for regime detection, aborting.")
        return
    regimes = classify_btc_regime(btc_daily)
    print(f"   Regime data: {len(regimes)} daily entries")

    # Show regime summary over test period
    test_start = (datetime.now() - timedelta(days=days)).date()
    regime_counts = {}
    for d, r in regimes.items():
        if d >= test_start:
            reg = r['regime']
            regime_counts[reg] = regime_counts.get(reg, 0) + 1
    print(f"   Regime breakdown: {regime_counts}")

    # ---- Load coin data (cache first, then API fallback) ----
    print(f"\n📥 Loading data for {len(TEST_COINS)} coins...")
    coin_data = {}
    for symbol in TEST_COINS:
        df_15m = None
        df_1h = None

        if use_cache:
            df_15m = load_cached(symbol, '15m')
            df_1h = load_cached(symbol, '1h')
            if df_15m is not None:
                print(f"  📁 {symbol} 15m ✅ {len(df_15m)} candles | 1h ✅ {len(df_1h) if df_1h is not None else 0} candles (cached)")

        # API fallback if cache miss
        if df_15m is None:
            if client is None:
                client = Client(os.getenv('BINANCE_API_KEY'), os.getenv('BINANCE_API_SECRET'))
            df_15m = fetch_data(client, symbol, '15m', days + 30)
            df_1h = fetch_data(client, symbol, '1h', days + 30)

        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None and len(df_1h) > 50:
                df_1h = add_all_indicators(df_1h)
            coin_data[symbol] = {'15m': df_15m, '1h': df_1h}

    print(f"\n✅ Loaded {len(coin_data)} coins with data")

    # ---- Load funding rate data for v2.9.0 filter ----
    funding_data = {}
    if FUNDING_SKIP_SHORTS_ENABLED:
        funding_cache_path = os.path.join(os.path.dirname(__file__), 'data', 'cache', 'funding_rates.json')
        if os.path.exists(funding_cache_path):
            import json
            with open(funding_cache_path, 'r') as f:
                raw_funding = json.load(f)
            for symbol, records in raw_funding.items():
                # Build sorted list of (timestamp, rate) for efficient lookup
                fr_list = []
                for rec in records:
                    # Support both Binance-native keys and normalized cache keys
                    ts_ms = rec.get('fundingTime', rec.get('time'))
                    rate = rec.get('fundingRate', rec.get('rate'))
                    if ts_ms is None or rate is None:
                        continue
                    ts = pd.Timestamp(ts_ms, unit='ms', tz='UTC').tz_localize(None)
                    fr_list.append((ts, float(rate)))
                fr_list.sort(key=lambda x: x[0])
                funding_data[symbol] = fr_list
            print(f"   📊 Loaded funding rates for {len(funding_data)} symbols ({sum(len(v) for v in funding_data.values())} records)")
        else:
            print(f"   ⚠️ No funding rate cache found at {funding_cache_path}, v2.9.0 filter disabled")
            FUNDING_SKIP_SHORTS_ENABLED = False

    # ---- Walk-forward simulation ----
    print(f"\n🔄 Running walk-forward simulation...")

    all_trades = []
    open_positions = []  # List of open positions
    cooldowns = {}       # symbol -> last_trade_time
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0
    equity_curve = []

    # Stats for filter tracking
    filter_stats = {
        'total_signals': 0,
        'blocked_regime': 0,
        'blocked_blacklist': 0,
        'blocked_hours': 0,
        'blocked_days': 0,
        'blocked_cooldown': 0,
        'blocked_adx': 0,
        'blocked_htf': 0,
        'blocked_max_pos': 0,
        'blocked_direction': 0,
        'blocked_funding': 0,
        'passed_all': 0,
        'breakeven_triggered': 0,
    }

    # Determine backtest time range from actual data
    # Use the most recent 'days' worth of 15m candles
    all_times = set()
    for symbol, data in coin_data.items():
        all_times.update(data['15m'].index)
    all_times = sorted(all_times)

    cutoff = datetime.now() - timedelta(days=days)
    cutoff = pd.Timestamp(cutoff)
    test_times = [t for t in all_times if t >= cutoff]

    print(f"   Simulating {len(test_times)} time steps from {test_times[0]} to {test_times[-1]}")

    for step, current_time in enumerate(test_times):
        # Progress every 5000 steps
        if step % 5000 == 0 and step > 0:
            pnl_so_far = sum(t['pnl'] for t in all_trades)
            print(f"   Step {step}/{len(test_times)}: {len(all_trades)} trades, ${pnl_so_far:.2f} PnL, {len(open_positions)} open")

        # ---- Check exits for open positions ----
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            if sym not in coin_data:
                continue

            df_15m = coin_data[sym]['15m']
            # Find current candle index
            if current_time not in df_15m.index:
                continue

            candle = df_15m.loc[current_time]

            # Check breakeven activation
            if not pos.get('breakeven_active', False):
                if pos['side'] == 'SHORT':
                    unrealized_pct = ((pos['entry_price'] - candle['low']) / pos['entry_price']) * 100
                else:
                    unrealized_pct = ((candle['high'] - pos['entry_price']) / pos['entry_price']) * 100

                if unrealized_pct >= BREAKEVEN_ACTIVATION_PCT:
                    pos['breakeven_active'] = True
                    filter_stats['breakeven_triggered'] += 1
                    # Move SL to breakeven + buffer
                    if pos['side'] == 'LONG':
                        pos['stop_loss'] = pos['entry_price'] * (1 + BREAKEVEN_BUFFER_PCT / 100)
                    else:
                        pos['stop_loss'] = pos['entry_price'] * (1 - BREAKEVEN_BUFFER_PCT / 100)

            # Check SL/TP hit
            exit_price = None
            exit_reason = None

            if pos['side'] == 'LONG':
                if candle['low'] <= pos['stop_loss']:
                    exit_price = pos['stop_loss']
                    exit_reason = 'SL' if not pos.get('breakeven_active', False) else 'BE'
                elif candle['high'] >= pos['take_profit']:
                    exit_price = pos['take_profit']
                    exit_reason = 'TP'
            else:  # SHORT
                if candle['high'] >= pos['stop_loss']:
                    exit_price = pos['stop_loss']
                    exit_reason = 'SL' if not pos.get('breakeven_active', False) else 'BE'
                elif candle['low'] <= pos['take_profit']:
                    exit_price = pos['take_profit']
                    exit_reason = 'TP'

            if exit_price:
                # Calculate PnL on notional position value
                # position_value is already the leveraged notional, so NO extra leverage multiplier
                if pos['side'] == 'LONG':
                    pnl_pct = ((exit_price - pos['entry_price']) / pos['entry_price']) * 100
                else:
                    pnl_pct = ((pos['entry_price'] - exit_price) / pos['entry_price']) * 100

                # Subtract fees (entry + exit) on notional
                fee_cost = pos['position_value'] * (TRADING_FEE_PCT / 100) * 2
                
                pnl = pos['position_value'] * (pnl_pct / 100) - fee_cost
                
                # For display: leveraged pnl_pct relative to margin
                margin = pos['position_value'] / LEVERAGE
                pnl_pct_display = (pnl / margin) * 100 if margin > 0 else 0

                trade = {
                    'symbol': sym,
                    'side': pos['side'],
                    'entry_price': pos['entry_price'],
                    'exit_price': exit_price,
                    'entry_time': pos['entry_time'],
                    'exit_time': current_time,
                    'exit_reason': exit_reason,
                    'pnl': pnl,
                    'pnl_pct': pnl_pct_display,
                    'strength': pos['strength'],
                    'regime': pos.get('regime', 'UNKNOWN'),
                    'breakeven_active': pos.get('breakeven_active', False),
                    'position_value': pos['position_value'],
                }
                all_trades.append(trade)

                capital += pnl
                cooldowns[sym] = current_time

                positions_to_close.append(pos)

        for pos in positions_to_close:
            open_positions.remove(pos)

        # Track equity
        if step % 96 == 0:  # Daily snapshot (96 x 15min = 1 day)
            equity_curve.append({'time': current_time, 'equity': capital})
            if capital > peak_capital:
                peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown:
                max_drawdown = dd

        # ---- Check for new entries ----
        if len(open_positions) >= MAX_OPEN_POSITIONS:
            continue

        if capital <= 0:
            print(f"   💀 Capital depleted at step {step}")
            break

        # Get current regime
        regime_info = get_regime_at(regimes, current_time)

        for symbol in coin_data:
            if len(open_positions) >= MAX_OPEN_POSITIONS:
                break

            # Skip if already in position on this symbol
            if any(p['symbol'] == symbol for p in open_positions):
                continue

            df_15m = coin_data[symbol]['15m']
            if current_time not in df_15m.index:
                continue

            # Get enough history for signal generation
            loc = df_15m.index.get_loc(current_time)
            if loc < 50:
                continue
            window = df_15m.iloc[max(0, loc - 100):loc + 1]

            signal, strength, price = generate_signal(window, symbol)
            if signal is None:
                continue

            filter_stats['total_signals'] += 1

            # ---- FILTER CHAIN (v2.3.1) ----

            # 1. Blacklist
            if symbol in BLACKLISTED_PAIRS:
                filter_stats['blocked_blacklist'] += 1
                continue

            # 2. Bad hours
            hour = current_time.hour
            if hour in BAD_TRADING_HOURS:
                filter_stats['blocked_hours'] += 1
                continue

            # 3. Bad days
            weekday = current_time.weekday()
            if weekday in BAD_TRADING_DAYS:
                filter_stats['blocked_days'] += 1
                continue

            # 4. Cooldown
            if symbol in cooldowns:
                minutes_since = (current_time - cooldowns[symbol]).total_seconds() / 60
                if minutes_since < TRADE_COOLDOWN_MINUTES:
                    filter_stats['blocked_cooldown'] += 1
                    continue

            # 5. Regime direction filter
            if signal == 'LONG' and not regime_info['allow_longs']:
                filter_stats['blocked_direction'] += 1
                continue
            if signal == 'SHORT' and not regime_info['allow_shorts']:
                filter_stats['blocked_direction'] += 1
                continue

            # 5b. v2.9.0: Funding rate filter — skip shorts when funding is negative (crowded)
            if FUNDING_SKIP_SHORTS_ENABLED and signal == 'SHORT' and symbol in funding_data:
                # Binary search for most recent funding rate <= current_time
                fr_list = funding_data[symbol]
                idx = bisect.bisect_right(fr_list, (current_time,)) - 1
                if idx >= 0:
                    current_fr = fr_list[idx][1]
                    if current_fr < FUNDING_SKIP_SHORTS_THRESHOLD:
                        filter_stats['blocked_funding'] += 1
                        continue

            # 6. Regime paused (size_mult = 0)
            if regime_info['size_multiplier'] <= 0:
                filter_stats['blocked_regime'] += 1
                continue

            # 7. HTF validation
            df_1h = coin_data[symbol].get('1h')
            if df_1h is not None and len(df_1h) > 50:
                htf_before = df_1h[df_1h.index <= current_time].tail(50)
                if len(htf_before) >= 50:
                    htf_valid, htf_reason = validate_htf(signal, strength, htf_before)
                    if not htf_valid:
                        filter_stats['blocked_htf'] += 1
                        continue

            # ---- ALL FILTERS PASSED — ENTER TRADE ----
            filter_stats['passed_all'] += 1

            entry_price = price
            
            # v3.0.0: Dynamic SL based on ATR% tiers
            atr_val = window.iloc[-1]['atr'] if 'atr' in window.columns and not pd.isna(window.iloc[-1].get('atr', np.nan)) else None
            sl_pct = STOP_LOSS_PCT  # fallback
            if DYNAMIC_SL_ENABLED and atr_val is not None and entry_price > 0:
                atr_pct = (atr_val / entry_price) * 100
                for atr_min, atr_max, tier_sl in DYNAMIC_SL_TIERS:
                    if atr_min <= atr_pct < atr_max:
                        sl_pct = tier_sl
                        break
            
            # Position sizing — matches production risk_manager.py exactly
            # risk_amount = capital * RISK_PER_TRADE / 100
            # position_value = risk_amount / (stop_distance_pct / 100)
            # capped at MAX_POSITION_SIZE_PCT * capital * leverage
            risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
            stop_distance_pct = sl_pct / 100
            position_value = risk_amount / stop_distance_pct
            
            # Cap at max position size
            max_position_value = capital * (MAX_POSITION_SIZE_PCT / 100) * LEVERAGE
            position_value = min(position_value, max_position_value)
            
            # Apply regime size multiplier
            position_value *= regime_info['size_multiplier']

            if signal == 'LONG':
                sl = entry_price * (1 - sl_pct / 100)
                tp = entry_price * (1 + TAKE_PROFIT_PCT / 100)
            else:
                sl = entry_price * (1 + sl_pct / 100)
                tp = entry_price * (1 - TAKE_PROFIT_PCT / 100)

            position = {
                'symbol': symbol,
                'side': signal,
                'entry_price': entry_price,
                'entry_time': current_time,
                'stop_loss': sl,
                'take_profit': tp,
                'strength': strength,
                'position_value': position_value,
                'regime': regime_info['regime'],
                'breakeven_active': False,
            }
            open_positions.append(position)

    # ========================================================================
    # RESULTS
    # ========================================================================
    print("\n" + "=" * 70)
    print("  v2.9.0 BACKTEST RESULTS")
    print("=" * 70)

    if not all_trades:
        print("\n❌ No trades executed!")
        print(f"\nFilter stats: {filter_stats}")
        return

    total_trades = len(all_trades)
    wins = [t for t in all_trades if t['pnl'] > 0]
    losses = [t for t in all_trades if t['pnl'] <= 0]
    win_rate = len(wins) / total_trades * 100

    total_pnl = sum(t['pnl'] for t in all_trades)
    avg_win = np.mean([t['pnl'] for t in wins]) if wins else 0
    avg_loss = np.mean([t['pnl'] for t in losses]) if losses else 0

    gross_wins = sum(t['pnl'] for t in wins)
    gross_losses = abs(sum(t['pnl'] for t in losses))
    profit_factor = gross_wins / gross_losses if gross_losses > 0 else float('inf')

    # R:R ratio
    avg_win_pct = np.mean([t['pnl_pct'] for t in wins]) if wins else 0
    avg_loss_pct = abs(np.mean([t['pnl_pct'] for t in losses])) if losses else 0
    rr_ratio = avg_win_pct / avg_loss_pct if avg_loss_pct > 0 else float('inf')

    # Expectancy
    expectancy = (win_rate / 100 * avg_win) + ((1 - win_rate / 100) * avg_loss)

    # Kelly
    if avg_loss != 0:
        kelly_pct = (win_rate / 100) - ((1 - win_rate / 100) / (abs(avg_win / avg_loss))) if avg_loss != 0 else 0
    else:
        kelly_pct = 0

    print(f"\n📊 OVERALL PERFORMANCE:")
    print(f"   Total Trades:    {total_trades}")
    print(f"   Win Rate:        {win_rate:.1f}% ({len(wins)}W / {len(losses)}L)")
    print(f"   Total PnL:       ${total_pnl:.2f} ({total_pnl / STARTING_CAPITAL * 100:.1f}% ROI)")
    print(f"   Profit Factor:   {profit_factor:.2f}")
    print(f"   R:R Ratio:       {rr_ratio:.2f}")
    print(f"   Avg Win:         ${avg_win:.3f} ({avg_win_pct:.2f}%)")
    print(f"   Avg Loss:        ${avg_loss:.3f} ({-avg_loss_pct:.2f}%)")
    print(f"   Expectancy:      ${expectancy:.4f}/trade")
    print(f"   Kelly Edge:      {kelly_pct * 100:.1f}%")
    print(f"   Max Drawdown:    {max_drawdown:.1f}%")
    print(f"   Final Capital:   ${capital:.2f}")

    # By exit reason
    tp_trades = [t for t in all_trades if t['exit_reason'] == 'TP']
    sl_trades = [t for t in all_trades if t['exit_reason'] == 'SL']
    be_trades = [t for t in all_trades if t['exit_reason'] == 'BE']

    print(f"\n📈 BY EXIT REASON:")
    print(f"   Take Profit: {len(tp_trades)} trades (${sum(t['pnl'] for t in tp_trades):.2f})")
    print(f"   Stop Loss:   {len(sl_trades)} trades (${sum(t['pnl'] for t in sl_trades):.2f})")
    print(f"   Breakeven:   {len(be_trades)} trades (${sum(t['pnl'] for t in be_trades):.2f})")

    # By direction
    long_trades = [t for t in all_trades if t['side'] == 'LONG']
    short_trades = [t for t in all_trades if t['side'] == 'SHORT']

    print(f"\n🔄 BY DIRECTION:")
    if long_trades:
        lw = sum(1 for t in long_trades if t['pnl'] > 0)
        print(f"   LONG:  {len(long_trades)} trades, {lw / len(long_trades) * 100:.1f}% WR, ${sum(t['pnl'] for t in long_trades):.2f}")
    else:
        print(f"   LONG:  0 trades (blocked by regime)")
    if short_trades:
        sw = sum(1 for t in short_trades if t['pnl'] > 0)
        print(f"   SHORT: {len(short_trades)} trades, {sw / len(short_trades) * 100:.1f}% WR, ${sum(t['pnl'] for t in short_trades):.2f}")

    # By regime
    print(f"\n🌍 BY REGIME:")
    for regime in ['BEAR', 'BULL', 'SIDEWAYS', 'VOLATILE']:
        rt = [t for t in all_trades if t.get('regime') == regime]
        if rt:
            rw = sum(1 for t in rt if t['pnl'] > 0)
            print(f"   {regime:10s}: {len(rt)} trades, {rw / len(rt) * 100:.1f}% WR, ${sum(t['pnl'] for t in rt):.2f}")

    # By coin
    print(f"\n🪙 BY COIN:")
    coin_stats = {}
    for symbol in sorted(set(t['symbol'] for t in all_trades)):
        ct = [t for t in all_trades if t['symbol'] == symbol]
        cw = sum(1 for t in ct if t['pnl'] > 0)
        cpnl = sum(t['pnl'] for t in ct)
        coin_stats[symbol] = {'trades': len(ct), 'wr': cw / len(ct) * 100, 'pnl': cpnl}
        emoji = "✅" if cpnl > 0 else "❌"
        print(f"   {emoji} {symbol:16s}: {len(ct):3d} trades, {cw / len(ct) * 100:.1f}% WR, ${cpnl:+.2f}")

    # Monthly breakdown
    print(f"\n📅 MONTHLY BREAKDOWN:")
    df_trades = pd.DataFrame(all_trades)
    df_trades['month'] = pd.to_datetime(df_trades['entry_time']).dt.to_period('M')
    for month, group in df_trades.groupby('month'):
        mw = sum(1 for _, t in group.iterrows() if t['pnl'] > 0)
        mpnl = group['pnl'].sum()
        emoji = "✅" if mpnl > 0 else "❌"
        print(f"   {emoji} {month}: {len(group):3d} trades, {mw / len(group) * 100:.1f}% WR, ${mpnl:+.2f}")

    # Filter effectiveness
    print(f"\n🛡️ FILTER STATS:")
    print(f"   Total signals generated:    {filter_stats['total_signals']}")
    print(f"   Blocked by direction/regime: {filter_stats['blocked_direction'] + filter_stats['blocked_regime']}")
    print(f"   Blocked by blacklist:        {filter_stats['blocked_blacklist']}")
    print(f"   Blocked by bad hours:        {filter_stats['blocked_hours']}")
    print(f"   Blocked by bad days:         {filter_stats['blocked_days']}")
    print(f"   Blocked by cooldown:         {filter_stats['blocked_cooldown']}")
    print(f"   Blocked by funding rate:     {filter_stats['blocked_funding']}")
    print(f"   Blocked by HTF:              {filter_stats['blocked_htf']}")
    print(f"   Breakeven triggered:         {filter_stats['breakeven_triggered']}")
    print(f"   PASSED all filters:          {filter_stats['passed_all']}")
    block_rate = (1 - filter_stats['passed_all'] / filter_stats['total_signals']) * 100 if filter_stats['total_signals'] > 0 else 0
    print(f"   Filter block rate:           {block_rate:.1f}%")

    # Projections
    days_tested = days
    active_days = len(set(pd.to_datetime(t['entry_time']).date() for t in all_trades))
    daily_return = total_pnl / days_tested
    monthly_return = daily_return * 30
    trades_per_day = total_trades / active_days if active_days > 0 else 0

    print(f"\n💰 PROJECTIONS (from {days}-day backtest):")
    print(f"   Active trading days:  {active_days}/{days_tested}")
    print(f"   Trades per active day: {trades_per_day:.1f}")
    print(f"   Daily Return:         ${daily_return:.3f} ({daily_return / STARTING_CAPITAL * 100:.2f}%)")
    print(f"   Monthly Return:       ${monthly_return:.2f} ({monthly_return / STARTING_CAPITAL * 100:.1f}%)")
    print(f"   Annual Return:        ${daily_return * 365:.2f} ({daily_return * 365 / STARTING_CAPITAL * 100:.1f}%)")

    # Compounding projection
    print(f"\n📈 COMPOUNDING PROJECTION (from ${STARTING_CAPITAL}):")
    monthly_pct = monthly_return / STARTING_CAPITAL
    bal = STARTING_CAPITAL
    for m in range(1, 13):
        bal *= (1 + monthly_pct)
        if m in [1, 3, 6, 9, 12]:
            print(f"   Month {m:2d}: ${bal:.2f} ({(bal / STARTING_CAPITAL - 1) * 100:+.1f}%)")

    print("\n" + "=" * 70)


if __name__ == '__main__':
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 90
    run_backtest(days)
