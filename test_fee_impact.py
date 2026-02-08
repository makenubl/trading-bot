#!/usr/bin/env python3
"""
Fee Impact Analysis: Taker vs Maker
====================================
Tests whether switching to maker fees (0.02%/side) flips PF above 1.0
"""
import sys
import os
import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List

import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Import everything from the existing backtest
from test_fix_validation import (
    fetch_klines, add_all_indicators, detect_regime_at,
    generate_signal, validate_against_htf, detect_divergence,
    BacktestConfig, Trade, CORRELATED_GROUPS, CACHE_DIR
)

from binance.client import Client
from dotenv import load_dotenv
load_dotenv()


def run_backtest_fees(config, data_15m, data_4h, btc_daily, start_date, end_date,
                      starting_capital=50.0, fee_rate=0.0004):
    """Run backtest with configurable fee rate"""
    capital = starting_capital
    peak_capital = capital
    max_drawdown = 0.0
    open_positions = {}
    all_trades = []
    daily_trades = defaultdict(int)
    last_trade_time = {}
    regime_cache = {}

    all_times = set()
    for sym, df in data_15m.items():
        mask = (df.index >= start_date) & (df.index <= end_date)
        all_times.update(df[mask].index.tolist())
    all_times = sorted(all_times)
    if not all_times:
        return {'config': config, 'trades': [], 'total_trades': 0,
                'final_capital': capital, 'pnl': 0, 'win_rate': 0, 'profit_factor': 0, 'max_drawdown': 0, 'total_fees': 0}

    symbols = list(data_15m.keys())
    leverage = 5
    risk_pct = 0.005

    for candle_time in all_times:
        date_str = candle_time.strftime('%Y-%m-%d')
        utc_hour = candle_time.hour
        weekday = candle_time.weekday()

        # Check SL/TP
        for sym in list(open_positions.keys()):
            trade = open_positions[sym]
            if sym not in data_15m:
                continue
            df = data_15m[sym]
            if candle_time not in df.index:
                continue
            candle = df.loc[candle_time]
            high, low = candle['high'], candle['low']
            hit_sl = hit_tp = False

            if trade.side == 'SHORT':
                if high >= trade.sl_price: hit_sl = True
                if low <= trade.tp_price: hit_tp = True
            else:
                if low <= trade.sl_price: hit_sl = True
                if high >= trade.tp_price: hit_tp = True

            if hit_sl and hit_tp:
                hit_tp = False

            if hit_sl:
                trade.exit_price = trade.sl_price
                trade.exit_time = candle_time
                trade.exit_reason = 'SL'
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

        # Regime
        if config.regime_enabled:
            day_date = candle_time.strftime('%Y-%m-%d')
            if day_date not in regime_cache:
                regime_cache[day_date] = detect_regime_at(btc_daily, candle_time)
            regime, allow_longs, allow_shorts, size_mult = regime_cache[day_date]
            if not allow_shorts and not allow_longs: continue
        else:
            allow_longs, allow_shorts, size_mult = False, True, 1.0

        # Scan symbols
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
                            skip_corr = True
                            break
                if skip_corr: break
            if skip_corr: continue

            df = data_15m[sym]
            if candle_time not in df.index: continue
            idx = df.index.get_loc(candle_time)
            if idx < 50: continue

            signal = generate_signal(df, idx, sym, funding_rate=0.0)
            if signal is None: continue
            sig_type, strength, sl_pct_raw, reasons = signal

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
            position_value = min(position_value, max_pos)
            position_value *= size_mult
            if position_value < 5: continue
            quantity = position_value / entry_price

            trade = Trade(symbol=sym, side=sig_type, entry_price=entry_price,
                          entry_time=candle_time, sl_price=sl_price, tp_price=tp_price,
                          quantity=quantity)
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
        return {'config': config, 'trades': [], 'total_trades': 0,
                'final_capital': capital, 'pnl': 0, 'win_rate': 0, 'profit_factor': 0,
                'max_drawdown': 0, 'total_fees': 0}

    winners = [t for t in all_trades if t.pnl > 0]
    losers = [t for t in all_trades if t.pnl <= 0]
    gross_profit = sum(t.pnl for t in winners) if winners else 0
    gross_loss = abs(sum(t.pnl for t in losers)) if losers else 0.001
    total_fees = sum(t.entry_price * t.quantity * fee_rate * 2 for t in all_trades)

    monthly = defaultdict(float)
    for t in all_trades:
        m = t.entry_time.strftime('%Y-%m')
        monthly[m] += t.pnl
    neg_months = sum(1 for v in monthly.values() if v < 0)

    return {
        'config': config, 'trades': all_trades, 'total_trades': len(all_trades),
        'final_capital': capital, 'pnl': capital - starting_capital,
        'pnl_pct': ((capital - starting_capital) / starting_capital) * 100,
        'win_rate': len(winners) / len(all_trades) * 100,
        'profit_factor': gross_profit / gross_loss if gross_loss > 0 else 0,
        'max_drawdown': max_drawdown,
        'avg_pnl': np.mean([t.pnl for t in all_trades]),
        'winners': len(winners), 'losers': len(losers),
        'total_fees': total_fees,
        'neg_months': neg_months, 'monthly': dict(monthly),
    }


