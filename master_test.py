#!/usr/bin/env python3
"""
MASTER STRATEGY TEST - COMPREHENSIVE VALIDATION
================================================
Tests all variable parts, edge cases, and market scenarios.

Coverage:
- 5 months (150 days) of historical data
- All active trading pairs
- Multiple market regimes (bull, bear, sideways, high volatility)
- Edge cases (gaps, slippage, consecutive losses, max drawdown)
- Parameter sensitivity analysis
- Risk-adjusted performance metrics

Author: Trading Bot Optimization Suite
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from binance.client import Client
from typing import Dict, List, Tuple, Optional
import time
import warnings
warnings.filterwarnings('ignore')

from config import settings
from strategies.strategy import MultiFactorStrategy, SignalType
from indicators.technical import TechnicalIndicators

# =============================================================================
# CONFIGURATION
# =============================================================================

# API Connection
client = Client(settings.BINANCE_API_KEY, settings.BINANCE_API_SECRET)

# Test Parameters
TEST_DAYS = 150  # 5 months
LEVERAGE = settings.LEVERAGE  # 3x from settings
RISK_PER_TRADE = settings.RISK_PER_TRADE  # 0.5% from settings
STARTING_CAPITAL = 1000  # Normalized for comparison

# All coins currently being traded (from pairs.py)
ACTIVE_COINS = [
    # Primary trading pairs
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT", 
    "PEPEUSDT", "SHIBUSDT", "WIFUSDT", "FLOKIUSDT",
    # Additional high-volume pairs
    "XRPUSDT", "BNBUSDT", "AVAXUSDT", "ADAUSDT",
    "LINKUSDT", "DOTUSDT", "MATICUSDT", "ATOMUSDT",
    # Volatile meme coins
    "BONKUSDT", "NEARUSDT", "APTUSDT", "ARBUSDT"
]

# Blacklisted pairs (from pairs.py)
BLACKLIST = [
    "1000SHIBUSDT", "STXUSDT", "LINKUSDT", "ADAUSDT",
    "INJUSDT", "TIAUSDT", "SENTUSDT", "LUNAUSDT", 
    "USTCUSDT", "RENDERUSDT"
]

# Filter out blacklisted
TEST_COINS = [c for c in ACTIVE_COINS if c not in BLACKLIST]

# =============================================================================
# CURRENT SETTINGS TO TEST (from settings.py)
# =============================================================================
CURRENT_CONFIG = {
    'name': 'CURRENT (Safe Mode)',
    'sl_pct': settings.DEFAULT_STOP_LOSS_PCT,  # 1.5%
    'tp_pct': settings.DEFAULT_TAKE_PROFIT_PCT,  # 3.0%
    'rsi_oversold': settings.RSI_OVERSOLD,  # 45
    'rsi_overbought': settings.RSI_OVERBOUGHT,  # 55
    'min_strength': settings.MIN_SIGNAL_STRENGTH,  # 0.40
    'min_volume': settings.MIN_VOLUME_RATIO,  # 0.5
    'leverage': settings.LEVERAGE,  # 3x
    'risk_per_trade': settings.RISK_PER_TRADE,  # 0.5%
}

# Alternative configurations for sensitivity testing
TEST_CONFIGS = [
    CURRENT_CONFIG,
    {
        'name': 'TIGHTER SL (1.2%/2.4%)',
        'sl_pct': 1.2, 'tp_pct': 2.4,
        'rsi_oversold': 45, 'rsi_overbought': 55,
        'min_strength': 0.40, 'min_volume': 0.5,
        'leverage': 3, 'risk_per_trade': 0.5,
    },
    {
        'name': 'WIDER SL (2.0%/4.0%)',
        'sl_pct': 2.0, 'tp_pct': 4.0,
        'rsi_oversold': 45, 'rsi_overbought': 55,
        'min_strength': 0.40, 'min_volume': 0.5,
        'leverage': 3, 'risk_per_trade': 0.5,
    },
    {
        'name': 'HIGHER THRESHOLD (0.50)',
        'sl_pct': 1.5, 'tp_pct': 3.0,
        'rsi_oversold': 45, 'rsi_overbought': 55,
        'min_strength': 0.50, 'min_volume': 0.8,
        'leverage': 3, 'risk_per_trade': 0.5,
    },
    {
        'name': 'RSI 40/60 (Wider Range)',
        'sl_pct': 1.5, 'tp_pct': 3.0,
        'rsi_oversold': 40, 'rsi_overbought': 60,
        'min_strength': 0.40, 'min_volume': 0.5,
        'leverage': 3, 'risk_per_trade': 0.5,
    },
]

# =============================================================================
# DATA FETCHING
# =============================================================================

def fetch_historical_data(symbol: str, days: int = 150) -> Optional[pd.DataFrame]:
    """Fetch historical 15m candles for a symbol"""
    try:
        end_time = datetime.now()
        start_time = end_time - timedelta(days=days)
        start_ms = int(start_time.timestamp() * 1000)
        end_ms = int(end_time.timestamp() * 1000)
        
        all_klines = []
        current_start = start_ms
        
        while current_start < end_ms:
            batch = client.futures_klines(
                symbol=symbol, interval='15m',
                startTime=current_start, endTime=end_ms, limit=1500
            )
            if not batch:
                break
            all_klines.extend(batch)
            current_start = int(batch[-1][0]) + 1
            time.sleep(0.1)
        
        if not all_klines:
            return None
        
        df = pd.DataFrame(all_klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_volume', 'trades',
            'taker_buy_base', 'taker_buy_quote', 'ignore'
        ])
        
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = df[col].astype(float)
        
        return df
        
    except Exception as e:
        print(f"   ❌ Error fetching {symbol}: {e}")
        return None


def fetch_htf_data(symbol: str, days: int = 150) -> Optional[pd.DataFrame]:
    """Fetch 4h candles for higher timeframe validation"""
    try:
        end_time = datetime.now()
        start_time = end_time - timedelta(days=days)
        start_ms = int(start_time.timestamp() * 1000)
        end_ms = int(end_time.timestamp() * 1000)
        
        klines = client.futures_klines(
            symbol=symbol, interval='4h',
            startTime=start_ms, endTime=end_ms, limit=1500
        )
        
        if not klines:
            return None
        
        df = pd.DataFrame(klines, columns=[
            'timestamp', 'open', 'high', 'low', 'close', 'volume',
            'close_time', 'quote_volume', 'trades',
            'taker_buy_base', 'taker_buy_quote', 'ignore'
        ])
        
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        for col in ['open', 'high', 'low', 'close', 'volume']:
            df[col] = df[col].astype(float)
        
        return df
        
    except Exception:
        return None


# =============================================================================
# MARKET REGIME DETECTION
# =============================================================================

def detect_market_regime(df: pd.DataFrame, lookback: int = 96) -> str:
    """
    Detect market regime for the given window.
    Returns: 'BULL', 'BEAR', 'SIDEWAYS', 'HIGH_VOL'
    """
    if len(df) < lookback:
        return 'UNKNOWN'
    
    window = df.iloc[-lookback:]
    
    # Calculate metrics
    returns = window['close'].pct_change().dropna()
    total_return = (window['close'].iloc[-1] / window['close'].iloc[0] - 1) * 100
    volatility = returns.std() * 100
    
    # ATR-based volatility
    atr = (window['high'] - window['low']).mean()
    atr_pct = (atr / window['close'].mean()) * 100
    
    # Classify regime
    if atr_pct > 3.0 or volatility > 2.0:
        return 'HIGH_VOL'
    elif total_return > 5:
        return 'BULL'
    elif total_return < -5:
        return 'BEAR'
    else:
        return 'SIDEWAYS'


# =============================================================================
# SIMULATION ENGINE
# =============================================================================

class MasterSimulator:
    def __init__(self, config: Dict):
        self.config = config
        self.strategy = MultiFactorStrategy()
        self.trades = []
        self.regime_performance = {'BULL': [], 'BEAR': [], 'SIDEWAYS': [], 'HIGH_VOL': [], 'UNKNOWN': []}
        
    def simulate(self, df: pd.DataFrame, df_htf: pd.DataFrame, symbol: str) -> Dict:
        """Run full simulation with edge case handling"""
        
        # Add indicators
        df = TechnicalIndicators.add_all_indicators(df.copy())
        if df_htf is not None:
            df_htf = TechnicalIndicators.add_all_indicators(df_htf.copy())
        
        trades = []
        capital = STARTING_CAPITAL
        peak_capital = capital
        max_drawdown = 0
        consecutive_losses = 0
        max_consecutive_losses = 0
        
        i = 100  # Start after enough data for indicators
        
        while i < len(df) - 1:
            window = df.iloc[:i+1].copy()
            current_price = window.iloc[-1]['close']
            
            # Detect current market regime
            regime = detect_market_regime(window)
            
            # Override settings for this config
            original_rsi_oversold = settings.RSI_OVERSOLD
            original_rsi_overbought = settings.RSI_OVERBOUGHT
            original_min_strength = settings.MIN_SIGNAL_STRENGTH
            original_min_volume = settings.MIN_VOLUME_RATIO
            
            settings.RSI_OVERSOLD = self.config['rsi_oversold']
            settings.RSI_OVERBOUGHT = self.config['rsi_overbought']
            settings.MIN_SIGNAL_STRENGTH = self.config['min_strength']
            settings.MIN_VOLUME_RATIO = self.config['min_volume']
            
            try:
                signal = self.strategy.analyze(window, symbol)
            except Exception:
                signal = None
            finally:
                # Restore original settings
                settings.RSI_OVERSOLD = original_rsi_oversold
                settings.RSI_OVERBOUGHT = original_rsi_overbought
                settings.MIN_SIGNAL_STRENGTH = original_min_strength
                settings.MIN_VOLUME_RATIO = original_min_volume
            
            if signal is None or signal.signal_type == SignalType.NEUTRAL:
                i += 1
                continue
            
            if signal.strength < self.config['min_strength']:
                i += 1
                continue
            
            # HTF validation
            if df_htf is not None and len(df_htf) > 20:
                htf_window = df_htf[df_htf['timestamp'] <= window.iloc[-1]['timestamp']]
                if len(htf_window) > 0:
                    htf_trend = 1 if htf_window.iloc[-1]['close'] > htf_window.iloc[-1].get('ema_medium', htf_window.iloc[-1]['close']) else -1
                    if signal.signal_type == SignalType.LONG and htf_trend == -1:
                        i += 1
                        continue
                    if signal.signal_type == SignalType.SHORT and htf_trend == 1:
                        i += 1
                        continue
            
            # Execute trade
            entry_price = current_price
            is_long = signal.signal_type == SignalType.LONG
            
            sl_pct = self.config['sl_pct']
            tp_pct = self.config['tp_pct']
            
            if is_long:
                sl_price = entry_price * (1 - sl_pct / 100)
                tp_price = entry_price * (1 + tp_pct / 100)
            else:
                sl_price = entry_price * (1 + sl_pct / 100)
                tp_price = entry_price * (1 - tp_pct / 100)
            
            # Simulate trade outcome
            result = None
            exit_price = None
            exit_idx = i
            bars_held = 0
            
            # Edge case: Add slippage (0.05%)
            slippage = 0.0005
            if is_long:
                entry_price *= (1 + slippage)
            else:
                entry_price *= (1 - slippage)
            
            for j in range(i + 1, min(i + 96, len(df))):  # Max 24h hold
                high = df.iloc[j]['high']
                low = df.iloc[j]['low']
                bars_held += 1
                
                # Edge case: Price gaps - check if gap through SL/TP
                prev_close = df.iloc[j-1]['close']
                
                if is_long:
                    # Gap down through SL
                    if df.iloc[j]['open'] < sl_price:
                        result = 'SL_GAP'
                        exit_price = df.iloc[j]['open'] * (1 - slippage)  # Worse fill due to gap
                        exit_idx = j
                        break
                    if low <= sl_price:
                        result = 'SL'
                        exit_price = sl_price * (1 - slippage)
                        exit_idx = j
                        break
                    elif high >= tp_price:
                        result = 'TP'
                        exit_price = tp_price * (1 - slippage)
                        exit_idx = j
                        break
                else:
                    # Gap up through SL
                    if df.iloc[j]['open'] > sl_price:
                        result = 'SL_GAP'
                        exit_price = df.iloc[j]['open'] * (1 + slippage)
                        exit_idx = j
                        break
                    if high >= sl_price:
                        result = 'SL'
                        exit_price = sl_price * (1 + slippage)
                        exit_idx = j
                        break
                    elif low <= tp_price:
                        result = 'TP'
                        exit_price = tp_price * (1 + slippage)
                        exit_idx = j
                        break
            
            # Timeout - close at current price
            if result is None:
                exit_price = df.iloc[min(i + 95, len(df) - 1)]['close']
                if is_long:
                    result = 'TIMEOUT_WIN' if exit_price > entry_price else 'TIMEOUT_LOSS'
                else:
                    result = 'TIMEOUT_WIN' if exit_price < entry_price else 'TIMEOUT_LOSS'
                exit_idx = min(i + 95, len(df) - 1)
            
            # Calculate PnL
            leverage = self.config['leverage']
            if is_long:
                pnl_pct = ((exit_price - entry_price) / entry_price) * 100 * leverage
            else:
                pnl_pct = ((entry_price - exit_price) / entry_price) * 100 * leverage
            
            # Position sizing based on risk
            position_risk = capital * (self.config['risk_per_trade'] / 100)
            position_size = position_risk / (sl_pct / 100)
            actual_pnl = position_size * (pnl_pct / 100)
            
            # Update capital
            capital += actual_pnl
            
            # Track drawdown
            if capital > peak_capital:
                peak_capital = capital
            current_dd = ((peak_capital - capital) / peak_capital) * 100
            max_drawdown = max(max_drawdown, current_dd)
            
            # Track consecutive losses
            if 'SL' in result or 'LOSS' in result:
                consecutive_losses += 1
                max_consecutive_losses = max(max_consecutive_losses, consecutive_losses)
            else:
                consecutive_losses = 0
            
            trade = {
                'symbol': symbol,
                'entry_time': df.iloc[i]['timestamp'],
                'exit_time': df.iloc[exit_idx]['timestamp'],
                'side': 'LONG' if is_long else 'SHORT',
                'entry': entry_price,
                'exit': exit_price,
                'result': result,
                'pnl_pct': pnl_pct,
                'pnl_usd': actual_pnl,
                'regime': regime,
                'strength': signal.strength,
                'bars_held': bars_held,
                'capital_after': capital
            }
            trades.append(trade)
            self.regime_performance[regime].append(pnl_pct)
            
            i = exit_idx + 1  # Skip to after trade closed
        
        return {
            'trades': trades,
            'final_capital': capital,
            'total_pnl_pct': ((capital - STARTING_CAPITAL) / STARTING_CAPITAL) * 100,
            'max_drawdown': max_drawdown,
            'max_consecutive_losses': max_consecutive_losses
        }


# =============================================================================
# ANALYSIS FUNCTIONS
# =============================================================================

def analyze_results(all_trades: List[Dict], config_name: str) -> Dict:
    """Comprehensive analysis of simulation results"""
    if not all_trades:
        return {
            'config': config_name,
            'trades': 0, 'win_rate': 0, 'total_pnl': 0,
            'max_dd': 0, 'max_consec_loss': 0, 'sharpe': 0, 'profit_factor': 0
        }
    
    wins = [t for t in all_trades if 'TP' in t['result'] or 'WIN' in t['result']]
    losses = [t for t in all_trades if 'SL' in t['result'] or 'LOSS' in t['result']]
    
    total_pnl = sum(t['pnl_pct'] for t in all_trades)
    win_rate = (len(wins) / len(all_trades)) * 100 if all_trades else 0
    
    # Profit factor
    gross_profit = sum(t['pnl_pct'] for t in wins) if wins else 0
    gross_loss = abs(sum(t['pnl_pct'] for t in losses)) if losses else 1
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else 0
    
    # Sharpe ratio (simplified)
    returns = [t['pnl_pct'] for t in all_trades]
    avg_return = np.mean(returns) if returns else 0
    std_return = np.std(returns) if len(returns) > 1 else 1
    sharpe = (avg_return / std_return) * np.sqrt(252) if std_return > 0 else 0
    
    # Max drawdown from trades
    cumulative = 0
    peak = 0
    max_dd = 0
    for t in all_trades:
        cumulative += t['pnl_pct']
        if cumulative > peak:
            peak = cumulative
        dd = peak - cumulative
        if dd > max_dd:
            max_dd = dd
    
    # Max consecutive losses
    max_consec = 0
    current_consec = 0
    for t in all_trades:
        if 'SL' in t['result'] or 'LOSS' in t['result']:
            current_consec += 1
            max_consec = max(max_consec, current_consec)
        else:
            current_consec = 0
    
    # Gap slippage analysis
    gap_trades = [t for t in all_trades if 'GAP' in t['result']]
    
    # Regime analysis
    regime_stats = {}
    for regime in ['BULL', 'BEAR', 'SIDEWAYS', 'HIGH_VOL']:
        regime_trades = [t for t in all_trades if t['regime'] == regime]
        if regime_trades:
            regime_wins = [t for t in regime_trades if 'TP' in t['result'] or 'WIN' in t['result']]
            regime_stats[regime] = {
                'trades': len(regime_trades),
                'win_rate': (len(regime_wins) / len(regime_trades)) * 100,
                'pnl': sum(t['pnl_pct'] for t in regime_trades)
            }
    
    # Average trade duration
    avg_bars = np.mean([t['bars_held'] for t in all_trades]) if all_trades else 0
    
    return {
        'config': config_name,
        'trades': len(all_trades),
        'wins': len(wins),
        'losses': len(losses),
        'win_rate': win_rate,
        'total_pnl': total_pnl,
        'avg_pnl': total_pnl / len(all_trades) if all_trades else 0,
        'max_dd': max_dd,
        'max_consec_loss': max_consec,
        'profit_factor': profit_factor,
        'sharpe': sharpe,
        'gap_trades': len(gap_trades),
        'avg_bars_held': avg_bars,
        'regime_stats': regime_stats
    }


def calculate_risk_score(results: Dict) -> float:
    """Calculate risk-adjusted score (higher = better)"""
    if results['trades'] == 0:
        return -100
    
    # Components
    pnl_score = results['total_pnl'] / 10  # Scale down
    wr_score = (results['win_rate'] - 30) * 2  # Bonus for WR above 30%
    dd_penalty = -results['max_dd'] / 5  # Penalty for drawdown
    consec_penalty = -results['max_consec_loss'] * 2  # Penalty for losing streaks
    pf_bonus = results['profit_factor'] * 5  # Bonus for profit factor
    sharpe_bonus = results['sharpe'] * 3  # Bonus for Sharpe
    
    score = pnl_score + wr_score + dd_penalty + consec_penalty + pf_bonus + sharpe_bonus
    return score


# =============================================================================
# MAIN EXECUTION
# =============================================================================

def main():
    print("=" * 120)
    print("MASTER STRATEGY TEST - COMPREHENSIVE VALIDATION")
    print("=" * 120)
    print(f"""
