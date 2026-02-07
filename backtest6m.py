#!/usr/bin/env python3
"""
6-Month Backtest - Per-Coin Performance Analysis
Tests each coin to identify which to blacklist
"""
import sys
sys.path.insert(0, '/Users/ubl/trading-bot')

import ccxt
import pandas as pd
from datetime import datetime, timedelta
from strategies.strategy import MultiFactorStrategy, SignalType
from indicators.technical import TechnicalIndicators

# Config
DAYS_BACK = 180  # 6 months
SL_PCT = 0.8
TP_PCT = 1.6
LEVERAGE = 5
TIMEFRAME = '15m'

# All coins from your portfolio (dynamic_scanner.py)
COINS = [
    # Meme coins
    '1000BONKUSDT', '1000PEPEUSDT', 'WIFUSDT', 'DOGEUSDT', '1000SHIBUSDT', 'FLOKIUSDT',
    # Hot L1s
    'SUIUSDT', 'APTUSDT', 'SEIUSDT', 'TIAUSDT',
    # L2s
    'ARBUSDT', 'OPUSDT', 'STXUSDT',
    # AI/DeFi
    'INJUSDT', 'FETUSDT', 'RENDERUSDT',
    # Established volatile
    'SOLUSDT', 'AVAXUSDT', 'NEARUSDT',
    # High volume
    'HYPEUSDT', 'ADAUSDT', 'LINKUSDT',
    # More liquid
    'ZECUSDT', 'ENAUSDT', 'LTCUSDT',
    # User added
    'SENTUSDT', 'XRPUSDT', 'BNBUSDT',
]

