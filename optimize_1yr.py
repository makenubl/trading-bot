#!/usr/bin/env python3
"""
1-Year Optimization Analysis for v2.6.0
Tests specific improvements on 365-day cached data
"""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from copy import deepcopy

# Import shared functions from backtest
from backtest_v231 import (
    add_all_indicators, generate_signal, classify_btc_regime,
    get_regime_at, validate_htf, detect_divergence,
    STARTING_CAPITAL, LEVERAGE, TRADING_FEE_PCT,
    RISK_PER_TRADE_PCT, MAX_POSITION_SIZE_PCT,
)
from download_data import load_cached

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
    'blacklist': [
        "1000SHIBUSDT", "STXUSDT", "LINKUSDT", "ADAUSDT", "INJUSDT",
        "TIAUSDT", "SENTUSDT", "BTCUSDT", "ETHUSDT", "LUNAUSDT",
        "USTCUSDT", "AVAXUSDT", "RENDERUSDT", "APTUSDT", "BNBUSDT",
        "LTCUSDT", "ARBUSDT", "SEIUSDT",
        "ENAUSDT", "SUIUSDT", "FETUSDT",
        "OPUSDT", "AAVEUSDT", "TRXUSDT", "1000BONKUSDT",
    ],
    'test_coins': ['DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT',
                   'WIFUSDT', 'XRPUSDT', 'NEARUSDT', 'DOTUSDT', 'ALGOUSDT'],
    'sideways_action': 'trade',  # current: trade in sideways
}

VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'ALPACA',
                  'BNX', 'ALPHA', 'PORT3', 'BSW', 'NEIRO', 'VIDT', 'TANSSI', 'EPT']

# ============================================================================
# CONFIGS TO TEST
# ============================================================================
def make_configs():
    configs = []
    
    # 0. Baseline
    configs.append(deepcopy(BASELINE))
    
    # 1. Blacklist DOTUSDT (consistent loser: 150d -$5.99, 365d -$7.54)
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 1: +Blacklist DOT'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x != 'DOTUSDT']
    configs.append(c)
    
    # 2. Blacklist NEARUSDT (365d loser: -$2.24, 11% WR)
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
    
    # 4. Pause in SIDEWAYS regime (currently we trade sideways → $6.97 from 320 trades)
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 4: Pause SIDEWAYS'
    c['sideways_action'] = 'pause'
    configs.append(c)
    
    # 5. Blacklist DOT+NEAR + Pause SIDEWAYS
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 5: DOT+NEAR + Pause SW'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['sideways_action'] = 'pause'
    configs.append(c)
    
    # 6. Reduce max positions 5→3 (tighter risk)
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 6: Max pos 5→3'
    c['max_positions'] = 3
    configs.append(c)
    
    # 7. Tighter signal threshold 0.45→0.50
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 7: Signal 0.50/0.45'
    c['signal_threshold'] = 0.50
    c['signal_threshold_volatile'] = 0.45
    configs.append(c)
    
    # 8. Add hour 1 and 2 to bad hours (early UTC often choppy)
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 8: +Bad hours 1,2'
    c['bad_hours'] = [0, 1, 2, 3, 4, 6, 20, 21]
    configs.append(c)
    
    # 9. COMBINED: DOT+NEAR blacklist + Pause SIDEWAYS + Signal 0.50
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 9: COMBINED BEST'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['sideways_action'] = 'pause'
    c['signal_threshold'] = 0.50
    c['signal_threshold_volatile'] = 0.45
    configs.append(c)
    
    # 10. SL sweep: 0.6% (tighter)
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 10: SL 0.6%'
    c['sl'] = 0.6
    configs.append(c)
    
    # 11. SL sweep: 1.0% (wider)
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 11: SL 1.0%'
    c['sl'] = 1.0
    configs.append(c)
    
    # 12. TP sweep: 5.0%
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 12: TP 5.0%'
    c['tp'] = 5.0
    configs.append(c)
    
    # 13. TP sweep: 7.0%
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 13: TP 7.0%'
    c['tp'] = 7.0
    configs.append(c)
    
    # 14. Cooldown 60→90 min 
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 14: Cooldown 90min'
    c['cooldown'] = 90
    configs.append(c)
    
    # 15. ULTIMATE: all best combined
    c = deepcopy(BASELINE)
    c['name'] = 'FIX 15: ULTIMATE'
    c['blacklist'] = BASELINE['blacklist'] + ['DOTUSDT', 'NEARUSDT']
    c['test_coins'] = [x for x in BASELINE['test_coins'] if x not in ['DOTUSDT', 'NEARUSDT']]
    c['sideways_action'] = 'pause'
    # Will be filled after we find best SL/TP/signal
    configs.append(c)
    
    return configs


