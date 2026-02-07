import requests
import pandas as pd
import numpy as np

def fetch_klines(symbol, interval='1h', limit=720):
    url = f"https://fapi.binance.com/fapi/v1/klines?symbol={symbol}&interval={interval}&limit={limit}"
    r = requests.get(url)
    data = r.json()
    df = pd.DataFrame(data, columns=['ts','open','high','low','close','volume','ct','qv','t','tb','tq','i'])
    for c in ['open','high','low','close','volume']:
        df[c] = df[c].astype(float)
    return df

def add_indicators(df):
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    df['rsi'] = 100 - (100 / (1 + gain/loss))
    df['rsi_prev'] = df['rsi'].shift(1)
    
    exp1 = df['close'].ewm(span=12).mean()
    exp2 = df['close'].ewm(span=26).mean()
    df['macd'] = exp1 - exp2
    df['macd_signal'] = df['macd'].ewm(span=9).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    df['macd_hist_prev'] = df['macd_hist'].shift(1)
    
    df['ema9'] = df['close'].ewm(span=9).mean()
    df['ema21'] = df['close'].ewm(span=21).mean()
    df['ema50'] = df['close'].ewm(span=50).mean()
    df['trend'] = np.where(df['ema9'] > df['ema21'], 1, -1)
    
    df['vol_ma'] = df['volume'].rolling(20).mean()
    df['vol_ratio'] = df['volume'] / df['vol_ma']
    df['bullish'] = df['close'] > df['open']
    df['bearish'] = df['close'] < df['open']
    
    # Price change for momentum
    df['pct_change_4'] = df['close'].pct_change(4) * 100  # 4 candles = 1h on 15m
    
    # BB position
    df['bb_mid'] = df['close'].rolling(20).mean()
    df['bb_std'] = df['close'].rolling(20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * df['bb_std']
    df['bb_lower'] = df['bb_mid'] - 2 * df['bb_std']
    df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
    
    return df

# ============================================================================
# PARAMETER CONFIGURATIONS TO TEST
# ============================================================================
CONFIGS = {
    # Current settings.py (what bot is using now)
    'CURRENT': {
        'name': 'Current settings.py',
        'rsi_long': 30, 'rsi_short': 70,
        'safety_low': 35, 'safety_high': 65,
        'vol_min': 1.2, 'sl': 1.2, 'tp': 2.5,
        'min_strength': 0.60, 'use_momentum': True
    },
    # Remove safety block only
    'NO_SAFETY': {
        'name': 'No RSI Safety Block',
        'rsi_long': 30, 'rsi_short': 70,
        'safety_low': None, 'safety_high': None,
        'vol_min': 1.2, 'sl': 1.2, 'tp': 2.5,
        'min_strength': 0.60, 'use_momentum': True
    },
    # Wider RSI + No safety
    'WIDE_RSI': {
        'name': 'Wider RSI 35/65',
        'rsi_long': 35, 'rsi_short': 65,
        'safety_low': None, 'safety_high': None,
        'vol_min': 1.0, 'sl': 1.2, 'tp': 2.5,
        'min_strength': 0.55, 'use_momentum': True
    },
    # Original TRUE settings (SL 2%, TP 4%)
    'ORIGINAL': {
        'name': 'Original SL2/TP4',
        'rsi_long': 35, 'rsi_short': 65,
        'safety_low': None, 'safety_high': None,
        'vol_min': 1.0, 'sl': 2.0, 'tp': 4.0,
        'min_strength': 0.50, 'use_momentum': True
    },
    # Conservative wider stops
    'CONSERVATIVE': {
        'name': 'Conservative SL2.5/TP5',
        'rsi_long': 35, 'rsi_short': 65,
        'safety_low': None, 'safety_high': None,
        'vol_min': 1.0, 'sl': 2.5, 'tp': 5.0,
        'min_strength': 0.50, 'use_momentum': True
    },
    # Scalp Ultimate style (RSI 40/60)
    'SCALP_ULT': {
        'name': 'Scalp Ultimate RSI40/60',
        'rsi_long': 40, 'rsi_short': 60,
        'safety_low': None, 'safety_high': None,
        'vol_min': 0.8, 'sl': 1.5, 'tp': 3.0,
        'min_strength': 0.70, 'use_momentum': False
    },
}

def backtest(df, cfg):
    """
    Backtest using the ACTUAL MultiFactorStrategy scoring logic from strategy.py
    """
    wins, losses, timeouts = 0, 0, 0
    total_pnl = 0
    trades = []
    
    for i in range(50, len(df) - 48):
        row = df.iloc[i]
        prev = df.iloc[i-1]
        
        # Skip if volume too low
        if row['vol_ratio'] < cfg['vol_min']:
            continue
        
        # ============================================================
        # SCORING LOGIC (matches strategy.py MultiFactorStrategy)
        # ============================================================
        long_score = 0.0
        short_score = 0.0
        
        # MOMENTUM (matches strategy.py lines 80-95)
        pct_chg = row.get('pct_change_4', 0) or 0
        if abs(pct_chg) > 3.0:
            if pct_chg > 0: long_score += 0.35
            else: short_score += 0.35
        elif abs(pct_chg) > 1.5:
            if pct_chg > 0: long_score += 0.20
            else: short_score += 0.20
        elif abs(pct_chg) > 0.5:
            if pct_chg > 0: long_score += 0.10
            else: short_score += 0.10
        
        # Skip momentum if not enabled
        if not cfg.get('use_momentum', True):
            long_score = 0
            short_score = 0
        
        # TREND (matches strategy.py lines 105-115)
        trend = row['trend']
        if trend == 1:
            long_score += 0.25
        elif trend == -1:
            short_score += 0.25
        
        # RSI (matches strategy.py lines 123-138)
        rsi = row['rsi']
        if rsi < cfg['rsi_long']:
            long_score += 0.15
        elif rsi > cfg['rsi_short']:
            short_score += 0.15
        elif 40 <= rsi <= 60:
            if trend == 1: long_score += 0.05
            elif trend == -1: short_score += 0.05
        
        # MACD (matches strategy.py lines 140-156)
        macd_hist = row['macd_hist']
        prev_macd = prev['macd_hist']
        if macd_hist > 0 and macd_hist > prev_macd:
            long_score += 0.10
        elif macd_hist < 0 and macd_hist < prev_macd:
            short_score += 0.10
        
        # MACD cross
        if prev['macd'] < prev['macd_signal'] and row['macd'] > row['macd_signal']:
            long_score += 0.10
        elif prev['macd'] > prev['macd_signal'] and row['macd'] < row['macd_signal']:
            short_score += 0.10
        
        # BOLLINGER (matches strategy.py lines 158-165)
        bb_pos = row.get('bb_position', 0.5)
        if bb_pos < 0.1:
            long_score += 0.15
        elif bb_pos > 0.9:
            short_score += 0.15
        
        # VOLUME boost (matches strategy.py lines 175-180)
        if row['vol_ratio'] >= cfg['vol_min']:
            if long_score > short_score:
                long_score += 0.10
            elif short_score > long_score:
                short_score += 0.10
        
        # ============================================================
        # SAFETY FILTER (matches strategy.py lines 253-260)
        # ============================================================
        if cfg['safety_low'] and rsi < cfg['safety_low']:
            short_score = 0  # Block SHORT when RSI oversold
        if cfg['safety_high'] and rsi > cfg['safety_high']:
            long_score = 0  # Block LONG when RSI overbought
        
        # Cap scores
        long_score = min(1.0, long_score)
        short_score = min(1.0, short_score)
        
        min_strength = cfg.get('min_strength', 0.60)
        
        # Determine signal
        signal = None
        if long_score > short_score and long_score >= min_strength:
            signal = 'LONG'
        elif short_score > long_score and short_score >= min_strength:
            signal = 'SHORT'
        
        if not signal:
            continue
        
        entry = row['close']
        
        # Simulate trade outcome
        for j in range(i+1, min(i+48, len(df))):
            candle = df.iloc[j]
            
            if signal == 'LONG':
                if candle['high'] >= entry * (1 + cfg['tp']/100):
                    wins += 1
                    total_pnl += cfg['tp']
                    trades.append({'signal': signal, 'result': 'WIN', 'pnl': cfg['tp']})
                    break
                if candle['low'] <= entry * (1 - cfg['sl']/100):
                    losses += 1
                    total_pnl -= cfg['sl']
                    trades.append({'signal': signal, 'result': 'LOSS', 'pnl': -cfg['sl']})
                    break
            else:  # SHORT
                if candle['low'] <= entry * (1 - cfg['tp']/100):
                    wins += 1
                    total_pnl += cfg['tp']
                    trades.append({'signal': signal, 'result': 'WIN', 'pnl': cfg['tp']})
                    break
                if candle['high'] >= entry * (1 + cfg['sl']/100):
                    losses += 1
                    total_pnl -= cfg['sl']
                    trades.append({'signal': signal, 'result': 'LOSS', 'pnl': -cfg['sl']})
                    break
        else:
            timeouts += 1
            trades.append({'signal': signal, 'result': 'TIMEOUT', 'pnl': 0})
    
    total = wins + losses
    wr = (wins/total*100) if total > 0 else 0
    return {'wins': wins, 'losses': losses, 'timeouts': timeouts, 'wr': wr, 'pnl': total_pnl, 'trades': len(trades)}

print("="*80)
print("COMPREHENSIVE STRATEGY PARAMETER SIMULATION")
print("Testing ACTUAL MultiFactorStrategy logic with different parameters")
print("="*80)

symbols = ['XRPUSDT', 'DOGEUSDT', 'SOLUSDT', 'BNBUSDT', 'AVAXUSDT']
results = {name: {'wins':0,'losses':0,'timeouts':0,'pnl':0,'trades':0} for name in CONFIGS}

for sym in symbols:
    print(f"\nFetching {sym} (1h, 30 days)...")
    df = fetch_klines(sym, '1h', 720)
    df = add_indicators(df)
    
    for name, cfg in CONFIGS.items():
        r = backtest(df, cfg)
        results[name]['wins'] += r['wins']
        results[name]['losses'] += r['losses']
        results[name]['timeouts'] += r['timeouts']
        results[name]['pnl'] += r['pnl']
        results[name]['trades'] += r['trades']
        print(f"  {name}: {r['wins']}W/{r['losses']}L/{r['timeouts']}T WR={r['wr']:.1f}% PnL={r['pnl']:.2f}%")

print("\n" + "="*80)
print("AGGREGATE RESULTS ACROSS ALL PAIRS")
print("="*80)
print(f"{'Config':<25} {'Trades':>7} {'Wins':>6} {'Losses':>6} {'WR%':>8} {'PnL%':>10} {'Verdict':>12}")
print("-"*80)

best_pnl = -999
best_name = ""
for name, r in results.items():
    total = r['wins'] + r['losses']
    wr = (r['wins']/total*100) if total > 0 else 0
    pnl = r['pnl']
    
    if pnl > 0:
        verdict = "PROFIT"
    elif pnl > -10:
        verdict = "MARGINAL"
    else:
        verdict = "LOSS"
    
    if pnl > best_pnl:
        best_pnl = pnl
        best_name = name
    
    print(f"{CONFIGS[name]['name']:<25} {r['trades']:>7} {r['wins']:>6} {r['losses']:>6} {wr:>7.1f}% {pnl:>9.2f}% {verdict:>12}")

print("\n" + "="*80)
print("PARAMETER COMPARISON")
print("="*80)
for name, cfg in CONFIGS.items():
    sl = cfg['sl']
    tp = cfg['tp']
    rr = tp / sl if sl > 0 else 0
    print(f"{cfg['name']:<25}: RSI {cfg['rsi_long']}/{cfg['rsi_short']}, SL {sl}%, TP {tp}%, R:R {rr:.2f}:1, Safety: {'ON' if cfg['safety_low'] else 'OFF'}")

print("\n" + "="*80)
print(f"WINNER: {CONFIGS[best_name]['name']} with {best_pnl:.2f}% PnL")
print("="*80)

# Recommendations
print("\nRECOMMENDATIONS:")
print("-"*80)
if results['CURRENT']['pnl'] < 0:
    print("- CURRENT settings are LOSING money!")
    print(f"- Best performer: {CONFIGS[best_name]['name']}")
    if best_pnl > 0:
        cfg = CONFIGS[best_name]
        print(f"- Suggested changes:")
        print(f"    DEFAULT_STOP_LOSS_PCT = {cfg['sl']}")
        print(f"    DEFAULT_TAKE_PROFIT_PCT = {cfg['tp']}")
        print(f"    RSI_OVERSOLD = {cfg['rsi_long']}")
        print(f"    RSI_OVERBOUGHT = {cfg['rsi_short']}")
        if not cfg['safety_low']:
            print(f"    Remove RSI Safety Block (lines 253-260 in strategy.py)")
print("="*80)
