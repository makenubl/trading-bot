#!/usr/bin/env python3
"""
TRADE REPLAY — Test different SL/TP/BE settings on actual live trades.

For each historical trade, fetches 1-minute candle data from Binance
and simulates what would have happened with different parameters.

Compares:
  - ACTUAL: What really happened (from trade history)
  - v2.4.0: Current settings (SL 1.5%, TP 4.0%, BE 2.0%)
  - OPTIMAL: Best settings from optimizer (SL 0.8%, TP 6.0%, BE OFF)
"""

import json
import time
from datetime import datetime, timedelta
from binance.client import Client
from config import settings
import pandas as pd

# ─── Binance client ──────────────────────────────────────────────────────────
client = Client(settings.BINANCE_API_KEY, settings.BINANCE_API_SECRET)

# ─── Load trade history ──────────────────────────────────────────────────────
with open('data/risk_state.json', 'r') as f:
    data = json.load(f)

trades = data['trade_history']
print(f"📂 Loaded {len(trades)} live trades")

# ─── Parameter sets to test ──────────────────────────────────────────────────
CONFIGS = {
    'ACTUAL': None,  # Use real exit price
    'v2.4.0': {
        'SL': 1.5,
        'TP': 4.0,
        'BE_ACTIVATION': 2.0,
        'BE_BUFFER': 0.1,
        'LEVERAGE': 5,
    },
    'OPTIMAL': {
        'SL': 0.8,
        'TP': 6.0,
        'BE_ACTIVATION': 0.0,   # OFF
        'BE_BUFFER': 0.1,
        'LEVERAGE': 5,
    },
    'BALANCED': {
        'SL': 1.0,
        'TP': 6.0,
        'BE_ACTIVATION': 3.0,
        'BE_BUFFER': 0.1,
        'LEVERAGE': 5,
    },
    'v2.6.0': {
        'SL': 0.8,
        'TP': 6.0,
        'BE_ACTIVATION': 0.0,   # OFF
        'BE_BUFFER': 0.1,
        'LEVERAGE': 5,
    },
}

# Maximum candles to fetch per trade (up to 24h of 1m candles)
MAX_CANDLES = 1440  # 24 hours


def simulate_trade(entry_price, side, candles_df, config):
    """
    Simulate a trade from entry using 1-minute candles.
    
    Returns: (exit_price, exit_reason, exit_time, pnl_pct)
    """
    sl_pct = config['SL']
    tp_pct = config['TP']
    be_activation = config['BE_ACTIVATION']
    be_buffer = config['BE_BUFFER']
    leverage = config['LEVERAGE']
    
    be_active = False
    stop_price = None
    
    if side == 'SHORT':
        sl_price = entry_price * (1 + sl_pct / 100)
        tp_price = entry_price * (1 - tp_pct / 100)
        be_trigger = entry_price * (1 - be_activation / 100) if be_activation > 0 else None
    else:  # LONG
        sl_price = entry_price * (1 - sl_pct / 100)
        tp_price = entry_price * (1 + tp_pct / 100)
        be_trigger = entry_price * (1 + be_activation / 100) if be_activation > 0 else None
    
    stop_price = sl_price
    
    for _, candle in candles_df.iterrows():
        high = candle['high']
        low = candle['low']
        ts = candle['timestamp']
        
        if side == 'SHORT':
            # Check breakeven activation
            if be_trigger and not be_active and low <= be_trigger:
                be_active = True
                stop_price = entry_price * (1 - be_buffer / 100)  # Lock in tiny profit
            
            # Check SL/BE hit (high goes above stop)
            if high >= stop_price:
                exit_price = stop_price
                reason = 'BE' if be_active else 'SL'
                pnl_pct = ((entry_price - exit_price) / entry_price) * leverage * 100
                return exit_price, reason, ts, pnl_pct
            
            # Check TP hit (low goes below TP)
            if low <= tp_price:
                exit_price = tp_price
                pnl_pct = ((entry_price - exit_price) / entry_price) * leverage * 100
                return exit_price, 'TP', ts, pnl_pct
        
        else:  # LONG
            # Check breakeven activation
            if be_trigger and not be_active and high >= be_trigger:
                be_active = True
                stop_price = entry_price * (1 + be_buffer / 100)
            
            # Check SL/BE hit (low goes below stop)
            if low <= stop_price:
                exit_price = stop_price
                reason = 'BE' if be_active else 'SL'
                pnl_pct = ((exit_price - entry_price) / entry_price) * leverage * 100
                return exit_price, reason, ts, pnl_pct
            
            # Check TP hit (high goes above TP)
            if high >= tp_price:
                exit_price = tp_price
                pnl_pct = ((exit_price - entry_price) / entry_price) * leverage * 100
                return exit_price, 'TP', ts, pnl_pct
    
    # Still open after all candles — use last close as exit
    last_close = candles_df.iloc[-1]['close']
    if side == 'SHORT':
        pnl_pct = ((entry_price - last_close) / entry_price) * leverage * 100
    else:
        pnl_pct = ((last_close - entry_price) / entry_price) * leverage * 100
    
    return last_close, 'TIMEOUT', candles_df.iloc[-1]['timestamp'], pnl_pct


