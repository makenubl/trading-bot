#!/usr/bin/env python3
"""
STRATEGY COMPARISON: MultiFactorStrategy vs UltimateScalpStrategy
==================================================================
This script tests BOTH strategies to see which one actually performs better.

The current bot uses MultiFactorStrategy (35% win rate, relies on R:R).
scalp_ultimate.py claims 83-85% win rate with UltimateScalpStrategy.

Let's find out the truth!
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from binance.client import Client
from typing import Dict, List, Tuple
import time

# Import BOTH strategies
from strategies.strategy import MultiFactorStrategy, SignalType, TradingSignal
from strategies.scalp_ultimate import UltimateScalpStrategy, CONFIGS

# API for historical data only
from config import settings

client = Client(settings.BINANCE_API_KEY, settings.BINANCE_API_SECRET)

# Test configuration
TEST_COINS = ['BTCUSDT', 'ETHUSDT', 'XRPUSDT', 'SOLUSDT', 'DOGEUSDT', 
              'AVAXUSDT', 'ADAUSDT', 'LINKUSDT', 'DOTUSDT', 'BNBUSDT']
TEST_DAYS = 90
LEVERAGE = 5
POSITION_SIZE_PCT = 0.02

def fetch_data(symbol: str, days: int = 90) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Fetch both 15m and 1h data for a symbol"""
    end_time = datetime.now()
    start_time = end_time - timedelta(days=days)
    start_ms = int(start_time.timestamp() * 1000)
    end_ms = int(end_time.timestamp() * 1000)
    
    # Fetch 15-minute data (for MultiFactorStrategy)
    klines_15m = []
    current_start = start_ms
    while current_start < end_ms:
        batch = client.futures_klines(
            symbol=symbol, interval='15m',
            startTime=current_start, endTime=end_ms, limit=1500
        )
        if not batch:
            break
        klines_15m.extend(batch)
        current_start = int(batch[-1][0]) + 1
        time.sleep(0.1)
    
    # Fetch 1-hour data (for UltimateScalpStrategy)
    klines_1h = []
    current_start = start_ms
    while current_start < end_ms:
        batch = client.futures_klines(
            symbol=symbol, interval='1h',
            startTime=current_start, endTime=end_ms, limit=1500
        )
        if not batch:
            break
        klines_1h.extend(batch)
        current_start = int(batch[-1][0]) + 1
        time.sleep(0.1)
    
    def to_df(klines):
        df = pd.DataFrame(klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_volume', 'trades',
            'taker_buy_base', 'taker_buy_quote', 'ignore'
        ])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = df[col].astype(float)
        return df
    
    return to_df(klines_15m), to_df(klines_1h)


def add_indicators_multifactor(df: pd.DataFrame) -> pd.DataFrame:
    """Add indicators needed by MultiFactorStrategy"""
    from indicators.technical import TechnicalIndicators
    return TechnicalIndicators.add_all_indicators(df)


