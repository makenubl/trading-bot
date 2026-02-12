#!/usr/bin/env python3
"""
ULTRA SNIPER Backtest — Expanded Coin Universe
=================================================
Tests the v3.2.1 ULTRA SNIPER config across a MUCH larger coin pool:
  - str >= 0.70, TP 2.0%, dynamic SL, max 1 trade/day, max 1 position
  - Maker fees (0.02% entry, taker 0.04% exit)
  - Walk-forward: 4-month IS (Aug-Nov 2025) / 2-month OOS (Dec 2025-Jan 2026)

Expanded from 7 coins → ~25 liquid Binance Futures coins.
Goal: More coins = more chances for a ≥0.70 signal = more trades, better statistical significance.
"""

import sys, os, math, time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from datetime import datetime, timezone, timedelta
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_fix_validation import (
    fetch_klines, add_all_indicators, detect_regime_at,
    generate_signal, validate_against_htf, detect_divergence,
    BacktestConfig, Trade, CORRELATED_GROUPS, CACHE_DIR
)
from binance.client import Client
from dotenv import load_dotenv
load_dotenv()


# =============================================================================
# EXPANDED COIN UNIVERSE — Top liquid Binance Futures pairs
# Excludes blacklisted coins from config/pairs.py
# =============================================================================
EXPANDED_COINS = [
    # --- Original 7 (minus blacklisted WIF, TRX) ---
    'SOLUSDT', 'DOGEUSDT', 'XRPUSDT', 'FILUSDT', 'RUNEUSDT',
    # --- Large-cap alts ---
    'MATICUSDT',    # MATIC/POL — high liquidity
    'AVAXUSDT',     # Note: blacklisted in pairs.py, but let's test in backtest to see sniper behavior
    'LINKUSDT',     # Blacklisted, but sniper threshold may change behavior
    'ATOMUSDT',     # Cosmos
    'ICPUSDT',      # Internet Computer
    'UNIUSDT',      # Uniswap
    # --- Mid-cap with good volume ---
    'LDOUSDT',      # Lido
    'MKRUSDT',      # Maker
    'CRVUSDT',      # Curve
    'GRTUSDT',      # The Graph
    'SANDUSDT',     # Sandbox
    'MANAUSDT',     # Decentraland
    'GALAUSDT',     # Gala
    'CFXUSDT',      # Conflux
    'AGIXUSDT',     # SingularityNET
    'APEUSDT',      # ApeCoin
    'IMXUSDT',      # Immutable X
    'PENDLEUSDT',   # Pendle
    'JUPUSDT',      # Jupiter
    'WUSDT',        # Wormhole
    'ONDOUSDT',     # Ondo
    'PYTHUSDT',     # Pyth Network
    'ZECUSDT',      # Zcash
    'EOSUSDT',      # EOS
    'COMPUSDT',     # Compound
    'ARUSDT',       # Arweave
    'SEIUSDT',      # Sei (blacklisted, but test sniper behavior)
    '1000PEPEUSDT', # Pepe
    '1000BONKUSDT', # Bonk (blacklisted, but test sniper)
    'FLOKIUSDT',    # Floki
]

# Correlation groups (expanded)
EXPANDED_CORR_GROUPS = [
    ['SOLUSDT', 'AVAXUSDT', 'APTUSDT'],
    ['DOGEUSDT', '1000PEPEUSDT', '1000BONKUSDT', 'FLOKIUSDT'],
    ['LINKUSDT', 'GRTUSDT'],
    ['SANDUSDT', 'MANAUSDT', 'GALAUSDT'],
    ['MATICUSDT', 'IMXUSDT'],
]


