"""Paper Trading Engine"""
import os
import json
import time
import random
from datetime import datetime
from typing import Dict, List, Tuple
from dataclasses import dataclass
from enum import Enum

class OrderSide(Enum):
    BUY = "BUY"
    SELL = "SELL"

@dataclass
class PaperPosition:
    symbol: str
    side: str
    quantity: float
    entry_price: float
    current_price: float = 0
    unrealized_pnl: float = 0
    entry_time: datetime = None
    leverage: int = 1

class PaperTradingEngine:
    def __init__(self, initial_balance: float = 10000, leverage: int = 5, data_dir: str = 'data'):
        self.data_dir = data_dir
        self.initial_balance = initial_balance
        self.default_leverage = leverage
        self.balance = initial_balance
        self.available_balance = initial_balance
        self.positions: Dict[str, PaperPosition] = {}
        self.trade_history: List[Dict] = []
        self.commission_rate = 0.0004
        self.slippage_bps = 2
        self._order_counter = 0
        self._load_state()
    
    def _load_state(self):
        state_file = os.path.join(self.data_dir, 'paper_trading_state.json')
        if os.path.exists(state_file):
            try:
                with open(state_file, 'r') as f:
                    data = json.load(f)
                    self.balance = data.get('balance', self.initial_balance)
                    self.available_balance = data.get('available_balance', self.balance)
                    self.trade_history = data.get('trade_history', [])
            except:
                pass
    
    def _save_state(self):
        os.makedirs(self.data_dir, exist_ok=True)
        state_file = os.path.join(self.data_dir, 'paper_trading_state.json')
        with open(state_file, 'w') as f:
            json.dump({'balance': self.balance, 'available_balance': self.available_balance, 'trade_history': self.trade_history[-1000:]}, f)
    
    def _apply_slippage(self, price: float, side: OrderSide) -> float:
        slippage_factor = self.slippage_bps / 10000
        return price * (1 + slippage_factor) if side == OrderSide.BUY else price * (1 - slippage_factor)
    
    def place_market_order(self, symbol: str, side: str, quantity: float, current_price: float, leverage: int = None) -> Tuple[bool, str, Dict]:
        side_enum = OrderSide(side.upper())
        leverage = leverage or self.default_leverage
        fill_price = self._apply_slippage(current_price, side_enum)
        position_value = quantity * fill_price
        required_margin = position_value / leverage
        commission = position_value * self.commission_rate
        
        if symbol in self.positions:
            existing = self.positions[symbol]
            if (existing.side == "LONG" and side_enum == OrderSide.SELL) or (existing.side == "SHORT" and side_enum == OrderSide.BUY):
                return self.close_position(symbol, current_price)
        
        if required_margin + commission > self.available_balance:
            return False, f"Insufficient margin", {}
        
        position_side = "LONG" if side_enum == OrderSide.BUY else "SHORT"
        self.positions[symbol] = PaperPosition(symbol=symbol, side=position_side, quantity=quantity, entry_price=fill_price, leverage=leverage, entry_time=datetime.now())
        self.available_balance -= (required_margin + commission)
        self._save_state()
        return True, f"Order filled at ${fill_price:.4f}", {'fill_price': fill_price, 'commission': commission}
    
    def close_position(self, symbol: str, current_price: float) -> Tuple[bool, str, Dict]:
        if symbol not in self.positions:
            return False, f"No position for {symbol}", {}
        position = self.positions[symbol]
        side = OrderSide.SELL if position.side == "LONG" else OrderSide.BUY
        exit_price = self._apply_slippage(current_price, side)
        commission = position.quantity * exit_price * self.commission_rate
        if position.side == "LONG":
            pnl = (exit_price - position.entry_price) * position.quantity * position.leverage
        else:
            pnl = (position.entry_price - exit_price) * position.quantity * position.leverage
        pnl -= commission
        margin_released = (position.quantity * position.entry_price) / position.leverage
        self.balance += pnl
        self.available_balance += margin_released + pnl
        self.trade_history.append({'symbol': symbol, 'side': position.side, 'entry_price': position.entry_price, 'exit_price': exit_price, 'quantity': position.quantity, 'pnl': pnl, 'exit_time': datetime.now().isoformat()})
        del self.positions[symbol]
        self._save_state()
        return True, f"Position closed, PnL: ${pnl:.2f}", {'pnl': pnl, 'exit_price': exit_price}
    
    def get_account_summary(self) -> Dict:
        total_unrealized_pnl = sum(p.unrealized_pnl for p in self.positions.values())
        return {'balance': self.balance, 'available_balance': self.available_balance, 'equity': self.balance + total_unrealized_pnl, 'unrealized_pnl': total_unrealized_pnl, 'open_positions': len(self.positions), 'total_trades': len(self.trade_history), 'initial_balance': self.initial_balance}
    
    def get_positions(self) -> List[Dict]:
        return [{'symbol': p.symbol, 'side': p.side, 'quantity': p.quantity, 'entry_price': p.entry_price, 'current_price': p.current_price, 'unrealized_pnl': p.unrealized_pnl, 'leverage': p.leverage} for p in self.positions.values()]
    
    def get_trade_history(self, limit: int = 100) -> List[Dict]:
        return self.trade_history[-limit:]
    
    def get_performance_metrics(self) -> Dict:
        if not self.trade_history:
            return {'total_trades': 0, 'win_rate': 0, 'profit_factor': 0, 'avg_pnl': 0, 'total_pnl': 0}
        pnls = [t['pnl'] for t in self.trade_history]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p < 0]
        total_wins = sum(wins) if wins else 0
        total_losses = abs(sum(losses)) if losses else 0
        return {'total_trades': len(self.trade_history), 'winning_trades': len(wins), 'losing_trades': len(losses), 'win_rate': len(wins) / len(self.trade_history) * 100 if self.trade_history else 0, 'profit_factor': total_wins / total_losses if total_losses > 0 else float('inf'), 'avg_pnl': sum(pnls) / len(pnls) if pnls else 0, 'total_pnl': sum(pnls)}
    
    def reset(self, initial_balance: float = None):
        self.balance = initial_balance or self.initial_balance
        self.available_balance = self.balance
        self.positions.clear()
        self.trade_history.clear()
        self._save_state()
