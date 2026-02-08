#!/usr/bin/env python3
"""
Phase 2B: Targeted Improvement Simulations
============================================
Based on analyze_oos_weakness.py findings:

KEY FINDINGS:
1. 109/402 (27%) IS losers saw MFE > 0.5% → they were profitable at some point
2. Signal strength < 0.45 → net negative (-$6.72 on 134 trades)
3. Signal strength ≥ 0.65 → net positive ($6.29 on 149 trades)
4. Hours 8,9,10,14,18 → consistently losing
5. WIFUSDT, TRXUSDT → persistent losers even in IS
6. OOS 9/20 losers had MFE > 0.5% → trailing stop would've salvaged ~half

This script tests COMBINATIONS of improvements:
A) Min signal strength filter (raise from 0.39 to 0.50)
B) Drop worst coins (WIF, TRX)  
C) Additional bad hours (8,9,10,14,18)
D) Breakeven stop (move SL to entry when MFE reaches 0.5%)
E) Trailing stop at 50% of distance when MFE > 1.0%
"""
import sys, os, math, time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List
import pandas as pd, numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_fix_validation import (
    fetch_klines, add_all_indicators, detect_regime_at,
    generate_signal, validate_against_htf, detect_divergence,
    BacktestConfig, Trade, CORRELATED_GROUPS, CACHE_DIR
)
from binance.client import Client
from dotenv import load_dotenv
load_dotenv()


@dataclass
class ImprovementConfig:
    name: str
    tp_pct: float = 2.5
    max_daily_trades: int = 10
    bad_days: list = field(default_factory=list)
    bad_hours: list = field(default_factory=lambda: [0, 3, 4, 20, 21])
    regime_enabled: bool = True
    cooldown_minutes: int = 60
    max_positions: int = 5
    # NEW improvements
    min_strength: float = 0.39          # Current default
    min_strength_volatile: float = 0.34 # Current default for volatile
    excluded_coins: list = field(default_factory=list)
    breakeven_at_mfe: float = 0.0       # Move SL to entry when MFE reaches this % (0=disabled)
    trailing_activate_mfe: float = 0.0  # Activate trailing stop at this MFE % (0=disabled)
    trailing_distance_pct: float = 0.4  # Trail distance as % (e.g. 0.4% behind high)