Test Parameters:
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• Duration: {TEST_DAYS} days (5 months)
• Coins: {len(TEST_COINS)} pairs
• Leverage: {LEVERAGE}x (from settings)
• Risk Per Trade: {RISK_PER_TRADE}% (from settings)
• Starting Capital: ${STARTING_CAPITAL}
• Timeframe: 15m + 4h HTF validation
• Configurations to Test: {len(TEST_CONFIGS)}

Current Settings Being Tested:
• SL: {settings.DEFAULT_STOP_LOSS_PCT}%  |  TP: {settings.DEFAULT_TAKE_PROFIT_PCT}%
• RSI: {settings.RSI_OVERSOLD}/{settings.RSI_OVERBOUGHT}
• Min Signal Strength: {settings.MIN_SIGNAL_STRENGTH}
• Min Volume Ratio: {settings.MIN_VOLUME_RATIO}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
""")
    
    # Fetch all data first
    print("\n📥 FETCHING HISTORICAL DATA...")
    print("-" * 120)
    
    all_data = {}
    for symbol in TEST_COINS:
        print(f"   Fetching {symbol}...", end=" ")
        df = fetch_historical_data(symbol, TEST_DAYS)
        df_htf = fetch_htf_data(symbol, TEST_DAYS)
        if df is not None and len(df) > 500:
            all_data[symbol] = {'15m': df, '4h': df_htf}
            print(f"✅ {len(df)} candles")
        else:
            print("❌ Insufficient data")
    
    if not all_data:
        print("\n❌ No data fetched. Exiting.")
        return
    
    print(f"\n✅ Successfully fetched data for {len(all_data)} coins")
    
    # Run simulations for each config
    all_results = {}
    
    for config in TEST_CONFIGS:
        print(f"\n{'='*120}")
        print(f"📊 TESTING: {config['name']}")
        print(f"   SL: {config['sl_pct']}% | TP: {config['tp_pct']}% | RSI: {config['rsi_oversold']}/{config['rsi_overbought']} | Min Str: {config['min_strength']}")
        print("-" * 120)
        
        simulator = MasterSimulator(config)
        all_trades = []
        
        for symbol, data in all_data.items():
            result = simulator.simulate(data['15m'], data['4h'], symbol)
            all_trades.extend(result['trades'])
            
            if result['trades']:
                wins = len([t for t in result['trades'] if 'TP' in t['result'] or 'WIN' in t['result']])
                wr = (wins / len(result['trades'])) * 100
                pnl = sum(t['pnl_pct'] for t in result['trades'])
                print(f"   {symbol}: {len(result['trades'])} trades | WR: {wr:.1f}% | PnL: {pnl:+.1f}%")
        
        analysis = analyze_results(all_trades, config['name'])
        analysis['score'] = calculate_risk_score(analysis)
        all_results[config['name']] = analysis
    
    # Summary
    print("\n" + "=" * 120)
    print("📊 AGGREGATE RESULTS (5 MONTHS)")
    print("=" * 120)
    
    header = f"{'Config':<30} {'Trades':>8} {'WR%':>8} {'PnL%':>12} {'MaxDD%':>10} {'MaxLoss':>10} {'PF':>8} {'Sharpe':>8} {'Score':>10}"
    print(header)
    print("-" * 120)
    
    sorted_results = sorted(all_results.items(), key=lambda x: x[1]['score'], reverse=True)
    
    for name, data in sorted_results:
        pnl_str = f"+{data['total_pnl']:.1f}%" if data['total_pnl'] > 0 else f"{data['total_pnl']:.1f}%"
        status = "✅" if data['total_pnl'] > 0 and data['max_dd'] < 200 else "⚠️" if data['total_pnl'] > 0 else "❌"
        print(f"{name:<30} {data['trades']:>8} {data['win_rate']:>7.1f}% {pnl_str:>12} {data['max_dd']:>9.1f}% {data['max_consec_loss']:>10} {data['profit_factor']:>7.2f} {data['sharpe']:>7.2f} {data['score']:>9.1f} {status}")
    
    # Regime Analysis for best config
    print("\n" + "=" * 120)
    print("📈 MARKET REGIME ANALYSIS (Best Config)")
    print("=" * 120)
    
    if sorted_results:
        best_name = sorted_results[0][0]
        best_data = sorted_results[0][1]
        
        if 'regime_stats' in best_data:
            print(f"\nPerformance by Market Regime for '{best_name}':")
            print("-" * 80)
            for regime, stats in best_data['regime_stats'].items():
                pnl_str = f"+{stats['pnl']:.1f}%" if stats['pnl'] > 0 else f"{stats['pnl']:.1f}%"
                print(f"   {regime:<15} | Trades: {stats['trades']:>6} | WR: {stats['win_rate']:>5.1f}% | PnL: {pnl_str:>10}")
    
    # Edge Cases Summary
    print("\n" + "=" * 120)
    print("⚠️ EDGE CASES ANALYSIS")
    print("=" * 120)
    
    if sorted_results:
        best_data = sorted_results[0][1]
        print(f"""
