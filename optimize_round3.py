#!/usr/bin/env python3
"""
Round 3 — Combo Verification
Tests stacked winners from Round 2 on v2.7.0 base.
Quick run: 1 signal group, ~3 min total.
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

BASELINE = {
    'name': 'v2.7.0 BASELINE',
    'sl': 0.8, 'tp': 6.0, 'be': 99.0, 'be_buffer': 0.1,
    'signal_threshold': 0.45, 'signal_threshold_volatile': 0.40,
    'cooldown': 60, 'max_positions': 5, 'adx_min': 25,
    'bad_hours': [0, 3, 4, 6, 20, 21],
    'bad_days': [0, 2, 4, 6],
    'blacklist': list(BLACKLISTED_PAIRS) + ['DOTUSDT', 'NEARUSDT'],
    'test_coins': ['DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT',
                   'WIFUSDT', 'XRPUSDT', 'ALGOUSDT'],
    'sideways_action': 'trade',
    'sideways_size_mult': 0.7,
}

def make_configs():
    configs = []
    
    # 0. v2.7.0 baseline
    configs.append(deepcopy(BASELINE))
    
    # 1. SIDEWAYS 100% only
    c = deepcopy(BASELINE); c['name'] = 'A: SIDEWAYS 100%'
    c['sideways_size_mult'] = 1.0
    configs.append(c)
    
    # 2. ADX 20 only
    c = deepcopy(BASELINE); c['name'] = 'B: ADX 20'
    c['adx_min'] = 20
    configs.append(c)
    
    # 3. TP 7.0% only
    c = deepcopy(BASELINE); c['name'] = 'C: TP 7.0%'
    c['tp'] = 7.0
    configs.append(c)
    
    # 4. TP 8.0% only
    c = deepcopy(BASELINE); c['name'] = 'D: TP 8.0%'
    c['tp'] = 8.0
    configs.append(c)
    
    # 5. A+B: SIDEWAYS 100% + ADX 20
    c = deepcopy(BASELINE); c['name'] = 'A+B: SW100 + ADX20'
    c['sideways_size_mult'] = 1.0; c['adx_min'] = 20
    configs.append(c)
    
    # 6. A+C: SIDEWAYS 100% + TP 7%
    c = deepcopy(BASELINE); c['name'] = 'A+C: SW100 + TP7'
    c['sideways_size_mult'] = 1.0; c['tp'] = 7.0
    configs.append(c)
    
    # 7. A+D: SIDEWAYS 100% + TP 8%
    c = deepcopy(BASELINE); c['name'] = 'A+D: SW100 + TP8'
    c['sideways_size_mult'] = 1.0; c['tp'] = 8.0
    configs.append(c)
    
    # 8. B+C: ADX 20 + TP 7%
    c = deepcopy(BASELINE); c['name'] = 'B+C: ADX20 + TP7'
    c['adx_min'] = 20; c['tp'] = 7.0
    configs.append(c)
    
    # 9. B+D: ADX 20 + TP 8%
    c = deepcopy(BASELINE); c['name'] = 'B+D: ADX20 + TP8'
    c['adx_min'] = 20; c['tp'] = 8.0
    configs.append(c)
    
    # 10. A+B+C: ALL THREE (TP 7%)
    c = deepcopy(BASELINE); c['name'] = 'A+B+C: SW100+ADX20+TP7'
    c['sideways_size_mult'] = 1.0; c['adx_min'] = 20; c['tp'] = 7.0
    configs.append(c)
    
    # 11. A+B+D: ALL THREE (TP 8%)
    c = deepcopy(BASELINE); c['name'] = 'A+B+D: SW100+ADX20+TP8'
    c['sideways_size_mult'] = 1.0; c['adx_min'] = 20; c['tp'] = 8.0
    configs.append(c)
    
    # 12. A+B+C + remove Sunday from bad days
    c = deepcopy(BASELINE); c['name'] = 'FULL+NoSun: SW+ADX+TP7+days'
    c['sideways_size_mult'] = 1.0; c['adx_min'] = 20; c['tp'] = 7.0
    c['bad_days'] = [0, 2, 4]
    configs.append(c)
    
    # 13. A+B+D + remove Sunday
    c = deepcopy(BASELINE); c['name'] = 'FULL+NoSun: SW+ADX+TP8+days'
    c['sideways_size_mult'] = 1.0; c['adx_min'] = 20; c['tp'] = 8.0
    c['bad_days'] = [0, 2, 4]
    configs.append(c)
    
    return configs


# ============================================================================
# Reuse signal precomputation from optimize_1yr_v2
# ============================================================================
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


def simulate_config(args):
    (config, signals, htf_cache, regime_arr, test_times, time_hours,
     time_weekdays, coin_candle_data) = args
    
    sl_pct = config['sl']; tp_pct = config['tp']
    be_pct = config['be']; be_buffer = config['be_buffer']
    max_pos = config['max_positions']; cooldown_min = config['cooldown']
    bad_hours = set(config['bad_hours']); bad_days = set(config['bad_days'])
    blacklist = set(config['blacklist']); test_coins = set(config['test_coins'])
    sideways_action = config.get('sideways_action', 'trade')
    sideways_size_mult = config.get('sideways_size_mult', 0.7)
    sig_thresh = config['signal_threshold']
    sig_thresh_vol = config['signal_threshold_volatile']
    
    all_trades = []; open_positions = []; cooldowns = {}
    capital = STARTING_CAPITAL; peak_capital = STARTING_CAPITAL; max_drawdown = 0.0
    regime_stats = {}; coin_stats = {}; month_stats = {}
    
    for step in range(len(test_times)):
        hour = time_hours[step]; weekday = time_weekdays[step]
        
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            cdata = coin_candle_data.get(sym)
            if cdata is None: continue
            if step not in cdata['time_to_idx']: continue
            ci = cdata['time_to_idx'][step]
            h = cdata['high'][ci]; l = cdata['low'][ci]
            
            if not pos.get('be_active', False):
                unr = ((pos['entry'] - l) / pos['entry'] * 100) if pos['side'] == 'SHORT' else ((h - pos['entry']) / pos['entry'] * 100)
                if unr >= be_pct:
                    pos['be_active'] = True
                    pos['sl'] = pos['entry'] * (1 + be_buffer/100) if pos['side'] == 'LONG' else pos['entry'] * (1 - be_buffer/100)
            
            exit_price = exit_reason = None
            if pos['side'] == 'LONG':
                if l <= pos['sl']: exit_price, exit_reason = pos['sl'], ('BE' if pos.get('be_active') else 'SL')
                elif h >= pos['tp']: exit_price, exit_reason = pos['tp'], 'TP'
            else:
                if h >= pos['sl']: exit_price, exit_reason = pos['sl'], ('BE' if pos.get('be_active') else 'SL')
                elif l <= pos['tp']: exit_price, exit_reason = pos['tp'], 'TP'
            
            if exit_price:
                pnl_pct = ((exit_price - pos['entry']) / pos['entry'] * 100) if pos['side'] == 'LONG' else ((pos['entry'] - exit_price) / pos['entry'] * 100)
                fee_cost = pos['value'] * (TRADING_FEE_PCT / 100) * 2
                pnl = pos['value'] * (pnl_pct / 100) - fee_cost
                all_trades.append({'symbol': sym, 'side': pos['side'], 'pnl': pnl, 'exit_reason': exit_reason, 'regime': pos['regime']})
                capital += pnl; cooldowns[sym] = step; positions_to_close.append(pos)
                
                for d, k in [(regime_stats, pos['regime']), (coin_stats, sym),
                              (month_stats, f"{test_times[step].year}-{test_times[step].month:02d}")]:
                    d.setdefault(k, {'pnl': 0, 'trades': 0, 'wins': 0})
                    d[k]['pnl'] += pnl; d[k]['trades'] += 1
                    if pnl > 0: d[k]['wins'] += 1
        
        for pos in positions_to_close: open_positions.remove(pos)
        
        if step % 96 == 0:
            if capital > peak_capital: peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown: max_drawdown = dd
        
        if len(open_positions) >= max_pos or capital <= 0: continue
        if hour in bad_hours or weekday in bad_days: continue
        
        regime_info = regime_arr[step]
        if regime_info['size_multiplier'] <= 0: continue
        if sideways_action == 'pause' and regime_info['regime'] == 'SIDEWAYS': continue
        
        step_signals = signals.get(step, {})
        for symbol, (signal, strength, price) in step_signals.items():
            if len(open_positions) >= max_pos: break
            if symbol not in test_coins or symbol in blacklist: continue
            if any(p['symbol'] == symbol for p in open_positions): continue
            
            is_volatile = any(v in symbol for v in VOLATILE_COINS)
            thresh = sig_thresh_vol if is_volatile else sig_thresh
            if strength < thresh: continue
            if symbol in cooldowns and (step - cooldowns[symbol]) * 15 < cooldown_min: continue
            if signal == 'LONG' and not regime_info['allow_longs']: continue
            if signal == 'SHORT' and not regime_info['allow_shorts']: continue
            
            htf_key = (step, symbol, signal)
            if htf_key in htf_cache and not htf_cache[htf_key]: continue
            
            entry_price = price
            risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
            position_value = min(risk_amount / (sl_pct / 100), capital * (MAX_POSITION_SIZE_PCT / 100) * LEVERAGE)
            if regime_info['regime'] == 'SIDEWAYS': position_value *= sideways_size_mult
            
            if signal == 'SHORT':
                sl_price = entry_price * (1 + sl_pct/100); tp_price = entry_price * (1 - tp_pct/100)
            else:
                sl_price = entry_price * (1 - sl_pct/100); tp_price = entry_price * (1 + tp_pct/100)
            
            open_positions.append({'symbol': symbol, 'side': signal, 'entry': entry_price,
                                   'sl': sl_price, 'tp': tp_price, 'value': position_value,
                                   'regime': regime_info['regime'], 'be_active': False})
    
    if not all_trades:
        return {'name': config['name'], 'trades': 0, 'wr': 0, 'pnl': 0, 'pf': 0,
                'max_dd': 0, 'kelly': 0, 'avg_trade': 0, 'regime_stats': {},
                'coin_stats': {}, 'month_stats': {}, 'neg_months': 0, 'total_months': 0}
    
    total_pnl = sum(t['pnl'] for t in all_trades)
    wins = sum(1 for t in all_trades if t['pnl'] > 0)
    losses = len(all_trades) - wins
    wr = wins / len(all_trades) * 100
    avg_win = float(np.mean([t['pnl'] for t in all_trades if t['pnl'] > 0])) if wins > 0 else 0
    avg_loss = float(np.mean([t['pnl'] for t in all_trades if t['pnl'] <= 0])) if losses > 0 else 0
    gross_profit = sum(t['pnl'] for t in all_trades if t['pnl'] > 0)
    gross_loss = abs(sum(t['pnl'] for t in all_trades if t['pnl'] <= 0))
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    kelly = ((wr/100) * abs(avg_win/avg_loss) - (1 - wr/100)) / abs(avg_win/avg_loss) * 100 if wins > 0 and losses > 0 and avg_loss != 0 else 0
    neg_months = sum(1 for m in month_stats.values() if m['pnl'] < 0)
    
    return {'name': config['name'], 'trades': len(all_trades), 'wr': wr, 'pnl': total_pnl,
            'pf': pf, 'max_dd': max_drawdown, 'kelly': kelly, 'avg_trade': total_pnl / len(all_trades),
            'regime_stats': regime_stats, 'coin_stats': coin_stats, 'month_stats': month_stats,
            'neg_months': neg_months, 'total_months': len(month_stats)}


def main():
    t_start = _time.time()
    n_cores = cpu_count()
    configs = make_configs()
    
    print("=" * 130)
    print(f"  🚀 ROUND 3 — COMBO VERIFICATION")
    print(f"  {len(configs)} configs × {DAYS} days | {n_cores} cores")
    print(f"  Stacking: SIDEWAYS 100% + ADX 20 + TP 7/8%")
    print("=" * 130)
    
    print("\n📊 Loading cached data...")
    btc_daily = load_cached('BTCUSDT', '1d')
    regimes = classify_btc_regime(btc_daily)
    
    coin_data = {}
    for sym in BASELINE['test_coins']:
        df_15m = load_cached(sym, '15m')
        df_1h = load_cached(sym, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None: df_1h = add_all_indicators(df_1h)
            coin_data[sym] = {'15m': df_15m, '1h': df_1h}
            print(f"  {sym}: {len(df_15m)} 15m candles")
    
    all_times = sorted(set().union(*(data['15m'].index for data in coin_data.values())))
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=DAYS))
    test_times = [t for t in all_times if t >= cutoff]
    print(f"\n📐 {len(test_times)} time steps ({test_times[0]} → {test_times[-1]})")
    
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
        coin_candle_data[sym] = {'high': df['high'].values, 'low': df['low'].values, 'time_to_idx': time_to_idx}
    
    print(f"\n🔥 PHASE 3: Parallel simulation ({len(configs)} configs)...")
    worker_args = [(cfg, signals, htf_cache, regime_arr, test_times, time_hours, time_weekdays, coin_candle_data) for cfg in configs]
    with Pool(processes=min(n_cores, len(configs))) as pool:
        results = pool.map(simulate_config, worker_args)
    
    total_time = _time.time() - t_start
    print(f"\n⏱️  TOTAL: {total_time:.1f}s")
    
    baseline = results[0]
    best_idx = max(range(1, len(results)), key=lambda i: results[i]['pnl'])
    
    print("\n" + "=" * 140)
    print(f"  {'#':>2} {'CONFIG':<35} | {'Trades':>6} | {'WR':>6} | {'PnL':>10} | {'PF':>5} | {'DD':>6} | {'Kelly':>6} | {'$/Trade':>8} | {'NegMo':>5} | {'ΔPnL':>9}")
    print("  " + "─" * 138)
    
    for i, r in enumerate(results):
        delta = r['pnl'] - baseline['pnl']
        delta_str = f"${delta:+.2f}" if i > 0 else "BASE"
        marker = "🏆" if i == best_idx else "  "
        print(f"{marker}{i:>2} {r['name']:<35} | {r['trades']:>6} | {r['wr']:>5.1f}% | ${r['pnl']:>+8.2f} | {r['pf']:>5.2f} | {r['max_dd']:>5.1f}% | {r['kelly']:>5.1f}% | ${r['avg_trade']:>+7.3f} | {r['neg_months']}/{r['total_months']:>2} | {delta_str:>9}")
    
    # Synergy check
    print("\n" + "=" * 140)
    print("  📊 SYNERGY CHECK — Do improvements stack?")
    print("=" * 140)
    
    r_a = results[1]; r_b = results[2]; r_c = results[3]; r_d = results[4]
    r_ab = results[5]; r_ac = results[6]; r_ad = results[7]
    r_bc = results[8]; r_bd = results[9]
    r_abc = results[10]; r_abd = results[11]
    
    d_a = r_a['pnl'] - baseline['pnl']
    d_b = r_b['pnl'] - baseline['pnl']
    d_c = r_c['pnl'] - baseline['pnl']
    d_d = r_d['pnl'] - baseline['pnl']
    
    print(f"\n  Individual improvements:")
    print(f"     A (SW 100%):  Δ${d_a:+.2f}")
    print(f"     B (ADX 20):   Δ${d_b:+.2f}")
    print(f"     C (TP 7%):    Δ${d_c:+.2f}")
    print(f"     D (TP 8%):    Δ${d_d:+.2f}")
    
    print(f"\n  Two-way combos (expected vs actual):")
    d_ab = r_ab['pnl'] - baseline['pnl']
    d_ac = r_ac['pnl'] - baseline['pnl']
    d_ad = r_ad['pnl'] - baseline['pnl']
    d_bc = r_bc['pnl'] - baseline['pnl']
    d_bd = r_bd['pnl'] - baseline['pnl']
    print(f"     A+B: expected ${d_a+d_b:+.2f}, actual ${d_ab:+.2f} ({'✅ synergy' if d_ab > d_a+d_b else '⚠️ interference' if d_ab < (d_a+d_b)*0.7 else '≈ additive'})")
    print(f"     A+C: expected ${d_a+d_c:+.2f}, actual ${d_ac:+.2f} ({'✅ synergy' if d_ac > d_a+d_c else '⚠️ interference' if d_ac < (d_a+d_c)*0.7 else '≈ additive'})")
    print(f"     A+D: expected ${d_a+d_d:+.2f}, actual ${d_ad:+.2f} ({'✅ synergy' if d_ad > d_a+d_d else '⚠️ interference' if d_ad < (d_a+d_d)*0.7 else '≈ additive'})")
    print(f"     B+C: expected ${d_b+d_c:+.2f}, actual ${d_bc:+.2f} ({'✅ synergy' if d_bc > d_b+d_c else '⚠️ interference' if d_bc < (d_b+d_c)*0.7 else '≈ additive'})")
    print(f"     B+D: expected ${d_b+d_d:+.2f}, actual ${d_bd:+.2f} ({'✅ synergy' if d_bd > d_b+d_d else '⚠️ interference' if d_bd < (d_b+d_d)*0.7 else '≈ additive'})")
    
    d_abc = r_abc['pnl'] - baseline['pnl']
    d_abd = r_abd['pnl'] - baseline['pnl']
    print(f"\n  Three-way combos:")
    print(f"     A+B+C (TP7): expected ${d_a+d_b+d_c:+.2f}, actual ${d_abc:+.2f} ({'✅' if d_abc > (d_a+d_b+d_c)*0.7 else '⚠️ interference'})")
    print(f"     A+B+D (TP8): expected ${d_a+d_b+d_d:+.2f}, actual ${d_abd:+.2f} ({'✅' if d_abd > (d_a+d_b+d_d)*0.7 else '⚠️ interference'})")
    
    # Best combo
    print(f"\n  🎯 RECOMMENDATION:")
    scored = [(r, r['pnl'] * (1 - r['max_dd']/100)) for r in results[1:]]
    scored.sort(key=lambda x: x[1], reverse=True)
    best = scored[0][0]
    delta = best['pnl'] - baseline['pnl']
    print(f"     Best risk-adjusted: {best['name']}")
    print(f"     PnL: ${best['pnl']:+.2f} | PF: {best['pf']:.2f} | DD: {best['max_dd']:.1f}% | Kelly: {best['kelly']:.1f}%")
    print(f"     vs v2.7.0: Δ${delta:+.2f} PnL, Δ{best['max_dd'] - baseline['max_dd']:+.1f}% DD")
    
    # Best coin breakdown
    print(f"\n  🪙 COIN BREAKDOWN — {best['name']}:")
    for sym in sorted(best['coin_stats'].keys()):
        cs = best['coin_stats'][sym]
        wr = cs['wins'] / cs['trades'] * 100 if cs['trades'] > 0 else 0
        emoji = "✅" if cs['pnl'] > 0 else "❌"
        print(f"     {emoji} {sym:<18}: {cs['trades']:>3} trades, {wr:>5.1f}% WR, ${cs['pnl']:>+7.2f}")
    
    print(f"\n  📅 MONTHLY — {best['name']}:")
    for m in sorted(best['month_stats'].keys()):
        ms = best['month_stats'][m]
        wr = ms['wins'] / ms['trades'] * 100 if ms['trades'] > 0 else 0
        emoji = "✅" if ms['pnl'] > 0 else "❌"
        print(f"     {emoji} {m}: {ms['trades']:>3} trades, {wr:>5.1f}% WR, ${ms['pnl']:>+7.2f}")
    
    print("\n" + "=" * 140)


if __name__ == '__main__':
    main()