@dataclass
class SniperConfig:
    name: str
    min_strength: float = 0.70
    min_strength_volatile: float = 0.70
    tp_pct: float = 2.0
    max_daily_trades: int = 1
    max_positions: int = 1
    bad_hours: list = field(default_factory=lambda: [0, 3, 4, 8, 9, 10, 14, 18, 20, 21])
    bad_days: list = field(default_factory=list)
    regime_enabled: bool = True
    cooldown_minutes: int = 60
    excluded_coins: list = field(default_factory=list)
    entry_fee_rate: float = 0.0002   # Maker 0.02%
    exit_fee_rate: float = 0.0004    # Taker 0.04%


VOLATILE_COINS = ['DOGE', 'PEPE', 'SHIB', 'WIF', 'FLOKI', 'BONK', 'MANA',
                  'SAND', 'GALA', 'APE', 'CFX', 'AGIX', 'W']


def run_sniper_backtest(config: SniperConfig, data_15m, data_4h, btc_daily,
                        start_date, end_date, starting_capital=38.0):
    """Run ULTRA SNIPER backtest — faithful replica of live bot logic"""
    capital = starting_capital
    peak_capital = capital
    max_drawdown = 0.0
    open_positions = {}
    all_trades = []
    daily_trades = defaultdict(int)
    last_trade_time = {}
    regime_cache = {}

    # Build time index
    all_times = set()
    for sym, df in data_15m.items():
        mask = (df.index >= start_date) & (df.index <= end_date)
        all_times.update(df[mask].index.tolist())
    all_times = sorted(all_times)
    if not all_times:
        return None

    symbols = [s for s in data_15m.keys() if s not in config.excluded_coins]
    leverage = 5
    risk_pct = 0.005  # 0.5% risk per trade

    for candle_time in all_times:
        date_str = candle_time.strftime('%Y-%m-%d')
        utc_hour = candle_time.hour
        weekday = candle_time.weekday()

        # --- CHECK SL/TP ---
        for sym in list(open_positions.keys()):
            trade = open_positions[sym]
            if sym not in data_15m:
                continue
            df = data_15m[sym]
            if candle_time not in df.index:
                continue
            candle = df.loc[candle_time]
            high, low, close = candle['high'], candle['low'], candle['close']

            hit_sl = hit_tp = False
            if trade.side == 'SHORT':
                if high >= trade.sl_price: hit_sl = True
                if low <= trade.tp_price: hit_tp = True
            else:
                if low <= trade.sl_price: hit_sl = True
                if high >= trade.tp_price: hit_tp = True

            if hit_sl and hit_tp:
                hit_tp = False  # Conservative: SL wins tie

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
                entry_fee = trade.entry_price * trade.quantity * config.entry_fee_rate
                exit_fee = trade.exit_price * trade.quantity * config.exit_fee_rate
                trade.pnl = raw_pnl - entry_fee - exit_fee
                capital += trade.pnl
                all_trades.append(trade)
                del open_positions[sym]
                if capital > peak_capital:
                    peak_capital = capital
                dd = (peak_capital - capital) / peak_capital * 100 if peak_capital > 0 else 0
                max_drawdown = max(max_drawdown, dd)

        # --- ENTRY FILTERS ---
        if weekday in config.bad_days: continue
        if utc_hour in config.bad_hours: continue
        if daily_trades[date_str] >= config.max_daily_trades: continue
        if len(open_positions) >= config.max_positions: continue
        if capital < starting_capital * 0.90: continue  # Circuit breaker at -10%

        # Regime check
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

            # Cooldown
            if sym in last_trade_time:
                mins = (candle_time - last_trade_time[sym]).total_seconds() / 60
                if mins < config.cooldown_minutes: continue

            # Correlation check
            skip_corr = False
            for group in EXPANDED_CORR_GROUPS:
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

            # Generate signal
            signal = generate_signal(df, idx, sym, funding_rate=0.0)
            if signal is None: continue
            sig_type, strength, sl_pct_raw, reasons = signal

            # SNIPER THRESHOLD — the key filter
            is_volatile = any(v in sym for v in VOLATILE_COINS)
            min_str = config.min_strength_volatile if is_volatile else config.min_strength
            if strength < min_str: continue

            # Direction filter
            if sig_type == 'LONG' and not allow_longs: continue
            if sig_type == 'SHORT' and not allow_shorts: continue

            # HTF validation
            htf_df = data_4h.get(sym)
            if htf_df is not None:
                if not validate_against_htf(sig_type, htf_df, candle_time): continue

            # Confirmation entry (limit order offset)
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

            # Set TP/SL
            tp_pct = config.tp_pct / 100
            if sig_type == 'LONG':
                sl_price = entry_price * (1 - sl_pct_raw)
                tp_price = entry_price * (1 + tp_pct)
            else:
                sl_price = entry_price * (1 + sl_pct_raw)
                tp_price = entry_price * (1 - tp_pct)

            # Position sizing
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
            open_positions[sym] = trade
            daily_trades[date_str] += 1
            last_trade_time[sym] = candle_time

    # Close remaining positions at last price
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
            entry_fee = trade.entry_price * trade.quantity * config.entry_fee_rate
            exit_fee = trade.exit_price * trade.quantity * config.exit_fee_rate
            trade.pnl = raw_pnl - entry_fee - exit_fee
            capital += trade.pnl
            all_trades.append(trade)

    return all_trades, capital, max_drawdown


