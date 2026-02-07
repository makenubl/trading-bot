"""
REGIME-ADAPTIVE MULTI-STRATEGY BACKTESTER
==========================================
Goal: Find safest way to achieve ~1% daily returns

Approach:
1. Classify market regime by volatility (ATR%)
2. Apply best strategy for each regime
3. Adjust leverage/risk per regime
4. Test across multiple coins and timeframes
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import warnings
warnings.filterwarnings('ignore')

# Try to import ccxt for real data
try:
    import ccxt
    CCXT_AVAILABLE = True
except ImportError:
    CCXT_AVAILABLE = False
    print("⚠️ ccxt not available, will use simulated data")


# ============================================================================
# MARKET REGIME DETECTION
# ============================================================================

class MarketRegime:
    """Classify market conditions"""
    
    LOW_VOL = "LOW_VOL"       # ATR < 1.5% - Mean Reversion works best
    MEDIUM_VOL = "MEDIUM"     # ATR 1.5-3% - Breakout/Trend works
    HIGH_VOL = "HIGH_VOL"     # ATR 3-5% - Momentum with caution
    EXTREME = "EXTREME"       # ATR > 5% - Stay out or tiny positions
    
    @staticmethod
    def classify(atr_pct: float) -> str:
        if atr_pct < 1.5:
            return MarketRegime.LOW_VOL
        elif atr_pct < 3.0:
            return MarketRegime.MEDIUM_VOL
        elif atr_pct < 5.0:
            return MarketRegime.HIGH_VOL
        else:
            return MarketRegime.EXTREME


# ============================================================================
# REGIME-SPECIFIC SETTINGS
# ============================================================================

REGIME_SETTINGS = {
    MarketRegime.LOW_VOL: {
        'leverage': 7,
        'risk_pct': 1.5,
        'max_positions': 3,
        'preferred_strategies': ['MEAN_REV', 'GRID'],
        'position_size_mult': 1.2,  # Can be more aggressive
    },
    MarketRegime.MEDIUM_VOL: {
        'leverage': 5,
        'risk_pct': 1.5,
        'max_positions': 3,
        'preferred_strategies': ['BREAKOUT', 'TREND', 'MEAN_REV'],
        'position_size_mult': 1.0,
    },
    MarketRegime.HIGH_VOL: {
        'leverage': 3,
        'risk_pct': 2.0,
        'max_positions': 2,
        'preferred_strategies': ['MOMENTUM', 'SCALP'],
        'position_size_mult': 0.7,  # Reduce size
    },
    MarketRegime.EXTREME: {
        'leverage': 2,
        'risk_pct': 1.0,
        'max_positions': 1,
        'preferred_strategies': ['NONE'],  # Don't trade
        'position_size_mult': 0.2,  # Tiny if any
    },
}


# ============================================================================
# STRATEGY DEFINITIONS
# ============================================================================

def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate all technical indicators"""
    df = df.copy()
    
    # RSI
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    rs = gain / loss
    df['rsi'] = 100 - (100 / (1 + rs))
    
    # Bollinger Bands
    df['sma_20'] = df['close'].rolling(20).mean()
    df['std_20'] = df['close'].rolling(20).std()
    df['bb_upper'] = df['sma_20'] + 2 * df['std_20']
    df['bb_lower'] = df['sma_20'] - 2 * df['std_20']
    df['bb_pct'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
    
    # EMAs
    df['ema_9'] = df['close'].ewm(span=9).mean()
    df['ema_21'] = df['close'].ewm(span=21).mean()
    df['ema_50'] = df['close'].ewm(span=50).mean()
    
    # MACD
    ema12 = df['close'].ewm(span=12).mean()
    ema26 = df['close'].ewm(span=26).mean()
    df['macd'] = ema12 - ema26
    df['macd_signal'] = df['macd'].ewm(span=9).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    
    # ATR (Average True Range)
    high_low = df['high'] - df['low']
    high_close = abs(df['high'] - df['close'].shift())
    low_close = abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    df['atr_pct'] = (df['atr'] / df['close']) * 100
    
    # ADX (Trend Strength)
    plus_dm = df['high'].diff()
    minus_dm = df['low'].diff().abs() * -1
    plus_dm[plus_dm < 0] = 0
    minus_dm[minus_dm > 0] = 0
    atr_14 = tr.rolling(14).mean()
    plus_di = 100 * (plus_dm.rolling(14).mean() / atr_14)
    minus_di = 100 * (abs(minus_dm).rolling(14).mean() / atr_14)
    dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 0.0001)
    df['adx'] = dx.rolling(14).mean()
    
    # Volume
    df['vol_sma'] = df['volume'].rolling(20).mean()
    df['vol_ratio'] = df['volume'] / df['vol_sma']
    
    # Momentum
    df['momentum'] = df['close'].pct_change(10) * 100
    
    # Trend
    df['trend'] = np.where(df['ema_9'] > df['ema_21'], 1, -1)
    
    return df


