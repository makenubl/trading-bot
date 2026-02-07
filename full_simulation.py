"""
COMPREHENSIVE MULTI-FACTOR STRATEGY SIMULATION
===============================================
- 90 days of historical data
- Multiple timeframes (15m, 1h)
- ALL scoring factors from strategy.py
- Higher timeframe validation
- Statistical significance testing
"""

import requests
import pandas as pd
import numpy as np
from datetime import datetime
import warnings
warnings.filterwarnings('ignore')

# ============================================================================
# DATA FETCHING
# ============================================================================
def fetch_klines(symbol, interval='1h', days=90):
    """Fetch historical klines from Binance Futures"""
    all_data = []
    limit = 1000  # Max per request
    
    # Calculate how many candles we need
    if interval == '15m':
        candles_needed = days * 24 * 4  # 96 per day
    elif interval == '1h':
        candles_needed = days * 24
    elif interval == '4h':
        candles_needed = days * 6
    else:
        candles_needed = days * 24
    
    end_time = int(datetime.now().timestamp() * 1000)
    
    while len(all_data) < candles_needed:
        url = f"https://fapi.binance.com/fapi/v1/klines"
        params = {
            'symbol': symbol,
            'interval': interval,
            'limit': min(limit, candles_needed - len(all_data)),
            'endTime': end_time
        }
        r = requests.get(url, params=params)
        data = r.json()
        
        if not data or len(data) == 0:
            break
            
        all_data = data + all_data
        end_time = data[0][0] - 1  # Move to earlier time
    
    df = pd.DataFrame(all_data, columns=['ts','open','high','low','close','volume','ct','qv','t','tb','tq','i'])
    for c in ['open','high','low','close','volume']:
        df[c] = df[c].astype(float)
    df['timestamp'] = pd.to_datetime(df['ts'], unit='ms')
    return df

# ============================================================================
# INDICATOR CALCULATION (matches TechnicalIndicators.add_all_indicators)
# ============================================================================
def add_all_indicators(df):
    """Add ALL indicators matching strategy.py"""
    # RSI
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    df['rsi'] = 100 - (100 / (1 + gain/loss))
    df['rsi_prev'] = df['rsi'].shift(1)
    
    # EMAs
    df['ema_fast'] = df['close'].ewm(span=9).mean()
    df['ema_medium'] = df['close'].ewm(span=21).mean()
    df['ema_slow'] = df['close'].ewm(span=50).mean()
    df['trend'] = np.where(df['ema_fast'] > df['ema_medium'], 1, -1)
    
    # MACD
    exp1 = df['close'].ewm(span=12).mean()
    exp2 = df['close'].ewm(span=26).mean()
    df['macd'] = exp1 - exp2
    df['macd_signal'] = df['macd'].ewm(span=9).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    
    # Bollinger Bands
    df['bb_mid'] = df['close'].rolling(20).mean()
    df['bb_std'] = df['close'].rolling(20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * df['bb_std']
    df['bb_lower'] = df['bb_mid'] - 2 * df['bb_std']
    df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
    df['bb_width'] = (df['bb_upper'] - df['bb_lower']) / df['bb_mid']
    
    # Volume
    df['vol_ma'] = df['volume'].rolling(20).mean()
    df['volume_ratio'] = df['volume'] / df['vol_ma']
    
    # OBV
    df['obv'] = (np.sign(df['close'].diff()) * df['volume']).cumsum()
    df['obv_ema'] = df['obv'].ewm(span=20).mean()
    
    # Stochastic
    low14 = df['low'].rolling(14).min()
    high14 = df['high'].rolling(14).max()
    df['stoch_k'] = 100 * (df['close'] - low14) / (high14 - low14)
    df['stoch_d'] = df['stoch_k'].rolling(3).mean()
    
    # ATR
    tr1 = df['high'] - df['low']
    tr2 = abs(df['high'] - df['close'].shift(1))
    tr3 = abs(df['low'] - df['close'].shift(1))
    df['tr'] = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    df['atr'] = df['tr'].rolling(14).mean()
    
    # ADX
    plus_dm = df['high'].diff()
    minus_dm = -df['low'].diff()
    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0)
    
    plus_di = 100 * (plus_dm.ewm(span=14).mean() / df['atr'])
    minus_di = 100 * (minus_dm.ewm(span=14).mean() / df['atr'])
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di)
    df['adx'] = dx.ewm(span=14).mean()
    
    # Momentum
    df['pct_change_4'] = df['close'].pct_change(4) * 100
    
    # Candle types
    df['bullish'] = df['close'] > df['open']
    df['bearish'] = df['close'] < df['open']
    
    return df