def fetch_candles(symbol, start_time, hours=8):
    """Fetch 1-minute candles from Binance Futures."""
    start_ms = int(start_time.timestamp() * 1000)
    end_ms = int((start_time + timedelta(hours=hours)).timestamp() * 1000)
    
    all_candles = []
    current_start = start_ms
    
    while current_start < end_ms:
        try:
            klines = client.futures_klines(
                symbol=symbol,
                interval='1m',
                startTime=current_start,
                endTime=end_ms,
                limit=1000
            )
            if not klines:
                break
            
            all_candles.extend(klines)
            current_start = klines[-1][0] + 60000  # Next minute
            time.sleep(0.2)
            
        except Exception as e:
            print(f"    ⚠️ API error for {symbol}: {e}")
            time.sleep(1)
            break
    
    if not all_candles:
        return None
    
    df = pd.DataFrame(all_candles, columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume',
        'close_time', 'quote_volume', 'trades', 'taker_buy_base',
        'taker_buy_quote', 'ignore'
    ])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    for col in ['open', 'high', 'low', 'close']:
        df[col] = df[col].astype(float)
    
    return df


# ─── MAIN REPLAY ─────────────────────────────────────────────────────────────

print()
print("=" * 120)
print("  TRADE REPLAY — Testing optimal settings on real trades")
print("=" * 120)

# Track results per config
results = {name: {'pnl_list': [], 'exits': {'SL': 0, 'TP': 0, 'BE': 0, 'TIMEOUT': 0}} 
           for name in CONFIGS if name != 'ACTUAL'}
results['ACTUAL'] = {'pnl_list': [], 'exits': {'WIN': 0, 'LOSS': 0, 'BE': 0}}

# v2.6.0 entry filters — these trades would have been SKIPPED
V260_BAD_HOURS = [0, 3, 4, 6, 20, 21]
V260_BAD_DAYS = [0, 2, 4, 6]  # Mon, Wed, Fri, Sun
V260_BLACKLIST = ['OPUSDT', 'AAVEUSDT', 'TRXUSDT', '1000BONKUSDT',
                  '1000SHIBUSDT', 'STXUSDT', 'LINKUSDT', 'ADAUSDT', 'INJUSDT',
                  'TIAUSDT', 'SENTUSDT', 'BTCUSDT', 'ETHUSDT',
                  'ENAUSDT', 'SUIUSDT', 'FETUSDT', 'SEIUSDT']
v260_skipped = 0

# Track per-trade comparison
trade_details = []

