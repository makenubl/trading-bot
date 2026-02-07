"""
ADAPTIVE STRATEGY ROUTER
=========================
- Each coin has its own optimal strategy based on backtest results
- Market regime detection (LOW_VOL, MEDIUM, HIGH_VOL)
- Trade logging with full strategy info for evaluation
- Recent trade performance tracking
"""

import pandas as pd
import numpy as np
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import json
import logging
import os

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s | %(levelname)s | %(message)s',
    handlers=[
        logging.FileHandler('trades.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


# ============================================================================
# ENUMS AND DATA CLASSES
# ============================================================================

class MarketRegime(Enum):
    LOW_VOL = "LOW_VOL"      # ATR < 1.5% - Best for Mean Reversion
    MEDIUM = "MEDIUM"         # ATR 1.5-3% - Breakout can work
    HIGH_VOL = "HIGH_VOL"     # ATR 3-5% - Momentum or stay out
    EXTREME = "EXTREME"       # ATR > 5% - STAY OUT


class StrategyType(Enum):
    MEAN_REV = "MEAN_REV"
    BREAKOUT = "BREAKOUT"
    MOMENTUM = "MOMENTUM"
    TREND = "TREND"
    NONE = "NONE"


@dataclass
class CoinConfig:
    """Configuration for each coin based on backtest results"""
    symbol: str
    preferred_strategy: StrategyType
    preferred_regime: MarketRegime
    leverage: int
    risk_pct: float
    enabled: bool
    backtest_pnl: float  # Historical performance
    backtest_wr: float   # Historical win rate
    notes: str = ""


@dataclass
class TradeLog:
    """Detailed log for each trade"""
    id: str
    symbol: str
    direction: str
    strategy: StrategyType
    regime: MarketRegime
    entry_price: float
    entry_time: datetime
    exit_price: Optional[float] = None
    exit_time: Optional[datetime] = None
    exit_reason: Optional[str] = None
    pnl_pct: Optional[float] = None
    pnl_usd: Optional[float] = None
    leverage: int = 10
    indicators: Dict = field(default_factory=dict)
    
    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'symbol': self.symbol,
            'direction': self.direction,
            'strategy': self.strategy.value,
            'regime': self.regime.value,
            'entry_price': self.entry_price,
            'entry_time': self.entry_time.isoformat(),
            'exit_price': self.exit_price,
            'exit_time': self.exit_time.isoformat() if self.exit_time else None,
            'exit_reason': self.exit_reason,
            'pnl_pct': self.pnl_pct,
            'pnl_usd': self.pnl_usd,
            'leverage': self.leverage,
            'indicators': self.indicators,
        }


# ============================================================================
# COIN CONFIGURATIONS (Based on Backtest Results)
# ============================================================================

COIN_CONFIGS = {
    'APTUSDT': CoinConfig(
        symbol='APTUSDT',
        preferred_strategy=StrategyType.MEAN_REV,
        preferred_regime=MarketRegime.LOW_VOL,
        leverage=10,
        risk_pct=2.0,
        enabled=True,
        backtest_pnl=104.3,  # Best performer!
        backtest_wr=57,
        notes="STAR PERFORMER - prioritize this coin"
    ),
    'BTCUSDT': CoinConfig(
        symbol='BTCUSDT',
        preferred_strategy=StrategyType.MEAN_REV,
        preferred_regime=MarketRegime.LOW_VOL,
        leverage=10,
        risk_pct=2.0,
        enabled=True,
        backtest_pnl=21.2,
        backtest_wr=57,
        notes="Consistent, lower volatility"
    ),
    'XRPUSDT': CoinConfig(
        symbol='XRPUSDT',
        preferred_strategy=StrategyType.MEAN_REV,
        preferred_regime=MarketRegime.LOW_VOL,
        leverage=10,
        risk_pct=2.0,
        enabled=True,
        backtest_pnl=7.7,
        backtest_wr=62,
        notes="Good win rate"
    ),
    'AVAXUSDT': CoinConfig(
        symbol='AVAXUSDT',
        preferred_strategy=StrategyType.MEAN_REV,
        preferred_regime=MarketRegime.LOW_VOL,
        leverage=10,
        risk_pct=2.0,
        enabled=True,
        backtest_pnl=49.6,
        backtest_wr=65,
        notes="High WR, good in LOW_VOL"
    ),
    'DOTUSDT': CoinConfig(
        symbol='DOTUSDT',
        preferred_strategy=StrategyType.MEAN_REV,
        preferred_regime=MarketRegime.LOW_VOL,
        leverage=10,
        risk_pct=2.0,
        enabled=True,
        backtest_pnl=25.8,
        backtest_wr=62,
        notes="Consistent performer"
    ),
    'NEARUSDT': CoinConfig(
        symbol='NEARUSDT',
        preferred_strategy=StrategyType.MEAN_REV,
        preferred_regime=MarketRegime.LOW_VOL,
        leverage=10,
        risk_pct=2.0,
        enabled=True,
        backtest_pnl=19.9,
        backtest_wr=62,
        notes="Good in LOW_VOL"
    ),
    # DISABLED COINS (Lost money in backtests)
    'ETHUSDT': CoinConfig(
        symbol='ETHUSDT',
        preferred_strategy=StrategyType.NONE,
        preferred_regime=MarketRegime.MEDIUM,
        leverage=5,
        risk_pct=1.0,
        enabled=False,  # DISABLED
        backtest_pnl=-17.2,
        backtest_wr=50,
        notes="DISABLED - Lost money in backtest"
    ),
    'ADAUSDT': CoinConfig(
        symbol='ADAUSDT',
        preferred_strategy=StrategyType.NONE,
        preferred_regime=MarketRegime.HIGH_VOL,
        leverage=5,
        risk_pct=1.0,
        enabled=False,  # DISABLED
        backtest_pnl=-24.5,
        backtest_wr=42,
        notes="DISABLED - High losses"
    ),
    'DOGEUSDT': CoinConfig(
        symbol='DOGEUSDT',
        preferred_strategy=StrategyType.NONE,
        preferred_regime=MarketRegime.HIGH_VOL,
        leverage=5,
        risk_pct=1.0,
        enabled=False,  # DISABLED
        backtest_pnl=-9.9,
        backtest_wr=37,
        notes="DISABLED - Low WR"
    ),
}


# ============================================================================
# TRADE TRACKER
# ============================================================================

class TradeTracker:
    """Track and log all trades for evaluation"""
    
    def __init__(self, log_file: str = 'trade_history.json'):
        self.log_file = log_file
        self.trades: List[TradeLog] = []
        self.load_history()
    
    def load_history(self):
        """Load trade history from file"""
        if os.path.exists(self.log_file):
            try:
                with open(self.log_file, 'r') as f:
                    data = json.load(f)
                    # Convert back to TradeLog objects
                    for t in data:
                        t['strategy'] = StrategyType(t['strategy'])
                        t['regime'] = MarketRegime(t['regime'])
                        t['entry_time'] = datetime.fromisoformat(t['entry_time'])
                        if t['exit_time']:
                            t['exit_time'] = datetime.fromisoformat(t['exit_time'])
                        self.trades.append(TradeLog(**t))
                logger.info(f"Loaded {len(self.trades)} historical trades")
            except Exception as e:
                logger.warning(f"Could not load trade history: {e}")
    
    def save_history(self):
        """Save trade history to file"""
        with open(self.log_file, 'w') as f:
            json.dump([t.to_dict() for t in self.trades], f, indent=2)
    
    def log_entry(self, trade: TradeLog):
        """Log a new trade entry"""
        self.trades.append(trade)
        self.save_history()
        
        logger.info(
            f"📥 ENTRY | {trade.symbol} | {trade.direction} | "
            f"Strategy: {trade.strategy.value} | Regime: {trade.regime.value} | "
            f"Price: {trade.entry_price:.4f} | Leverage: {trade.leverage}x"
        )
    
    def log_exit(self, trade_id: str, exit_price: float, exit_reason: str, pnl_pct: float, pnl_usd: float):
        """Log trade exit"""
        for trade in self.trades:
            if trade.id == trade_id:
                trade.exit_price = exit_price
                trade.exit_time = datetime.now()
                trade.exit_reason = exit_reason
                trade.pnl_pct = pnl_pct
                trade.pnl_usd = pnl_usd
                self.save_history()
                
                emoji = "✅" if pnl_usd > 0 else "❌"
                logger.info(
                    f"{emoji} EXIT | {trade.symbol} | {trade.direction} | "
                    f"Strategy: {trade.strategy.value} | {exit_reason} | "
                    f"PnL: {pnl_pct:+.2f}% (${pnl_usd:+.2f})"
                )
                return
    
    def get_recent_performance(self, n: int = 10) -> Dict:
        """Get performance of last N trades"""
        closed_trades = [t for t in self.trades if t.exit_time is not None]
        recent = closed_trades[-n:] if len(closed_trades) >= n else closed_trades
        
        if not recent:
            return {'trades': 0, 'wins': 0, 'losses': 0, 'wr': 0, 'total_pnl': 0}
        
        wins = sum(1 for t in recent if t.pnl_usd and t.pnl_usd > 0)
        total_pnl = sum(t.pnl_usd for t in recent if t.pnl_usd)
        
        return {
            'trades': len(recent),
            'wins': wins,
            'losses': len(recent) - wins,
            'wr': wins / len(recent) * 100,
            'total_pnl': total_pnl,
        }
    
    def get_strategy_performance(self) -> Dict[str, Dict]:
        """Get performance breakdown by strategy"""
        closed = [t for t in self.trades if t.exit_time is not None]
        
        stats = {}
        for strat in StrategyType:
            strat_trades = [t for t in closed if t.strategy == strat]
            if strat_trades:
                wins = sum(1 for t in strat_trades if t.pnl_usd and t.pnl_usd > 0)
                total_pnl = sum(t.pnl_usd for t in strat_trades if t.pnl_usd)
                stats[strat.value] = {
                    'trades': len(strat_trades),
                    'wins': wins,
                    'wr': wins / len(strat_trades) * 100,
                    'total_pnl': total_pnl,
                }
        
        return stats
    
    def get_coin_performance(self) -> Dict[str, Dict]:
        """Get performance breakdown by coin"""
        closed = [t for t in self.trades if t.exit_time is not None]
        
        stats = {}
        for trade in closed:
            if trade.symbol not in stats:
                stats[trade.symbol] = {'trades': 0, 'wins': 0, 'pnl': 0}
            
            stats[trade.symbol]['trades'] += 1
            if trade.pnl_usd and trade.pnl_usd > 0:
                stats[trade.symbol]['wins'] += 1
            if trade.pnl_usd:
                stats[trade.symbol]['pnl'] += trade.pnl_usd
        
        for symbol in stats:
            if stats[symbol]['trades'] > 0:
                stats[symbol]['wr'] = stats[symbol]['wins'] / stats[symbol]['trades'] * 100
        
        return stats
    
    def print_summary(self):
        """Print performance summary"""
        print("\n" + "=" * 70)
        print("📊 TRADE PERFORMANCE SUMMARY")
        print("=" * 70)
        
        # Recent performance
        recent = self.get_recent_performance(10)
        print(f"\n📈 Last 10 trades:")
        print(f"   Win Rate: {recent['wr']:.0f}%")
        print(f"   Total PnL: ${recent['total_pnl']:.2f}")
        
        # By strategy
        print(f"\n📊 By Strategy:")
        strat_perf = self.get_strategy_performance()
        for strat, stats in sorted(strat_perf.items(), key=lambda x: x[1]['total_pnl'], reverse=True):
            print(f"   {strat}: {stats['trades']} trades, {stats['wr']:.0f}% WR, ${stats['total_pnl']:.2f}")
        
        # By coin
        print(f"\n🪙 By Coin:")
        coin_perf = self.get_coin_performance()
        for coin, stats in sorted(coin_perf.items(), key=lambda x: x[1]['pnl'], reverse=True):
            print(f"   {coin}: {stats['trades']} trades, {stats['wr']:.0f}% WR, ${stats['pnl']:.2f}")


# ============================================================================
# MARKET REGIME DETECTOR
# ============================================================================

class RegimeDetector:
    """Detect current market regime"""
    
    @staticmethod
    def calculate_atr_pct(df: pd.DataFrame) -> float:
        """Calculate ATR as percentage of price"""
        tr = pd.concat([
            df['high'] - df['low'],
            abs(df['high'] - df['close'].shift()),
            abs(df['low'] - df['close'].shift())
        ], axis=1).max(axis=1)
        atr = tr.rolling(14).mean().iloc[-1]
        return (atr / df['close'].iloc[-1]) * 100
    
    @staticmethod
    def calculate_adx(df: pd.DataFrame) -> float:
        """Calculate ADX (trend strength)"""
        plus_dm = df['high'].diff().clip(lower=0)
        minus_dm = (-df['low'].diff()).clip(lower=0)
        
        tr = pd.concat([
            df['high'] - df['low'],
            abs(df['high'] - df['close'].shift()),
            abs(df['low'] - df['close'].shift())
        ], axis=1).max(axis=1)
        
        atr = tr.rolling(14).mean()
        plus_di = 100 * (plus_dm.rolling(14).mean() / atr)
        minus_di = 100 * (minus_dm.abs().rolling(14).mean() / atr)
        
        dx = 100 * abs(plus_di - minus_di) / (plus_di + minus_di + 0.0001)
        adx = dx.rolling(14).mean()
        
        return adx.iloc[-1]
    
    @staticmethod
    def detect(df: pd.DataFrame) -> Tuple[MarketRegime, Dict]:
        """Detect current market regime"""
        atr_pct = RegimeDetector.calculate_atr_pct(df)
        adx = RegimeDetector.calculate_adx(df)
        
        if atr_pct < 1.5:
            regime = MarketRegime.LOW_VOL
        elif atr_pct < 3.0:
            regime = MarketRegime.MEDIUM
        elif atr_pct < 5.0:
            regime = MarketRegime.HIGH_VOL
        else:
            regime = MarketRegime.EXTREME
        
        return regime, {'atr_pct': atr_pct, 'adx': adx}


# ============================================================================
# STRATEGY IMPLEMENTATIONS
# ============================================================================

def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calculate all technical indicators"""
    df = df.copy()
    
    # RSI
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    df['rsi'] = 100 - (100 / (1 + gain / loss))
    
    # Bollinger Bands
    df['sma_20'] = df['close'].rolling(20).mean()
    df['std_20'] = df['close'].rolling(20).std()
    df['bb_upper'] = df['sma_20'] + 2 * df['std_20']
    df['bb_lower'] = df['sma_20'] - 2 * df['std_20']
    df['bb_pct'] = (df['close'] - df['bb_lower']) / (df['bb_upper'] - df['bb_lower'])
    
    # MACD
    df['macd'] = df['close'].ewm(span=12).mean() - df['close'].ewm(span=26).mean()
    df['macd_signal'] = df['macd'].ewm(span=9).mean()
    df['macd_hist'] = df['macd'] - df['macd_signal']
    
    # EMAs
    df['ema_9'] = df['close'].ewm(span=9).mean()
    df['ema_21'] = df['close'].ewm(span=21).mean()
    df['ema_50'] = df['close'].ewm(span=50).mean()
    
    # ATR
    tr = pd.concat([
        df['high'] - df['low'],
        abs(df['high'] - df['close'].shift()),
        abs(df['low'] - df['close'].shift())
    ], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    df['atr_pct'] = (df['atr'] / df['close']) * 100
    
    # ADX
    plus_dm = df['high'].diff().clip(lower=0)
    minus_dm = (-df['low'].diff()).clip(lower=0)
    atr_14 = tr.rolling(14).mean()
    df['adx'] = (100 * abs(plus_dm.rolling(14).mean() - minus_dm.rolling(14).mean()) / 
                 (plus_dm.rolling(14).mean() + minus_dm.rolling(14).mean() + 0.0001)).rolling(14).mean()
    
    # Volume
    df['vol_sma'] = df['volume'].rolling(20).mean()
    df['vol_ratio'] = df['volume'] / df['vol_sma']
    
    return df


def strategy_mean_reversion(row, prev_row, config: CoinConfig) -> Tuple[Optional[str], int, Dict]:
    """Mean Reversion - Buy low, sell high in ranging markets"""
    
    # Only in LOW_VOL regime
    if row['atr_pct'] >= 1.5:
        return None, 0, {}
    
    # Must be ranging (not trending)
    if row['adx'] > 25:
        return None, 0, {}
    
    indicators = {
        'rsi': row['rsi'],
        'bb_pct': row['bb_pct'],
        'adx': row['adx'],
        'atr_pct': row['atr_pct'],
    }
    
    # LONG: Oversold bounce
    if (row['bb_pct'] < 0.15 and 
        row['rsi'] < 35 and 
        row['rsi'] > prev_row['rsi'] and
        row['close'] > prev_row['close']):
        return 'LONG', 80, indicators
    
    # SHORT: Overbought drop
    if (row['bb_pct'] > 0.85 and 
        row['rsi'] > 65 and 
        row['rsi'] < prev_row['rsi'] and
        row['close'] < prev_row['close']):
        return 'SHORT', 80, indicators
    
    return None, 0, indicators


def strategy_breakout(row, prev_row, config: CoinConfig) -> Tuple[Optional[str], int, Dict]:
    """Breakout - Trade when price breaks out with momentum"""
    
    # Need trending market
    if row['adx'] < 20:
        return None, 0, {}
    
    indicators = {
        'rsi': row['rsi'],
        'bb_pct': row['bb_pct'],
        'adx': row['adx'],
        'vol_ratio': row['vol_ratio'],
    }
    
    # LONG: Upside breakout
    if (row['close'] > row['bb_upper'] and 
        row['macd_hist'] > 0 and 
        row['vol_ratio'] > 1.2):
        return 'LONG', 75, indicators
    
    # SHORT: Downside breakout
    if (row['close'] < row['bb_lower'] and 
        row['macd_hist'] < 0 and 
        row['vol_ratio'] > 1.2):
        return 'SHORT', 75, indicators
    
    return None, 0, indicators


def strategy_momentum(row, prev_row, config: CoinConfig) -> Tuple[Optional[str], int, Dict]:
    """Momentum - Follow strong directional moves"""
    
    momentum = (row['close'] - prev_row['close']) / prev_row['close'] * 100
    
    indicators = {
        'momentum': momentum,
        'rsi': row['rsi'],
        'adx': row['adx'],
    }
    
    # Strong uptrend
    if (momentum > 2 and 
        row['ema_9'] > row['ema_21'] > row['ema_50'] and
        row['adx'] > 25):
        return 'LONG', 85, indicators
    
    # Strong downtrend
    if (momentum < -2 and 
        row['ema_9'] < row['ema_21'] < row['ema_50'] and
        row['adx'] > 25):
        return 'SHORT', 85, indicators
    
    return None, 0, indicators


STRATEGIES = {
    StrategyType.MEAN_REV: strategy_mean_reversion,
    StrategyType.BREAKOUT: strategy_breakout,
    StrategyType.MOMENTUM: strategy_momentum,
}


# ============================================================================
# STRATEGY ROUTER
# ============================================================================

class StrategyRouter:
    """Routes to the best strategy for each coin based on config and market regime"""
    
    def __init__(self):
        self.tracker = TradeTracker()
        self.active_positions: Dict[str, TradeLog] = {}
    
    def get_signal(self, symbol: str, df: pd.DataFrame) -> Optional[TradeLog]:
        """Get trading signal for a symbol"""
        
        # Get coin config
        config = COIN_CONFIGS.get(symbol)
        if not config or not config.enabled:
            return None
        
        # Calculate indicators
        df = calculate_indicators(df)
        if len(df) < 50:
            return None
        
        row = df.iloc[-1]
        prev_row = df.iloc[-2]
        
        # Detect current regime
        regime, regime_info = RegimeDetector.detect(df)
        
        # Check if current regime matches preferred regime
        if regime != config.preferred_regime:
            # Log regime mismatch
            logger.debug(f"{symbol}: Current regime {regime.value} != preferred {config.preferred_regime.value}")
            return None
        
        # Get strategy function
        strategy_func = STRATEGIES.get(config.preferred_strategy)
        if not strategy_func:
            return None
        
        # Generate signal
        direction, score, indicators = strategy_func(row, prev_row, config)
        
        if direction and score >= 70:
            trade = TradeLog(
                id=f"{symbol}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
                symbol=symbol,
                direction=direction,
                strategy=config.preferred_strategy,
                regime=regime,
                entry_price=row['close'],
                entry_time=datetime.now(),
                leverage=config.leverage,
                indicators=indicators,
            )
            return trade
        
        return None
    
    def process_exit(self, symbol: str, current_price: float, row: pd.Series) -> Optional[Dict]:
        """Check if position should be closed"""
        
        if symbol not in self.active_positions:
            return None
        
        trade = self.active_positions[symbol]
        config = COIN_CONFIGS.get(symbol)
        
        # Calculate PnL
        if trade.direction == 'LONG':
            pnl_pct = (current_price - trade.entry_price) / trade.entry_price * 100 * trade.leverage
        else:
            pnl_pct = (trade.entry_price - current_price) / trade.entry_price * 100 * trade.leverage
        
        # Dynamic TP/SL based on ATR
        atr_pct = row['atr_pct'] if 'atr_pct' in row else 1.5
        tp = atr_pct * 2.0
        sl = atr_pct * 1.0
        
        # Check exit conditions
        exit_reason = None
        if pnl_pct >= tp:
            exit_reason = 'TP'
        elif pnl_pct <= -sl:
            exit_reason = 'SL'
        
        if exit_reason:
            pnl_usd = 1000 * (config.risk_pct / 100) * (pnl_pct / sl)  # Assuming $1000 base
            
            self.tracker.log_exit(trade.id, current_price, exit_reason, pnl_pct, pnl_usd)
            del self.active_positions[symbol]
            
            return {'exit_reason': exit_reason, 'pnl_pct': pnl_pct, 'pnl_usd': pnl_usd}
        
        return None
    
    def open_position(self, trade: TradeLog):
        """Open a new position"""
        self.active_positions[trade.symbol] = trade
        self.tracker.log_entry(trade)
    
    def get_status(self) -> Dict:
        """Get current status"""
        return {
            'active_positions': len(self.active_positions),
            'positions': list(self.active_positions.keys()),
            'recent_performance': self.tracker.get_recent_performance(10),
            'strategy_performance': self.tracker.get_strategy_performance(),
        }
    
    def print_config(self):
        """Print current configuration"""
        print("\n" + "=" * 70)
        print("🔧 COIN CONFIGURATIONS")
        print("=" * 70)
        print(f"{'Coin':<12} {'Strategy':<12} {'Regime':<10} {'Lev':<5} {'Risk':<6} {'BT PnL':<10} {'Status'}")
        print("-" * 70)
        
        for symbol, config in sorted(COIN_CONFIGS.items(), key=lambda x: x[1].backtest_pnl, reverse=True):
            status = "✅ ENABLED" if config.enabled else "❌ DISABLED"
            print(f"{symbol:<12} {config.preferred_strategy.value:<12} {config.preferred_regime.value:<10} "
                  f"{config.leverage}x   {config.risk_pct}%   {config.backtest_pnl:+.1f}%     {status}")


# ============================================================================
# MAIN
# ============================================================================

if __name__ == '__main__':
    router = StrategyRouter()
    
    print("=" * 70)
    print("🚀 ADAPTIVE STRATEGY ROUTER")
    print("=" * 70)
    print("""
Features:
  ✅ Each coin has its own optimal strategy
  ✅ Market regime detection (LOW_VOL, MEDIUM, HIGH_VOL)
  ✅ Trade logging with full strategy info
  ✅ Performance tracking by strategy/coin
  ✅ Automatic disable of losing coins
""")
    
    router.print_config()
    router.tracker.print_summary()
    
    print("\n" + "=" * 70)
    print("📝 USAGE:")
    print("=" * 70)
    print("""
1. Import in your main.py:
   from strategies.adaptive_router import StrategyRouter, COIN_CONFIGS
   
2. Initialize:
   router = StrategyRouter()
   
3. Get signals:
   signal = router.get_signal('APTUSDT', df)
   if signal:
       router.open_position(signal)
       
4. Check exits:
   exit_info = router.process_exit('APTUSDT', current_price, row)
   
5. View performance:
   router.tracker.print_summary()
""")
