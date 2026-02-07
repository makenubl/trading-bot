#!/usr/bin/env python3
"""
30-Day Comprehensive Backtest & Analysis
========================================
Tests the EXACT strategy running in production with deep analytics to find
improvement opportunities WITHOUT increasing risk.

Analysis includes:
- Time of day performance
- Day of week performance
- Signal strength vs outcome correlation
- Market regime performance
- Individual coin performance
- Win streaks and drawdowns
- Optimal entry conditions
- Risk-adjusted metrics
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone
from binance.client import Client
import os
from dotenv import load_dotenv
from collections import defaultdict
import warnings
warnings.filterwarnings('ignore')

load_dotenv()

# ============================================================================
# EXACT SETTINGS FROM PRODUCTION
# ============================================================================
LEVERAGE = 5
STOP_LOSS_PCT = 1.5  # %
TAKE_PROFIT_PCT = 3.0  # %
MIN_SIGNAL_STRENGTH = 0.40
MIN_SIGNAL_STRENGTH_VOLATILE = 0.35
STARTING_CAPITAL = 40.0
POSITION_SIZE_PCT = 0.95
TRADING_FEE_PCT = 0.04
TRADE_COOLDOWN_MINUTES = 120  # 2 hours

# Coins to test - same as production
COINS = [
    'XRPUSDT', 'SOLUSDT', 'SUIUSDT', 'WIFUSDT', 'NEARUSDT', 
    'ARBUSDT', 'OPUSDT', 'SEIUSDT', 'BNBUSDT', 'ZECUSDT',
    '1000PEPEUSDT', '1000BONKUSDT', 'FETUSDT', 'HYPEUSDT', 'ENAUSDT',
    'LTCUSDT', 'SKRUSDT', 'COLLECTUSDT'
]

VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'SKR', 'COLLECT']

# Blacklist from production
BLACKLISTED = ['APTUSDT', 'AVAXUSDT', 'RENDERUSDT', 'STXUSDT', 'LINKUSDT', 'ADAUSDT']

# ============================================================================
# INDICATORS
# ============================================================================
def add_all_indicators(df):
    """Add all technical indicators"""
    df = df.copy()
    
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
# STRATEGY LOGIC (mirrors production exactly)
# ============================================================================
def detect_divergence(df, lookback=10):
    """Detect RSI divergence"""
    if len(df) < lookback + 2:
        return {'bullish': False, 'bearish': False, 'strength': 0}
    
    recent = df.tail(lookback)
    current = df.iloc[-1]
    
    min_idx = recent['close'].idxmin()
    max_idx = recent['close'].idxmax()
    
    rsi_at_min = recent.loc[min_idx, 'rsi'] if min_idx in recent.index else current['rsi']
    rsi_at_max = recent.loc[max_idx, 'rsi'] if max_idx in recent.index else current['rsi']
    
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


def generate_signal(df, symbol):
    """Generate signal exactly like MultiFactorStrategy.analyze()"""
    if len(df) < 50:
        return None, 0, 0, {}
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    long_score = 0.0
    short_score = 0.0
    reasons = []
    
    volume_ratio = latest['volume_ratio'] if not pd.isna(latest['volume_ratio']) else 1.0
    price_change_1h = 0.0
    
    # MOMENTUM DETECTION
    if len(df) >= 4:
        price_1h_ago = df.iloc[-4]['close']
        price_change_1h = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        
        if abs(price_change_1h) > 3.0:
            if price_change_1h > 0:
                long_score += 0.35
                reasons.append('strong_momentum_up')
            else:
                short_score += 0.35
                reasons.append('strong_momentum_down')
        elif abs(price_change_1h) > 1.5:
            if price_change_1h > 0:
                long_score += 0.20
                reasons.append('momentum_up')
            else:
                short_score += 0.20
                reasons.append('momentum_down')
        elif abs(price_change_1h) > 0.5:
            if price_change_1h > 0:
                long_score += 0.10
            else:
                short_score += 0.10
    
    # TREND
    trend = latest['trend']
    if trend == 1:
        long_score += 0.25
        reasons.append('ema_bullish')
    elif trend == -1:
        short_score += 0.25
        reasons.append('ema_bearish')
    
    if latest['close'] > latest['ema_fast'] > latest['ema_medium']:
        long_score += 0.05
    elif latest['close'] < latest['ema_fast'] < latest['ema_medium']:
        short_score += 0.05
    
    # RSI
    rsi = latest['rsi']
    if rsi < 30:
        long_score += 0.15
        reasons.append('rsi_oversold')
    elif rsi > 70:
        short_score += 0.15
        reasons.append('rsi_overbought')
    elif 40 <= rsi <= 60:
        if trend == 1:
            long_score += 0.05
        elif trend == -1:
            short_score += 0.05
    
    # RSI divergence check
    if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']:
        short_score += 0.05
        reasons.append('bearish_divergence_simple')
    elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']:
        long_score += 0.05
        reasons.append('bullish_divergence_simple')
    
    # MACD
    macd_hist = latest['macd_hist']
    prev_macd_hist = prev['macd_hist']
    if macd_hist > 0 and macd_hist > prev_macd_hist:
        long_score += 0.10
        reasons.append('macd_up')
    elif macd_hist < 0 and macd_hist < prev_macd_hist:
        short_score += 0.10
        reasons.append('macd_down')
    
    if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
        long_score += 0.10
        reasons.append('macd_cross_up')
    elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
        short_score += 0.10
        reasons.append('macd_cross_down')
    
    # BOLLINGER BANDS
    bb_position = latest['bb_position']
    if not pd.isna(bb_position):
        if bb_position < 0.1:
            long_score += 0.15
            reasons.append('lower_bb')
        elif bb_position > 0.9:
            short_score += 0.15
            reasons.append('upper_bb')
    
    # BB squeeze
    bb_width = latest['bb_width'] if not pd.isna(latest['bb_width']) else 0.02
    avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1] if len(df) > 20 else bb_width
    if bb_width < avg_bb_width * 0.7:
        if trend == 1:
            long_score += 0.05
        elif trend == -1:
            short_score += 0.05
        reasons.append('bb_squeeze')
    
    # VOLUME
    if volume_ratio >= 1.2:
        if long_score > short_score:
            long_score += 0.10
        elif short_score > long_score:
            short_score += 0.10
        reasons.append('high_volume')
    
    # OBV
    if latest['obv'] > latest['obv_ema']:
        long_score += 0.03
    else:
        short_score += 0.03
    
    # STOCHASTIC
    stoch_k = latest['stoch_k']
    stoch_d = latest['stoch_d']
    if not pd.isna(stoch_k) and not pd.isna(stoch_d):
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
            reasons.append('stoch_oversold')
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
            reasons.append('stoch_overbought')
    
    # DIVERGENCE
    divergence = detect_divergence(df)
    if divergence['bullish']:
        long_score += 0.25 * divergence['strength']
        reasons.append('bullish_divergence')
    if divergence['bearish']:
        short_score += 0.25 * divergence['strength']
        reasons.append('bearish_divergence')
    
    # ADX REGIME
    adx = latest['adx'] if not pd.isna(latest['adx']) else 25
    
    if adx < 20 and bb_width < avg_bb_width * 0.8:
        long_score *= 0.5
        short_score *= 0.5
    elif adx < 20:
        long_score *= 0.7
        short_score *= 0.7
    elif adx > 40:
        long_score *= 1.15
        short_score *= 1.15
    
    # BEAR MARKET PROTECTION
    is_bear_market = False
    if latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow']:
        if latest['close'] < latest['ema_slow']:
            is_bear_market = True
            long_score *= 0.3
            short_score *= 1.1
    
    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)
    
    # Build metadata
    metadata = {
        'rsi': rsi,
        'adx': adx,
        'trend': trend,
        'bb_position': bb_position,
        'volume_ratio': volume_ratio,
        'price_change_1h': price_change_1h,
        'is_bear_market': is_bear_market,
        'stoch_k': stoch_k,
        'reasons': reasons
    }
    
    # Determine signal
    is_volatile = any(v in symbol for v in VOLATILE_COINS)
    min_strength = MIN_SIGNAL_STRENGTH_VOLATILE if is_volatile else MIN_SIGNAL_STRENGTH
    
    if long_score > short_score and long_score >= min_strength:
        return 'LONG', long_score, latest['close'], metadata
    elif short_score > long_score and short_score >= min_strength:
        return 'SHORT', short_score, latest['close'], metadata
    
    return None, max(long_score, short_score), latest['close'], metadata


def validate_htf(signal_type, df_htf):
    """Validate signal against higher timeframe"""
    if df_htf is None or len(df_htf) < 50:
        return True, None
    
    htf_latest = df_htf.iloc[-1]
    htf_prev = df_htf.iloc[-2]
    higher_trend = htf_latest['trend']
    htf_rsi = htf_latest['rsi']
    htf_rsi_prev = htf_prev['rsi']
    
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
# DATA FETCHING
# ============================================================================
def fetch_data(client, symbol, interval, days):
    """Fetch historical klines with pagination"""
    all_klines = []
    
    if interval == '15m':
        candles_per_day = 96
    elif interval == '1h':
        candles_per_day = 24
    else:
        candles_per_day = 96
    
    total_candles_needed = days * candles_per_day + 100  # Extra for indicators
    
    end_time = datetime.now(timezone.utc)
    
    while len(all_klines) < total_candles_needed:
        end_ms = int(end_time.timestamp() * 1000)
        
        klines = client.futures_klines(
            symbol=symbol,
            interval=interval,
            endTime=end_ms,
            limit=1000
        )
        
        if not klines:
            break
        
        all_klines = klines + all_klines
        end_time = datetime.fromtimestamp(klines[0][0] / 1000, tz=timezone.utc) - timedelta(minutes=1)
        
        if len(klines) < 1000:
            break
    
    if not all_klines:
        return None
    
    df = pd.DataFrame(all_klines, columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume',
        'close_time', 'quote_volume', 'trades', 'taker_buy_base',
        'taker_buy_quote', 'ignore'
    ])
    
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df.set_index('timestamp', inplace=True)
    
    for col in ['open', 'high', 'low', 'close', 'volume']:
        df[col] = df[col].astype(float)
    
    df = df[~df.index.duplicated(keep='first')]
    df = df.sort_index()
    
    return df


# ============================================================================
# BACKTEST ENGINE
# ============================================================================
def run_backtest(client, days=30):
    """Run comprehensive backtest"""
    print("=" * 80)
    print(f"30-DAY COMPREHENSIVE BACKTEST & ANALYSIS")
    print(f"Period: Last {days} days")
    print(f"Settings: {LEVERAGE}x leverage, {STOP_LOSS_PCT}% SL, {TAKE_PROFIT_PCT}% TP")
    print("=" * 80)
    
    # Storage for all trades
    all_trades = []
    
    # Fetch and process each coin
    for symbol in COINS:
        if symbol in BLACKLISTED:
            continue
            
        print(f"\nProcessing {symbol}...")
        
        try:
            # Fetch data
            df_15m = fetch_data(client, symbol, '15m', days + 5)
            df_1h = fetch_data(client, symbol, '1h', days + 5)
            
            if df_15m is None or len(df_15m) < 200:
                print(f"  Skipping {symbol} - insufficient data")
                continue
            
            # Add indicators
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None and len(df_1h) > 50:
                df_1h = add_all_indicators(df_1h)
            
            # Get start time for backtest (timezone-naive to match df index)
            start_time = datetime.utcnow() - timedelta(days=days)
            
            # Track cooldowns
            last_trade_time = {}
            
            # Iterate through candles
            for i in range(100, len(df_15m)):
                current_time = df_15m.index[i]
                
                # Convert to Python datetime for comparison (timezone-naive)
                if hasattr(current_time, 'to_pydatetime'):
                    current_time_py = current_time.to_pydatetime().replace(tzinfo=None)
                else:
                    current_time_py = current_time.replace(tzinfo=None) if hasattr(current_time, 'replace') else current_time
                
                if current_time_py < start_time:
                    continue
                
                # Check cooldown
                if symbol in last_trade_time:
                    time_since_last = (current_time_py - last_trade_time[symbol]).total_seconds() / 60
                    if time_since_last < TRADE_COOLDOWN_MINUTES:
                        continue
                
                # Get data up to current candle
                df_slice = df_15m.iloc[:i+1].copy()
                
                # Get HTF data - use iloc index position instead of timestamp comparison
                df_htf_slice = None
                if df_1h is not None:
                    # Find the latest 1h candle that's before or at current_time
                    htf_mask = df_1h.index <= df_15m.index[i]
                    df_htf_slice = df_1h[htf_mask].copy()
                
                # Generate signal
                signal, strength, price, metadata = generate_signal(df_slice, symbol)
                
                if signal is None:
                    continue
                
                # Validate with HTF
                htf_valid, htf_reason = validate_htf(signal, df_htf_slice)
                if not htf_valid:
                    continue
                
                # Calculate SL/TP
                if signal == 'LONG':
                    sl_price = price * (1 - STOP_LOSS_PCT / 100)
                    tp_price = price * (1 + TAKE_PROFIT_PCT / 100)
                else:
                    sl_price = price * (1 + STOP_LOSS_PCT / 100)
                    tp_price = price * (1 - TAKE_PROFIT_PCT / 100)
                
                # Simulate trade outcome
                outcome = None
                exit_price = None
                exit_time = None
                bars_held = 0
                max_favorable = 0
                max_adverse = 0
                
                for j in range(i + 1, min(i + 200, len(df_15m))):
                    future_candle = df_15m.iloc[j]
                    bars_held += 1
                    
                    if signal == 'LONG':
                        # Track max favorable/adverse excursion
                        favorable = (future_candle['high'] - price) / price * 100
                        adverse = (price - future_candle['low']) / price * 100
                        max_favorable = max(max_favorable, favorable)
                        max_adverse = max(max_adverse, adverse)
                        
                        # Check SL
                        if future_candle['low'] <= sl_price:
                            outcome = 'LOSS'
                            exit_price = sl_price
                            exit_time = df_15m.index[j]
                            break
                        # Check TP
                        if future_candle['high'] >= tp_price:
                            outcome = 'WIN'
                            exit_price = tp_price
                            exit_time = df_15m.index[j]
                            break
                    else:  # SHORT
                        favorable = (price - future_candle['low']) / price * 100
                        adverse = (future_candle['high'] - price) / price * 100
                        max_favorable = max(max_favorable, favorable)
                        max_adverse = max(max_adverse, adverse)
                        
                        # Check SL
                        if future_candle['high'] >= sl_price:
                            outcome = 'LOSS'
                            exit_price = sl_price
                            exit_time = df_15m.index[j]
                            break
                        # Check TP
                        if future_candle['low'] <= tp_price:
                            outcome = 'WIN'
                            exit_price = tp_price
                            exit_time = df_15m.index[j]
                            break
                
                if outcome is None:
                    continue  # Trade didn't complete
                
                # Calculate PnL
                if signal == 'LONG':
                    pnl_pct = (exit_price - price) / price * 100
                else:
                    pnl_pct = (price - exit_price) / price * 100
                
                # Apply leverage and fees
                pnl_pct_leveraged = pnl_pct * LEVERAGE
                fees = 2 * TRADING_FEE_PCT  # Entry + exit
                pnl_pct_net = pnl_pct_leveraged - fees
                
                # Record trade
                trade = {
                    'symbol': symbol,
                    'signal': signal,
                    'strength': strength,
                    'entry_time': current_time_py,
                    'entry_price': price,
                    'exit_time': exit_time.to_pydatetime() if hasattr(exit_time, 'to_pydatetime') else exit_time,
                    'exit_price': exit_price,
                    'outcome': outcome,
                    'pnl_pct': pnl_pct_net,
                    'bars_held': bars_held,
                    'max_favorable': max_favorable,
                    'max_adverse': max_adverse,
                    'hour': current_time_py.hour,
                    'day_of_week': current_time_py.weekday(),
                    'rsi': metadata.get('rsi', 50),
                    'adx': metadata.get('adx', 25),
                    'trend': metadata.get('trend', 0),
                    'volume_ratio': metadata.get('volume_ratio', 1.0),
                    'price_change_1h': metadata.get('price_change_1h', 0),
                    'is_bear_market': metadata.get('is_bear_market', False),
                    'reasons': ','.join(metadata.get('reasons', []))
                }
                all_trades.append(trade)
                
                # Update cooldown
                last_trade_time[symbol] = current_time_py
                
        except Exception as e:
            print(f"  Error processing {symbol}: {e}")
            continue
    
    return all_trades


def analyze_results(trades):
    """Comprehensive analysis of backtest results"""
    if not trades:
        print("\nNo trades to analyze!")
        return
    
    df = pd.DataFrame(trades)
    
    print("\n" + "=" * 80)
    print("COMPREHENSIVE ANALYSIS RESULTS")
    print("=" * 80)
    
    # ========================================================================
    # OVERALL PERFORMANCE
    # ========================================================================
    total_trades = len(df)
    wins = len(df[df['outcome'] == 'WIN'])
    losses = len(df[df['outcome'] == 'LOSS'])
    win_rate = wins / total_trades * 100 if total_trades > 0 else 0
    
    total_pnl = df['pnl_pct'].sum()
    avg_win = df[df['outcome'] == 'WIN']['pnl_pct'].mean() if wins > 0 else 0
    avg_loss = df[df['outcome'] == 'LOSS']['pnl_pct'].mean() if losses > 0 else 0
    
    # Calculate profit factor
    gross_profit = df[df['pnl_pct'] > 0]['pnl_pct'].sum()
    gross_loss = abs(df[df['pnl_pct'] < 0]['pnl_pct'].sum())
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    # Calculate Sharpe-like ratio
    if len(df) > 1:
        sharpe = df['pnl_pct'].mean() / df['pnl_pct'].std() if df['pnl_pct'].std() > 0 else 0
    else:
        sharpe = 0
    
    print(f"\n📊 OVERALL PERFORMANCE:")
    print(f"   Total Trades: {total_trades}")
    print(f"   Wins: {wins} | Losses: {losses}")
    print(f"   Win Rate: {win_rate:.1f}%")
    print(f"   Total PnL: {total_pnl:+.2f}%")
    print(f"   Avg Win: {avg_win:+.2f}% | Avg Loss: {avg_loss:.2f}%")
    print(f"   Profit Factor: {profit_factor:.2f}")
    print(f"   Sharpe Ratio: {sharpe:.2f}")
    
    # ========================================================================
    # LONG vs SHORT ANALYSIS
    # ========================================================================
    print(f"\n📈 LONG vs SHORT PERFORMANCE:")
    for direction in ['LONG', 'SHORT']:
        dir_df = df[df['signal'] == direction]
        if len(dir_df) > 0:
            dir_wins = len(dir_df[dir_df['outcome'] == 'WIN'])
            dir_wr = dir_wins / len(dir_df) * 100
            dir_pnl = dir_df['pnl_pct'].sum()
            print(f"   {direction}: {len(dir_df)} trades | WR: {dir_wr:.1f}% | PnL: {dir_pnl:+.2f}%")
    
    # ========================================================================
    # TIME OF DAY ANALYSIS
    # ========================================================================
    print(f"\n🕐 TIME OF DAY PERFORMANCE (UTC):")
    print(f"   {'Hour':<6} {'Trades':>7} {'WR':>8} {'PnL':>10} {'Recommendation'}")
    print(f"   {'-'*50}")
    
    hourly_stats = []
    for hour in range(24):
        hour_df = df[df['hour'] == hour]
        if len(hour_df) >= 3:  # Minimum 3 trades for significance
            hour_wins = len(hour_df[hour_df['outcome'] == 'WIN'])
            hour_wr = hour_wins / len(hour_df) * 100
            hour_pnl = hour_df['pnl_pct'].sum()
            hourly_stats.append({
                'hour': hour,
                'trades': len(hour_df),
                'wr': hour_wr,
                'pnl': hour_pnl
            })
    
    # Sort by PnL
    hourly_stats.sort(key=lambda x: x['pnl'], reverse=True)
    
    for stat in hourly_stats[:5]:  # Top 5
        rec = "✅ BEST" if stat['pnl'] > 0 else "⚠️"
        print(f"   {stat['hour']:02d}:00  {stat['trades']:>7} {stat['wr']:>7.1f}% {stat['pnl']:>+9.2f}% {rec}")
    
    print(f"   {'...'}")
    for stat in hourly_stats[-3:]:  # Worst 3
        rec = "❌ AVOID" if stat['pnl'] < -5 else "⚠️ WEAK"
        print(f"   {stat['hour']:02d}:00  {stat['trades']:>7} {stat['wr']:>7.1f}% {stat['pnl']:>+9.2f}% {rec}")
    
    # ========================================================================
    # DAY OF WEEK ANALYSIS
    # ========================================================================
    print(f"\n📅 DAY OF WEEK PERFORMANCE:")
    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
    
    for dow in range(7):
        dow_df = df[df['day_of_week'] == dow]
        if len(dow_df) > 0:
            dow_wins = len(dow_df[dow_df['outcome'] == 'WIN'])
            dow_wr = dow_wins / len(dow_df) * 100
            dow_pnl = dow_df['pnl_pct'].sum()
            status = "✅" if dow_pnl > 0 else "❌"
            print(f"   {days[dow]:<10}: {len(dow_df):>4} trades | WR: {dow_wr:>5.1f}% | PnL: {dow_pnl:>+7.2f}% {status}")
    
    # ========================================================================
    # SIGNAL STRENGTH ANALYSIS
    # ========================================================================
    print(f"\n💪 SIGNAL STRENGTH vs OUTCOME:")
    strength_bins = [(0.3, 0.4), (0.4, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 1.0)]
    
    for low, high in strength_bins:
        bin_df = df[(df['strength'] >= low) & (df['strength'] < high)]
        if len(bin_df) >= 3:
            bin_wins = len(bin_df[bin_df['outcome'] == 'WIN'])
            bin_wr = bin_wins / len(bin_df) * 100
            bin_pnl = bin_df['pnl_pct'].sum()
            print(f"   Strength {low:.1f}-{high:.1f}: {len(bin_df):>4} trades | WR: {bin_wr:>5.1f}% | PnL: {bin_pnl:>+7.2f}%")
    
    # ========================================================================
    # RSI AT ENTRY ANALYSIS
    # ========================================================================
    print(f"\n📉 RSI AT ENTRY vs OUTCOME:")
    rsi_bins = [(0, 30), (30, 40), (40, 50), (50, 60), (60, 70), (70, 100)]
    
    for low, high in rsi_bins:
        bin_df = df[(df['rsi'] >= low) & (df['rsi'] < high)]
        if len(bin_df) >= 3:
            bin_wins = len(bin_df[bin_df['outcome'] == 'WIN'])
            bin_wr = bin_wins / len(bin_df) * 100
            bin_pnl = bin_df['pnl_pct'].sum()
            label = "OS" if high <= 30 else ("OB" if low >= 70 else "  ")
            print(f"   RSI {low:>2}-{high:<3} {label}: {len(bin_df):>4} trades | WR: {bin_wr:>5.1f}% | PnL: {bin_pnl:>+7.2f}%")
    
    # ========================================================================
    # ADX (TREND STRENGTH) ANALYSIS
    # ========================================================================
    print(f"\n📊 ADX (TREND STRENGTH) vs OUTCOME:")
    adx_bins = [(0, 15), (15, 20), (20, 25), (25, 30), (30, 40), (40, 100)]
    adx_labels = ['Very Weak', 'Weak', 'Moderate', 'Strong', 'Very Strong', 'Extreme']
    
    for i, (low, high) in enumerate(adx_bins):
        bin_df = df[(df['adx'] >= low) & (df['adx'] < high)]
        if len(bin_df) >= 3:
            bin_wins = len(bin_df[bin_df['outcome'] == 'WIN'])
            bin_wr = bin_wins / len(bin_df) * 100
            bin_pnl = bin_df['pnl_pct'].sum()
            print(f"   ADX {low:>2}-{high:<3} ({adx_labels[i]:<11}): {len(bin_df):>4} trades | WR: {bin_wr:>5.1f}% | PnL: {bin_pnl:>+7.2f}%")
    
    # ========================================================================
    # VOLUME RATIO ANALYSIS
    # ========================================================================
    print(f"\n📊 VOLUME RATIO vs OUTCOME:")
    vol_bins = [(0, 0.8), (0.8, 1.0), (1.0, 1.2), (1.2, 1.5), (1.5, 2.0), (2.0, 100)]
    vol_labels = ['Very Low', 'Low', 'Normal', 'High', 'Very High', 'Extreme']
    
    for i, (low, high) in enumerate(vol_bins):
        bin_df = df[(df['volume_ratio'] >= low) & (df['volume_ratio'] < high)]
        if len(bin_df) >= 3:
            bin_wins = len(bin_df[bin_df['outcome'] == 'WIN'])
            bin_wr = bin_wins / len(bin_df) * 100
            bin_pnl = bin_df['pnl_pct'].sum()
            print(f"   Vol {low:.1f}-{high:.1f} ({vol_labels[i]:<10}): {len(bin_df):>4} trades | WR: {bin_wr:>5.1f}% | PnL: {bin_pnl:>+7.2f}%")
    
    # ========================================================================
    # MOMENTUM AT ENTRY ANALYSIS  
    # ========================================================================
    print(f"\n🚀 1H PRICE CHANGE AT ENTRY vs OUTCOME:")
    mom_bins = [(-100, -3), (-3, -1.5), (-1.5, -0.5), (-0.5, 0.5), (0.5, 1.5), (1.5, 3), (3, 100)]
    mom_labels = ['Strong Down', 'Down', 'Slight Down', 'Flat', 'Slight Up', 'Up', 'Strong Up']
    
    for i, (low, high) in enumerate(mom_bins):
        bin_df = df[(df['price_change_1h'] >= low) & (df['price_change_1h'] < high)]
        if len(bin_df) >= 3:
            bin_wins = len(bin_df[bin_df['outcome'] == 'WIN'])
            bin_wr = bin_wins / len(bin_df) * 100
            bin_pnl = bin_df['pnl_pct'].sum()
            print(f"   {mom_labels[i]:<12}: {len(bin_df):>4} trades | WR: {bin_wr:>5.1f}% | PnL: {bin_pnl:>+7.2f}%")
    
    # ========================================================================
    # BEAR MARKET FILTER ANALYSIS
    # ========================================================================
    print(f"\n🐻 BEAR MARKET FILTER PERFORMANCE:")
    bear_df = df[df['is_bear_market'] == True]
    bull_df = df[df['is_bear_market'] == False]
    
    if len(bear_df) > 0:
        bear_wins = len(bear_df[bear_df['outcome'] == 'WIN'])
        bear_wr = bear_wins / len(bear_df) * 100
        print(f"   Bear Market Trades: {len(bear_df)} | WR: {bear_wr:.1f}% | PnL: {bear_df['pnl_pct'].sum():+.2f}%")
    
    if len(bull_df) > 0:
        bull_wins = len(bull_df[bull_df['outcome'] == 'WIN'])
        bull_wr = bull_wins / len(bull_df) * 100
        print(f"   Normal Market Trades: {len(bull_df)} | WR: {bull_wr:.1f}% | PnL: {bull_df['pnl_pct'].sum():+.2f}%")
    
    # ========================================================================
    # COIN PERFORMANCE
    # ========================================================================
    print(f"\n🪙 PERFORMANCE BY COIN:")
    print(f"   {'Symbol':<15} {'Trades':>7} {'WR':>8} {'PnL':>10} {'Avg PnL':>10}")
    print(f"   {'-'*55}")
    
    coin_stats = []
    for symbol in df['symbol'].unique():
        sym_df = df[df['symbol'] == symbol]
        sym_wins = len(sym_df[sym_df['outcome'] == 'WIN'])
        sym_wr = sym_wins / len(sym_df) * 100
        sym_pnl = sym_df['pnl_pct'].sum()
        sym_avg = sym_df['pnl_pct'].mean()
        coin_stats.append({
            'symbol': symbol,
            'trades': len(sym_df),
            'wr': sym_wr,
            'pnl': sym_pnl,
            'avg': sym_avg
        })
    
    # Sort by PnL
    coin_stats.sort(key=lambda x: x['pnl'], reverse=True)
    
    for stat in coin_stats[:5]:  # Top 5
        print(f"   {stat['symbol']:<15} {stat['trades']:>7} {stat['wr']:>7.1f}% {stat['pnl']:>+9.2f}% {stat['avg']:>+9.2f}% ✅")
    
    if len(coin_stats) > 10:
        print(f"   {'...'}")
    
    for stat in coin_stats[-3:]:  # Worst 3
        print(f"   {stat['symbol']:<15} {stat['trades']:>7} {stat['wr']:>7.1f}% {stat['pnl']:>+9.2f}% {stat['avg']:>+9.2f}% ❌")
    
    # ========================================================================
    # TRADE DURATION ANALYSIS
    # ========================================================================
    print(f"\n⏱️ TRADE DURATION ANALYSIS:")
    dur_bins = [(0, 4), (4, 8), (8, 16), (16, 32), (32, 64), (64, 200)]
    dur_labels = ['<1h', '1-2h', '2-4h', '4-8h', '8-16h', '>16h']
    
    for i, (low, high) in enumerate(dur_bins):
        bin_df = df[(df['bars_held'] >= low) & (df['bars_held'] < high)]
        if len(bin_df) >= 3:
            bin_wins = len(bin_df[bin_df['outcome'] == 'WIN'])
            bin_wr = bin_wins / len(bin_df) * 100
            bin_pnl = bin_df['pnl_pct'].sum()
            print(f"   {dur_labels[i]:<8}: {len(bin_df):>4} trades | WR: {bin_wr:>5.1f}% | PnL: {bin_pnl:>+7.2f}%")
    
    # ========================================================================
    # MAX FAVORABLE/ADVERSE EXCURSION ANALYSIS
    # ========================================================================
    print(f"\n📈 MAX EXCURSION ANALYSIS:")
    print(f"   Avg Max Favorable Excursion (winners): {df[df['outcome']=='WIN']['max_favorable'].mean():.2f}%")
    print(f"   Avg Max Adverse Excursion (winners): {df[df['outcome']=='WIN']['max_adverse'].mean():.2f}%")
    print(f"   Avg Max Favorable Excursion (losers): {df[df['outcome']=='LOSS']['max_favorable'].mean():.2f}%")
    print(f"   Avg Max Adverse Excursion (losers): {df[df['outcome']=='LOSS']['max_adverse'].mean():.2f}%")
    
    # Check if wider SL would help
    losses_with_reversal = df[(df['outcome'] == 'LOSS') & (df['max_favorable'] > TAKE_PROFIT_PCT)]
    if len(losses_with_reversal) > 0:
        print(f"\n   ⚠️ {len(losses_with_reversal)} losing trades hit TP AFTER hitting SL!")
        print(f"      These trades would have won with a wider SL")
        potential_saved = len(losses_with_reversal) * (TAKE_PROFIT_PCT * LEVERAGE - TRADING_FEE_PCT * 2)
        print(f"      Potential PnL improvement: +{potential_saved:.1f}%")
    
    # ========================================================================
    # SIGNAL REASON ANALYSIS
    # ========================================================================
    print(f"\n🔍 SIGNAL REASON PERFORMANCE:")
    reason_stats = defaultdict(lambda: {'wins': 0, 'losses': 0, 'pnl': 0})
    
    for _, trade in df.iterrows():
        reasons = trade['reasons'].split(',') if trade['reasons'] else []
        for reason in reasons:
            if reason:
                if trade['outcome'] == 'WIN':
                    reason_stats[reason]['wins'] += 1
                else:
                    reason_stats[reason]['losses'] += 1
                reason_stats[reason]['pnl'] += trade['pnl_pct']
    
    # Sort by PnL
    sorted_reasons = sorted(reason_stats.items(), key=lambda x: x[1]['pnl'], reverse=True)
    
    print(f"   {'Reason':<25} {'Trades':>7} {'WR':>8} {'PnL':>10}")
    print(f"   {'-'*55}")
    
    for reason, stats in sorted_reasons[:8]:  # Top 8
        total = stats['wins'] + stats['losses']
        wr = stats['wins'] / total * 100 if total > 0 else 0
        print(f"   {reason:<25} {total:>7} {wr:>7.1f}% {stats['pnl']:>+9.2f}%")
    
    if len(sorted_reasons) > 12:
        print(f"   {'...'}")
    
    for reason, stats in sorted_reasons[-4:]:  # Worst 4
        total = stats['wins'] + stats['losses']
        wr = stats['wins'] / total * 100 if total > 0 else 0
        print(f"   {reason:<25} {total:>7} {wr:>7.1f}% {stats['pnl']:>+9.2f}%")
    
    # ========================================================================
    # STREAK ANALYSIS
    # ========================================================================
    print(f"\n📊 STREAK ANALYSIS:")
    df_sorted = df.sort_values('entry_time')
    
    current_streak = 0
    max_win_streak = 0
    max_loss_streak = 0
    current_type = None
    
    for outcome in df_sorted['outcome']:
        if outcome == current_type:
            current_streak += 1
        else:
            current_streak = 1
            current_type = outcome
        
        if outcome == 'WIN':
            max_win_streak = max(max_win_streak, current_streak)
        else:
            max_loss_streak = max(max_loss_streak, current_streak)
    
    print(f"   Max Win Streak: {max_win_streak}")
    print(f"   Max Loss Streak: {max_loss_streak}")
    
    # Calculate max drawdown
    cumulative_pnl = df_sorted['pnl_pct'].cumsum()
    running_max = cumulative_pnl.cummax()
    drawdown = cumulative_pnl - running_max
    max_drawdown = drawdown.min()
    
    print(f"   Max Drawdown: {max_drawdown:.2f}%")
    
    # ========================================================================
    # RECOMMENDATIONS
    # ========================================================================
    print("\n" + "=" * 80)
    print("💡 RECOMMENDATIONS TO IMPROVE PROFITABILITY (WITHOUT INCREASING RISK)")
    print("=" * 80)
    
    recommendations = []
    
    # Time-based recommendations
    if hourly_stats:
        best_hours = [s for s in hourly_stats if s['pnl'] > 2]
        worst_hours = [s for s in hourly_stats if s['pnl'] < -2]
        
        if worst_hours:
            hours_str = ', '.join([f"{s['hour']:02d}:00" for s in worst_hours[:3]])
            recommendations.append(f"⏰ AVOID trading during: {hours_str} (negative PnL)")
        
        if best_hours:
            hours_str = ', '.join([f"{s['hour']:02d}:00" for s in best_hours[:3]])
            recommendations.append(f"✅ BEST hours to trade: {hours_str}")
    
    # Signal strength recommendation
    low_strength = df[df['strength'] < 0.5]
    high_strength = df[df['strength'] >= 0.5]
    if len(low_strength) > 10 and len(high_strength) > 10:
        low_wr = len(low_strength[low_strength['outcome'] == 'WIN']) / len(low_strength) * 100
        high_wr = len(high_strength[high_strength['outcome'] == 'WIN']) / len(high_strength) * 100
        if high_wr > low_wr + 10:
            recommendations.append(f"💪 INCREASE min signal strength to 0.50 (WR: {low_wr:.0f}% → {high_wr:.0f}%)")
    
    # Coin recommendations
    for stat in coin_stats[-3:]:
        if stat['pnl'] < -5 and stat['trades'] >= 5:
            recommendations.append(f"🚫 BLACKLIST {stat['symbol']} (PnL: {stat['pnl']:+.1f}%, WR: {stat['wr']:.0f}%)")
    
    # ADX recommendation
    low_adx_df = df[df['adx'] < 20]
    high_adx_df = df[df['adx'] >= 20]
    if len(low_adx_df) > 10:
        low_adx_pnl = low_adx_df['pnl_pct'].sum()
        high_adx_pnl = high_adx_df['pnl_pct'].sum()
        if low_adx_pnl < -5:
            recommendations.append(f"📊 SKIP trades when ADX < 20 (current: {low_adx_pnl:+.1f}% PnL)")
    
    # Volume recommendation
    low_vol_df = df[df['volume_ratio'] < 0.8]
    if len(low_vol_df) > 10:
        low_vol_pnl = low_vol_df['pnl_pct'].sum()
        if low_vol_pnl < -5:
            recommendations.append(f"📉 SKIP trades when volume_ratio < 0.8 (current: {low_vol_pnl:+.1f}% PnL)")
    
    # Long vs Short imbalance
    long_df = df[df['signal'] == 'LONG']
    short_df = df[df['signal'] == 'SHORT']
    if len(long_df) > 10 and len(short_df) > 10:
        long_pnl = long_df['pnl_pct'].sum()
        short_pnl = short_df['pnl_pct'].sum()
        if long_pnl < -10 and short_pnl > 0:
            recommendations.append(f"🐻 Consider SHORTS ONLY mode (Long PnL: {long_pnl:+.1f}%, Short PnL: {short_pnl:+.1f}%)")
        elif short_pnl < -10 and long_pnl > 0:
            recommendations.append(f"🐂 Consider LONGS ONLY mode (Long PnL: {long_pnl:+.1f}%, Short PnL: {short_pnl:+.1f}%)")
    
    # Print recommendations
    if recommendations:
        for i, rec in enumerate(recommendations, 1):
            print(f"   {i}. {rec}")
    else:
        print("   No critical improvements identified - strategy is performing well!")
    
    # ========================================================================
    # ESTIMATED IMPROVEMENT
    # ========================================================================
    print("\n" + "=" * 80)
    print("📈 ESTIMATED IMPROVEMENT IF RECOMMENDATIONS APPLIED")
    print("=" * 80)
    
    # Simulate filtering out worst performers
    filtered_df = df.copy()
    
    # Remove worst coins
    worst_coins = [s['symbol'] for s in coin_stats[-3:] if s['pnl'] < -5]
    if worst_coins:
        filtered_df = filtered_df[~filtered_df['symbol'].isin(worst_coins)]
    
    # Remove worst hours
    if worst_hours:
        worst_hour_vals = [s['hour'] for s in worst_hours if s['pnl'] < -3]
        filtered_df = filtered_df[~filtered_df['hour'].isin(worst_hour_vals)]
    
    if len(filtered_df) > 0:
        new_total = len(filtered_df)
        new_wins = len(filtered_df[filtered_df['outcome'] == 'WIN'])
        new_wr = new_wins / new_total * 100
        new_pnl = filtered_df['pnl_pct'].sum()
        
        print(f"   Current: {total_trades} trades | WR: {win_rate:.1f}% | PnL: {total_pnl:+.2f}%")
        print(f"   After filtering: {new_total} trades | WR: {new_wr:.1f}% | PnL: {new_pnl:+.2f}%")
        print(f"   Improvement: WR {new_wr - win_rate:+.1f}% | PnL {new_pnl - total_pnl:+.2f}%")
    
    print("\n" + "=" * 80)
    
    # Save detailed results to CSV
    csv_path = '/Users/ubl/trading-bot/backtest_30day_results.csv'
    df.to_csv(csv_path, index=False)
    print(f"📁 Detailed results saved to: {csv_path}")
    
    return df


# ============================================================================
# MAIN
# ============================================================================
if __name__ == "__main__":
    import sys
    
    api_key = os.getenv('BINANCE_API_KEY')
    api_secret = os.getenv('BINANCE_API_SECRET')
    
    if not api_key or not api_secret:
        print("ERROR: Missing API keys!")
        exit(1)
    
    client = Client(api_key, api_secret)
    
    # Allow custom days from command line
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    
    print(f"Starting {days}-day comprehensive backtest...")
    print(f"Testing {len([c for c in COINS if c not in BLACKLISTED])} coins")
    
    trades = run_backtest(client, days=days)
    
    if trades:
        analyze_results(trades)
    else:
        print("No trades generated during backtest period!")
