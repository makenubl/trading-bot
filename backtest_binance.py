#!/usr/bin/env python3
"""
BINANCE HISTORICAL BACKTEST
===========================
Downloads REAL historical klines from Binance and runs comprehensive backtest.

Features:
- Downloads actual Binance Futures historical data
- Tests multiple configurations
- Includes all fixes: bear market protection, correlation limits, etc.
- Simulates realistic slippage and fees
- Generates detailed performance report

Usage:
    python backtest_binance.py --days 180 --coins 15
"""

import os
import sys
import json
import time
import argparse
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from collections import defaultdict
import pandas as pd
import numpy as np

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from binance.client import Client
from dotenv import load_dotenv

load_dotenv()

# =============================================================================
# CONFIGURATION
# =============================================================================

@dataclass
class BacktestConfig:
    name: str
    stop_loss_pct: float
    take_profit_pct: float
    min_signal_strength: float
    rsi_oversold: int
    rsi_overbought: int
    leverage: int = 3
    risk_per_trade: float = 0.5
    max_positions: int = 3
    cooldown_minutes: int = 120
    max_daily_trades: int = 25
    bear_market_protection: bool = True

CONFIGS = {
    'CURRENT_FIXED': BacktestConfig(
        name='Current + All Fixes',
        stop_loss_pct=1.5,
        take_profit_pct=3.0,
        min_signal_strength=0.40,
        rsi_oversold=45,
        rsi_overbought=55,
        leverage=3,
        risk_per_trade=0.5,
        cooldown_minutes=120,
        max_daily_trades=25,
        bear_market_protection=True,
    ),
    'WIDER_SL': BacktestConfig(
        name='Wider SL (2.0/4.0)',
        stop_loss_pct=2.0,
        take_profit_pct=4.0,
        min_signal_strength=0.40,
        rsi_oversold=45,
        rsi_overbought=55,
        leverage=3,
        risk_per_trade=0.5,
        cooldown_minutes=120,
        max_daily_trades=25,
        bear_market_protection=True,
    ),
    'CONSERVATIVE': BacktestConfig(
        name='Conservative (0.50 threshold)',
        stop_loss_pct=1.5,
        take_profit_pct=3.0,
        min_signal_strength=0.50,
        rsi_oversold=40,
        rsi_overbought=60,
        leverage=3,
        risk_per_trade=0.5,
        cooldown_minutes=180,
        max_daily_trades=20,
        bear_market_protection=True,
    ),
    'ULTRA_SAFE': BacktestConfig(
        name='Ultra Safe (2x leverage)',
        stop_loss_pct=2.0,
        take_profit_pct=4.0,
        min_signal_strength=0.55,
        rsi_oversold=35,
        rsi_overbought=65,
        leverage=2,
        risk_per_trade=0.3,
        cooldown_minutes=240,
        max_daily_trades=15,
        bear_market_protection=True,
    ),
    'NO_BEAR_PROTECTION': BacktestConfig(
        name='No Bear Protection (control)',
        stop_loss_pct=1.5,
        take_profit_pct=3.0,
        min_signal_strength=0.40,
        rsi_oversold=45,
        rsi_overbought=55,
        leverage=3,
        risk_per_trade=0.5,
        cooldown_minutes=120,
        max_daily_trades=25,
        bear_market_protection=False,
    ),
}

# Coins to test (excluding blacklisted)
BACKTEST_COINS = [
    'SUIUSDT', 'APTUSDT', 'SEIUSDT', 'ARBUSDT', 'OPUSDT',
    'WIFUSDT', '1000PEPEUSDT', '1000BONKUSDT', 'FETUSDT',
    'SOLUSDT', 'NEARUSDT', 'XRPUSDT', 'BNBUSDT', 'DOGEUSDT',
    'LTCUSDT',
]

# Correlated groups - only 1 position allowed per group
CORRELATED_GROUPS = [
    ['BTCUSDT', 'ETHUSDT'],
    ['SOLUSDT', 'AVAXUSDT', 'NEARUSDT', 'APTUSDT'],
    ['DOGEUSDT', '1000PEPEUSDT', 'WIFUSDT', '1000BONKUSDT'],
]

# Slippage and fees
SLIPPAGE_PCT = 0.05  # 0.05% slippage per trade
TAKER_FEE_PCT = 0.04  # 0.04% taker fee

# =============================================================================
# DATA FETCHING
# =============================================================================

