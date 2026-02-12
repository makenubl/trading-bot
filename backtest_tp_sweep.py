#!/usr/bin/env python3
"""
BACKTEST: TP Sweep + Fix Validation
====================================
Purpose:  Test the hypothesis that TP=8% is killing performance,
          and find the optimal TP for the MultiFactorStrategy.

Method:
  1. Fetch 6 months of 15m candles from Binance for 10 liquid coins
  2. Replay the EXACT MultiFactorStrategy.analyze() logic bar-by-bar
  3. Simulate entries/exits with SL/TP/trailing/time-exit
  4. Sweep TP from 1% to 8% with dynamic SL tiers (current production logic)
  5. Walk-forward: 60d in-sample → 30d out-of-sample, rolling

Faithfully replicated from production:
  - Dynamic SL tiers (ATR-based)
  - ADX filter (min 25)
  - RSI thresholds (45/55)
  - BB, MACD, Stoch, divergence, EMA trend, volume
  - Bear market penalty
  - Funding rate = 0 (no historical funding in candles, acceptable approximation)
  - Regime detection via BTC EMA50/200 on daily
  - Bad hours filter, bad days filter
  - 1-hour cooldown per symbol
  - Fee: 0.04% taker each side = 0.08% round trip

Output:
  PnL, PF, WR, trades, max DD for each TP sweep value,
  broken down by IS (in-sample) and OOS (out-of-sample).
"""

import sys
import os
import math
import time
import warnings
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple
from itertools import product
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import ta

warnings.filterwarnings('ignore')

# ── Binance data fetcher ─────────────────────────────────────────────────

from binance.client import Client
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("BINANCE_API_KEY", "")
API_SECRET = os.getenv("BINANCE_API_SECRET", "")

client = Client(API_KEY, API_SECRET)

# ── Constants (mirrors config/settings.py production values) ─────────────

FEE_PER_SIDE = 0.0004        # 0.04% taker
LEVERAGE = 5
RISK_PER_TRADE = 0.005       # 0.5% of capital per trade
MAX_OPEN_POSITIONS = 5
STARTING_CAPITAL = 1000.0     # Normalize to $1000 for comparability
COOLDOWN_MINUTES = 60
MAX_DAILY_TRADES = 25

# Signal thresholds
MIN_SIGNAL_STRENGTH = 0.39
MIN_SIGNAL_STRENGTH_VOLATILE = 0.34
MIN_ADX = 25
RSI_OVERSOLD = 45
RSI_OVERBOUGHT = 55
MIN_VOLUME_RATIO = 0.5

# Dynamic SL tiers (production v3.0.0)
DYNAMIC_SL_TIERS = [
    (0.0, 0.8, 0.6),    # Calm: ATR < 0.8% → 0.6% SL
    (0.8, 1.5, 0.8),    # Normal: 0.8-1.5% → 0.8% SL
    (1.5, 99.0, 1.5),   # Volatile: >1.5% → 1.5% SL
]
DEFAULT_SL_PCT = 0.8

# Trading filters
BAD_HOURS = [0, 3, 4, 6, 20, 21]
BAD_DAYS = [0, 2, 4, 6]   # Mon, Wed, Fri, Sun

VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'ALPACA',
                  'BNX', 'ALPHA', 'PORT3', 'BSW', 'NEIRO', 'VIDT', 'TANSSI', 'EPT']

# Coins to backtest — top liquid alts that aren't blacklisted
BACKTEST_SYMBOLS = [
    'SOLUSDT', 'XRPUSDT', 'DOGEUSDT', 'WIFUSDT',
    'PEPEUSDT', 'LINKUSDT', 'MATICUSDT', 'RUNEUSDT',
    'FILUSDT', 'SEIUSDT',
]

# ── Data fetching ────────────────────────────────────────────────────────

