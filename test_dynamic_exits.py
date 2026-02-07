#!/usr/bin/env python3
"""
Dynamic Exit Simulation — Test signal-based early exits on 1yr data.

Tests:
  1. BASELINE: Fixed SL 0.8%, TP 8.0% (v2.8.0)
  2. COUNTER_EXIT: Close if opposing signal appears while in profit
  3. TRAILING_2PCT: Trail SL after +2% unrealized
  4. TRAILING_3PCT: Trail SL after +3% unrealized
  5. HYBRID: Counter-signal exit only after +1% profit, else hold
  6. TIME_EXIT: Close at profit after 48h if no TP reached
  7. RSI_EXIT: Close SHORT if RSI < 30, LONG if RSI > 70 (while in profit)
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from datetime import timedelta
from copy import deepcopy
from multiprocessing import Pool, cpu_count
import time as _time

from backtest_v231 import (
    add_all_indicators, generate_signal, classify_btc_regime,
    validate_htf,
    STARTING_CAPITAL, LEVERAGE, TRADING_FEE_PCT,
    RISK_PER_TRADE_PCT, MAX_POSITION_SIZE_PCT,
    VOLATILE_COINS, BLACKLISTED_PAIRS,
)
from download_data import load_cached

DAYS = 365
TEST_COINS = ['DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT',
              'WIFUSDT', 'XRPUSDT', 'ALGOUSDT']
BLACKLIST = set(list(BLACKLISTED_PAIRS) + ['DOTUSDT', 'NEARUSDT'])
BAD_HOURS = {0, 3, 4, 6, 20, 21}
BAD_DAYS = {0, 2, 4, 6}

EXIT_CONFIGS = [
    {'name': 'BASELINE v2.8.0 (fixed TP8/SL0.8)',
     'mode': 'fixed'},
    
    {'name': 'COUNTER_EXIT: close on opposing signal if in profit',
     'mode': 'counter_exit', 'min_profit_pct': 0.0},
    
    {'name': 'COUNTER_EXIT_1PCT: opposing signal + >1% profit',
     'mode': 'counter_exit', 'min_profit_pct': 1.0},
    
    {'name': 'COUNTER_EXIT_2PCT: opposing signal + >2% profit',
     'mode': 'counter_exit', 'min_profit_pct': 2.0},
    
    {'name': 'TRAILING_2PCT: trail SL (1% callback) after +2%',
     'mode': 'trailing', 'activation_pct': 2.0, 'callback_pct': 1.0},
    
    {'name': 'TRAILING_3PCT: trail SL (1.5% callback) after +3%',
     'mode': 'trailing', 'activation_pct': 3.0, 'callback_pct': 1.5},
    
    {'name': 'TRAILING_4PCT: trail SL (2% callback) after +4%',
     'mode': 'trailing', 'activation_pct': 4.0, 'callback_pct': 2.0},
    
    {'name': 'TIME_EXIT_24H: close at profit after 24h',
     'mode': 'time_exit', 'max_bars': 96, 'min_profit_pct': 0.0},
    
    {'name': 'TIME_EXIT_48H: close at profit after 48h',
     'mode': 'time_exit', 'max_bars': 192, 'min_profit_pct': 0.0},
    
    {'name': 'RSI_EXIT: close if RSI extreme + in profit',
     'mode': 'rsi_exit', 'min_profit_pct': 0.5},
    
    {'name': 'HYBRID: trail 2% + counter-signal at >1%',
     'mode': 'hybrid', 'trail_activation': 2.0, 'trail_callback': 1.0,
     'counter_min_profit': 1.0},
    
    {'name': 'HYBRID_V2: trail 3% + RSI extreme exit',
     'mode': 'hybrid_v2', 'trail_activation': 3.0, 'trail_callback': 1.5,
     'rsi_min_profit': 0.5},
]


def simulate_exit_strategy(args):
    (config, signals, htf_cache, regime_arr, test_times, time_hours,
     time_weekdays, coin_candle_data, coin_rsi_data) = args
    
    mode = config['mode']
    sl_pct = 0.8; tp_pct = 8.0
    max_pos = 5; cooldown_min = 60
    sig_thresh = 0.45; sig_thresh_vol = 0.40
    
    all_trades = []; open_positions = []; cooldowns = {}
    capital = STARTING_CAPITAL; peak_capital = STARTING_CAPITAL; max_drawdown = 0.0
    month_stats = {}
    
    # Track exit reasons
    exit_reasons = {'SL': 0, 'TP': 0, 'COUNTER': 0, 'TRAIL': 0, 'TIME': 0, 'RSI': 0}
    
    # Stats for "profit that was lost" tracking
    max_unrealized_profits = []
    
    for step in range(len(test_times)):
        hour = time_hours[step]; weekday = time_weekdays[step]
        
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            cdata = coin_candle_data.get(sym)
            if cdata is None or step not in cdata['time_to_idx']:
                continue
            ci = cdata['time_to_idx'][step]
            h = cdata['high'][ci]; l = cdata['low'][ci]; c = cdata['close'][ci]
            
            # Track unrealized P&L
            if pos['side'] == 'SHORT':
                unrealized_pct = (pos['entry'] - c) / pos['entry'] * 100
                best_pct = (pos['entry'] - l) / pos['entry'] * 100
            else:
                unrealized_pct = (c - pos['entry']) / pos['entry'] * 100
                best_pct = (h - pos['entry']) / pos['entry'] * 100
            
            pos['max_profit'] = max(pos.get('max_profit', 0), best_pct)
            pos['bars_held'] = pos.get('bars_held', 0) + 1
            
            # === FIXED SL/TP CHECK (always active) ===
            exit_price = exit_reason = None
            if pos['side'] == 'LONG':
                if l <= pos['sl']: exit_price, exit_reason = pos['sl'], 'SL'
                elif h >= pos['tp']: exit_price, exit_reason = pos['tp'], 'TP'
            else:
                if h >= pos['sl']: exit_price, exit_reason = pos['sl'], 'SL'
                elif l <= pos['tp']: exit_price, exit_reason = pos['tp'], 'TP'
            
            # === DYNAMIC EXIT CHECKS (only if fixed SL/TP didn't trigger) ===
            if exit_price is None:
                # Trailing stop logic
                if mode in ('trailing', 'hybrid', 'hybrid_v2'):
                    act_pct = config.get('trail_activation', config.get('activation_pct', 3.0))
                    cb_pct = config.get('trail_callback', config.get('callback_pct', 1.5))
                    
                    if pos['max_profit'] >= act_pct:
                        if not pos.get('trailing_active', False):
                            pos['trailing_active'] = True
                        
                        if pos['side'] == 'SHORT':
                            trail_stop = pos['entry'] * (1 - (pos['max_profit'] - cb_pct) / 100)
                            if trail_stop < pos['sl']:  # tighter than original SL
                                pos['trail_sl'] = trail_stop
                                if h >= trail_stop:
                                    exit_price = trail_stop
                                    exit_reason = 'TRAIL'
                        else:
                            trail_stop = pos['entry'] * (1 + (pos['max_profit'] - cb_pct) / 100)
                            if trail_stop > pos['sl']:
                                pos['trail_sl'] = trail_stop
                                if l <= trail_stop:
                                    exit_price = trail_stop
                                    exit_reason = 'TRAIL'
                
                # Counter-signal exit
                if exit_price is None and mode in ('counter_exit', 'hybrid'):
                    min_prof = config.get('counter_min_profit', config.get('min_profit_pct', 0.0))
                    if unrealized_pct > min_prof:
                        step_sigs = signals.get(step, {})
                        if sym in step_sigs:
                            sig_dir, sig_str, _ = step_sigs[sym]
                            # Opposing signal while we're in profit
                            if (pos['side'] == 'SHORT' and sig_dir == 'LONG' and sig_str >= 0.40) or \
                               (pos['side'] == 'LONG' and sig_dir == 'SHORT' and sig_str >= 0.40):
                                exit_price = c  # market close
                                exit_reason = 'COUNTER'
                
                # RSI extreme exit
                if exit_price is None and mode in ('rsi_exit', 'hybrid_v2'):
                    min_prof = config.get('rsi_min_profit', config.get('min_profit_pct', 0.5))
                    if unrealized_pct > min_prof:
                        rsi_data = coin_rsi_data.get(sym)
                        if rsi_data is not None and ci < len(rsi_data):
                            rsi = rsi_data[ci]
                            if not np.isnan(rsi):
                                # SHORT position: RSI very oversold = momentum exhausted, take profit
                                # LONG position: RSI very overbought = take profit
                                if (pos['side'] == 'SHORT' and rsi < 25) or \
                                   (pos['side'] == 'LONG' and rsi > 75):
                                    exit_price = c
                                    exit_reason = 'RSI'
                
                # Time-based exit
                if exit_price is None and mode == 'time_exit':
                    max_bars = config.get('max_bars', 192)
                    min_prof = config.get('min_profit_pct', 0.0)
                    if pos['bars_held'] >= max_bars and unrealized_pct > min_prof:
                        exit_price = c
                        exit_reason = 'TIME'
            
            if exit_price:
                if pos['side'] == 'LONG':
                    pnl_pct = (exit_price - pos['entry']) / pos['entry'] * 100
                else:
                    pnl_pct = (pos['entry'] - exit_price) / pos['entry'] * 100
                fee_cost = pos['value'] * (TRADING_FEE_PCT / 100) * 2
                pnl = pos['value'] * (pnl_pct / 100) - fee_cost
                
                all_trades.append({'pnl': pnl, 'exit_reason': exit_reason,
                                   'max_unrealized': pos.get('max_profit', 0),
                                   'bars_held': pos.get('bars_held', 0)})
                capital += pnl; cooldowns[sym] = step; positions_to_close.append(pos)
                exit_reasons[exit_reason] = exit_reasons.get(exit_reason, 0) + 1
                max_unrealized_profits.append(pos.get('max_profit', 0))
                
                mo = f"{test_times[step].year}-{test_times[step].month:02d}"
                month_stats.setdefault(mo, {'pnl': 0, 'trades': 0, 'wins': 0})
                month_stats[mo]['pnl'] += pnl; month_stats[mo]['trades'] += 1
                if pnl > 0: month_stats[mo]['wins'] += 1
        
        for pos in positions_to_close: open_positions.remove(pos)
        
        if step % 96 == 0:
            if capital > peak_capital: peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown: max_drawdown = dd
        
        # === ENTRY LOGIC (same for all configs) ===
        if len(open_positions) >= max_pos or capital <= 0: continue
        if hour in BAD_HOURS or weekday in BAD_DAYS: continue
        
        regime_info = regime_arr[step]
        if regime_info['size_multiplier'] <= 0: continue
        
        step_signals = signals.get(step, {})
        for symbol, (signal, strength, price) in step_signals.items():
            if len(open_positions) >= max_pos: break
            if symbol not in set(TEST_COINS) or symbol in BLACKLIST: continue
            if any(p['symbol'] == symbol for p in open_positions): continue
            
            is_volatile = any(v in symbol for v in VOLATILE_COINS)
            thresh = sig_thresh_vol if is_volatile else sig_thresh
            if strength < thresh: continue
            if symbol in cooldowns and (step - cooldowns[symbol]) * 15 < cooldown_min: continue
            if signal == 'LONG' and not regime_info['allow_longs']: continue
            if signal == 'SHORT' and not regime_info['allow_shorts']: continue
            
            htf_key = (step, symbol, signal)
            if htf_key in htf_cache and not htf_cache[htf_key]: continue
            
            risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
            position_value = min(risk_amount / (sl_pct / 100), capital * (MAX_POSITION_SIZE_PCT / 100) * LEVERAGE)
            # v2.8.0: sideways at full size
            if regime_info['regime'] == 'SIDEWAYS':
                position_value *= 1.0
            
            if signal == 'SHORT':
                sl_price = price * (1 + sl_pct/100); tp_price = price * (1 - tp_pct/100)
            else:
                sl_price = price * (1 - sl_pct/100); tp_price = price * (1 + tp_pct/100)
            
            open_positions.append({'symbol': symbol, 'side': signal, 'entry': price,
                                   'sl': sl_price, 'tp': tp_price, 'value': position_value,
                                   'max_profit': 0, 'bars_held': 0, 'trailing_active': False})
    
    if not all_trades:
        return {'name': config['name'], 'trades': 0, 'wr': 0, 'pnl': 0, 'pf': 0,
                'max_dd': 0, 'kelly': 0, 'exit_reasons': exit_reasons,
                'avg_max_unreal': 0, 'neg_months': 0, 'total_months': 0}
    
    total_pnl = sum(t['pnl'] for t in all_trades)
    wins = sum(1 for t in all_trades if t['pnl'] > 0)
    losses = len(all_trades) - wins
    wr = wins / len(all_trades) * 100
    avg_win = np.mean([t['pnl'] for t in all_trades if t['pnl'] > 0]) if wins > 0 else 0
    avg_loss = np.mean([t['pnl'] for t in all_trades if t['pnl'] <= 0]) if losses > 0 else 0
    gross_profit = sum(t['pnl'] for t in all_trades if t['pnl'] > 0)
    gross_loss = abs(sum(t['pnl'] for t in all_trades if t['pnl'] <= 0))
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    kelly = ((wr/100) * abs(avg_win/avg_loss) - (1 - wr/100)) / abs(avg_win/avg_loss) * 100 if wins > 0 and losses > 0 and avg_loss != 0 else 0
    neg_months = sum(1 for m in month_stats.values() if m['pnl'] < 0)
    
    # "Lost profit" analysis — trades that hit SL after being profitable
    sl_trades_with_profit = [t for t in all_trades if t['exit_reason'] == 'SL' and t['max_unrealized'] > 0.5]
    avg_lost_profit = np.mean([t['max_unrealized'] for t in sl_trades_with_profit]) if sl_trades_with_profit else 0
    
    return {'name': config['name'], 'trades': len(all_trades), 'wr': wr, 'pnl': total_pnl,
            'pf': pf, 'max_dd': max_drawdown, 'kelly': kelly,
            'exit_reasons': exit_reasons,
            'avg_max_unreal': avg_lost_profit,
            'sl_with_profit_count': len(sl_trades_with_profit),
            'neg_months': neg_months, 'total_months': len(month_stats),
            'avg_bars_held': np.mean([t['bars_held'] for t in all_trades])}


def precompute_signals(coin_data, test_times):
    print("  ⚡ Pre-computing signals...")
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
            if current_time not in coin_indices[symbol]: continue
            loc = coin_indices[symbol][current_time]
            if loc < 50: continue
            window = df_15m.iloc[max(0, loc - 100):loc + 1]
            signal, strength, price = generate_signal(window, symbol)
            if signal is not None:
                step_signals[symbol] = (signal, strength, price)
        signals[step] = step_signals
        if step % 5000 == 0 and step > 0:
            elapsed = _time.time() - t0
            eta = (len(test_times) - step) / (step / elapsed)
            print(f"     Step {step}/{len(test_times)}: {elapsed:.0f}s, ~{eta:.0f}s remaining")
    
    elapsed = _time.time() - t0
    total = sum(len(s) for s in signals.values())
    print(f"  ✅ {total:,} signals in {elapsed:.1f}s")
    return signals


def precompute_htf(coin_data, signals, test_times):
    print("  ⚡ Pre-computing HTF...")
    t0 = _time.time()
    htf_cache = {}
    for step, step_signals in signals.items():
        if not step_signals: continue
        current_time = test_times[step]
        for symbol in step_signals:
            df_1h = coin_data.get(symbol, {}).get('1h')
            if df_1h is None or len(df_1h) < 50: continue
            for sig in ['LONG', 'SHORT']:
                key = (step, symbol, sig)
                if key in htf_cache: continue
                idx = df_1h.index.searchsorted(current_time, side='right') - 1
                if idx < 49:
                    htf_cache[key] = False; continue
                htf_before = df_1h.iloc[idx - 49:idx + 1]
                valid, _ = validate_htf(sig, 0.5, htf_before)
                htf_cache[key] = valid
    elapsed = _time.time() - t0
    print(f"  ✅ {len(htf_cache):,} HTF in {elapsed:.1f}s")
    return htf_cache


def precompute_regimes(regimes, test_times):
    sorted_dates = sorted(regimes.keys())
    date_arr = np.array([np.datetime64(d) for d in sorted_dates])
    regime_arr = []
    for t in test_times:
        target = np.datetime64(t.date())
        idx = np.searchsorted(date_arr, target, side='right') - 1
        if idx >= 0:
            d = sorted_dates[idx]; r = regimes[d]
            regime_arr.append({'regime': r['regime'], 'allow_longs': r['allow_longs'],
                               'allow_shorts': r['allow_shorts'], 'size_multiplier': r['size_multiplier']})
        else:
            regime_arr.append({'regime': 'BEAR', 'allow_longs': False,
                               'allow_shorts': True, 'size_multiplier': 1.0})
    return regime_arr


def main():
    t_start = _time.time()
    n_cores = cpu_count()
    
    print("=" * 140)
    print(f"  🔬 DYNAMIC EXIT STRATEGY SIMULATION")
    print(f"  {len(EXIT_CONFIGS)} strategies × {DAYS} days | {n_cores} cores")
    print(f"  Question: Do dynamic exits add value to our low-WR / high-R:R system?")
    print("=" * 140)
    
    print("\n📊 Loading cached data...")
    btc_daily = load_cached('BTCUSDT', '1d')
    regimes = classify_btc_regime(btc_daily)
    
    coin_data = {}
    coin_rsi_data = {}
    for sym in TEST_COINS:
        df_15m = load_cached(sym, '15m')
        df_1h = load_cached(sym, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None: df_1h = add_all_indicators(df_1h)
            coin_data[sym] = {'15m': df_15m, '1h': df_1h}
            # Pre-extract RSI values
            if 'rsi' in df_15m.columns:
                coin_rsi_data[sym] = df_15m['rsi'].values
            print(f"  {sym}: {len(df_15m)} candles")
    
    from datetime import datetime
    all_times = sorted(set().union(*(data['15m'].index for data in coin_data.values())))
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=DAYS))
    test_times = [t for t in all_times if t >= cutoff]
    print(f"\n📐 {len(test_times)} time steps")
    
    print(f"\n🔥 PHASE 1: Signal precomputation...")
    signals = precompute_signals(coin_data, test_times)
    
    print(f"\n🔥 PHASE 2: HTF precomputation...")
    htf_cache = precompute_htf(coin_data, signals, test_times)
    
    regime_arr = precompute_regimes(regimes, test_times)
    time_hours = [t.hour for t in test_times]
    time_weekdays = [t.weekday() for t in test_times]
    
    coin_candle_data = {}
    for sym, data in coin_data.items():
        df = data['15m']
        time_to_idx = {step: df.index.get_loc(t) for step, t in enumerate(test_times) if t in df.index}
        coin_candle_data[sym] = {
            'high': df['high'].values, 'low': df['low'].values,
            'close': df['close'].values, 'time_to_idx': time_to_idx
        }
    
    print(f"\n🔥 PHASE 3: Parallel simulation ({len(EXIT_CONFIGS)} configs)...")
    worker_args = [
        (cfg, signals, htf_cache, regime_arr, test_times, time_hours, time_weekdays,
         coin_candle_data, coin_rsi_data)
        for cfg in EXIT_CONFIGS
    ]
    with Pool(processes=min(n_cores, len(EXIT_CONFIGS))) as pool:
        results = pool.map(simulate_exit_strategy, worker_args)
    
    total_time = _time.time() - t_start
    print(f"\n⏱️  TOTAL: {total_time:.1f}s")
    
    baseline = results[0]
    
    # === RESULTS TABLE ===
    print("\n" + "=" * 160)
    print(f"  {'#':>2} {'STRATEGY':<50} | {'Trades':>6} | {'WR':>6} | {'PnL':>10} | {'PF':>5} | {'DD':>6} | {'Kelly':>6} | {'NegMo':>5} | {'ΔPnL':>9} | {'Exit Breakdown'}")
    print("  " + "─" * 158)
    
    for i, r in enumerate(results):
        delta = r['pnl'] - baseline['pnl']
        delta_str = f"${delta:+.2f}" if i > 0 else "BASE"
        exits = r['exit_reasons']
        exit_str = " | ".join(f"{k}:{v}" for k, v in exits.items() if v > 0)
        marker = "🏆" if i > 0 and r['pnl'] == max(x['pnl'] for x in results[1:]) else "  "
        print(f"{marker}{i:>2} {r['name']:<50} | {r['trades']:>6} | {r['wr']:>5.1f}% | ${r['pnl']:>+8.2f} | {r['pf']:>5.2f} | {r['max_dd']:>5.1f}% | {r['kelly']:>5.1f}% | {r['neg_months']}/{r['total_months']:>2} | {delta_str:>9} | {exit_str}")
    
    # === LOST PROFIT ANALYSIS ===
    print("\n" + "=" * 140)
    print("  📊 LOST PROFIT ANALYSIS (baseline) — Trades that hit SL after being profitable")
    print("=" * 140)
    b = results[0]
    print(f"  Trades where SL hit despite >0.5% unrealized profit: {b.get('sl_with_profit_count', 0)}")
    print(f"  Avg max unrealized profit before SL: {b.get('avg_max_unreal', 0):.2f}%")
    print(f"  Avg bars held (all trades): {b.get('avg_bars_held', 0):.0f} bars ({b.get('avg_bars_held', 0)*15/60:.1f}h)")
    
    print("\n" + "=" * 140)
    print("  🎯 VERDICT")
    print("=" * 140)
    best_dynamic = max(results[1:], key=lambda r: r['pnl'])
    if best_dynamic['pnl'] > baseline['pnl']:
        delta = best_dynamic['pnl'] - baseline['pnl']
        print(f"  ✅ Dynamic exits HELP: {best_dynamic['name']}")
        print(f"     +${delta:.2f} PnL, PF {best_dynamic['pf']:.2f} vs {baseline['pf']:.2f}")
    else:
        print(f"  ❌ Dynamic exits HURT: Fixed TP/SL wins")
        print(f"     Best dynamic: {best_dynamic['name']} at ${best_dynamic['pnl']:+.2f}")
        print(f"     Baseline: ${baseline['pnl']:+.2f} (Δ${baseline['pnl'] - best_dynamic['pnl']:+.2f})")
        print(f"     Reason: Low WR system needs full TP hits. Cutting early shrinks the few big winners.")
    
    print("\n" + "=" * 140)


if __name__ == '__main__':
    main()