# ============================================================================
# FAST BACKTEST ENGINE (stripped down, cache only)
# ============================================================================
def run_fast_backtest(config, coin_data, regimes, days=365):
    """Run backtest with given config on pre-loaded data"""
    
    sl_pct = config['sl']
    tp_pct = config['tp']
    be_pct = config['be']
    be_buffer = config['be_buffer']
    max_pos = config['max_positions']
    cooldown_min = config['cooldown']
    adx_min = config['adx_min']
    bad_hours = set(config['bad_hours'])
    bad_days = set(config['bad_days'])
    blacklist = set(config['blacklist'])
    signal_thresh = config['signal_threshold']
    signal_thresh_vol = config['signal_threshold_volatile']
    sideways_action = config.get('sideways_action', 'trade')
    test_coins = config['test_coins']
    
    # Filter coin_data to test_coins only
    active_coins = {s: d for s, d in coin_data.items() if s in test_coins}
    
    all_trades = []
    open_positions = []
    cooldowns = {}
    capital = STARTING_CAPITAL
    peak_capital = STARTING_CAPITAL
    max_drawdown = 0.0
    
    # Build sorted time index
    all_times = set()
    for sym, data in active_coins.items():
        all_times.update(data['15m'].index)
    all_times = sorted(all_times)
    
    cutoff = datetime.now() - timedelta(days=days)
    cutoff = pd.Timestamp(cutoff)
    test_times = [t for t in all_times if t >= cutoff]
    
    # Track stats by regime/coin/month
    regime_stats = {}
    coin_stats = {}
    month_stats = {}
    
    for step, current_time in enumerate(test_times):
        
        # ---- Check exits ----
        positions_to_close = []
        for pos in open_positions:
            sym = pos['symbol']
            if sym not in active_coins:
                continue
            df_15m = active_coins[sym]['15m']
            if current_time not in df_15m.index:
                continue
            candle = df_15m.loc[current_time]
            
            # Breakeven check
            if not pos.get('be_active', False):
                if pos['side'] == 'SHORT':
                    unr = ((pos['entry'] - candle['low']) / pos['entry']) * 100
                else:
                    unr = ((candle['high'] - pos['entry']) / pos['entry']) * 100
                if unr >= be_pct:
                    pos['be_active'] = True
                    if pos['side'] == 'LONG':
                        pos['sl'] = pos['entry'] * (1 + be_buffer / 100)
                    else:
                        pos['sl'] = pos['entry'] * (1 - be_buffer / 100)
            
            exit_price = None
            exit_reason = None
            
            if pos['side'] == 'LONG':
                if candle['low'] <= pos['sl']:
                    exit_price, exit_reason = pos['sl'], ('BE' if pos.get('be_active') else 'SL')
                elif candle['high'] >= pos['tp']:
                    exit_price, exit_reason = pos['tp'], 'TP'
            else:
                if candle['high'] >= pos['sl']:
                    exit_price, exit_reason = pos['sl'], ('BE' if pos.get('be_active') else 'SL')
                elif candle['low'] <= pos['tp']:
                    exit_price, exit_reason = pos['tp'], 'TP'
            
            if exit_price:
                if pos['side'] == 'LONG':
                    pnl_pct = ((exit_price - pos['entry']) / pos['entry']) * 100
                else:
                    pnl_pct = ((pos['entry'] - exit_price) / pos['entry']) * 100
                
                fee_cost = pos['value'] * (TRADING_FEE_PCT / 100) * 2
                pnl = pos['value'] * (pnl_pct / 100) - fee_cost
                
                trade = {
                    'symbol': sym, 'side': pos['side'], 'pnl': pnl,
                    'exit_reason': exit_reason, 'regime': pos['regime'],
                    'entry_time': pos['entry_time'], 'exit_time': current_time,
                }
                all_trades.append(trade)
                capital += pnl
                cooldowns[sym] = current_time
                positions_to_close.append(pos)
                
                # Track stats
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
        
        # Track DD
        if step % 96 == 0:
            if capital > peak_capital:
                peak_capital = capital
            dd = (peak_capital - capital) / peak_capital * 100
            if dd > max_drawdown:
                max_drawdown = dd
        
        # ---- Entries ----
        if len(open_positions) >= max_pos or capital <= 0:
            continue
        
        regime_info = get_regime_at(regimes, current_time)
        
        for symbol in active_coins:
            if len(open_positions) >= max_pos:
                break
            if any(p['symbol'] == symbol for p in open_positions):
                continue
            
            df_15m = active_coins[symbol]['15m']
            if current_time not in df_15m.index:
                continue
            
            loc = df_15m.index.get_loc(current_time)
            if loc < 50:
                continue
            window = df_15m.iloc[max(0, loc - 100):loc + 1]
            
            signal, strength, price = generate_signal(window, symbol)
            if signal is None:
                continue
            
            # Check signal threshold
            is_volatile = any(v in symbol for v in VOLATILE_COINS)
            thresh = signal_thresh_vol if is_volatile else signal_thresh
            if strength < thresh:
                continue
            
            # Filters
            if symbol in blacklist:
                continue
            if current_time.hour in bad_hours:
                continue
            if current_time.weekday() in bad_days:
                continue
            
            if symbol in cooldowns:
                mins = (current_time - cooldowns[symbol]).total_seconds() / 60
                if mins < cooldown_min:
                    continue
            
            # Regime
            if signal == 'LONG' and not regime_info['allow_longs']:
                continue
            if signal == 'SHORT' and not regime_info['allow_shorts']:
                continue
            if regime_info['size_multiplier'] <= 0:
                continue
            
            # SIDEWAYS pause option
            if sideways_action == 'pause' and regime_info.get('regime', '') == 'SIDEWAYS':
                continue
            
            # ADX check 
            if 'adx' in window.columns and not pd.isna(window['adx'].iloc[-1]):
                if window['adx'].iloc[-1] < adx_min:
                    continue
            
            # HTF
            df_1h = active_coins[symbol].get('1h')
            if df_1h is not None and len(df_1h) > 50:
                htf_before = df_1h[df_1h.index <= current_time].tail(50)
                if len(htf_before) >= 50:
                    htf_valid, _ = validate_htf(signal, strength, htf_before)
                    if not htf_valid:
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
            
            regime_name = 'UNKNOWN'
            for d, r in regimes.items():
                if d <= current_time.date():
                    regime_name = r['regime']
            
            open_positions.append({
                'symbol': symbol, 'side': signal, 'entry': entry_price,
                'sl': sl_price, 'tp': tp_price, 'value': position_value,
                'entry_time': current_time, 'regime': regime_name,
                'be_active': False, 'strength': strength,
            })
    
    # Results
    total_pnl = sum(t['pnl'] for t in all_trades)
    wins = sum(1 for t in all_trades if t['pnl'] > 0)
    losses = len(all_trades) - wins
    wr = wins / len(all_trades) * 100 if all_trades else 0
    
    avg_win = np.mean([t['pnl'] for t in all_trades if t['pnl'] > 0]) if wins > 0 else 0
    avg_loss = np.mean([t['pnl'] for t in all_trades if t['pnl'] <= 0]) if losses > 0 else 0
    
    gross_profit = sum(t['pnl'] for t in all_trades if t['pnl'] > 0)
    gross_loss = abs(sum(t['pnl'] for t in all_trades if t['pnl'] <= 0))
    pf = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    # Kelly
    if wins > 0 and losses > 0 and avg_loss != 0:
        w = wr / 100
        rr = abs(avg_win / avg_loss)
        kelly = (w * rr - (1 - w)) / rr * 100
    else:
        kelly = 0
    
    # Count negative months
    neg_months = sum(1 for m in month_stats.values() if m['pnl'] < 0)
    total_months = len(month_stats)
    
    return {
        'name': config['name'],
        'trades': len(all_trades),
        'wr': wr,
        'pnl': total_pnl,
        'pf': pf,
        'max_dd': max_drawdown,
        'kelly': kelly,
        'avg_trade': total_pnl / len(all_trades) if all_trades else 0,
        'regime_stats': regime_stats,
        'coin_stats': coin_stats,
        'month_stats': month_stats,
        'neg_months': neg_months,
        'total_months': total_months,
    }