def simulate_multifactor(df: pd.DataFrame, symbol: str, sl_pct: float, tp_pct: float, 
                         min_strength: float) -> Dict:
    """Simulate MultiFactorStrategy"""
    strategy = MultiFactorStrategy()
    
    df = add_indicators_multifactor(df.copy())
    
    trades = []
    i = 50  # Start after enough data for indicators
    
    while i < len(df) - 1:
        window = df.iloc[:i+1].copy()
        
        try:
            signal = strategy.analyze(window, symbol)
        except Exception as e:
            i += 1
            continue
        
        if signal is None or signal.signal_type == SignalType.NEUTRAL:
            i += 1
            continue
        
        if signal.strength < min_strength:
            i += 1
            continue
        
        entry_price = signal.entry_price
        is_long = signal.signal_type == SignalType.LONG
        
        # Calculate SL/TP
        if is_long:
            sl_price = entry_price * (1 - sl_pct / 100)
            tp_price = entry_price * (1 + tp_pct / 100)
        else:
            sl_price = entry_price * (1 + sl_pct / 100)
            tp_price = entry_price * (1 - tp_pct / 100)
        
        # Simulate trade
        result = None
        exit_price = None
        exit_idx = i
        
        for j in range(i + 1, min(i + 96, len(df))):  # Max 24h hold (96 x 15m)
            high = df.iloc[j]['high']
            low = df.iloc[j]['low']
            
            if is_long:
                if low <= sl_price:
                    result = 'SL'
                    exit_price = sl_price
                    exit_idx = j
                    break
                elif high >= tp_price:
                    result = 'TP'
                    exit_price = tp_price
                    exit_idx = j
                    break
            else:
                if high >= sl_price:
                    result = 'SL'
                    exit_price = sl_price
                    exit_idx = j
                    break
                elif low <= tp_price:
                    result = 'TP'
                    exit_price = tp_price
                    exit_idx = j
                    break
        
        if result is None:
            exit_price = df.iloc[min(i + 95, len(df) - 1)]['close']
            if is_long:
                result = 'TP' if exit_price > entry_price else 'SL'
            else:
                result = 'TP' if exit_price < entry_price else 'SL'
            exit_idx = min(i + 95, len(df) - 1)
        
        # Calculate PnL
        if is_long:
            pnl_pct = ((exit_price - entry_price) / entry_price) * 100 * LEVERAGE
        else:
            pnl_pct = ((entry_price - exit_price) / entry_price) * 100 * LEVERAGE
        
        trades.append({
            'entry_time': df.iloc[i]['timestamp'],
            'exit_time': df.iloc[exit_idx]['timestamp'],
            'side': 'LONG' if is_long else 'SHORT',
            'entry': entry_price,
            'exit': exit_price,
            'result': result,
            'pnl_pct': pnl_pct,
            'strength': signal.strength
        })
        
        i = exit_idx + 1  # Skip to after trade closed
    
    return analyze_trades(trades, 'MultiFactorStrategy')


def simulate_ultimate_scalp(df: pd.DataFrame, symbol: str, config_name: str = 'SWING_1H') -> Dict:
    """Simulate UltimateScalpStrategy"""
    config = CONFIGS[config_name]
    strategy = UltimateScalpStrategy(config=config, use_news_filter=False)
    
    df = strategy.calculate_indicators(df.copy())
    
    trades = []
    i = 30
    
    while i < len(df) - 1:
        window = df.iloc[:i+1].copy()
        
        try:
            signal = strategy.generate_signal(window, symbol)
        except Exception as e:
            i += 1
            continue
        
        if signal is None:
            i += 1
            continue
        
        entry_price = signal.price
        is_long = signal.signal == 'LONG'
        
        tp_price, sl_price = strategy.calculate_tp_sl(entry_price, signal.signal)
        
        # Simulate trade
        result = None
        exit_price = None
        exit_idx = i
        
        for j in range(i + 1, min(i + 24, len(df))):  # Max 24h hold (24 x 1h)
            high = df.iloc[j]['high']
            low = df.iloc[j]['low']
            current_sl = sl_price
            
            # Apply trailing stop if applicable
            current_price = df.iloc[j]['close']
            new_sl = strategy.update_trailing_stop(entry_price, current_price, signal.signal, current_sl)
            if new_sl != current_sl:
                sl_price = new_sl
            
            if is_long:
                if low <= sl_price:
                    result = 'SL'
                    exit_price = sl_price
                    exit_idx = j
                    break
                elif high >= tp_price:
                    result = 'TP'
                    exit_price = tp_price
                    exit_idx = j
                    break
            else:
                if high >= sl_price:
                    result = 'SL'
                    exit_price = sl_price
                    exit_idx = j
                    break
                elif low <= tp_price:
                    result = 'TP'
                    exit_price = tp_price
                    exit_idx = j
                    break
        
        if result is None:
            exit_price = df.iloc[min(i + 23, len(df) - 1)]['close']
            if is_long:
                result = 'TP' if exit_price > entry_price else 'SL'
            else:
                result = 'TP' if exit_price < entry_price else 'SL'
            exit_idx = min(i + 23, len(df) - 1)
        
        # Calculate PnL with strategy's leverage
        if is_long:
            pnl_pct = ((exit_price - entry_price) / entry_price) * 100 * config.leverage
        else:
            pnl_pct = ((entry_price - exit_price) / entry_price) * 100 * config.leverage
        
        trades.append({
            'entry_time': df.iloc[i]['timestamp'],
            'exit_time': df.iloc[exit_idx]['timestamp'],
            'side': 'LONG' if is_long else 'SHORT',
            'entry': entry_price,
            'exit': exit_price,
            'result': result,
            'pnl_pct': pnl_pct,
            'score': signal.score
        })
        
        i = exit_idx + 1
    
    return analyze_trades(trades, f'UltimateScalp ({config_name})')


