#!/usr/bin/env python3
"""
Scalper v3.0 Backtest — MR-Only Engine on 1m Candle Data
==========================================================
Uses the ACTUAL v3.0 strategy code (scalper_strategy.py) for backtesting.
Downloads 30 days of 1m candle data (with taker_buy_base for order flow).

Tests v3.0 MR-only strategy with time-of-day filtering.

Usage:
  python test_scalper_backtest.py              # Download data + run backtest
  python test_scalper_backtest.py --skip-dl    # Skip download, use cached
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta, timezone
from binance.client import Client
from dotenv import load_dotenv
import time as _time
import json
from dataclasses import dataclass
from typing import Optional, List, Dict, Tuple

# Import actual v3.0 strategy
from scalper.scalper_strategy import (
    add_scalper_indicators, add_5m_indicators,
    generate_scalp_signal, ScalpSignal,
    _mean_reversion_signal
)
from scalper import scalper_config as cfg

load_dotenv()

# =============================================================================
# CONFIG
# =============================================================================
CACHE_DIR = os.path.join(os.path.dirname(__file__), 'data', 'cache')
DOWNLOAD_DAYS = 30  # 30 days of 1m = 43,200 candles per coin

SCALPER_COINS = cfg.SCALPER_COINS
VOLATILE_COINS = cfg.VOLATILE_COINS

# Backtest params (use cfg for strategy, but can override sizing for backtest)
STARTING_CAPITAL = 100.0
MAX_OPEN_POSITIONS = 2          # Allow 2 for backtest diversity
MAX_HOLD_CANDLES = cfg.MAX_HOLD_MINUTES  # 10 minutes = 10 candles
TRADE_COOLDOWN = 60             # 60 candles = 60 min between trades on same coin


# =============================================================================
# DATA DOWNLOAD
# =============================================================================
def download_1m_data(coins, days=DOWNLOAD_DAYS):
    """Download 1m + 5m data with taker_buy_base column."""
    client = Client(os.getenv('BINANCE_API_KEY', ''), os.getenv('BINANCE_API_SECRET', ''))
    os.makedirs(CACHE_DIR, exist_ok=True)

    for symbol in coins:
        for tf, interval in [('1m', '1m'), ('5m', '5m')]:
            cache_file = os.path.join(CACHE_DIR, f'{symbol}_{tf}_scalper.parquet')
            if os.path.exists(cache_file):
                df_check = pd.read_parquet(cache_file)
                age = (datetime.now() - df_check.index[-1].to_pydatetime().replace(tzinfo=None))
                if age.total_seconds() < 86400 and 'taker_buy_base' in df_check.columns:
                    print(f"  ✅ {symbol} {tf}: {len(df_check)} rows (cached, {age.total_seconds()/3600:.0f}h old)")
                    continue

            print(f"  📥 {symbol} {tf}...", end='', flush=True)
            all_klines = []
            start_time = int((datetime.now() - timedelta(days=days + 2)).timestamp() * 1000)
            end_time = int(datetime.now().timestamp() * 1000)
            current_start = start_time

            while current_start < end_time:
                for attempt in range(5):
                    try:
                        _time.sleep(0.15)
                        klines = client.futures_klines(
                            symbol=symbol, interval=interval,
                            startTime=current_start, limit=1500
                        )
                        break
                    except Exception as e:
                        if 'Too many' in str(e) or '1003' in str(e):
                            _time.sleep(30 * (attempt + 1))
                        elif attempt == 4:
                            print(f" ❌ {e}")
                            klines = []
                            break
                        else:
                            _time.sleep(5)
                else:
                    break

                if not klines:
                    break
                all_klines.extend(klines)
                current_start = klines[-1][0] + 1
                if len(klines) < 1500:
                    break

            if not all_klines:
                print(f" ❌ no data")
                continue

            df = pd.DataFrame(all_klines, columns=[
                'timestamp', 'open', 'high', 'low', 'close', 'volume',
                'close_time', 'quote_volume', 'trades',
                'taker_buy_base', 'taker_buy_quote', 'ignore'
            ])
            df = df.drop_duplicates(subset=['timestamp'])
            for col in ['open', 'high', 'low', 'close', 'volume', 'quote_volume',
                        'taker_buy_base', 'taker_buy_quote']:
                df[col] = df[col].astype(float)
            df['trades'] = df['trades'].astype(int)
            df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
            df.set_index('timestamp', inplace=True)
            df = df.sort_index()
            # Keep essential columns INCLUDING taker_buy_base
            df = df[['open', 'high', 'low', 'close', 'volume', 'quote_volume',
                      'trades', 'taker_buy_base', 'taker_buy_quote']]

            df.to_parquet(cache_file)
            print(f" ✅ {len(df):,} candles")


def load_scalper_data(symbol, tf):
    """Load cached scalper data (with taker_buy_base)."""
    path = os.path.join(CACHE_DIR, f'{symbol}_{tf}_scalper.parquet')
    if os.path.exists(path):
        return pd.read_parquet(path)
    return None


# =============================================================================
# SIGNAL GENERATION (wrapper around actual v3.0 strategy module)
# =============================================================================
def generate_scalp_signal_at(df_1m, idx, df_5m_latest_df, symbol):
    """Generate v3.0 MR signal at a specific index in the 1m dataframe.
    
    Uses the actual v3.0 strategy code from scalper_strategy.py.
    df_5m_latest_df should be a DataFrame (not a Series) for the 5m data.
    """
    if idx < 30:
        return None
    
    # Create windowed view for strategy
    window_1m = df_1m.iloc[max(0, idx - 60):idx + 1]
    
    if len(window_1m) < 30 or len(df_5m_latest_df) < 20:
        return None
    
    # Call the actual v3.0 signal generator
    signal = generate_scalp_signal(window_1m, df_5m_latest_df, symbol)
    
    if signal is None:
        return None
    
    return {
        'side': signal.side,
        'strength': signal.strength,
        'entry': signal.entry_price,
        'sl': signal.stop_loss,
        'tp': signal.take_profit,
        'mode': signal.mode,
        'atr': window_1m.iloc[-1].get('atr', 0),
    }


# =============================================================================
# FUNDING RATE LOOKUP
# =============================================================================
def load_funding_rates():
    """Load cached funding rates."""
    cache_file = os.path.join(CACHE_DIR, 'funding_rates.json')
    if not os.path.exists(cache_file):
        return {}
    with open(cache_file) as f:
        return json.load(f)


def build_funding_lookup(funding_data, symbols):
    """Build fast lookup: symbol → pd.Series(time→rate in %)."""
    lookup = {}
    for symbol in symbols:
        if symbol not in funding_data:
            continue
        rates = funding_data[symbol]
        times = [pd.Timestamp(r['time'], unit='ms') for r in rates]
        values = [r['rate'] * 100 for r in rates]  # Convert to %
        if times:
            sr = pd.Series(values, index=times).sort_index()
            lookup[symbol] = sr
    return lookup


def get_funding_at_time(funding_lookup, symbol, timestamp):
    """Get most recent funding rate (%) for symbol at timestamp."""
    if symbol not in funding_lookup:
        return None
    sr = funding_lookup[symbol]
    idx = sr.index.searchsorted(timestamp, side='right') - 1
    if idx < 0:
        return None
    return float(sr.iloc[idx])


# =============================================================================
# SIMULATION ENGINE
# =============================================================================
def simulate_scalper(args):
    """Run v3.0 MR-only scalper simulation."""
    config, coin_data, funding_lookup = args
    mode = config['mode']

    all_trades = []
    open_positions = []
    cooldowns = {}
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0
    daily_stats = {}

    # Build unified 1m timeline
    all_events = []
    for symbol, data in coin_data.items():
        df_1m = data['df_1m']
        for i in range(30, len(df_1m)):
            all_events.append((df_1m.index[i], symbol, i))

    all_events.sort(key=lambda x: x[0])

    for event_idx, (timestamp, symbol, idx) in enumerate(all_events):
        data = coin_data[symbol]
        df_1m = data['df_1m']
        df_5m = data['df_5m']

        # ===== EXIT LOGIC =====
        positions_to_close = []
        for pos in open_positions:
            if pos['symbol'] != symbol:
                continue

            h = df_1m.iloc[idx]['high']
            l = df_1m.iloc[idx]['low']
            c = df_1m.iloc[idx]['close']
            candles_held = idx - pos['entry_idx']

            exit_price = exit_reason = None

            # Time-based exit
            if candles_held >= MAX_HOLD_CANDLES:
                exit_price = c
                exit_reason = 'TIME'

            # SL/TP check
            elif pos['side'] == 'LONG':
                if l <= pos['sl']:
                    exit_price, exit_reason = pos['sl'], 'SL'
                elif h >= pos['tp']:
                    exit_price, exit_reason = pos['tp'], 'TP'
                # Trailing stop update
                elif cfg.TRAILING_STOP_ENABLED and pos.get('atr', 0) > 0:
                    profit_distance = h - pos['entry']
                    if profit_distance >= pos['atr'] * cfg.TRAILING_ACTIVATION_ATR:
                        new_sl = h - pos['atr'] * cfg.TRAILING_DISTANCE_ATR
                        if new_sl > pos['sl']:
                            pos['sl'] = new_sl
            else:  # SHORT
                if h >= pos['sl']:
                    exit_price, exit_reason = pos['sl'], 'SL'
                elif l <= pos['tp']:
                    exit_price, exit_reason = pos['tp'], 'TP'
                elif cfg.TRAILING_STOP_ENABLED and pos.get('atr', 0) > 0:
                    profit_distance = pos['entry'] - l
                    if profit_distance >= pos['atr'] * cfg.TRAILING_ACTIVATION_ATR:
                        new_sl = l + pos['atr'] * cfg.TRAILING_DISTANCE_ATR
                        if new_sl < pos['sl']:
                            pos['sl'] = new_sl

            if exit_price:
                if pos['side'] == 'LONG':
                    pnl_pct = (exit_price - pos['entry']) / pos['entry'] * 100
                else:
                    pnl_pct = (pos['entry'] - exit_price) / pos['entry'] * 100

                fee_cost = pos['value'] * (cfg.TRADING_FEE_PCT / 100) * 2
                pnl = pos['value'] * (pnl_pct / 100) - fee_cost
                capital += pnl
                cooldowns[symbol] = idx

                day_key = str(timestamp.date())
                daily_stats.setdefault(day_key, {'pnl': 0, 'trades': 0, 'wins': 0})
                daily_stats[day_key]['pnl'] += pnl
                daily_stats[day_key]['trades'] += 1
                if pnl > 0:
                    daily_stats[day_key]['wins'] += 1

                all_trades.append({
                    'pnl': pnl,
                    'pnl_pct': pnl_pct,
                    'exit_reason': exit_reason,
                    'symbol': symbol,
                    'side': pos['side'],
                    'mode': pos.get('mode', 'MR'),
                    'hold_candles': candles_held,
                })
                positions_to_close.append(pos)

        for pos in positions_to_close:
            open_positions.remove(pos)

        # Track drawdown
        if capital > peak_capital:
            peak_capital = capital
        dd = (peak_capital - capital) / peak_capital * 100
        if dd > max_drawdown:
            max_drawdown = dd

        # ===== ENTRY LOGIC =====
        if len(open_positions) >= MAX_OPEN_POSITIONS or capital <= 0:
            continue
        if any(p['symbol'] == symbol for p in open_positions):
            continue
        if symbol in cooldowns and (idx - cooldowns[symbol]) < TRADE_COOLDOWN:
            continue

        # Get 5m data up to current time
        df_5m_at = df_5m[df_5m.index <= timestamp]
        if len(df_5m_at) < 20:
            continue

        # Generate v3.0 signal (uses actual strategy code)
        sig = generate_scalp_signal_at(df_1m, idx, df_5m_at, symbol)
        if sig is None:
            continue

        # Optional config-level filtering for A/B tests
        if mode == 'no_time_filter':
            pass  # Signal already generated without time filter override
        elif mode == 'relaxed_adx':
            pass  # Applied at config level
        elif mode == 'tighter_rsi':
            pass  # Applied at config level

        # Position sizing (using v3.0 config)
        risk_amount = capital * (cfg.RISK_PER_TRADE / 100)
        sl_dist_pct = abs(sig['entry'] - sig['sl']) / sig['entry'] * 100
        if sl_dist_pct <= 0:
            continue
        position_value = min(risk_amount / (sl_dist_pct / 100),
                             capital * (cfg.MAX_POSITION_SIZE_PCT / 100) * cfg.LEVERAGE)

        if position_value < 5.0:
            continue

        open_positions.append({
            'symbol': symbol,
            'side': sig['side'],
            'entry': sig['entry'],
            'sl': sig['sl'],
            'tp': sig['tp'],
            'value': position_value,
            'entry_idx': idx,
            'mode': sig['mode'],
            'atr': sig['atr'],
        })

    # ===== RESULTS =====
    if not all_trades:
        return {'name': config['name'], 'trades': 0, 'wr': 0, 'pnl': 0, 'pf': 0,
                'max_dd': 0, 'avg_hold': 0, 'mr_trades': 0,
                'neg_days': 0, 'total_days': 0, 'sl': 0, 'tp': 0, 'time': 0,
                'final_cap': STARTING_CAPITAL}

    total_pnl = sum(t['pnl'] for t in all_trades)
    wins = sum(1 for t in all_trades if t['pnl'] > 0)
    losses = len(all_trades) - wins
    wr = wins / len(all_trades) * 100
    gross_profit = sum(t['pnl'] for t in all_trades if t['pnl'] > 0)
    gross_loss = abs(sum(t['pnl'] for t in all_trades if t['pnl'] <= 0))
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    avg_hold = np.mean([t['hold_candles'] for t in all_trades])
    mr_trades = sum(1 for t in all_trades if t['mode'] == 'MR')
    neg_days = sum(1 for d in daily_stats.values() if d['pnl'] < 0)

    sl_exits = sum(1 for t in all_trades if t['exit_reason'] == 'SL')
    tp_exits = sum(1 for t in all_trades if t['exit_reason'] == 'TP')
    time_exits = sum(1 for t in all_trades if t['exit_reason'] == 'TIME')

    # Per-coin breakdown
    per_coin = {}
    for sym in SCALPER_COINS:
        coin_trades = [t for t in all_trades if t['symbol'] == sym]
        if coin_trades:
            c_wins = sum(1 for t in coin_trades if t['pnl'] > 0)
            per_coin[sym] = {
                'trades': len(coin_trades),
                'wr': c_wins / len(coin_trades) * 100,
                'pnl': sum(t['pnl'] for t in coin_trades),
            }

    return {
        'name': config['name'], 'trades': len(all_trades), 'wr': wr,
        'pnl': total_pnl, 'pf': pf, 'max_dd': max_drawdown,
        'avg_hold': avg_hold, 'mr_trades': mr_trades,
        'neg_days': neg_days, 'total_days': len(daily_stats),
        'sl': sl_exits, 'tp': tp_exits, 'time': time_exits,
        'final_cap': capital, 'per_coin': per_coin,
    }


# =============================================================================
# MAIN
# =============================================================================
def main():
    skip_download = '--skip-dl' in sys.argv
    t_start = _time.time()

    print("=" * 140)
    print("  🏎️  SCALPER v3.0 BACKTEST — MR-Only Engine on 1m Candles")
    print("=" * 140)

    # === STEP 1: Download data ===
    if not skip_download:
        print(f"\n📥 Downloading {DOWNLOAD_DAYS} days of 1m + 5m data (with order flow)...")
        download_1m_data(SCALPER_COINS, DOWNLOAD_DAYS)
    else:
        print("\n⏭️  Skipping download (--skip-dl)")

    # === STEP 2: Load & prepare data ===
    print("\n📊 Loading data and computing v3.0 indicators (with Bollinger Bands)...")
    coin_data = {}
    for symbol in SCALPER_COINS:
        df_1m = load_scalper_data(symbol, '1m')
        df_5m = load_scalper_data(symbol, '5m')
        if df_1m is None or df_5m is None:
            print(f"  ❌ {symbol}: missing data, skipping")
            continue
        if len(df_1m) < 100:
            print(f"  ❌ {symbol}: only {len(df_1m)} 1m candles, skipping")
            continue

        t0 = _time.time()
        df_1m = add_scalper_indicators(df_1m)
        df_5m = add_5m_indicators(df_5m)
        elapsed = _time.time() - t0
        print(f"  ✅ {symbol}: {len(df_1m):,} × 1m, {len(df_5m):,} × 5m ({elapsed:.1f}s)")
        coin_data[symbol] = {'df_1m': df_1m, 'df_5m': df_5m}

    if not coin_data:
        print("❌ No data available!")
        return

    # === STEP 3: Load funding (kept for reference) ===
    print("\n💰 Loading funding rates...")
    funding_data = load_funding_rates()
    funding_lookup = build_funding_lookup(funding_data, SCALPER_COINS)
    for sym in SCALPER_COINS:
        if sym in funding_lookup:
            print(f"  {sym}: {len(funding_lookup[sym])} rates")

    # === STEP 4: Run v3.0 backtest ===
    configs = [
        {'name': 'v3.0 MR-ONLY (baseline)', 'mode': 'baseline'},
    ]

    print(f"\n🔥 Running v3.0 MR-only backtest...")
    print(f"   Config: SL={cfg.ATR_SL_MULTIPLIER}x ATR, TP={cfg.ATR_TP_MULTIPLIER}x ATR, "
          f"MaxHold={cfg.MAX_HOLD_MINUTES}min, ADX<{cfg.ADX_MAX_FOR_MR}")
    print(f"   Time filter: BAD hours(UTC)={sorted(cfg.BAD_HOURS)}")
    print(f"   Min signal: {cfg.MIN_SIGNAL_STRENGTH}, VWAP dev: {cfg.VWAP_DEVIATION_ENTRY}, "
          f"RSI MR: {cfg.RSI_MR_OVERSOLD}/{cfg.RSI_MR_OVERBOUGHT}")

    results = []
    for i, config in enumerate(configs):
        t0 = _time.time()
        r = simulate_scalper((config, coin_data, funding_lookup))
        elapsed = _time.time() - t0
        results.append(r)
        print(f"  [{i+1}/{len(configs)}] {config['name']:<50} → {r['trades']} trades, "
              f"${r['pnl']:+.2f}, WR {r['wr']:.1f}%, PF {r['pf']:.2f} ({elapsed:.1f}s)")

    total_time = _time.time() - t_start

    # === RESULTS ===
    r = results[0]

    print(f"\n⏱️  TOTAL: {total_time:.1f}s")
    print("\n" + "=" * 120)
    print(f"  SCALPER v3.0 BACKTEST RESULTS — MR-ONLY ENGINE")
    print("=" * 120)
    print(f"  Trades:       {r['trades']}")
    print(f"  MR trades:    {r['mr_trades']}")
    print(f"  Win Rate:     {r['wr']:.1f}%")
    print(f"  Total PnL:    ${r['pnl']:+.2f}")
    print(f"  Profit Factor:{r['pf']:.2f}")
    print(f"  Max Drawdown: {r['max_dd']:.1f}%")
    print(f"  Avg Hold:     {r['avg_hold']:.1f} candles (minutes)")
    print(f"  Exits:        SL={r['sl']} | TP={r['tp']} | TIME={r['time']}")
    print(f"  TP:SL ratio:  {r['tp']}:{r['sl']} = {r['tp']/max(r['sl'],1):.2f}x")
    print(f"  Final Capital:${r.get('final_cap', STARTING_CAPITAL):.2f} (from ${STARTING_CAPITAL:.2f})")
    print(f"  Neg Days:     {r['neg_days']}/{r['total_days']}")

    # Per-coin breakdown
    per_coin = r.get('per_coin', {})
    if per_coin:
        print(f"\n  Per-coin breakdown:")
        for sym, stats in per_coin.items():
            print(f"    {sym:<15} {stats['trades']:>4}T  WR {stats['wr']:>5.1f}%  ${stats['pnl']:>+8.2f}")

    # Comparison with v2.0
    print(f"\n  {'─'*60}")
    print(f"  v2.0 BASELINE was: 3,270 trades, WR 44.4%, PnL -$81.64, PF 0.57")
    print(f"  v3.0 RESULT:       {r['trades']:>5} trades, WR {r['wr']:.1f}%, PnL ${r['pnl']:+.2f}, PF {r['pf']:.2f}")
    
    if r['pnl'] > 0:
        print(f"\n  ✅ POSITIVE EXPECTANCY ACHIEVED!")
    elif r['pf'] > 0.57:
        print(f"\n  ⚠️  Still negative but improved PF (was 0.57, now {r['pf']:.2f})")
    else:
        print(f"\n  ❌ No improvement — need parameter tuning")

    print("=" * 120)


if __name__ == '__main__':
    main()
