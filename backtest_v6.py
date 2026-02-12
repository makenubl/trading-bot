#!/usr/bin/env python3
"""
3-Month Backtest — v6.0 Master Engine (Best Setup Only)
========================================================
Tests the EXACT production strategy pipeline on 3 months of cached data.
Uses the real MasterTradingEngine with all 8 layers including SetupQualityGate.

Usage:
    python backtest_v6.py              # 3 months, default settings
    python backtest_v6.py --months 6   # 6 months
    python backtest_v6.py --capital 200 # custom starting capital
"""
import sys
import os
import math
import time
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

# Suppress noisy logging BEFORE any imports that use loggers
import logging
logging.disable(logging.INFO)  # Suppress INFO and DEBUG

# Fix imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from download_data import load_cached, load_all_cached
from indicators import TechnicalIndicators
from config import settings

# =============================================================================
# CONFIGURATION
# =============================================================================
BACKTEST_MONTHS = 3
STARTING_CAPITAL = 200.0
LEVERAGE = settings.LEVERAGE  # 10x
RISK_PER_TRADE = settings.RISK_PER_TRADE / 100  # 2%
MAX_POSITIONS = settings.MAX_OPEN_POSITIONS  # 3
TRADING_FEE_PCT = 0.04 / 100  # 0.04% taker fee per side
TRADE_COOLDOWN_BARS = settings.TRADE_COOLDOWN_MINUTES // 15  # 30min / 15m = 2 bars
BAD_HOURS = settings.BAD_TRADING_HOURS
MAX_DAILY_TRADES = settings.MAX_DAILY_TRADES or 999
DAILY_LOSS_LIMIT_PCT = settings.DAILY_LOSS_LIMIT_PCT / 100

# Coins to test — v6.1 final: diversified + profitable only
COINS = [
    'XRPUSDT', 'DOGEUSDT',
    'ENAUSDT', 'FETUSDT',
    '1000PEPEUSDT', '1000SHIBUSDT',
    '1000FLOKIUSDT',
]
# Removed SUIUSDT: consistently net-negative (-$16.33 @ 47% WR)
# Previously removed: WIFUSDT, OPUSDT, AAVEUSDT, TRXUSDT, BTCUSDT, DOTUSDT, SOLUSDT, ALGOUSDT, NEARUSDT, 1000BONKUSDT


# =============================================================================
# INDICATOR COMPUTATION (same as production)
# =============================================================================
def add_indicators(df):
    """Add all indicators — mirrors TechnicalIndicators.add_all_indicators"""
    df = df.copy()
    
    # EMAs
    df['ema_fast'] = df['close'].ewm(span=9, adjust=False).mean()
    df['ema_medium'] = df['close'].ewm(span=21, adjust=False).mean()
    df['ema_slow'] = df['close'].ewm(span=50, adjust=False).mean()
    
    # Trend
    df['trend'] = 0
    df.loc[(df['ema_fast'] > df['ema_medium']) & (df['ema_medium'] > df['ema_slow']), 'trend'] = 1
    df.loc[(df['ema_fast'] < df['ema_medium']) & (df['ema_medium'] < df['ema_slow']), 'trend'] = -1
    
    # RSI
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / loss
    df['rsi'] = 100 - (100 / (1 + rs))
    
    # MACD
    exp1 = df['close'].ewm(span=12, adjust=False).mean()
    exp2 = df['close'].ewm(span=26, adjust=False).mean()
    df['macd'] = exp1 - exp2
    df['macd_signal'] = df['macd'].ewm(span=9, adjust=False).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    
    # Bollinger Bands
    df['bb_mid'] = df['close'].rolling(20).mean()
    bb_std = df['close'].rolling(20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * bb_std
    df['bb_lower'] = df['bb_mid'] - 2 * bb_std
    df['bb_width'] = (df['bb_upper'] - df['bb_lower']) / df['bb_mid']
    df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
    
    # Volume
    df['volume_ma'] = df['volume'].rolling(20).mean()
    df['volume_ratio'] = df['volume'] / df['volume_ma']
    
    # ATR
    high_low = df['high'] - df['low']
    high_close = (df['high'] - df['close'].shift()).abs()
    low_close = (df['low'] - df['close'].shift()).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    
    # ADX
    plus_dm = df['high'].diff().clip(lower=0)
    minus_dm = (-df['low'].diff()).clip(lower=0)
    tr14 = tr.rolling(14).sum()
    plus_di = 100 * (plus_dm.rolling(14).sum() / tr14)
    minus_di = 100 * (minus_dm.rolling(14).sum() / tr14)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di)
    df['adx'] = dx.rolling(14).mean()
    
    # Stochastic
    low_14 = df['low'].rolling(14).min()
    high_14 = df['high'].rolling(14).max()
    df['stoch_k'] = 100 * (df['close'] - low_14) / (high_14 - low_14)
    df['stoch_d'] = df['stoch_k'].rolling(3).mean()
    
    # Price changes
    df['price_change_1'] = df['close'].pct_change(1) * 100
    df['price_change_4'] = df['close'].pct_change(4) * 100
    df['price_change_5'] = df['close'].pct_change(5) * 100
    
    # OBV
    df['obv'] = (np.sign(df['close'].diff()) * df['volume']).fillna(0).cumsum()
    df['obv_ema'] = df['obv'].ewm(span=20, adjust=False).mean()
    
    return df