def analyze_trades(trades: List[Dict], strategy_name: str) -> Dict:
    """Analyze trade results"""
    if not trades:
        return {
            'strategy': strategy_name,
            'trades': 0,
            'win_rate': 0,
            'total_pnl': 0,
            'max_drawdown': 0,
            'max_consecutive_losses': 0
        }
    
    wins = sum(1 for t in trades if t['result'] == 'TP')
    total_pnl = sum(t['pnl_pct'] for t in trades)
    
    # Calculate drawdown
    cumulative = 0
    peak = 0
    max_dd = 0
    
    for t in trades:
        cumulative += t['pnl_pct']
        if cumulative > peak:
            peak = cumulative
        dd = peak - cumulative
        if dd > max_dd:
            max_dd = dd
    
    # Max consecutive losses
    max_consec = 0
    current_consec = 0
    for t in trades:
        if t['result'] == 'SL':
            current_consec += 1
            max_consec = max(max_consec, current_consec)
        else:
            current_consec = 0
    
    return {
        'strategy': strategy_name,
        'trades': len(trades),
        'wins': wins,
        'losses': len(trades) - wins,
        'win_rate': (wins / len(trades)) * 100 if trades else 0,
        'total_pnl': total_pnl,
        'max_drawdown': max_dd,
        'max_consecutive_losses': max_consec,
        'avg_pnl': total_pnl / len(trades) if trades else 0
    }