def run_improved_backtest(config, data_15m, data_4h, btc_daily, start_date, end_date,
                          starting_capital=50.0, fee_rate=0.0002):
    """Backtest with improvement features"""
    capital = starting_capital
    peak_capital = capital
    max_drawdown = 0.0
    open_positions = {}
    all_trades = []
    daily_trades = defaultdict(int)
    last_trade_time = {}
    regime_cache = {}

    VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK']

    all_times = set()
    for sym, df in data_15m.items():
        mask = (df.index >= start_date) & (df.index <= end_date)
        all_times.update(df[mask].index.tolist())
    all_times = sorted(all_times)
    if not all_times:
        return {'name': config.name, 'trades': 0, 'pnl': 0, 'win_rate': 0,
                'profit_factor': 0, 'total_trades': 0, 'total_fees': 0}

    symbols = [s for s in data_15m.keys() if s not in config.excluded_coins]
    leverage = 5
    risk_pct = 0.005

    for candle_time in all_times:
        date_str = candle_time.strftime('%Y-%m-%d')
        utc_hour = candle_time.hour
        weekday = candle_time.weekday()

        # Check SL/TP + breakeven/trailing for open positions
        for sym in list(open_positions.keys()):
            trade = open_positions[sym]
            if sym not in data_15m:
                continue
            df = data_15m[sym]
            if candle_time not in df.index:
                continue
            candle = df.loc[candle_time]
            high, low, close = candle['high'], candle['low'], candle['close']

            # Track MFE
            if trade.side == 'SHORT':
                current_pnl_pct = (trade.entry_price - close) / trade.entry_price * 100
                best_pnl_pct = (trade.entry_price - low) / trade.entry_price * 100
            else:
                current_pnl_pct = (close - trade.entry_price) / trade.entry_price * 100
                best_pnl_pct = (high - trade.entry_price) / trade.entry_price * 100

            if not hasattr(trade, 'max_favorable'):
                trade.max_favorable = 0.0
                trade.current_sl = trade.sl_price
            trade.max_favorable = max(trade.max_favorable, best_pnl_pct)

            # BREAKEVEN STOP: move SL to entry when MFE reaches threshold
            if config.breakeven_at_mfe > 0 and trade.max_favorable >= config.breakeven_at_mfe:
                if trade.side == 'LONG':
                    new_sl = trade.entry_price * 1.0001  # Tiny buffer above entry
                    if new_sl > trade.current_sl:
                        trade.current_sl = new_sl
                else:
                    new_sl = trade.entry_price * 0.9999
                    if new_sl < trade.current_sl:
                        trade.current_sl = new_sl

            # TRAILING STOP: trail at fixed distance once activated
            if config.trailing_activate_mfe > 0 and trade.max_favorable >= config.trailing_activate_mfe:
                trail_dist = trade.entry_price * (config.trailing_distance_pct / 100)
                if trade.side == 'LONG':
                    trail_sl = high - trail_dist
                    if trail_sl > trade.current_sl:
                        trade.current_sl = trail_sl
                else:
                    trail_sl = low + trail_dist
                    if trail_sl < trade.current_sl:
                        trade.current_sl = trail_sl

            # Check exits (use current_sl which may have been moved)
            hit_sl = hit_tp = False
            effective_sl = trade.current_sl if hasattr(trade, 'current_sl') else trade.sl_price

            if trade.side == 'SHORT':
                if high >= effective_sl: hit_sl = True
                if low <= trade.tp_price: hit_tp = True
            else:
                if low <= effective_sl: hit_sl = True
                if high >= trade.tp_price: hit_tp = True

            if hit_sl and hit_tp:
                hit_tp = False

            if hit_sl:
                trade.exit_price = effective_sl
                trade.exit_time = candle_time
                trade.exit_reason = 'SL' if effective_sl == trade.sl_price else 'BE/TRAIL'
            elif hit_tp:
                trade.exit_price = trade.tp_price
                trade.exit_time = candle_time
                trade.exit_reason = 'TP'

            if hit_sl or hit_tp:
                if trade.side == 'LONG':
                    raw_pnl = (trade.exit_price - trade.entry_price) * trade.quantity
                else:
                    raw_pnl = (trade.entry_price - trade.exit_price) * trade.quantity
                entry_fee = trade.entry_price * trade.quantity * fee_rate
                exit_fee = trade.exit_price * trade.quantity * fee_rate
                trade.pnl = raw_pnl - entry_fee - exit_fee
                capital += trade.pnl
                all_trades.append(trade)
                del open_positions[sym]
                if capital > peak_capital:
                    peak_capital = capital
                dd = (peak_capital - capital) / peak_capital * 100 if peak_capital > 0 else 0
                max_drawdown = max(max_drawdown, dd)

        # Filters
        if weekday in config.bad_days: continue
        if utc_hour in config.bad_hours: continue
        if daily_trades[date_str] >= config.max_daily_trades: continue
        if len(open_positions) >= config.max_positions: continue
        if capital < starting_capital * 0.95: continue

        if config.regime_enabled:
            day_date = candle_time.strftime('%Y-%m-%d')
            if day_date not in regime_cache:
                regime_cache[day_date] = detect_regime_at(btc_daily, candle_time)
            regime, allow_longs, allow_shorts, size_mult = regime_cache[day_date]
            if not allow_shorts and not allow_longs: continue
        else:
            allow_longs, allow_shorts, size_mult = False, True, 1.0

        for sym in symbols:
            if sym in open_positions: continue
            if len(open_positions) >= config.max_positions: break
            if daily_trades[date_str] >= config.max_daily_trades: break

            if sym in last_trade_time:
                mins = (candle_time - last_trade_time[sym]).total_seconds() / 60
                if mins < config.cooldown_minutes: continue

            skip_corr = False
            for group in CORRELATED_GROUPS:
                if sym in group:
                    for existing in open_positions:
                        if existing in group:
                            skip_corr = True; break
                if skip_corr: break
            if skip_corr: continue

            df = data_15m[sym]
            if candle_time not in df.index: continue
            idx = df.index.get_loc(candle_time)
            if idx < 50: continue

            signal = generate_signal(df, idx, sym, funding_rate=0.0)
            if signal is None: continue
            sig_type, strength, sl_pct_raw, reasons = signal

            # IMPROVEMENT: Higher min strength filter
            is_volatile = any(v in sym for v in VOLATILE_COINS)
            min_str = config.min_strength_volatile if is_volatile else config.min_strength
            if strength < min_str: continue

            if sig_type == 'LONG' and not allow_longs: continue
            if sig_type == 'SHORT' and not allow_shorts: continue

            htf_df = data_4h.get(sym)
            if htf_df is not None:
                if not validate_against_htf(sig_type, htf_df, candle_time): continue

            entry_price = df.iloc[idx]['close']
            if idx + 1 < len(df):
                next_c = df.iloc[idx + 1]
                if sig_type == 'LONG':
                    cp = entry_price * 1.0015
                    if next_c['high'] < cp: continue
                    entry_price = cp
                else:
                    cp = entry_price * 0.9985
                    if next_c['low'] > cp: continue
                    entry_price = cp
            else:
                continue

            tp_pct = config.tp_pct / 100
            if sig_type == 'LONG':
                sl_price = entry_price * (1 - sl_pct_raw)
                tp_price = entry_price * (1 + tp_pct)
            else:
                sl_price = entry_price * (1 + sl_pct_raw)
                tp_price = entry_price * (1 - tp_pct)

            risk_amount = capital * risk_pct
            stop_distance = abs(entry_price - sl_price)
            if stop_distance > 0:
                position_value = risk_amount / (stop_distance / entry_price)
            else:
                position_value = risk_amount / 0.008
            max_pos = capital * 0.15 * leverage
            position_value = min(position_value, max_pos) * size_mult
            if position_value < 5: continue
            quantity = position_value / entry_price

            trade = Trade(symbol=sym, side=sig_type, entry_price=entry_price,
                          entry_time=candle_time, sl_price=sl_price, tp_price=tp_price,
                          quantity=quantity)
            trade.max_favorable = 0.0
            trade.current_sl = sl_price
            open_positions[sym] = trade
            daily_trades[date_str] += 1
            last_trade_time[sym] = candle_time

    # Close remaining
    for sym, trade in open_positions.items():
        df = data_15m[sym]
        if len(df) > 0:
            trade.exit_price = df.iloc[-1]['close']
            trade.exit_time = df.index[-1]
            trade.exit_reason = 'EOD'
            if trade.side == 'LONG':
                raw_pnl = (trade.exit_price - trade.entry_price) * trade.quantity
            else:
                raw_pnl = (trade.entry_price - trade.exit_price) * trade.quantity
            entry_fee = trade.entry_price * trade.quantity * fee_rate
            exit_fee = trade.exit_price * trade.quantity * fee_rate
            trade.pnl = raw_pnl - entry_fee - exit_fee
            capital += trade.pnl
            all_trades.append(trade)

    if not all_trades:
        return {'name': config.name, 'trades': 0, 'pnl': 0, 'win_rate': 0,
                'profit_factor': 0, 'total_trades': 0, 'total_fees': 0}

    winners = [t for t in all_trades if t.pnl > 0]
    losers = [t for t in all_trades if t.pnl <= 0]
    gross_profit = sum(t.pnl for t in winners) if winners else 0
    gross_loss = abs(sum(t.pnl for t in losers)) if losers else 0.001
    total_fees = sum(t.entry_price * t.quantity * fee_rate * 2 for t in all_trades)
    
    # Exit breakdown
    sl_exits = sum(1 for t in all_trades if t.exit_reason == 'SL')
    tp_exits = sum(1 for t in all_trades if t.exit_reason == 'TP')
    be_trail = sum(1 for t in all_trades if t.exit_reason == 'BE/TRAIL')

    monthly = defaultdict(float)
    for t in all_trades:
        m = t.entry_time.strftime('%Y-%m')
        monthly[m] += t.pnl
    neg_months = sum(1 for v in monthly.values() if v < 0)

    return {
        'name': config.name, 'total_trades': len(all_trades),
        'pnl': capital - starting_capital,
        'win_rate': len(winners) / len(all_trades) * 100,
        'profit_factor': gross_profit / gross_loss,
        'max_drawdown': max_drawdown, 'total_fees': total_fees,
        'winners': len(winners), 'losers': len(losers),
        'sl_exits': sl_exits, 'tp_exits': tp_exits, 'be_trail': be_trail,
        'neg_months': neg_months, 'monthly': dict(monthly),
    }