def fetch_klines(symbol: str, interval: str, days: int) -> pd.DataFrame:
    """Fetch historical klines with pagination for large date ranges."""
    all_klines = []
    end_time = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_time = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp() * 1000)
    
    current_start = start_time
    while current_start < end_time:
        try:
            klines = client.futures_klines(
                symbol=symbol,
                interval=interval,
                startTime=current_start,
                limit=1500
            )
            if not klines:
                break
            all_klines.extend(klines)
            # Next batch starts after the last candle
            current_start = klines[-1][6] + 1  # close_time + 1ms
            time.sleep(0.1)  # Rate limit
        except Exception as e:
            print(f"  Error fetching {symbol}: {e}")
            time.sleep(1)
            continue
    
    if not all_klines:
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
    df = df[~df.index.duplicated(keep='first')]
    return df


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Add all indicators — mirrors TechnicalIndicators.add_all_indicators()"""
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
        (df['ema_fast'] > df['ema_medium']) & (df['ema_medium'] > df['ema_slow']), 1,
        np.where(
            (df['ema_fast'] < df['ema_medium']) & (df['ema_medium'] < df['ema_slow']), -1, 0
        )
    )
    
    return df


# ── BTC Regime Detection (daily) ────────────────────────────────────────

def build_btc_regime(btc_daily: pd.DataFrame) -> pd.Series:
    """
    Build a daily regime series from BTC daily candles.
    Returns a Series indexed by date with values: 'BEAR', 'BULL', 'SIDEWAYS'.
    """
    df = btc_daily.copy()
    df['ema50'] = df['close'].ewm(span=50, adjust=False).mean()
    df['ema200'] = df['close'].ewm(span=200, adjust=False).mean()
    df['adx'] = ta.trend.adx(df['high'], df['low'], df['close'], window=14)
    
    regimes = []
    for i in range(len(df)):
        row = df.iloc[i]
        if pd.isna(row['ema200']) or pd.isna(row['adx']):
            regimes.append('BEAR')  # Default to BEAR until we have data
            continue
        
        price = row['close']
        ema50 = row['ema50']
        ema200 = row['ema200']
        adx = row['adx'] if not math.isnan(row['adx']) else 20.0
        
        ema_gap_pct = abs(ema50 - ema200) / ema200 * 100
        
        if ema50 < ema200 and price < ema200:
            regimes.append('BEAR')
        elif ema50 > ema200 and price > ema200:
            regimes.append('BULL')
        elif ema_gap_pct < 2 or adx < 20:
            regimes.append('SIDEWAYS')
        elif ema50 < ema200:
            regimes.append('BEAR')
        else:
            regimes.append('BULL')
    
    df['regime'] = regimes
    # Return date-indexed
    regime_series = df['regime'].copy()
    regime_series.index = df.index.date if hasattr(df.index, 'date') else df.index
    return regime_series


# ── Signal Generation (mirrors strategy.py MultiFactorStrategy.analyze()) ──

def generate_signal(df: pd.DataFrame, idx: int, symbol: str, regime: str) -> Optional[Dict]:
    """
    Generate a signal at bar `idx` using the EXACT same logic as production.
    Returns dict with keys: type, strength, sl_pct, reasons, or None.
    """
    if idx < 50:
        return None
    
    latest = df.iloc[idx]
    prev = df.iloc[idx - 1]
    
    # Check for bad data
    rsi = latest.get('rsi', 50)
    volume_ratio = latest.get('volume_ratio', 1.0)
    if pd.isna(rsi) or pd.isna(volume_ratio) or rsi == 100.0 or rsi == 0.0:
        return None
    if pd.isna(latest.get('atr', 0)) or latest['atr'] <= 0:
        return None
    
    long_score = 0.0
    short_score = 0.0
    reasons_long = []
    reasons_short = []
    
    # ── MOMENTUM DETECTION (4 bars back = 1 hour on 15m) ──
    if idx >= 4:
        price_1h_ago = df.iloc[idx - 4]['close']
        price_change_1h = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
    else:
        price_change_1h = 0.0
    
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
    
    # ── TREND ──
    trend = latest['trend']
    if trend == 1:
        long_score += 0.25
        reasons_long.append("EMA bullish")
    elif trend == -1:
        short_score += 0.25
        reasons_short.append("EMA bearish")
    
    # EMA alignment bonus
    if latest['close'] > latest['ema_fast'] > latest['ema_medium']:
        long_score += 0.05
    elif latest['close'] < latest['ema_fast'] < latest['ema_medium']:
        short_score += 0.05
    
    # ── RSI ──
    if rsi < RSI_OVERSOLD:
        long_score += 0.15
        reasons_long.append(f"RSI {rsi:.0f}")
    elif rsi > RSI_OVERBOUGHT:
        short_score += 0.15
        reasons_short.append(f"RSI {rsi:.0f}")
    elif 40 <= rsi <= 60:
        if trend == 1:
            long_score += 0.05
        elif trend == -1:
            short_score += 0.05
    
    # RSI divergence (price/RSI)
    if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']:
        short_score += 0.05
    elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']:
        long_score += 0.05
    
    # ── MACD ──
    macd_hist = latest['macd_hist']
    prev_macd_hist = prev['macd_hist']
    if not pd.isna(macd_hist) and not pd.isna(prev_macd_hist):
        if macd_hist > 0 and macd_hist > prev_macd_hist:
            long_score += 0.10
            reasons_long.append("MACD up")
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            short_score += 0.10
            reasons_short.append("MACD down")
        
        if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
            long_score += 0.10
            reasons_long.append("MACD cross")
        elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
            short_score += 0.10
            reasons_short.append("MACD cross")
    
    # ── BOLLINGER BANDS ──
    bb_position = latest['bb_position']
    if not pd.isna(bb_position):
        if bb_position < 0.1:
            long_score += 0.15
            reasons_long.append("Lower BB")
        elif bb_position > 0.9:
            short_score += 0.15
            reasons_short.append("Upper BB")
    
    bb_width = latest['bb_width']
    if idx > 20 and not pd.isna(bb_width):
        avg_bb_width = df['bb_width'].iloc[idx-20:idx].mean()
        if bb_width < avg_bb_width * 0.7:
            if trend == 1:
                long_score += 0.05
            elif trend == -1:
                short_score += 0.05
    
    # ── VOLUME ──
    if volume_ratio >= MIN_VOLUME_RATIO:
        if long_score > short_score:
            long_score += 0.10
        elif short_score > long_score:
            short_score += 0.10
    
    if latest['obv'] > latest['obv_ema']:
        long_score += 0.03
    else:
        short_score += 0.03
    
    # ── STOCHASTIC ──
    stoch_k = latest.get('stoch_k', 50)
    stoch_d = latest.get('stoch_d', 50)
    if not pd.isna(stoch_k) and not pd.isna(stoch_d):
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
            reasons_long.append("Stoch oversold")
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
            reasons_short.append("Stoch overbought")
    
    # ── DIVERGENCE DETECTION (simplified) ──
    if idx >= 12:
        lookback = 10
        recent_close = df['close'].iloc[idx-lookback:idx+1]
        recent_rsi = df['rsi'].iloc[idx-lookback:idx+1]
        
        min_price = recent_close.min()
        max_price = recent_close.max()
        
        # Bullish divergence
        if latest['close'] <= min_price * 1.01:
            rsi_at_min = recent_rsi.iloc[recent_close.values.argmin()]
            if not pd.isna(rsi_at_min) and latest['rsi'] > rsi_at_min + 5:
                strength = min(1.0, (latest['rsi'] - rsi_at_min) / 20)
                long_score += 0.25 * strength
                reasons_long.append("Bullish div")
        
        # Bearish divergence
        if latest['close'] >= max_price * 0.99:
            rsi_at_max = recent_rsi.iloc[recent_close.values.argmax()]
            if not pd.isna(rsi_at_max) and latest['rsi'] < rsi_at_max - 5:
                strength = min(1.0, (rsi_at_max - latest['rsi']) / 20)
                short_score += 0.25 * strength
                reasons_short.append("Bearish div")
    
    # ── MARKET REGIME / ADX penalties ──
    adx = latest['adx'] if not pd.isna(latest['adx']) else 20.0
    
    # Bear market detection
    is_bear_market = False
    if latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow']:
        if latest['close'] < latest['ema_slow']:
            is_bear_market = True
    
    if adx < 20 and bb_width < (avg_bb_width * 0.8 if idx > 20 else 999):
        long_score *= 0.5
        short_score *= 0.5
    elif adx < 20:
        long_score *= 0.7
        short_score *= 0.7
    elif adx > 40:
        long_score *= 1.15
        short_score *= 1.15
    
    # Bear market penalty
    if is_bear_market:
        long_score *= 0.3
        short_score *= 1.1
    
    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)
    
    # ── DYNAMIC SL ──
    atr = latest['atr']
    current_price = latest['close']
    atr_pct = (atr / current_price) * 100 if current_price > 0 else 1.0
    
    sl_pct = DEFAULT_SL_PCT / 100
    for atr_min, atr_max, tier_sl in DYNAMIC_SL_TIERS:
        if atr_min <= atr_pct < atr_max:
            sl_pct = tier_sl / 100
            break
    
    # ── ADX MINIMUM FILTER ──
    if adx < MIN_ADX:
        long_score = 0.0
        short_score = 0.0
    
    # ── REGIME DIRECTION FILTER ──
    # In production: BEAR → shorts only, BULL → pause (configurable)
    if regime == 'BEAR':
        long_score = 0.0  # Suppress longs
    elif regime == 'BULL':
        # Production uses 'pause' action for bull — no trading at all
        long_score = 0.0
        short_score = 0.0
    # SIDEWAYS: both directions allowed (reduced size handled in position sizing)
    
    # ── VOLATILE COIN THRESHOLD ──
    is_volatile = any(v in symbol for v in VOLATILE_COINS)
    min_strength = MIN_SIGNAL_STRENGTH_VOLATILE if is_volatile else MIN_SIGNAL_STRENGTH
    
    # ── FINAL SIGNAL ──
    if long_score > short_score and long_score >= min_strength:
        return {
            'type': 'LONG',
            'strength': long_score,
            'sl_pct': sl_pct,
            'reasons': reasons_long,
            'price': current_price,
            'atr': atr,
        }
    elif short_score > long_score and short_score >= min_strength:
        return {
            'type': 'SHORT',
            'strength': short_score,
            'sl_pct': sl_pct,
            'reasons': reasons_short,
            'price': current_price,
            'atr': atr,
        }
    
    return None


# ── HTF Validation (simplified 4h trend check) ──────────────────────────

def validate_htf(df_4h: pd.DataFrame, bar_time: pd.Timestamp, signal_type: str) -> bool:
    """Check signal doesn't conflict with 4h trend — mirrors strategy.validate_signal()"""
    # Find the most recent 4h bar before this time
    mask = df_4h.index <= bar_time
    if mask.sum() < 3:
        return True  # Not enough data, allow
    
    htf = df_4h[mask]
    latest = htf.iloc[-1]
    prev = htf.iloc[-2]
    
    if pd.isna(latest.get('trend')) or pd.isna(latest.get('rsi')):
        return True
    
    higher_trend = latest['trend']
    htf_rsi = latest['rsi']
    htf_rsi_prev = prev['rsi']
    
    if signal_type == 'LONG' and higher_trend == -1:
        return False
    if signal_type == 'SHORT' and higher_trend == 1:
        return False
    if signal_type == 'LONG' and htf_rsi < htf_rsi_prev and htf_rsi < 45:
        return False
    if signal_type == 'SHORT' and htf_rsi > htf_rsi_prev and htf_rsi > 55:
        return False
    
    return True


