#!/usr/bin/env python3
"""
1-Year Optimization — TURBO Edition
Uses multiprocessing (14 cores) + precomputed signals for 10x+ speedup
Apple M4 Pro optimized
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from copy import deepcopy
from multiprocessing import Pool, cpu_count
import time as _time

# Import shared functions from backtest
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
# CONFIGS TO TEST
# ============================================================================
def make_configs():
    configs = []
    
    # 0. Baseline
    configs.append(deepcopy(BASELINE))
    
    # 1. Blacklist DOTUSDT
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 1: +Blacklist DOT'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x != 'DOTUSDT']
    configs.append(c)
    
    # 2. Blacklist NEARUSDT
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 2: +Blacklist NEAR'
    c['blacklist'] = BASELINE['blacklist'] + ['NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x != 'NEARUSDT']
    configs.append(c)
    
    # 3. Blacklist both DOT + NEAR
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 3: +Blacklist DOT+NEAR'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    configs.append(c)
    
    # 4. Pause in SIDEWAYS
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 4: Pause SIDEWAYS'
    c['sideways_action'] = 'pause'
    configs.append(c)
    
    # 5. DOT+NEAR blacklist + Pause SIDEWAYS
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 5: DOT+NEAR + Pause SW'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['sideways_action'] = 'pause'
    configs.append(c)
    
    # 6. Max positions 5→3
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 6: Max pos 5→3'
    c['max_positions'] = 3
    configs.append(c)
    
    # 7. Signal threshold 0.50/0.45
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 7: Signal 0.50/0.45'
    c['signal_threshold'] = 0.50
    c['signal_threshold_volatile'] = 0.45
    configs.append(c)
    
    # 8. Add bad hours 1,2
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 8: +Bad hours 1,2'
    c['bad_hours'] = [0, 1, 2, 3, 4, 6, 20, 21]
    configs.append(c)
    
    # 9. COMBINED: DOT+NEAR + signal 0.50 + pause SW
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 9: COMBINED (DOT+NEAR+sig+SW)'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['sideways_action'] = 'pause'
    c['signal_threshold'] = 0.50
    c['signal_threshold_volatile'] = 0.45
    configs.append(c)
    
    # 10. SL 0.6%
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 10: SL 0.6%'
    c['sl'] = 0.6
    configs.append(c)
    
    # 11. SL 1.0%
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 11: SL 1.0%'
    c['sl'] = 1.0
    configs.append(c)
    
    # 12. TP 5.0%
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 12: TP 5.0%'
    c['tp'] = 5.0
    configs.append(c)
    
    # 13. TP 7.0%
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 13: TP 7.0%'
    c['tp'] = 7.0
    configs.append(c)
    
    # 14. Cooldown 90min
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 14: Cooldown 90min'
    c['cooldown'] = 90
    configs.append(c)
    
    # 15. BEST: DOT+NEAR blacklist + bad hours 1,2 (the two biggest wins)
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 15: DOT+NEAR + hours 1,2'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['bad_hours'] = [0, 1, 2, 3, 4, 6, 20, 21]
    configs.append(c)
    
    # 16. ULTIMATE: DOT+NEAR + hours 1,2 + SL/TP sweep winner
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 16: ULTIMATE'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['bad_hours'] = [0, 1, 2, 3, 4, 6, 20, 21]
    c['sl'] = 0.6
    configs.append(c)
    
    return configs


# ============================================================================
# PRECOMPUTE ALL SIGNALS (the expensive part — done once, shared across configs)
# ============================================================================
def precompute_signals(coin_data, test_times):
    """
    Pre-generate all signals for every (time, coin) combination.
    This is the most expensive computation — do it ONCE.
    Returns: dict[time_idx][symbol] = (signal, strength, price)
    """
    print("  ⚡ Pre-computing signals for ALL time steps × coins...")
    t0 = _time.time()
    
    # Build quick index lookup per coin
    coin_indices = {}
    for symbol, data in coin_data.items():
        df = data['15m']
        # Create a set for O(1) lookup
        coin_indices[symbol] = {t: df.index.get_loc(t) for t in df.index}
    
    total = len(test_times) * len(coin_data)
    signals = {}  # time_idx -> {symbol: (signal, strength, price)}
    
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
            print(f"     Step {step}/{len(test_times)}: {len(step_signals)} signals, "
                  f"{elapsed:.0f}s elapsed, ~{eta:.0f}s remaining")
    
    elapsed = _time.time() - t0
    total_signals = sum(len(s) for s in signals.values())
    print(f"  ✅ Pre-computed {total_signals:,} signals in {elapsed:.1f}s")
    return signals


# ============================================================================
# PRECOMPUTE HTF VALIDATION
# ============================================================================
def precompute_htf(coin_data, test_times):
    """Pre-compute HTF validation for all (time, coin, signal_type) combos"""
    print("  ⚡ Pre-computing HTF validations...")
    t0 = _time.time()
    
    htf_cache = {}  # (step, symbol, signal_type) -> bool
    
    for symbol, data in coin_data.items():
        df_1h = data.get('1h')
        if df_1h is None or len(df_1h) <= 50:
            continue
        
        # Build 1h index lookup
        h_times = set(df_1h.index)
        
        for step, current_time in enumerate(test_times):
            # Find closest 1h candle on or before current_time
            htf_before = df_1h[df_1h.index <= current_time].tail(50)
            if len(htf_before) < 50:
                continue
            
            for sig in ['LONG', 'SHORT']:
                valid, _ = validate_htf(sig, 0.5, htf_before)
                htf_cache[(step, symbol, sig)] = valid
    
    elapsed = _time.time() - t0
    print(f"  ✅ Pre-computed {len(htf_cache):,} HTF validations in {elapsed:.1f}s")
    return htf_cache


# ============================================================================
# PRECOMPUTE REGIME LOOKUP ARRAY
# ============================================================================
def precompute_regimes(regimes, test_times):
    """Convert regime dict to fast array lookup by step index"""
    print("  ⚡ Pre-computing regime lookups...")
    
    # For each test_time, find the regime
    regime_arr = []
    sorted_dates = sorted(regimes.keys())
    
    for t in test_times:
        target_date = t.date() if hasattr(t, 'date') else t
        best = None
        for d in sorted_dates:
            if d <= target_date:
                best = d
        if best:
            r = regimes[best]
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
# FAST SIMULATION ENGINE (uses precomputed data)
# ============================================================================
def simulate_config(args):
    """
    Run simulation for a single config using precomputed signals.
    This is what runs in parallel across cores.
    """
    config, signals, htf_cache, regime_arr, test_times, time_hours, time_weekdays = args
    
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
    
    # Use config-level thresholds to filter precomputed signals
    sig_thresh = config['signal_threshold']
    sig_thresh_vol = config['signal_threshold_volatile']
    
    all_trades = []
    open_positions = []
    cooldowns = {}  # symbol -> step index
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0
    
    # Per-category stats
    regime_stats = {}
    coin_stats = {}
    month_stats = {}
    
    # Precompute candle data as numpy arrays for fast exit checking
    # coin_candles[symbol] = {'high': np.array, 'low': np.array, 'time_idx': dict}
    # This is populated from the precomputed signals data
    
    for step in range(len(test_times)):
        current_time = test_times[step]
        hour = time_hours[step]
        weekday = time_weekdays[step]
        
        # ---- Check exits ----
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            candle_high = pos.get('_candle_highs')
            candle_low = pos.get('_candle_lows')
            candle_idx = pos.get('_candle_idx')
            
            if candle_idx is None or step not in candle_idx:
                continue
            
            ci = candle_idx[step]
            h = candle_high[ci]
            l = candle_low[ci]
            
            # Breakeven check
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
                
                # Stats
                r = pos['regime']
                regime_stats.setdefault(r, {'pnl': 0, 'trades': 0, 'wins': 0})
                regime_stats[r]['pnl'] += pnl
                regime_stats[r]['trades'] += 1
                if pnl > 0: regime_stats[r]['wins'] += 1
                
                coin_stats.setdefault(sym, {'pnl': 0, 'trades': 0, 'wins': 0})
                coin_stats[sym]['pnl'] += pnl
                coin_stats[sym]['trades'] += 1
                if pnl > 0: coin_stats[sym]['wins'] += 1
                
                m = current_time.strftime('%Y-%m')
                month_stats.setdefault(m, {'pnl': 0, 'trades': 0, 'wins': 0})
                month_stats[m]['pnl'] += pnl
                month_stats[m]['trades'] += 1
                if pnl > 0: month_stats[m]['wins'] += 1
        
        for pos in positions_to_close:
            open_positions.remove(pos)
        
        # DD tracking
        if step % 96 == 0:
            if capital > peak_capital:
                peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown:
                max_drawdown = dd
        
        # ---- Entries ----
        if len(open_positions) >= max_pos or capital <= 0:
            continue
        
        # Fast filters that don't need signal computation
        if hour in bad_hours:
            continue
        if weekday in bad_days:
            continue
        
        regime_info = regime_arr[step]
        if regime_info['size_multiplier'] <= 0:
            continue
        if sideways_action == 'pause' and regime_info['regime'] == 'SIDEWAYS':
            continue
        
        # Get precomputed signals for this step
        step_signals = signals.get(step, {})
        
        for symbol, (signal, strength, price) in step_signals.items():
            if len(open_positions) >= max_pos:
                break
            if symbol not in test_coins:
                continue
            if symbol in blacklist:
                continue
            if any(p['symbol'] == symbol for p in open_positions):
                continue
            
            # Signal threshold check
            is_volatile = any(v in symbol for v in VOLATILE_COINS)
            thresh = sig_thresh_vol if is_volatile else sig_thresh
            if strength < thresh:
                continue
            
            # Cooldown
            if symbol in cooldowns:
                steps_since = step - cooldowns[symbol]
                mins_since = steps_since * 15  # 15m candles
                if mins_since < cooldown_min:
                    continue
            
            # Direction filter
            if signal == 'LONG' and not regime_info['allow_longs']:
                continue
            if signal == 'SHORT' and not regime_info['allow_shorts']:
                continue
            
            # HTF validation (precomputed)
            htf_key = (step, symbol, signal)
            if htf_key in htf_cache:
                if not htf_cache[htf_key]:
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
            
            regime_name = regime_info['regime']
            
            open_positions.append({
                'symbol': symbol, 'side': signal, 'entry': entry_price,
                'sl': sl_price, 'tp': tp_price, 'value': position_value,
                'entry_time': current_time, 'regime': regime_name,
                'be_active': False,
                '_candle_highs': None,  # Will be set below
                '_candle_lows': None,
                '_candle_idx': None,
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
    
    avg_win = np.mean([t['pnl'] for t in all_trades if t['pnl'] > 0]) if wins > 0 else 0
    avg_loss = np.mean([t['pnl'] for t in all_trades if t['pnl'] <= 0]) if losses > 0 else 0
    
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
# FAST SIMULATION (without candle array refs — simpler approach)  
# ============================================================================
def simulate_config_v2(args):
    """
    Simulation using precomputed signals + direct candle lookups from shared arrays.
    Avoids passing huge DataFrames to each process.
    """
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
        
        # ---- Check exits ----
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
                mins_since = steps_since * 15
                if mins_since < cooldown_min:
                    continue
            
            if signal == 'LONG' and not regime_info['allow_longs']:
                continue
            if signal == 'SHORT' and not regime_info['allow_shorts']:
                continue
            
            htf_key = (step, symbol, signal)
            if htf_key in htf_cache and not htf_cache[htf_key]:
                continue
            
            # Entry!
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
    print(f"  🚀 1-YEAR TURBO OPTIMIZATION — v2.6.0 → v2.7.0")
    print(f"  {len(configs)} configs × {DAYS} days | {n_cores} CPU cores (M4 Pro)")
    print(f"  Strategy: precompute signals ONCE → parallel simulate configs")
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
    
    # ---- PHASE 1: Precompute signals (the expensive part — done ONCE) ----
    print(f"\n🔥 PHASE 1: Signal precomputation (single-threaded, ~90s)...")
    t1 = _time.time()
    signals = precompute_signals(coin_data, test_times)
    t1_elapsed = _time.time() - t1
    print(f"   Signal precomputation: {t1_elapsed:.1f}s")
    
    # ---- PHASE 2: Precompute HTF (also expensive) ----
    print(f"\n🔥 PHASE 2: HTF precomputation...")
    t2 = _time.time()
    htf_cache = precompute_htf(coin_data, test_times)
    t2_elapsed = _time.time() - t2
    print(f"   HTF precomputation: {t2_elapsed:.1f}s")
    
    # ---- Precompute regime array ----
    regime_arr = precompute_regimes(regimes, test_times)
    
    # ---- Precompute time metadata ----
    time_hours = [t.hour for t in test_times]
    time_weekdays = [t.weekday() for t in test_times]
    
    # ---- Build lightweight candle data for parallel workers ----
    # Convert DataFrames to simple dicts with numpy arrays
    coin_candle_data = {}
    for sym, data in coin_data.items():
        df = data['15m']
        # Map test_times step index → df row index
        time_to_idx = {}
        for step, t in enumerate(test_times):
            if t in df.index:
                time_to_idx[step] = df.index.get_loc(t)
        
        coin_candle_data[sym] = {
            'high': df['high'].values,
            'low': df['low'].values,
            'time_to_idx': time_to_idx,
        }
    
    # ---- PHASE 3: Parallel simulation across all configs ----
    print(f"\n🔥 PHASE 3: Parallel simulation ({len(configs)} configs × {n_cores} cores)...")
    t3 = _time.time()
    
    # Prepare args for each worker
    worker_args = [
        (cfg, signals, htf_cache, regime_arr, test_times, time_hours, 
         time_weekdays, coin_candle_data)
        for cfg in configs
    ]
    
    # Use min(n_cores, len(configs)) workers
    n_workers = min(n_cores, len(configs))
    print(f"   Spawning {n_workers} workers...")
    
    with Pool(processes=n_workers) as pool:
        results = pool.map(simulate_config_v2, worker_args)
    
    t3_elapsed = _time.time() - t3
    print(f"   Parallel simulation: {t3_elapsed:.1f}s ({t3_elapsed/len(configs):.1f}s per config)")
    
    total_time = _time.time() - t_start
    print(f"\n⏱️  TOTAL TIME: {total_time:.1f}s (vs ~32min single-threaded = {32*60/total_time:.1f}x speedup)")
    
    # ---- RESULTS TABLE ----
    baseline = results[0]
    
    print("\n" + "=" * 130)
    print(f"  {'#':>2} {'CONFIG':<32} | {'Trades':>6} | {'WR':>6} | {'PnL':>10} | {'PF':>5} | {'DD':>6} | {'Kelly':>6} | {'$/Trade':>8} | {'NegMo':>5} | {'ΔPnL':>9}")
    print("  " + "─" * 128)
    
    for i, r in enumerate(results):
        delta = r['pnl'] - baseline['pnl']
        delta_str = f"${delta:+.2f}" if i > 0 else "BASE"
        marker = "🏆" if i > 0 and r['pnl'] == max(x['pnl'] for x in results[1:]) else "  "
        print(f"{marker}{i:>2} {r['name']:<32} | {r['trades']:>6} | {r['wr']:>5.1f}% | ${r['pnl']:>+8.2f} | {r['pf']:>5.2f} | {r['max_dd']:>5.1f}% | {r['kelly']:>5.1f}% | ${r['avg_trade']:>+7.3f} | {r['neg_months']}/{r['total_months']:>2} | {delta_str:>9}")
    
    # ---- RANKINGS ----
    print("\n" + "=" * 130)
    print("  📊 OPTIMIZATION RANKINGS")
    print("=" * 130)
    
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
            print(f"     {r['name']:<32}: SW {sw['trades']:>3} trades, ${sw['pnl']:>+7.2f} (${sw_avg:.3f}/t) | BEAR ${bear['pnl']:>+7.2f}")
        else:
            print(f"     {r['name']:<32}: SW PAUSED | BEAR ${bear['pnl']:>+7.2f}")
    
    # ---- COIN ANALYSIS for best config ----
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
    print("\n" + "=" * 130)
    print("  🎯 RECOMMENDATION")
    print("=" * 130)
    
    # Find best balance of PnL + low DD
    # Score = PnL × (1 - DD/100) — rewards high PnL, penalizes high DD
    scored = [(r, r['pnl'] * (1 - r['max_dd']/100)) for r in results[1:]]
    scored.sort(key=lambda x: x[1], reverse=True)
    rec = scored[0][0]
    
    print(f"\n  Best risk-adjusted config: {rec['name']}")
    print(f"  PnL: ${rec['pnl']:+.2f} | PF: {rec['pf']:.2f} | DD: {rec['max_dd']:.1f}% | Kelly: {rec['kelly']:.1f}%")
    delta = rec['pnl'] - baseline['pnl']
    print(f"  Improvement over v2.6.0: Δ${delta:+.2f} PnL, Δ{rec['max_dd'] - baseline['max_dd']:+.1f}% DD")
    
    print("\n" + "=" * 130)


if __name__ == '__main__':
    main()