def analyze_results(trades, starting_capital, label=""):
    """Analyze backtest results"""
    if not trades:
        print(f"  {label}: NO TRADES")
        return None

    winners = [t for t in trades if t.pnl > 0]
    losers = [t for t in trades if t.pnl <= 0]
    gross_profit = sum(t.pnl for t in winners) if winners else 0
    gross_loss = abs(sum(t.pnl for t in losers)) if losers else 0.001
    pf = gross_profit / gross_loss
    pnl = sum(t.pnl for t in trades)
    wr = len(winners) / len(trades) * 100

    # Monthly breakdown
    monthly = defaultdict(float)
    monthly_count = defaultdict(int)
    for t in trades:
        m = t.entry_time.strftime('%Y-%m')
        monthly[m] += t.pnl
        monthly_count[m] += 1
    neg_months = sum(1 for v in monthly.values() if v < 0)

    # Per-coin breakdown
    coin_pnl = defaultdict(float)
    coin_count = defaultdict(int)
    coin_wins = defaultdict(int)
    for t in trades:
        coin_pnl[t.symbol] += t.pnl
        coin_count[t.symbol] += 1
        if t.pnl > 0:
            coin_wins[t.symbol] += 1

    # Exit breakdown
    sl_exits = sum(1 for t in trades if t.exit_reason == 'SL')
    tp_exits = sum(1 for t in trades if t.exit_reason == 'TP')

    # Signal strength stats
    avg_trade_pnl = pnl / len(trades)

    return {
        'label': label,
        'trades': len(trades),
        'winners': len(winners),
        'losers': len(losers),
        'pnl': pnl,
        'win_rate': wr,
        'profit_factor': pf,
        'neg_months': neg_months,
        'monthly': dict(monthly),
        'monthly_count': dict(monthly_count),
        'coin_pnl': dict(coin_pnl),
        'coin_count': dict(coin_count),
        'coin_wins': dict(coin_wins),
        'sl_exits': sl_exits,
        'tp_exits': tp_exits,
        'avg_trade': avg_trade_pnl,
    }


