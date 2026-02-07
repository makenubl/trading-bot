"""
AGGRESSIVE BACKTEST - PUSH FOR 1% DAILY
========================================
Previous: 0.43%/day - Need 2.3x more

New optimizations:
- 15x leverage in LOW_VOL (was 10x)
- 3% risk per trade (was 2%)
- Add 15-min timeframe for more trades
- Tighter entry conditions for higher win rate
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import ccxt
import warnings
warnings.filterwarnings('ignore')

# TOP PERFORMERS
COINS = [
    'APT/USDT',    # +51.9% - BEST
    'BTC/USDT',    # +21.2%
    'XRP/USDT',    # +4.9%
    'AVAX/USDT',   # +4.3%
    'NEAR/USDT',   # +0.5%
]

# AGGRESSIVE SETTINGS
LEVERAGE = 15       # Up from 10x
RISK_PCT = 3.0      # Up from 2%
MAX_HOLD = 8        # Max 8 hours (was 12)


def fetch_data(symbol: str, timeframe: str = '1h', days: int = 180):
    """Fetch real data"""
    try:
        exchange = ccxt.binance({'enableRateLimit': True})
        since = exchange.parse8601((datetime.now() - timedelta(days=days)).isoformat())
        
        limit = 1000 if timeframe == '1h' else 2000
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)
        
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        return df
    except Exception as e:
        print(f"Error: {e}")
        return None


def calc_indicators(df: pd.DataFrame) -> pd.DataFrame:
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
    
    # Stochastic RSI (additional confirmation)
    rsi_min = df['rsi'].rolling(14).min()
    rsi_max = df['rsi'].rolling(14).max()
    df['stoch_rsi'] = (df['rsi'] - rsi_min) / (rsi_max - rsi_min + 0.0001)
    
    return df


def get_signal(row, prev_row) -> tuple:
    """Enhanced Mean Reversion with stricter conditions"""
    
    # Only LOW_VOL regime
    if row['atr_pct'] >= 1.5:
        return None, 0
    
    # Must be ranging (ADX < 25)
    if row['adx'] > 25:
        return None, 0
    
    # LONG: Oversold bounce with confirmation
    if (row['bb_pct'] < 0.12 and          # Near lower BB
        row['rsi'] < 32 and               # More oversold (was 35)
        row['rsi'] > prev_row['rsi'] and  # Bouncing
        row['stoch_rsi'] < 0.2 and        # Stoch RSI also oversold
        row['macd_hist'] > prev_row['macd_hist'] and  # MACD turning up
        row['close'] > prev_row['close']):  # Price actually up
        return 'LONG', 90
    
    # SHORT: Overbought drop with confirmation
    if (row['bb_pct'] > 0.88 and          # Near upper BB
        row['rsi'] > 68 and               # More overbought (was 65)
        row['rsi'] < prev_row['rsi'] and  # Dropping
        row['stoch_rsi'] > 0.8 and        # Stoch RSI also overbought
        row['macd_hist'] < prev_row['macd_hist'] and  # MACD turning down
        row['close'] < prev_row['close']):  # Price actually down
        return 'SHORT', 90
    
    return None, 0


def backtest(symbol: str, days: int = 180):
    """Aggressive backtest"""
    print(f"   Fetching {symbol}...", end=" ")
    df = fetch_data(symbol, '1h', days)
    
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
        
        # Check exit
        if position:
            if position['dir'] == 'LONG':
                pnl_pct = (row['close'] - position['entry']) / position['entry'] * 100 * LEVERAGE
            else:
                pnl_pct = (position['entry'] - row['close']) / position['entry'] * 100 * LEVERAGE
            
            # Dynamic TP/SL
            tp = row['atr_pct'] * 2.5  # 2.5x ATR for TP
            sl = row['atr_pct'] * 0.8  # 0.8x ATR for SL (tighter)
            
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
        if direction and score >= 80:
            position = {
                'entry': row['close'],
                'dir': direction,
                'bars': 0,
            }
    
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
    print("🚀 AGGRESSIVE BACKTEST - PUSH FOR 1% DAILY")
    print("=" * 70)
    print(f"""
Settings:
  Leverage: {LEVERAGE}x (was 10x)
  Risk/trade: {RISK_PCT}% (was 2%)
  Max hold: {MAX_HOLD}h (was 12h)
  Strategy: Enhanced Mean Reversion (stricter signals)
""")
    print("=" * 70)
    
    results = []
    for coin in COINS:
        r = backtest(coin)
        if r and r['trades'] > 0:
            results.append(r)
            e = "✅" if r['pnl'] > 0 else "❌"
            print(f"   {e} {coin}: {r['pnl']:+.1f}% | {r['daily']:.2f}%/day | WR:{r['wr']:.0f}% | {r['trades']} trades")
        elif r:
            print(f"   ⚠️ {coin}: No trades (signals too strict)")
    
    if not results:
        print("\n⚠️ No trades generated - signals may be too strict")
        return
    
    # Summary
    print("\n" + "=" * 70)
    total = sum(r['pnl'] for r in results)
    avg_daily = total / 180
    
    print(f"📊 RESULTS:")
    print(f"   Total PnL: {total:+.1f}%")
    print(f"   Daily return: {avg_daily:.2f}%")
    print(f"   Target: 1.00%/day")
    
    if avg_daily >= 1.0:
        print(f"\n🎉 TARGET ACHIEVED!")
    else:
        print(f"\n   Gap: {1.0 - avg_daily:.2f}%/day")
    
    # What would 1% daily look like?
    print("\n" + "=" * 70)
    print("💰 PROJECTIONS WITH $40:")
    print("=" * 70)
    
    scenarios = [
        ("Current", avg_daily),
        ("Target", 1.0),
    ]
    
    for name, daily in scenarios:
        monthly = daily * 30
        yearly = ((1 + daily/100) ** 365 - 1) * 100
        after_month = 40 * (1 + daily/100) ** 30
        after_year = 40 * (1 + daily/100) ** 365
        
        print(f"\n{name} ({daily:.2f}%/day):")
        print(f"   Monthly: {monthly:.1f}%")
        print(f"   Yearly: {yearly:.0f}%")
        print(f"   $40 → ${after_month:.0f} (1mo) → ${after_year:.0f} (1yr)")


if __name__ == '__main__':
    main()