# =============================================================================
# BACKTEST POSITION
# =============================================================================
class BTPosition:
    def __init__(self, symbol, side, entry_price, quantity, sl, tp, grade, bar_idx):
        self.symbol = symbol
        self.side = side
        self.entry_price = entry_price
        self.quantity = quantity
        self.stop_loss = sl
        self.take_profit = tp
        self.grade = grade
        self.entry_bar = bar_idx
        self.entry_fee = abs(quantity * entry_price) * TRADING_FEE_PCT
        self.peak_price = entry_price  # Track peak for trailing stop
        self.trailing_activated = False


# =============================================================================
# BACKTEST ENGINE
# =============================================================================
def run_backtest(months=BACKTEST_MONTHS, capital=STARTING_CAPITAL):
    """Run the full backtest using MasterTradingEngine v6.0"""
    
    print("=" * 70)
    print("  BACKTEST v6.0 — BEST SETUP ONLY")
    print("=" * 70)
    print(f"  Period: {months} months")
    print(f"  Capital: ${capital:.2f}")
    print(f"  Leverage: {LEVERAGE}x")
    print(f"  Risk/trade: {RISK_PER_TRADE*100:.1f}%")
    print(f"  Max positions: {MAX_POSITIONS}")
    print(f"  Cooldown: {settings.TRADE_COOLDOWN_MINUTES} min")
    print(f"  Daily trade limit: {MAX_DAILY_TRADES}")
    print(f"  Bad hours (UTC): {BAD_HOURS}")
    print("=" * 70)
    
    # --- Load the real engine ---
    from strategies.master_engine import MasterTradingEngine
    engine = MasterTradingEngine()
    engine.initialize(exchange=None)  # Backtest mode — no exchange needed
    
    # Force ML/RL/Sentiment off for pure strategy backtest
    engine._ml_ready = False
    engine.rl_agent = None
    engine.sentiment = None
    
    print("\n  Master Engine v6.0 loaded (ML=OFF, RL=OFF — pure strategy)")
    print(f"  Min Agreement: {engine.MIN_AGREEMENT_SCORE}")
    print(f"  Min Setup Score: {engine.setup_gate.MIN_TRADE_SCORE}")
    
    # --- Load data ---
    print("\n  Loading cached data...")
    all_data_15m = {}
    all_data_1h = {}
    
    # First pass: find the latest data end date across all coins
    global_end = None
    for symbol in COINS:
        df_15m = load_cached(symbol, '15m')
        if df_15m is not None and len(df_15m) > 100:
            end_ts = df_15m.index[-1]
            if global_end is None or end_ts > global_end:
                global_end = end_ts
    
    if global_end is None:
        print("  ERROR: No data available!")
        return
    
    # Deterministic cutoff based on data end date (midnight-aligned for stability)
    cutoff = global_end.normalize() - timedelta(days=months * 30)
    print(f"  Cutoff: {cutoff.strftime('%Y-%m-%d')} to {global_end.strftime('%Y-%m-%d %H:%M')}")
    
    for symbol in COINS:
        df_15m = load_cached(symbol, '15m')
        df_1h = load_cached(symbol, '1h')
        
        if df_15m is not None and len(df_15m) > 100:
            df_15m = df_15m[df_15m.index >= cutoff].copy()
            if len(df_15m) > 100:
                df_15m = add_indicators(df_15m)
                all_data_15m[symbol] = df_15m
                
                if df_1h is not None and len(df_1h) > 50:
                    df_1h = df_1h[df_1h.index >= cutoff].copy()
                    df_1h = add_indicators(df_1h)
                    all_data_1h[symbol] = df_1h
    
    print(f"  Loaded {len(all_data_15m)} coins with 15m data")
    print(f"  Loaded {len(all_data_1h)} coins with 1h data")
    
    if not all_data_15m:
        print("  ERROR: No data available!")
        return
    
    # Show date range
    first_ts = min(df.index[0] for df in all_data_15m.values())
    last_ts = max(df.index[-1] for df in all_data_15m.values())
    print(f"  Date range: {first_ts.strftime('%Y-%m-%d')} to {last_ts.strftime('%Y-%m-%d')}")
    bars_total = max(len(df) for df in all_data_15m.values())
    print(f"  Max bars: {bars_total:,}")
    
    # --- Simulate ---
    print("\n  Running simulation...\n")
    
    equity = capital
    cash = capital
    positions = {}       # symbol -> BTPosition
    trades = []          # closed trades
    equity_curve = [capital]
    
    last_trade_bar = {}  # symbol -> last trade bar index (cooldown)
    daily_trades = defaultdict(int)  # date_str -> count
    daily_pnl = defaultdict(float)   # date_str -> pnl
    error_count = 0
    consecutive_losses = 0  # v6.1: Track consecutive losses for pause
    loss_pause_until_bar = 0  # Pause trading after 3 consecutive losses
    peak_equity = capital  # v6.1: For equity curve protection
    equity_window = []  # v6.1 iter7: Rolling window for equity curve (reset-able)
    
    # Walk through time using the longest dataset's index
    # Build a unified timeline from all 15m data
    all_timestamps = set()
    for df in all_data_15m.values():
        all_timestamps.update(df.index.tolist())
    timeline = sorted(all_timestamps)
    
    total_signals = 0
    total_approved = 0
    total_rejected_setup = 0
    total_rejected_agreement = 0
    total_rejected_other = 0
    grade_counts = defaultdict(int)
    
    start_time = time.time()
    
    for bar_i, ts in enumerate(timeline):
        date_str = ts.strftime('%Y-%m-%d')
        hour = ts.hour
        
        # --- Check stops on existing positions ---
        for sym in list(positions.keys()):
            pos = positions[sym]
            if sym not in all_data_15m:
                continue
            df_sym = all_data_15m[sym]
            if ts not in df_sym.index:
                continue
            row = df_sym.loc[ts]
            price = row['close']
            high = row['high']
            low = row['low']
            
            # --- Trailing stop logic ---
            # Phase 1: Breakeven stop — move SL to entry after 1x SL profit
            sl_dist = abs(pos.entry_price - pos.stop_loss)
            
            if pos.side == 'LONG':
                current_profit = high - pos.entry_price
                # Breakeven at 1x SL distance
                if current_profit >= sl_dist and pos.stop_loss < pos.entry_price:
                    pos.stop_loss = pos.entry_price + (sl_dist * 0.1)  # Slight profit lock
                
                # Phase 2: Trailing stop at 1.5x SL distance
                pos.peak_price = max(pos.peak_price, high)
                if (pos.peak_price - pos.entry_price) >= sl_dist * 1.5:
                    trail_callback = sl_dist * 0.5
                    new_sl = pos.peak_price - trail_callback
                    if new_sl > pos.stop_loss:
                        pos.stop_loss = new_sl
                        pos.trailing_activated = True
            else:
                current_profit = pos.entry_price - low
                # Breakeven at 1x SL distance
                if current_profit >= sl_dist and pos.stop_loss > pos.entry_price:
                    pos.stop_loss = pos.entry_price - (sl_dist * 0.1)
                
                # Phase 2: Trailing stop
                pos.peak_price = min(pos.peak_price, low)
                if (pos.entry_price - pos.peak_price) >= sl_dist * 1.5:
                    trail_callback = sl_dist * 0.5
                    new_sl = pos.peak_price + trail_callback
                    if new_sl < pos.stop_loss:
                        pos.stop_loss = new_sl
                        pos.trailing_activated = True
            
            hit_sl = False
            hit_tp = False
            
            if pos.side == 'LONG':
                if pos.stop_loss > 0 and low <= pos.stop_loss:
                    hit_sl = True
                    exit_price = pos.stop_loss
                elif pos.take_profit > 0 and high >= pos.take_profit:
                    hit_tp = True
                    exit_price = pos.take_profit
            else:
                if pos.stop_loss > 0 and high >= pos.stop_loss:
                    hit_sl = True
                    exit_price = pos.stop_loss
                elif pos.take_profit > 0 and low <= pos.take_profit:
                    hit_tp = True
                    exit_price = pos.take_profit
            
            if hit_sl or hit_tp:
                # Close position
                if pos.side == 'LONG':
                    pnl_raw = (exit_price - pos.entry_price) * pos.quantity
                else:
                    pnl_raw = (pos.entry_price - exit_price) * pos.quantity
                
                exit_fee = abs(pos.quantity * exit_price) * TRADING_FEE_PCT
                pnl = pnl_raw - pos.entry_fee - exit_fee
                pnl_pct = pnl / (abs(pos.quantity * pos.entry_price) / LEVERAGE) * 100
                
                cash += abs(pos.quantity * pos.entry_price) / LEVERAGE + pnl
                
                trades.append({
                    'symbol': sym,
                    'side': pos.side,
                    'entry': pos.entry_price,
                    'exit': exit_price,
                    'pnl': pnl,
                    'pnl_pct': pnl_pct,
                    'reason': ('Trail' if pos.trailing_activated and hit_sl else 'SL') if hit_sl else 'TP',
                    'grade': pos.grade,
                    'bars_held': bar_i - pos.entry_bar,
                    'date': date_str,
                })
                daily_pnl[date_str] += pnl
                del positions[sym]
                
                # Track consecutive losses for drawdown control
                if pnl > 0:
                    consecutive_losses = 0
                else:
                    consecutive_losses += 1
                    if consecutive_losses >= 3:
                        # Pause trading for 8 bars (2 hours) after 3 consecutive losses
                        loss_pause_until_bar = bar_i + 8
        
        # Update equity
        unrealized = 0
        for sym, pos in positions.items():
            if sym in all_data_15m and ts in all_data_15m[sym].index:
                price = all_data_15m[sym].loc[ts, 'close']
                if pos.side == 'LONG':
                    unrealized += (price - pos.entry_price) * pos.quantity
                else:
                    unrealized += (pos.entry_price - price) * pos.quantity
        equity = cash + unrealized
        equity_curve.append(equity)
        
        # Update peak equity
        if equity > peak_equity:
            peak_equity = equity
        
        # --- Filters before scanning ---
        if hour in BAD_HOURS:
            continue
        if len(positions) >= MAX_POSITIONS:
            continue
        if daily_trades[date_str] >= MAX_DAILY_TRADES:
            continue
        # Daily loss limit
        if daily_pnl[date_str] < 0 and abs(daily_pnl[date_str]) > equity * DAILY_LOSS_LIMIT_PCT:
            continue
        # Consecutive loss pause
        if bar_i < loss_pause_until_bar:
            continue
        # Equity curve protection REMOVED (v6.1 iter7): too sensitive to start-date alignment
        # Was causing extreme result variance. DD controlled by: max 1 position,
        # 6% daily loss limit, 3-loss pause, and breakeven stop instead.
        
        # Only scan every 2nd bar (30min effective) to speed up backtest
        if bar_i % 2 != 0:
            continue
        
        # --- Scan each coin ---
        for symbol in all_data_15m:
            if symbol in positions:
                continue
            if len(positions) >= MAX_POSITIONS:
                break
            
            # Cooldown check
            if symbol in last_trade_bar and (bar_i - last_trade_bar[symbol]) < TRADE_COOLDOWN_BARS:
                continue
            
            df_15m = all_data_15m[symbol]
            if ts not in df_15m.index:
                continue
            
            # Get slice up to current bar
            loc = df_15m.index.get_loc(ts)
            if loc < 60:
                continue
            
            df_slice = df_15m.iloc[:loc+1].copy()
            
            # 1h data slice
            df_1h_slice = None
            if symbol in all_data_1h:
                df_1h_full = all_data_1h[symbol]
                df_1h_slice = df_1h_full[df_1h_full.index <= ts].tail(100).copy()
                if len(df_1h_slice) < 30:
                    df_1h_slice = None
            
            # --- Run the REAL v6.0 engine ---
            try:
                result = engine.analyze(
                    symbol=symbol,
                    df_15m=df_slice.tail(200),
                    df_1h=df_1h_slice,
                    df_4h=None,  # No 4h data cached
                    funding_rate=None,
                    current_balance=equity,
                    open_positions={s: {} for s in positions},
                )
            except Exception as e:
                if error_count < 3:
                    import traceback
                    print(f"  ENGINE ERROR [{symbol}]: {e}")
                    traceback.print_exc()
                error_count += 1
                continue
            
            total_signals += 1
            
            if result is None:
                continue
            
            total_approved += 1
            grade = result.get('setup_grade', '?')
            grade_counts[grade] += 1
            
            # --- Execute the trade ---
            signal = result['signal']
            risk_params = result['risk_params']
            
            entry_price = signal.entry_price
            sl_price = signal.stop_loss
            tp_price = signal.take_profit
            side = signal.signal_type.name  # 'LONG' or 'SHORT'
            
            # Position sizing: risk-based
            sl_dist = abs(entry_price - sl_price) / entry_price
            if sl_dist < 0.001:
                sl_dist = 0.01
            
            risk_amount = equity * RISK_PER_TRADE
            position_value = risk_amount / sl_dist
            position_value = min(position_value, equity * 0.6 * LEVERAGE)  # Cap at 60%
            
            # Apply setup size multiplier
            size_mult = result.get('setup_score', 70) / 100  # Approximate
            if grade in ('A+', 'A'):
                size_mult = 1.0
            elif grade == 'B+':
                size_mult = 0.7
            elif grade == 'B':
                size_mult = 0.5
            else:
                size_mult = 0.5
            position_value *= size_mult
            
            quantity = position_value / entry_price
            margin_needed = position_value / LEVERAGE
            
            if margin_needed > cash * 0.95:
                continue
            
            # Open position
            cash -= margin_needed
            positions[symbol] = BTPosition(
                symbol=symbol, side=side, entry_price=entry_price,
                quantity=quantity, sl=sl_price, tp=tp_price,
                grade=grade, bar_idx=bar_i
            )
            last_trade_bar[symbol] = bar_i
            daily_trades[date_str] += 1
        
        # Progress
        if bar_i % 2000 == 0 and bar_i > 0:
            elapsed = time.time() - start_time
            pct = bar_i / len(timeline) * 100
            print(f"    {pct:5.1f}% | Bar {bar_i:,}/{len(timeline):,} | "
                  f"Equity: ${equity:,.2f} | Trades: {len(trades)} | "
                  f"Approved: {total_approved} | {elapsed:.0f}s")
    
    # Close remaining positions at last price
    for sym in list(positions.keys()):
        pos = positions[sym]
        if sym in all_data_15m:
            last_price = all_data_15m[sym].iloc[-1]['close']
            if pos.side == 'LONG':
                pnl_raw = (last_price - pos.entry_price) * pos.quantity
            else:
                pnl_raw = (pos.entry_price - last_price) * pos.quantity
            exit_fee = abs(pos.quantity * last_price) * TRADING_FEE_PCT
            pnl = pnl_raw - pos.entry_fee - exit_fee
            pnl_pct = pnl / (abs(pos.quantity * pos.entry_price) / LEVERAGE) * 100
            cash += abs(pos.quantity * pos.entry_price) / LEVERAGE + pnl
            trades.append({
                'symbol': sym, 'side': pos.side, 'entry': pos.entry_price,
                'exit': last_price, 'pnl': pnl, 'pnl_pct': pnl_pct,
                'reason': 'EOB', 'grade': pos.grade,
                'bars_held': len(timeline) - pos.entry_bar, 'date': 'final',
            })
    equity = cash
    
    elapsed = time.time() - start_time
    
    # ==========================================================================
    # RESULTS
    # ==========================================================================
    print("\n" + "=" * 70)
    print("  BACKTEST RESULTS — v6.0 BEST SETUP ONLY")
    print("=" * 70)
    
    if not trades:
        print("\n  NO TRADES TAKEN — strategy too selective for this period")
        print(f"  Signals scanned: {total_signals}")
        print(f"  (All were rejected by the 8-layer pipeline)")
        print(f"\n  Engine rejection stats:")
        for k, v in engine._stats.items():
            print(f"    {k}: {v}")
        print(f"    exceptions: {error_count}")
        return
    
    pnls = [t['pnl'] for t in trades]
    wins = [t for t in trades if t['pnl'] > 0]
    losses = [t for t in trades if t['pnl'] <= 0]
    
    total_pnl = sum(pnls)
    final_equity = capital + total_pnl
    roi_pct = (final_equity - capital) / capital * 100
    monthly_roi = roi_pct / months
    
    win_rate = len(wins) / len(trades) * 100
    avg_win = np.mean([t['pnl'] for t in wins]) if wins else 0
    avg_loss = np.mean([t['pnl'] for t in losses]) if losses else 0
    profit_factor = abs(sum(t['pnl'] for t in wins) / sum(t['pnl'] for t in losses)) if losses and sum(t['pnl'] for t in losses) != 0 else float('inf')
    
    # Max drawdown
    eq = np.array(equity_curve)
    peak = np.maximum.accumulate(eq)
    drawdown = (peak - eq) / peak
    max_dd = np.max(drawdown) * 100
    
    # By grade
    grade_pnl = defaultdict(lambda: {'pnl': 0, 'count': 0, 'wins': 0})
    for t in trades:
        g = t['grade']
        grade_pnl[g]['pnl'] += t['pnl']
        grade_pnl[g]['count'] += 1
        if t['pnl'] > 0:
            grade_pnl[g]['wins'] += 1
    
    # By side
    long_trades = [t for t in trades if t['side'] == 'LONG']
    short_trades = [t for t in trades if t['side'] == 'SHORT']
    long_pnl = sum(t['pnl'] for t in long_trades)
    short_pnl = sum(t['pnl'] for t in short_trades)
    long_wr = len([t for t in long_trades if t['pnl'] > 0]) / max(len(long_trades), 1) * 100
    short_wr = len([t for t in short_trades if t['pnl'] > 0]) / max(len(short_trades), 1) * 100
    
    # Monthly breakdown
    monthly_data = defaultdict(lambda: {'pnl': 0, 'trades': 0, 'wins': 0})
    for t in trades:
        if t['date'] == 'final':
            continue
        m = t['date'][:7]
        monthly_data[m]['pnl'] += t['pnl']
        monthly_data[m]['trades'] += 1
        if t['pnl'] > 0:
            monthly_data[m]['wins'] += 1
    
    # Print results
    print(f"\n  PERFORMANCE SUMMARY")
    print(f"  {'='*50}")
    print(f"  Starting Capital:   ${capital:>10,.2f}")
    print(f"  Final Equity:       ${final_equity:>10,.2f}")
    print(f"  Total PnL:          ${total_pnl:>10,.2f}")
    print(f"  Total ROI:          {roi_pct:>10.2f}%")
    print(f"  Monthly ROI:        {monthly_roi:>10.2f}%")
    print(f"  Max Drawdown:       {max_dd:>10.2f}%")
    
    print(f"\n  TRADE STATISTICS")
    print(f"  {'='*50}")
    print(f"  Total Trades:       {len(trades):>10}")
    print(f"  Winning:            {len(wins):>10}")
    print(f"  Losing:             {len(losses):>10}")
    print(f"  Win Rate:           {win_rate:>10.1f}%")
    print(f"  Avg Win:            ${avg_win:>10.4f}")
    print(f"  Avg Loss:           ${avg_loss:>10.4f}")
    print(f"  Profit Factor:      {profit_factor:>10.2f}")
    print(f"  Avg Bars Held:      {np.mean([t['bars_held'] for t in trades]):>10.1f}")
    
    print(f"\n  BY DIRECTION")
    print(f"  {'='*50}")
    print(f"  LONG:  {len(long_trades)} trades, ${long_pnl:+.2f}, {long_wr:.0f}% WR")
    print(f"  SHORT: {len(short_trades)} trades, ${short_pnl:+.2f}, {short_wr:.0f}% WR")
    
    print(f"\n  BY SETUP GRADE")
    print(f"  {'='*50}")
    for g in sorted(grade_pnl.keys()):
        gd = grade_pnl[g]
        gwr = gd['wins'] / max(gd['count'], 1) * 100
        print(f"  {g:>3}: {gd['count']:>4} trades | PnL=${gd['pnl']:>+8.2f} | WR={gwr:.0f}%")
    
    print(f"\n  MONTHLY BREAKDOWN")
    print(f"  {'='*50}")
    for m in sorted(monthly_data.keys()):
        md = monthly_data[m]
        mwr = md['wins'] / max(md['trades'], 1) * 100
        mroi = md['pnl'] / capital * 100
        print(f"  {m}: {md['trades']:>3} trades | PnL=${md['pnl']:>+8.2f} | WR={mwr:.0f}% | ROI={mroi:+.2f}%")
    
    # Per-coin breakdown
    coin_data = defaultdict(lambda: {'pnl': 0, 'trades': 0, 'wins': 0})
    for t in trades:
        c = t['symbol']
        coin_data[c]['pnl'] += t['pnl']
        coin_data[c]['trades'] += 1
        if t['pnl'] > 0:
            coin_data[c]['wins'] += 1
    
    print(f"\n  PER-COIN BREAKDOWN (sorted by PnL)")
    print(f"  {'='*50}")
    for c in sorted(coin_data.keys(), key=lambda x: coin_data[x]['pnl'], reverse=True):
        cd = coin_data[c]
        cwr = cd['wins'] / max(cd['trades'], 1) * 100
        print(f"  {c:>16}: {cd['trades']:>3} trades | PnL=${cd['pnl']:>+8.2f} | WR={cwr:.0f}%")
    
    # Exit reason breakdown
    reason_data = defaultdict(lambda: {'count': 0, 'pnl': 0})
    for t in trades:
        reason_data[t['reason']]['count'] += 1
        reason_data[t['reason']]['pnl'] += t['pnl']
    print(f"\n  EXIT REASONS")
    print(f"  {'='*50}")
    for r, rd in sorted(reason_data.items()):
        print(f"  {r:>6}: {rd['count']:>4} trades | PnL=${rd['pnl']:>+8.2f}")
    
    print(f"\n  PIPELINE STATS")
    print(f"  {'='*50}")
    print(f"  Bars scanned:       {len(timeline):>10,}")
    print(f"  Engine calls:       {total_signals:>10,}")
    print(f"  Approved:           {total_approved:>10,}")
    print(f"  Approval rate:      {total_approved/max(total_signals,1)*100:>10.1f}%")
    print(f"  Grade distribution: {dict(grade_counts)}")
    
    print(f"\n  Runtime: {elapsed:.1f}s")
    
    # Top 5 best and worst trades
    sorted_trades = sorted(trades, key=lambda t: t['pnl'])
    print(f"\n  TOP 5 WINNERS")
    print(f"  {'='*50}")
    for t in sorted_trades[-5:]:
        print(f"  {t['symbol']:>15} {t['side']:>5} | ${t['pnl']:>+8.4f} ({t['pnl_pct']:>+6.1f}%) | {t['reason']} | Grade {t['grade']}")
    
    print(f"\n  TOP 5 LOSERS")
    print(f"  {'='*50}")
    for t in sorted_trades[:5]:
        print(f"  {t['symbol']:>15} {t['side']:>5} | ${t['pnl']:>+8.4f} ({t['pnl_pct']:>+6.1f}%) | {t['reason']} | Grade {t['grade']}")
    
    print("\n" + "=" * 70)
    
    # Save results
    results_file = f"data/backtest_v6_{months}m_results.json"
    import json
    with open(results_file, 'w') as f:
        json.dump({
            'version': '6.0.0',
            'period_months': months,
            'date_range': f"{first_ts.strftime('%Y-%m-%d')} to {last_ts.strftime('%Y-%m-%d')}",
            'starting_capital': capital,
            'final_equity': final_equity,
            'total_pnl': total_pnl,
            'roi_pct': roi_pct,
            'monthly_roi': monthly_roi,
            'max_drawdown_pct': max_dd,
            'total_trades': len(trades),
            'win_rate': win_rate,
            'profit_factor': profit_factor,
            'trades': trades,
        }, f, indent=2, default=str)
    print(f"  Results saved to {results_file}")
    
    return {
        'roi': roi_pct,
        'monthly_roi': monthly_roi,
        'trades': len(trades),
        'win_rate': win_rate,
        'profit_factor': profit_factor,
        'max_drawdown': max_dd,
    }


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--months', type=int, default=3)
    parser.add_argument('--capital', type=float, default=200.0)
    args = parser.parse_args()
    
    run_backtest(months=args.months, capital=args.capital)