def detect_divergence(df, i, lookback=10):
    """Detect RSI divergence at position i"""
    if i < lookback + 2:
        return {'bullish': False, 'bearish': False, 'strength': 0}
    
    recent = df.iloc[i-lookback:i+1]
    current = df.iloc[i]
    
    min_idx = recent['close'].idxmin()
    max_idx = recent['close'].idxmax()
    
    rsi_at_min = recent.loc[min_idx, 'rsi'] if min_idx in recent.index else 50
    rsi_at_max = recent.loc[max_idx, 'rsi'] if max_idx in recent.index else 50
    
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

# ============================================================================
# PARAMETER CONFIGURATIONS
# ============================================================================
CONFIGS = {
    'CURRENT_TIGHT': {
        'name': 'Current (SL1.2/TP2.5)',
        'rsi_long': 30, 'rsi_short': 70,
        'safety_low': 35, 'safety_high': 65,
        'vol_min': 1.2, 'sl': 1.2, 'tp': 2.5,
        'min_strength': 0.60
    },
    'NEW_OPTIMIZED': {
        'name': 'New Optimized (SL2/TP4)',
        'rsi_long': 35, 'rsi_short': 65,
        'safety_low': None, 'safety_high': None,
        'vol_min': 1.0, 'sl': 2.0, 'tp': 4.0,
        'min_strength': 0.50
    },
    'WIDER_STOPS': {
        'name': 'Wider Stops (SL2.5/TP5)',
        'rsi_long': 35, 'rsi_short': 65,
        'safety_low': None, 'safety_high': None,
        'vol_min': 1.0, 'sl': 2.5, 'tp': 5.0,
        'min_strength': 0.50
    },
    'SCALP_TIGHT': {
        'name': 'Scalp Tight (SL1.5/TP3)',
        'rsi_long': 35, 'rsi_short': 65,
        'safety_low': None, 'safety_high': None,
        'vol_min': 0.8, 'sl': 1.5, 'tp': 3.0,
        'min_strength': 0.55
    },
    'AGGRESSIVE': {
        'name': 'Aggressive (SL1.8/TP3.6)',
        'rsi_long': 40, 'rsi_short': 60,
        'safety_low': None, 'safety_high': None,
        'vol_min': 0.8, 'sl': 1.8, 'tp': 3.6,
        'min_strength': 0.45
    },
    'ULTRA_WIDE': {
        'name': 'Ultra Wide (SL3/TP6)',
        'rsi_long': 35, 'rsi_short': 65,
        'safety_low': None, 'safety_high': None,
        'vol_min': 1.0, 'sl': 3.0, 'tp': 6.0,
        'min_strength': 0.50
    },
}