def print_results(r):
    """Pretty-print results"""
    if r is None: return
    print(f"\n{'='*80}")
    print(f"  {r['label']}")
    print(f"{'='*80}")
    print(f"  Trades: {r['trades']}  |  W: {r['winners']}  L: {r['losers']}  |  WR: {r['win_rate']:.1f}%")
    print(f"  PnL: ${r['pnl']:+.2f}  |  PF: {r['profit_factor']:.2f}  |  Avg: ${r['avg_trade']:+.4f}")
    print(f"  Exits: {r['tp_exits']} TP / {r['sl_exits']} SL  |  Neg months: {r['neg_months']}")

    print(f"\n  📅 Monthly:")
    for m in sorted(r['monthly'].keys()):
        cnt = r['monthly_count'].get(m, 0)
        pnl = r['monthly'][m]
        flag = '🟢' if pnl >= 0 else '🔴'
        print(f"    {m}: ${pnl:+.2f} ({cnt} trades) {flag}")

    print(f"\n  🪙 Per-coin:")
    sorted_coins = sorted(r['coin_pnl'].items(), key=lambda x: x[1], reverse=True)
    for coin, pnl in sorted_coins:
        cnt = r['coin_count'][coin]
        wins = r['coin_wins'].get(coin, 0)
        wr = wins / cnt * 100 if cnt > 0 else 0
        flag = '✅' if pnl > 0 else '❌'
        print(f"    {coin:16s}: ${pnl:+.2f}  ({wins}/{cnt} = {wr:.0f}% WR) {flag}")


