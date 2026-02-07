"""
Trade Learner Module - Continuous Learning and Optimization
"""
import json
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field, asdict

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class PairStats:
    """Statistics for a trading pair"""
    symbol: str
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    total_pnl: float = 0.0
    avg_win_pnl: float = 0.0
    avg_loss_pnl: float = 0.0
    consecutive_losses: int = 0
    consecutive_wins: int = 0
    last_trade_time: Optional[str] = None
    avg_hold_time_minutes: float = 0.0
    
    @property
    def win_rate(self) -> float:
        if self.total_trades == 0:
            return 50.0
        return (self.wins / self.total_trades) * 100
    
    @property
    def profit_factor(self) -> float:
        if self.losses == 0 or self.avg_loss_pnl == 0:
            return 2.0 if self.wins > 0 else 1.0
        total_wins = self.wins * abs(self.avg_win_pnl)
        total_losses = self.losses * abs(self.avg_loss_pnl)
        return total_wins / total_losses if total_losses > 0 else 2.0


@dataclass
class IndicatorPerformance:
    """Track performance of indicator signals"""
    indicator_name: str
    signal_count: int = 0
    correct_signals: int = 0
    
    @property
    def accuracy(self) -> float:
        if self.signal_count == 0:
            return 50.0
        return (self.correct_signals / self.signal_count) * 100


@dataclass
class TimePerformance:
    """Track performance by time"""
    hour: int
    trades: int = 0
    wins: int = 0
    total_pnl: float = 0.0
    
    @property
    def win_rate(self) -> float:
        if self.trades == 0:
            return 50.0
        return (self.wins / self.trades) * 100


@dataclass
class LearningState:
    """Complete learning state"""
    pair_stats: Dict[str, PairStats] = field(default_factory=dict)
    indicator_stats: Dict[str, IndicatorPerformance] = field(default_factory=dict)
    hourly_stats: Dict[int, TimePerformance] = field(default_factory=dict)
    daily_stats: Dict[str, TimePerformance] = field(default_factory=dict)
    current_signal_threshold: float = 0.65
    current_volatile_threshold: float = 0.55
    total_trades: int = 0
    total_wins: int = 0
    total_pnl: float = 0.0
    current_streak: int = 0
    max_drawdown: float = 0.0
    last_updated: Optional[str] = None
    version: str = "1.0"


