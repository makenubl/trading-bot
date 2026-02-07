"""
FINAL COMPREHENSIVE SIMULATION - FIND SAFEST PROFITABLE CONFIG
===============================================================
Tests conservative to aggressive configs with 90-day data
Includes ALL strategy factors + higher timeframe validation
Outputs clear recommendation with risk analysis
"""

import requests
import pandas as pd
import numpy as np
from datetime import datetime
import warnings
warnings.filterwarnings('ignore')

print("="*100)
print("FINAL COMPREHENSIVE SIMULATION - FINDING SAFEST PROFITABLE CONFIGURATION")
print("="*100)

# ============================================================================
# DATA FETCHING
# ============================================================================
def fetch_klines(symbol, interval='1h', days=90):
    """Fetch historical klines from Binance Futures"""
    all_data = []
    if interval == '15m':
        candles_needed = days * 24 * 4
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
            'limit': min(1000, candles_needed - len(all_data)),
            'endTime': end_time
        }
        r = requests.get(url, params=params)
        data = r.json()
        
        if not data or len(data) == 0:
            break
            
        all_data = data + all_data
        end_time = data[0][0] - 1
    
    df = pd.DataFrame(all_data, columns=['ts','open','high','low','close','volume','ct','qv','t','tb','tq','i'])
    for c in ['open','high','low','close','volume']:
        df[c] = df[c].astype(float)
    df['timestamp'] = pd.to_datetime(df['ts'], unit='ms')
    return df

# ============================================================================
# INDICATOR CALCULATION
# ============================================================================
def add_all_indicators(df):
    # RSI
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    df['rsi'] = 100 - (100 / (1 + gain/loss))
    
    # EMAs
    df['ema_fast'] = df['close'].ewm(span=9).mean()
    df['ema_medium'] = df['close'].ewm(span=21).mean()
    df['ema_slow'] = df['close'].ewm(span=50).mean()
    df['trend'] = np.where(
        (df['ema_fast'] > df['ema_medium']) & (df['ema_medium'] > df['ema_slow']), 1,
        np.where((df['ema_fast'] < df['ema_medium']) & (df['ema_medium'] < df['ema_slow']), -1, 0)
    )
    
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
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 0.0001)
    df['adx'] = dx.ewm(span=14).mean()
    
    # Momentum
    df['pct_change_4'] = df['close'].pct_change(4) * 100
    
    return df

# ============================================================================
# PARAMETER CONFIGURATIONS - CONSERVATIVE TO AGGRESSIVE
# ============================================================================
CONFIGS = {
    # ULTRA CONSERVATIVE - Prioritize capital preservation
    'ULTRA_CONSERVATIVE': {
        'name': 'Ultra Conservative',
        'rsi_long': 25, 'rsi_short': 75,  # Very extreme RSI only
        'vol_min': 1.5, 'sl': 3.0, 'tp': 6.0,  # Wide stops
        'min_strength': 0.65,  # High threshold
        'adx_min': 25,  # Strong trend required
        'use_htf': True,
        'risk_level': 'LOW'
    },
    # CONSERVATIVE - Safe with decent returns
    'CONSERVATIVE': {
        'name': 'Conservative',
        'rsi_long': 30, 'rsi_short': 70,
        'vol_min': 1.2, 'sl': 2.5, 'tp': 5.0,
        'min_strength': 0.55,
        'adx_min': 20,
        'use_htf': True,
        'risk_level': 'LOW-MEDIUM'
    },
    # MODERATE - Balanced risk/reward
    'MODERATE': {
        'name': 'Moderate',
        'rsi_long': 35, 'rsi_short': 65,
        'vol_min': 1.0, 'sl': 2.0, 'tp': 4.0,
        'min_strength': 0.50,
        'adx_min': 15,
        'use_htf': True,
        'risk_level': 'MEDIUM'
    },
    # MODERATE_AGGRESSIVE - Higher risk, higher reward
    'MODERATE_AGGRESSIVE': {
        'name': 'Moderate Aggressive',
        'rsi_long': 40, 'rsi_short': 60,
        'vol_min': 0.8, 'sl': 1.8, 'tp': 3.6,
        'min_strength': 0.45,
        'adx_min': 10,
        'use_htf': True,
        'risk_level': 'MEDIUM-HIGH'
    },
    # AGGRESSIVE - Maximum signals, higher drawdown risk
    'AGGRESSIVE': {
        'name': 'Aggressive',
        'rsi_long': 45, 'rsi_short': 55,
        'vol_min': 0.5, 'sl': 1.5, 'tp': 3.0,
        'min_strength': 0.40,
        'adx_min': 0,
        'use_htf': False,  # No HTF filter
        'risk_level': 'HIGH'
    },
}