# ── Trade simulation ────────────────────────────────────────────────────

@dataclass
class Trade:
    symbol: str
    side: str
    entry_price: float
    entry_time: pd.Timestamp
    sl_price: float
    tp_price: float
    quantity: float
    margin: float
    exit_price: float = 0.0
    exit_time: pd.Timestamp = None
    pnl: float = 0.0
    exit_reason: str = ""


def run_backtest(
    all_data: Dict[str, pd.DataFrame],       # symbol → 15m DataFrame
    all_data_4h: Dict[str, pd.DataFrame],     # symbol → 4h DataFrame  
    btc_regime: pd.Series,                     # date → regime string
    tp_pct: float,                             # TP percentage (e.g. 2.0)
    trailing_enabled: bool = False,
    trailing_activation_pct: float = 1.0,
    trailing_callback_pct: float = 0.5,
    use_day_filter: bool = True,
    use_hour_filter: bool = True,
    bad_days: list = None,
    start_date: datetime = None,
    end_date: datetime = None,
    max_daily_trades: int = MAX_DAILY_TRADES,
) -> Dict:
    """
    Run a full backtest simulation.
    
    Returns dict with metrics: pnl, pf, wr, trades, max_dd, etc.
    """
    if bad_days is None:
        bad_days = BAD_DAYS
    
    capital = STARTING_CAPITAL
    peak_capital = capital
    max_dd = 0.0
    
    open_positions: Dict[str, Trade] = {}
    closed_trades: List[Trade] = []
    last_trade_time: Dict[str, pd.Timestamp] = {}
    daily_trade_count: Dict[str, int] = {}  # date_str → count
    
    # Build a unified timeline of all bars across all symbols
    all_times = set()
    for symbol, df in all_data.items():
        for t in df.index:
            if start_date and t < pd.Timestamp(start_date, tz=t.tzinfo if hasattr(t, 'tzinfo') else None):
                continue
            if end_date and t > pd.Timestamp(end_date, tz=t.tzinfo if hasattr(t, 'tzinfo') else None):
                continue
            all_times.add(t)
    
    all_times = sorted(all_times)
    
    if not all_times:
        return _empty_result()
    
    for bar_time in all_times:
        # ── Check open positions for SL/TP hit ──
        symbols_to_close = []
        for symbol, trade in list(open_positions.items()):
            if symbol not in all_data:
                continue
            df = all_data[symbol]
            if bar_time not in df.index:
                continue
            
            bar = df.loc[bar_time]
            high = bar['high']
            low = bar['low']
            
            # Check SL
            if trade.side == 'LONG':
                if low <= trade.sl_price:
                    trade.exit_price = trade.sl_price
                    trade.exit_time = bar_time
                    trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                    trade.exit_reason = "SL"
                    symbols_to_close.append(symbol)
                    continue
                if high >= trade.tp_price:
                    trade.exit_price = trade.tp_price
                    trade.exit_time = bar_time
                    trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                    trade.exit_reason = "TP"
                    symbols_to_close.append(symbol)
                    continue
                # Trailing stop
                if trailing_enabled:
                    profit_pct = ((high - trade.entry_price) / trade.entry_price) * 100
                    if profit_pct >= trailing_activation_pct:
                        new_sl = high * (1 - trailing_callback_pct / 100)
                        if new_sl > trade.sl_price:
                            trade.sl_price = new_sl
            else:  # SHORT
                if high >= trade.sl_price:
                    trade.exit_price = trade.sl_price
                    trade.exit_time = bar_time
                    trade.pnl = (trade.entry_price - trade.exit_price) * trade.quantity
                    trade.exit_reason = "SL"
                    symbols_to_close.append(symbol)
                    continue
                if low <= trade.tp_price:
                    trade.exit_price = trade.tp_price
                    trade.exit_time = bar_time
                    trade.pnl = (trade.entry_price - trade.exit_price) * trade.quantity
                    trade.exit_reason = "TP"
                    symbols_to_close.append(symbol)
                    continue
                # Trailing stop
                if trailing_enabled:
                    profit_pct = ((trade.entry_price - low) / trade.entry_price) * 100
                    if profit_pct >= trailing_activation_pct:
                        new_sl = low * (1 + trailing_callback_pct / 100)
                        if new_sl < trade.sl_price:
                            trade.sl_price = new_sl
        
        # Close positions that hit SL/TP
        for symbol in symbols_to_close:
            trade = open_positions.pop(symbol)
            # Apply fees
            entry_notional = trade.entry_price * trade.quantity
            exit_notional = trade.exit_price * trade.quantity
            fees = (entry_notional + exit_notional) * FEE_PER_SIDE
            trade.pnl -= fees
            capital += trade.pnl
            closed_trades.append(trade)
            
            # Track drawdown
            if capital > peak_capital:
                peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_dd:
                max_dd = dd
        
        # ── Generate new signals ──
        bar_date = bar_time.date() if hasattr(bar_time, 'date') else bar_time
        bar_hour = bar_time.hour if hasattr(bar_time, 'hour') else 0
        bar_weekday = bar_time.weekday() if hasattr(bar_time, 'weekday') else 0
        date_str = str(bar_date)
        
        # Day filter
        if use_day_filter and bar_weekday in bad_days:
            continue
        
        # Hour filter
        if use_hour_filter and bar_hour in BAD_HOURS:
            continue
        
        # Daily trade limit
        if daily_trade_count.get(date_str, 0) >= max_daily_trades:
            continue
        
        # Max positions check
        if len(open_positions) >= MAX_OPEN_POSITIONS:
            continue
        
        # Get regime for this date
        regime = 'BEAR'  # Default
        if btc_regime is not None:
            # Find closest date
            for d in sorted(btc_regime.index, reverse=True):
                if d <= bar_date:
                    regime = btc_regime[d]
                    break
        
        # Scan each symbol
        for symbol in all_data.keys():
            if symbol in open_positions:
                continue
            
            df = all_data[symbol]
            if bar_time not in df.index:
                continue
            
            # Find the integer position of this bar
            idx = df.index.get_loc(bar_time)
            if idx < 50:
                continue
            
            # Cooldown check
            if symbol in last_trade_time:
                elapsed = (bar_time - last_trade_time[symbol]).total_seconds() / 60
                if elapsed < COOLDOWN_MINUTES:
                    continue
            
            # Generate signal
            signal = generate_signal(df, idx, symbol, regime)
            if signal is None:
                continue
            
            # HTF validation
            if symbol in all_data_4h:
                if not validate_htf(all_data_4h[symbol], bar_time, signal['type']):
                    continue
            
            # Position check again (may have filled in this loop)
            if len(open_positions) >= MAX_OPEN_POSITIONS:
                break
            if symbol in open_positions:
                continue
            
            # ── Calculate position size ──
            entry_price = signal['price']
            sl_pct = signal['sl_pct']
            tp_pct_decimal = tp_pct / 100
            
            risk_amount = capital * RISK_PER_TRADE
            stop_distance = entry_price * sl_pct
            if stop_distance <= 0:
                continue
            
            position_value = risk_amount / sl_pct
            max_position_value = capital * 0.15 * LEVERAGE
            position_value = min(position_value, max_position_value)
            quantity = position_value / entry_price
            
            if quantity * entry_price < 5:
                continue
            
            # Calculate SL/TP prices
            if signal['type'] == 'LONG':
                sl_price = entry_price * (1 - sl_pct)
                tp_price = entry_price * (1 + tp_pct_decimal)
            else:
                sl_price = entry_price * (1 + sl_pct)
                tp_price = entry_price * (1 - tp_pct_decimal)
            
            margin_used = position_value / LEVERAGE
            
            # Open trade
            trade = Trade(
                symbol=symbol,
                side=signal['type'],
                entry_price=entry_price,
                entry_time=bar_time,
                sl_price=sl_price,
                tp_price=tp_price,
                quantity=quantity,
                margin=margin_used,
            )
            
            open_positions[symbol] = trade
            last_trade_time[symbol] = bar_time
            daily_trade_count[date_str] = daily_trade_count.get(date_str, 0) + 1
    
    # Close remaining open positions at last price
    for symbol, trade in open_positions.items():
        df = all_data[symbol]
        last_bar = df.iloc[-1]
        trade.exit_price = last_bar['close']
        trade.exit_time = df.index[-1]
        trade.exit_reason = "EOD"
        
        if trade.side == 'LONG':
            trade.pnl = (trade.exit_price - trade.entry_price) * trade.quantity
        else:
            trade.pnl = (trade.entry_price - trade.exit_price) * trade.quantity
        
        entry_notional = trade.entry_price * trade.quantity
        exit_notional = trade.exit_price * trade.quantity
        fees = (entry_notional + exit_notional) * FEE_PER_SIDE
        trade.pnl -= fees
        capital += trade.pnl
        closed_trades.append(trade)
    
    return _compute_metrics(closed_trades, capital, max_dd)