for i, trade in enumerate(trades):
    symbol = trade['symbol']
    side = trade['side']
    entry_price = trade['entry_price']
    actual_exit = trade['exit_price']
    actual_pnl = trade['pnl']
    actual_pnl_pct = trade['pnl_pct']
    qty = trade['quantity']
    opened_at = datetime.fromisoformat(trade['opened_at'])
    closed_at = datetime.fromisoformat(trade['closed_at'])
    duration_min = (closed_at - opened_at).total_seconds() / 60
    
    # Position value for PnL calculation
    position_value = qty * entry_price
    
    print(f"\n  Trade #{i+1:3d} | {symbol:18s} | {side:5s} | Entry ${entry_price:.6f} | Pos ${position_value:.2f}")
    
    # ACTUAL result
    results['ACTUAL']['pnl_list'].append(actual_pnl)
    if actual_pnl > 0.01:
        results['ACTUAL']['exits']['WIN'] += 1
    elif actual_pnl < -0.01:
        results['ACTUAL']['exits']['LOSS'] += 1
    else:
        results['ACTUAL']['exits']['BE'] += 1
    
    actual_str = f"${actual_pnl:+.4f} ({actual_pnl_pct:+.2f}%) [{duration_min:.1f}m]"
    print(f"    ACTUAL:   {actual_str}")
    
    # Fetch 1-minute candles (up to 8 hours from entry)
    candles = fetch_candles(symbol, opened_at, hours=8)
    
    if candles is None or len(candles) < 2:
        print(f"    ⚠️ Could not fetch candles for {symbol}, skipping simulations")
        for config_name in CONFIGS:
            if config_name != 'ACTUAL':
                # Use actual result as fallback
                results[config_name]['pnl_list'].append(actual_pnl)
        continue
    
    # Filter to candles AFTER entry
    entry_candles = candles[candles['timestamp'] >= opened_at].copy()
    if len(entry_candles) < 1:
        entry_candles = candles.copy()
    
    trade_row = {
        'trade_num': i + 1,
        'symbol': symbol,
        'side': side,
        'entry_price': entry_price,
        'position_value': position_value,
        'ACTUAL_pnl': actual_pnl,
        'ACTUAL_pnl_pct': actual_pnl_pct,
    }
    
    # Simulate each config
    for config_name, config in CONFIGS.items():
        if config_name == 'ACTUAL':
            continue
        
        # v2.6.0 entry filters: skip trades that would not have been opened
        if config_name == 'v2.6.0':
            entry_hour = opened_at.hour
            entry_dow = opened_at.weekday()
            if entry_hour in V260_BAD_HOURS or entry_dow in V260_BAD_DAYS or symbol in V260_BLACKLIST:
                v260_skipped += 1
                reason_skip = 'HOUR' if entry_hour in V260_BAD_HOURS else ('DAY' if entry_dow in V260_BAD_DAYS else 'BLACKLIST')
                print(f"    {'v2.6.0':10s}: SKIPPED ({reason_skip}: h={entry_hour} d={entry_dow} {symbol})")
                trade_row['v2.6.0_pnl'] = 0.0
                trade_row['v2.6.0_pnl_pct'] = 0.0
                trade_row['v2.6.0_reason'] = f'SKIP_{reason_skip}'
                continue
        
        exit_price, reason, exit_time, pnl_pct = simulate_trade(
            entry_price, side, entry_candles, config
        )
        
        # Calculate dollar PnL using same position size as actual trade
        if side == 'SHORT':
            sim_pnl = qty * (entry_price - exit_price)
        else:
            sim_pnl = qty * (exit_price - entry_price)
        
        results[config_name]['pnl_list'].append(sim_pnl)
        results[config_name]['exits'][reason] += 1
        
        if exit_time is not None and hasattr(exit_time, 'strftime'):
            sim_duration = (exit_time - opened_at).total_seconds() / 60
            dur_str = f"{sim_duration:.1f}m"
        else:
            dur_str = "?"
        
        marker = "🟢" if sim_pnl > actual_pnl + 0.01 else ("🔴" if sim_pnl < actual_pnl - 0.01 else "⚪")
        print(f"    {config_name:10s}: ${sim_pnl:+.4f} ({pnl_pct:+.2f}%) {reason:2s} [{dur_str}] {marker}")
        
        trade_row[f'{config_name}_pnl'] = sim_pnl
        trade_row[f'{config_name}_pnl_pct'] = pnl_pct
        trade_row[f'{config_name}_reason'] = reason
    
    trade_details.append(trade_row)
    
    # Rate limit
    time.sleep(0.3)

# ─── SUMMARY ─────────────────────────────────────────────────────────────────

print("\n")
print("=" * 120)
print("  📊 REPLAY SUMMARY — 100 Live Trades")
print("=" * 120)

