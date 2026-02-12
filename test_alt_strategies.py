#!/usr/bin/env python3
"""
Alternative Strategy Tester v1.0
=================================
Tests fundamentally different strategies against our 1-year cached data.
Completely independent from production bot — safe to run anytime.

Strategies tested:
  1. MEAN REVERSION  — Fade extreme moves (RSI + BB oversold/overbought)
  2. BREAKOUT        — Wait for consolidation squeeze, ride the break
  3. FUNDING ARBI    — Trade against extreme funding (collect payments)
  4. VOLATILITY-ATR  — Dynamic SL/TP based on ATR, not fixed %

Each compared head-to-head vs v2.9.0 baseline on same data.

Usage:
  python test_alt_strategies.py 1          # Test Strategy 1 (Mean Reversion)
  python test_alt_strategies.py 2          # Test Strategy 2 (Breakout)
  python test_alt_strategies.py 3          # Test Strategy 3 (Funding Arbi)
  python test_alt_strategies.py 4          # Test Strategy 4 (Volatility-ATR)
  python test_alt_strategies.py all        # Test all strategies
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
# SHARED SETTINGS (same as production v2.9.0)
# ============================================================================
LEVERAGE = 5
STARTING_CAPITAL = 40.0
RISK_PER_TRADE_PCT = 0.5
MAX_POSITION_SIZE_PCT = 15
TRADING_FEE_PCT = 0.04
MAX_OPEN_POSITIONS = 5
TRADE_COOLDOWN_MINUTES = 60

BAD_TRADING_HOURS = [0, 3, 4, 6, 20, 21]
BAD_TRADING_DAYS = [0, 2, 4, 6]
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

TEST_COINS = [
    'DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT', 'WIFUSDT',
    'XRPUSDT', 'NEARUSDT', 'DOTUSDT', 'ALGOUSDT',
]
TEST_COINS = [c for c in TEST_COINS if c not in BLACKLISTED_PAIRS]

VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK']


# ============================================================================
# INDICATORS (exact copy from backtest_v231.py)
# ============================================================================
def add_all_indicators(df):
    """Add all technical indicators"""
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
    df['atr_pct'] = (df['atr'] / df['close']) * 100  # ATR as % of price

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
# BTC REGIME DETECTION (shared, from backtest_v231.py)
# ============================================================================
def classify_btc_regime(btc_daily):
    btc_daily = btc_daily.copy()
    btc_daily['ema50'] = btc_daily['close'].ewm(span=50, adjust=False).mean()
    btc_daily['ema200'] = btc_daily['close'].ewm(span=200, adjust=False).mean()
    regimes = {}
    for idx, row in btc_daily.iterrows():
        date = idx.date() if hasattr(idx, 'date') else idx
        if row['close'] > row['ema50'] > row['ema200']:
            regime = 'BULL'
        elif row['close'] < row['ema50'] < row['ema200']:
            regime = 'BEAR'
        elif row['close'] > row['ema50'] and row['ema50'] < row['ema200']:
            regime = 'SIDEWAYS'
        else:
            regime = 'SIDEWAYS'
        regimes[date] = {'regime': regime}
    return regimes

def get_regime_at(regimes, timestamp):
    date = timestamp.date() if hasattr(timestamp, 'date') else timestamp
    regime = regimes.get(date, {'regime': 'UNKNOWN'})
    r = regime['regime']
    if r == 'BEAR':
        allow_longs, allow_shorts, size_mult = False, True, 1.0
    elif r == 'BULL':
        if REGIME_BULL_ACTION == 'pause':
            allow_longs, allow_shorts, size_mult = False, False, 0.0
        elif REGIME_BULL_ACTION == 'longs_only':
            allow_longs, allow_shorts, size_mult = True, False, 0.5
        else:
            allow_longs, allow_shorts, size_mult = False, False, 0.0
    elif r == 'SIDEWAYS':
        allow_longs, allow_shorts, size_mult = False, True, 1.0
    else:
        allow_longs, allow_shorts, size_mult = False, True, 0.5
    return {'regime': r, 'allow_longs': allow_longs, 'allow_shorts': allow_shorts, 'size_multiplier': size_mult}


# ============================================================================
# STRATEGY 1: MEAN REVERSION
# ============================================================================
def strategy_mean_reversion(df, symbol, params=None):
    """
    Mean Reversion: Fade extreme moves.
    SHORT when RSI > 75 AND price > upper BB AND stoch > 80
    LONG when RSI < 25 AND price < lower BB AND stoch < 20
    
    Key difference from v2.9.0: We're betting on price RETURNING to mean,
    not continuing the trend. Works best in sideways/ranging markets.
    """
    if params is None:
        params = {
            'rsi_ob': 75,       # RSI overbought threshold
            'rsi_os': 25,       # RSI oversold threshold
            'bb_extreme': 0.05, # BB position extreme (< 0.05 or > 0.95)
            'stoch_ob': 80,
            'stoch_os': 20,
            'sl_pct': 1.5,      # Wider SL (mean reversion needs room)
            'tp_pct': 3.0,      # Tighter TP (target the mean, not a trend)
            'min_adx_max': 30,  # ADX must be < 30 (no strong trend)
        }
    
    if len(df) < 50:
        return None, 0, 0
    
    latest = df.iloc[-1]
    rsi = latest.get('rsi', 50)
    bb_pos = latest.get('bb_position', 0.5)
    stoch_k = latest.get('stoch_k', 50)
    adx = latest.get('adx', 25)
    
    if pd.isna(rsi) or pd.isna(bb_pos) or pd.isna(stoch_k):
        return None, 0, 0
    
    # Don't trade in strong trends — mean reversion fails there
    if not pd.isna(adx) and adx > params['min_adx_max']:
        return None, 0, 0
    
    signal = None
    strength = 0.0
    
    # OVERBOUGHT → SHORT (fade the pump)
    if rsi > params['rsi_ob'] and bb_pos > (1 - params['bb_extreme']) and stoch_k > params['stoch_ob']:
        signal = 'SHORT'
        strength = min(1.0, (rsi - params['rsi_ob']) / 15 + (bb_pos - 0.95) * 5)
    
    # OVERSOLD → LONG (fade the dump)
    elif rsi < params['rsi_os'] and bb_pos < params['bb_extreme'] and stoch_k < params['stoch_os']:
        signal = 'LONG'
        strength = min(1.0, (params['rsi_os'] - rsi) / 15 + (0.05 - bb_pos) * 5)
    
    if signal and strength < 0.3:
        return None, 0, 0
    
    return signal, max(strength, 0.45), latest['close'] if signal else 0


# ============================================================================
# STRATEGY 2: BREAKOUT (Bollinger Squeeze)
# ============================================================================
def strategy_breakout(df, symbol, params=None):
    """
    Breakout: Wait for BB squeeze (low volatility), then trade the breakout.
    
    Entry: BB width < 50% of 50-period average (squeeze detected)
           AND price breaks above/below BB with volume > 1.5x average
    
    Key difference: Waits for compression, then rides expansion.
    High win rate but fewer trades.
    """
    if params is None:
        params = {
            'squeeze_threshold': 0.5,   # BB width must be < 50% of avg
            'squeeze_lookback': 50,      # Periods to calculate avg BB width
            'volume_breakout': 1.5,      # Volume must be 1.5x average
            'sl_pct': 1.0,              # Moderate SL
            'tp_pct': 5.0,              # Large TP (breakouts can run)
            'min_adx': 15,              # ADX must be rising (trend starting)
        }
    
    if len(df) < params['squeeze_lookback'] + 10:
        return None, 0, 0
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    bb_width = latest.get('bb_width', np.nan)
    volume_ratio = latest.get('volume_ratio', 1.0)
    
    if pd.isna(bb_width):
        return None, 0, 0
    
    # Calculate average BB width over lookback
    avg_bb_width = df['bb_width'].rolling(params['squeeze_lookback']).mean().iloc[-1]
    if pd.isna(avg_bb_width) or avg_bb_width == 0:
        return None, 0, 0
    
    # Check for squeeze: current BB width much narrower than average
    squeeze_ratio = bb_width / avg_bb_width
    if squeeze_ratio > params['squeeze_threshold']:
        return None, 0, 0  # No squeeze, skip
    
    # Check volume breakout
    if pd.isna(volume_ratio) or volume_ratio < params['volume_breakout']:
        return None, 0, 0
    
    signal = None
    strength = 0.0
    
    # Breakout UP → LONG
    if latest['close'] > latest.get('bb_upper', latest['close']):
        signal = 'LONG'
        strength = min(1.0, volume_ratio / 3 + (1 - squeeze_ratio))
    
    # Breakout DOWN → SHORT
    elif latest['close'] < latest.get('bb_lower', latest['close']):
        signal = 'SHORT'
        strength = min(1.0, volume_ratio / 3 + (1 - squeeze_ratio))
    
    if signal and strength < 0.4:
        return None, 0, 0
    
    return signal, max(strength, 0.45), latest['close'] if signal else 0


# ============================================================================
# STRATEGY 3: FUNDING RATE ARBITRAGE
# ============================================================================
def strategy_funding_arb(df, symbol, funding_rate=None, params=None):
    """
    Funding Rate Arbitrage: Trade against extreme funding to collect payments.
    
    When funding is very positive (>0.05%) → SHORT (collect funding + fade crowded longs)
    When funding is very negative (<-0.05%) → LONG (collect funding + fade crowded shorts)
    
    Key difference: Signal comes from market structure (funding), not price action.
    Lower frequency, higher conviction.
    """
    if params is None:
        params = {
            'extreme_long_threshold': 0.0005,   # 0.05% = longs paying a lot
            'extreme_short_threshold': -0.0005,  # -0.05% = shorts paying a lot
            'sl_pct': 2.0,                       # Wide SL (hold through noise)
            'tp_pct': 4.0,                       # Moderate TP
            'require_trend_confirm': True,        # Require EMA alignment
        }
    
    if funding_rate is None or len(df) < 50:
        return None, 0, 0
    
    latest = df.iloc[-1]
    trend = latest.get('trend', 0)
    rsi = latest.get('rsi', 50)
    
    signal = None
    strength = 0.0
    
    # Extreme positive funding → SHORT (longs are crowded, fade them)
    if funding_rate > params['extreme_long_threshold']:
        if not params['require_trend_confirm'] or trend <= 0:
            signal = 'SHORT'
            strength = min(1.0, abs(funding_rate) / 0.001)
    
    # Extreme negative funding → LONG (shorts are crowded, fade them)
    elif funding_rate < params['extreme_short_threshold']:
        if not params['require_trend_confirm'] or trend >= 0:
            signal = 'LONG'
            strength = min(1.0, abs(funding_rate) / 0.001)
    
    if signal and strength < 0.3:
        return None, 0, 0
    
    return signal, max(strength, 0.45), latest['close'] if signal else 0


# ============================================================================
# STRATEGY 4: VOLATILITY-ADAPTIVE (ATR-based SL/TP)
# ============================================================================
def strategy_volatility_atr(df, symbol, params=None):
    """
    Volatility-Adaptive: Same momentum signal as v2.9.0, but SL/TP
    dynamically sized based on ATR instead of fixed %.
    
    SL = 1.5 * ATR (adapts to coin's volatility)
    TP = 4.0 * ATR (risk-reward maintained)
    
    Key difference: A 0.8% SL on SOL is very different from 0.8% on DOGE.
    ATR normalizes risk across all coins.
    """
    if params is None:
        params = {
            'sl_atr_mult': 1.5,    # SL = 1.5x ATR
            'tp_atr_mult': 6.0,    # TP = 6.0x ATR (4:1 R:R)
            'min_strength': 0.45,
            'min_atr_pct': 0.3,    # Skip very low volatility
            'max_atr_pct': 3.0,    # Skip insane volatility
        }
    
    if len(df) < 50:
        return None, 0, 0
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    atr = latest.get('atr', np.nan)
    atr_pct = latest.get('atr_pct', np.nan)
    
    if pd.isna(atr) or pd.isna(atr_pct):
        return None, 0, 0
    
    # Skip too calm or too volatile
    if atr_pct < params['min_atr_pct'] or atr_pct > params['max_atr_pct']:
        return None, 0, 0
    
    # Use same momentum signal logic as v2.9.0 (simplified)
    long_score = 0.0
    short_score = 0.0
    
    # Trend
    trend = latest['trend']
    if trend == 1: long_score += 0.25
    elif trend == -1: short_score += 0.25
    
    # RSI
    rsi = latest.get('rsi', 50)
    if not pd.isna(rsi):
        if rsi < 45: long_score += 0.15
        elif rsi > 55: short_score += 0.15
    
    # MACD
    macd_hist = latest.get('macd_hist', 0)
    prev_macd = prev.get('macd_hist', 0)
    if not pd.isna(macd_hist) and not pd.isna(prev_macd):
        if macd_hist > 0 and macd_hist > prev_macd: long_score += 0.10
        elif macd_hist < 0 and macd_hist < prev_macd: short_score += 0.10
    
    # Momentum
    if len(df) >= 4:
        price_1h_ago = df.iloc[-4]['close']
        pch = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        if abs(pch) > 1.5:
            if pch > 0: long_score += 0.20
            else: short_score += 0.20
        elif abs(pch) > 0.5:
            if pch > 0: long_score += 0.10
            else: short_score += 0.10
    
    # BB
    bb_pos = latest.get('bb_position', 0.5)
    if not pd.isna(bb_pos):
        if bb_pos < 0.1: long_score += 0.15
        elif bb_pos > 0.9: short_score += 0.15
    
    # Determine signal
    signal = None
    strength = 0
    if long_score > short_score and long_score >= params['min_strength']:
        signal = 'LONG'
        strength = long_score
    elif short_score > long_score and short_score >= params['min_strength']:
        signal = 'SHORT'
        strength = short_score
    
    if signal is None:
        return None, 0, 0
    
    # Dynamic SL/TP based on ATR
    sl_pct = atr_pct * params['sl_atr_mult']
    tp_pct = atr_pct * params['tp_atr_mult']
    
    # Clamp to reasonable bounds
    sl_pct = max(0.3, min(sl_pct, 3.0))
    tp_pct = max(1.0, min(tp_pct, 15.0))
    
    return signal, strength, latest['close'], sl_pct, tp_pct


# ============================================================================
# SIMULATION ENGINE
# ============================================================================
def run_simulation(strategy_name, signal_func, coin_data, regimes, funding_data=None, 
                   days=365, sl_pct=None, tp_pct=None, allow_longs_override=None):
    """
    Generic walk-forward simulation engine.
    Returns results dict.
    """
    print(f"\n{'='*70}")
    print(f"  STRATEGY: {strategy_name}")
    print(f"  Period: {days} days | Capital: ${STARTING_CAPITAL}")
    if sl_pct and tp_pct:
        print(f"  SL: {sl_pct}% | TP: {tp_pct}%")
    print(f"{'='*70}")
    
    all_trades = []
    open_positions = []
    cooldowns = {}
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0
    equity_curve = []
    
    stats = {
        'total_signals': 0,
        'blocked_regime': 0,
        'blocked_blacklist': 0,
        'blocked_hours': 0,
        'blocked_days': 0,
        'blocked_cooldown': 0,
        'blocked_funding': 0,
        'passed': 0,
    }
    
    # Time range
    all_times = set()
    for sym, data in coin_data.items():
        all_times.update(data['15m'].index)
    all_times = sorted(all_times)
    
    cutoff = datetime.now() - timedelta(days=days)
    cutoff = pd.Timestamp(cutoff)
    test_times = [t for t in all_times if t >= cutoff]
    
    print(f"  Simulating {len(test_times)} time steps...")
    
    for step, current_time in enumerate(test_times):
        if step % 5000 == 0 and step > 0:
            pnl = sum(t['pnl'] for t in all_trades)
            print(f"   Step {step}/{len(test_times)}: {len(all_trades)} trades, ${pnl:.2f}")
        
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
            if capital > peak_capital:
                peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown:
                max_drawdown = dd
        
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
            
            # Generate signal based on strategy
            use_dynamic_sltp = False
            trade_sl_pct = sl_pct
            trade_tp_pct = tp_pct
            
            if strategy_name == 'FUNDING_ARB':
                # Get funding rate for this symbol at this time
                fr = None
                if funding_data and symbol in funding_data:
                    fr_list = funding_data[symbol]
                    idx = bisect.bisect_right(fr_list, (current_time,)) - 1
                    if idx >= 0:
                        fr = fr_list[idx][1]
                result = signal_func(window, symbol, funding_rate=fr)
                if result is None or result[0] is None:
                    continue
                signal, strength, price = result
            elif strategy_name == 'VOLATILITY_ATR':
                result = signal_func(window, symbol)
                if result is None or result[0] is None:
                    continue
                signal, strength, price, trade_sl_pct, trade_tp_pct = result
                use_dynamic_sltp = True
            else:
                result = signal_func(window, symbol)
                if result is None or result[0] is None:
                    continue
                signal, strength, price = result
            
            stats['total_signals'] += 1
            
            # ---- FILTER CHAIN ----
            if symbol in BLACKLISTED_PAIRS:
                stats['blocked_blacklist'] += 1
                continue
            
            hour = current_time.hour
            if hour in BAD_TRADING_HOURS:
                stats['blocked_hours'] += 1
                continue
            
            weekday = current_time.weekday()
            if weekday in BAD_TRADING_DAYS:
                stats['blocked_days'] += 1
                continue
            
            if symbol in cooldowns:
                mins = (current_time - cooldowns[symbol]).total_seconds() / 60
                if mins < TRADE_COOLDOWN_MINUTES:
                    stats['blocked_cooldown'] += 1
                    continue
            
            # Direction filter
            if signal == 'LONG' and not regime_info['allow_longs']:
                if allow_longs_override is not True:
                    stats['blocked_regime'] += 1
                    continue
            if signal == 'SHORT' and not regime_info['allow_shorts']:
                stats['blocked_regime'] += 1
                continue
            
            if regime_info['size_multiplier'] <= 0:
                stats['blocked_regime'] += 1
                continue
            
            # ---- ENTER TRADE ----
            stats['passed'] += 1
            entry_price = price
            
            risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
            stop_dist = (trade_sl_pct if trade_sl_pct else 0.8) / 100
            position_value = risk_amount / stop_dist if stop_dist > 0 else risk_amount * 10
            max_pv = capital * (MAX_POSITION_SIZE_PCT / 100) * LEVERAGE
            position_value = min(position_value, max_pv)
            position_value *= regime_info['size_multiplier']
            
            actual_sl_pct = trade_sl_pct if trade_sl_pct else 0.8
            actual_tp_pct = trade_tp_pct if trade_tp_pct else 6.0
            
            if signal == 'LONG':
                sl = entry_price * (1 - actual_sl_pct / 100)
                tp = entry_price * (1 + actual_tp_pct / 100)
            else:
                sl = entry_price * (1 + actual_sl_pct / 100)
                tp = entry_price * (1 - actual_tp_pct / 100)
            
            open_positions.append({
                'symbol': symbol, 'side': signal,
                'entry_price': entry_price, 'entry_time': current_time,
                'stop_loss': sl, 'take_profit': tp,
                'strength': strength, 'position_value': position_value,
            })
    
    # ========================================================================
    # RESULTS
    # ========================================================================
    return compute_results(strategy_name, all_trades, equity_curve, max_drawdown, 
                          capital, stats, days)


def compute_results(strategy_name, all_trades, equity_curve, max_drawdown, 
                    final_capital, stats, days):
    """Compute and print results"""
    print(f"\n{'='*70}")
    print(f"  {strategy_name} RESULTS")
    print(f"{'='*70}")
    
    if not all_trades:
        print("  ❌ No trades executed!")
        print(f"  Filter stats: {stats}")
        return {
            'strategy': strategy_name,
            'pnl': 0,
            'trades': 0,
            'win_rate': 0,
            'pf': 0,
            'dd': 0,
            'neg_months': 0,
            'avg_win': 0,
            'avg_loss': 0,
            'monthly': {},
        }
    
    total = len(all_trades)
    winners = [t for t in all_trades if t['pnl'] > 0]
    losers = [t for t in all_trades if t['pnl'] <= 0]
    
    total_pnl = sum(t['pnl'] for t in all_trades)
    gross_profit = sum(t['pnl'] for t in winners) if winners else 0
    gross_loss = abs(sum(t['pnl'] for t in losers)) if losers else 0.01
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    win_rate = len(winners) / total * 100
    
    tp_trades = [t for t in all_trades if t['exit_reason'] == 'TP']
    sl_trades = [t for t in all_trades if t['exit_reason'] == 'SL']
    
    avg_win = np.mean([t['pnl'] for t in winners]) if winners else 0
    avg_loss = np.mean([t['pnl'] for t in losers]) if losers else 0
    
    # Monthly breakdown
    monthly = defaultdict(float)
    for t in all_trades:
        month = t['entry_time'].strftime('%Y-%m')
        monthly[month] += t['pnl']
    
    neg_months = sum(1 for v in monthly.values() if v < 0)
    
    print(f"\n  📊 Total Trades:    {total}")
    print(f"  ✅ Winners:         {len(winners)} ({win_rate:.1f}%)")
    print(f"  ❌ Losers:          {len(losers)} ({100-win_rate:.1f}%)")
    print(f"  🎯 TP Hits:         {len(tp_trades)}")
    print(f"  🛑 SL Hits:         {len(sl_trades)}")
    print(f"\n  💰 Total PnL:       ${total_pnl:+.2f}")
    print(f"  📈 Profit Factor:   {profit_factor:.2f}")
    print(f"  📉 Max Drawdown:    {max_drawdown:.1f}%")
    print(f"  💵 Final Capital:   ${final_capital:.2f}")
    print(f"\n  📊 Avg Win:         ${avg_win:+.2f}")
    print(f"  📊 Avg Loss:        ${avg_loss:+.2f}")
    print(f"  📊 Win/Loss Ratio:  {abs(avg_win/avg_loss):.2f}x" if avg_loss != 0 else "")
    
    print(f"\n  📅 Monthly PnL:")
    for month in sorted(monthly.keys()):
        marker = "✅" if monthly[month] >= 0 else "❌"
        print(f"     {month}: ${monthly[month]:+.2f} {marker}")
    print(f"  Negative months: {neg_months}/{len(monthly)}")
    
    print(f"\n  🔍 Filter Stats:")
    print(f"     Signals: {stats['total_signals']} | Passed: {stats['passed']}")
    print(f"     Blocked regime: {stats['blocked_regime']} | hours: {stats['blocked_hours']} | days: {stats['blocked_days']}")
    
    result = {
        'strategy': strategy_name,
        'pnl': total_pnl,
        'trades': total,
        'win_rate': win_rate,
        'pf': profit_factor,
        'dd': max_drawdown,
        'neg_months': neg_months,
        'avg_win': avg_win,
        'avg_loss': avg_loss,
        'monthly': dict(monthly),
    }
    return result


# ============================================================================
# MAIN
# ============================================================================
def main():
    if len(sys.argv) < 2:
        print("Usage: python test_alt_strategies.py [1|2|3|4|all] [days=365] [SYMBOL1,SYMBOL2,...]")
        print("  1 = Mean Reversion")
        print("  2 = Breakout (BB Squeeze)")
        print("  3 = Funding Rate Arbitrage")
        print("  4 = Volatility-ATR Adaptive")
        print("  all = Test all strategies")
        print("  Optional symbols override, e.g. BTCUSDT,ETHUSDT")
        sys.exit(1)
    
    choice = sys.argv[1].lower()
    days = int(sys.argv[2]) if len(sys.argv) > 2 else 365
    custom_symbols = None
    if len(sys.argv) > 3:
        custom_symbols = [s.strip().upper() for s in sys.argv[3].split(',') if s.strip()]
    
    test_symbols = custom_symbols if custom_symbols else TEST_COINS
    print(f"   Symbols requested: {', '.join(test_symbols)}")
    if custom_symbols:
        # For ad-hoc symbol testing, don't auto-block requested symbols.
        global BLACKLISTED_PAIRS
        BLACKLISTED_PAIRS = [s for s in BLACKLISTED_PAIRS if s not in custom_symbols]
    
    # ---- Load data ----
    print(f"\n📁 Loading cached data...")
    try:
        from download_data import load_cached
    except ImportError:
        print("❌ Cannot import load_cached from download_data.py")
        sys.exit(1)
    
    # Load BTC daily for regime
    btc_daily = load_cached('BTCUSDT', '1d')
    if btc_daily is None or len(btc_daily) < 30:
        btc_htf = load_cached('BTCUSDT', '1h')
        if btc_htf is None:
            btc_htf = load_cached('BTCUSDT', '15m')
        if btc_htf is not None and len(btc_htf) >= 200:
            btc_daily = btc_htf.resample('1D').agg({
                'open': 'first',
                'high': 'max',
                'low': 'min',
                'close': 'last',
                'volume': 'sum',
            }).dropna()
            print(f"   BTC daily fallback from intraday bars: {len(btc_daily)} days")
    
    if btc_daily is None or len(btc_daily) < 30:
        print("❌ Need BTC data for regime detection (daily or intraday fallback)")
        sys.exit(1)
    regimes = classify_btc_regime(btc_daily)
    print(f"   BTC regime data: {len(regimes)} days")
    
    # Load coin data
    coin_data = {}
    for symbol in test_symbols:
        df_15m = load_cached(symbol, '15m')
        df_1h = load_cached(symbol, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None and len(df_1h) > 50:
                df_1h = add_all_indicators(df_1h)
            coin_data[symbol] = {'15m': df_15m, '1h': df_1h}
    print(f"   Loaded {len(coin_data)} coins")
    if not coin_data:
        print("❌ No coin data loaded for requested symbols/timeframes")
        sys.exit(1)
    
    # Load funding data
    funding_data = {}
    funding_path = os.path.join(os.path.dirname(__file__), 'data', 'cache', 'funding_rates.json')
    if os.path.exists(funding_path):
        with open(funding_path, 'r') as f:
            raw = json.load(f)
        for symbol, records in raw.items():
            fr_list = []
            for rec in records:
                # Support both formats: test_funding.py uses 'time'/'rate',
                # backtest_v231.py uses 'fundingTime'/'fundingRate'
                ts_key = 'fundingTime' if 'fundingTime' in rec else 'time'
                rate_key = 'fundingRate' if 'fundingRate' in rec else 'rate'
                ts = pd.Timestamp(rec[ts_key], unit='ms', tz='UTC').tz_localize(None)
                fr_list.append((ts, float(rec[rate_key])))
            fr_list.sort(key=lambda x: x[0])
            funding_data[symbol] = fr_list
        print(f"   Loaded funding rates for {len(funding_data)} symbols")
    
    results = []
    
    # ---- Run selected strategies ----
    if choice in ('1', 'all'):
        print("\n" + "🔵"*35)
        print("  STRATEGY 1: MEAN REVERSION")
        print("🔵"*35)
        r = run_simulation(
            'MEAN_REVERSION', strategy_mean_reversion, coin_data, regimes,
            days=days, sl_pct=1.5, tp_pct=3.0, allow_longs_override=False
        )
        results.append(r)
    
    if choice in ('2', 'all'):
        print("\n" + "🟢"*35)
        print("  STRATEGY 2: BREAKOUT (BB SQUEEZE)")
        print("🟢"*35)
        r = run_simulation(
            'BREAKOUT', strategy_breakout, coin_data, regimes,
            days=days, sl_pct=1.0, tp_pct=5.0
        )
        results.append(r)
    
    if choice in ('3', 'all'):
        print("\n" + "🟡"*35)
        print("  STRATEGY 3: FUNDING RATE ARBITRAGE")
        print("🟡"*35)
        r = run_simulation(
            'FUNDING_ARB', strategy_funding_arb, coin_data, regimes,
            funding_data=funding_data, days=days, sl_pct=2.0, tp_pct=4.0,
            allow_longs_override=False
        )
        results.append(r)
    
    if choice in ('4', 'all'):
        print("\n" + "🔴"*35)
        print("  STRATEGY 4: VOLATILITY-ATR ADAPTIVE")
        print("🔴"*35)
        r = run_simulation(
            'VOLATILITY_ATR', strategy_volatility_atr, coin_data, regimes,
            days=days
        )
        results.append(r)
    
    # ---- Comparison Table ----
    if len(results) > 1:
        print("\n" + "="*70)
        print("  HEAD-TO-HEAD COMPARISON")
        print("="*70)
        print(f"\n  {'Strategy':<25} {'PnL':>10} {'Trades':>8} {'WR%':>8} {'PF':>8} {'DD%':>8} {'Neg Mo':>8}")
        print(f"  {'-'*25} {'-'*10} {'-'*8} {'-'*8} {'-'*8} {'-'*8} {'-'*8}")
        
        # v2.9.0 baseline shown only for original full-universe yearly run.
        if custom_symbols is None and days >= 300:
            print(f"  {'v2.9.0 BASELINE':<25} {'$+360.70':>10} {'705':>8} {'16.9':>8} {'2.17':>8} {'29.6':>8} {'0':>8}")
            print(f"  {'-'*25} {'-'*10} {'-'*8} {'-'*8} {'-'*8} {'-'*8} {'-'*8}")
        
        for r in results:
            pnl_str = f"${r['pnl']:+.2f}"
            print(f"  {r['strategy']:<25} {pnl_str:>10} {r['trades']:>8} {r['win_rate']:>7.1f}% {r['pf']:>7.2f} {r['dd']:>7.1f}% {r['neg_months']:>8}")
    
    print(f"\n✅ Done!")


if __name__ == '__main__':
    main()