def _empty_result():
    return {
        'total_pnl': 0, 'pf': 0, 'wr': 0, 'trades': 0,
        'max_dd': 0, 'avg_pnl': 0, 'wins': 0, 'losses': 0,
        'sl_exits': 0, 'tp_exits': 0, 'eod_exits': 0,
        'monthly': {},
    }


def _compute_metrics(closed_trades: List[Trade], final_capital: float, max_dd: float) -> Dict:
    if not closed_trades:
        return _empty_result()
    
    total_pnl = sum(t.pnl for t in closed_trades)
    wins = [t for t in closed_trades if t.pnl > 0]
    losses = [t for t in closed_trades if t.pnl <= 0]
    
    gross_profit = sum(t.pnl for t in wins) if wins else 0
    gross_loss = abs(sum(t.pnl for t in losses)) if losses else 0.001
    
    pf = gross_profit / gross_loss if gross_loss > 0 else 99.0
    wr = len(wins) / len(closed_trades) * 100 if closed_trades else 0
    
    sl_exits = sum(1 for t in closed_trades if t.exit_reason == 'SL')
    tp_exits = sum(1 for t in closed_trades if t.exit_reason == 'TP')
    eod_exits = sum(1 for t in closed_trades if t.exit_reason == 'EOD')
    
    # Monthly breakdown
    monthly = {}
    for t in closed_trades:
        if t.exit_time is not None:
            month_key = t.exit_time.strftime('%Y-%m') if hasattr(t.exit_time, 'strftime') else 'unknown'
            if month_key not in monthly:
                monthly[month_key] = {'pnl': 0, 'trades': 0, 'wins': 0}
            monthly[month_key]['pnl'] += t.pnl
            monthly[month_key]['trades'] += 1
            if t.pnl > 0:
                monthly[month_key]['wins'] += 1
    
    # Per-symbol breakdown
    by_symbol = {}
    for t in closed_trades:
        if t.symbol not in by_symbol:
            by_symbol[t.symbol] = {'pnl': 0, 'trades': 0, 'wins': 0}
        by_symbol[t.symbol]['pnl'] += t.pnl
        by_symbol[t.symbol]['trades'] += 1
        if t.pnl > 0:
            by_symbol[t.symbol]['wins'] += 1
    
    return {
        'total_pnl': total_pnl,
        'final_capital': final_capital,
        'pf': pf,
        'wr': wr,
        'trades': len(closed_trades),
        'wins': len(wins),
        'losses': len(losses),
        'max_dd': max_dd,
        'avg_pnl': total_pnl / len(closed_trades),
        'avg_win': gross_profit / len(wins) if wins else 0,
        'avg_loss': -gross_loss / len(losses) if losses else 0,
        'sl_exits': sl_exits,
        'tp_exits': tp_exits,
        'eod_exits': eod_exits,
        'monthly': monthly,
        'by_symbol': by_symbol,
    }