def main():
    print("=" * 100)
    print("STRATEGY COMPARISON: MultiFactorStrategy vs UltimateScalpStrategy")
    print("=" * 100)
    print(f"\nTest Period: {TEST_DAYS} days | Coins: {len(TEST_COINS)} | Leverage: {LEVERAGE}x")
    print("-" * 100)
    
    # MultiFactorStrategy configs to test
    mf_configs = [
        {'name': 'MF Current (SL1.8/TP3.6)', 'sl': 1.8, 'tp': 3.6, 'min_str': 0.45},
        {'name': 'MF Conservative (SL2.0/TP4.0)', 'sl': 2.0, 'tp': 4.0, 'min_str': 0.50},
        {'name': 'MF Aggressive (SL1.5/TP3.0)', 'sl': 1.5, 'tp': 3.0, 'min_str': 0.40},
    ]
    
    # UltimateScalp configs
    us_configs = ['SWING_1H', 'CONSERVATIVE']
    
    all_results = {cfg['name']: {'trades': 0, 'wins': 0, 'pnl': 0, 'dd': 0, 'consec': 0} for cfg in mf_configs}
    for cfg in us_configs:
        all_results[f'UltimateScalp_{cfg}'] = {'trades': 0, 'wins': 0, 'pnl': 0, 'dd': 0, 'consec': 0}
    
    for symbol in TEST_COINS:
        print(f"\n📊 Testing {symbol}...")
        
        try:
            df_15m, df_1h = fetch_data(symbol, TEST_DAYS)
            print(f"   Fetched {len(df_15m)} 15m candles, {len(df_1h)} 1h candles")
        except Exception as e:
            print(f"   ❌ Failed to fetch data: {e}")
            continue
        
        # Test MultiFactorStrategy configs
        for cfg in mf_configs:
            try:
                result = simulate_multifactor(df_15m, symbol, cfg['sl'], cfg['tp'], cfg['min_str'])
                all_results[cfg['name']]['trades'] += result['trades']
                all_results[cfg['name']]['wins'] += result.get('wins', 0)
                all_results[cfg['name']]['pnl'] += result['total_pnl']
                all_results[cfg['name']]['dd'] = max(all_results[cfg['name']]['dd'], result['max_drawdown'])
                all_results[cfg['name']]['consec'] = max(all_results[cfg['name']]['consec'], result['max_consecutive_losses'])
                print(f"   {cfg['name']}: {result['trades']} trades, WR={result['win_rate']:.1f}%, PnL={result['total_pnl']:.1f}%")
            except Exception as e:
                print(f"   ❌ {cfg['name']} error: {e}")
        
        # Test UltimateScalp configs
        for cfg_name in us_configs:
            try:
                result = simulate_ultimate_scalp(df_1h, symbol, cfg_name)
                key = f'UltimateScalp_{cfg_name}'
                all_results[key]['trades'] += result['trades']
                all_results[key]['wins'] += result.get('wins', 0)
                all_results[key]['pnl'] += result['total_pnl']
                all_results[key]['dd'] = max(all_results[key]['dd'], result['max_drawdown'])
                all_results[key]['consec'] = max(all_results[key]['consec'], result['max_consecutive_losses'])
                print(f"   UltimateScalp_{cfg_name}: {result['trades']} trades, WR={result['win_rate']:.1f}%, PnL={result['total_pnl']:.1f}%")
            except Exception as e:
                print(f"   ❌ UltimateScalp_{cfg_name} error: {e}")
    
    # Summary
    print("\n" + "=" * 100)
    print("AGGREGATE RESULTS")
    print("=" * 100)
    print(f"{'Strategy':<35} {'Trades':>8} {'Win Rate':>10} {'PnL':>12} {'MaxDD':>10} {'MaxLoss':>10}")
    print("-" * 100)
    
    sorted_results = sorted(all_results.items(), key=lambda x: x[1]['pnl'], reverse=True)
    
    for name, data in sorted_results:
        wr = (data['wins'] / data['trades'] * 100) if data['trades'] > 0 else 0
        pnl_str = f"+{data['pnl']:.1f}%" if data['pnl'] > 0 else f"{data['pnl']:.1f}%"
        status = "✅" if data['pnl'] > 0 else "❌"
        print(f"{name:<35} {data['trades']:>8} {wr:>9.1f}% {pnl_str:>12} {data['dd']:>9.1f}% {data['consec']:>10} {status}")
    
    print("\n" + "=" * 100)
    print("🏆 WINNER")
    print("=" * 100)
    
    if sorted_results:
        winner_name, winner_data = sorted_results[0]
        wr = (winner_data['wins'] / winner_data['trades'] * 100) if winner_data['trades'] > 0 else 0
        print(f"""
Strategy: {winner_name}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Total Trades: {winner_data['trades']}
Win Rate: {wr:.1f}%
Total PnL: {winner_data['pnl']:.1f}%
Max Drawdown: {winner_data['dd']:.1f}%
Max Consecutive Losses: {winner_data['consec']}
""")
        
        if 'UltimateScalp' in winner_name:
            print("""
💡 RECOMMENDATION: Switch to UltimateScalpStrategy!

To use this strategy, update main.py:
1. Import: from strategies.scalp_ultimate import UltimateScalpStrategy, CONFIGS
2. Initialize: self.strategy = UltimateScalpStrategy(CONFIGS['SWING_1H'])
""")
        else:
            print("""
💡 RECOMMENDATION: Keep MultiFactorStrategy with optimized settings.
""")
    
    print("=" * 100)


if __name__ == '__main__':
    main()