def main():
    print("=" * 110)
    print("PHASE 2B: TARGETED IMPROVEMENT SIMULATIONS")
    print("=" * 110)

    client = Client(os.getenv("BINANCE_API_KEY"), os.getenv("BINANCE_API_SECRET"))
    test_symbols = ['SOLUSDT', 'DOGEUSDT', 'XRPUSDT', 'WIFUSDT', 'TRXUSDT', 'FILUSDT', 'RUNEUSDT']

    print("\n📥 Loading cached data...")
    data_15m, data_4h = {}, {}
    for sym in test_symbols:
        try:
            df = fetch_klines(client, sym, '15m', "1 Aug, 2025", "8 Feb, 2026")
            if len(df) > 100:
                df = add_all_indicators(df)
                data_15m[sym] = df
        except: pass
        try:
            df4h = fetch_klines(client, sym, '4h', "1 Aug, 2025", "8 Feb, 2026")
            if len(df4h) > 50:
                df4h = add_all_indicators(df4h)
                data_4h[sym] = df4h
        except: pass

    btc_daily = pd.read_parquet(os.path.join(CACHE_DIR, 'BTCUSDT_1d_extended.parquet'))
    print(f"✅ Loaded {len(data_15m)} symbols")

    full_start = pd.Timestamp("2025-08-01")
    is_end = pd.Timestamp("2026-01-05")
    oos_start = pd.Timestamp("2026-01-05")
    full_end = pd.Timestamp("2026-02-08")

    # Define improvement configs
    configs = [
        # BASELINE (current v3.1.0)
        ImprovementConfig(name='v3.1.0_BASELINE'),
        
        # A) Signal strength filter
        ImprovementConfig(name='A_str≥0.45', min_strength=0.45, min_strength_volatile=0.40),
        ImprovementConfig(name='A_str≥0.50', min_strength=0.50, min_strength_volatile=0.45),
        ImprovementConfig(name='A_str≥0.55', min_strength=0.55, min_strength_volatile=0.50),
        
        # B) Drop worst coins
        ImprovementConfig(name='B_noWIF', excluded_coins=['WIFUSDT']),
        ImprovementConfig(name='B_noWIF+TRX', excluded_coins=['WIFUSDT', 'TRXUSDT']),
        ImprovementConfig(name='B_noWIF+TRX+RUNE', excluded_coins=['WIFUSDT', 'TRXUSDT', 'RUNEUSDT']),
        
        # C) Additional bad hours
        ImprovementConfig(name='C_extraBadHrs',
                          bad_hours=[0, 3, 4, 8, 9, 10, 14, 18, 20, 21]),
        
        # D) Breakeven stop
        ImprovementConfig(name='D_BE@0.5%', breakeven_at_mfe=0.5),
        ImprovementConfig(name='D_BE@0.8%', breakeven_at_mfe=0.8),
        ImprovementConfig(name='D_BE@1.0%', breakeven_at_mfe=1.0),
        
        # E) Trailing stop
        ImprovementConfig(name='E_trail@1.0%_d0.4', trailing_activate_mfe=1.0, trailing_distance_pct=0.4),
        ImprovementConfig(name='E_trail@0.8%_d0.3', trailing_activate_mfe=0.8, trailing_distance_pct=0.3),
        ImprovementConfig(name='E_trail@1.2%_d0.5', trailing_activate_mfe=1.2, trailing_distance_pct=0.5),
        
        # F) Best combos
        ImprovementConfig(name='F_str≥0.50+noWIF',
                          min_strength=0.50, min_strength_volatile=0.45,
                          excluded_coins=['WIFUSDT']),
        ImprovementConfig(name='F_str≥0.45+BE@0.8+noWIF',
                          min_strength=0.45, min_strength_volatile=0.40,
                          excluded_coins=['WIFUSDT'],
                          breakeven_at_mfe=0.8),
        ImprovementConfig(name='F_str≥0.50+BE@0.8+noWIF+TRX',
                          min_strength=0.50, min_strength_volatile=0.45,
                          excluded_coins=['WIFUSDT', 'TRXUSDT'],
                          breakeven_at_mfe=0.8),
        ImprovementConfig(name='F_str≥0.45+trail@1.0+noWIF',
                          min_strength=0.45, min_strength_volatile=0.40,
                          excluded_coins=['WIFUSDT'],
                          trailing_activate_mfe=1.0, trailing_distance_pct=0.4),
        ImprovementConfig(name='F_KITCHEN_SINK',
                          min_strength=0.50, min_strength_volatile=0.45,
                          excluded_coins=['WIFUSDT', 'TRXUSDT'],
                          bad_hours=[0, 3, 4, 8, 9, 10, 14, 18, 20, 21],
                          breakeven_at_mfe=0.8,
                          trailing_activate_mfe=1.2, trailing_distance_pct=0.5),
    ]

    # Run all configs on IS and OOS
    print(f"\n🔬 Running {len(configs)} improvement configs...")
    header = (f"{'Config':<32} | {'IS PnL':>8} {'IS WR':>6} {'IS PF':>6} {'IS#':>5} {'SL':>4} {'TP':>4} {'BE':>4} "
              f"| {'OOS PnL':>8} {'OOS WR':>6} {'OOS PF':>6} {'OOS#':>5}")
    print(f"\n{header}")
    print('─' * 110)

    results = []
    for cfg in configs:
        r_is = run_improved_backtest(cfg, data_15m, data_4h, btc_daily, full_start, is_end)
        r_oos = run_improved_backtest(cfg, data_15m, data_4h, btc_daily, oos_start, full_end)

        is_marker = "★" if r_is['profit_factor'] > 1.05 else ""
        oos_marker = "★" if r_oos['profit_factor'] > 1.0 else ""
        both = " 🏆" if r_is['profit_factor'] > 1.05 and r_oos['profit_factor'] > 0.8 else ""

        print(f"{cfg.name:<32} | ${r_is['pnl']:>7.2f} {r_is['win_rate']:>5.1f}% "
              f"{r_is['profit_factor']:>5.2f} {r_is['total_trades']:>5} "
              f"{r_is.get('sl_exits',0):>4} {r_is.get('tp_exits',0):>4} {r_is.get('be_trail',0):>4} "
              f"| ${r_oos['pnl']:>7.2f} {r_oos['win_rate']:>5.1f}% "
              f"{r_oos['profit_factor']:>5.2f} {r_oos['total_trades']:>5}"
              f"{is_marker}{oos_marker}{both}")

        results.append({
            'name': cfg.name,
            'is': r_is, 'oos': r_oos,
            'is_pf': r_is['profit_factor'], 'oos_pf': r_oos['profit_factor'],
        })

    # Rank
    print(f"\n{'='*110}")
    print(f"RANKING by IS Profit Factor (then OOS)")
    print(f"{'='*110}")
    ranked = sorted(results, key=lambda r: (r['is_pf'], r['oos_pf']), reverse=True)
    for i, r in enumerate(ranked[:8]):
        is_r = r['is']
        oos_r = r['oos']
        print(f"\n  #{i+1}: {r['name']}")
        print(f"    IS:  PF={is_r['profit_factor']:.3f} | PnL=${is_r['pnl']:.2f} | {is_r['total_trades']}T | "
              f"WR={is_r['win_rate']:.1f}% | SL={is_r.get('sl_exits',0)} TP={is_r.get('tp_exits',0)} BE={is_r.get('be_trail',0)}")
        print(f"    OOS: PF={oos_r['profit_factor']:.3f} | PnL=${oos_r['pnl']:.2f} | {oos_r['total_trades']}T | "
              f"WR={oos_r['win_rate']:.1f}%")
        if is_r.get('monthly'):
            print(f"    Monthly: {', '.join(f'{m}:${v:.2f}' for m,v in sorted(is_r['monthly'].items()))}")

    # Final recommendation
    print(f"\n{'='*110}")
    print(f"RECOMMENDATION")
    print(f"{'='*110}")
    best = ranked[0]
    print(f"\n  Best overall: {best['name']}")
    print(f"  IS PF: {best['is_pf']:.3f} | OOS PF: {best['oos_pf']:.3f}")
    print(f"  Implement if IS PF > 1.05 AND OOS PF improved vs baseline")


if __name__ == "__main__":
    main()
