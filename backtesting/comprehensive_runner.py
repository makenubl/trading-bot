"""
Comprehensive Backtest Runner — Compliance Evaluation.

Backtests each strategy component individually and as an ensemble,
producing full performance metrics (Net PnL, Sharpe, Max DD, Win Rate,
Trade Frequency, Profit Factor, Calmar) with 0.04% maker/taker fees,
2 bps slippage, and 3× leverage.

Generates a comparison matrix and identifies the best strategy per regime.
"""
import os
import sys
import json
import time
import copy
import numpy as np
import pandas as pd
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from backtesting.engine import BacktestEngine
from backtesting.metrics import PerformanceMetrics, TradeResult
from backtesting.data_loader import HistoricalDataLoader


# ─────────────────────── Strategy Adapters ────────────────────────────────────

@dataclass
class BacktestSignal:
    """Simplified signal for the backtest engine."""
    symbol: str
    type: object  # Has .value attribute
    confidence: float
    stop_loss: float = 0
    take_profit: float = 0


class _SignalType:
    def __init__(self, val):
        self.value = val


class StrategyAdapter:
    """Wraps any strategy component into a backtest-compatible interface."""

    min_data_points = 60

    def __init__(self, name: str, strategy_fn):
        self.name = name
        self._fn = strategy_fn

    def generate_signal(self, df: pd.DataFrame, symbol: str):
        try:
            return self._fn(df, symbol)
        except Exception:
            return None