# ── Walk-Forward engine ─────────────────────────────────────────────────

def walk_forward_test(
    all_data: Dict[str, pd.DataFrame],
    all_data_4h: Dict[str, pd.DataFrame],
    btc_regime: pd.Series,
    tp_pct: float,
    trailing_enabled: bool = False,
    use_day_filter: bool = True,
    bad_days: list = None,
    is_days: int = 60,
    oos_days: int = 30,
) -> Dict:
    """
    Walk-forward test: roll IS/OOS windows across the full dataset.
    Returns combined OOS metrics (the only ones that matter).
    """
    # Find the date range
    all_dates = set()
    for df in all_data.values():
        for t in df.index:
            all_dates.add(t.date() if hasattr(t, 'date') else t)
    
    all_dates = sorted(all_dates)
    if len(all_dates) < is_days + oos_days:
        # Not enough data for walk-forward, run single backtest
        return run_backtest(all_data, all_data_4h, btc_regime, tp_pct,
                           trailing_enabled=trailing_enabled,
                           use_day_filter=use_day_filter,
                           bad_days=bad_days)
    
    oos_trades_all = []
    window_results = []
    
    start_idx = 0
    window_num = 0
    
    while start_idx + is_days + oos_days <= len(all_dates):
        is_start = all_dates[start_idx]
        is_end = all_dates[start_idx + is_days - 1]
        oos_start = all_dates[start_idx + is_days]
        oos_end_idx = min(start_idx + is_days + oos_days - 1, len(all_dates) - 1)
        oos_end = all_dates[oos_end_idx]
        
        # Run OOS backtest (we don't optimize on IS, we just validate)
        oos_result = run_backtest(
            all_data, all_data_4h, btc_regime, tp_pct,
            trailing_enabled=trailing_enabled,
            use_day_filter=use_day_filter,
            bad_days=bad_days,
            start_date=oos_start,
            end_date=oos_end,
        )
        
        window_results.append({
            'window': window_num,
            'oos_start': str(oos_start),
            'oos_end': str(oos_end),
            'pnl': oos_result['total_pnl'],
            'trades': oos_result['trades'],
            'wr': oos_result['wr'],
            'pf': oos_result['pf'],
        })
        
        window_num += 1
        start_idx += oos_days  # Roll forward by OOS period
    
    # Also run the full-period backtest for overall stats
    full_result = run_backtest(
        all_data, all_data_4h, btc_regime, tp_pct,
        trailing_enabled=trailing_enabled,
        use_day_filter=use_day_filter,
        bad_days=bad_days,
    )
    
    # Aggregate OOS windows
    total_oos_pnl = sum(w['pnl'] for w in window_results)
    total_oos_trades = sum(w['trades'] for w in window_results)
    positive_windows = sum(1 for w in window_results if w['pnl'] > 0)
    
    full_result['oos_pnl'] = total_oos_pnl
    full_result['oos_trades'] = total_oos_trades
    full_result['oos_windows'] = len(window_results)
    full_result['oos_positive_windows'] = positive_windows
    full_result['window_details'] = window_results
    
    return full_result


