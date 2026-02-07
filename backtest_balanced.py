"""
BALANCED AGGRESSIVE BACKTEST
=============================
Previous aggressive was too strict (0 trades)
Previous optimized: 0.43%/day (too loose)

Finding the sweet spot:
- 12x leverage (middle ground)
- 2.5% risk
- Relaxed but quality signals
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import ccxt
import warnings
warnings.filterwarnings('ignore')

COINS = [
    'APT/USDT',    # Best performer
    'BTC/USDT',
    'XRP/USDT',
    'AVAX/USDT',
    'NEAR/USDT',
    'DOT/USDT',
]

# BALANCED SETTINGS
LEVERAGE = 12
RISK_PCT = 2.5
MAX_HOLD = 10


def fetch_data(symbol: str, days: int = 180):
    try:
        exchange = ccxt.binance({'enableRateLimit': True})
        since = exchange.parse8601((datetime.now() - timedelta(days=days)).isoformat())
        ohlcv = exchange.fetch_ohlcv(symbol, '1h', since=since, limit=1000)
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        return df
    except Exception as e:
        print(f"Error: {e}")
        return None


def calc_indicators(df):
    df = df.copy()
    
    # RSI
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    df['rsi'] = 100 - (100 / (1 + gain / loss))
    
    # Bollinger Bands
    df['sma_20'] = df['close'].rolling(20).mean()
    df['std_20'] = df['close'].rolling(20).std()
    df['bb_upper'] = df['sma_20'] + 2 * df['std_20']
    df['bb_lower'] = df['sma_20'] - 2 * df['std_20']
    df['bb_pct'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
    
    # ATR
    tr = pd.concat([
        df['high'] - df['low'],
        abs(df['high'] - df['close'].shift()),
        abs(df['low'] - df['close'].shift())
    ], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    df['atr_pct'] = (df['atr'] / df['close']) * 100
    
    # ADX
    plus_dm = df['high'].diff().clip(lower=0)
    minus_dm = (-df['low'].diff()).clip(lower=0)
    df['adx'] = (100 * abs(plus_dm.rolling(14).mean() - minus_dm.rolling(14).mean()) / 
                 (plus_dm.rolling(14).mean() + minus_dm.rolling(14).mean() + 0.0001)).rolling(14).mean()
    
    # MACD
    df['macd'] = df['close'].ewm(span=12).mean() - df['close'].ewm(span=26).mean()
    df['macd_signal'] = df['macd'].ewm(span=9).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    
    return df


def get_signal(row, prev):
    """Balanced Mean Reversion - not too strict, not too loose"""
    
    # Only LOW_VOL (ATR < 2% - slightly relaxed from 1.5%)
    if row['atr_pct'] >= 2.0:
        return None, 0
    
    # Ranging market (ADX < 30 - relaxed from 25)
    if row['adx'] > 30:
        return None, 0
    
    # LONG: Oversold bounce
    if (row['bb_pct'] < 0.15 and           # Near lower BB
        row['rsi'] < 35 and                # RSI oversold
        row['rsi'] > prev['rsi'] and       # Bouncing up
        row['close'] > prev['close']):     # Price confirming
        
        # Extra confirmation (at least 1 of these)
        confirmations = 0
        if row['macd_hist'] > prev['macd_hist']:
            confirmations += 1
        if row['bb_pct'] < 0.10:
            confirmations += 1
        if row['rsi'] < 30:
            confirmations += 1
        
        if confirmations >= 1:
            return 'LONG', 80
    
    # SHORT: Overbought drop
    if (row['bb_pct'] > 0.85 and           # Near upper BB
        row['rsi'] > 65 and                # RSI overbought
        row['rsi'] < prev['rsi'] and       # Dropping
        row['close'] < prev['close']):     # Price confirming
        
        confirmations = 0
        if row['macd_hist'] < prev['macd_hist']:
            confirmations += 1
        if row['bb_pct'] > 0.90:
            confirmations += 1
        if row['rsi'] > 70:
            confirmations += 1
        
        if confirmations >= 1:
            return 'SHORT', 80
    
    return None, 0


def backtest(symbol: str, days: int = 180):
    print(f"   Fetching {symbol}...", end=" ")
    df = fetch_data(symbol, days)
    
    if df is None or len(df) < 100:
        print("No data")
        return None
    
    print(f"{len(df)} candles")
    df = calc_indicators(df).dropna()
    
    capital = 1000
    position = None
    trades = []
    cooldown = 0
    
    for i in range(50, len(df)):
        row = df.iloc[i]
        prev = df.iloc[i-1]
        
        if cooldown > 0:
            cooldown -= 1
            continue
        
        # Exit check
        if position:
            if position['dir'] == 'LONG':
                pnl_pct = (row['close'] - position['entry']) / position['entry'] * 100 * LEVERAGE
            else:
                pnl_pct = (position['entry'] - row['close']) / position['entry'] * 100 * LEVERAGE
            
            # Dynamic TP/SL
            tp = row['atr_pct'] * 2.0
            sl = row['atr_pct'] * 1.0
            
            exit_trade = False
            if pnl_pct >= tp:
                exit_trade = True
            elif pnl_pct <= -sl:
                exit_trade = True
            elif position['bars'] > MAX_HOLD:
                exit_trade = True
            
            if exit_trade:
                trade_pnl = capital * (RISK_PCT / 100) * (pnl_pct / max(sl, 0.5))
                capital += trade_pnl
                trades.append({'pnl': trade_pnl, 'pnl_pct': pnl_pct})
                position = None
                cooldown = 2
            else:
                position['bars'] += 1
            continue
        
        # Entry
        direction, score = get_signal(row, prev)
        if direction and score >= 70:
            position = {'entry': row['close'], 'dir': direction, 'bars': 0}
    
    if not trades:
        return {'symbol': symbol, 'trades': 0, 'pnl': 0, 'daily': 0, 'wr': 0}
    
    wins = sum(1 for t in trades if t['pnl'] > 0)
    pnl = (capital - 1000) / 1000 * 100
    
    return {
        'symbol': symbol,
        'trades': len(trades),
        'wins': wins,
        'wr': wins / len(trades) * 100,
        'pnl': pnl,
        'daily': pnl / days,
        'final': capital,
    }


def main():
    print("=" * 70)
    print("⚖️ BALANCED AGGRESSIVE BACKTEST")
    print("=" * 70)
    print(f"""