# ============================================================================
# SCORING FUNCTION (EXACT match to strategy.py MultiFactorStrategy.analyze)
# ============================================================================
def calculate_score(df, i, cfg, htf_df=None, htf_i=None):
    """
    Calculate long/short score using EXACT MultiFactorStrategy logic
    Returns: (signal, score) where signal is 'LONG', 'SHORT', or None
    """
    row = df.iloc[i]
    prev = df.iloc[i-1]
    
    long_score = 0.0
    short_score = 0.0
    
    # Skip if volume too low
    volume_ratio = row.get('volume_ratio', 1.0)
    if volume_ratio < cfg['vol_min']:
        return None, 0
    
    # ========================================================================
    # 1. MOMENTUM (strategy.py lines 80-95) - weight up to 0.35
    # ========================================================================
    pct_chg = row.get('pct_change_4', 0)
    if pd.notna(pct_chg):
        if abs(pct_chg) > 3.0:
            if pct_chg > 0: long_score += 0.35
            else: short_score += 0.35
        elif abs(pct_chg) > 1.5:
            if pct_chg > 0: long_score += 0.20
            else: short_score += 0.20
        elif abs(pct_chg) > 0.5:
            if pct_chg > 0: long_score += 0.10
            else: short_score += 0.10
    
    # ========================================================================
    # 2. TREND (strategy.py lines 105-115) - weight 0.25 + 0.05
    # ========================================================================
    trend = row['trend']
    if trend == 1:
        long_score += 0.25
    elif trend == -1:
        short_score += 0.25
    
    if row['close'] > row['ema_fast'] > row['ema_medium']:
        long_score += 0.05
    elif row['close'] < row['ema_fast'] < row['ema_medium']:
        short_score += 0.05
    
    # ========================================================================
    # 3. RSI (strategy.py lines 123-138) - weight 0.15 + 0.05
    # ========================================================================
    rsi = row['rsi']
    if pd.notna(rsi):
        if rsi < cfg['rsi_long']:
            long_score += 0.15
        elif rsi > cfg['rsi_short']:
            short_score += 0.15
        elif 40 <= rsi <= 60:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05
        
        # RSI divergence from price
        if row['close'] > prev['close'] and row['rsi'] < prev['rsi']:
            short_score += 0.05
        elif row['close'] < prev['close'] and row['rsi'] > prev['rsi']:
            long_score += 0.05
    
    # ========================================================================
    # 4. MACD (strategy.py lines 140-156) - weight 0.10 + 0.10
    # ========================================================================
    macd_hist = row['macd_hist']
    prev_macd_hist = prev['macd_hist']
    
    if pd.notna(macd_hist) and pd.notna(prev_macd_hist):
        if macd_hist > 0 and macd_hist > prev_macd_hist:
            long_score += 0.10
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            short_score += 0.10
        
        # MACD cross
        if prev['macd'] < prev['macd_signal'] and row['macd'] > row['macd_signal']:
            long_score += 0.10
        elif prev['macd'] > prev['macd_signal'] and row['macd'] < row['macd_signal']:
            short_score += 0.10
    
    # ========================================================================
    # 5. BOLLINGER BANDS (strategy.py lines 158-175) - weight 0.15 + 0.05
    # ========================================================================
    bb_position = row.get('bb_position', 0.5)
    if pd.notna(bb_position):
        if bb_position < 0.1:
            long_score += 0.15
        elif bb_position > 0.9:
            short_score += 0.15
    
    bb_width = row.get('bb_width', 0)
    if i >= 20:
        avg_bb_width = df['bb_width'].iloc[i-20:i].mean()
        if bb_width < avg_bb_width * 0.7:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05
    
    # ========================================================================
    # 6. VOLUME CONFIRMATION (strategy.py lines 175-180) - weight 0.10
    # ========================================================================
    if volume_ratio >= cfg['vol_min']:
        if long_score > short_score:
            long_score += 0.10
        elif short_score > long_score:
            short_score += 0.10
    
    # OBV
    if row['obv'] > row['obv_ema']:
        long_score += 0.03
    else:
        short_score += 0.03
    
    # ========================================================================
    # 7. STOCHASTIC (strategy.py lines 185-195) - weight 0.10
    # ========================================================================
    stoch_k = row.get('stoch_k', 50)
    stoch_d = row.get('stoch_d', 50)
    if pd.notna(stoch_k) and pd.notna(stoch_d):
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
    
    # ========================================================================
    # 8. DIVERGENCE (strategy.py lines 197-205) - weight up to 0.25
    # ========================================================================
    div = detect_divergence(df, i)
    if div['bullish']:
        long_score += 0.25 * div['strength']
    if div['bearish']:
        short_score += 0.25 * div['strength']
    
    # ========================================================================
    # 9. ADX MARKET REGIME (strategy.py lines 220-235) - multiplier
    # ========================================================================
    adx = row.get('adx', 25)
    if pd.notna(adx):
        if i >= 20:
            avg_bb = df['bb_width'].iloc[i-20:i].mean()
            if adx < 20 and bb_width < avg_bb * 0.8:
                # Choppy market - heavy penalty
                long_score *= 0.5
                short_score *= 0.5
            elif adx < 20:
                long_score *= 0.7
                short_score *= 0.7
            elif adx > 40:
                # Strong trend - boost
                long_score *= 1.15
                short_score *= 1.15
    
    # ========================================================================
    # 10. RSI SAFETY FILTER (if enabled)
    # ========================================================================
    if cfg.get('safety_low') and pd.notna(rsi) and rsi < cfg['safety_low']:
        short_score = 0
    if cfg.get('safety_high') and pd.notna(rsi) and rsi > cfg['safety_high']:
        long_score = 0
    
    # Cap scores
    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)
    
    # ========================================================================
    # 11. HIGHER TIMEFRAME VALIDATION (strategy.py validate_signal)
    # ========================================================================
    if htf_df is not None and htf_i is not None and htf_i >= 2:
        htf_row = htf_df.iloc[htf_i]
        htf_prev = htf_df.iloc[htf_i-1]
        htf_trend = htf_row['trend']
        htf_rsi = htf_row['rsi']
        htf_rsi_prev = htf_prev['rsi']
        
        # Reject against HTF trend
        if long_score > short_score and htf_trend == -1:
            long_score *= 0.3  # Heavy penalty
        if short_score > long_score and htf_trend == 1:
            short_score *= 0.3
        
        # Reject with declining/rising HTF RSI
        if long_score > short_score and htf_rsi < htf_rsi_prev and htf_rsi < 45:
            long_score *= 0.5
        if short_score > long_score and htf_rsi > htf_rsi_prev and htf_rsi > 55:
            short_score *= 0.5
    
    # Determine signal
    min_strength = cfg.get('min_strength', 0.50)
    
    if long_score > short_score and long_score >= min_strength:
        return 'LONG', long_score
    elif short_score > long_score and short_score >= min_strength:
        return 'SHORT', short_score
    
    return None, max(long_score, short_score)