def download_klines(client: Client, symbol: str, interval: str, 
                   start_date: datetime, end_date: datetime) -> pd.DataFrame:
    """Download historical klines from Binance"""
    print(f"  Downloading {symbol} {interval} data...")
    
    all_klines = []
    start_ts = int(start_date.timestamp() * 1000)
    end_ts = int(end_date.timestamp() * 1000)
    
    while start_ts < end_ts:
        try:
            klines = client.futures_klines(
                symbol=symbol,
                interval=interval,
                startTime=start_ts,
                endTime=end_ts,
                limit=1500
            )
            
            if not klines:
                break
            
            all_klines.extend(klines)
            start_ts = klines[-1][0] + 1  # Next ms after last candle
            
            time.sleep(0.1)  # Rate limiting
            
        except Exception as e:
            print(f"    Error fetching {symbol}: {e}")
            break
    
    if not all_klines:
        return pd.DataFrame()
    
    df = pd.DataFrame(all_klines, columns=[
        'open_time', 'open', 'high', 'low', 'close', 'volume',
        'close_time', 'quote_volume', 'trades', 'taker_buy_base',
        'taker_buy_quote', 'ignore'
    ])
    
    df['open_time'] = pd.to_datetime(df['open_time'], unit='ms')
    df['close_time'] = pd.to_datetime(df['close_time'], unit='ms')
    
    for col in ['open', 'high', 'low', 'close', 'volume', 'quote_volume']:
        df[col] = df[col].astype(float)
    
    df.set_index('open_time', inplace=True)
    df = df[~df.index.duplicated(keep='first')]
    
    print(f"    Downloaded {len(df)} candles")
    return df


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Add all technical indicators"""
    df = df.copy()
    
    # EMAs
    df['ema_fast'] = df['close'].ewm(span=9, adjust=False).mean()
    df['ema_medium'] = df['close'].ewm(span=21, adjust=False).mean()
    df['ema_slow'] = df['close'].ewm(span=50, adjust=False).mean()
    
    # RSI
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / loss
    df['rsi'] = 100 - (100 / (1 + rs))
    
    # MACD
    exp1 = df['close'].ewm(span=12, adjust=False).mean()
    exp2 = df['close'].ewm(span=26, adjust=False).mean()
    df['macd'] = exp1 - exp2
    df['macd_signal'] = df['macd'].ewm(span=9, adjust=False).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    
    # Bollinger Bands
    df['bb_middle'] = df['close'].rolling(20).mean()
    bb_std = df['close'].rolling(20).std()
    df['bb_upper'] = df['bb_middle'] + 2 * bb_std
    df['bb_lower'] = df['bb_middle'] - 2 * bb_std
    df['bb_position'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
    df['bb_width'] = (df['bb_upper'] - df['bb_lower']) / df['bb_middle']
    
    # ATR
    high_low = df['high'] - df['low']
    high_close = abs(df['high'] - df['close'].shift())
    low_close = abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    
    # ADX
    plus_dm = df['high'].diff()
    minus_dm = -df['low'].diff()
    plus_dm[plus_dm < 0] = 0
    minus_dm[minus_dm < 0] = 0
    plus_dm[(plus_dm < minus_dm)] = 0
    minus_dm[(minus_dm < plus_dm)] = 0
    
    smooth_tr = tr.rolling(14).sum()
    plus_di = 100 * (plus_dm.rolling(14).sum() / smooth_tr)
    minus_di = 100 * (minus_dm.rolling(14).sum() / smooth_tr)
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di)
    df['adx'] = dx.rolling(14).mean()
    
    # Stochastic
    low_14 = df['low'].rolling(14).min()
    high_14 = df['high'].rolling(14).max()
    df['stoch_k'] = 100 * (df['close'] - low_14) / (high_14 - low_14)
    df['stoch_d'] = df['stoch_k'].rolling(3).mean()
    
    # Volume
    df['volume_ma'] = df['volume'].rolling(20).mean()
    df['volume_ratio'] = df['volume'] / df['volume_ma']
    
    # OBV
    obv = (np.sign(df['close'].diff()) * df['volume']).fillna(0).cumsum()
    df['obv'] = obv
    df['obv_ema'] = obv.ewm(span=20).mean()
    
    # Trend
    df['trend'] = np.where(
        (df['ema_fast'] > df['ema_medium']) & (df['ema_medium'] > df['ema_slow']),
        1,
        np.where(
            (df['ema_fast'] < df['ema_medium']) & (df['ema_medium'] < df['ema_slow']),
            -1,
            0
        )
    )
    
    return df


# =============================================================================
# SIGNAL GENERATION (Matches strategy.py logic)
# =============================================================================

def generate_signal(df: pd.DataFrame, config: BacktestConfig) -> Tuple[Optional[str], float, List[str]]:
    """Generate trading signal based on multi-factor strategy"""
    if len(df) < 50:
        return None, 0, []
    
    latest = df.iloc[-1]
    prev = df.iloc[-2]
    
    long_score = 0.0
    short_score = 0.0
    reasons_long = []
    reasons_short = []
    
    # 1. Momentum (1h price change)
    if len(df) >= 4:
        price_1h_ago = df.iloc[-4]['close']
        price_change_1h = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        
        if abs(price_change_1h) > 3.0:
            if price_change_1h > 0:
                long_score += 0.35
                reasons_long.append(f"Strong +{price_change_1h:.1f}%/1h")
            else:
                short_score += 0.35
                reasons_short.append(f"Strong {price_change_1h:.1f}%/1h")
        elif abs(price_change_1h) > 1.5:
            if price_change_1h > 0:
                long_score += 0.20
            else:
                short_score += 0.20
    
    # 2. Trend
    trend = latest['trend']
    if trend == 1:
        long_score += 0.25
        reasons_long.append("EMA bullish")
    elif trend == -1:
        short_score += 0.25
        reasons_short.append("EMA bearish")
    
    # 3. RSI
    rsi = latest['rsi']
    if rsi < config.rsi_oversold:
        long_score += 0.15
        reasons_long.append(f"RSI {rsi:.0f}")
    elif rsi > config.rsi_overbought:
        short_score += 0.15
        reasons_short.append(f"RSI {rsi:.0f}")
    
    # 4. MACD
    macd_hist = latest['macd_hist']
    prev_macd_hist = prev['macd_hist']
    if macd_hist > 0 and macd_hist > prev_macd_hist:
        long_score += 0.10
        reasons_long.append("MACD up")
    elif macd_hist < 0 and macd_hist < prev_macd_hist:
        short_score += 0.10
        reasons_short.append("MACD down")
    
    # MACD crossover
    if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']:
        long_score += 0.10
        reasons_long.append("MACD cross")
    elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']:
        short_score += 0.10
        reasons_short.append("MACD cross")
    
    # 5. Bollinger Bands
    bb_position = latest['bb_position']
    if bb_position < 0.1:
        long_score += 0.15
        reasons_long.append("Lower BB")
    elif bb_position > 0.9:
        short_score += 0.15
        reasons_short.append("Upper BB")
    
    # 6. Volume
    volume_ratio = latest['volume_ratio']
    if volume_ratio >= 0.5:
        if long_score > short_score:
            long_score += 0.10
        elif short_score > long_score:
            short_score += 0.10
    
    # 7. OBV
    if latest['obv'] > latest['obv_ema']:
        long_score += 0.03
    else:
        short_score += 0.03
    
    # 8. Stochastic
    stoch_k = latest['stoch_k']
    stoch_d = latest['stoch_d']
    if stoch_k < 20 and stoch_k > stoch_d:
        long_score += 0.10
        reasons_long.append("Stoch oversold")
    elif stoch_k > 80 and stoch_k < stoch_d:
        short_score += 0.10
        reasons_short.append("Stoch overbought")
    
    # 9. ADX regime filter
    adx = latest['adx']
    bb_width = latest['bb_width']
    avg_bb_width = df['bb_width'].rolling(20).mean().iloc[-1] if len(df) > 20 else bb_width
    
    # Detect bear market
    is_bear_market = False
    if latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow']:
        if latest['close'] < latest['ema_slow']:
            is_bear_market = True
    
    if adx < 20 and bb_width < avg_bb_width * 0.8:
        long_score *= 0.5
        short_score *= 0.5
    elif adx < 20:
        long_score *= 0.7
        short_score *= 0.7
    elif adx > 40:
        long_score *= 1.15
        short_score *= 1.15
    
    # BEAR MARKET PROTECTION
    if is_bear_market and config.bear_market_protection:
        long_score *= 0.3
        short_score *= 1.1
    
    # Cap scores
    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)
    
    # Determine signal
    if long_score > short_score and long_score >= config.min_signal_strength:
        return 'LONG', long_score, reasons_long
    elif short_score > long_score and short_score >= config.min_signal_strength:
        return 'SHORT', short_score, reasons_short
    
    return None, max(long_score, short_score), []


# =============================================================================
# BACKTEST ENGINE
# =============================================================================

@dataclass
class Trade:
    symbol: str
    side: str
    entry_price: float
    entry_time: datetime
    stop_loss: float
    take_profit: float
    quantity: float
    exit_price: Optional[float] = None
    exit_time: Optional[datetime] = None
    pnl: float = 0.0
    pnl_pct: float = 0.0
    exit_reason: str = ""


@dataclass
class BacktestResult:
    config_name: str
    trades: List[Trade]
    total_pnl_pct: float = 0.0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    max_drawdown: float = 0.0
    max_consecutive_losses: int = 0
    sharpe_ratio: float = 0.0
    avg_trade_duration: float = 0.0


def run_backtest(data: Dict[str, pd.DataFrame], config: BacktestConfig, 
                starting_capital: float = 200) -> BacktestResult:
    """Run backtest on historical data"""
    capital = starting_capital
    peak_capital = starting_capital
    max_dd = 0.0
    
    trades: List[Trade] = []
    open_positions: Dict[str, Trade] = {}
    last_trade_time: Dict[str, datetime] = {}
    daily_trades: Dict[str, int] = defaultdict(int)
    
    # Combine all data into timeline
    all_times = set()
    for df in data.values():
        all_times.update(df.index.tolist())
    all_times = sorted(all_times)
    
    print(f"\n  Running {config.name}...")
    print(f"    Timeline: {len(all_times)} candles")
    
    for current_time in all_times:
        date_str = current_time.strftime('%Y-%m-%d')
        
        # Check and close open positions
        for symbol in list(open_positions.keys()):
            if symbol not in data or current_time not in data[symbol].index:
                continue
            
            row = data[symbol].loc[current_time]
            trade = open_positions[symbol]
            
            # Check SL/TP
            exit_price = None
            exit_reason = ""
            
            if trade.side == 'LONG':
                if row['low'] <= trade.stop_loss:
                    exit_price = trade.stop_loss * (1 - SLIPPAGE_PCT / 100)
                    exit_reason = "SL"
                elif row['high'] >= trade.take_profit:
                    exit_price = trade.take_profit * (1 - SLIPPAGE_PCT / 100)
                    exit_reason = "TP"
            else:  # SHORT
                if row['high'] >= trade.stop_loss:
                    exit_price = trade.stop_loss * (1 + SLIPPAGE_PCT / 100)
                    exit_reason = "SL"
                elif row['low'] <= trade.take_profit:
                    exit_price = trade.take_profit * (1 + SLIPPAGE_PCT / 100)
                    exit_reason = "TP"
            
            if exit_price:
                # Calculate PnL
                if trade.side == 'LONG':
                    pnl = (exit_price - trade.entry_price) * trade.quantity
                else:
                    pnl = (trade.entry_price - exit_price) * trade.quantity
                
                # Subtract fees
                fees = (trade.entry_price + exit_price) * trade.quantity * (TAKER_FEE_PCT / 100)
                pnl -= fees
                
                trade.exit_price = exit_price
                trade.exit_time = current_time
                trade.pnl = pnl
                trade.pnl_pct = (pnl / (capital + pnl)) * 100
                trade.exit_reason = exit_reason
                
                capital += pnl
                trades.append(trade)
                del open_positions[symbol]
        
        # Update drawdown
        if capital > peak_capital:
            peak_capital = capital
        dd = (peak_capital - capital) / peak_capital * 100
        max_dd = max(max_dd, dd)
        
        # Check for new signals (only if we can trade)
        if len(open_positions) >= config.max_positions:
            continue
        if daily_trades[date_str] >= config.max_daily_trades:
            continue
        
        for symbol, df in data.items():
            if current_time not in df.index:
                continue
            if symbol in open_positions:
                continue
            
            # Check cooldown
            if symbol in last_trade_time:
                minutes_since = (current_time - last_trade_time[symbol]).total_seconds() / 60
                if minutes_since < config.cooldown_minutes:
                    continue
            
            # Check correlation
            can_trade_symbol = True
            for group in CORRELATED_GROUPS:
                if symbol in group:
                    for existing in open_positions.keys():
                        if existing in group:
                            can_trade_symbol = False
                            break
            if not can_trade_symbol:
                continue
            
            # Get data up to current time
            df_slice = df.loc[:current_time].tail(100)
            if len(df_slice) < 50:
                continue
            
            # Generate signal
            signal, strength, reasons = generate_signal(df_slice, config)
            
            if signal:
                entry_price = df.loc[current_time, 'close']
                entry_price *= (1 + SLIPPAGE_PCT / 100) if signal == 'LONG' else (1 - SLIPPAGE_PCT / 100)
                
                # Calculate position size
                risk_amount = capital * (config.risk_per_trade / 100)
                sl_distance = entry_price * (config.stop_loss_pct / 100)
                quantity = risk_amount / sl_distance * config.leverage
                
                if signal == 'LONG':
                    stop_loss = entry_price * (1 - config.stop_loss_pct / 100)
                    take_profit = entry_price * (1 + config.take_profit_pct / 100)
                else:
                    stop_loss = entry_price * (1 + config.stop_loss_pct / 100)
                    take_profit = entry_price * (1 - config.take_profit_pct / 100)
                
                trade = Trade(
                    symbol=symbol,
                    side=signal,
                    entry_price=entry_price,
                    entry_time=current_time,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    quantity=quantity,
                )
                
                open_positions[symbol] = trade
                last_trade_time[symbol] = current_time
                daily_trades[date_str] += 1
    
    # Close remaining positions at last price
    for symbol, trade in open_positions.items():
        if symbol in data and len(data[symbol]) > 0:
            exit_price = data[symbol].iloc[-1]['close']
            if trade.side == 'LONG':
                pnl = (exit_price - trade.entry_price) * trade.quantity
            else:
                pnl = (trade.entry_price - exit_price) * trade.quantity
            
            fees = (trade.entry_price + exit_price) * trade.quantity * (TAKER_FEE_PCT / 100)
            pnl -= fees
            
            trade.exit_price = exit_price
            trade.exit_time = data[symbol].index[-1]
            trade.pnl = pnl
            trade.exit_reason = "CLOSE"
            capital += pnl
            trades.append(trade)
    
    # Calculate metrics
    if not trades:
        return BacktestResult(config_name=config.name, trades=[])
    
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    
    win_rate = len(wins) / len(trades) * 100 if trades else 0
    
    gross_profit = sum(t.pnl for t in wins)
    gross_loss = abs(sum(t.pnl for t in losses))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    # Max consecutive losses
    max_consec = 0
    current_consec = 0
    for t in trades:
        if t.pnl <= 0:
            current_consec += 1
            max_consec = max(max_consec, current_consec)
        else:
            current_consec = 0
    
    # Sharpe ratio (simplified)
    returns = [t.pnl / starting_capital for t in trades]
    if len(returns) > 1:
        sharpe = np.mean(returns) / np.std(returns) * np.sqrt(252) if np.std(returns) > 0 else 0
    else:
        sharpe = 0
    
    # Average duration
    durations = []
    for t in trades:
        if t.exit_time and t.entry_time:
            duration = (t.exit_time - t.entry_time).total_seconds() / 3600
            durations.append(duration)
    avg_duration = np.mean(durations) if durations else 0
    
    total_pnl_pct = (capital - starting_capital) / starting_capital * 100
    
    return BacktestResult(
        config_name=config.name,
        trades=trades,
        total_pnl_pct=total_pnl_pct,
        win_rate=win_rate,
        profit_factor=profit_factor,
        max_drawdown=max_dd,
        max_consecutive_losses=max_consec,
        sharpe_ratio=sharpe,
        avg_trade_duration=avg_duration,
    )


# =============================================================================
# MAIN
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description='Binance Historical Backtest')
    parser.add_argument('--days', type=int, default=180, help='Days of history to test')
    parser.add_argument('--coins', type=int, default=15, help='Number of coins to test')
    parser.add_argument('--capital', type=float, default=200, help='Starting capital')
    args = parser.parse_args()
    
    print("=" * 80)
    print("BINANCE HISTORICAL BACKTEST")
    print("=" * 80)
    
    # Initialize Binance client
    api_key = os.getenv('BINANCE_API_KEY', '')
    api_secret = os.getenv('BINANCE_API_SECRET', '')
    
    if not api_key or not api_secret:
        print("ERROR: BINANCE_API_KEY and BINANCE_API_SECRET required in .env")
        sys.exit(1)
    
    client = Client(api_key, api_secret)
    
    # Date range
    end_date = datetime.now()
    start_date = end_date - timedelta(days=args.days)
    
    print(f"\nPeriod: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}")
    print(f"Coins: {args.coins}")
    print(f"Capital: ${args.capital}")
    
    # Download data
    print("\n" + "=" * 40)
    print("DOWNLOADING DATA")
    print("=" * 40)
    
    data = {}
    coins = BACKTEST_COINS[:args.coins]
    
    for symbol in coins:
        try:
            df = download_klines(client, symbol, '15m', start_date, end_date)
            if len(df) > 100:
                df = add_indicators(df)
                data[symbol] = df
        except Exception as e:
            print(f"  Failed to download {symbol}: {e}")
    
    print(f"\nLoaded {len(data)} coins successfully")
    
    if not data:
        print("ERROR: No data downloaded")
        sys.exit(1)
    
    # Run backtests
    print("\n" + "=" * 40)
    print("RUNNING BACKTESTS")
    print("=" * 40)
    
    results: List[BacktestResult] = []
    
    for config_key, config in CONFIGS.items():
        result = run_backtest(data, config, args.capital)
        results.append(result)
    
    # Print results
    print("\n" + "=" * 100)
    print("BACKTEST RESULTS")
    print("=" * 100)
    print(f"{'Config':<35} {'Trades':>8} {'WR%':>8} {'PnL%':>12} {'MaxDD%':>10} {'PF':>8} {'Sharpe':>8}")
    print("-" * 100)
    
    for r in sorted(results, key=lambda x: x.total_pnl_pct, reverse=True):
        print(f"{r.config_name:<35} {len(r.trades):>8} {r.win_rate:>7.1f}% "
              f"{r.total_pnl_pct:>+11.1f}% {r.max_drawdown:>9.1f}% "
              f"{r.profit_factor:>7.2f} {r.sharpe_ratio:>7.2f}")
    
    # Best result
    best = max(results, key=lambda x: x.total_pnl_pct)
    
    print("\n" + "=" * 100)
    print("BEST CONFIG")
    print("=" * 100)
    print(f"  Config: {best.config_name}")
    print(f"  Trades: {len(best.trades)}")
    print(f"  Win Rate: {best.win_rate:.1f}%")
    print(f"  Total PnL: {best.total_pnl_pct:+.1f}%")
    print(f"  Max Drawdown: {best.max_drawdown:.1f}%")
    print(f"  Profit Factor: {best.profit_factor:.2f}")
    print(f"  Sharpe Ratio: {best.sharpe_ratio:.2f}")
    print(f"  Max Consecutive Losses: {best.max_consecutive_losses}")
    print(f"  Avg Trade Duration: {best.avg_trade_duration:.1f} hours")
    
    # Win/Loss analysis
    wins = [t for t in best.trades if t.pnl > 0]
    losses = [t for t in best.trades if t.pnl <= 0]
    sl_hits = [t for t in best.trades if t.exit_reason == 'SL']
    tp_hits = [t for t in best.trades if t.exit_reason == 'TP']
    
    print(f"\n  SL Hits: {len(sl_hits)} ({len(sl_hits)/len(best.trades)*100:.1f}%)")
    print(f"  TP Hits: {len(tp_hits)} ({len(tp_hits)/len(best.trades)*100:.1f}%)")
    
    # Per-coin breakdown
    print("\n" + "=" * 80)
    print("PER-COIN PERFORMANCE (Best Config)")
    print("=" * 80)
    
    coin_stats = defaultdict(lambda: {'trades': 0, 'pnl': 0, 'wins': 0})
    for t in best.trades:
        coin_stats[t.symbol]['trades'] += 1
        coin_stats[t.symbol]['pnl'] += t.pnl
        if t.pnl > 0:
            coin_stats[t.symbol]['wins'] += 1
    
    print(f"{'Coin':<15} {'Trades':>8} {'WR%':>8} {'PnL':>12}")
    print("-" * 45)
    for coin, stats in sorted(coin_stats.items(), key=lambda x: x[1]['pnl'], reverse=True):
        wr = stats['wins'] / stats['trades'] * 100 if stats['trades'] > 0 else 0
        print(f"{coin:<15} {stats['trades']:>8} {wr:>7.1f}% ${stats['pnl']:>10.2f}")
    
    print("\n" + "=" * 80)
    print("BACKTEST COMPLETE")
    print("=" * 80)


if __name__ == '__main__':
    main()