Settings (balanced):
  Leverage: {LEVERAGE}x
  Risk/trade: {RISK_PCT}%
  Max hold: {MAX_HOLD}h
  ATR threshold: < 2% (relaxed)
  ADX threshold: < 30 (relaxed)
""")
    print("=" * 70)
    
    results = []
    for coin in COINS:
        r = backtest(coin)
        if r:
            results.append(r)
            if r['trades'] > 0:
                e = "✅" if r['pnl'] > 0 else "❌"
                print(f"   {e} {coin}: {r['pnl']:+.1f}% | {r['daily']:.2f}%/day | WR:{r['wr']:.0f}% | {r['trades']} trades")
            else:
                print(f"   ⚠️ {coin}: No trades")
    
    valid = [r for r in results if r['trades'] > 0]
    
    if not valid:
        print("\n⚠️ No trades - trying with even looser signals...")
        return
    
    # Summary
    print("\n" + "=" * 70)
    total = sum(r['pnl'] for r in valid)
    avg_daily = total / 180
    total_trades = sum(r['trades'] for r in valid)
    avg_wr = sum(r['wr'] * r['trades'] for r in valid) / total_trades
    
    print(f"📊 RESULTS:")
    print(f"   Profitable coins: {len([r for r in valid if r['pnl'] > 0])}/{len(valid)}")
    print(f"   Total trades: {total_trades}")
    print(f"   Avg Win Rate: {avg_wr:.0f}%")
    print(f"   Total PnL: {total:+.1f}%")
    print(f"   Daily return: {avg_daily:.2f}%")
    print(f"   Target: 1.00%/day")
    
    if avg_daily >= 1.0:
        print(f"\n🎉 TARGET ACHIEVED!")
    elif avg_daily >= 0.5:
        print(f"\n✅ Good progress! {avg_daily:.2f}%/day = {avg_daily*365:.0f}%/year")
        print(f"   Gap to 1%: {1.0 - avg_daily:.2f}%/day")
    else:
        print(f"\n   Gap: {1.0 - avg_daily:.2f}%/day")
    
    # With $40
    print("\n" + "=" * 70)
    print("💰 WITH $40 CAPITAL:")
    print("=" * 70)
    
    monthly = avg_daily * 30
    yearly = ((1 + avg_daily/100) ** 365 - 1) * 100
    
    print(f"""
Daily: {avg_daily:.2f}%
Monthly: {monthly:.1f}%  
Yearly (compounded): {yearly:.0f}%

$40 → ${40 * (1 + avg_daily/100)**30:.0f} (1 month)
$40 → ${40 * (1 + avg_daily/100)**180:.0f} (6 months)
$40 → ${40 * (1 + avg_daily/100)**365:.0f} (1 year)
""")
    
    # Comparison table
    print("=" * 70)
    print("📈 PROGRESS SUMMARY:")
    print("=" * 70)
    print("""
Version              Daily     6-Month    Yearly
─────────────────────────────────────────────────
Original (broken)    LOSING    -41%       LOSS
First fix            0.16%     +29%       ~70%
Optimized v1         0.24%     +42%       ~140%
Optimized v2         0.43%     +77%       ~374%
Current              {:.2f}%     {:+.0f}%       ~{:.0f}%
Target               1.00%     +180%      ~3600%
""".format(avg_daily, total, yearly))


if __name__ == '__main__':
    main()