def main():
    print("=" * 100)
    print("MAKER vs TAKER FEE IMPACT ANALYSIS")
    print("=" * 100)

    client = Client(os.getenv("BINANCE_API_KEY"), os.getenv("BINANCE_API_SECRET"))

    test_symbols = ['SOLUSDT', 'DOGEUSDT', 'XRPUSDT', 'WIFUSDT', 'TRXUSDT', 'FILUSDT', 'RUNEUSDT']
    start_str = "1 Aug, 2025"
    end_str = "8 Feb, 2026"

    # Load data
    print("\n📥 Loading cached data...")
    data_15m = {}
    data_4h = {}

    for sym in test_symbols:
        try:
            df = fetch_klines(client, sym, '15m', start_str, end_str)
            if len(df) > 100:
                df = add_all_indicators(df)
                data_15m[sym] = df
        except Exception as e:
            print(f"  ❌ {sym} 15m: {e}")
        try:
            df4h = fetch_klines(client, sym, '4h', start_str, end_str)
            if len(df4h) > 50:
                df4h = add_all_indicators(df4h)
                data_4h[sym] = df4h
        except Exception as e:
            print(f"  ❌ {sym} 4h: {e}")

    btc_daily_file = os.path.join(CACHE_DIR, 'BTCUSDT_1d_extended.parquet')
    btc_daily = pd.read_parquet(btc_daily_file)
    print(f"✅ Loaded {len(data_15m)} symbols")

    # Date ranges
    full_start = pd.Timestamp("2025-08-01")
    is_end = pd.Timestamp("2026-01-05")
    oos_start = pd.Timestamp("2026-01-05")
    full_end = pd.Timestamp("2026-02-08")

    # Configs to test
    configs = [
        BacktestConfig(name='COMBO_B', tp_pct=2.5, max_daily_trades=10,
                       bad_days=[], bad_hours=[0, 3, 4, 20, 21], regime_enabled=True),
        BacktestConfig(name='COMBO_A', tp_pct=2.0, max_daily_trades=10,
                       bad_days=[0], bad_hours=[0, 3, 4, 6, 20, 21], regime_enabled=True),
        BacktestConfig(name='TP=2%_NoBadDays', tp_pct=2.0, max_daily_trades=25,
                       bad_days=[], bad_hours=[0, 3, 4, 6, 20, 21], regime_enabled=True),
        BacktestConfig(name='TP=1.5%_regime', tp_pct=1.5, max_daily_trades=25,
                       bad_days=[0, 2, 4, 6], bad_hours=[0, 3, 4, 6, 20, 21], regime_enabled=True),
        BacktestConfig(name='TP=2%_noregime', tp_pct=2.0, max_daily_trades=25,
                       bad_days=[0, 2, 4, 6], bad_hours=[0, 3, 4, 6, 20, 21], regime_enabled=False),
        BacktestConfig(name='COMBO_B_noregime', tp_pct=2.5, max_daily_trades=10,
                       bad_days=[], bad_hours=[0, 3, 4, 20, 21], regime_enabled=False),
        # NEW: Aggressive combos that could benefit most from maker fees
        BacktestConfig(name='TP=2%_MaxT=5_NoFilt', tp_pct=2.0, max_daily_trades=5,
                       bad_days=[], bad_hours=[], regime_enabled=True),
        BacktestConfig(name='TP=2.5%_MaxT=5_NoFilt', tp_pct=2.5, max_daily_trades=5,
                       bad_days=[], bad_hours=[], regime_enabled=True),
    ]

    # Fee scenarios
    fee_scenarios = [
        ('TAKER 0.04%/side (current)',  0.0004),
        ('MAKER 0.02%/side (post-only)', 0.0002),
        ('VIP1 MAKER 0.016%/side',       0.00016),
        ('ZERO FEES (edge ceiling)',      0.0),
    ]

    # Run all combinations
    for cfg in configs:
        print(f'\n{"=" * 95}')
        print(f'Config: {cfg.name} (TP={cfg.tp_pct}% MaxT={cfg.max_daily_trades} '
              f'BadDays={len(cfg.bad_days)} Regime={"ON" if cfg.regime_enabled else "OFF"})')
        print(f'{"=" * 95}')

        header = (f'{"Fee Scenario":>32} | {"IS PnL":>8} {"IS WR":>6} {"IS PF":>6} {"IS #":>5} {"$Fee":>6} '
                  f'| {"OOS PnL":>8} {"OOS WR":>6} {"OOS PF":>6} {"OOS #":>5} {"$Fee":>6}')
        print(header)
        print('-' * 95)

        for fee_name, fee_rate in fee_scenarios:
            r_is = run_backtest_fees(cfg, data_15m, data_4h, btc_daily, full_start, is_end, fee_rate=fee_rate)
            r_oos = run_backtest_fees(cfg, data_15m, data_4h, btc_daily, oos_start, full_end, fee_rate=fee_rate)

            is_fees = r_is.get('total_fees', 0)
            oos_fees = r_oos.get('total_fees', 0)

            # Highlight if IS PF > 1.0
            marker = " ★" if r_is['profit_factor'] > 1.0 else ""

            print(f'{fee_name:>32} | ${r_is["pnl"]:>7.2f} {r_is["win_rate"]:>5.1f}% '
                  f'{r_is["profit_factor"]:>5.2f} {r_is["total_trades"]:>5} ${is_fees:>5.2f} '
                  f'| ${r_oos["pnl"]:>7.2f} {r_oos["win_rate"]:>5.1f}% '
                  f'{r_oos["profit_factor"]:>5.2f} {r_oos["total_trades"]:>5} ${oos_fees:>5.2f}{marker}')

    # Summary
    print("\n" + "=" * 95)
    print("KEY QUESTIONS ANSWERED")
    print("=" * 95)
    print()
    print("1. Does switching to maker fees flip PF > 1.0 in-sample?")
    print("2. What's the theoretical max edge (zero fees)?")
    print("3. Which config benefits most from fee reduction?")
    print()
    print("If IS PF with maker > 1.05 → implement maker orders + deploy")
    print("If IS PF with maker 1.0-1.05 → marginal, needs more signal work too")
    print("If IS PF with zero fees < 1.1 → signal itself is broken, fees aren't the fix")


if __name__ == "__main__":
    main()
