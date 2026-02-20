"""
Risk Management Module
"""
from dataclasses import dataclass, field
from datetime import datetime, date
from typing import Dict, Optional, List
import json
import os

from config import settings
from strategies import TradingSignal, SignalType
from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class DailyStats:
    """Track daily trading statistics"""
    date: date
    starting_balance: float
    current_balance: float
    realized_pnl: float = 0.0
    trades_count: int = 0
    wins: int = 0
    losses: int = 0
    max_drawdown: float = 0.0
    peak_balance: float = 0.0
    
    @property
    def pnl_pct(self) -> float:
        if self.starting_balance == 0:
            return 0.0
        return ((self.current_balance - self.starting_balance) / self.starting_balance) * 100
    
    @property
    def win_rate(self) -> float:
        if self.trades_count == 0:
            return 0.0
        return (self.wins / self.trades_count) * 100


# Correlated pairs - avoid holding multiple from same group
CORRELATED_GROUPS = [
    ['BTCUSDT', 'ETHUSDT'],
    ['SOLUSDT', 'AVAXUSDT', 'NEARUSDT', 'APTUSDT'],
    ['DOGEUSDT', '1000PEPEUSDT', 'WIFUSDT', '1000SHIBUSDT'],
]

class RiskManager:
    """Manages trading risk and position sizing"""
    
    def __init__(self, starting_capital: float):
        self.starting_capital = starting_capital
        self.current_capital = starting_capital
        
        # Daily tracking
        self.daily_stats = DailyStats(
            date=date.today(),
            starting_balance=starting_capital,
            current_balance=starting_capital,
            peak_balance=starting_capital
        )
        
        # Position tracking
        self.open_positions: Dict[str, dict] = {}
        self.trade_history: List[dict] = []
        self.daily_symbol_trades: Dict[str, int] = {}
        
        # Cooldown tracking
        self.last_trade_time: Dict[str, datetime] = {}
        
        # State persistence
        self.state_file = "data/risk_state.json"
        self._load_state()
        
        logger.info(f"Risk Manager initialized with ${starting_capital} capital")
    
    def _load_state(self):
        """Load saved state from file"""
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, 'r') as f:
                    state = json.load(f)
                    # Restore state
                    self.current_capital = state.get('current_capital', self.starting_capital)
                    self.trade_history = state.get('trade_history', [])
                    
                    # v3.1.0: Restore daily trades count if same day (persists across restarts)
                    saved_date = state.get('daily_stats_date', '')
                    today_str = date.today().isoformat()
                    if saved_date == today_str:
                        self.daily_stats.trades_count = state.get('daily_trades_count', 0)
                        self.daily_stats.wins = state.get('daily_wins', 0)
                        self.daily_stats.losses = state.get('daily_losses', 0)
                        self.daily_stats.realized_pnl = state.get('daily_realized_pnl', 0.0)
                        self.daily_symbol_trades = state.get('daily_symbol_trades', {}) or {}
                        logger.info(f"Restored daily stats: {self.daily_stats.trades_count} trades today (persisted)")
                    else:
                        self.daily_symbol_trades = {}
                        logger.info(f"New day detected (saved={saved_date}, today={today_str}), daily stats reset")
                    
                    logger.info(f"Loaded risk state: ${self.current_capital:.2f}")
            except Exception as e:
                logger.error(f"Error loading risk state: {e}")
    
    def _save_state(self):
        """Save current state to file"""
        try:
            os.makedirs(os.path.dirname(self.state_file), exist_ok=True)
            state = {
                'current_capital': self.current_capital,
                'trade_history': self.trade_history[-100:],  # Keep last 100 trades
                'last_updated': datetime.now().isoformat(),
                # v3.1.0: Persist daily stats so trades_count survives restarts
                'daily_stats_date': self.daily_stats.date.isoformat(),
                'daily_trades_count': self.daily_stats.trades_count,
                'daily_wins': self.daily_stats.wins,
                'daily_losses': self.daily_stats.losses,
                'daily_realized_pnl': self.daily_stats.realized_pnl,
                'daily_symbol_trades': self.daily_symbol_trades,
            }
            with open(self.state_file, 'w') as f:
                json.dump(state, f, indent=2)
        except Exception as e:
            logger.error(f"Error saving risk state: {e}")
    
    def reset_daily_stats(self):
        """Reset daily statistics (call at start of each day)"""
        self.daily_stats = DailyStats(
            date=date.today(),
            starting_balance=self.current_capital,
            current_balance=self.current_capital,
            peak_balance=self.current_capital
        )
        self.daily_symbol_trades = {}
        logger.info(f"Daily stats reset. Starting balance: ${self.current_capital:.2f}")
    
    def update_capital(self, new_balance: float):
        """Update current capital from exchange balance"""
        self.current_capital = new_balance
        self.daily_stats.current_balance = new_balance
        
        # Update peak for drawdown calculation
        if new_balance > self.daily_stats.peak_balance:
            self.daily_stats.peak_balance = new_balance
        
        # Calculate drawdown
        if self.daily_stats.peak_balance > 0:
            drawdown = ((self.daily_stats.peak_balance - new_balance) / self.daily_stats.peak_balance) * 100
            self.daily_stats.max_drawdown = max(self.daily_stats.max_drawdown, drawdown)
        
        self._save_state()
    
    # =========================================================================
    # RISK CHECKS
    # =========================================================================
    
    def can_trade(self) -> tuple[bool, str]:
        """
        Check if trading is allowed based on risk limits
        
        Returns:
            (can_trade: bool, reason: str)
        """
        # Check daily loss limit
        if self.daily_stats.pnl_pct <= -settings.DAILY_LOSS_LIMIT_PCT:
            return False, f"Daily loss limit reached ({self.daily_stats.pnl_pct:.2f}%)"
        
        # Check max open positions
        if len(self.open_positions) >= settings.MAX_OPEN_POSITIONS:
            return False, f"Max open positions reached ({len(self.open_positions)})"
        
        # Check max daily trades (disabled when <= 0)
        max_daily = int(getattr(settings, 'MAX_DAILY_TRADES', 0))
        if max_daily > 0 and self.daily_stats.trades_count >= max_daily:
            return False, f"Max daily trades reached ({self.daily_stats.trades_count}/{max_daily})"
        
        # Check bad trading hours (skip hours with <35% historical win rate)
        if getattr(settings, 'TRADING_HOURS_ENABLED', False):
            from datetime import timezone
            current_hour = datetime.now(timezone.utc).hour  # Proper UTC
            bad_hours = getattr(settings, 'BAD_TRADING_HOURS', [])
            if current_hour in bad_hours:
                return False, f"Bad trading hour ({current_hour:02d}:00 UTC has low win rate)"
        
        # Check bad trading days (Mon/Wed structurally unprofitable)
        if getattr(settings, 'TRADING_DAYS_ENABLED', False):
            from datetime import timezone
            current_weekday = datetime.now(timezone.utc).weekday()  # 0=Mon, 6=Sun
            bad_days = getattr(settings, 'BAD_TRADING_DAYS', [])
            if current_weekday in bad_days:
                day_names = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
                return False, f"Bad trading day ({day_names[current_weekday]} has low win rate)"
        
        return True, "OK"
    
    def can_open_position(self, symbol: str) -> tuple[bool, str]:
        """
        Check if we can open a position for a specific symbol
        
        Returns:
            (can_open: bool, reason: str)
        """
        # Check general trading permission
        can_trade, reason = self.can_trade()
        if not can_trade:
            return False, reason
        
        # Check if already have position in this symbol
        if symbol in self.open_positions:
            return False, f"Already have open position in {symbol}"
        
        # Check correlation limits - max 1 coin per correlated group
        for group in CORRELATED_GROUPS:
            if symbol in group:
                for existing_symbol in self.open_positions.keys():
                    if existing_symbol in group:
                        return False, f"Already holding correlated coin {existing_symbol} (same group as {symbol})"
        
        # Check cooldown
        if symbol in self.last_trade_time:
            time_since_last = (datetime.now() - self.last_trade_time[symbol]).total_seconds() / 60
            if time_since_last < settings.TRADE_COOLDOWN_MINUTES:
                remaining = settings.TRADE_COOLDOWN_MINUTES - time_since_last
                return False, f"Cooldown active for {symbol} ({remaining:.1f} min remaining)"

        # Per-symbol daily cap (profile parity)
        max_symbol_daily = int(getattr(settings, 'MAX_TRADES_PER_SYMBOL_PER_DAY', 0))
        if max_symbol_daily > 0:
            current_symbol_trades = int(self.daily_symbol_trades.get(symbol, 0))
            if current_symbol_trades >= max_symbol_daily:
                return False, f"Max daily trades reached for {symbol} ({current_symbol_trades}/{max_symbol_daily})"
        
        return True, "OK"
    
    # =========================================================================
    # POSITION SIZING
    # =========================================================================
    
    def calculate_position_size(
        self,
        signal: TradingSignal,
        leverage: int = None
    ) -> dict:
        """
        Calculate position size based on risk parameters
        
        Uses ATR-based position sizing:
        Position Size = (Capital * Risk%) / (ATR * Multiplier)
        
        Returns:
            dict with 'quantity', 'notional_value', 'risk_amount', etc.
        """
        leverage = leverage or settings.LEVERAGE
        entry_price = signal.entry_price
        stop_loss = signal.stop_loss
        
        # Calculate risk amount (in USDT)
        risk_pct = settings.RISK_PER_TRADE / 100
        risk_amount = self.current_capital * risk_pct
        
        # Calculate stop distance
        stop_distance = abs(entry_price - stop_loss)
        stop_distance_pct = (stop_distance / entry_price) * 100
        
        # Calculate position size based on stop distance
        # Position size = Risk Amount / Stop Distance
        if stop_distance > 0:
            position_value = risk_amount / (stop_distance / entry_price)
        else:
            # Fallback: use default stop loss percentage
            position_value = risk_amount / (settings.DEFAULT_STOP_LOSS_PCT / 100)
        
        # Apply leverage
        margin_required = position_value / leverage
        
        # Cap at max position size
        max_position_value = self.current_capital * (settings.MAX_POSITION_SIZE_PCT / 100) * leverage
        position_value = min(position_value, max_position_value)
        
        # Calculate quantity
        quantity = position_value / entry_price
        
        # Ensure we have enough margin
        available_margin = self.current_capital - self._get_used_margin()
        if margin_required > available_margin:
            # Reduce position size to fit available margin
            margin_required = available_margin * 0.9  # Use 90% of available
            position_value = margin_required * leverage
            quantity = position_value / entry_price
        
        return {
            'quantity': quantity,
            'notional_value': position_value,
            'margin_required': position_value / leverage,
            'risk_amount': risk_amount,
            'stop_distance_pct': stop_distance_pct,
            'leverage': leverage,
            'entry_price': entry_price,
            'stop_loss': stop_loss,
            'take_profit': signal.take_profit,
        }
    
    def _get_used_margin(self) -> float:
        """Calculate total margin used by open positions"""
        total = 0.0
        for pos in self.open_positions.values():
            total += pos.get('margin_used', 0)
        return total
    
    # =========================================================================
    # POSITION TRACKING
    # =========================================================================
    
    def register_position(
        self,
        symbol: str,
        side: str,
        quantity: float,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        margin_used: float,
        take_profit_2: float = 0.0,
        trailing_activation: float = 0.0,
    ):
        """Register a new open position"""
        self.open_positions[symbol] = {
            'side': side,
            'quantity': quantity,
            'entry_price': entry_price,
            'stop_loss': stop_loss,
            'take_profit': take_profit,
            'take_profit_2': take_profit_2,          # v4.0.0: TP1 (partial close target)
            'trailing_activation': trailing_activation,  # v4.0.0: price to activate trailing
            'tp1_hit': False,                         # v4.0.0: track if TP1 already closed
            'margin_used': margin_used,
            'opened_at': datetime.now().isoformat(),
        }
        
        self.last_trade_time[symbol] = datetime.now()
        self.daily_stats.trades_count += 1
        self.daily_symbol_trades[symbol] = self.daily_symbol_trades.get(symbol, 0) + 1
        
        logger.info(f"Position registered: {side} {quantity} {symbol} @ {entry_price}")
        self._save_state()
    
    def close_position(self, symbol: str, exit_price: float, pnl: float):
        """Record position closure with fee accounting"""
        if symbol not in self.open_positions:
            logger.warning(f"Tried to close unknown position: {symbol}")
            return
        
        position = self.open_positions.pop(symbol)
        
        # Deduct estimated trading fees (taker fee both sides)
        # Binance futures taker fee: 0.04% per side = 0.08% round trip
        notional = position['quantity'] * position['entry_price']
        exit_notional = position['quantity'] * exit_price
        fee_entry = notional * 0.0004   # 0.04% taker fee on entry
        fee_exit = exit_notional * 0.0004  # 0.04% taker fee on exit
        total_fees = fee_entry + fee_exit
        pnl_after_fees = pnl - total_fees
        
        logger.info(f"{symbol}: Raw PnL ${pnl:.4f}, Fees ${total_fees:.4f}, Net PnL ${pnl_after_fees:.4f}")
        
        # Use fee-adjusted PnL for tracking
        self.daily_stats.realized_pnl += pnl_after_fees
        if pnl_after_fees > 0:
            self.daily_stats.wins += 1
        else:
            self.daily_stats.losses += 1
        
        # Record trade with fee breakdown
        trade_record = {
            'symbol': symbol,
            'side': position['side'],
            'entry_price': position['entry_price'],
            'exit_price': exit_price,
            'quantity': position['quantity'],
            'pnl': pnl_after_fees,
            'pnl_raw': pnl,
            'fees': total_fees,
            'pnl_pct': (pnl_after_fees / position['margin_used']) * 100 if position['margin_used'] > 0 else 0,
            'opened_at': position['opened_at'],
            'closed_at': datetime.now().isoformat(),
        }
        self.trade_history.append(trade_record)
        
        logger.info(f"Position closed: {symbol} PnL: ${pnl:.2f}")
        self._save_state()
    
    def get_position(self, symbol: str) -> Optional[dict]:
        """Get open position for symbol"""
        return self.open_positions.get(symbol)

    def get_all_positions(self) -> list[dict]:
        """Get all open positions"""
        return list(self.open_positions.values())
    
    # =========================================================================
    # STOP LOSS / TAKE PROFIT MANAGEMENT
    # =========================================================================
    
    def calculate_dynamic_stop_loss(
        self,
        entry_price: float,
        current_price: float,
        atr: float,
        side: str
    ) -> float:
        """
        Calculate dynamic trailing stop loss
        
        Args:
            entry_price: Original entry price
            current_price: Current market price
            atr: Current ATR value
            side: 'LONG' or 'SHORT'
        
        Returns:
            New stop loss price
        """
        if side == 'LONG':
            # For long: profit = current_price - entry_price
            profit_pct = ((current_price - entry_price) / entry_price) * 100
            
            if profit_pct >= settings.TRAILING_STOP_ACTIVATION_PCT:
                # Activate trailing stop
                trail_distance = atr * 1.5  # Trail by 1.5 ATR
                new_stop = current_price - trail_distance
                return max(entry_price, new_stop)  # Never below entry
            else:
                # Fixed stop
                return entry_price * (1 - settings.DEFAULT_STOP_LOSS_PCT / 100)
        
        else:  # SHORT
            profit_pct = ((entry_price - current_price) / entry_price) * 100
            
            if profit_pct >= settings.TRAILING_STOP_ACTIVATION_PCT:
                trail_distance = atr * 1.5
                new_stop = current_price + trail_distance
                return min(entry_price, new_stop)  # Never above entry
            else:
                return entry_price * (1 + settings.DEFAULT_STOP_LOSS_PCT / 100)
    
    def update_position_stops(self, symbol: str, new_stop: float):
        """Update stop loss for a position"""
        if symbol in self.open_positions:
            self.open_positions[symbol]['stop_loss'] = new_stop
            logger.debug(f"Updated stop loss for {symbol}: {new_stop}")
    
    # =========================================================================
    # REPORTING
    # =========================================================================
    
    def get_daily_report(self) -> dict:
        """Get daily performance report"""
        return {
            'date': self.daily_stats.date.isoformat(),
            'starting_balance': self.daily_stats.starting_balance,
            'current_balance': self.daily_stats.current_balance,
            'pnl': self.daily_stats.realized_pnl,
            'pnl_pct': self.daily_stats.pnl_pct,
            'trades': self.daily_stats.trades_count,
            'wins': self.daily_stats.wins,
            'losses': self.daily_stats.losses,
            'win_rate': self.daily_stats.win_rate,
            'max_drawdown': self.daily_stats.max_drawdown,
            'open_positions': len(self.open_positions),
        }
    
    def get_weekly_stats(self) -> dict:
        """Calculate weekly statistics from trade history"""
        from datetime import timedelta
        
        week_ago = datetime.now() - timedelta(days=7)
        weekly_trades = [
            t for t in self.trade_history
            if datetime.fromisoformat(t['closed_at']) > week_ago
        ]
        
        if not weekly_trades:
            return {
                'trades': 0,
                'total_pnl': 0,
                'wins': 0,
                'losses': 0,
                'win_rate': 0,
            }
        
        total_pnl = sum(t['pnl'] for t in weekly_trades)
        wins = sum(1 for t in weekly_trades if t['pnl'] > 0)
        losses = sum(1 for t in weekly_trades if t['pnl'] <= 0)
        
        return {
            'trades': len(weekly_trades),
            'total_pnl': total_pnl,
            'wins': wins,
            'losses': losses,
            'win_rate': (wins / len(weekly_trades)) * 100 if weekly_trades else 0,
        }