Gap Slippage Events: {best_data.get('gap_trades', 0)} trades
Average Trade Duration: {best_data.get('avg_bars_held', 0):.1f} bars ({best_data.get('avg_bars_held', 0) * 15 / 60:.1f} hours)
Maximum Consecutive Losses: {best_data['max_consec_loss']}
Maximum Drawdown: {best_data['max_dd']:.1f}%
""")
    
    # Final Recommendation
    print("=" * 120)
    print("🏆 FINAL RECOMMENDATION")
    print("=" * 120)
    
    if sorted_results:
        winner = sorted_results[0]
        print(f"""
BEST CONFIG: {winner[0]}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Performance Metrics:
• Total Trades: {winner[1]['trades']}
• Win Rate: {winner[1]['win_rate']:.1f}%
• Total PnL: {winner[1]['total_pnl']:+.1f}%
• Profit Factor: {winner[1]['profit_factor']:.2f}
• Sharpe Ratio: {winner[1]['sharpe']:.2f}

Risk Metrics:
• Max Drawdown: {winner[1]['max_dd']:.1f}%
• Max Consecutive Losses: {winner[1]['max_consec_loss']}
• Risk-Adjusted Score: {winner[1]['score']:.1f}
""")
        
        # Check if current settings are the winner
        if winner[0] == 'CURRENT (Safe Mode)':
            print("""
✅ YOUR CURRENT SETTINGS ARE OPTIMAL!

No changes needed. Your bot is configured with the best parameters.
""")
        else:
            # Extract winning config
            winning_config = None
            for cfg in TEST_CONFIGS:
                if cfg['name'] == winner[0]:
                    winning_config = cfg
                    break
            
            if winning_config:
                print(f"""
⚠️ SUGGESTED CHANGES:

Update config/settings.py with:
    DEFAULT_STOP_LOSS_PCT = {winning_config['sl_pct']}
    DEFAULT_TAKE_PROFIT_PCT = {winning_config['tp_pct']}
    RSI_OVERSOLD = {winning_config['rsi_oversold']}
    RSI_OVERBOUGHT = {winning_config['rsi_overbought']}
    MIN_SIGNAL_STRENGTH = {winning_config['min_strength']}
    MIN_VOLUME_RATIO = {winning_config['min_volume']}
""")
    
    print("=" * 120)


if __name__ == '__main__':
    main()