print(f"\n  {'CONFIG':<12} | {'Total PnL':>12} | {'Avg/Trade':>10} | {'Win Rate':>10} | {'Wins':>5} | {'Losses':>6} | {'TP':>4} | {'SL':>4} | {'BE':>4} | {'Timeout':>7}")
print(f"  {'─'*12}─┼─{'─'*12}─┼─{'─'*10}─┼─{'─'*10}─┼─{'─'*5}─┼─{'─'*6}─┼─{'─'*4}─┼─{'─'*4}─┼─{'─'*4}─┼─{'─'*7}")

for config_name in ['ACTUAL', 'v2.4.0', 'OPTIMAL', 'BALANCED', 'v2.6.0']:
    pnls = results[config_name]['pnl_list']
    total = sum(pnls)
    avg = total / len(pnls) if pnls else 0
    wins = sum(1 for p in pnls if p > 0.01)
    losses = sum(1 for p in pnls if p < -0.01)
    wr = wins / len(pnls) * 100 if pnls else 0
    exits = results[config_name]['exits']
    
    if config_name == 'ACTUAL':
        print(f"  {config_name:<12} | ${total:>+10.2f} | ${avg:>+8.4f} | {wr:>8.1f}% | {wins:>5d} | {losses:>6d} | {'—':>4s} | {'—':>4s} | {exits.get('BE',0):>4d} | {'—':>7s}")
    else:
        print(f"  {config_name:<12} | ${total:>+10.2f} | ${avg:>+8.4f} | {wr:>8.1f}% | {wins:>5d} | {losses:>6d} | {exits['TP']:>4d} | {exits['SL']:>4d} | {exits['BE']:>4d} | {exits['TIMEOUT']:>7d}")

# Delta comparison
print(f"\n  Improvement over ACTUAL:")
actual_total = sum(results['ACTUAL']['pnl_list'])
for config_name in ['v2.4.0', 'OPTIMAL', 'BALANCED', 'v2.6.0']:
    sim_total = sum(results[config_name]['pnl_list'])
    delta = sim_total - actual_total
    marker = "🟢" if delta > 0 else "🔴"
    print(f"    {marker} {config_name:<12}: {'+' if delta >= 0 else ''}${delta:.2f}")

# Per-trade breakdown: biggest differences
print(f"\n  TOP 10 trades where OPTIMAL beats ACTUAL:")
diffs = [(d['trade_num'], d['symbol'], d['side'], d.get('OPTIMAL_pnl', 0) - d['ACTUAL_pnl'], d['ACTUAL_pnl'], d.get('OPTIMAL_pnl', 0), d.get('OPTIMAL_reason', '?'))
         for d in trade_details]
diffs.sort(key=lambda x: x[3], reverse=True)

for rank, (num, sym, side, diff, act_pnl, opt_pnl, reason) in enumerate(diffs[:10], 1):
    print(f"    #{num:3d} {sym:18s} {side:5s} | Actual ${act_pnl:+.4f} → Optimal ${opt_pnl:+.4f} ({reason}) | Δ${diff:+.4f}")

print(f"\n  TOP 10 trades where OPTIMAL is WORSE:")
for rank, (num, sym, side, diff, act_pnl, opt_pnl, reason) in enumerate(diffs[-10:], 1):
    print(f"    #{num:3d} {sym:18s} {side:5s} | Actual ${act_pnl:+.4f} → Optimal ${opt_pnl:+.4f} ({reason}) | Δ${diff:+.4f}")

# Save results
output = {
    'summary': {},
    'trade_details': trade_details
}
for config_name in results:
    pnls = results[config_name]['pnl_list']
    output['summary'][config_name] = {
        'total_pnl': sum(pnls),
        'avg_pnl': sum(pnls)/len(pnls) if pnls else 0,
        'trades': len(pnls),
        'wins': sum(1 for p in pnls if p > 0.01),
        'losses': sum(1 for p in pnls if p < -0.01),
        'win_rate': sum(1 for p in pnls if p > 0.01) / len(pnls) * 100 if pnls else 0,
        'exits': results[config_name]['exits']
    }

with open('replay_results.json', 'w') as f:
    json.dump(output, f, indent=2, default=str)

print(f"\n  💾 Detailed results saved to replay_results.json")
print("=" * 120)
