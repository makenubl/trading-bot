"""Backtesting Engine"""
import numpy as np
import pandas as pd
from typing import Dict, List
from dataclasses import dataclass
from backtesting.metrics import PerformanceMetrics, TradeResult

@dataclass
class Position:
    symbol: str
    side: str
    quantity: float
    entry_price: float
    entry_time: pd.Timestamp
    stop_loss: float = 0
    take_profit: float = 0

class BacktestEngine:
    def __init__(self, initial_capital: float = 10000, commission_rate: float = 0.0004, slippage_bps: float = 2, max_positions: int = 5, position_size_pct: float = 0.1, leverage: int = 1):
        self.initial_capital = initial_capital
        self.commission_rate = commission_rate
        self.slippage_bps = slippage_bps / 10000
        self.max_positions = max_positions
        self.position_size_pct = position_size_pct
        self.leverage = leverage
        self.equity = initial_capital
        self.cash = initial_capital
        self.positions: Dict[str, Position] = {}
        self.metrics = PerformanceMetrics(initial_capital)
        self.trade_log: List[Dict] = []
    
    def reset(self):
        self.equity = self.initial_capital
        self.cash = self.initial_capital
        self.positions.clear()
        self.metrics = PerformanceMetrics(self.initial_capital)
        self.trade_log.clear()
    
    def run(self, data: Dict[str, pd.DataFrame], strategy, verbose: bool = True) -> Dict:
        self.reset()
        all_timestamps = set()
        for df in data.values():
            all_timestamps.update(df['timestamp'].tolist())
        timestamps = sorted(all_timestamps)
        
        if verbose:
            print(f"  Running backtest over {len(timestamps)} periods...")
        
        for i, ts in enumerate(timestamps):
            current_prices = {}
            for symbol, df in data.items():
                row = df[df['timestamp'] == ts]
                if len(row) > 0:
                    current_prices[symbol] = row.iloc[0]['close']
            
            self._check_stops(current_prices, ts)
            
            for symbol, df in data.items():
                if symbol in current_prices:
                    idx = df[df['timestamp'] == ts].index
                    if len(idx) > 0:
                        idx = idx[0]
                        if idx >= strategy.min_data_points:
                            history = df.iloc[:idx+1].copy()
                            signal = strategy.generate_signal(history, symbol)
                            self._process_signal(signal, current_prices, ts)
            
            self._update_equity(current_prices)
            self.metrics.update_equity(self.equity, ts)
            
            if verbose and i % 500 == 0:
                print(f"    Progress: {i}/{len(timestamps)} | Equity: ${self.equity:,.2f}")
        
        for symbol in list(self.positions.keys()):
            if symbol in current_prices:
                self._close_position(symbol, current_prices[symbol], timestamps[-1], "End of backtest")
        
        results = self.metrics.calculate_all()
        results['trade_log'] = self.trade_log
        return results
    
    def _process_signal(self, signal, prices: Dict[str, float], timestamp: pd.Timestamp):
        if signal is None or signal.type.value == 'none':
            return
        symbol = signal.symbol
        if symbol in self.positions:
            pos = self.positions[symbol]
            if signal.type.value == 'exit' or (pos.side == 'LONG' and signal.type.value == 'short') or (pos.side == 'SHORT' and signal.type.value == 'long'):
                if symbol in prices:
                    self._close_position(symbol, prices[symbol], timestamp, f"Signal: {signal.type.value}")
                    return
        if signal.type.value in ['long', 'short'] and symbol not in self.positions:
            if len(self.positions) >= self.max_positions or signal.confidence < 0.5:
                return
            if symbol in prices:
                self._open_position(signal, prices[symbol], timestamp)
    
    def _open_position(self, signal, price: float, timestamp: pd.Timestamp):
        slippage = price * self.slippage_bps
        entry_price = price + slippage if signal.type.value == 'long' else price - slippage
        side = 'LONG' if signal.type.value == 'long' else 'SHORT'
        position_value = self.equity * self.position_size_pct * self.leverage
        quantity = position_value / entry_price
        commission = position_value * self.commission_rate
        margin_required = position_value / self.leverage
        if margin_required + commission > self.cash:
            return
        self.cash -= margin_required + commission
        self.positions[signal.symbol] = Position(symbol=signal.symbol, side=side, quantity=quantity, entry_price=entry_price, entry_time=timestamp, stop_loss=signal.stop_loss, take_profit=signal.take_profit)
        self.trade_log.append({'action': 'OPEN', 'symbol': signal.symbol, 'side': side, 'price': entry_price, 'quantity': quantity, 'timestamp': timestamp, 'commission': commission})
    
    def _close_position(self, symbol: str, price: float, timestamp: pd.Timestamp, reason: str = ""):
        if symbol not in self.positions:
            return
        pos = self.positions[symbol]
        slippage = price * self.slippage_bps
        exit_price = price - slippage if pos.side == 'LONG' else price + slippage
        pnl = (exit_price - pos.entry_price) * pos.quantity * self.leverage if pos.side == 'LONG' else (pos.entry_price - exit_price) * pos.quantity * self.leverage
        commission = pos.quantity * exit_price * self.commission_rate
        pnl -= commission
        margin_released = pos.quantity * pos.entry_price / self.leverage
        self.cash += margin_released + pnl
        pnl_pct = pnl / (pos.quantity * pos.entry_price) * 100
        duration = (timestamp - pos.entry_time).total_seconds() / 3600 if pos.entry_time else 0
        self.metrics.add_trade(TradeResult(symbol=symbol, side=pos.side, entry_price=pos.entry_price, exit_price=exit_price, quantity=pos.quantity, pnl=pnl, pnl_pct=pnl_pct, entry_time=pos.entry_time, exit_time=timestamp, duration_hours=duration, commission=commission))
        self.trade_log.append({'action': 'CLOSE', 'symbol': symbol, 'side': pos.side, 'entry_price': pos.entry_price, 'exit_price': exit_price, 'pnl': pnl, 'pnl_pct': pnl_pct, 'timestamp': timestamp, 'reason': reason})
        del self.positions[symbol]
    
    def _check_stops(self, prices: Dict[str, float], timestamp: pd.Timestamp):
        for symbol in list(self.positions.keys()):
            if symbol not in prices:
                continue
            pos = self.positions[symbol]
            price = prices[symbol]
            if pos.side == 'LONG':
                if pos.stop_loss > 0 and price <= pos.stop_loss:
                    self._close_position(symbol, pos.stop_loss, timestamp, "Stop loss")
                elif pos.take_profit > 0 and price >= pos.take_profit:
                    self._close_position(symbol, pos.take_profit, timestamp, "Take profit")
            else:
                if pos.stop_loss > 0 and price >= pos.stop_loss:
                    self._close_position(symbol, pos.stop_loss, timestamp, "Stop loss")
                elif pos.take_profit > 0 and price <= pos.take_profit:
                    self._close_position(symbol, pos.take_profit, timestamp, "Take profit")
    
    def _update_equity(self, prices: Dict[str, float]):
        unrealized_pnl = 0
        for symbol, pos in self.positions.items():
            if symbol in prices:
                price = prices[symbol]
                if pos.side == 'LONG':
                    unrealized_pnl += (price - pos.entry_price) * pos.quantity * self.leverage
                else:
                    unrealized_pnl += (pos.entry_price - price) * pos.quantity * self.leverage
        self.equity = self.cash + unrealized_pnl
    
    def get_summary(self) -> str:
        return self.metrics.get_summary_string()
