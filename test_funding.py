#!/usr/bin/env python3
"""
Funding Rate Analysis — Download historical funding rates and test correlation
with our v2.8.0 trade outcomes on 1-year data.

Tests:
  1. Does funding rate at time of entry correlate with trade outcome?
  2. Would filtering trades by funding rate improve PnL?
  3. Would boosting signal strength with funding improve results?
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from binance.client import Client
from dotenv import load_dotenv
import time as _time
import json
from multiprocessing import Pool, cpu_count

from backtest_v231 import (
    add_all_indicators, generate_signal, classify_btc_regime,
    validate_htf,
    STARTING_CAPITAL, LEVERAGE, TRADING_FEE_PCT,
    RISK_PER_TRADE_PCT, MAX_POSITION_SIZE_PCT,
    VOLATILE_COINS, BLACKLISTED_PAIRS,
)
from download_data import load_cached

load_dotenv()

DAYS = 365
TEST_COINS = ['DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT',
              'WIFUSDT', 'XRPUSDT', 'ALGOUSDT']
BLACKLIST = set(list(BLACKLISTED_PAIRS) + ['DOTUSDT', 'NEARUSDT'])
BAD_HOURS = {0, 3, 4, 6, 20, 21}
BAD_DAYS = {0, 2, 4, 6}
CACHE_DIR = os.path.join(os.path.dirname(__file__), 'data', 'cache')


def download_funding_rates(symbols, days=365):
    """Download historical funding rates from Binance"""
    cache_file = os.path.join(CACHE_DIR, 'funding_rates.json')
    
    # Check cache first
    if os.path.exists(cache_file):
        with open(cache_file, 'r') as f:
            cached = json.load(f)
        print(f"  📦 Loaded {len(cached)} symbols from cache")
        # Check if we have all symbols
        missing = [s for s in symbols if s not in cached]
        if not missing:
            return cached
        print(f"  ⚠️ Missing: {missing}")
    else:
        cached = {}
    
    client = Client(os.getenv('BINANCE_API_KEY', ''), os.getenv('BINANCE_API_SECRET', ''))
    
    start_time = int((datetime.now() - timedelta(days=days)).timestamp() * 1000)
    end_time = int(datetime.now().timestamp() * 1000)
    
    for symbol in symbols:
        if symbol in cached:
            continue
        print(f"  📥 Downloading {symbol} funding rates...")
        all_rates = []
        current_start = start_time
        
        while current_start < end_time:
            try:
                rates = client.futures_funding_rate(
                    symbol=symbol,
                    startTime=current_start,
                    endTime=end_time,
                    limit=1000
                )
                if not rates:
                    break
                all_rates.extend(rates)
                # Move past last rate
                current_start = int(rates[-1]['fundingTime']) + 1
                _time.sleep(0.1)  # Rate limit
            except Exception as e:
                print(f"    ❌ Error: {e}")
                break
        
        cached[symbol] = [
            {'time': int(r['fundingTime']), 'rate': float(r['fundingRate']), 'symbol': r['symbol']}
            for r in all_rates
        ]
        print(f"    ✅ {len(cached[symbol])} funding records")
    
    # Save cache
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(cache_file, 'w') as f:
        json.dump(cached, f)
    print(f"  💾 Saved to {cache_file}")
    
    return cached


def build_funding_lookup(funding_data, symbols):
    """Build a fast lookup: symbol → {timestamp → funding_rate}"""
    lookup = {}
    for symbol in symbols:
        if symbol not in funding_data:
            continue
        rates = funding_data[symbol]
        # Build time-indexed series
        times = [pd.Timestamp(r['time'], unit='ms') for r in rates]
        values = [r['rate'] for r in rates]
        if times:
            sr = pd.Series(values, index=times).sort_index()
            lookup[symbol] = sr
    return lookup


def get_funding_at_time(funding_lookup, symbol, timestamp):
    """Get the most recent funding rate for a symbol at a given time"""
    if symbol not in funding_lookup:
        return None
    sr = funding_lookup[symbol]
    idx = sr.index.searchsorted(timestamp, side='right') - 1
    if idx < 0:
        return None
    return float(sr.iloc[idx])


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


def simulate_with_funding(args):
    (config, signals, htf_cache, regime_arr, test_times, time_hours,
     time_weekdays, coin_candle_data, funding_at_step) = args
    
    mode = config['mode']
    sl_pct = 0.8; tp_pct = 8.0
    max_pos = 5; cooldown_min = 60
    sig_thresh = 0.45; sig_thresh_vol = 0.40
    
    all_trades = []; open_positions = []; cooldowns = {}
    capital = STARTING_CAPITAL; peak_capital = STARTING_CAPITAL; max_drawdown = 0.0
    month_stats = {}
    
    for step in range(len(test_times)):
        hour = time_hours[step]; weekday = time_weekdays[step]
        
        # === EXIT LOGIC ===
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            cdata = coin_candle_data.get(sym)
            if cdata is None or step not in cdata['time_to_idx']: continue
            ci = cdata['time_to_idx'][step]
            h = cdata['high'][ci]; l = cdata['low'][ci]
            
            exit_price = exit_reason = None
            if pos['side'] == 'LONG':
                if l <= pos['sl']: exit_price, exit_reason = pos['sl'], 'SL'
                elif h >= pos['tp']: exit_price, exit_reason = pos['tp'], 'TP'
            else:
                if h >= pos['sl']: exit_price, exit_reason = pos['sl'], 'SL'
                elif l <= pos['tp']: exit_price, exit_reason = pos['tp'], 'TP'
            
            if exit_price:
                pnl_pct = ((exit_price - pos['entry']) / pos['entry'] * 100) if pos['side'] == 'LONG' else ((pos['entry'] - exit_price) / pos['entry'] * 100)
                fee_cost = pos['value'] * (TRADING_FEE_PCT / 100) * 2
                pnl = pos['value'] * (pnl_pct / 100) - fee_cost
                all_trades.append({'pnl': pnl, 'exit_reason': exit_reason, 'symbol': pos['symbol'],
                                   'funding_at_entry': pos.get('funding_rate', None)})
                capital += pnl; cooldowns[sym] = step; positions_to_close.append(pos)
                
                mo = f"{test_times[step].year}-{test_times[step].month:02d}"
                month_stats.setdefault(mo, {'pnl': 0, 'trades': 0, 'wins': 0})
                month_stats[mo]['pnl'] += pnl; month_stats[mo]['trades'] += 1
                if pnl > 0: month_stats[mo]['wins'] += 1
        
        for pos in positions_to_close: open_positions.remove(pos)
        
        if step % 96 == 0:
            if capital > peak_capital: peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown: max_drawdown = dd
        
        # === ENTRY LOGIC ===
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
            
            # Get funding rate at this step
            fr = funding_at_step.get((step, symbol), None)
            
            # === FUNDING FILTER LOGIC ===
            if mode == 'baseline':
                pass  # no filtering
            
            elif mode == 'block_opposing':
                # Block trades where funding opposes our direction
                if fr is not None:
                    if signal == 'SHORT' and fr < -0.05:  # Negative funding = shorts crowded
                        continue
                    if signal == 'LONG' and fr > 0.05:
                        continue
            
            elif mode == 'block_opposing_strong':
                if fr is not None:
                    if signal == 'SHORT' and fr < -0.1:
                        continue
                    if signal == 'LONG' and fr > 0.1:
                        continue
            
            elif mode == 'require_confirming':
                # Only take shorts when funding is positive (longs crowded)
                if fr is not None:
                    if signal == 'SHORT' and fr < 0.01:
                        continue
                    if signal == 'LONG' and fr > -0.01:
                        continue
            
            elif mode == 'require_confirming_weak':
                if fr is not None:
                    if signal == 'SHORT' and fr < 0.0:
                        continue
                    if signal == 'LONG' and fr > 0.0:
                        continue
            
            elif mode == 'boost_confirming':
                # Boost position size when funding confirms direction
                pass  # handled below in position sizing
            
            elif mode == 'extreme_only':
                # Only take trades when funding is extreme (contrarian)
                if fr is not None:
                    if signal == 'SHORT' and fr < 0.05:
                        continue
                    if signal == 'LONG' and fr > -0.05:
                        continue
            
            elif mode == 'extreme_only_strong':
                if fr is not None:
                    if signal == 'SHORT' and fr < 0.1:
                        continue
                    if signal == 'LONG' and fr > -0.1:
                        continue
            
            elif mode == 'skip_negative_funding_shorts':
                # Skip shorts when funding is negative (shorts already crowded)
                if fr is not None and signal == 'SHORT' and fr < -0.01:
                    continue
            
            # Position sizing
            risk_amount = capital * (RISK_PER_TRADE_PCT / 100)
            position_value = min(risk_amount / (sl_pct / 100), capital * (MAX_POSITION_SIZE_PCT / 100) * LEVERAGE)
            if regime_info['regime'] == 'SIDEWAYS':
                position_value *= 1.0
            
            # Funding-based size adjustment
            if mode == 'boost_confirming' and fr is not None:
                if (signal == 'SHORT' and fr > 0.05) or (signal == 'LONG' and fr < -0.05):
                    position_value *= 1.5  # 50% larger when funding confirms
                elif (signal == 'SHORT' and fr < -0.05) or (signal == 'LONG' and fr > 0.05):
                    position_value *= 0.5  # 50% smaller when funding opposes
            
            if signal == 'SHORT':
                sl_price = price * (1 + sl_pct/100); tp_price = price * (1 - tp_pct/100)
            else:
                sl_price = price * (1 - sl_pct/100); tp_price = price * (1 + tp_pct/100)
            
            open_positions.append({'symbol': symbol, 'side': signal, 'entry': price,
                                   'sl': sl_price, 'tp': tp_price, 'value': position_value,
                                   'funding_rate': fr})
    
    if not all_trades:
        return {'name': config['name'], 'trades': 0, 'wr': 0, 'pnl': 0, 'pf': 0,
                'max_dd': 0, 'kelly': 0, 'neg_months': 0, 'total_months': 0,
                'funding_stats': {}}
    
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
    
    # Funding correlation analysis (baseline only)
    funding_stats = {}
    if mode == 'baseline':
        trades_with_fr = [t for t in all_trades if t['funding_at_entry'] is not None]
        if trades_with_fr:
            pos_fr = [t for t in trades_with_fr if t['funding_at_entry'] > 0.01]
            neg_fr = [t for t in trades_with_fr if t['funding_at_entry'] < -0.01]
            neutral_fr = [t for t in trades_with_fr if -0.01 <= t['funding_at_entry'] <= 0.01]
            extreme_pos = [t for t in trades_with_fr if t['funding_at_entry'] > 0.05]
            extreme_neg = [t for t in trades_with_fr if t['funding_at_entry'] < -0.05]
            
            def bucket_stats(trades, name):
                if not trades:
                    return {'name': name, 'count': 0, 'wr': 0, 'avg_pnl': 0, 'total_pnl': 0}
                w = sum(1 for t in trades if t['pnl'] > 0)
                return {'name': name, 'count': len(trades), 'wr': w/len(trades)*100,
                        'avg_pnl': np.mean([t['pnl'] for t in trades]),
                        'total_pnl': sum(t['pnl'] for t in trades)}
            
            funding_stats = {
                'total_with_fr': len(trades_with_fr),
                'buckets': [
                    bucket_stats(extreme_neg, 'Extreme negative (<-0.05%)'),
                    bucket_stats(neg_fr, 'Negative (<-0.01%)'),
                    bucket_stats(neutral_fr, 'Neutral (-0.01% to +0.01%)'),
                    bucket_stats(pos_fr, 'Positive (>+0.01%)'),
                    bucket_stats(extreme_pos, 'Extreme positive (>+0.05%)'),
                ],
                'correlation': float(np.corrcoef(
                    [t['funding_at_entry'] for t in trades_with_fr],
                    [t['pnl'] for t in trades_with_fr]
                )[0, 1]) if len(trades_with_fr) > 2 else 0
            }
    
    return {'name': config['name'], 'trades': len(all_trades), 'wr': wr, 'pnl': total_pnl,
            'pf': pf, 'max_dd': max_drawdown, 'kelly': kelly,
            'neg_months': neg_months, 'total_months': len(month_stats),
            'funding_stats': funding_stats}


def main():
    t_start = _time.time()
    n_cores = cpu_count()
    
    print("=" * 140)
    print("  💰 FUNDING RATE ANALYSIS — Does funding data complement our strategy?")
    print("=" * 140)
    
    # === STEP 1: Download funding rates ===
    print("\n📥 Downloading historical funding rates...")
    all_symbols = TEST_COINS + ['BTCUSDT']
    funding_data = download_funding_rates(all_symbols, days=DAYS+10)
    
    # === STEP 2: Load price data ===
    print("\n📊 Loading cached price data...")
    btc_daily = load_cached('BTCUSDT', '1d')
    regimes = classify_btc_regime(btc_daily)
    
    coin_data = {}
    for sym in TEST_COINS:
        df_15m = load_cached(sym, '15m')
        df_1h = load_cached(sym, '1h')
        if df_15m is not None and len(df_15m) > 100:
            df_15m = add_all_indicators(df_15m)
            if df_1h is not None: df_1h = add_all_indicators(df_1h)
            coin_data[sym] = {'15m': df_15m, '1h': df_1h}
            print(f"  {sym}: {len(df_15m)} candles")
    
    all_times = sorted(set().union(*(data['15m'].index for data in coin_data.values())))
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=DAYS))
    test_times = [t for t in all_times if t >= cutoff]
    print(f"\n📐 {len(test_times)} time steps")
    
    # === STEP 3: Build funding lookup ===
    print("\n📊 Building funding rate lookup...")
    funding_lookup = build_funding_lookup(funding_data, TEST_COINS)
    
    # Pre-compute funding at each (step, symbol) 
    funding_at_step = {}
    for step, t in enumerate(test_times):
        for sym in TEST_COINS:
            fr = get_funding_at_time(funding_lookup, sym, t)
            if fr is not None:
                funding_at_step[(step, sym)] = fr * 100  # Convert to percentage
    
    total_fr = len(funding_at_step)
    print(f"  ✅ {total_fr:,} funding rate data points mapped")
    
    # Show funding rate distribution
    fr_values = list(funding_at_step.values())
    if fr_values:
        print(f"  📊 Funding rate distribution:")
        print(f"     Mean: {np.mean(fr_values):.4f}%")
        print(f"     Median: {np.median(fr_values):.4f}%")
        print(f"     Std: {np.std(fr_values):.4f}%")
        print(f"     Min: {np.min(fr_values):.4f}% | Max: {np.max(fr_values):.4f}%")
        print(f"     >+0.05%: {sum(1 for v in fr_values if v > 0.05):,} ({sum(1 for v in fr_values if v > 0.05)/len(fr_values)*100:.1f}%)")
        print(f"     <-0.05%: {sum(1 for v in fr_values if v < -0.05):,} ({sum(1 for v in fr_values if v < -0.05)/len(fr_values)*100:.1f}%)")
    
    # === STEP 4: Precompute signals ===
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
    
    # === STEP 5: Test configs ===
    configs = [
        {'name': 'BASELINE v2.8.0 (no funding filter)', 'mode': 'baseline'},
        {'name': 'BLOCK opposing funding (>0.05%)', 'mode': 'block_opposing'},
        {'name': 'BLOCK opposing funding (>0.1%)', 'mode': 'block_opposing_strong'},
        {'name': 'REQUIRE confirming funding (>0.01%)', 'mode': 'require_confirming'},
        {'name': 'REQUIRE confirming funding (>0%)', 'mode': 'require_confirming_weak'},
        {'name': 'BOOST size when funding confirms', 'mode': 'boost_confirming'},
        {'name': 'EXTREME only: shorts when FR>+0.05%', 'mode': 'extreme_only'},
        {'name': 'EXTREME only: shorts when FR>+0.1%', 'mode': 'extreme_only_strong'},
        {'name': 'SKIP shorts when FR negative (<-0.01%)', 'mode': 'skip_negative_funding_shorts'},
    ]
    
    print(f"\n🔥 PHASE 3: Parallel simulation ({len(configs)} configs)...")
    worker_args = [
        (cfg, signals, htf_cache, regime_arr, test_times, time_hours, time_weekdays,
         coin_candle_data, funding_at_step)
        for cfg in configs
    ]
    with Pool(processes=min(n_cores, len(configs))) as pool:
        results = pool.map(simulate_with_funding, worker_args)
    
    total_time = _time.time() - t_start
    print(f"\n⏱️  TOTAL: {total_time:.1f}s")
    
    # === RESULTS ===
    baseline = results[0]
    
    print("\n" + "=" * 150)
    print(f"  {'#':>2} {'STRATEGY':<50} | {'Trades':>6} | {'WR':>6} | {'PnL':>10} | {'PF':>5} | {'DD':>6} | {'Kelly':>6} | {'NegMo':>5} | {'ΔPnL':>9}")
    print("  " + "─" * 148)
    
    for i, r in enumerate(results):
        delta = r['pnl'] - baseline['pnl']
        delta_str = f"${delta:+.2f}" if i > 0 else "BASE"
        marker = "🏆" if i > 0 and r['pnl'] == max(x['pnl'] for x in results[1:]) else "  "
        print(f"{marker}{i:>2} {r['name']:<50} | {r['trades']:>6} | {r['wr']:>5.1f}% | ${r['pnl']:>+8.2f} | {r['pf']:>5.2f} | {r['max_dd']:>5.1f}% | {r['kelly']:>5.1f}% | {r['neg_months']}/{r['total_months']:>2} | {delta_str:>9}")
    
    # === FUNDING CORRELATION ANALYSIS ===
    fs = baseline.get('funding_stats', {})
    if fs:
        print("\n" + "=" * 150)
        print("  📊 FUNDING RATE CORRELATION ANALYSIS (baseline trades)")
        print("=" * 150)
        print(f"\n  Trades with funding data: {fs['total_with_fr']}")
        print(f"  Pearson correlation (funding rate vs PnL): {fs['correlation']:.4f}")
        
        if abs(fs['correlation']) < 0.05:
            print(f"  → ❌ Essentially ZERO correlation — funding doesn't predict outcomes")
        elif abs(fs['correlation']) < 0.15:
            print(f"  → ⚠️ Very weak correlation — marginal signal at best")
        else:
            direction = "positive" if fs['correlation'] > 0 else "negative"
            print(f"  → {'✅' if abs(fs['correlation']) > 0.15 else '⚠️'} {direction} correlation — funding may have predictive value")
        
        print(f"\n  {'Bucket':<35} | {'Count':>6} | {'WR':>6} | {'Avg PnL':>10} | {'Total PnL':>10}")
        print(f"  {'─'*80}")
        for b in fs['buckets']:
            if b['count'] > 0:
                print(f"  {b['name']:<35} | {b['count']:>6} | {b['wr']:>5.1f}% | ${b['avg_pnl']:>+8.4f} | ${b['total_pnl']:>+8.2f}")
    
    print("\n" + "=" * 150)


if __name__ == '__main__':
    main()