# ============================================================================
# SCORING FUNCTION (matches strategy.py)
# ============================================================================
def calculate_score(df, i, cfg, htf_df=None, htf_i=None):
    row = df.iloc[i]
    prev = df.iloc[i-1]
    
    long_score = 0.0
    short_score = 0.0
    
    # Skip if volume too low
    volume_ratio = row.get('volume_ratio', 1.0)
    if pd.isna(volume_ratio) or volume_ratio < cfg['vol_min']:
        return None, 0
    
    # ADX filter
    adx = row.get('adx', 25)
    if pd.notna(adx) and adx < cfg.get('adx_min', 0):
        return None, 0
    
    # MOMENTUM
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
    
    # TREND
    trend = row['trend']
    if trend == 1:
        long_score += 0.25
    elif trend == -1:
        short_score += 0.25
    
    if row['close'] > row['ema_fast'] > row['ema_medium']:
        long_score += 0.05
    elif row['close'] < row['ema_fast'] < row['ema_medium']:
        short_score += 0.05
    
    # RSI
    rsi = row['rsi']
    if pd.notna(rsi):
        if rsi < cfg['rsi_long']:
            long_score += 0.15
        elif rsi > cfg['rsi_short']:
            short_score += 0.15
        elif 40 <= rsi <= 60:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05
    
    # MACD
    macd_hist = row['macd_hist']
    prev_macd_hist = prev['macd_hist']
    if pd.notna(macd_hist) and pd.notna(prev_macd_hist):
        if macd_hist > 0 and macd_hist > prev_macd_hist:
            long_score += 0.10
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            short_score += 0.10
        
        if prev['macd'] < prev['macd_signal'] and row['macd'] > row['macd_signal']:
            long_score += 0.10
        elif prev['macd'] > prev['macd_signal'] and row['macd'] < row['macd_signal']:
            short_score += 0.10
    
    # BOLLINGER
    bb_position = row.get('bb_position', 0.5)
    if pd.notna(bb_position):
        if bb_position < 0.1:
            long_score += 0.15
        elif bb_position > 0.9:
            short_score += 0.15
    
    # VOLUME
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
    
    # STOCHASTIC
    stoch_k = row.get('stoch_k', 50)
    stoch_d = row.get('stoch_d', 50)
    if pd.notna(stoch_k) and pd.notna(stoch_d):
        if stoch_k < 20 and stoch_k > stoch_d:
            long_score += 0.10
        elif stoch_k > 80 and stoch_k < stoch_d:
            short_score += 0.10
    
    # ADX REGIME
    if pd.notna(adx):
        if adx < 20:
            long_score *= 0.7
            short_score *= 0.7
        elif adx > 40:
            long_score *= 1.15
            short_score *= 1.15
    
    # Cap scores
    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)
    
    # HTF VALIDATION
    if cfg.get('use_htf', True) and htf_df is not None and htf_i is not None and htf_i >= 2:
        htf_row = htf_df.iloc[htf_i]
        htf_prev = htf_df.iloc[htf_i-1]
        htf_trend = htf_row['trend']
        
        if long_score > short_score and htf_trend == -1:
            long_score *= 0.3
        if short_score > long_score and htf_trend == 1:
            short_score *= 0.3
    
    min_strength = cfg.get('min_strength', 0.50)
    
    if long_score > short_score and long_score >= min_strength:
        return 'LONG', long_score
    elif short_score > long_score and short_score >= min_strength:
        return 'SHORT', short_score
    
    return None, max(long_score, short_score)