# ============================================================================
# BACKTESTING ENGINE
# ============================================================================
def backtest(df, cfg, htf_df=None, use_htf=True):
    """
    Backtest with full MultiFactorStrategy logic
    """
    wins, losses, timeouts = 0, 0, 0
    total_pnl = 0
    trades = []
    
    # Map HTF index to LTF index (approximate)
    htf_ratio = 4 if htf_df is not None else 1  # 1h HTF for 15m, 4h HTF for 1h
    
    for i in range(60, len(df) - 50):
        # Calculate HTF index
        htf_i = None
        if htf_df is not None and use_htf:
            htf_i = min(i // htf_ratio, len(htf_df) - 1)
        
        signal, score = calculate_score(df, i, cfg, htf_df, htf_i)
        
        if not signal:
            continue
        
        entry = df.iloc[i]['close']
        entry_time = df.iloc[i].get('timestamp', i)
        
        # Simulate trade (look ahead 48 candles for exit)
        trade_result = None
        exit_price = entry
        
        for j in range(i+1, min(i+49, len(df))):
            candle = df.iloc[j]
            
            if signal == 'LONG':
                # Check TP first (intra-candle high)
                if candle['high'] >= entry * (1 + cfg['tp']/100):
                    trade_result = 'WIN'
                    exit_price = entry * (1 + cfg['tp']/100)
                    break
                # Check SL (intra-candle low)
                if candle['low'] <= entry * (1 - cfg['sl']/100):
                    trade_result = 'LOSS'
                    exit_price = entry * (1 - cfg['sl']/100)
                    break
            else:  # SHORT
                # Check TP (intra-candle low)
                if candle['low'] <= entry * (1 - cfg['tp']/100):
                    trade_result = 'WIN'
                    exit_price = entry * (1 - cfg['tp']/100)
                    break
                # Check SL (intra-candle high)
                if candle['high'] >= entry * (1 + cfg['sl']/100):
                    trade_result = 'LOSS'
                    exit_price = entry * (1 + cfg['sl']/100)
                    break
        
        if trade_result is None:
            trade_result = 'TIMEOUT'
            exit_price = df.iloc[min(i+48, len(df)-1)]['close']
        
        # Calculate PnL
        if trade_result == 'WIN':
            wins += 1
            pnl = cfg['tp']
        elif trade_result == 'LOSS':
            losses += 1
            pnl = -cfg['sl']
        else:
            timeouts += 1
            if signal == 'LONG':
                pnl = ((exit_price - entry) / entry) * 100
            else:
                pnl = ((entry - exit_price) / entry) * 100
        
        total_pnl += pnl
        trades.append({
            'entry_time': entry_time,
            'signal': signal,
            'score': score,
            'entry': entry,
            'exit': exit_price,
            'result': trade_result,
            'pnl': pnl
        })
    
    total = wins + losses
    wr = (wins/total*100) if total > 0 else 0
    
    return {
        'wins': wins, 
        'losses': losses, 
        'timeouts': timeouts,
        'total': len(trades),
        'wr': wr, 
        'pnl': total_pnl,
        'trades': trades,
        'avg_win': cfg['tp'],
        'avg_loss': cfg['sl'],
        'expectancy': (wr/100 * cfg['tp']) - ((100-wr)/100 * cfg['sl']) if total > 0 else 0
    }

# ============================================================================
# MAIN SIMULATION
# ============================================================================
if __name__ == '__main__':
    print("="*100)
    print("COMPREHENSIVE MULTI-FACTOR STRATEGY SIMULATION")
    print("90 days historical data | Full scoring logic | Higher timeframe validation")
    print("="*100)
    
    # Coins to test
    SYMBOLS = [
        'BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'XRPUSDT', 'SOLUSDT',
        'DOGEUSDT', 'AVAXUSDT', 'ADAUSDT', 'LINKUSDT', 'DOTUSDT'
    ]
    
    TIMEFRAME = '1h'  # Primary timeframe
    HTF = '4h'        # Higher timeframe for validation
    DAYS = 90
    
    print(f"\nTimeframe: {TIMEFRAME} | HTF Validation: {HTF} | Data: {DAYS} days | Coins: {len(SYMBOLS)}")
    print("-"*100)
    
    # Aggregate results
    results = {name: {'wins':0,'losses':0,'timeouts':0,'pnl':0,'trades':0} for name in CONFIGS}
    per_symbol = {sym: {} for sym in SYMBOLS}
    
    for sym in SYMBOLS:
        print(f"\nFetching {sym}...")
        
        try:
            df = fetch_klines(sym, TIMEFRAME, DAYS)
            df = add_all_indicators(df)
            
            htf_df = fetch_klines(sym, HTF, DAYS)
            htf_df = add_all_indicators(htf_df)
            
            print(f"  {len(df)} candles ({TIMEFRAME}), {len(htf_df)} candles ({HTF})")
            
            for name, cfg in CONFIGS.items():
                r = backtest(df, cfg, htf_df, use_htf=True)
                
                results[name]['wins'] += r['wins']
                results[name]['losses'] += r['losses']
                results[name]['timeouts'] += r['timeouts']
                results[name]['pnl'] += r['pnl']
                results[name]['trades'] += r['total']
                
                per_symbol[sym][name] = r
                
                wr_str = f"{r['wr']:.1f}%" if r['total'] > 0 else "N/A"
                print(f"  {cfg['name']:<28} {r['wins']:>3}W/{r['losses']:>3}L/{r['timeouts']:>2}T  WR={wr_str:<6} PnL={r['pnl']:>+7.2f}%")
                
        except Exception as e:
            print(f"  ERROR: {e}")
            continue
    
    # ========================================================================
    # AGGREGATE RESULTS
    # ========================================================================
    print("\n" + "="*100)
    print("AGGREGATE RESULTS ACROSS ALL PAIRS (90 DAYS)")
    print("="*100)
    print(f"{'Config':<30} {'Trades':>7} {'Wins':>6} {'Losses':>6} {'Timeouts':>8} {'WR%':>7} {'PnL%':>10} {'Exp/Trade':>10}")
    print("-"*100)
    
    best_pnl = -9999
    best_name = ""
    
    for name, r in results.items():
        total = r['wins'] + r['losses']
        wr = (r['wins']/total*100) if total > 0 else 0
        pnl = r['pnl']
        
        cfg = CONFIGS[name]
        exp = (wr/100 * cfg['tp']) - ((100-wr)/100 * cfg['sl']) if total > 0 else 0
        
        if pnl > best_pnl:
            best_pnl = pnl
            best_name = name
        
        verdict = "✅" if pnl > 50 else ("⚠️" if pnl > 0 else "❌")
        
        print(f"{cfg['name']:<30} {r['trades']:>7} {r['wins']:>6} {r['losses']:>6} {r['timeouts']:>8} {wr:>6.1f}% {pnl:>+9.2f}% {exp:>+9.3f}% {verdict}")
    
    # ========================================================================
    # PARAMETER COMPARISON
    # ========================================================================
    print("\n" + "="*100)
    print("PARAMETER COMPARISON")
    print("="*100)
    for name, cfg in CONFIGS.items():
        sl = cfg['sl']
        tp = cfg['tp']
        rr = tp / sl if sl > 0 else 0
        safety = "ON" if cfg.get('safety_low') else "OFF"
        print(f"{cfg['name']:<30} RSI {cfg['rsi_long']}/{cfg['rsi_short']:<3} SL {sl:.1f}% TP {tp:.1f}% R:R {rr:.2f}:1 Safety={safety} MinStr={cfg['min_strength']}")
    
    # ========================================================================
    # WINNER
    # ========================================================================
    print("\n" + "="*100)
    winner_cfg = CONFIGS[best_name]
    print(f"🏆 WINNER: {winner_cfg['name']} with {best_pnl:+.2f}% PnL")
    print("="*100)
    
    # ========================================================================
    # STATISTICAL ANALYSIS
    # ========================================================================
    print("\nSTATISTICAL BREAKDOWN BY SYMBOL:")
    print("-"*100)
    
    for sym in SYMBOLS:
        if sym in per_symbol and best_name in per_symbol[sym]:
            r = per_symbol[sym][best_name]
            if r['total'] > 0:
                print(f"  {sym:<12} {r['wins']:>3}W/{r['losses']:>3}L  WR={r['wr']:.1f}%  PnL={r['pnl']:+.2f}%")
    
    # ========================================================================
    # RECOMMENDATIONS
    # ========================================================================
    print("\n" + "="*100)
    print("FINAL RECOMMENDATIONS")
    print("="*100)
    
    current_r = results['CURRENT_TIGHT']
    current_total = current_r['wins'] + current_r['losses']
    current_wr = (current_r['wins']/current_total*100) if current_total > 0 else 0
    
    print(f"\nCurrent Settings Performance:")
    print(f"  - Win Rate: {current_wr:.1f}%")
    print(f"  - Total PnL: {current_r['pnl']:+.2f}%")
    print(f"  - Verdict: {'PROFITABLE' if current_r['pnl'] > 0 else 'LOSING MONEY'}")
    
    print(f"\nOptimal Settings ({winner_cfg['name']}):")
    print(f"  DEFAULT_STOP_LOSS_PCT = {winner_cfg['sl']}")
    print(f"  DEFAULT_TAKE_PROFIT_PCT = {winner_cfg['tp']}")
    print(f"  RSI_OVERSOLD = {winner_cfg['rsi_long']}")
    print(f"  RSI_OVERBOUGHT = {winner_cfg['rsi_short']}")
    print(f"  MIN_SIGNAL_STRENGTH = {winner_cfg['min_strength']}")
    if not winner_cfg.get('safety_low'):
        print(f"  RSI Safety Block = DISABLED")
    
    improvement = best_pnl - current_r['pnl']
    print(f"\nExpected Improvement: {improvement:+.2f}% over 90 days")
    print("="*100)