def _add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Add technical indicators the strategies expect."""
    if 'rsi' in df.columns:
        return df  # Already processed

    import ta
    close = df['close']
    high = df['high']
    low = df['low']
    volume = df['volume']

    # RSI
    rsi_ind = ta.momentum.RSIIndicator(close, window=14)
    df['rsi'] = rsi_ind.rsi()

    # MACD
    macd_ind = ta.trend.MACD(close)
    df['macd'] = macd_ind.macd()
    df['macd_signal'] = macd_ind.macd_signal()
    df['macd_hist'] = macd_ind.macd_diff()

    # Bollinger Bands
    bb = ta.volatility.BollingerBands(close, window=20, window_dev=2)
    df['bb_upper'] = bb.bollinger_hband()
    df['bb_lower'] = bb.bollinger_lband()
    df['bb_middle'] = bb.bollinger_mavg()
    df['bb_width'] = (df['bb_upper'] - df['bb_lower']) / df['bb_middle']
    bb_range = df['bb_upper'] - df['bb_lower']
    df['bb_position'] = np.where(bb_range > 0, (close - df['bb_lower']) / bb_range, 0.5)

    # ATR
    atr_ind = ta.volatility.AverageTrueRange(high, low, close, window=14)
    df['atr'] = atr_ind.average_true_range()
    df['atr_pct'] = (df['atr'] / close) * 100

    # ADX
    adx_ind = ta.trend.ADXIndicator(high, low, close, window=14)
    df['adx'] = adx_ind.adx()

    # Stochastic
    stoch = ta.momentum.StochasticOscillator(high, low, close, window=14, smooth_window=3)
    df['stoch_k'] = stoch.stoch()
    df['stoch_d'] = stoch.stoch_signal()

    # EMAs
    df['ema_9'] = ta.trend.EMAIndicator(close, window=9).ema_indicator()
    df['ema_21'] = ta.trend.EMAIndicator(close, window=21).ema_indicator()
    df['ema_50'] = ta.trend.EMAIndicator(close, window=50).ema_indicator()

    # Volume ratio
    df['volume_sma'] = volume.rolling(20).mean()
    df['volume_ratio'] = volume / df['volume_sma'].replace(0, 1)

    # OBV
    df['obv'] = ta.volume.OnBalanceVolumeIndicator(close, volume).on_balance_volume()

    # Trend
    df['trend'] = np.where(df['ema_9'] > df['ema_21'], 1,
                           np.where(df['ema_9'] < df['ema_21'], -1, 0))

    # Price changes
    df['price_change_1'] = close.pct_change(1) * 100
    df['price_change_5'] = close.pct_change(5) * 100

    df.ffill(inplace=True)
    df.fillna(0, inplace=True)
    return df


# ─────────────────────── Strategy Signal Generators ──────────────────────────

def _rule_based_signal(df, symbol):
    """MultiFactorStrategy scoring (simplified for speed)."""
    if len(df) < 60:
        return None
    row = df.iloc[-1]
    rsi = float(row.get('rsi', 50))
    adx = float(row.get('adx', 20))
    bb_pos = float(row.get('bb_position', 0.5))
    macd_hist = float(row.get('macd_hist', 0))
    vol_ratio = float(row.get('volume_ratio', 1.0))
    trend = int(row.get('trend', 0))
    stoch_k = float(row.get('stoch_k', 50))

    long_score = short_score = 0.0

    if rsi < 40:
        long_score += 0.15
    elif rsi > 60:
        short_score += 0.15
    if trend == 1:
        long_score += 0.20
    elif trend == -1:
        short_score += 0.20
    if bb_pos < 0.2:
        long_score += 0.15
    elif bb_pos > 0.8:
        short_score += 0.15
    if macd_hist > 0:
        long_score += 0.10
    elif macd_hist < 0:
        short_score += 0.10
    if vol_ratio > 1.2:
        long_score += 0.10
        short_score += 0.10
    if adx > 25:
        long_score += 0.10
        short_score += 0.10
    if stoch_k < 20:
        long_score += 0.10
    elif stoch_k > 80:
        short_score += 0.10

    close = float(row['close'])
    atr = float(row.get('atr', close * 0.01))

    if long_score >= 0.55 and long_score > short_score:
        return BacktestSignal(symbol, _SignalType('long'), long_score,
                              close - 1.5 * atr, close + 2.5 * atr)
    elif short_score >= 0.55 and short_score > long_score:
        return BacktestSignal(symbol, _SignalType('short'), short_score,
                              close + 1.5 * atr, close - 2.5 * atr)
    return None


def _momentum_signal(df, symbol):
    """MomentumScalper logic."""
    if len(df) < 60:
        return None
    row = df.iloc[-1]
    adx = float(row.get('adx', 20))
    vol_ratio = float(row.get('volume_ratio', 1.0))
    price_change = float(row.get('price_change_1', 0))
    ema_9 = float(row.get('ema_9', row['close']))
    ema_21 = float(row.get('ema_21', row['close']))
    close = float(row['close'])
    atr = float(row.get('atr', close * 0.01))
    macd_hist = float(row.get('macd_hist', 0))

    if vol_ratio < 1.5 or abs(price_change) < 0.3 or adx < 20:
        return None

    direction = 'LONG' if price_change > 0 else 'SHORT'
    # Confirmation
    if direction == 'LONG' and (ema_9 < ema_21 or macd_hist < 0):
        return None
    if direction == 'SHORT' and (ema_9 > ema_21 or macd_hist > 0):
        return None

    side = 1 if direction == 'LONG' else -1
    return BacktestSignal(symbol, _SignalType(direction.lower()),
                          min(vol_ratio / 3, 0.9),
                          close - side * 1.5 * atr,
                          close + side * 2.0 * atr)


def _mean_reversion_signal(df, symbol):
    """MeanReversionScalper logic."""
    if len(df) < 60:
        return None
    row = df.iloc[-1]
    bb_pos = float(row.get('bb_position', 0.5))
    rsi = float(row.get('rsi', 50))
    stoch_k = float(row.get('stoch_k', 50))
    stoch_d = float(row.get('stoch_d', stoch_k))
    adx = float(row.get('adx', 20))
    close = float(row['close'])
    atr = float(row.get('atr', close * 0.01))

    if adx > 35:
        return None  # Not ranging

    score = 0.0
    direction = None
    if bb_pos < 0.05 and rsi < 30:
        direction = 'LONG'
        score += 0.5 + (0.15 if stoch_k < stoch_d else 0)
    elif bb_pos > 0.95 and rsi > 70:
        direction = 'SHORT'
        score += 0.5 + (0.15 if stoch_k > stoch_d else 0)
    if direction is None or score < 0.5:
        return None

    side = 1 if direction == 'LONG' else -1
    return BacktestSignal(symbol, _SignalType(direction.lower()), score,
                          close - side * 1.0 * atr,
                          close + side * 1.5 * atr)


def _grid_signal(df, symbol):
    """GridScalper logic (simplified)."""
    if len(df) < 60:
        return None
    row = df.iloc[-1]
    adx = float(row.get('adx', 20))
    if adx > 30:
        return None  # Grid only in ranging markets
    bb_pos = float(row.get('bb_position', 0.5))
    close = float(row['close'])
    atr = float(row.get('atr', close * 0.01))

    # Buy at lower grid, sell at upper grid
    if bb_pos < 0.15:
        return BacktestSignal(symbol, _SignalType('long'), 0.6,
                              close - 1.0 * atr, close + 0.5 * atr)
    elif bb_pos > 0.85:
        return BacktestSignal(symbol, _SignalType('short'), 0.6,
                              close + 1.0 * atr, close - 0.5 * atr)
    return None


def _market_maker_signal(df, symbol):
    """MarketMaker spread-capture logic (simplified)."""
    if len(df) < 60:
        return None
    row = df.iloc[-1]
    vol_ratio = float(row.get('volume_ratio', 1.0))
    if vol_ratio > 0.5:
        return None  # Only in low-volume / narrow-spread
    spread_pct = float(row.get('atr_pct', 1.0))
    if spread_pct > 0.3:
        return None
    rsi = float(row.get('rsi', 50))
    close = float(row['close'])
    # Capture a tiny spread
    if 40 < rsi < 60:
        return BacktestSignal(symbol, _SignalType('long'), 0.55,
                              close * 0.9985, close * 1.0005)
    return None


# ─────────────────────── Runner ──────────────────────────────────────────────

STRATEGY_MAP = {
    'Rule-Based (MultiFactorStrategy)': _rule_based_signal,
    'Momentum Scalper': _momentum_signal,
    'Mean-Reversion Scalper': _mean_reversion_signal,
    'Grid Scalper': _grid_signal,
    'Market Maker': _market_maker_signal,
}


def load_data(
    symbol: str = 'BTCUSDT',
    timeframe: str = '15m',
    days: int = 90,
) -> pd.DataFrame:
    """Download / cache historical data and add indicators."""
    loader = HistoricalDataLoader()
    end = datetime.now().strftime('%Y-%m-%d')
    start = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')

    df = loader.load_ohlcv(symbol, timeframe, start, end)
    if df is None or len(df) < 200:
        print(f"[!] Could not load enough data for {symbol}")
        return pd.DataFrame()

    df = _add_indicators(df)
    return df


def run_single_strategy(
    name: str,
    signal_fn,
    df: pd.DataFrame,
    symbol: str = 'BTCUSDT',
    capital: float = 1000,
    leverage: int = 3,
) -> Dict:
    """Backtest one strategy and return metrics dict."""
    engine = BacktestEngine(
        initial_capital=capital,
        commission_rate=0.0004,
        slippage_bps=2,
        max_positions=1,
        position_size_pct=0.10,
        leverage=leverage,
    )

    adapter = StrategyAdapter(name, signal_fn)
    data = {symbol: df.copy()}
    if 'timestamp' not in data[symbol].columns:
        data[symbol]['timestamp'] = data[symbol].index

    results = engine.run(data, adapter, verbose=False)
    results['strategy'] = name
    return results


def run_comprehensive_backtest(
    symbol: str = 'BTCUSDT',
    timeframe: str = '15m',
    days: int = 90,
    capital: float = 1000,
    leverage: int = 3,
) -> Dict:
    """
    Run all strategies + meta-ensemble and produce comparison matrix.
    
    Returns {
      'comparison': [ {strategy, metrics} ... ],
      'best_strategy': {name, metrics},
      'data_info': {...},
    }
    """
    print(f"\n{'='*60}")
    print(f"  COMPREHENSIVE STRATEGY BACKTEST")
    print(f"  Symbol: {symbol}  TF: {timeframe}  Days: {days}")
    print(f"  Capital: ${capital}  Leverage: {leverage}×")
    print(f"  Commission: 0.04%  Slippage: 2 bps")
    print(f"{'='*60}\n")

    df = load_data(symbol, timeframe, days)
    if df.empty:
        return {'error': 'No data'}

    print(f"  Loaded {len(df)} candles ({df.iloc[0].get('timestamp', 'N/A')} → {df.iloc[-1].get('timestamp', 'N/A')})\n")

    comparison = []

    for name, fn in STRATEGY_MAP.items():
        print(f"  ▸ Backtesting: {name} ...", end='')
        t0 = time.time()
        results = run_single_strategy(name, fn, df, symbol, capital, leverage)
        elapsed = time.time() - t0

        row = {
            'strategy': name,
            'total_trades': results.get('total_trades', 0),
            'win_rate': round(results.get('win_rate', 0), 1),
            'total_pnl': round(results.get('total_pnl', 0), 2),
            'total_return_pct': round(results.get('total_return_pct', 0), 2),
            'sharpe_ratio': round(results.get('sharpe_ratio', 0), 2),
            'sortino_ratio': round(results.get('sortino_ratio', 0), 2),
            'max_drawdown_pct': round(results.get('max_drawdown_pct', 0), 2),
            'profit_factor': round(results.get('profit_factor', 0), 2),
            'calmar_ratio': round(results.get('calmar_ratio', 0), 2),
            'avg_pnl': round(results.get('avg_pnl', 0), 4),
            'largest_win': round(results.get('largest_win', 0), 4),
            'largest_loss': round(results.get('largest_loss', 0), 4),
            'elapsed_s': round(elapsed, 1),
        }
        comparison.append(row)
        print(f"  {row['total_trades']} trades, WR={row['win_rate']}%, "
              f"PnL=${row['total_pnl']}, Sharpe={row['sharpe_ratio']} ({elapsed:.1f}s)")

    # ── Meta-Ensemble Backtest ──
    print(f"\n  ▸ Backtesting: Meta-Ensemble (majority vote) ...", end='')
    t0 = time.time()

    def _meta_signal(df_slice, sym):
        """Simple majority-vote ensemble of all strategies."""
        votes = {'LONG': 0, 'SHORT': 0, 'NEUTRAL': 0}
        all_sl, all_tp = [], []

        for fn in STRATEGY_MAP.values():
            try:
                sig = fn(df_slice, sym)
                if sig and sig.type.value in ('long', 'short'):
                    d = sig.type.value.upper()
                    votes[d] += sig.confidence
                    if sig.stop_loss:
                        all_sl.append(sig.stop_loss)
                    if sig.take_profit:
                        all_tp.append(sig.take_profit)
                else:
                    votes['NEUTRAL'] += 0.3
            except:
                votes['NEUTRAL'] += 0.3

        best_dir = max(votes, key=votes.get)
        total = sum(votes.values())
        conf = votes[best_dir] / total if total > 0 else 0

        if best_dir == 'NEUTRAL' or conf < 0.4:
            return None

        close = float(df_slice.iloc[-1]['close'])
        atr = float(df_slice.iloc[-1].get('atr', close * 0.01))
        side = 1 if best_dir == 'LONG' else -1
        sl = np.mean(all_sl) if all_sl else close - side * 1.5 * atr
        tp = np.mean(all_tp) if all_tp else close + side * 2.0 * atr

        return BacktestSignal(sym, _SignalType(best_dir.lower()), conf, sl, tp)

    meta_results = run_single_strategy(
        'Meta-Ensemble', _meta_signal, df, symbol, capital, leverage
    )
    elapsed = time.time() - t0
    meta_row = {
        'strategy': 'Meta-Ensemble',
        'total_trades': meta_results.get('total_trades', 0),
        'win_rate': round(meta_results.get('win_rate', 0), 1),
        'total_pnl': round(meta_results.get('total_pnl', 0), 2),
        'total_return_pct': round(meta_results.get('total_return_pct', 0), 2),
        'sharpe_ratio': round(meta_results.get('sharpe_ratio', 0), 2),
        'sortino_ratio': round(meta_results.get('sortino_ratio', 0), 2),
        'max_drawdown_pct': round(meta_results.get('max_drawdown_pct', 0), 2),
        'profit_factor': round(meta_results.get('profit_factor', 0), 2),
        'calmar_ratio': round(meta_results.get('calmar_ratio', 0), 2),
        'avg_pnl': round(meta_results.get('avg_pnl', 0), 4),
        'largest_win': round(meta_results.get('largest_win', 0), 4),
        'largest_loss': round(meta_results.get('largest_loss', 0), 4),
        'elapsed_s': round(elapsed, 1),
    }
    comparison.append(meta_row)
    print(f"  {meta_row['total_trades']} trades, WR={meta_row['win_rate']}%, "
          f"PnL=${meta_row['total_pnl']}, Sharpe={meta_row['sharpe_ratio']} ({elapsed:.1f}s)")

    # ── Summary Table ──
    print(f"\n{'='*100}")
    print(f"  {'Strategy':<35} {'Trades':>6} {'WR%':>6} {'PnL($)':>10} {'Return%':>8} "
          f"{'Sharpe':>7} {'MaxDD%':>7} {'PF':>5}")
    print(f"  {'-'*90}")
    for r in sorted(comparison, key=lambda x: x['total_pnl'], reverse=True):
        print(f"  {r['strategy']:<35} {r['total_trades']:>6} {r['win_rate']:>5.1f}% "
              f"{r['total_pnl']:>9.2f} {r['total_return_pct']:>7.2f}% "
              f"{r['sharpe_ratio']:>7.2f} {r['max_drawdown_pct']:>6.2f}% "
              f"{r['profit_factor']:>5.2f}")
    print(f"{'='*100}\n")

    # ── Best Strategy ──
    best = max(comparison, key=lambda x: x['sharpe_ratio'])

    result = {
        'symbol': symbol,
        'timeframe': timeframe,
        'days': days,
        'candles': len(df),
        'capital': capital,
        'leverage': leverage,
        'comparison': comparison,
        'best_strategy': best['strategy'],
        'best_sharpe': best['sharpe_ratio'],
        'timestamp': datetime.now(timezone.utc).isoformat(),
    }

    # Save results
    out_path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            'data', 'backtest_compliance_results.json')
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, 'w') as f:
        json.dump(result, f, indent=2, default=str)
    print(f"  Results saved to {out_path}")

    return result


# ─────────────────────── CLI ─────────────────────────────────────────────────

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Comprehensive Strategy Backtest')
    parser.add_argument('--symbol', default='BTCUSDT')
    parser.add_argument('--timeframe', default='15m')
    parser.add_argument('--days', type=int, default=90)
    parser.add_argument('--capital', type=float, default=1000)
    parser.add_argument('--leverage', type=int, default=3)
    args = parser.parse_args()

    run_comprehensive_backtest(args.symbol, args.timeframe, args.days,
                               args.capital, args.leverage)