def main():
    print("=" * 100)
    print("ULTRA SNIPER BACKTEST — EXPANDED COIN UNIVERSE")
    print("=" * 100)
    print(f"\nConfig: str>=0.70, TP 2.0%, dynamic SL, max 1/day, 1 pos, maker entry fees")
    print(f"Capital: $38.00 (current balance)")

    client = Client(os.getenv("BINANCE_API_KEY"), os.getenv("BINANCE_API_SECRET"))

    # =========================================================================
    # FETCH DATA
    # =========================================================================
    print(f"\n📥 Fetching data for {len(EXPANDED_COINS)} coins...")
    print(f"   Period: Aug 1, 2025 → Feb 8, 2026 (6 months + 1 week)")

    data_15m = {}
    data_4h = {}
    failed = []

    for sym in EXPANDED_COINS:
        try:
            df = fetch_klines(client, sym, '15m', "1 Aug, 2025", "8 Feb, 2026")
            if len(df) > 200:
                df = add_all_indicators(df)
                data_15m[sym] = df
            else:
                failed.append((sym, f"only {len(df)} candles"))
                continue
        except Exception as e:
            failed.append((sym, str(e)))
            continue

        try:
            df4h = fetch_klines(client, sym, '4h', "1 Aug, 2025", "8 Feb, 2026")
            if len(df4h) > 50:
                df4h = add_all_indicators(df4h)
                data_4h[sym] = df4h
        except:
            pass  # 4h is optional (HTF validation)

    # BTC daily for regime detection
    btc_daily_file = os.path.join(CACHE_DIR, 'BTCUSDT_1d_extended.parquet')
    if os.path.exists(btc_daily_file):
        btc_daily = pd.read_parquet(btc_daily_file)
        print(f"  [cache] BTC daily: {len(btc_daily)} candles")
    else:
        btc_daily = fetch_klines(client, 'BTCUSDT', '1d', "1 Jan, 2024", "8 Feb, 2026")
        btc_daily = add_all_indicators(btc_daily)

    print(f"\n✅ Loaded {len(data_15m)} coins (15m), {len(data_4h)} coins (4h)")
    if failed:
        print(f"⚠️  Failed/insufficient: {', '.join(f'{s}({r})' for s,r in failed)}")

    # =========================================================================
    # WALK-FORWARD: 4-month IS / 2-month OOS
    # =========================================================================
    is_start = pd.Timestamp("2025-08-01")
    is_end = pd.Timestamp("2025-11-30 23:59:59")
    oos_start = pd.Timestamp("2025-12-01")
    oos_end = pd.Timestamp("2026-02-08 23:59:59")

    print(f"\n📊 Walk-forward split:")
    print(f"   IS:  {is_start.date()} → {is_end.date()} (4 months)")
    print(f"   OOS: {oos_start.date()} → {oos_end.date()} (2+ months)")

    # =========================================================================
    # RUN SNIPER BACKTEST
    # =========================================================================
    config = SniperConfig(name="ULTRA SNIPER v3.2.1 — Expanded Universe")

    print(f"\n🎯 Running ULTRA SNIPER backtest on {len(data_15m)} coins...")

    # --- IN-SAMPLE ---
    print(f"\n--- IN-SAMPLE ({is_start.date()} → {is_end.date()}) ---")
    result_is = run_sniper_backtest(config, data_15m, data_4h, btc_daily,
                                    is_start, is_end, starting_capital=38.0)
    if result_is:
        trades_is, cap_is, dd_is = result_is
        r_is = analyze_results(trades_is, 38.0, f"IN-SAMPLE ({len(data_15m)} coins)")
        if r_is:
            print_results(r_is)
            print(f"  Max drawdown: {dd_is:.1f}%")
    else:
        r_is = None
        print("  ❌ No IS results")

    # --- OUT-OF-SAMPLE ---
    print(f"\n--- OUT-OF-SAMPLE ({oos_start.date()} → {oos_end.date()}) ---")
    result_oos = run_sniper_backtest(config, data_15m, data_4h, btc_daily,
                                     oos_start, oos_end, starting_capital=38.0)
    if result_oos:
        trades_oos, cap_oos, dd_oos = result_oos
        r_oos = analyze_results(trades_oos, 38.0, f"OUT-OF-SAMPLE ({len(data_15m)} coins)")
        if r_oos:
            print_results(r_oos)
            print(f"  Max drawdown: {dd_oos:.1f}%")
    else:
        r_oos = None
        print("  ❌ No OOS results")

    # =========================================================================
    # COMPARISON: Original 5 coins vs Expanded
    # =========================================================================
    original_coins = ['SOLUSDT', 'DOGEUSDT', 'XRPUSDT', 'FILUSDT', 'RUNEUSDT']
    original_15m = {k: v for k, v in data_15m.items() if k in original_coins}
    original_4h = {k: v for k, v in data_4h.items() if k in original_coins}

    config_orig = SniperConfig(name="ULTRA SNIPER v3.2.1 — Original 5 coins")

    print(f"\n\n{'='*100}")
    print(f"COMPARISON: Original 5 coins vs Expanded {len(data_15m)} coins")
    print(f"{'='*100}")

    # IS on original
    result_orig_is = run_sniper_backtest(config_orig, original_15m, original_4h, btc_daily,
                                          is_start, is_end, starting_capital=38.0)
    if result_orig_is:
        trades_orig_is, _, _ = result_orig_is
        r_orig_is = analyze_results(trades_orig_is, 38.0, "ORIGINAL 5 — IS")
        if r_orig_is:
            print_results(r_orig_is)

    # OOS on original
    result_orig_oos = run_sniper_backtest(config_orig, original_15m, original_4h, btc_daily,
                                           oos_start, oos_end, starting_capital=38.0)
    if result_orig_oos:
        trades_orig_oos, _, _ = result_orig_oos
        r_orig_oos = analyze_results(trades_orig_oos, 38.0, "ORIGINAL 5 — OOS")
        if r_orig_oos:
            print_results(r_orig_oos)

    # =========================================================================
    # SENSITIVITY: Try different thresholds on expanded universe
    # =========================================================================
    print(f"\n\n{'='*100}")
    print(f"THRESHOLD SENSITIVITY SWEEP (expanded {len(data_15m)} coins)")
    print(f"{'='*100}")
    print(f"{'Config':40s} | {'IS Tr':>5s} {'IS PF':>6s} {'IS PnL':>8s} {'IS WR':>5s} {'IS NM':>5s} | "
          f"{'OOS Tr':>6s} {'OOS PF':>6s} {'OOS PnL':>8s} {'OOS WR':>5s} {'OOS NM':>6s}")
    print("-" * 130)

    for str_thresh in [0.60, 0.65, 0.70, 0.75, 0.80]:
        for max_trades in [1, 2, 3]:
            for max_pos in [1, 2]:
                cfg = SniperConfig(
                    name=f"str>={str_thresh:.2f} max{max_trades}/day pos{max_pos}",
                    min_strength=str_thresh,
                    min_strength_volatile=str_thresh,
                    max_daily_trades=max_trades,
                    max_positions=max_pos,
                )

                res_is = run_sniper_backtest(cfg, data_15m, data_4h, btc_daily,
                                              is_start, is_end, starting_capital=38.0)
                res_oos = run_sniper_backtest(cfg, data_15m, data_4h, btc_daily,
                                               oos_start, oos_end, starting_capital=38.0)

                if res_is and res_is[0]:
                    ri = analyze_results(res_is[0], 38.0)
                    is_tr = ri['trades']; is_pf = ri['profit_factor']; is_pnl = ri['pnl']
                    is_wr = ri['win_rate']; is_nm = ri['neg_months']
                else:
                    is_tr = 0; is_pf = 0; is_pnl = 0; is_wr = 0; is_nm = 0

                if res_oos and res_oos[0]:
                    ro = analyze_results(res_oos[0], 38.0)
                    oos_tr = ro['trades']; oos_pf = ro['profit_factor']; oos_pnl = ro['pnl']
                    oos_wr = ro['win_rate']; oos_nm = ro['neg_months']
                else:
                    oos_tr = 0; oos_pf = 0; oos_pnl = 0; oos_wr = 0; oos_nm = 0

                both_pf = '✅' if is_pf > 1.0 and oos_pf > 1.0 else '  '
                print(f"  {cfg.name:38s} | {is_tr:5d} {is_pf:6.2f} ${is_pnl:+7.2f} {is_wr:5.1f} {is_nm:5d} | "
                      f"{oos_tr:6d} {oos_pf:6.2f} ${oos_pnl:+7.2f} {oos_wr:5.1f} {oos_nm:6d} {both_pf}")

    # =========================================================================
    # SUMMARY
    # =========================================================================
    print(f"\n\n{'='*100}")
    print(f"SUMMARY")
    print(f"{'='*100}")
    print(f"Coins tested: {len(data_15m)} (fetched from Binance Futures)")
    print(f"Coins with 15m data: {', '.join(sorted(data_15m.keys()))}")
    if r_is and r_oos:
        print(f"\nULTRA SNIPER on {len(data_15m)} coins:")
        print(f"  IS:  {r_is['trades']} trades, PF {r_is['profit_factor']:.2f}, "
              f"${r_is['pnl']:+.2f}, {r_is['win_rate']:.1f}% WR, {r_is['neg_months']} neg months")
        print(f"  OOS: {r_oos['trades']} trades, PF {r_oos['profit_factor']:.2f}, "
              f"${r_oos['pnl']:+.2f}, {r_oos['win_rate']:.1f}% WR, {r_oos['neg_months']} neg months")
        if r_is['profit_factor'] > 1.0 and r_oos['profit_factor'] > 1.0:
            print(f"\n  ✅ PROFITABLE IN BOTH IS AND OOS with expanded universe!")
        else:
            print(f"\n  ⚠️  Edge degrades with more coins — investigate per-coin breakdown")

    # New coins contribution
    if r_is:
        new_coins = {k: v for k, v in r_is['coin_pnl'].items() if k not in original_coins}
        if new_coins:
            print(f"\n  📊 New coins contribution (IS):")
            for c, pnl in sorted(new_coins.items(), key=lambda x: x[1], reverse=True):
                cnt = r_is['coin_count'].get(c, 0)
                print(f"    {c:16s}: ${pnl:+.2f} ({cnt} trades)")
            new_pnl = sum(new_coins.values())
            print(f"    {'TOTAL NEW':16s}: ${new_pnl:+.2f}")


if __name__ == "__main__":
    main()