class TradeLearner:
    """Continuous Learning System for Trading Bot"""
    
    def __init__(self, state_file: str = "data/learning_state.json"):
        self.state_file = state_file
        self.state = LearningState()
        self._load_state()
        self.min_win_rate = getattr(settings, 'MIN_WIN_RATE_FOR_PAIR', 40)
        self.max_consecutive_losses = getattr(settings, 'MAX_CONSECUTIVE_LOSSES', 3)
        self.min_trades_for_learning = getattr(settings, 'MIN_TRADES_FOR_LEARNING', 10)
        logger.info(f"Trade Learner initialized with {self.state.total_trades} historical trades")
    
    def _load_state(self):
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, 'r') as f:
                    data = json.load(f)
                    self._deserialize_state(data)
            except Exception as e:
                logger.error(f"Error loading learning state: {e}")
    
    def _save_state(self):
        try:
            os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
            data = self._serialize_state()
            with open(self.state_file, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"Error saving learning state: {e}")
    
    def _serialize_state(self) -> dict:
        return {
            'pair_stats': {k: asdict(v) for k, v in self.state.pair_stats.items()},
            'indicator_stats': {k: asdict(v) for k, v in self.state.indicator_stats.items()},
            'hourly_stats': {str(k): asdict(v) for k, v in self.state.hourly_stats.items()},
            'daily_stats': {k: asdict(v) for k, v in self.state.daily_stats.items()},
            'current_signal_threshold': self.state.current_signal_threshold,
            'current_volatile_threshold': self.state.current_volatile_threshold,
            'total_trades': self.state.total_trades,
            'total_wins': self.state.total_wins,
            'total_pnl': self.state.total_pnl,
            'current_streak': self.state.current_streak,
            'max_drawdown': self.state.max_drawdown,
            'last_updated': datetime.now().isoformat(),
            'version': self.state.version,
        }
    
    def _deserialize_state(self, data: dict):
        self.state.pair_stats = {k: PairStats(**v) for k, v in data.get('pair_stats', {}).items()}
        self.state.indicator_stats = {k: IndicatorPerformance(**v) for k, v in data.get('indicator_stats', {}).items()}
        self.state.hourly_stats = {int(k): TimePerformance(**v) for k, v in data.get('hourly_stats', {}).items()}
        self.state.daily_stats = {k: TimePerformance(**v) for k, v in data.get('daily_stats', {}).items()}
        self.state.current_signal_threshold = data.get('current_signal_threshold', 0.65)
        self.state.current_volatile_threshold = data.get('current_volatile_threshold', 0.55)
        self.state.total_trades = data.get('total_trades', 0)
        self.state.total_wins = data.get('total_wins', 0)
        self.state.total_pnl = data.get('total_pnl', 0.0)
        self.state.current_streak = data.get('current_streak', 0)
        self.state.max_drawdown = data.get('max_drawdown', 0.0)
    
    def record_trade(self, symbol: str, side: str, entry_price: float, exit_price: float, 
                     pnl: float, opened_at: str, closed_at: str, 
                     indicators_used: List[str] = None, signal_strength: float = 0.0):
        is_win = pnl > 0
        try:
            open_time = datetime.fromisoformat(opened_at)
            close_time = datetime.fromisoformat(closed_at)
            hold_minutes = (close_time - open_time).total_seconds() / 60
        except:
            open_time = datetime.now()
            hold_minutes = 0
        
        hour = open_time.hour
        day_name = open_time.strftime('%A')
        
        self._update_pair_stats(symbol, pnl, is_win, opened_at, hold_minutes)
        if indicators_used:
            self._update_indicator_stats(indicators_used, is_win)
        self._update_time_stats(hour, day_name, pnl, is_win)
        
        self.state.total_trades += 1
        if is_win:
            self.state.total_wins += 1
            self.state.current_streak = max(1, self.state.current_streak + 1)
        else:
            self.state.current_streak = min(-1, self.state.current_streak - 1)
        self.state.total_pnl += pnl
        
        self._adapt_thresholds()
        self._save_state()
        logger.info(f"Trade recorded: {symbol} {'WIN' if is_win else 'LOSS'} ${pnl:.2f}")
    
    def _update_pair_stats(self, symbol: str, pnl: float, is_win: bool, trade_time: str, hold_minutes: float):
        if symbol not in self.state.pair_stats:
            self.state.pair_stats[symbol] = PairStats(symbol=symbol)
        stats = self.state.pair_stats[symbol]
        stats.total_trades += 1
        stats.total_pnl += pnl
        stats.last_trade_time = trade_time
        if is_win:
            stats.wins += 1
            stats.consecutive_wins += 1
            stats.consecutive_losses = 0
            total_win_pnl = stats.avg_win_pnl * (stats.wins - 1) + pnl
            stats.avg_win_pnl = total_win_pnl / stats.wins
        else:
            stats.losses += 1
            stats.consecutive_losses += 1
            stats.consecutive_wins = 0
            if stats.losses > 0:
                total_loss_pnl = stats.avg_loss_pnl * (stats.losses - 1) + abs(pnl)
                stats.avg_loss_pnl = total_loss_pnl / stats.losses
    
    def _update_indicator_stats(self, indicators: List[str], is_win: bool):
        for indicator in indicators:
            if indicator not in self.state.indicator_stats:
                self.state.indicator_stats[indicator] = IndicatorPerformance(indicator_name=indicator)
            stats = self.state.indicator_stats[indicator]
            stats.signal_count += 1
            if is_win:
                stats.correct_signals += 1
    
    def _update_time_stats(self, hour: int, day_name: str, pnl: float, is_win: bool):
        if hour not in self.state.hourly_stats:
            self.state.hourly_stats[hour] = TimePerformance(hour=hour)
        hourly = self.state.hourly_stats[hour]
        hourly.trades += 1
        hourly.total_pnl += pnl
        if is_win:
            hourly.wins += 1
        
        if day_name not in self.state.daily_stats:
            self.state.daily_stats[day_name] = TimePerformance(hour=0)
        daily = self.state.daily_stats[day_name]
        daily.trades += 1
        daily.total_pnl += pnl
        if is_win:
            daily.wins += 1
    
    def _adapt_thresholds(self):
        if not getattr(settings, 'ADAPTIVE_THRESHOLD_ENABLED', True):
            return
        if self.state.total_trades < self.min_trades_for_learning:
            return
        
        win_rate = self.overall_win_rate
        if win_rate > 60:
            self.state.current_signal_threshold = max(0.55, self.state.current_signal_threshold - 0.02)
            self.state.current_volatile_threshold = max(0.45, self.state.current_volatile_threshold - 0.02)
        elif win_rate < 45:
            self.state.current_signal_threshold = min(0.75, self.state.current_signal_threshold + 0.03)
            self.state.current_volatile_threshold = min(0.65, self.state.current_volatile_threshold + 0.03)
        
        if self.state.current_streak <= -3:
            self.state.current_signal_threshold = min(0.80, self.state.current_signal_threshold + 0.05)
            logger.warning(f"Losing streak! Threshold -> {self.state.current_signal_threshold}")
    
    def get_signal_confidence(self, symbol: str, signal_strength: float, 
                              indicators_triggered: List[str] = None, is_volatile: bool = False) -> Tuple[float, str]:
        confidence = signal_strength
        reasons = []
        
        if symbol in self.state.pair_stats:
            pair_stats = self.state.pair_stats[symbol]
            if pair_stats.consecutive_losses >= self.max_consecutive_losses:
                return 0.0, f"Pair on {pair_stats.consecutive_losses} loss streak - SKIP"
            if pair_stats.total_trades >= 5 and pair_stats.win_rate < self.min_win_rate:
                return 0.0, f"Pair win rate {pair_stats.win_rate:.1f}% < {self.min_win_rate}% - SKIP"
            if pair_stats.total_trades >= 5:
                if pair_stats.win_rate > 60:
                    confidence *= 1.1
                    reasons.append(f"High WR ({pair_stats.win_rate:.0f}%)")
                elif pair_stats.win_rate < 50:
                    confidence *= 0.9
        
        if self.state.current_streak <= -2:
            confidence *= 0.90
            reasons.append(f"On {abs(self.state.current_streak)} loss streak")
        
        confidence = min(1.0, max(0.0, confidence))
        return confidence, "; ".join(reasons) if reasons else "No adjustments"
    
    def should_trade_pair(self, symbol: str) -> Tuple[bool, str]:
        if symbol not in self.state.pair_stats:
            return True, "No history - allow trade"
        stats = self.state.pair_stats[symbol]
        if stats.consecutive_losses >= self.max_consecutive_losses:
            return False, f"On {stats.consecutive_losses} consecutive losses"
        if stats.total_trades >= 5 and stats.win_rate < self.min_win_rate:
            return False, f"Win rate {stats.win_rate:.1f}% < {self.min_win_rate}%"
        return True, "OK"
    
    def get_adaptive_threshold(self, is_volatile: bool = False) -> float:
        if is_volatile:
            return self.state.current_volatile_threshold
        return self.state.current_signal_threshold
    
    @property
    def overall_win_rate(self) -> float:
        if self.state.total_trades == 0:
            return 50.0
        return (self.state.total_wins / self.state.total_trades) * 100
    
    def get_performance_report(self) -> dict:
        pairs_sorted = sorted(self.state.pair_stats.values(), 
                              key=lambda x: x.win_rate if x.total_trades >= 3 else 50, reverse=True)
        return {
            'total_trades': self.state.total_trades,
            'win_rate': self.overall_win_rate,
            'total_pnl': self.state.total_pnl,
            'current_streak': self.state.current_streak,
            'current_threshold': self.state.current_signal_threshold,
            'best_pairs': [p.symbol for p in pairs_sorted[:3] if p.win_rate > 50],
            'worst_pairs': [p.symbol for p in pairs_sorted[-3:] if p.win_rate < 50],
        }


_learner_instance: Optional[TradeLearner] = None

def get_learner() -> TradeLearner:
    global _learner_instance
    if _learner_instance is None:
        _learner_instance = TradeLearner()
    return _learner_instance