# ============================================================================
# BACKTESTING ENGINE
# ============================================================================
def backtest(df, cfg, htf_df=None):
    wins, losses, timeouts = 0, 0, 0
    total_pnl = 0
    max_drawdown = 0
    running_pnl = 0
    peak_pnl = 0
    consecutive_losses = 0
    max_consecutive_losses = 0
    
    htf_ratio = 4 if htf_df is not None else 1
    
    for i in range(60, len(df) - 50):
        htf_i = min(i // htf_ratio, len(htf_df) - 1) if htf_df is not None else None
        
        signal, score = calculate_score(df, i, cfg, htf_df, htf_i)
        
        if not signal:
            continue
        
        entry = df.iloc[i]['close']
        trade_result = None
        
        for j in range(i+1, min(i+49, len(df))):
            candle = df.iloc[j]
            
            if signal == 'LONG':
                if candle['high'] >= entry * (1 + cfg['tp']/100):
                    trade_result = 'WIN'
                    break
                if candle['low'] <= entry * (1 - cfg['sl']/100):
                    trade_result = 'LOSS'
                    break
            else:
                if candle['low'] <= entry * (1 - cfg['tp']/100):
                    trade_result = 'WIN'
                    break
                if candle['high'] >= entry * (1 + cfg['sl']/100):
                    trade_result = 'LOSS'
                    break
        
        if trade_result is None:
            trade_result = 'TIMEOUT'
        
        if trade_result == 'WIN':
            wins += 1
            pnl = cfg['tp']
            consecutive_losses = 0
        elif trade_result == 'LOSS':
            losses += 1
            pnl = -cfg['sl']
            consecutive_losses += 1
            max_consecutive_losses = max(max_consecutive_losses, consecutive_losses)
        else:
            timeouts += 1
            pnl = 0
            consecutive_losses = 0
        
        total_pnl += pnl
        running_pnl += pnl
        
        if running_pnl > peak_pnl:
            peak_pnl = running_pnl
        drawdown = peak_pnl - running_pnl
        max_drawdown = max(max_drawdown, drawdown)
    
    total = wins + losses
    wr = (wins/total*100) if total > 0 else 0
    
    return {
        'wins': wins, 
        'losses': losses, 
        'timeouts': timeouts,
        'total': wins + losses + timeouts,
        'wr': wr, 
        'pnl': total_pnl,
        'max_drawdown': max_drawdown,
        'max_consecutive_losses': max_consecutive_losses,
        'expectancy': (wr/100 * cfg['tp']) - ((100-wr)/100 * cfg['sl']) if total > 0 else 0
    }

# ============================================================================
# MAIN SIMULATION
# ============================================================================
SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'XRPUSDT', 'SOLUSDT', 'DOGEUSDT', 
           'AVAXUSDT', 'ADAUSDT', 'LINKUSDT', 'DOTUSDT', 'BNBUSDT']

DAYS = 90

print(f"\nData: {DAYS} days | Coins: {len(SYMBOLS)} | Timeframe: 1h + 4h HTF")
print("-"*100)

results = {name: {'wins':0,'losses':0,'timeouts':0,'pnl':0,'max_dd':0,'max_consec':0} for name in CONFIGS}
per_symbol = {sym: {} for sym in SYMBOLS}

for sym in SYMBOLS:
    print(f"\nFetching {sym}...", end=" ")
    
    try:
        df = fetch_klines(sym, '1h', DAYS)
        df = add_all_indicators(df)
        htf_df = fetch_klines(sym, '4h', DAYS)
        htf_df = add_all_indicators(htf_df)
        
        print(f"{len(df)} candles")
        
        for name, cfg in CONFIGS.items():
            r = backtest(df, cfg, htf_df if cfg.get('use_htf', True) else None)
            
            results[name]['wins'] += r['wins']
            results[name]['losses'] += r['losses']
            results[name]['timeouts'] += r['timeouts']
            results[name]['pnl'] += r['pnl']
            results[name]['max_dd'] = max(results[name]['max_dd'], r['max_drawdown'])
            results[name]['max_consec'] = max(results[name]['max_consec'], r['max_consecutive_losses'])
            
            per_symbol[sym][name] = r
            
    except Exception as e:
        print(f"ERROR: {e}")
        continue

# ============================================================================
# RESULTS
# ============================================================================
print("\n" + "="*100)
print("AGGREGATE RESULTS (90 DAYS)")
print("="*100)
print(f"{'Config':<22} {'Risk':<12} {'Trades':>7} {'WR%':>7} {'PnL%':>10} {'MaxDD%':>8} {'MaxLoss':>8} {'Score':>8}")
print("-"*100)

scored_results = []