def fetch_historical(exchange, symbol, days):
    """Fetch historical data in chunks"""
    all_data = []
    end_time = datetime.now()
    start_time = end_time - timedelta(days=days)
    
    current = start_time
    while current < end_time:
        try:
            since = int(current.timestamp() * 1000)
            ohlcv = exchange.fetch_ohlcv(symbol, TIMEFRAME, since=since, limit=1000)
            if not ohlcv:
                break
            all_data.extend(ohlcv)
            current = datetime.fromtimestamp(ohlcv[-1][0] / 1000) + timedelta(minutes=15)
        except Exception as e:
            print(f"  Error: {e}")
            break
    
    if not all_data:
        return None
    
    df = pd.DataFrame(all_data, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df.set_index('timestamp', inplace=True)
    df = df[~df.index.duplicated(keep='first')]
    return df

def simulate_trades(df, strategy, symbol):
    """Simulate trades using strategy signals"""
    trades = []
    position = None
    
    df = TechnicalIndicators.add_all_indicators(df)
    
    for i in range(100, len(df) - 50, 4):
        current_df = df.iloc[:i+1].copy()
        
        if position is None:
            signal = strategy.analyze(current_df, symbol)
            
            if signal and signal.signal_type != SignalType.NEUTRAL:
                position = {
                    'entry_idx': i,
                    'entry_price': current_df.iloc[-1]['close'],
                    'side': 'LONG' if signal.signal_type == SignalType.LONG else 'SHORT',
                    'sl': signal.stop_loss,
                    'tp': signal.take_profit
                }
        else:
            high = df.iloc[i]['high']
            low = df.iloc[i]['low']
            current_price = df.iloc[i]['close']
            
            exit_type = None
            exit_price = None
            
            if position['side'] == 'LONG':
                if low <= position['sl']:
                    exit_type = 'SL'
                    exit_price = position['sl']
                elif high >= position['tp']:
                    exit_type = 'TP'
                    exit_price = position['tp']
            else:
                if high >= position['sl']:
                    exit_type = 'SL'
                    exit_price = position['sl']
                elif low <= position['tp']:
                    exit_type = 'TP'
                    exit_price = position['tp']
            
            if not exit_type and (i - position['entry_idx']) > 96:
                exit_type = 'TIMEOUT'
                exit_price = current_price
            
            if exit_type:
                if position['side'] == 'LONG':
                    pnl_pct = ((exit_price - position['entry_price']) / position['entry_price']) * 100 * LEVERAGE
                else:
                    pnl_pct = ((position['entry_price'] - exit_price) / position['entry_price']) * 100 * LEVERAGE
                
                trades.append({
                    'side': position['side'],
                    'pnl_pct': pnl_pct,
                    'exit_type': exit_type
                })
                position = None
    
    return trades

def run():
    print("=" * 70)
    print(f"6-MONTH BACKTEST - Per Coin Analysis")
    print(f"SL: {SL_PCT}% | TP: {TP_PCT}% | Leverage: {LEVERAGE}x")
    print("=" * 70)
    print()
    
    exchange = ccxt.binance({'options': {'defaultType': 'future'}})
    strategy = MultiFactorStrategy()
    
    results = []
    
    for symbol in COINS:
        print(f"Testing {symbol}...", end=' ', flush=True)
        
        df = fetch_historical(exchange, symbol, DAYS_BACK)
        if df is None or len(df) < 500:
            print("insufficient data")
            continue
        
        trades = simulate_trades(df, strategy, symbol)
        
        if not trades:
            print("no trades")
            continue
        
        wins = len([t for t in trades if t['pnl_pct'] > 0])
        total = len(trades)
        win_rate = (wins / total) * 100 if total else 0
        total_pnl = sum(t['pnl_pct'] for t in trades)
        
        longs = [t for t in trades if t['side'] == 'LONG']
        shorts = [t for t in trades if t['side'] == 'SHORT']
        long_pnl = sum(t['pnl_pct'] for t in longs)
        short_pnl = sum(t['pnl_pct'] for t in shorts)
        
        results.append({
            'symbol': symbol,
            'trades': total,
            'wins': wins,
            'win_rate': win_rate,
            'total_pnl': total_pnl,
            'long_pnl': long_pnl,
            'short_pnl': short_pnl,
        })
        
        status = "✓" if total_pnl > 0 else "✗"
        print(f"{total} trades, {win_rate:.0f}% WR, PnL: {total_pnl:+.1f}% {status}")
    
    results.sort(key=lambda x: x['total_pnl'], reverse=True)
    
    print()
    print("=" * 70)
    print("RESULTS RANKED BY PROFITABILITY")
    print("=" * 70)
    print(f"{'Symbol':<15} {'Trades':>7} {'WinRate':>8} {'PnL':>10} {'Long':>10} {'Short':>10}")
    print("-" * 70)
    
    profitable = []
    unprofitable = []
    
    for r in results:
        pnl_str = f"{r['total_pnl']:+.1f}%"
        long_str = f"{r['long_pnl']:+.1f}%"
        short_str = f"{r['short_pnl']:+.1f}%"
        wr_str = f"{r['win_rate']:.0f}%"
        
        print(f"{r['symbol']:<15} {r['trades']:>7} {wr_str:>8} {pnl_str:>10} {long_str:>10} {short_str:>10}")
        
        if r['total_pnl'] > 0:
            profitable.append(r)
        else:
            unprofitable.append(r)
    
    print()
    print("=" * 70)
    print("SUMMARY")
    print("=" * 70)
    
    total_pnl_all = sum(r['total_pnl'] for r in results)
    total_trades_all = sum(r['trades'] for r in results)
    
    print(f"Coins Tested: {len(results)}")
    print(f"Profitable: {len(profitable)} | Unprofitable: {len(unprofitable)}")
    print(f"Total Trades: {total_trades_all}")
    print(f"Net PnL: {total_pnl_all:+.1f}%")
    print(f"Daily Avg: {total_pnl_all/DAYS_BACK:.2f}%/day")
    
    if profitable:
        profitable_pnl = sum(r['total_pnl'] for r in profitable)
        print(f"\nProfitable coins only: {profitable_pnl:+.1f}% ({profitable_pnl/DAYS_BACK:.2f}%/day)")
    
    print()
    print("=" * 70)
    print("BLACKLIST RECOMMENDATIONS")
    print("=" * 70)
    
    blacklist = [r['symbol'] for r in results if r['total_pnl'] < 0 or r['win_rate'] < 35]
    
    if blacklist:
        print("Add to BLACKLISTED_PAIRS in config/pairs.py:")
        print()
        for sym in blacklist:
            r = next(x for x in results if x['symbol'] == sym)
            print(f"    '{sym}',  # WR: {r['win_rate']:.0f}%, PnL: {r['total_pnl']:+.1f}%")
        
        blacklist_loss = sum(r['total_pnl'] for r in results if r['symbol'] in blacklist)
        print(f"\nBlacklisting removes: {blacklist_loss:+.1f}%")
        print(f"New projected PnL: {total_pnl_all - blacklist_loss:+.1f}%")
        print(f"New daily: {(total_pnl_all - blacklist_loss)/DAYS_BACK:.2f}%/day")

if __name__ == '__main__':
    import logging
    logging.disable(logging.INFO)
    run()
