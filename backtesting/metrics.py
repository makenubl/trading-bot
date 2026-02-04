"""Performance Metrics"""
import numpy as np
import pandas as pd
from typing import List, Dict
from dataclasses import dataclass

@dataclass
class TradeResult:
    symbol: str
    side: str
    entry_price: float
    exit_price: float
    quantity: float
    pnl: float
    pnl_pct: float
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    duration_hours: float
    commission: float = 0

class PerformanceMetrics:
    def __init__(self, initial_capital: float = 10000):
        self.initial_capital = initial_capital
        self.trades: List[TradeResult] = []
        self.equity_curve: List[float] = [initial_capital]
        self.timestamps: List[pd.Timestamp] = []
    
    def add_trade(self, trade: TradeResult):
        self.trades.append(trade)
    
    def update_equity(self, equity: float, timestamp: pd.Timestamp = None):
        self.equity_curve.append(equity)
        if timestamp:
            self.timestamps.append(timestamp)
    
    def calculate_all(self) -> Dict:
        if not self.trades:
            return self._empty_metrics()
        pnls = [t.pnl for t in self.trades]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p < 0]
        equity = np.array(self.equity_curve)
        returns = np.diff(equity) / equity[:-1] if len(equity) > 1 else np.array([0])
        return {
            'total_trades': len(self.trades),
            'winning_trades': len(wins),
            'losing_trades': len(losses),
            'win_rate': len(wins) / len(self.trades) * 100 if self.trades else 0,
            'total_pnl': sum(pnls),
            'total_return_pct': (equity[-1] - self.initial_capital) / self.initial_capital * 100 if len(equity) > 0 else 0,
            'avg_pnl': np.mean(pnls) if pnls else 0,
            'avg_win': np.mean(wins) if wins else 0,
            'avg_loss': np.mean(losses) if losses else 0,
            'largest_win': max(pnls) if pnls else 0,
            'largest_loss': min(pnls) if pnls else 0,
            'profit_factor': abs(sum(wins) / sum(losses)) if losses and sum(losses) != 0 else float('inf'),
            'max_drawdown_pct': self._calculate_max_drawdown(equity) * 100,
            'sharpe_ratio': self._calculate_sharpe(returns),
            'sortino_ratio': self._calculate_sortino(returns),
            'calmar_ratio': self._calculate_calmar(equity),
            'final_equity': equity[-1] if len(equity) > 0 else self.initial_capital,
            'peak_equity': max(equity) if len(equity) > 0 else self.initial_capital,
        }
    
    def _empty_metrics(self) -> Dict:
        return {'total_trades': 0, 'winning_trades': 0, 'losing_trades': 0, 'win_rate': 0, 'total_pnl': 0, 'total_return_pct': 0, 'avg_pnl': 0, 'avg_win': 0, 'avg_loss': 0, 'largest_win': 0, 'largest_loss': 0, 'profit_factor': 0, 'max_drawdown_pct': 0, 'sharpe_ratio': 0, 'sortino_ratio': 0, 'calmar_ratio': 0, 'final_equity': self.initial_capital, 'peak_equity': self.initial_capital}
    
    def _calculate_max_drawdown(self, equity: np.ndarray) -> float:
        if len(equity) < 2:
            return 0
        peak = np.maximum.accumulate(equity)
        drawdown = (peak - equity) / peak
        return np.max(drawdown)
    
    def _calculate_sharpe(self, returns: np.ndarray, risk_free_rate: float = 0.02, periods_per_year: float = 8760) -> float:
        if len(returns) < 2 or np.std(returns) == 0:
            return 0
        excess_returns = returns - (risk_free_rate / periods_per_year)
        return np.sqrt(periods_per_year) * np.mean(excess_returns) / np.std(returns)
    
    def _calculate_sortino(self, returns: np.ndarray, risk_free_rate: float = 0.02, periods_per_year: float = 8760) -> float:
        if len(returns) < 2:
            return 0
        excess_returns = returns - (risk_free_rate / periods_per_year)
        downside = returns[returns < 0]
        if len(downside) == 0 or np.std(downside) == 0:
            return float('inf') if np.mean(excess_returns) > 0 else 0
        return np.sqrt(periods_per_year) * np.mean(excess_returns) / np.std(downside)
    
    def _calculate_calmar(self, equity: np.ndarray) -> float:
        if len(equity) < 2:
            return 0
        total_return = (equity[-1] - equity[0]) / equity[0]
        max_dd = self._calculate_max_drawdown(equity)
        if max_dd == 0:
            return float('inf') if total_return > 0 else 0
        return total_return / max_dd
    
    def get_summary_string(self) -> str:
        m = self.calculate_all()
        return f"""
{'='*50}
📊 PERFORMANCE SUMMARY
{'='*50}
Total Trades:     {m['total_trades']}
Win Rate:         {m['win_rate']:.1f}%
Profit Factor:    {m['profit_factor']:.2f}

Total P&L:        ${m['total_pnl']:,.2f}
Total Return:     {m['total_return_pct']:.2f}%
Final Equity:     ${m['final_equity']:,.2f}

Max Drawdown:     {m['max_drawdown_pct']:.2f}%
Sharpe Ratio:     {m['sharpe_ratio']:.2f}
Sortino Ratio:    {m['sortino_ratio']:.2f}
{'='*50}
"""