def strategy_mean_reversion(row, prev_row) -> tuple:
    """Mean Reversion: Buy at lower BB, sell at upper BB when ranging"""
    if row['adx'] > 25:  # Trending, skip mean reversion
        return None, 0
    
    # Long signal
    if row['bb_pct'] < 0.1 and row['rsi'] < 35 and row['rsi'] > prev_row['rsi']:
        return 'LONG', 75
    
    # Short signal
    if row['bb_pct'] > 0.9 and row['rsi'] > 65 and row['rsi'] < prev_row['rsi']:
        return 'SHORT', 75
    
    return None, 0


def strategy_breakout(row, prev_row) -> tuple:
    """Breakout: Trade when price breaks resistance/support with momentum"""
    if row['adx'] < 20:  # Not trending enough
        return None, 0
    
    # Upside breakout
    if (row['close'] > row['bb_upper'] and 
        row['macd_hist'] > 0 and 
        row['vol_ratio'] > 1.2 and
        row['momentum'] > 2):
        return 'LONG', 80
    
    # Downside breakout
    if (row['close'] < row['bb_lower'] and 
        row['macd_hist'] < 0 and 
        row['vol_ratio'] > 1.2 and
        row['momentum'] < -2):
        return 'SHORT', 80
    
    return None, 0


def strategy_momentum(row, prev_row) -> tuple:
    """Momentum: Follow strong directional moves"""
    # Strong uptrend
    if (row['momentum'] > 3 and 
        row['ema_9'] > row['ema_21'] > row['ema_50'] and
        row['rsi'] > 50 and row['rsi'] < 75 and
        row['adx'] > 25):
        return 'LONG', 85
    
    # Strong downtrend
    if (row['momentum'] < -3 and 
        row['ema_9'] < row['ema_21'] < row['ema_50'] and
        row['rsi'] < 50 and row['rsi'] > 25 and
        row['adx'] > 25):
        return 'SHORT', 85
    
    return None, 0


def strategy_trend_follow(row, prev_row) -> tuple:
    """Trend Following: Enter on pullbacks in trending market"""
    if row['adx'] < 20:  # Need trend
        return None, 0
    
    # Uptrend pullback
    if (row['trend'] == 1 and 
        row['rsi'] < 45 and row['rsi'] > prev_row['rsi'] and
        row['close'] > row['ema_50'] and
        row['macd_hist'] > prev_row['macd_hist']):
        return 'LONG', 70
    
    # Downtrend pullback
    if (row['trend'] == -1 and 
        row['rsi'] > 55 and row['rsi'] < prev_row['rsi'] and
        row['close'] < row['ema_50'] and
        row['macd_hist'] < prev_row['macd_hist']):
        return 'SHORT', 70
    
    return None, 0


def strategy_scalp(row, prev_row) -> tuple:
    """Quick Scalp: Fast in/out on small moves"""
    # Quick long
    if (row['rsi'] < 30 and 
        row['rsi'] > prev_row['rsi'] and
        row['bb_pct'] < 0.2):
        return 'LONG', 60
    
    # Quick short
    if (row['rsi'] > 70 and 
        row['rsi'] < prev_row['rsi'] and
        row['bb_pct'] > 0.8):
        return 'SHORT', 60
    
    return None, 0


STRATEGIES = {
    'MEAN_REV': strategy_mean_reversion,
    'BREAKOUT': strategy_breakout,
    'MOMENTUM': strategy_momentum,
    'TREND': strategy_trend_follow,
    'SCALP': strategy_scalp,
}


# ============================================================================
# BACKTESTER ENGINE
# ============================================================================