for name, r in results.items():
    cfg = CONFIGS[name]
    total = r['wins'] + r['losses']
    wr = (r['wins']/total*100) if total > 0 else 0
    pnl = r['pnl']
    max_dd = r['max_dd']
    max_consec = r['max_consec']
    
    # Calculate composite score (PnL adjusted for risk)
    # Higher PnL is good, lower drawdown is good, fewer consecutive losses is good
    risk_adjusted_score = pnl / (max_dd + 10) * 10  # Normalize
    if max_consec > 5:
        risk_adjusted_score *= 0.8  # Penalize high consecutive losses
    
    scored_results.append({
        'name': name,
        'cfg': cfg,
        'total': total + r['timeouts'],
        'wr': wr,
        'pnl': pnl,
        'max_dd': max_dd,
        'max_consec': max_consec,
        'score': risk_adjusted_score
    })
    
    verdict = "✅" if pnl > 100 and max_dd < 50 else ("⚠️" if pnl > 0 else "❌")
    
    print(f"{cfg['name']:<22} {cfg['risk_level']:<12} {total + r['timeouts']:>7} {wr:>6.1f}% {pnl:>+9.2f}% {max_dd:>7.1f}% {max_consec:>8} {risk_adjusted_score:>7.1f} {verdict}")

# Sort by risk-adjusted score
scored_results.sort(key=lambda x: x['score'], reverse=True)

print("\n" + "="*100)
print("🏆 TOP 3 RECOMMENDATIONS (Risk-Adjusted)")
print("="*100)

for i, result in enumerate(scored_results[:3], 1):
    cfg = result['cfg']
    print(f"\n#{i}: {cfg['name']} ({cfg['risk_level']} Risk)")
    print(f"    Win Rate: {result['wr']:.1f}% | PnL: {result['pnl']:+.2f}% | Max Drawdown: {result['max_dd']:.1f}%")
    print(f"    SL: {cfg['sl']}% | TP: {cfg['tp']}% | RSI: {cfg['rsi_long']}/{cfg['rsi_short']}")
    print(f"    Min Strength: {cfg['min_strength']} | Volume Min: {cfg['vol_min']}x | HTF: {'Yes' if cfg['use_htf'] else 'No'}")

# ============================================================================
# FINAL RECOMMENDATION
# ============================================================================
print("\n" + "="*100)
print("📋 FINAL RECOMMENDED SETTINGS")
print("="*100)

# Pick the best balanced option (good PnL, reasonable drawdown)
best = scored_results[0]
best_cfg = best['cfg']

print(f"""
Based on 90-day simulation across 10 coins:

RECOMMENDED: {best_cfg['name']} ({best_cfg['risk_level']} Risk)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Apply these settings to config/settings.py:

    DEFAULT_STOP_LOSS_PCT = {best_cfg['sl']}
    DEFAULT_TAKE_PROFIT_PCT = {best_cfg['tp']}
    RSI_OVERSOLD = {best_cfg['rsi_long']}
    RSI_OVERBOUGHT = {best_cfg['rsi_short']}
    MIN_SIGNAL_STRENGTH = {best_cfg['min_strength']}
    MIN_VOLUME_RATIO = {best_cfg['vol_min']}
    {'# Higher timeframe validation: ENABLED' if best_cfg['use_htf'] else '# Higher timeframe validation: DISABLED'}

Expected Performance:
    • Win Rate: {best['wr']:.1f}%
    • 90-Day PnL: {best['pnl']:+.2f}%
    • Max Drawdown: {best['max_dd']:.1f}%
    • Max Consecutive Losses: {best['max_consec']}
""")

print("="*100)

# Also show the safest profitable option
safest = None
for r in scored_results:
    if r['pnl'] > 50 and r['max_dd'] < 40 and r['max_consec'] <= 5:
        safest = r
        break

if safest and safest['name'] != best['name']:
    scfg = safest['cfg']
    print(f"""
⚠️  SAFEST ALTERNATIVE: {scfg['name']} ({scfg['risk_level']} Risk)
    • PnL: {safest['pnl']:+.2f}% | Max DD: {safest['max_dd']:.1f}% | Max Consecutive Losses: {safest['max_consec']}
    • Settings: SL={scfg['sl']}% TP={scfg['tp']}% RSI={scfg['rsi_long']}/{scfg['rsi_short']} MinStr={scfg['min_strength']}
""")
    print("="*100)