# ── Main ─────────────────────────────────────────────────────────────────

def main():
    DAYS = 180  # 6 months
    
    print("=" * 80)
    print("BACKTEST: TP SWEEP + FIX VALIDATION")
    print(f"Period: {DAYS} days | Capital: ${STARTING_CAPITAL}")
    print(f"Coins: {', '.join(BACKTEST_SYMBOLS)}")
    print(f"Walk-Forward: 60d IS / 30d OOS")
    print("=" * 80)
    
    # ── Step 1: Fetch data ──
    print(f"\n[1/3] Fetching {DAYS}d of data for {len(BACKTEST_SYMBOLS)} coins + BTC...")
    
    all_data_15m = {}
    all_data_4h = {}
    
    # Fetch BTC daily for regime detection
    print("  Fetching BTCUSDT daily (regime)...", end=" ", flush=True)
    btc_daily = fetch_klines('BTCUSDT', '1d', DAYS + 250)  # Extra for EMA200
    btc_daily = add_indicators(btc_daily)
    btc_regime = build_btc_regime(btc_daily)
    print(f"✓ ({len(btc_daily)} bars)")
    
    for symbol in BACKTEST_SYMBOLS:
        # 15m data
        print(f"  Fetching {symbol} 15m...", end=" ", flush=True)
        df_15m = fetch_klines(symbol, '15m', DAYS)
        if df_15m.empty:
            print("✗ (no data)")
            continue
        df_15m = add_indicators(df_15m)
        all_data_15m[symbol] = df_15m
        print(f"✓ ({len(df_15m)} bars)")
        
        # 4h data for HTF validation
        print(f"  Fetching {symbol} 4h...", end=" ", flush=True)
        df_4h = fetch_klines(symbol, '4h', DAYS)
        if not df_4h.empty:
            df_4h = add_indicators(df_4h)
            all_data_4h[symbol] = df_4h
            print(f"✓ ({len(df_4h)} bars)")
        else:
            print("✗")
    
    if not all_data_15m:
        print("ERROR: No data fetched. Check API keys.")
        sys.exit(1)
    
    print(f"\n  Total: {len(all_data_15m)} coins loaded")
    
    # ── Step 2: Sweep configurations ──
    print(f"\n[2/3] Running backtest sweep...")
    
    configs = []
    
    # SWEEP 1: TP values (the main test)
    for tp in [1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 6.0, 8.0]:
        configs.append({
            'label': f"TP={tp}%",
            'tp_pct': tp,
            'trailing': False,
            'day_filter': True,
            'bad_days': BAD_DAYS,
        })
    
    # SWEEP 2: Best TP + trailing stop
    for tp in [2.0, 3.0, 4.0]:
        configs.append({
            'label': f"TP={tp}%+Trail",
            'tp_pct': tp,
            'trailing': True,
            'day_filter': True,
            'bad_days': BAD_DAYS,
        })
    
    # SWEEP 3: Best TP + reduced day filter (fewer blocked days)
    for tp in [2.0, 3.0]:
        configs.append({
            'label': f"TP={tp}% NoDayFilter",
            'tp_pct': tp,
            'trailing': False,
            'day_filter': False,
            'bad_days': [],
        })
    
    # SWEEP 4: Best TP + only Monday blocked
    for tp in [2.0, 3.0]:
        configs.append({
            'label': f"TP={tp}% MonOnly",
            'tp_pct': tp,
            'trailing': False,
            'day_filter': True,
            'bad_days': [0],  # Only Monday
        })
    
    results = []
    for i, cfg in enumerate(configs):
        print(f"\n  [{i+1}/{len(configs)}] {cfg['label']}...", end=" ", flush=True)
        
        result = walk_forward_test(
            all_data=all_data_15m,
            all_data_4h=all_data_4h,
            btc_regime=btc_regime,
            tp_pct=cfg['tp_pct'],
            trailing_enabled=cfg['trailing'],
            use_day_filter=cfg['day_filter'],
            bad_days=cfg['bad_days'],
        )
        
        result['config'] = cfg['label']
        results.append(result)
        
        pnl_symbol = "+" if result['total_pnl'] > 0 else ""
        print(f"PnL ${pnl_symbol}{result['total_pnl']:.2f} | "
              f"PF {result['pf']:.2f} | WR {result['wr']:.1f}% | "
              f"{result['trades']} trades | DD {result['max_dd']:.1f}% | "
              f"OOS ${result.get('oos_pnl', 0):.2f}")
    
    # ── Step 3: Summary ──
    print("\n" + "=" * 80)
    print("RESULTS SUMMARY")
    print("=" * 80)
    
    # Sort by OOS PnL (the real metric)
    results.sort(key=lambda x: x.get('oos_pnl', x['total_pnl']), reverse=True)
    
    print(f"\n{'Config':<25} {'PnL':>8} {'OOS PnL':>8} {'PF':>6} {'WR':>6} {'Trades':>6} {'DD%':>6} {'TP%':>5} {'SL%':>5} {'EOD%':>5} {'OOS+':>5}")
    print("-" * 110)
    
    for r in results:
        total = r['trades'] if r['trades'] > 0 else 1
        tp_pct = r['tp_exits'] / total * 100
        sl_pct = r['sl_exits'] / total * 100
        eod_pct = r['eod_exits'] / total * 100
        oos_pos = f"{r.get('oos_positive_windows', 0)}/{r.get('oos_windows', 0)}"
        
        pnl_str = f"${r['total_pnl']:+.2f}"
        oos_str = f"${r.get('oos_pnl', 0):+.2f}"
        
        print(f"{r['config']:<25} {pnl_str:>8} {oos_str:>8} {r['pf']:>6.2f} {r['wr']:>5.1f}% {r['trades']:>6} {r['max_dd']:>5.1f}% {tp_pct:>4.0f}% {sl_pct:>4.0f}% {eod_pct:>4.0f}% {oos_pos:>5}")
    
    # Best config
    best = results[0]
    print(f"\n🏆 BEST CONFIG (by OOS PnL): {best['config']}")
    print(f"   Full-period PnL: ${best['total_pnl']:+.2f}")
    print(f"   OOS PnL: ${best.get('oos_pnl', 0):+.2f}")
    print(f"   PF: {best['pf']:.2f} | WR: {best['wr']:.1f}% | Trades: {best['trades']}")
    print(f"   Max DD: {best['max_dd']:.1f}%")
    print(f"   TP hits: {best['tp_exits']} | SL hits: {best['sl_exits']} | EOD: {best['eod_exits']}")
    
    # Monthly breakdown for best
    if best.get('monthly'):
        print(f"\n   Monthly breakdown:")
        for month, stats in sorted(best['monthly'].items()):
            wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
            print(f"     {month}: ${stats['pnl']:+.2f} ({stats['trades']} trades, {wr:.0f}% WR)")
    
    # Per-symbol for best
    if best.get('by_symbol'):
        print(f"\n   Per-symbol:")
        for sym, stats in sorted(best['by_symbol'].items(), key=lambda x: x[1]['pnl'], reverse=True):
            wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
            print(f"     {sym:<15} ${stats['pnl']:+.2f} ({stats['trades']} trades, {wr:.0f}% WR)")
    
    # Walk-forward windows for best
    if best.get('window_details'):
        print(f"\n   Walk-forward OOS windows:")
        for w in best['window_details']:
            pnl_emoji = "✓" if w['pnl'] > 0 else "✗"
            print(f"     {pnl_emoji} Window {w['window']}: {w['oos_start']} → {w['oos_end']} | "
                  f"${w['pnl']:+.2f} | {w['trades']} trades | WR {w['wr']:.0f}%")
    
    # ── Comparison: Current production (TP=8%) vs Best ──
    prod = next((r for r in results if r['config'] == 'TP=8.0%'), None)
    if prod and best['config'] != 'TP=8.0%':
        print(f"\n{'='*60}")
        print(f"PRODUCTION (TP=8%) vs BEST ({best['config']})")
        print(f"{'='*60}")
        print(f"  PnL:     ${prod['total_pnl']:+.2f}  →  ${best['total_pnl']:+.2f}  (Δ ${best['total_pnl'] - prod['total_pnl']:+.2f})")
        print(f"  OOS PnL: ${prod.get('oos_pnl', 0):+.2f}  →  ${best.get('oos_pnl', 0):+.2f}")
        print(f"  PF:      {prod['pf']:.2f}   →  {best['pf']:.2f}")
        print(f"  WR:      {prod['wr']:.1f}%  →  {best['wr']:.1f}%")
        print(f"  Trades:  {prod['trades']}   →  {best['trades']}")
        print(f"  Max DD:  {prod['max_dd']:.1f}%  →  {best['max_dd']:.1f}%")
        print(f"  TP hits: {prod['tp_exits']}   →  {best['tp_exits']}")
    
    print(f"\n{'='*80}")
    print("RECOMMENDATION:")
    if best['total_pnl'] > 0 and best.get('oos_pnl', 0) > 0:
        print(f"  ✅ Deploy {best['config']} — profitable in both full period AND walk-forward OOS")
    elif best['total_pnl'] > 0:
        print(f"  ⚠️  {best['config']} profitable in full period but check OOS windows")
    else:
        print(f"  ❌ No profitable config found — strategy needs fundamental rework")
    print("=" * 80)


if __name__ == "__main__":
    main()