class RegimeAdaptiveBacktester:
    def __init__(self, capital: float = 1000):
        self.initial_capital = capital
        self.results = []
        
    def fetch_data(self, symbol: str, timeframe: str = '1h', days: int = 180) -> pd.DataFrame:
        """Fetch historical data"""
        if CCXT_AVAILABLE:
            try:
                exchange = ccxt.binance({'enableRateLimit': True})
                since = exchange.parse8601((datetime.now() - timedelta(days=days)).isoformat())
                ohlcv = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
                
                df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
                df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
                return df
            except Exception as e:
                print(f"Error fetching {symbol}: {e}")
        
        # Generate realistic simulated data
        np.random.seed(hash(symbol) % 2**32)
        periods = days * 24 if timeframe == '1h' else days * 24 * 12
        
        base_price = {'BTC': 45000, 'ETH': 2500, 'SOL': 100, 'ADA': 0.5, 
                     'LINK': 15, 'AVAX': 35, 'NEAR': 5, 'APT': 10,
                     'DOGE': 0.08, 'XRP': 0.5}.get(symbol.replace('/USDT', '').replace('USDT', ''), 50)
        
        # Simulate with varying volatility regimes
        dates = pd.date_range(end=datetime.now(), periods=periods, freq='1H' if timeframe == '1h' else '5min')
        
        prices = [base_price]
        volumes = []
        
        for i in range(1, periods):
            # Change volatility regime occasionally
            if i % 200 == 0:
                vol_regime = np.random.choice([0.005, 0.015, 0.025, 0.04])
            else:
                vol_regime = 0.015  # default
            
            ret = np.random.normal(0.0001, vol_regime)
            prices.append(prices[-1] * (1 + ret))
            volumes.append(np.random.uniform(1e6, 5e7) * (1 + abs(ret) * 10))
        
        volumes.append(np.random.uniform(1e6, 5e7))
        
        df = pd.DataFrame({
            'timestamp': dates,
            'close': prices,
            'volume': volumes
        })
        
        # Generate OHLC from close
        df['open'] = df['close'].shift(1).fillna(df['close'])
        volatility = df['close'].pct_change().std() * 2
        df['high'] = df[['open', 'close']].max(axis=1) * (1 + np.random.uniform(0, volatility, len(df)))
        df['low'] = df[['open', 'close']].min(axis=1) * (1 - np.random.uniform(0, volatility, len(df)))
        
        return df

    def backtest_coin(self, symbol: str, days: int = 180) -> dict:
        """Backtest a single coin with regime-adaptive strategy"""
        df = self.fetch_data(symbol, '1h', days)
        df = calculate_indicators(df)
        df = df.dropna()
        
        if len(df) < 100:
            return {'symbol': symbol, 'error': 'Insufficient data'}
        
        capital = self.initial_capital
        position = None
        trades = []
        regime_stats = {r: {'trades': 0, 'wins': 0, 'pnl': 0} for r in ['LOW_VOL', 'MEDIUM', 'HIGH_VOL', 'EXTREME']}
        strategy_stats = {s: {'trades': 0, 'wins': 0, 'pnl': 0} for s in STRATEGIES.keys()}
        
        cooldown = 0
        
        for i in range(50, len(df)):
            row = df.iloc[i]
            prev_row = df.iloc[i-1]
            
            # Classify current regime
            regime = MarketRegime.classify(row['atr_pct'])
            settings = REGIME_SETTINGS[regime]
            
            if cooldown > 0:
                cooldown -= 1
                continue
            
            # Skip trading in extreme volatility
            if regime == MarketRegime.EXTREME:
                continue
            
            # Check for exit if in position
            if position:
                pnl_pct = 0
                if position['direction'] == 'LONG':
                    pnl_pct = (row['close'] - position['entry']) / position['entry'] * 100
                    pnl_pct *= position['leverage']
                else:
                    pnl_pct = (position['entry'] - row['close']) / position['entry'] * 100
                    pnl_pct *= position['leverage']
                
                # Dynamic TP/SL based on regime
                tp_target = row['atr_pct'] * 1.5  # 1.5x ATR as TP
                sl_target = row['atr_pct'] * 1.0  # 1x ATR as SL
                
                should_exit = False
                exit_reason = ''
                
                if pnl_pct >= tp_target:
                    should_exit = True
                    exit_reason = 'TP'
                elif pnl_pct <= -sl_target:
                    should_exit = True
                    exit_reason = 'SL'
                elif position['bars'] > 24:  # Max 24 hours
                    should_exit = True
                    exit_reason = 'TIMEOUT'
                
                if should_exit:
                    trade_pnl = capital * (position['risk_pct'] / 100) * (pnl_pct / sl_target)
                    capital += trade_pnl
                    
                    trade = {
                        'entry': position['entry'],
                        'exit': row['close'],
                        'direction': position['direction'],
                        'strategy': position['strategy'],
                        'regime': position['regime'],
                        'pnl_pct': pnl_pct,
                        'pnl_usd': trade_pnl,
                        'exit_reason': exit_reason,
                    }
                    trades.append(trade)
                    
                    # Update stats
                    is_win = trade_pnl > 0
                    regime_stats[position['regime']]['trades'] += 1
                    regime_stats[position['regime']]['pnl'] += trade_pnl
                    if is_win:
                        regime_stats[position['regime']]['wins'] += 1
                    
                    strategy_stats[position['strategy']]['trades'] += 1
                    strategy_stats[position['strategy']]['pnl'] += trade_pnl
                    if is_win:
                        strategy_stats[position['strategy']]['wins'] += 1
                    
                    position = None
                    cooldown = 2  # 2 candle cooldown
                else:
                    position['bars'] += 1
                
                continue
            
            # Look for entry signals
            best_signal = None
            best_score = 0
            best_strategy = None
            
            for strat_name in settings['preferred_strategies']:
                if strat_name == 'NONE' or strat_name not in STRATEGIES:
                    continue
                
                signal, score = STRATEGIES[strat_name](row, prev_row)
                if signal and score > best_score:
                    best_signal = signal
                    best_score = score
                    best_strategy = strat_name
            
            if best_signal and best_score >= 60:
                position = {
                    'entry': row['close'],
                    'direction': best_signal,
                    'strategy': best_strategy,
                    'regime': regime,
                    'leverage': settings['leverage'],
                    'risk_pct': settings['risk_pct'],
                    'bars': 0,
                }
        
        # Calculate results
        total_trades = len(trades)
        if total_trades == 0:
            return {
                'symbol': symbol,
                'total_trades': 0,
                'pnl_pct': 0,
                'win_rate': 0,
                'regime_stats': regime_stats,
                'strategy_stats': strategy_stats,
            }
        
        wins = sum(1 for t in trades if t['pnl_usd'] > 0)
        pnl_pct = (capital - self.initial_capital) / self.initial_capital * 100
        
        return {
            'symbol': symbol,
            'total_trades': total_trades,
            'wins': wins,
            'losses': total_trades - wins,
            'win_rate': wins / total_trades * 100,
            'pnl_pct': pnl_pct,
            'pnl_usd': capital - self.initial_capital,
            'final_capital': capital,
            'daily_return': pnl_pct / days,
            'regime_stats': regime_stats,
            'strategy_stats': strategy_stats,
            'best_regime': max(regime_stats.items(), key=lambda x: x[1]['pnl'])[0] if any(r['trades'] > 0 for r in regime_stats.values()) else 'N/A',
            'best_strategy': max(strategy_stats.items(), key=lambda x: x[1]['pnl'])[0] if any(s['trades'] > 0 for s in strategy_stats.values()) else 'N/A',
        }
    
    def run_full_backtest(self, coins: list, days: int = 180):
        """Run backtest across all coins"""
        print("=" * 70)
        print("🚀 REGIME-ADAPTIVE MULTI-STRATEGY BACKTEST")
        print("=" * 70)
        print(f"Capital: ${self.initial_capital}")
        print(f"Period: {days} days")
        print(f"Coins: {len(coins)}")
        print(f"Target: 1% daily return")
        print("=" * 70)
        
        all_results = []
        
        for symbol in coins:
            print(f"\n📊 Testing {symbol}...", end=" ")
            result = self.backtest_coin(symbol, days)
            all_results.append(result)
            
            if 'error' in result:
                print(f"❌ {result['error']}")
            else:
                emoji = "✅" if result['pnl_pct'] > 0 else "❌"
                print(f"{emoji} {result['pnl_pct']:+.1f}% | WR: {result['win_rate']:.0f}% | {result['total_trades']} trades")
                print(f"      Best: {result['best_strategy']} in {result['best_regime']} regime")
        
        # Summary
        print("\n" + "=" * 70)
        print("📈 PORTFOLIO SUMMARY")
        print("=" * 70)
        
        valid_results = [r for r in all_results if 'error' not in r and r['total_trades'] > 0]
        profitable = [r for r in valid_results if r['pnl_pct'] > 0]
        
        if valid_results:
            total_pnl = sum(r['pnl_pct'] for r in valid_results)
            avg_daily = total_pnl / days
            
            print(f"\nProfitable coins: {len(profitable)}/{len(valid_results)}")
            print(f"Total PnL: {total_pnl:+.1f}%")
            print(f"Average daily: {avg_daily:.2f}%")
            print(f"Target: 1.00% daily")
            print(f"Gap: {1.0 - avg_daily:.2f}%/day")
            
            # Best coins
            print("\n🏆 TOP PERFORMERS:")
            sorted_results = sorted(valid_results, key=lambda x: x['pnl_pct'], reverse=True)
            for r in sorted_results[:5]:
                print(f"   {r['symbol']}: {r['pnl_pct']:+.1f}% ({r['daily_return']:.2f}%/day) - {r['best_strategy']} in {r['best_regime']}")
            
            # Strategy performance
            print("\n📊 STRATEGY PERFORMANCE:")
            strat_totals = {}
            for r in valid_results:
                for strat, stats in r['strategy_stats'].items():
                    if strat not in strat_totals:
                        strat_totals[strat] = {'trades': 0, 'wins': 0, 'pnl': 0}
                    strat_totals[strat]['trades'] += stats['trades']
                    strat_totals[strat]['wins'] += stats['wins']
                    strat_totals[strat]['pnl'] += stats['pnl']
            
            for strat, stats in sorted(strat_totals.items(), key=lambda x: x[1]['pnl'], reverse=True):
                if stats['trades'] > 0:
                    wr = stats['wins'] / stats['trades'] * 100
                    print(f"   {strat}: {stats['trades']} trades, {wr:.0f}% WR, ${stats['pnl']:.0f}")
            
            # Regime performance
            print("\n🌊 REGIME PERFORMANCE:")
            regime_totals = {}
            for r in valid_results:
                for regime, stats in r['regime_stats'].items():
                    if regime not in regime_totals:
                        regime_totals[regime] = {'trades': 0, 'wins': 0, 'pnl': 0}
                    regime_totals[regime]['trades'] += stats['trades']
                    regime_totals[regime]['wins'] += stats['wins']
                    regime_totals[regime]['pnl'] += stats['pnl']
            
            for regime, stats in sorted(regime_totals.items(), key=lambda x: x[1]['pnl'], reverse=True):
                if stats['trades'] > 0:
                    wr = stats['wins'] / stats['trades'] * 100
                    print(f"   {regime}: {stats['trades']} trades, {wr:.0f}% WR, ${stats['pnl']:.0f}")
            
            # Final recommendation
            print("\n" + "=" * 70)
            print("💡 RECOMMENDATION TO REACH 1% DAILY:")
            print("=" * 70)
            
            if avg_daily >= 0.8:
                print("✅ Close to target! Fine-tune with:")
            else:
                gap_mult = 1.0 / max(avg_daily, 0.01)
                print(f"⚠️ Need {gap_mult:.1f}x improvement. Suggestions:")
            
            print("""
   1. FOCUS ON TOP PERFORMERS:
      - Trade only coins with >0.5% daily returns
      - Drop underperformers
      
   2. INCREASE LEVERAGE IN LOW-VOL REGIMES:
      - Current: 7x → Try: 10x when ATR < 1.5%
      - More aggressive in calm markets
      
   3. ADD 15M TIMEFRAME FOR SCALPING:
      - More trade opportunities
      - Quick in/out during LOW_VOL
      
   4. COMPOUND GAINS:
      - Reinvest profits
      - Increases effective returns
""")
        
        return all_results


# ============================================================================
# MAIN
# ============================================================================

if __name__ == '__main__':
    # Test coins
    COINS = [
        'BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'ADAUSDT',
        'LINKUSDT', 'AVAXUSDT', 'NEARUSDT', 'APTUSDT',
        'DOGEUSDT', 'XRPUSDT', 'MATICUSDT', 'DOTUSDT',
    ]
    
    backtester = RegimeAdaptiveBacktester(capital=1000)
    results = backtester.run_full_backtest(COINS, days=180)