# ============================================================================
# MAIN
# ============================================================================
def main():
    days = 365
    print("=" * 80)
    print("  1-YEAR OPTIMIZATION ANALYSIS — v2.6.0 → v2.7.0")
    print(f"  Testing {16} configurations on {days}-day cached data")
    print("=" * 80)
    
    # Load all data once
    print("\n📊 Loading cached data...")
    
    btc_daily = load_cached('BTCUSDT', '1d')
    print(f"  BTC daily: {len(btc_daily)} candles")
    regimes = classify_btc_regime(btc_daily)
    
    # Load ALL coins (superset of all configs)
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
            print(f"  {sym}: {len(df_15m)} 15m + {len(df_1h) if df_1h is not None else 0} 1h candles")
    
    print(f"\n✅ Loaded {len(coin_data)} coins")
    
    # Run all configs
    configs = make_configs()
    results = []
    
    print(f"\n🔄 Running {len(configs)} backtests...\n")
    for i, cfg in enumerate(configs):
        print(f"  [{i+1:2d}/{len(configs)}] {cfg['name']}...", end='', flush=True)
        r = run_fast_backtest(cfg, coin_data, regimes, days)
        results.append(r)
        print(f" ✅ {r['trades']} trades, ${r['pnl']:+.2f}, PF {r['pf']:.2f}, DD {r['max_dd']:.1f}%")
    
    # ---- RESULTS TABLE ----
    baseline = results[0]
    
    print("\n" + "=" * 120)
    print(f"  {'CONFIG':<30} | {'Trades':>6} | {'WR':>6} | {'PnL':>10} | {'PF':>5} | {'DD':>6} | {'Kelly':>6} | {'$/Trade':>8} | {'Neg Mo':>6} | {'ΔPnL':>8}")
    print("  " + "─" * 118)
    
    for r in results:
        delta = r['pnl'] - baseline['pnl']
        delta_str = f"${delta:+.2f}" if r != baseline else "—"
        print(f"  {r['name']:<30} | {r['trades']:>6} | {r['wr']:>5.1f}% | ${r['pnl']:>+8.2f} | {r['pf']:>5.2f} | {r['max_dd']:>5.1f}% | {r['kelly']:>5.1f}% | ${r['avg_trade']:>+7.3f} | {r['neg_months']}/{r['total_months']:>2} | {delta_str:>8}")
    
    # ---- RECOMMENDATIONS ----
    print("\n" + "=" * 120)
    print("  OPTIMIZATION RECOMMENDATIONS")
    print("=" * 120)
    
    # Sort by PnL
    ranked = sorted(results[1:], key=lambda x: x['pnl'], reverse=True)
    
    print(f"\n  🏆 TOP 3 by PnL:")
    for i, r in enumerate(ranked[:3]):
        delta = r['pnl'] - baseline['pnl']
        print(f"     {i+1}. {r['name']}: ${r['pnl']:+.2f} (Δ${delta:+.2f}), PF {r['pf']:.2f}, DD {r['max_dd']:.1f}%")
    
    # Sort by PF
    ranked_pf = sorted(results[1:], key=lambda x: x['pf'], reverse=True)
    print(f"\n  🏆 TOP 3 by Profit Factor:")
    for i, r in enumerate(ranked_pf[:3]):
        print(f"     {i+1}. {r['name']}: PF {r['pf']:.2f}, ${r['pnl']:+.2f}, DD {r['max_dd']:.1f}%")
    
    # Sort by lowest DD
    ranked_dd = sorted(results[1:], key=lambda x: x['max_dd'])
    print(f"\n  🏆 TOP 3 by Lowest Drawdown:")
    for i, r in enumerate(ranked_dd[:3]):
        print(f"     {i+1}. {r['name']}: DD {r['max_dd']:.1f}%, ${r['pnl']:+.2f}, PF {r['pf']:.2f}")
    
    # Sort by avg trade
    ranked_avg = sorted(results[1:], key=lambda x: x['avg_trade'], reverse=True)
    print(f"\n  🏆 TOP 3 by $/Trade (edge quality):")
    for i, r in enumerate(ranked_avg[:3]):
        print(f"     {i+1}. {r['name']}: ${r['avg_trade']:.3f}/trade, ${r['pnl']:+.2f}")
    
    # SIDEWAYS detail
    print(f"\n  📊 SIDEWAYS REGIME ANALYSIS:")
    for r in results:
        sw = r['regime_stats'].get('SIDEWAYS', {'pnl': 0, 'trades': 0, 'wins': 0})
        bear = r['regime_stats'].get('BEAR', {'pnl': 0, 'trades': 0, 'wins': 0})
        if sw['trades'] > 0:
            sw_avg = sw['pnl'] / sw['trades']
            print(f"     {r['name']:<30}: SW {sw['trades']} trades, ${sw['pnl']:+.2f} (${sw_avg:.3f}/trade) | BEAR ${bear['pnl']:+.2f}")
        else:
            print(f"     {r['name']:<30}: SW PAUSED | BEAR ${bear['pnl']:+.2f}")
    
    print("\n" + "=" * 120)


if __name__ == '__main__':
    main()
