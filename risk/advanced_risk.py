"""Advanced Risk Management"""
import os
import json
from datetime import datetime
from typing import Dict, Tuple
from dataclasses import dataclass, field

@dataclass
class RiskLimits:
    max_position_pct: float = 0.05
    max_positions: int = 10
    max_leverage: int = 5
    max_daily_loss_pct: float = 0.02
    max_daily_trades: int = 50
    max_weekly_loss_pct: float = 0.05
    max_drawdown_pct: float = 0.10
    drawdown_reduction_threshold: float = 0.05
    min_time_between_trades_sec: int = 60

@dataclass 
class PortfolioState:
    equity: float = 0
    peak_equity: float = 0
    daily_pnl: float = 0
    weekly_pnl: float = 0
    daily_trades: int = 0
    last_trade_time: datetime = None
    positions: Dict = field(default_factory=dict)
    daily_start_equity: float = 0
    weekly_start_equity: float = 0

class AdvancedRiskManager:
    def __init__(self, limits: RiskLimits = None, data_dir: str = 'data'):
        self.limits = limits or RiskLimits()
        self.state = PortfolioState()
        self.data_dir = data_dir
        self._load_state()
    
    def _load_state(self):
        state_file = os.path.join(self.data_dir, 'risk_state.json')
        if os.path.exists(state_file):
            try:
                with open(state_file, 'r') as f:
                    data = json.load(f)
                    self.state.equity = data.get('equity', 0)
                    self.state.peak_equity = data.get('peak_equity', 0)
                    self.state.daily_pnl = data.get('daily_pnl', 0)
            except:
                pass
    
    def _save_state(self):
        os.makedirs(self.data_dir, exist_ok=True)
        state_file = os.path.join(self.data_dir, 'risk_state.json')
        with open(state_file, 'w') as f:
            json.dump({'equity': self.state.equity, 'peak_equity': self.state.peak_equity, 'daily_pnl': self.state.daily_pnl, 'timestamp': datetime.now().isoformat()}, f)
    
    def update_equity(self, equity: float):
        self.state.equity = equity
        self.state.peak_equity = max(self.state.peak_equity, equity)
        self._save_state()
    
    def get_current_drawdown(self) -> float:
        if self.state.peak_equity == 0:
            return 0
        return (self.state.peak_equity - self.state.equity) / self.state.peak_equity
    
    def can_trade(self) -> Tuple[bool, str]:
        if self.state.daily_start_equity > 0:
            daily_loss_pct = -self.state.daily_pnl / self.state.daily_start_equity
            if daily_loss_pct >= self.limits.max_daily_loss_pct:
                return False, f"Daily loss limit: {daily_loss_pct*100:.2f}%"
        drawdown = self.get_current_drawdown()
        if drawdown >= self.limits.max_drawdown_pct:
            return False, f"Max drawdown: {drawdown*100:.2f}%"
        if self.state.daily_trades >= self.limits.max_daily_trades:
            return False, f"Daily trade limit: {self.state.daily_trades}"
        if len(self.state.positions) >= self.limits.max_positions:
            return False, f"Max positions: {len(self.state.positions)}"
        return True, "OK"
    
    def calculate_position_size(self, symbol: str, entry_price: float, stop_loss_pct: float, leverage: int = None) -> Tuple[float, Dict]:
        max_position_value = self.state.equity * self.limits.max_position_pct
        drawdown = self.get_current_drawdown()
        if drawdown >= self.limits.drawdown_reduction_threshold:
            dd_factor = max(0.25, 1 - (drawdown - self.limits.drawdown_reduction_threshold) / (self.limits.max_drawdown_pct - self.limits.drawdown_reduction_threshold))
            max_position_value *= dd_factor
        risk_amount = self.state.equity * 0.01
        risk_based_value = risk_amount / stop_loss_pct
        position_value = min(max_position_value, risk_based_value)
        leverage = min(leverage or 1, self.limits.max_leverage)
        position_value *= leverage
        quantity = position_value / entry_price
        return quantity, {'position_value': position_value, 'leverage': leverage, 'quantity': quantity}
    
    def register_trade(self, pnl: float):
        self.state.daily_pnl += pnl
        self.state.weekly_pnl += pnl
        self.state.daily_trades += 1
        self.state.last_trade_time = datetime.now()
        self._save_state()
    
    def get_risk_status(self) -> Dict:
        drawdown = self.get_current_drawdown()
        can_trade, reason = self.can_trade()
        return {'can_trade': can_trade, 'reason': reason, 'equity': self.state.equity, 'peak_equity': self.state.peak_equity, 'current_drawdown_pct': drawdown * 100, 'max_drawdown_limit_pct': self.limits.max_drawdown_pct * 100, 'daily_pnl': self.state.daily_pnl, 'daily_trades': self.state.daily_trades, 'open_positions': len(self.state.positions), 'max_positions': self.limits.max_positions}
    
    def get_risk_report(self) -> str:
        status = self.get_risk_status()
        lines = ["="*50, "🛡️ RISK STATUS", "="*50]
        lines.append("✅ TRADING ENABLED" if status['can_trade'] else f"🚫 TRADING DISABLED: {status['reason']}")
        lines.append(f"   Equity:     ${status['equity']:,.2f}")
        lines.append(f"   Drawdown:   {status['current_drawdown_pct']:.2f}%")
        lines.append(f"   Daily P&L:  ${status['daily_pnl']:,.2f}")
        return "\n".join(lines)

class CircuitBreaker:
    def __init__(self, risk_manager: AdvancedRiskManager):
        self.risk_manager = risk_manager
        self.triggered = False
        self.trigger_reason = None
    
    def check_and_trigger(self) -> bool:
        status = self.risk_manager.get_risk_status()
        if status['current_drawdown_pct'] > 15:
            self._trigger("Catastrophic drawdown > 15%")
            return True
        return False
    
    def _trigger(self, reason: str):
        self.triggered = True
        self.trigger_reason = reason
        print(f"\n🚨 CIRCUIT BREAKER: {reason}")
