"""Strategy Lab - Data Models"""
import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import List, Dict, Optional
import statistics

@dataclass
class StrategyConfig:
    name: str = "Default Strategy"
    description: str = ""
    strategy_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    min_signal_strength: float = 0.60
    min_signal_strength_volatile: float = 0.50
    rsi_oversold: int = 30
    rsi_overbought: int = 70
    rsi_safety_low: int = 35
    rsi_safety_high: int = 65
    stop_loss_pct: float = 0.8
    take_profit_pct: float = 1.6
    max_open_positions: int = 3
    max_position_size_pct: float = 15.0
    daily_loss_limit_pct: float = 2.0
    trading_pairs: List[str] = field(default_factory=lambda: ['SOLUSDT', 'DOGEUSDT', 'PEPEUSDT', 'SHIBUSDT', 'WIFUSDT', 'FLOKIUSDT'])
    volatile_coins: List[str] = field(default_factory=lambda: ['PEPEUSDT', 'SHIBUSDT', 'WIFUSDT', 'FLOKIUSDT', 'DOGEUSDT'])
    weight_momentum_strong: float = 0.30
    weight_trend: float = 0.20
    weight_rsi_extreme: float = 0.15
    weight_bb: float = 0.10
    weight_macd: float = 0.10
    weight_stoch: float = 0.10
    weight_volume: float = 0.05
    ema_fast: int = 9
    ema_mid: int = 21
    ema_slow: int = 50
    rsi_period: int = 14
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    bb_period: int = 20
    bb_std: float = 2.0
    stoch_k: int = 14
    stoch_d: int = 3
    adx_period: int = 14

    def save(self, filepath: str):
        with open(filepath, 'w') as f:
            json.dump(asdict(self), f, indent=2)

    @classmethod
    def load(cls, filepath: str) -> Optional['StrategyConfig']:
        try:
            with open(filepath, 'r') as f:
                return cls(**json.load(f))
        except: return None

@dataclass
class BacktestResult:
    result_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    strategy_id: str = ""
    strategy_name: str = ""
    run_at: str = field(default_factory=lambda: datetime.now().isoformat())
    start_date: str = ""
    end_date: str = ""
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    total_pnl: float = 0.0
    max_drawdown: float = 0.0
    profit_factor: float = 0.0
    sharpe_ratio: float = 0.0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    trades: List[Dict] = field(default_factory=list)
    equity_curve: List[float] = field(default_factory=list)
    per_symbol_breakdown: Dict[str, Dict] = field(default_factory=dict)

    def save(self, filepath: str):
        with open(filepath, 'w') as f:
            json.dump(asdict(self), f, indent=2)

    @classmethod
    def load(cls, filepath: str) -> Optional['BacktestResult']:
        try:
            with open(filepath, 'r') as f:
                return cls(**json.load(f))
        except: return None

    def calculate_metrics(self):
        if not self.trades: return
        self.total_trades = len(self.trades)
        wins = [t['pnl'] for t in self.trades if t['pnl'] > 0]
        losses = [t['pnl'] for t in self.trades if t['pnl'] <= 0]
        self.winning_trades = len(wins)
        self.losing_trades = len(losses)
        if self.total_trades > 0:
            self.win_rate = (self.winning_trades / self.total_trades) * 100
        self.total_pnl = sum(t['pnl'] for t in self.trades)
        if wins: self.avg_win = sum(wins) / len(wins)
        if losses: self.avg_loss = abs(sum(losses) / len(losses))
        total_wins = sum(wins) if wins else 0
        total_losses = abs(sum(losses)) if losses else 1
        self.profit_factor = total_wins / total_losses if total_losses > 0 else total_wins
        cumulative = 0
        self.equity_curve = []
        for t in self.trades:
            cumulative += t['pnl']
            self.equity_curve.append(round(cumulative, 2))
        peak, max_dd = 0, 0
        for eq in self.equity_curve:
            if eq > peak: peak = eq
            dd = peak - eq
            if dd > max_dd: max_dd = dd
        self.max_drawdown = round(max_dd, 2)
        if len(self.equity_curve) > 1:
            returns = [self.equity_curve[i] - self.equity_curve[i-1] for i in range(1, len(self.equity_curve))]
            if returns:
                mean_r = statistics.mean(returns)
                std_r = statistics.stdev(returns) if len(returns) > 1 else 1
                self.sharpe_ratio = round((mean_r / std_r) * (252 ** 0.5), 2) if std_r > 0 else 0
        symbols = set(t['symbol'] for t in self.trades)
        for symbol in symbols:
            st = [t for t in self.trades if t['symbol'] == symbol]
            sw = [t['pnl'] for t in st if t['pnl'] > 0]
            sl = [t['pnl'] for t in st if t['pnl'] <= 0]
            self.per_symbol_breakdown[symbol] = {
                'trades': len(st), 'wins': len(sw), 'losses': len(sl),
                'win_rate': (len(sw)/len(st)*100) if st else 0,
                'pnl': sum(t['pnl'] for t in st),
                'avg_win': sum(sw)/len(sw) if sw else 0,
                'avg_loss': abs(sum(sl)/len(sl)) if sl else 0
            }
