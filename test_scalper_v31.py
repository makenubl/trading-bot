#!/usr/bin/env python3
"""
Scalper v3.1 Backtest — TIME-BASED EXITS
==========================================
Key insight from research: MR edge exists at FIXED TIME HORIZON (53.8% WR@10m),
NOT at SL/TP price targets. v3.0 failed because wide SL (2.5x ATR) + tight TP
meant each SL hit lost 2.5x what each TP gained → catastrophic math.

v3.1 FIX:
  - EXIT = close position after N candles (time-based)
  - SL = only catastrophic safety net (4x+ ATR) — should rarely trigger
  - NO TP target — let the time exit capture whatever the market gives
  - Sweep: hold_candles × catastrophic_sl_atr × with/without trailing

Walk-forward: 20 days in-sample → 10 days out-of-sample

Usage:
  python test_scalper_v31.py              # Download + run
  python test_scalper_v31.py --skip-dl    # Use cached data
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
from concurrent.futures import ProcessPoolExecutor
import itertools

# Import v3.0 strategy (signal generation is fine — only exits change)
from scalper.scalper_strategy import (
    add_scalper_indicators, add_5m_indicators,
    generate_scalp_signal, ScalpSignal,
)
from scalper import scalper_config as cfg

load_dotenv()

# =============================================================================
# CONFIG
# =============================================================================
CACHE_DIR = os.path.join(os.path.dirname(__file__), 'data', 'cache')
DOWNLOAD_DAYS = 30

SCALPER_COINS = cfg.SCALPER_COINS
STARTING_CAPITAL = 100.0
TRADE_COOLDOWN = 30  # 30 candles between trades on same coin
MAX_OPEN_POSITIONS = 2

# =============================================================================
# PARAMETER SWEEP
# =============================================================================
HOLD_CANDLES_OPTIONS = [3, 5, 7, 10]
CATASTROPHIC_SL_ATR = [3.0, 4.0, 5.0, 999.0]  # 999 = effectively no SL
TRAILING_OPTIONS = [False, True]

# Walk-forward split
IS_DAYS = 20  # In-sample: first 20 days
OOS_DAYS = 10  # Out-of-sample: last 10 days


# =============================================================================
# DATA (reuse v3.0 download/load)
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
                    print(f"  ✅ {symbol} {tf}: {len(df_check)} cached ({age.total_seconds()/3600:.0f}h)")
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
                print(f" ❌")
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
            df = df[['open', 'high', 'low', 'close', 'volume', 'quote_volume',
                      'trades', 'taker_buy_base', 'taker_buy_quote']]
            df.to_parquet(cache_file)
            print(f" ✅ {len(df):,}")


def load_scalper_data(symbol, tf):
    path = os.path.join(CACHE_DIR, f'{symbol}_{tf}_scalper.parquet')
    if os.path.exists(path):
        return pd.read_parquet(path)
    return None


# =============================================================================
# SIGNAL WRAPPER (same as v3.0 — signal gen is fine)
# =============================================================================
def generate_scalp_signal_at(df_1m, idx, df_5m_latest_df, symbol):
    """Generate v3.0 MR signal at a specific index."""
    if idx < 30:
        return None
    window_1m = df_1m.iloc[max(0, idx - 60):idx + 1]
    if len(window_1m) < 30 or len(df_5m_latest_df) < 20:
        return None
    sig = generate_scalp_signal(window_1m, df_5m_latest_df, symbol)
    if sig is None:
        return None
    return {
        'side': sig.side,
        'strength': sig.strength,
        'entry': sig.entry_price,
        'sl': sig.stop_loss,
        'tp': sig.take_profit,
        'mode': sig.mode,
        'atr': window_1m.iloc[-1].get('atr', 0),
    }


# =============================================================================
# v3.1 SIMULATION — TIME-BASED EXITS
# =============================================================================
def simulate_v31(coin_data, params, date_range=None):
    """
    v3.1 simulation with TIME-BASED exit.
    
    params dict:
      hold_candles: int — exit after N candles
      catastrophic_sl_atr: float — SL as ATR multiple (safety net only)
      use_trailing: bool — use trailing stop
      name: str — label
    
    date_range: (start_date, end_date) or None for full range
    """
    hold_candles = params['hold_candles']
    cat_sl_atr = params['catastrophic_sl_atr']
    use_trailing = params['use_trailing']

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
            ts = df_1m.index[i]
            # Date filter
            if date_range is not None:
                if ts.date() < date_range[0] or ts.date() > date_range[1]:
                    continue
            all_events.append((ts, symbol, i))

    all_events.sort(key=lambda x: x[0])

    for timestamp, symbol, idx in all_events:
        data = coin_data[symbol]
        df_1m = data['df_1m']
        df_5m = data['df_5m']

        # ===== EXIT LOGIC — TIME-BASED PRIMARY =====
        positions_to_close = []
        for pos in open_positions:
            if pos['symbol'] != symbol:
                continue

            h = df_1m.iloc[idx]['high']
            l = df_1m.iloc[idx]['low']
            c = df_1m.iloc[idx]['close']
            candles_held = idx - pos['entry_idx']

            exit_price = exit_reason = None

            # 1. CATASTROPHIC SL (safety net — should rarely trigger)
            if pos['side'] == 'LONG':
                if l <= pos['sl']:
                    exit_price, exit_reason = pos['sl'], 'CATASTROPHIC_SL'
            else:
                if h >= pos['sl']:
                    exit_price, exit_reason = pos['sl'], 'CATASTROPHIC_SL'

            # 2. TRAILING STOP (optional)
            if exit_price is None and use_trailing and pos.get('atr', 0) > 0:
                if pos['side'] == 'LONG':
                    profit_dist = h - pos['entry']
                    if profit_dist >= pos['atr'] * 0.8:
                        new_sl = h - pos['atr'] * 0.4
                        if new_sl > pos.get('trail_sl', 0):
                            pos['trail_sl'] = new_sl
                    if pos.get('trail_sl', 0) > 0 and l <= pos['trail_sl']:
                        exit_price = pos['trail_sl']
                        exit_reason = 'TRAILING'
                else:
                    profit_dist = pos['entry'] - l
                    if profit_dist >= pos['atr'] * 0.8:
                        new_sl = l + pos['atr'] * 0.4
                        if new_sl < pos.get('trail_sl', float('inf')):
                            pos['trail_sl'] = new_sl
                    if pos.get('trail_sl', float('inf')) < float('inf') and h >= pos['trail_sl']:
                        exit_price = pos['trail_sl']
                        exit_reason = 'TRAILING'

            # 3. TIME EXIT — THE PRIMARY EXIT (at candle close)
            if exit_price is None and candles_held >= hold_candles:
                exit_price = c
                exit_reason = 'TIME'

            if exit_price is not None:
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
                    'pnl': pnl, 'pnl_pct': pnl_pct, 'exit_reason': exit_reason,
                    'symbol': symbol, 'side': pos['side'], 'mode': 'MR',
                    'hold_candles': candles_held, 'strength': pos.get('strength', 0),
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

        # ===== ENTRY LOGIC (same as v3.0 — signal gen is the edge) =====
        if len(open_positions) >= MAX_OPEN_POSITIONS or capital <= 0:
            continue
        if any(p['symbol'] == symbol for p in open_positions):
            continue
        if symbol in cooldowns and (idx - cooldowns[symbol]) < TRADE_COOLDOWN:
            continue

        df_5m_at = df_5m[df_5m.index <= timestamp]
        if len(df_5m_at) < 20:
            continue

        sig = generate_scalp_signal_at(df_1m, idx, df_5m_at, symbol)
        if sig is None:
            continue

        # Position sizing — risk-based on catastrophic SL
        risk_amount = capital * (cfg.RISK_PER_TRADE / 100)
        
        # Catastrophic SL distance
        atr = sig['atr']
        if atr <= 0:
            atr = sig['entry'] * 0.002
        
        if cat_sl_atr < 100:  # Not "no SL" mode
            sl_dist = atr * cat_sl_atr
        else:
            sl_dist = atr * 5.0  # Size as if 5x ATR SL for position sizing
        
        sl_dist_pct = sl_dist / sig['entry'] * 100
        if sl_dist_pct <= 0:
            continue

        position_value = min(
            risk_amount / (sl_dist_pct / 100),
            capital * (cfg.MAX_POSITION_SIZE_PCT / 100) * cfg.LEVERAGE
        )
        if position_value < 5.0:
            continue

        # Set catastrophic SL
        if cat_sl_atr < 100:
            if sig['side'] == 'LONG':
                cat_sl = sig['entry'] - sl_dist
            else:
                cat_sl = sig['entry'] + sl_dist
        else:
            cat_sl = 0 if sig['side'] == 'LONG' else sig['entry'] * 10  # effectively none

        open_positions.append({
            'symbol': symbol, 'side': sig['side'],
            'entry': sig['entry'], 'sl': cat_sl,
            'value': position_value, 'entry_idx': idx,
            'mode': 'MR', 'atr': atr,
            'strength': sig['strength'],
            'trail_sl': 0 if sig['side'] == 'LONG' else float('inf'),
        })

    # ===== RESULTS =====
    if not all_trades:
        return {
            'name': params['name'], 'trades': 0, 'wr': 0, 'pnl': 0, 'pf': 0,
            'max_dd': 0, 'avg_hold': 0, 'neg_days': 0, 'total_days': 0,
            'cat_sl': 0, 'trailing': 0, 'time_exits': 0,
            'final_cap': STARTING_CAPITAL, 'per_coin': {},
            'avg_pnl_per_trade': 0, 'sharpe_daily': 0,
        }

    total_pnl = sum(t['pnl'] for t in all_trades)
    wins = sum(1 for t in all_trades if t['pnl'] > 0)
    wr = wins / len(all_trades) * 100
    gross_profit = sum(t['pnl'] for t in all_trades if t['pnl'] > 0)
    gross_loss = abs(sum(t['pnl'] for t in all_trades if t['pnl'] <= 0))
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    avg_hold = np.mean([t['hold_candles'] for t in all_trades])
    neg_days = sum(1 for d in daily_stats.values() if d['pnl'] < 0)
    avg_pnl = total_pnl / len(all_trades)

    cat_sl_exits = sum(1 for t in all_trades if t['exit_reason'] == 'CATASTROPHIC_SL')
    trailing_exits = sum(1 for t in all_trades if t['exit_reason'] == 'TRAILING')
    time_exits = sum(1 for t in all_trades if t['exit_reason'] == 'TIME')

    # Sharpe (daily)
    daily_pnls = [d['pnl'] for d in daily_stats.values()]
    if len(daily_pnls) > 1:
        sharpe = np.mean(daily_pnls) / max(np.std(daily_pnls), 0.001) * np.sqrt(365)
    else:
        sharpe = 0

    # Per-coin
    per_coin = {}
    for sym in SCALPER_COINS:
        ct = [t for t in all_trades if t['symbol'] == sym]
        if ct:
            cw = sum(1 for t in ct if t['pnl'] > 0)
            per_coin[sym] = {
                'trades': len(ct), 'wr': cw / len(ct) * 100,
                'pnl': sum(t['pnl'] for t in ct),
            }

    # Coin stability: count how many coins are profitable
    coins_positive = sum(1 for v in per_coin.values() if v['pnl'] > 0)

    return {
        'name': params['name'], 'trades': len(all_trades), 'wr': wr,
        'pnl': total_pnl, 'pf': pf, 'max_dd': max_drawdown,
        'avg_hold': avg_hold, 'neg_days': neg_days, 'total_days': len(daily_stats),
        'cat_sl': cat_sl_exits, 'trailing': trailing_exits, 'time_exits': time_exits,
        'final_cap': capital, 'per_coin': per_coin,
        'avg_pnl_per_trade': avg_pnl, 'sharpe_daily': sharpe,
        'coins_positive': coins_positive, 'coins_total': len(per_coin),
    }


# =============================================================================
# MAIN
# =============================================================================
def main():
    skip_download = '--skip-dl' in sys.argv
    t_start = _time.time()

    print("=" * 140)
    print("  🏎️  SCALPER v3.1 BACKTEST — TIME-BASED EXITS (Research-Driven)")
    print("  KEY INSIGHT: MR edge = fixed time horizon, NOT SL/TP targets")
    print("=" * 140)

    # === STEP 1: Download ===
    if not skip_download:
        print(f"\n📥 Downloading {DOWNLOAD_DAYS}d 1m+5m data...")
        download_1m_data(SCALPER_COINS, DOWNLOAD_DAYS)
    else:
        print("\n⏭️  Skip download (--skip-dl)")

    # === STEP 2: Load & indicators ===
    print("\n📊 Loading data + computing indicators...")
    coin_data = {}
    for symbol in SCALPER_COINS:
        df_1m = load_scalper_data(symbol, '1m')
        df_5m = load_scalper_data(symbol, '5m')
        if df_1m is None or df_5m is None:
            print(f"  ❌ {symbol}: missing data")
            continue
        if len(df_1m) < 100:
            continue
        t0 = _time.time()
        df_1m = add_scalper_indicators(df_1m)
        df_5m = add_5m_indicators(df_5m)
        print(f"  ✅ {symbol}: {len(df_1m):,}×1m {len(df_5m):,}×5m ({_time.time()-t0:.1f}s)")
        coin_data[symbol] = {'df_1m': df_1m, 'df_5m': df_5m}

    if not coin_data:
        print("❌ No data!")
        return

    # === Determine date ranges for walk-forward ===
    all_dates = set()
    for data in coin_data.values():
        all_dates.update(data['df_1m'].index.date)
    all_dates = sorted(all_dates)
    
    if len(all_dates) < 25:
        print(f"⚠️  Only {len(all_dates)} days — walk-forward split may be tight")

    is_end_idx = min(IS_DAYS, len(all_dates) - OOS_DAYS)
    is_dates = (all_dates[0], all_dates[is_end_idx - 1])
    oos_dates = (all_dates[is_end_idx], all_dates[-1])
    
    print(f"\n📅 Walk-Forward Split:")
    print(f"   In-Sample:      {is_dates[0]} → {is_dates[1]} ({is_end_idx} days)")
    print(f"   Out-of-Sample:  {oos_dates[0]} → {oos_dates[1]} ({len(all_dates) - is_end_idx} days)")

    # === STEP 3: PARAMETER SWEEP (In-Sample) ===
    print(f"\n🔬 PARAMETER SWEEP — In-Sample ({is_end_idx} days)")
    print(f"   Hold candles: {HOLD_CANDLES_OPTIONS}")
    print(f"   Catastrophic SL (ATR): {CATASTROPHIC_SL_ATR}")
    print(f"   Trailing: {TRAILING_OPTIONS}")
    combos = list(itertools.product(HOLD_CANDLES_OPTIONS, CATASTROPHIC_SL_ATR, TRAILING_OPTIONS))
    print(f"   Total combos: {len(combos)}")
    print()

    is_results = []
    for i, (hold, sl_atr, trail) in enumerate(combos):
        sl_label = f"{sl_atr:.0f}x" if sl_atr < 100 else "NoSL"
        trail_label = "+trail" if trail else ""
        name = f"H{hold}_SL{sl_label}{trail_label}"
        params = {
            'hold_candles': hold, 'catastrophic_sl_atr': sl_atr,
            'use_trailing': trail, 'name': name,
        }
        t0 = _time.time()
        r = simulate_v31(coin_data, params, date_range=is_dates)
        elapsed = _time.time() - t0

        is_results.append(r)
        marker = "✅" if r['pnl'] > 0 else "❌"
        print(f"  [{i+1:2d}/{len(combos)}] {name:<25} "
              f"{r['trades']:>4}T  WR {r['wr']:>5.1f}%  "
              f"${r['pnl']:>+7.2f}  PF {r['pf']:>5.2f}  "
              f"DD {r['max_dd']:>5.1f}%  "
              f"Exits: CSL={r['cat_sl']} TR={r['trailing']} TM={r['time_exits']}  "
              f"Coins+:{r.get('coins_positive',0)}/{r.get('coins_total',0)}  "
              f"{marker} ({elapsed:.1f}s)")

    # === RANK IN-SAMPLE RESULTS ===
    print(f"\n{'='*120}")
    print(f"  IN-SAMPLE RANKING (sorted by PnL)")
    print(f"{'='*120}")
    
    is_sorted = sorted(is_results, key=lambda r: r['pnl'], reverse=True)
    print(f"  {'Name':<25} {'Trades':>6} {'WR%':>6} {'PnL':>9} {'PF':>6} {'DD%':>6} "
          f"{'AvgPnL':>8} {'Sharpe':>7} {'Coins+':>7} {'CSL':>4} {'TR':>4} {'TM':>5}")
    print(f"  {'-'*110}")
    for r in is_sorted[:15]:
        print(f"  {r['name']:<25} {r['trades']:>6} {r['wr']:>5.1f}% "
              f"${r['pnl']:>+7.2f} {r['pf']:>5.2f} {r['max_dd']:>5.1f}% "
              f"${r['avg_pnl_per_trade']:>+6.4f} {r['sharpe_daily']:>6.2f} "
              f"{r.get('coins_positive',0)}/{r.get('coins_total',0):>4} "
              f"{r['cat_sl']:>4} {r['trailing']:>4} {r['time_exits']:>5}")

    # === STEP 4: OUT-OF-SAMPLE VALIDATION on top configs ===
    # Take top 5 IS configs and test OOS
    top_n = 5
    top_configs = is_sorted[:top_n]
    
    print(f"\n{'='*120}")
    print(f"  OUT-OF-SAMPLE VALIDATION — Top {top_n} In-Sample configs")
    print(f"{'='*120}")

    oos_results = []
    for r_is in top_configs:
        # Parse params from name
        name = r_is['name']
        hold = int(name.split('_')[0][1:])
        sl_part = name.split('_')[1]
        sl_atr = 999.0 if 'NoSL' in sl_part else float(sl_part[2:-1])
        trail = '+trail' in name

        params = {
            'hold_candles': hold, 'catastrophic_sl_atr': sl_atr,
            'use_trailing': trail, 'name': name,
        }
        t0 = _time.time()
        r_oos = simulate_v31(coin_data, params, date_range=oos_dates)
        elapsed = _time.time() - t0

        oos_results.append({
            'name': name,
            'is_pnl': r_is['pnl'], 'is_wr': r_is['wr'], 'is_pf': r_is['pf'],
            'is_trades': r_is['trades'],
            'oos_pnl': r_oos['pnl'], 'oos_wr': r_oos['wr'], 'oos_pf': r_oos['pf'],
            'oos_trades': r_oos['trades'], 'oos_dd': r_oos['max_dd'],
            'oos_coins_pos': r_oos.get('coins_positive', 0),
            'oos_coins_tot': r_oos.get('coins_total', 0),
            'oos_cat_sl': r_oos['cat_sl'], 'oos_trailing': r_oos['trailing'],
            'oos_time': r_oos['time_exits'],
            'oos_per_coin': r_oos.get('per_coin', {}),
            'oos_sharpe': r_oos['sharpe_daily'],
        })

        is_marker = "✅" if r_is['pnl'] > 0 else "❌"
        oos_marker = "✅" if r_oos['pnl'] > 0 else "❌"
        consist = "🟢" if (r_is['pnl'] > 0 and r_oos['pnl'] > 0) else "🔴"

        print(f"\n  {name}")
        print(f"    IS:  {r_is['trades']:>4}T  WR {r_is['wr']:>5.1f}%  ${r_is['pnl']:>+7.2f}  "
              f"PF {r_is['pf']:>5.2f}  {is_marker}")
        print(f"    OOS: {r_oos['trades']:>4}T  WR {r_oos['wr']:>5.1f}%  ${r_oos['pnl']:>+7.2f}  "
              f"PF {r_oos['pf']:>5.2f}  DD {r_oos['max_dd']:>5.1f}%  {oos_marker}")
        print(f"    Exits: CSL={r_oos['cat_sl']} TR={r_oos['trailing']} TM={r_oos['time_exits']}")
        print(f"    Consistency: {consist}  "
              f"Coins+: {r_oos.get('coins_positive',0)}/{r_oos.get('coins_total',0)}")
        
        # Per-coin OOS
        if r_oos.get('per_coin'):
            for sym, stats in r_oos['per_coin'].items():
                cm = "+" if stats['pnl'] > 0 else "-"
                print(f"      {sym:<15} {stats['trades']:>3}T  WR {stats['wr']:>5.1f}%  "
                      f"${stats['pnl']:>+6.2f} {cm}")

    # === FINAL SUMMARY ===
    total_time = _time.time() - t_start

    print(f"\n{'='*120}")
    print(f"  WALK-FORWARD SUMMARY")
    print(f"{'='*120}")

    # Find best consistent config (positive IS + positive OOS)
    consistent = [r for r in oos_results if r['is_pnl'] > 0 and r['oos_pnl'] > 0]
    
    if consistent:
        best = max(consistent, key=lambda r: r['oos_pnl'])
        print(f"\n  ✅ BEST CONSISTENT CONFIG: {best['name']}")
        print(f"     IS:  ${best['is_pnl']:+.2f}  WR {best['is_wr']:.1f}%  PF {best['is_pf']:.2f}")
        print(f"     OOS: ${best['oos_pnl']:+.2f}  WR {best['oos_wr']:.1f}%  PF {best['oos_pf']:.2f}")
        print(f"     OOS Coins+: {best['oos_coins_pos']}/{best['oos_coins_tot']}")
        print(f"     OOS Sharpe: {best['oos_sharpe']:.2f}")
    else:
        print(f"\n  ❌ NO CONSISTENT CONFIG (all failed walk-forward)")
        # Still show the least-bad
        if oos_results:
            least_bad = max(oos_results, key=lambda r: r['oos_pnl'])
            print(f"     Least bad OOS: {least_bad['name']} → ${least_bad['oos_pnl']:+.2f}")

    # v2/v3 comparison
    print(f"\n  {'─'*60}")
    print(f"  BASELINES:")
    print(f"    v2.0: 3,270T  WR 44.4%  PnL -$81.64  PF 0.57")
    print(f"    v3.0: 774T    WR 43.3%  PnL -$36.44  PF 0.25")
    if oos_results:
        best_oos = max(oos_results, key=lambda r: r['oos_pnl'])
        print(f"    v3.1 best OOS: {best_oos['oos_trades']}T  "
              f"WR {best_oos['oos_wr']:.1f}%  PnL ${best_oos['oos_pnl']:+.2f}  "
              f"PF {best_oos['oos_pf']:.2f}")

    print(f"\n  ⏱️  Total time: {total_time:.1f}s")
    print(f"{'='*120}")


if __name__ == '__main__':
    main()
