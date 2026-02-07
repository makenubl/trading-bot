#!/usr/bin/env python3
"""
6-Month Backtest - Tests the EXACT strategy running in production
Mirrors: MultiFactorStrategy v2.1.0 with HTF validation
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from binance.client import Client
import os
from dotenv import load_dotenv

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
POSITION_SIZE_PCT = 0.95  # Use 95% of capital per trade
TRADING_FEE_PCT = 0.04  # 0.04% taker fee
TRADE_COOLDOWN_MINUTES = 120  # 2 hours between trades on same symbol (matches production)

# Coins to test (same as production dynamic scanner picks)
COINS = ['XRPUSDT', 'SOLUSDT', 'SUIUSDT', 'AVAXUSDT', 'APTUSDT', 
         'WIFUSDT', 'NEARUSDT', 'ARBUSDT', 'OPUSDT', 'SEIUSDT']

VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK']

# ============================================================================
# INDICATORS (same as indicators/technical.py)
# ============================================================================
def add_all_indicators(df):
    """Add all technical indicators - mirrors TechnicalIndicators.add_all_indicators"""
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
# STRATEGY LOGIC (mirrors strategies/strategy.py MultiFactorStrategy)
# ============================================================================
def generate_signal(df, symbol):
    """Generate signal exactly like MultiFactorStrategy.analyze()"""
    if len(df) < 50:
        return None, 0, 0
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    long_score = 0.0
    short_score = 0.0
    
    volume_ratio = latest['volume_ratio'] if not pd.isna(latest['volume_ratio']) else 1.0
    
    # MOMENTUM DETECTION
    if len(df) >= 4:
        price_1h_ago = df.iloc[-4]['close']
        price_change_1h = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        
        if abs(price_change_1h) > 3.0:
            if price_change_1h > 0:
                long_score += 0.35
            else:
                short_score += 0.35
        elif abs(price_change_1h) > 1.5:
            if price_change_1h > 0:
                long_score += 0.20
            else:
                short_score += 0.20
        elif abs(price_change_1h) > 0.5:
            if price_change_1h > 0:
                long_score += 0.10
            else:
                short_score += 0.10
    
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
    if rsi < 30:
        long_score += 0.15
    elif rsi > 70:
        short_score += 0.15
    elif 40 <= rsi <= 60:
        if trend == 1:
            long_score += 0.05
        elif trend == -1:
            short_score += 0.05
    
    # MACD
    macd_hist = latest['macd_hist']
    prev_macd_hist = prev['macd_hist']
    if macd_hist > 0 and macd_hist > prev_macd_hist:
        long_score += 0.10
    elif macd_hist < 0 and macd_hist < prev_macd_hist:
        short_score += 0.10
    
    if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
        long_score += 0.10
    elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
        short_score += 0.10
    
    # BOLLINGER BANDS
    bb_position = latest['bb_position']
    if not pd.isna(bb_position):
        if bb_position < 0.1:
            long_score += 0.15
        elif bb_position > 0.9:
            short_score += 0.15
    
    # VOLUME
    if volume_ratio >= 1.2:
        if long_score > short_score:
            long_score += 0.10
        elif short_score > long_score:
            short_score += 0.10
    
    # STOCHASTIC
    stoch_k = latest['stoch_k']
    stoch_d = latest['stoch_d']
    if not pd.isna(stoch_k) and not pd.isna(stoch_d):
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
    
    # ADX REGIME
    adx = latest['adx'] if not pd.isna(latest['adx']) else 25
    bb_width = latest['bb_width'] if not pd.isna(latest['bb_width']) else 0.02
    avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1] if len(df) > 20 else bb_width
    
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
    
    # Determine signal
    is_volatile = any(v in symbol for v in VOLATILE_COINS)
    min_strength = MIN_SIGNAL_STRENGTH_VOLATILE if is_volatile else MIN_SIGNAL_STRENGTH
    
    if long_score > short_score and long_score >= min_strength:
        return 'LONG', long_score, latest['close']
    elif short_score > long_score and short_score >= min_strength:
        return 'SHORT', short_score, latest['close']
    
    return None, max(long_score, short_score), latest['close']

def validate_htf(signal_type, signal_strength, df_htf):
    """Validate signal against higher timeframe with ENHANCED market regime detection"""
    if df_htf is None or len(df_htf) < 50:
        return True, None
    
    htf_latest = df_htf.iloc[-1]
    htf_prev = df_htf.iloc[-2]
    higher_trend = htf_latest['trend']
    htf_rsi = htf_latest['rsi']
    htf_rsi_prev = htf_prev['rsi']
    
    # ========================================================================
    # ENHANCED MARKET REGIME DETECTION v2 (tuned for better balance)
    # ========================================================================
    
    # 1. Check sustained trend over last 24 hours (24 x 1h candles)
    last_24h = df_htf.tail(24)
    bearish_candles = (last_24h['trend'] == -1).sum()
    bullish_candles = (last_24h['trend'] == 1).sum()
    
    # 2. Check price trend over last 48 hours
    if len(df_htf) >= 48:
        price_48h_ago = df_htf.iloc[-48]['close']
        price_change_48h = ((htf_latest['close'] - price_48h_ago) / price_48h_ago) * 100
    else:
        price_change_48h = 0
    
    # 3. Determine market regime - ONLY block in EXTREME conditions
    # Strong Bear: >80% bearish candles (20/24) AND price down >5% in 48h
    # This only triggers in severe crashes, not normal downtrends
    strong_bear = bearish_candles >= 20 and price_change_48h < -5
    strong_bull = bullish_candles >= 20 and price_change_48h > 5
    
    # ========================================================================
    # SIGNAL VALIDATION - Keep original HTF trend check, add extreme filter
    # ========================================================================
    
    if signal_type == 'LONG':
        if strong_bear:
            return False, f"Strong bear ({bearish_candles}/24, {price_change_48h:.1f}%)"
        if higher_trend == -1:
            return False, "HTF downtrend"
        if htf_rsi < htf_rsi_prev and htf_rsi < 45:
            return False, f"Declining RSI ({htf_rsi:.1f})"
    
    elif signal_type == 'SHORT':
        if strong_bull:
            return False, f"Strong bull ({bullish_candles}/24, +{price_change_48h:.1f}%)"
        if higher_trend == 1:
            return False, "HTF uptrend"
        if htf_rsi > htf_rsi_prev and htf_rsi > 55:
            return False, f"Rising RSI ({htf_rsi:.1f})"
    
    return True, None

# ============================================================================
# BACKTEST ENGINE
# ============================================================================
def fetch_data(client, symbol, interval, days):
    """Fetch historical klines with pagination to get full history"""
    print(f"  Fetching {symbol} {interval} data...")
    
    # Calculate how many candles we need
    if interval == '15m':
        candles_per_day = 24 * 4  # 96 candles per day
    elif interval == '1h':
        candles_per_day = 24
    else:
        candles_per_day = 24 * 4  # default to 15m
    
    total_candles_needed = days * candles_per_day
    
    all_klines = []
    start_time = datetime.now() - timedelta(days=days)
    end_time = datetime.now()
    
    # Paginate through the data (Binance limit is 1500 per request)
    current_start = int(start_time.timestamp() * 1000)
    end_ts = int(end_time.timestamp() * 1000)
    
    while current_start < end_ts:
        klines = client.futures_klines(
            symbol=symbol,
            interval=interval,
            startTime=current_start,
            limit=1500
        )
        
        if not klines:
            break
            
        all_klines.extend(klines)
        
        # Move start to after the last candle we got
        current_start = klines[-1][0] + 1  # +1ms to avoid duplicate
        
        # Safety check to avoid infinite loop
        if len(klines) < 1500:
            break
    
    print(f"    Got {len(all_klines)} candles")
    
    df = pd.DataFrame(all_klines, columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume',
        'close_time', 'quote_volume', 'trades', 
        'taker_buy_base', 'taker_buy_quote', 'ignore'
    ])
    
    # Remove duplicates if any
    df = df.drop_duplicates(subset=['timestamp'])
    
    for col in ['open', 'high', 'low', 'close', 'volume']:
        df[col] = df[col].astype(float)
    
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df.set_index('timestamp', inplace=True)
    df = df.sort_index()
    
    return df

def run_backtest(days=180):
    """Run comprehensive 6-month backtest"""
    print("=" * 70)
    print(f"6-MONTH BACKTEST - MultiFactorStrategy v2.1.0")
    print(f"Period: {days} days | Capital: ${STARTING_CAPITAL}")
    print(f"Settings: {LEVERAGE}x leverage, {STOP_LOSS_PCT}% SL, {TAKE_PROFIT_PCT}% TP")
    print("=" * 70)
    
    client = Client(os.getenv('BINANCE_API_KEY'), os.getenv('BINANCE_API_SECRET'))
    
    all_trades = []
    capital = STARTING_CAPITAL
    
    for symbol in COINS:
        print(f"\n{'='*50}")
        print(f"Testing {symbol}...")
        
        try:
            # Fetch 15m data (primary) and 1h data (HTF)
            df_15m = fetch_data(client, symbol, '15m', days)
            df_1h = fetch_data(client, symbol, '1h', days)
            
            if len(df_15m) < 100:
                print(f"  Skipping {symbol}: insufficient data")
                continue
            
            # Add indicators
            df_15m = add_all_indicators(df_15m)
            df_1h = add_all_indicators(df_1h)
            
            trades = []
            position = None
            last_trade_time = None  # Track cooldown per symbol
            
            # Walk through data
            for i in range(50, len(df_15m) - 1):
                current = df_15m.iloc[i]
                next_candle = df_15m.iloc[i + 1]
                
                # Get corresponding HTF data
                current_time = df_15m.index[i]
                htf_data = df_1h[df_1h.index <= current_time].tail(50)
                
                if position is None:
                    # Check cooldown
                    if last_trade_time is not None:
                        minutes_since = (current_time - last_trade_time).total_seconds() / 60
                        if minutes_since < TRADE_COOLDOWN_MINUTES:
                            continue  # Skip, still in cooldown
                    
                    # Check for entry signal
                    window = df_15m.iloc[max(0, i-50):i+1]
                    signal, strength, price = generate_signal(window, symbol)
                    
                    if signal:
                        # Validate against HTF with enhanced regime detection
                        htf_valid, rejection_reason = validate_htf(signal, strength, htf_data)
                        if htf_valid:
                            position = {
                                'symbol': symbol,
                                'side': signal,
                                'entry_price': current['close'],
                                'entry_time': current_time,
                                'strength': strength,
                                'quantity': (capital * POSITION_SIZE_PCT * LEVERAGE) / current['close']
                            }
                            
                            if signal == 'LONG':
                                position['stop_loss'] = current['close'] * (1 - STOP_LOSS_PCT / 100)
                                position['take_profit'] = current['close'] * (1 + TAKE_PROFIT_PCT / 100)
                            else:
                                position['stop_loss'] = current['close'] * (1 + STOP_LOSS_PCT / 100)
                                position['take_profit'] = current['close'] * (1 - TAKE_PROFIT_PCT / 100)
                
                else:
                    # Check for exit
                    exit_price = None
                    exit_reason = None
                    
                    if position['side'] == 'LONG':
                        # Check if SL or TP hit during next candle
                        if next_candle['low'] <= position['stop_loss']:
                            exit_price = position['stop_loss']
                            exit_reason = 'SL'
                        elif next_candle['high'] >= position['take_profit']:
                            exit_price = position['take_profit']
                            exit_reason = 'TP'
                    else:  # SHORT
                        if next_candle['high'] >= position['stop_loss']:
                            exit_price = position['stop_loss']
                            exit_reason = 'SL'
                        elif next_candle['low'] <= position['take_profit']:
                            exit_price = position['take_profit']
                            exit_reason = 'TP'
                    
                    if exit_price:
                        # Calculate PnL
                        if position['side'] == 'LONG':
                            pnl_pct = ((exit_price - position['entry_price']) / position['entry_price']) * 100 * LEVERAGE
                        else:
                            pnl_pct = ((position['entry_price'] - exit_price) / position['entry_price']) * 100 * LEVERAGE
                        
                        # Subtract fees
                        pnl_pct -= TRADING_FEE_PCT * 2  # Entry + exit
                        
                        pnl = (capital * POSITION_SIZE_PCT) * (pnl_pct / 100)
                        
                        trade = {
                            'symbol': symbol,
                            'side': position['side'],
                            'entry_price': position['entry_price'],
                            'exit_price': exit_price,
                            'entry_time': position['entry_time'],
                            'exit_time': df_15m.index[i + 1],
                            'exit_reason': exit_reason,
                            'pnl': pnl,
                            'pnl_pct': pnl_pct,
                            'strength': position['strength']
                        }
                        trades.append(trade)
                        all_trades.append(trade)
                        
                        # Set cooldown timer
                        last_trade_time = df_15m.index[i + 1]
                        
                        position = None
            
            # Summary for this coin
            if trades:
                wins = sum(1 for t in trades if t['pnl'] > 0)
                total_pnl = sum(t['pnl'] for t in trades)
                print(f"  {symbol}: {len(trades)} trades, {wins}/{len(trades)} wins ({wins/len(trades)*100:.1f}%), ${total_pnl:.2f}")
            else:
                print(f"  {symbol}: No trades")
                
        except Exception as e:
            print(f"  Error with {symbol}: {e}")
            continue
    
    # ========================================================================
    # FINAL RESULTS
    # ========================================================================
    print("\n" + "=" * 70)
    print("FINAL RESULTS")
    print("=" * 70)
    
    if not all_trades:
        print("No trades executed!")
        return
    
    total_trades = len(all_trades)
    wins = sum(1 for t in all_trades if t['pnl'] > 0)
    losses = total_trades - wins
    win_rate = wins / total_trades * 100
    
    total_pnl = sum(t['pnl'] for t in all_trades)
    avg_win = np.mean([t['pnl'] for t in all_trades if t['pnl'] > 0]) if wins > 0 else 0
    avg_loss = np.mean([t['pnl'] for t in all_trades if t['pnl'] <= 0]) if losses > 0 else 0
    
    # By exit reason
    tp_trades = [t for t in all_trades if t['exit_reason'] == 'TP']
    sl_trades = [t for t in all_trades if t['exit_reason'] == 'SL']
    
    # By direction
    long_trades = [t for t in all_trades if t['side'] == 'LONG']
    short_trades = [t for t in all_trades if t['side'] == 'SHORT']
    
    print(f"\n📊 OVERALL:")
    print(f"   Total Trades: {total_trades}")
    print(f"   Win Rate: {win_rate:.1f}% ({wins}W / {losses}L)")
    print(f"   Total PnL: ${total_pnl:.2f} ({total_pnl/STARTING_CAPITAL*100:.1f}% ROI)")
    print(f"   Avg Win: ${avg_win:.2f} | Avg Loss: ${avg_loss:.2f}")
    
    print(f"\n📈 BY EXIT:")
    print(f"   Take Profit: {len(tp_trades)} ({sum(t['pnl'] for t in tp_trades):.2f})")
    print(f"   Stop Loss: {len(sl_trades)} ({sum(t['pnl'] for t in sl_trades):.2f})")
    
    print(f"\n🔄 BY DIRECTION:")
    if long_trades:
        long_wins = sum(1 for t in long_trades if t['pnl'] > 0)
        print(f"   LONG: {len(long_trades)} trades, {long_wins/len(long_trades)*100:.1f}% WR, ${sum(t['pnl'] for t in long_trades):.2f}")
    if short_trades:
        short_wins = sum(1 for t in short_trades if t['pnl'] > 0)
        print(f"   SHORT: {len(short_trades)} trades, {short_wins/len(short_trades)*100:.1f}% WR, ${sum(t['pnl'] for t in short_trades):.2f}")
    
    print(f"\n🪙 BY COIN:")
    for symbol in COINS:
        coin_trades = [t for t in all_trades if t['symbol'] == symbol]
        if coin_trades:
            coin_wins = sum(1 for t in coin_trades if t['pnl'] > 0)
            coin_pnl = sum(t['pnl'] for t in coin_trades)
            print(f"   {symbol}: {len(coin_trades)} trades, {coin_wins/len(coin_trades)*100:.1f}% WR, ${coin_pnl:.2f}")
    
    # Monthly breakdown
    print(f"\n📅 BY MONTH:")
    df_trades = pd.DataFrame(all_trades)
    df_trades['month'] = pd.to_datetime(df_trades['entry_time']).dt.to_period('M')
    for month, group in df_trades.groupby('month'):
        month_wins = sum(1 for _, t in group.iterrows() if t['pnl'] > 0)
        month_pnl = group['pnl'].sum()
        print(f"   {month}: {len(group)} trades, {month_wins/len(group)*100:.1f}% WR, ${month_pnl:.2f}")
    
    # Expected daily/monthly returns
    days_tested = days
    daily_return = total_pnl / days_tested
    monthly_return = daily_return * 30
    
    print(f"\n💰 PROJECTIONS (based on backtest):")
    print(f"   Daily Return: ${daily_return:.2f} ({daily_return/STARTING_CAPITAL*100:.2f}%)")
    print(f"   Monthly Return: ${monthly_return:.2f} ({monthly_return/STARTING_CAPITAL*100:.1f}%)")
    print(f"   Annual Return: ${daily_return*365:.2f} ({daily_return*365/STARTING_CAPITAL*100:.1f}%)")
    
    print("\n" + "=" * 70)

if __name__ == '__main__':
    import sys
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 180
    run_backtest(days)
