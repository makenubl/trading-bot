#!/usr/bin/env python3
"""
1-Year Optimization v2 — FIXED TURBO Edition
- Precomputes signals ONCE (145s) 
- HTF done INLINE only for actual signal hits (~1K lookups vs 630K)
- Parallel simulation across 14 cores
- ~3 min total vs 32 min single-threaded
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from copy import deepcopy
from multiprocessing import Pool, cpu_count
import time as _time

from backtest_v231 import (
    add_all_indicators, generate_signal, classify_btc_regime,
    get_regime_at, validate_htf, detect_divergence,
    STARTING_CAPITAL, LEVERAGE, TRADING_FEE_PCT,
    RISK_PER_TRADE_PCT, MAX_POSITION_SIZE_PCT,
    VOLATILE_COINS, BLACKLISTED_PAIRS,
)
from download_data import load_cached

DAYS = 365

# ============================================================================
# v2.6.0 BASELINE CONFIG
# ============================================================================
BASELINE = {
    'name': 'v2.6.0 (current)',
    'sl': 0.8, 'tp': 6.0, 'be': 99.0, 'be_buffer': 0.1,
    'signal_threshold': 0.45, 'signal_threshold_volatile': 0.40,
    'cooldown': 60, 'max_positions': 5, 'adx_min': 25,
    'bad_hours': [0, 3, 4, 6, 20, 21],
    'bad_days': [0, 2, 4, 6],
    'blacklist': list(BLACKLISTED_PAIRS),
    'test_coins': ['DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT',
                   'WIFUSDT', 'XRPUSDT', 'NEARUSDT', 'DOTUSDT', 'ALGOUSDT'],
    'sideways_action': 'trade',
}


# ============================================================================
# 17 CONFIGS
# ============================================================================
def make_configs():
    configs = []
    
    configs.append(deepcopy(BASELINE))
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 1: +Blacklist DOT'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x != 'DOTUSDT']
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 2: +Blacklist NEAR'
    c['blacklist'] = BASELINE['blacklist'] + ['NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x != 'NEARUSDT']
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 3: +Blacklist DOT+NEAR'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 4: Pause SIDEWAYS'
    c['sideways_action'] = 'pause'
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 5: DOT+NEAR + Pause SW'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['sideways_action'] = 'pause'
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 6: Max pos 5→3'
    c['max_positions'] = 3
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 7: Signal 0.50/0.45'
    c['signal_threshold'] = 0.50; c['signal_threshold_volatile'] = 0.45
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 8: +Bad hours 1,2'
    c['bad_hours'] = [0, 1, 2, 3, 4, 6, 20, 21]
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 9: COMBINED (DOT+NEAR+sig+SW)'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['sideways_action'] = 'pause'; c['signal_threshold'] = 0.50; c['signal_threshold_volatile'] = 0.45
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 10: SL 0.6%'
    c['sl'] = 0.6
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 11: SL 1.0%'
    c['sl'] = 1.0
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 12: TP 5.0%'
    c['tp'] = 5.0
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 13: TP 7.0%'
    c['tp'] = 7.0
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 14: Cooldown 90min'
    c['cooldown'] = 90
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 15: DOT+NEAR + hours 1,2'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['bad_hours'] = [0, 1, 2, 3, 4, 6, 20, 21]
    configs.append(c)
    
    c = deepcopy(BASELINE); c['name'] = 'FIX 16: ULTIMATE (DOT+NEAR+hrs+SL0.6)'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['bad_hours'] = [0, 1, 2, 3, 4, 6, 20, 21]; c['sl'] = 0.6
    configs.append(c)
    
    return configs


# ============================================================================
# PRECOMPUTE SIGNALS (done once, ~145s)
# ============================================================================
def precompute_signals(coin_data, test_times):
    """Pre-generate all signals for every (time, coin) combo — the expensive part."""
    print("  ⚡ Pre-computing signals for ALL time steps × coins...")
    t0 = _time.time()
    
    coin_indices = {}
    for symbol, data in coin_data.items():
        df = data['15m']
        coin_indices[symbol] = {t: df.index.get_loc(t) for t in df.index}
    
    signals = {}
    
    for step, current_time in enumerate(test_times):
        step_signals = {}
        for symbol, data in coin_data.items():
            df_15m = data['15m']
            if current_time not in coin_indices[symbol]:
                continue
            loc = coin_indices[symbol][current_time]
            if loc < 50:
                continue
            window = df_15m.iloc[max(0, loc - 100):loc + 1]
            signal, strength, price = generate_signal(window, symbol)
            if signal is not None:
                step_signals[symbol] = (signal, strength, price)
        
        signals[step] = step_signals
        
        if step % 5000 == 0 and step > 0:
            elapsed = _time.time() - t0
            rate = step / elapsed
            eta = (len(test_times) - step) / rate
            print(f"     Step {step}/{len(test_times)}: {len(step_signals)} sigs, "
                  f"{elapsed:.0f}s elapsed, ~{eta:.0f}s remaining")
    
    elapsed = _time.time() - t0
    total_signals = sum(len(s) for s in signals.values())
    print(f"  ✅ Pre-computed {total_signals:,} signals in {elapsed:.1f}s")
    return signals


# ============================================================================
# PRECOMPUTE HTF — FAST VERSION using searchsorted
# Only precompute for steps that actually have signals (saves 99% of work)
# ============================================================================
def precompute_htf_fast(coin_data, signals):
    """
    Only compute HTF for (step, symbol, signal) combos where a signal exists.
    This is ~1K lookups instead of 630K. Uses searchsorted for fast indexing.
    """
    print("  ⚡ Pre-computing HTF validations (fast — signal-hits only)...")
    t0 = _time.time()
    
    # Pre-build sorted 1h index arrays per coin
    htf_index_arrays = {}
    for symbol, data in coin_data.items():
        df_1h = data.get('1h')
        if df_1h is not None and len(df_1h) > 50:
            htf_index_arrays[symbol] = df_1h
    
    htf_cache = {}
    lookups = 0
    
    # Only process steps that have signals
    for step, step_signals in signals.items():
        if not step_signals:
            continue
        for symbol, (signal, strength, price) in step_signals.items():
            if symbol not in htf_index_arrays:
                continue
            
            df_1h = htf_index_arrays[symbol]
            # We need current_time but we'll get it from test_times
            # Actually we need the test_times array — pass it in
            # WORKAROUND: store step → time mapping in signals dict
            # Better: just pass test_times and do lookup
            
            for sig in ['LONG', 'SHORT']:
                lookups += 1
    
    # Need test_times too — restructure
    print(f"  ℹ️  Would need {lookups:,} HTF lookups — passing to workers inline")
    return htf_cache, lookups


def precompute_htf_v2(coin_data, signals, test_times):
    """
    Pre-compute HTF ONLY for steps where signals exist.
    ~1-2K lookups using searchsorted instead of 630K with .tail(50).
    """
    print("  ⚡ Pre-computing HTF (signal-hits only, searchsorted)...")
    t0 = _time.time()
    
    htf_cache = {}
    lookups = 0
    
    for step, step_signals in signals.items():
        if not step_signals:
            continue
        current_time = test_times[step]
        
        for symbol, (signal, strength, price) in step_signals.items():
            df_1h = coin_data.get(symbol, {}).get('1h')
            if df_1h is None or len(df_1h) < 50:
                continue
            
            for sig in ['LONG', 'SHORT']:
                key = (step, symbol, sig)
                if key in htf_cache:
                    continue
                
                # Use searchsorted for fast index finding
                idx = df_1h.index.searchsorted(current_time, side='right') - 1
                if idx < 49:
                    htf_cache[key] = False
                    continue
                
                htf_before = df_1h.iloc[idx - 49:idx + 1]
                valid, _ = validate_htf(sig, 0.5, htf_before)
                htf_cache[key] = valid
                lookups += 1
    
    elapsed = _time.time() - t0
    print(f"  ✅ Pre-computed {len(htf_cache):,} HTF validations in {elapsed:.1f}s ({lookups:,} lookups)")
    return htf_cache


# ============================================================================
# PRECOMPUTE REGIMES
# ============================================================================
def precompute_regimes(regimes, test_times):
    print("  ⚡ Pre-computing regime lookups...")
    
    sorted_dates = sorted(regimes.keys())
    date_arr = np.array([np.datetime64(d) for d in sorted_dates])
    
    regime_arr = []
    for t in test_times:
        target = np.datetime64(t.date() if hasattr(t, 'date') else t)
        idx = np.searchsorted(date_arr, target, side='right') - 1
        if idx >= 0:
            d = sorted_dates[idx]
            r = regimes[d]
            regime_arr.append({
                'regime': r['regime'],
                'allow_longs': r['allow_longs'],
                'allow_shorts': r['allow_shorts'],
                'size_multiplier': r['size_multiplier'],
            })
        else:
            regime_arr.append({
                'regime': 'BEAR', 'allow_longs': False,
                'allow_shorts': True, 'size_multiplier': 1.0,
            })
    
    print(f"  ✅ {len(regime_arr)} regime entries")
    return regime_arr


# ============================================================================
# SIMULATION ENGINE (parallel worker)
# ============================================================================
def simulate_config(args):
    """Run sim for one config using precomputed signals, HTF, regimes, candle arrays."""
    (config, signals, htf_cache, regime_arr, test_times, time_hours, 
     time_weekdays, coin_candle_data) = args
    
    sl_pct = config['sl']
    tp_pct = config['tp']
    be_pct = config['be']
    be_buffer = config['be_buffer']
    max_pos = config['max_positions']
    cooldown_min = config['cooldown']
    bad_hours = set(config['bad_hours'])
    bad_days = set(config['bad_days'])
    blacklist = set(config['blacklist'])
    test_coins = set(config['test_coins'])
    sideways_action = config.get('sideways_action', 'trade')
    sig_thresh = config['signal_threshold']
    sig_thresh_vol = config['signal_threshold_volatile']
    
    all_trades = []
    open_positions = []
    cooldowns = {}
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0
    
    regime_stats = {}
    coin_stats = {}
    month_stats = {}
    
    n_steps = len(test_times)
    
    for step in range(n_steps):
        hour = time_hours[step]
        weekday = time_weekdays[step]
        
        # ---- Exits ----
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            cdata = coin_candle_data.get(sym)
            if cdata is None:
                continue
            
            time_to_idx = cdata['time_to_idx']
            if step not in time_to_idx:
                continue
            ci = time_to_idx[step]
            h = cdata['high'][ci]
            l = cdata['low'][ci]
            
            # Breakeven
            if not pos.get('be_active', False):
                if pos['side'] == 'SHORT':
                    unr = ((pos['entry'] - l) / pos['entry']) * 100
                else:
                    unr = ((h - pos['entry']) / pos['entry']) * 100
                if unr >= be_pct:
                    pos['be_active'] = True
                    if pos['side'] == 'LONG':
                        pos['sl'] = pos['entry'] * (1 + be_buffer / 100)
                    else:
                        pos['sl'] = pos['entry'] * (1 - be_buffer / 100)
            
            exit_price = None
            exit_reason = None
            
            if pos['side'] == 'LONG':
                if l <= pos['sl']:
                    exit_price, exit_reason = pos['sl'], ('BE' if pos.get('be_active') else 'SL')
                elif h >= pos['tp']:
                    exit_price, exit_reason = pos['tp'], 'TP'
            else:
                if h >= pos['sl']:
                    exit_price, exit_reason = pos['sl'], ('BE' if pos.get('be_active') else 'SL')
                elif l <= pos['tp']:
                    exit_price, exit_reason = pos['tp'], 'TP'
            
            if exit_price:
                if pos['side'] == 'LONG':
                    pnl_pct = ((exit_price - pos['entry']) / pos['entry']) * 100
                else:
                    pnl_pct = ((pos['entry'] - exit_price) / pos['entry']) * 100
                
                fee_cost = pos['value'] * (TRADING_FEE_PCT / 100) * 2
                pnl = pos['value'] * (pnl_pct / 100) - fee_cost
                
                all_trades.append({
                    'symbol': sym, 'side': pos['side'], 'pnl': pnl,
                    'exit_reason': exit_reason, 'regime': pos['regime'],
                })
                capital += pnl
                cooldowns[sym] = step
                positions_to_close.append(pos)
                
                r = pos['regime']
                regime_stats.setdefault(r, {'pnl': 0, 'trades': 0, 'wins': 0})
                regime_stats[r]['pnl'] += pnl
                regime_stats[r]['trades'] += 1
                if pnl > 0: regime_stats[r]['wins'] += 1
                
                coin_stats.setdefault(sym, {'pnl': 0, 'trades': 0, 'wins': 0})
                coin_stats[sym]['pnl'] += pnl
                coin_stats[sym]['trades'] += 1
                if pnl > 0: coin_stats[sym]['wins'] += 1
                
                m_key = f"{test_times[step].year}-{test_times[step].month:02d}"
                month_stats.setdefault(m_key, {'pnl': 0, 'trades': 0, 'wins': 0})
                month_stats[m_key]['pnl'] += pnl
                month_stats[m_key]['trades'] += 1
                if pnl > 0: month_stats[m_key]['wins'] += 1
        
        for pos in positions_to_close:
            open_positions.remove(pos)
        
        if step % 96 == 0:
            if capital > peak_capital:
                peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown:
                max_drawdown = dd
        
        # ---- Entries ----
        if len(open_positions) >= max_pos or capital <= 0:
            continue
        if hour in bad_hours or weekday in bad_days:
            continue
        
        regime_info = regime_arr[step]
        if regime_info['size_multiplier'] <= 0:
            continue
        if sideways_action == 'pause' and regime_info['regime'] == 'SIDEWAYS':
            continue
        
        step_signals = signals.get(step, {})
        
        for symbol, (signal, strength, price) in step_signals.items():
            if len(open_positions) >= max_pos:
                break
            if symbol not in test_coins or symbol in blacklist:
                continue
            if any(p['symbol'] == symbol for p in open_positions):
                continue
            
            is_volatile = any(v in symbol for v in VOLATILE_COINS)
            thresh = sig_thresh_vol if is_volatile else sig_thresh
            if strength < thresh:
                continue
            
            if symbol in cooldowns:
                steps_since = step - cooldowns[symbol]
                if steps_since * 15 < cooldown_min:
                    continue
            
            if signal == 'LONG' and not regime_info['allow_longs']:
                continue
            if signal == 'SHORT' and not regime_info['allow_shorts']:
                continue
            
            # HTF validation (precomputed)
            htf_key = (step, symbol, signal)
            if htf_key in htf_cache and not htf_cache[htf_key]:
                continue
            
            # Entry
            entry_price = price
            risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
            stop_distance = sl_pct / 100
            position_value = risk_amount / stop_distance
            max_pv = capital * (MAX_POSITION_SIZE_PCT / 100) * LEVERAGE
            position_value = min(position_value, max_pv)
            
            if signal == 'SHORT':
                sl_price = entry_price * (1 + sl_pct / 100)
                tp_price = entry_price * (1 - tp_pct / 100)
            else:
                sl_price = entry_price * (1 - sl_pct / 100)
                tp_price = entry_price * (1 + tp_pct / 100)
            
            open_positions.append({
                'symbol': symbol, 'side': signal, 'entry': entry_price,
                'sl': sl_price, 'tp': tp_price, 'value': position_value,
                'regime': regime_info['regime'], 'be_active': False,
            })
    
    # Results
    if not all_trades:
        return {
            'name': config['name'], 'trades': 0, 'wr': 0, 'pnl': 0,
            'pf': 0, 'max_dd': 0, 'kelly': 0, 'avg_trade': 0,
            'regime_stats': {}, 'coin_stats': {}, 'month_stats': {},
            'neg_months': 0, 'total_months': 0,
        }
    
    total_pnl = sum(t['pnl'] for t in all_trades)
    wins = sum(1 for t in all_trades if t['pnl'] > 0)
    losses = len(all_trades) - wins
    wr = wins / len(all_trades) * 100
    
    avg_win = float(np.mean([t['pnl'] for t in all_trades if t['pnl'] > 0])) if wins > 0 else 0
    avg_loss = float(np.mean([t['pnl'] for t in all_trades if t['pnl'] <= 0])) if losses > 0 else 0
    
    gross_profit = sum(t['pnl'] for t in all_trades if t['pnl'] > 0)
    gross_loss = abs(sum(t['pnl'] for t in all_trades if t['pnl'] <= 0))
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    if wins > 0 and losses > 0 and avg_loss != 0:
        w = wr / 100
        rr = abs(avg_win / avg_loss)
        kelly = (w * rr - (1 - w)) / rr * 100
    else:
        kelly = 0
    
    neg_months = sum(1 for m in month_stats.values() if m['pnl'] < 0)
    
    return {
        'name': config['name'],
        'trades': len(all_trades),
        'wr': wr,
        'pnl': total_pnl,
        'pf': pf,
        'max_dd': max_drawdown,
        'kelly': kelly,
        'avg_trade': total_pnl / len(all_trades),
        'regime_stats': regime_stats,
        'coin_stats': coin_stats,
        'month_stats': month_stats,
        'neg_months': neg_months,
        'total_months': len(month_stats),
    }


# ============================================================================
# MAIN
# ============================================================================
def main():
    t_start = _time.time()
    n_cores = cpu_count()
    
    configs = make_configs()
    
    print("=" * 100)
    print(f"  🚀 1-YEAR OPTIMIZATION v2 — FIXED TURBO")
    print(f"  {len(configs)} configs × {DAYS} days | {n_cores} CPU cores (M4 Pro)")
    print(f"  Fix: HTF precompute uses searchsorted on signal-hits only (~2K vs 630K)")
    print("=" * 100)
    
    # ---- Load data ----
    print("\n📊 Loading cached data...")
    btc_daily = load_cached('BTCUSDT', '1d')
    print(f"  BTC daily: {len(btc_daily)} candles")
    regimes = classify_btc_regime(btc_daily)
    
    all_coins = list(set(BASELINE['test_coins']))
    coin_data = {}
    for sym in all_coins:
        df_15m = load_cached(sym, '15m')
        df_1h = load_cached(sym, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None:
                df_1h = add_all_indicators(df_1h)
            coin_data[sym] = {'15m': df_15m, '1h': df_1h}
            print(f"  {sym}: {len(df_15m)} 15m candles")
    print(f"✅ Loaded {len(coin_data)} coins")
    
    # ---- Build test times ----
    all_times = set()
    for sym, data in coin_data.items():
        all_times.update(data['15m'].index)
    all_times = sorted(all_times)
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=DAYS))
    test_times = [t for t in all_times if t >= cutoff]
    print(f"\n📐 Test period: {len(test_times)} time steps ({test_times[0]} → {test_times[-1]})")
    
    # ---- PHASE 1: Precompute signals (145s) ----
    print(f"\n🔥 PHASE 1: Signal precomputation (~145s)...")
    t1 = _time.time()
    signals = precompute_signals(coin_data, test_times)
    t1_elapsed = _time.time() - t1
    print(f"   Signal precomputation: {t1_elapsed:.1f}s")
    
    # ---- PHASE 2: Precompute HTF (FAST — signal hits only) ----
    print(f"\n🔥 PHASE 2: HTF precomputation (fast)...")
    t2 = _time.time()
    htf_cache = precompute_htf_v2(coin_data, signals, test_times)
    t2_elapsed = _time.time() - t2
    print(f"   HTF precomputation: {t2_elapsed:.1f}s")
    
    # ---- Precompute regimes ----
    regime_arr = precompute_regimes(regimes, test_times)
    
    # ---- Time metadata ----
    time_hours = [t.hour for t in test_times]
    time_weekdays = [t.weekday() for t in test_times]
    
    # ---- Build lightweight candle data (numpy arrays) ----
    coin_candle_data = {}
    for sym, data in coin_data.items():
        df = data['15m']
        time_to_idx = {}
        for step, t in enumerate(test_times):
            if t in df.index:
                time_to_idx[step] = df.index.get_loc(t)
        
        coin_candle_data[sym] = {
            'high': df['high'].values,
            'low': df['low'].values,
            'time_to_idx': time_to_idx,
        }
    
    # ---- PHASE 3: Parallel simulation ----
    print(f"\n🔥 PHASE 3: Parallel simulation ({len(configs)} configs × {n_cores} cores)...")
    t3 = _time.time()
    
    worker_args = [
        (cfg, signals, htf_cache, regime_arr, test_times, time_hours, 
         time_weekdays, coin_candle_data)
        for cfg in configs
    ]
    
    n_workers = min(n_cores, len(configs))
    print(f"   Spawning {n_workers} workers...")
    
    with Pool(processes=n_workers) as pool:
        results = pool.map(simulate_config, worker_args)
    
    t3_elapsed = _time.time() - t3
    print(f"   Parallel simulation: {t3_elapsed:.1f}s ({t3_elapsed/len(configs):.1f}s per config)")
    
    total_time = _time.time() - t_start
    print(f"\n⏱️  TOTAL TIME: {total_time:.1f}s")
    
    # ---- RESULTS TABLE ----
    baseline = results[0]
    
    print("\n" + "=" * 140)
    print(f"  {'#':>2} {'CONFIG':<35} | {'Trades':>6} | {'WR':>6} | {'PnL':>10} | {'PF':>5} | {'DD':>6} | {'Kelly':>6} | {'$/Trade':>8} | {'NegMo':>5} | {'ΔPnL':>9}")
    print("  " + "─" * 138)
    
    best_pnl_idx = max(range(1, len(results)), key=lambda i: results[i]['pnl'])
    
    for i, r in enumerate(results):
        delta = r['pnl'] - baseline['pnl']
        delta_str = f"${delta:+.2f}" if i > 0 else "BASE"
        marker = "🏆" if i == best_pnl_idx else "  "
        print(f"{marker}{i:>2} {r['name']:<35} | {r['trades']:>6} | {r['wr']:>5.1f}% | ${r['pnl']:>+8.2f} | {r['pf']:>5.2f} | {r['max_dd']:>5.1f}% | {r['kelly']:>5.1f}% | ${r['avg_trade']:>+7.3f} | {r['neg_months']}/{r['total_months']:>2} | {delta_str:>9}")
    
    # ---- RANKINGS ----
    print("\n" + "=" * 140)
    print("  📊 OPTIMIZATION RANKINGS")
    print("=" * 140)
    
    ranked_pnl = sorted(results[1:], key=lambda x: x['pnl'], reverse=True)
    print(f"\n  🏆 TOP 5 by PnL:")
    for i, r in enumerate(ranked_pnl[:5]):
        delta = r['pnl'] - baseline['pnl']
        print(f"     {i+1}. {r['name']}: ${r['pnl']:+.2f} (Δ${delta:+.2f}), PF {r['pf']:.2f}, DD {r['max_dd']:.1f}%")
    
    ranked_pf = sorted(results[1:], key=lambda x: x['pf'], reverse=True)
    print(f"\n  🏆 TOP 5 by Profit Factor:")
    for i, r in enumerate(ranked_pf[:5]):
        print(f"     {i+1}. {r['name']}: PF {r['pf']:.2f}, ${r['pnl']:+.2f}, DD {r['max_dd']:.1f}%")
    
    ranked_dd = sorted(results[1:], key=lambda x: x['max_dd'])
    print(f"\n  🏆 TOP 5 by Lowest Drawdown:")
    for i, r in enumerate(ranked_dd[:5]):
        print(f"     {i+1}. {r['name']}: DD {r['max_dd']:.1f}%, ${r['pnl']:+.2f}, PF {r['pf']:.2f}")
    
    ranked_avg = sorted(results[1:], key=lambda x: x['avg_trade'], reverse=True)
    print(f"\n  🏆 TOP 5 by $/Trade (edge quality):")
    for i, r in enumerate(ranked_avg[:5]):
        print(f"     {i+1}. {r['name']}: ${r['avg_trade']:.3f}/trade, ${r['pnl']:+.2f}")
    
    # ---- SIDEWAYS ANALYSIS ----
    print(f"\n  📊 SIDEWAYS REGIME ANALYSIS:")
    for r in results:
        sw = r['regime_stats'].get('SIDEWAYS', {'pnl': 0, 'trades': 0})
        bear = r['regime_stats'].get('BEAR', {'pnl': 0, 'trades': 0})
        if sw['trades'] > 0:
            sw_avg = sw['pnl'] / sw['trades']
            print(f"     {r['name']:<35}: SW {sw['trades']:>3}t, ${sw['pnl']:>+7.2f} (${sw_avg:.3f}/t) | BEAR ${bear['pnl']:>+7.2f}")
        else:
            print(f"     {r['name']:<35}: SW PAUSED | BEAR ${bear['pnl']:>+7.2f}")
    
    # ---- COIN for best config ----
    best = ranked_pnl[0]
    print(f"\n  🪙 COIN BREAKDOWN — {best['name']}:")
    for sym in sorted(best['coin_stats'].keys()):
        cs = best['coin_stats'][sym]
        wr = cs['wins'] / cs['trades'] * 100 if cs['trades'] > 0 else 0
        emoji = "✅" if cs['pnl'] > 0 else "❌"
        print(f"     {emoji} {sym:<18}: {cs['trades']:>3} trades, {wr:>5.1f}% WR, ${cs['pnl']:>+7.2f}")
    
    # ---- MONTHLY for best config ----
    print(f"\n  📅 MONTHLY — {best['name']}:")
    for m in sorted(best['month_stats'].keys()):
        ms = best['month_stats'][m]
        wr = ms['wins'] / ms['trades'] * 100 if ms['trades'] > 0 else 0
        emoji = "✅" if ms['pnl'] > 0 else "❌"
        print(f"     {emoji} {m}: {ms['trades']:>3} trades, {wr:>5.1f}% WR, ${ms['pnl']:>+7.2f}")
    
    # ---- RECOMMENDATION ----
    print("\n" + "=" * 140)
    print("  🎯 RECOMMENDATION")
    print("=" * 140)
    
    # Score = PnL × (1 - DD/100) — rewards PnL, penalizes high DD
    scored = [(r, r['pnl'] * (1 - r['max_dd']/100)) for r in results[1:]]
    scored.sort(key=lambda x: x[1], reverse=True)
    rec = scored[0][0]
    
    print(f"\n  Best risk-adjusted config: {rec['name']}")
    print(f"  PnL: ${rec['pnl']:+.2f} | PF: {rec['pf']:.2f} | DD: {rec['max_dd']:.1f}% | Kelly: {rec['kelly']:.1f}%")
    delta = rec['pnl'] - baseline['pnl']
    print(f"  Improvement over v2.6.0: Δ${delta:+.2f} PnL, Δ{rec['max_dd'] - baseline['max_dd']:+.1f}% DD")
    
    print("\n  Runner-ups:")
    for r, score in scored[1:4]:
        delta = r['pnl'] - baseline['pnl']
        print(f"     {r['name']}: ${r['pnl']:+.2f} (Δ${delta:+.2f}), PF {r['pf']:.2f}, DD {r['max_dd']:.1f}%, Score {score:.2f}")
    
    print("\n" + "=" * 140)


if __name__ == '__main__':
    main()
