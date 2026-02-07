#!/usr/bin/env python3
"""
Parameter Optimizer — Sweep one factor at a time
==================================================
Uses cached data for instant backtests (~30s each).
Tests each parameter independently, then combines the best.

Usage:
  python optimize.py           # Full sweep (~15 min)
  python optimize.py quick     # Quick sweep (~5 min)
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from itertools import product
import os
import sys
import time
import json
from copy import deepcopy

# Import the backtest engine components
from backtest_v231 import (
    add_all_indicators, classify_btc_regime, get_regime_at,
    generate_signal, validate_htf, detect_divergence,
    BLACKLISTED_PAIRS, VOLATILE_COINS, TEST_COINS,
    REGIME_DETECTION_ENABLED, REGIME_BULL_ACTION,
    RSI_OVERSOLD, RSI_OVERBOUGHT, MIN_VOLUME_RATIO,
)
from download_data import load_cached

# ============================================================================
# BASELINE (current v2.4.0 production settings)
# ============================================================================
BASELINE = {
    'STOP_LOSS_PCT': 0.8,           # v2.6.0
    'TAKE_PROFIT_PCT': 6.0,         # v2.6.0
    'BREAKEVEN_ACTIVATION_PCT': 99.0, # DISABLED
    'BREAKEVEN_BUFFER_PCT': 0.1,
    'MIN_SIGNAL_STRENGTH': 0.45,    # v2.6.0
    'MIN_SIGNAL_STRENGTH_VOLATILE': 0.40,
    'RISK_PER_TRADE_PCT': 0.5,
    'MAX_POSITION_SIZE_PCT': 15,
    'TRADE_COOLDOWN_MINUTES': 60,   # v2.6.0
    'MAX_OPEN_POSITIONS': 5,        # v2.6.0
    'MIN_ADX_THRESHOLD': 25,        # v2.6.0
    'BAD_TRADING_HOURS': [0, 3, 4, 6, 20, 21],  # v2.6.0
    'BAD_TRADING_DAYS': [0, 2, 4, 6],            # v2.6.0
}

# ============================================================================
# PARAMETER SWEEP RANGES
# ============================================================================
SWEEP_PARAMS = {
    'STOP_LOSS_PCT':              [0.8, 1.0, 1.2, 1.5, 2.0, 2.5],
    'TAKE_PROFIT_PCT':            [2.5, 3.0, 3.5, 4.0, 5.0, 6.0],
    'BREAKEVEN_ACTIVATION_PCT':   [0.0, 1.5, 2.0, 2.5, 3.0, 99.0],  # 0=off, 99=effectively off
    'MIN_SIGNAL_STRENGTH':        [0.30, 0.35, 0.40, 0.45, 0.50],
    'TRADE_COOLDOWN_MINUTES':     [60, 90, 120, 180, 240],
    'MAX_OPEN_POSITIONS':         [2, 3, 4, 5],
    'MIN_ADX_THRESHOLD':          [0, 15, 20, 25, 30],
    'BAD_TRADING_DAYS':           [[], [0, 2], [0, 2, 4], [0, 2, 4, 6]],
    'BAD_TRADING_HOURS':          [[], [6, 20, 21], [6, 7, 20, 21], [5, 6, 7, 20, 21, 22]],
}

QUICK_SWEEP = {
    'STOP_LOSS_PCT':              [1.0, 1.5, 2.0],
    'TAKE_PROFIT_PCT':            [3.0, 4.0, 5.0],
    'BREAKEVEN_ACTIVATION_PCT':   [0.0, 2.0, 3.0],
    'TRADE_COOLDOWN_MINUTES':     [60, 120, 180],
    'MAX_OPEN_POSITIONS':         [3, 4, 5],
    'MIN_ADX_THRESHOLD':          [15, 20, 25],
}

LEVERAGE = 5
STARTING_CAPITAL = 40.0
TRADING_FEE_PCT = 0.04
DAYS = 90


# ============================================================================
# FAST BACKTEST ENGINE (stripped of print statements for speed)
# ============================================================================
def run_fast_backtest(params, coin_data, regimes, test_times):
    """
    Run a single backtest with given parameters.
    Returns dict with key metrics. No printing — pure speed.
    """
    sl_pct = params['STOP_LOSS_PCT']
    tp_pct = params['TAKE_PROFIT_PCT']
    be_pct = params['BREAKEVEN_ACTIVATION_PCT']
    be_buf = params.get('BREAKEVEN_BUFFER_PCT', 0.1)
    min_sig = params['MIN_SIGNAL_STRENGTH']
    min_sig_vol = params.get('MIN_SIGNAL_STRENGTH_VOLATILE', min_sig - 0.05)
    risk_pct = params.get('RISK_PER_TRADE_PCT', 0.5)
    max_pos_pct = params.get('MAX_POSITION_SIZE_PCT', 15)
    cooldown = params['TRADE_COOLDOWN_MINUTES']
    max_pos = params['MAX_OPEN_POSITIONS']
    min_adx = params['MIN_ADX_THRESHOLD']
    bad_hours = params.get('BAD_TRADING_HOURS', [6, 20, 21])
    bad_days = params.get('BAD_TRADING_DAYS', [0, 2, 4])

    all_trades = []
    open_positions = []
    cooldowns = {}
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0

    for step, current_time in enumerate(test_times):
        # ---- Check exits ----
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            if sym not in coin_data:
                continue
            df_15m = coin_data[sym]['15m']
            if current_time not in df_15m.index:
                continue
            candle = df_15m.loc[current_time]

            # Breakeven check
            if not pos.get('breakeven_active', False) and be_pct > 0 and be_pct < 50:
                if pos['side'] == 'SHORT':
                    unrealized = ((pos['entry_price'] - candle['low']) / pos['entry_price']) * 100
                else:
                    unrealized = ((candle['high'] - pos['entry_price']) / pos['entry_price']) * 100
                if unrealized >= be_pct:
                    pos['breakeven_active'] = True
                    if pos['side'] == 'LONG':
                        pos['stop_loss'] = pos['entry_price'] * (1 + be_buf / 100)
                    else:
                        pos['stop_loss'] = pos['entry_price'] * (1 - be_buf / 100)

            # SL/TP check
            exit_price = None
            exit_reason = None
            if pos['side'] == 'LONG':
                if candle['low'] <= pos['stop_loss']:
                    exit_price = pos['stop_loss']
                    exit_reason = 'SL' if not pos.get('breakeven_active') else 'BE'
                elif candle['high'] >= pos['take_profit']:
                    exit_price = pos['take_profit']
                    exit_reason = 'TP'
            else:
                if candle['high'] >= pos['stop_loss']:
                    exit_price = pos['stop_loss']
                    exit_reason = 'SL' if not pos.get('breakeven_active') else 'BE'
                elif candle['low'] <= pos['take_profit']:
                    exit_price = pos['take_profit']
                    exit_reason = 'TP'

            if exit_price:
                if pos['side'] == 'LONG':
                    pnl_pct = ((exit_price - pos['entry_price']) / pos['entry_price']) * 100
                else:
                    pnl_pct = ((pos['entry_price'] - exit_price) / pos['entry_price']) * 100
                fee_cost = pos['position_value'] * (TRADING_FEE_PCT / 100) * 2
                pnl = pos['position_value'] * (pnl_pct / 100) - fee_cost

                all_trades.append({
                    'pnl': pnl,
                    'exit_reason': exit_reason,
                    'side': pos['side'],
                })
                capital += pnl
                cooldowns[sym] = current_time
                positions_to_close.append(pos)

        for pos in positions_to_close:
            open_positions.remove(pos)

        # Track drawdown
        if step % 96 == 0:
            if capital > peak_capital:
                peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown:
                max_drawdown = dd

        # ---- New entries ----
        if len(open_positions) >= max_pos or capital <= 0:
            continue

        regime_info = get_regime_at(regimes, current_time)

        for symbol in coin_data:
            if len(open_positions) >= max_pos:
                break
            if any(p['symbol'] == symbol for p in open_positions):
                continue

            df_15m = coin_data[symbol]['15m']
            if current_time not in df_15m.index:
                continue
            loc = df_15m.index.get_loc(current_time)
            if loc < 50:
                continue
            window = df_15m.iloc[max(0, loc - 100):loc + 1]

            signal, strength, price = generate_signal(window, symbol)
            if signal is None:
                continue

            # Filters
            if symbol in BLACKLISTED_PAIRS:
                continue
            if current_time.hour in bad_hours:
                continue
            if current_time.weekday() in bad_days:
                continue
            if symbol in cooldowns:
                mins = (current_time - cooldowns[symbol]).total_seconds() / 60
                if mins < cooldown:
                    continue
            if signal == 'LONG' and not regime_info['allow_longs']:
                continue
            if signal == 'SHORT' and not regime_info['allow_shorts']:
                continue
            if regime_info['size_multiplier'] <= 0:
                continue

            # Signal strength filter
            is_volatile = any(v in symbol for v in VOLATILE_COINS)
            min_str = min_sig_vol if is_volatile else min_sig
            if strength < min_str:
                continue

            # ADX filter
            adx = window.iloc[-1].get('adx', 25)
            if pd.isna(adx):
                adx = 25
            if min_adx > 0 and adx < min_adx:
                continue

            # HTF validation
            df_1h = coin_data[symbol].get('1h')
            if df_1h is not None and len(df_1h) > 50:
                htf_before = df_1h[df_1h.index <= current_time].tail(50)
                if len(htf_before) >= 50:
                    htf_valid, _ = validate_htf(signal, strength, htf_before)
                    if not htf_valid:
                        continue

            # Position sizing
            entry_price = price
            risk_amount = capital * (risk_pct / 100)
            stop_distance = sl_pct / 100
            position_value = risk_amount / stop_distance
            max_position_value = capital * (max_pos_pct / 100) * LEVERAGE
            position_value = min(position_value, max_position_value)
            position_value *= regime_info['size_multiplier']

            if signal == 'LONG':
                sl = entry_price * (1 - sl_pct / 100)
                tp = entry_price * (1 + tp_pct / 100)
            else:
                sl = entry_price * (1 + sl_pct / 100)
                tp = entry_price * (1 - tp_pct / 100)

            open_positions.append({
                'symbol': symbol,
                'side': signal,
                'entry_price': entry_price,
                'stop_loss': sl,
                'take_profit': tp,
                'position_value': position_value,
                'breakeven_active': False,
            })

    # ---- Calculate metrics ----
    if not all_trades:
        return {'trades': 0, 'pnl': 0, 'wr': 0, 'pf': 0, 'dd': 0, 'capital': STARTING_CAPITAL, 'rr': 0, 'exp': 0}

    total_trades = len(all_trades)
    wins = [t for t in all_trades if t['pnl'] > 0]
    losses = [t for t in all_trades if t['pnl'] <= 0]
    win_rate = len(wins) / total_trades * 100
    total_pnl = sum(t['pnl'] for t in all_trades)
    gross_wins = sum(t['pnl'] for t in wins)
    gross_losses = abs(sum(t['pnl'] for t in losses))
    profit_factor = gross_wins / gross_losses if gross_losses > 0 else 99.9
    avg_win = np.mean([t['pnl'] for t in wins]) if wins else 0
    avg_loss = np.mean([t['pnl'] for t in losses]) if losses else 0
    expectancy = (win_rate / 100 * avg_win) + ((1 - win_rate / 100) * avg_loss)

    avg_win_pct = abs(avg_win)
    avg_loss_pct = abs(avg_loss)
    rr = avg_win_pct / avg_loss_pct if avg_loss_pct > 0 else 99.9

    tp_count = sum(1 for t in all_trades if t['exit_reason'] == 'TP')
    sl_count = sum(1 for t in all_trades if t['exit_reason'] == 'SL')
    be_count = sum(1 for t in all_trades if t['exit_reason'] == 'BE')

    return {
        'trades': total_trades,
        'pnl': total_pnl,
        'roi': total_pnl / STARTING_CAPITAL * 100,
        'wr': win_rate,
        'pf': profit_factor,
        'dd': max_drawdown,
        'capital': capital,
        'rr': rr,
        'exp': expectancy,
        'tp': tp_count,
        'sl': sl_count,
        'be': be_count,
    }


# ============================================================================
# DATA LOADER
# ============================================================================
def load_all_data():
    """Load all cached data and prepare for backtesting"""
    print("📁 Loading cached data...")

    # BTC daily for regime (400 candles in cache — enough for EMA200)
    btc_daily = load_cached('BTCUSDT', '1d')
    if btc_daily is None or len(btc_daily) < 200:
        print(f"❌ BTC daily cache too short ({len(btc_daily) if btc_daily is not None else 0} candles). Run: python download_data.py")
        sys.exit(1)

    regimes = classify_btc_regime(btc_daily)
    print(f"   Regime: {len(regimes)} daily entries")

    # Coin data
    coins_to_load = [c for c in TEST_COINS if c not in BLACKLISTED_PAIRS]
    coin_data = {}
    for symbol in coins_to_load:
        df_15m = load_cached(symbol, '15m')
        df_1h = load_cached(symbol, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None and len(df_1h) > 50:
                df_1h = add_all_indicators(df_1h)
            coin_data[symbol] = {'15m': df_15m, '1h': df_1h}

    print(f"   Loaded {len(coin_data)} coins")

    # Test times
    all_times = set()
    for data in coin_data.values():
        all_times.update(data['15m'].index)
    all_times = sorted(all_times)
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=DAYS))
    test_times = [t for t in all_times if t >= cutoff]
    print(f"   {len(test_times)} time steps ({test_times[0].date()} → {test_times[-1].date()})")

    return coin_data, regimes, test_times


# ============================================================================
# OPTIMIZER
# ============================================================================
def run_sweep(quick=False):
    """Run parameter sweep — one factor at a time"""

    sweep = QUICK_SWEEP if quick else SWEEP_PARAMS

    print("=" * 80)
    print(f"  PARAMETER OPTIMIZER — {'QUICK' if quick else 'FULL'} SWEEP")
    print(f"  Period: {DAYS} days | Capital: ${STARTING_CAPITAL}")
    print(f"  Testing {sum(len(v) for v in sweep.values())} variations across {len(sweep)} parameters")
    print("=" * 80)

    # Load data once
    coin_data, regimes, test_times = load_all_data()

    # ---- Run baseline first ----
    print(f"\n{'='*80}")
    print(f"  BASELINE (current production settings)")
    print(f"{'='*80}")
    t0 = time.time()
    baseline_result = run_fast_backtest(BASELINE, coin_data, regimes, test_times)
    baseline_time = time.time() - t0
    print_result("BASELINE", BASELINE, baseline_result)
    print(f"  ⏱️  {baseline_time:.1f}s per run")

    # ---- Sweep each parameter ----
    all_results = []
    best_per_param = {}

    total_runs = sum(len(v) for v in sweep.values())
    run_num = 0
    est_total = total_runs * baseline_time

    print(f"\n{'='*80}")
    print(f"  SWEEPING {len(sweep)} PARAMETERS ({total_runs} runs, ~{est_total/60:.0f} min)")
    print(f"{'='*80}")

    for param_name, values in sweep.items():
        print(f"\n{'─'*80}")
        print(f"  📊 {param_name}")
        print(f"  Testing: {values}")
        print(f"{'─'*80}")

        param_results = []
        for val in values:
            run_num += 1
            params = BASELINE.copy()
            params[param_name] = val

            # Special: if signal strength changes, adjust volatile too
            if param_name == 'MIN_SIGNAL_STRENGTH':
                params['MIN_SIGNAL_STRENGTH_VOLATILE'] = val - 0.05

            t0 = time.time()
            result = run_fast_backtest(params, coin_data, regimes, test_times)
            elapsed = time.time() - t0

            result['param'] = param_name
            result['value'] = str(val)
            param_results.append(result)
            all_results.append(result)

            # Compare to baseline
            delta = result['pnl'] - baseline_result['pnl']
            marker = "🟢" if delta > 0.5 else "🔴" if delta < -0.5 else "⚪"
            is_baseline = "← CURRENT" if val == BASELINE.get(param_name) else ""
            print(f"  {marker} {param_name}={str(val):12s} | "
                  f"{result['trades']:3d} trades | "
                  f"WR {result['wr']:4.1f}% | "
                  f"PF {result['pf']:4.2f} | "
                  f"R:R {result['rr']:4.2f} | "
                  f"PnL ${result['pnl']:+6.2f} ({result['roi']:+5.1f}%) | "
                  f"DD {result['dd']:4.1f}% | "
                  f"Δ${delta:+5.2f} | "
                  f"{elapsed:.0f}s {is_baseline}")

        # Find best for this param
        best = max(param_results, key=lambda r: r['pnl'])
        best_per_param[param_name] = {
            'value': best['value'],
            'pnl': best['pnl'],
            'delta': best['pnl'] - baseline_result['pnl'],
        }

    # ============================================================================
    # SUMMARY
    # ============================================================================
    print(f"\n{'='*80}")
    print(f"  OPTIMIZATION RESULTS")
    print(f"{'='*80}")

    print(f"\n  BASELINE: ${baseline_result['pnl']:+.2f} ({baseline_result['roi']:+.1f}% ROI) | "
          f"WR {baseline_result['wr']:.1f}% | PF {baseline_result['pf']:.2f} | DD {baseline_result['dd']:.1f}%")

    print(f"\n  BEST VALUE PER PARAMETER:")
    print(f"  {'Parameter':<30s} {'Best Value':<15s} {'PnL':>8s} {'Δ vs Base':>10s}")
    print(f"  {'─'*65}")

    for param_name, info in sorted(best_per_param.items(), key=lambda x: -x[1]['delta']):
        marker = "🟢" if info['delta'] > 0.5 else "⚪"
        print(f"  {marker} {param_name:<28s} {info['value']:<15s} ${info['pnl']:>+7.2f} {'+' if info['delta'] >= 0 else ''}{info['delta']:>8.2f}")

    # ---- Build OPTIMAL config with all best values ----
    print(f"\n{'─'*80}")
    print(f"  🏆 COMBINED OPTIMAL SETTINGS")
    print(f"{'─'*80}")

    optimal = BASELINE.copy()
    for param_name, info in best_per_param.items():
        val = info['value']
        # Parse back from string
        if val.startswith('['):
            optimal[param_name] = json.loads(val)
        elif '.' in val:
            optimal[param_name] = float(val)
        else:
            try:
                optimal[param_name] = int(val)
            except ValueError:
                optimal[param_name] = val

    # Sync volatile signal strength
    if 'MIN_SIGNAL_STRENGTH' in optimal:
        optimal['MIN_SIGNAL_STRENGTH_VOLATILE'] = optimal['MIN_SIGNAL_STRENGTH'] - 0.05

    print(f"\n  Optimal config:")
    for k, v in optimal.items():
        changed = str(v) != str(BASELINE.get(k))
        marker = " ← CHANGED" if changed else ""
        print(f"    {k:<30s} = {str(v):<15s}{marker}")

    # Run the combined optimal
    print(f"\n  Running combined optimal backtest...")
    t0 = time.time()
    optimal_result = run_fast_backtest(optimal, coin_data, regimes, test_times)
    elapsed = time.time() - t0

    delta = optimal_result['pnl'] - baseline_result['pnl']
    print(f"\n  {'METRIC':<20s} {'BASELINE':>12s} {'OPTIMAL':>12s} {'CHANGE':>12s}")
    print(f"  {'─'*58}")
    for metric, label, fmt in [
        ('pnl', 'Total PnL', '${:+.2f}'),
        ('roi', 'ROI %', '{:+.1f}%'),
        ('trades', 'Trades', '{:d}'),
        ('wr', 'Win Rate', '{:.1f}%'),
        ('pf', 'Profit Factor', '{:.2f}'),
        ('rr', 'R:R Ratio', '{:.2f}'),
        ('dd', 'Max Drawdown', '{:.1f}%'),
        ('exp', 'Expectancy', '${:.4f}'),
        ('tp', 'TP Exits', '{:d}'),
        ('sl', 'SL Exits', '{:d}'),
        ('be', 'BE Exits', '{:d}'),
    ]:
        bv = baseline_result[metric]
        ov = optimal_result[metric]
        diff = ov - bv
        b_str = fmt.format(bv)
        o_str = fmt.format(ov)

        if metric in ('dd', 'sl'):
            marker = "🟢" if diff < 0 else "🔴" if diff > 0 else "⚪"
        else:
            marker = "🟢" if diff > 0 else "🔴" if diff < 0 else "⚪"

        print(f"  {marker} {label:<18s} {b_str:>12s} {o_str:>12s} {diff:>+10.2f}")

    # Compounding projection
    monthly_pct = (optimal_result['pnl'] / STARTING_CAPITAL) / 3  # 90 days = 3 months
    print(f"\n  📈 COMPOUNDING PROJECTION (optimal, from ${STARTING_CAPITAL}):")
    bal = STARTING_CAPITAL
    for m in range(1, 13):
        bal *= (1 + monthly_pct)
        if m in [1, 3, 6, 12]:
            print(f"     Month {m:2d}: ${bal:.2f} ({(bal/STARTING_CAPITAL - 1)*100:+.1f}%)")

    print(f"\n{'='*80}")
    print(f"  ⏱️  Total time: {time.time() - t0:.0f}s")
    print(f"{'='*80}")

    # Save results
    results_file = os.path.join(os.path.dirname(__file__), 'optimization_results.json')
    output = {
        'timestamp': datetime.now().isoformat(),
        'days': DAYS,
        'baseline': {**BASELINE, **baseline_result},
        'optimal': {**optimal, **optimal_result},
        'best_per_param': best_per_param,
        'all_results': all_results,
    }
    # Convert non-serializable types
    def make_serializable(obj):
        if isinstance(obj, (np.integer,)):
            return int(obj)
        if isinstance(obj, (np.floating,)):
            return float(obj)
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        return obj

    with open(results_file, 'w') as f:
        json.dump(output, f, indent=2, default=make_serializable)
    print(f"\n  📋 Results saved to {results_file}")


def print_result(label, params, result):
    """Print a single backtest result"""
    print(f"\n  {label}:")
    print(f"    Trades: {result['trades']} | WR: {result['wr']:.1f}% | PF: {result['pf']:.2f} | R:R: {result['rr']:.2f}")
    print(f"    PnL: ${result['pnl']:+.2f} ({result['roi']:+.1f}% ROI) | DD: {result['dd']:.1f}%")
    print(f"    Exits: TP={result['tp']} SL={result['sl']} BE={result['be']}")


if __name__ == '__main__':
    quick = 'quick' in sys.argv
    run_sweep(quick=quick)
