"""
Integrated Risk Engine v4.0
============================
Unified risk management combining:
- Volatility-adaptive position sizing
- Regime-aware risk limits
- Correlation filter
- Frequency throttle
- Dynamic trailing stops

Replaces the patchwork of risk checks scattered across modules.
"""
import math
import numpy as np
from typing import Dict, Optional, Tuple, List
from datetime import datetime, timedelta
from collections import defaultdict

from config import settings
from risk.volatility_risk import VolatilityRiskEngine, RiskParameters
from utils.logger import get_logger

logger = get_logger(__name__)


# Correlated pairs — avoid concentrating risk
CORRELATED_GROUPS = [
    ['BTCUSDT', 'ETHUSDT'],
    ['SOLUSDT', 'AVAXUSDT', 'NEARUSDT', 'APTUSDT', 'SUIUSDT'],
    ['DOGEUSDT', '1000PEPEUSDT', 'WIFUSDT', '1000SHIBUSDT', '1000BONKUSDT'],
    ['XRPUSDT', 'ADAUSDT', 'XLMUSDT'],
    ['ARBUSDT', 'OPUSDT', 'MATICUSDT', 'STRKUSDT'],
]


class IntegratedRiskEngine:
    """
    Centralized risk engine for the trading bot.
    
    All risk decisions flow through here:
    - Can we trade at all? (daily limits, drawdown)
    - Should we trade THIS symbol? (quality, correlation)
    - How much? (volatility-scaled sizing)
    - Where are SL/TP? (ATR-adaptive, structure-based)
    - When to exit? (time stops, trailing)
    """
    
    def __init__(self):
        self.vol_risk = VolatilityRiskEngine()
        
        # State tracking
        self._daily_trades: List[dict] = []
        self._daily_pnl: float = 0.0
        self._daily_peak_balance: float = 0.0
        self._consecutive_losses: int = 0
        self._last_trade_times: Dict[str, datetime] = {}
        self._open_symbols: set = set()
        
        # Trade frequency tracking — v6.0: Reduced from 8 → 4 trades/hour
        self._trades_last_hour: List[datetime] = []
        self._max_trades_per_hour: int = 4  # v6.0: was 8. Best-setup-only = fewer trades
        
    def pre_trade_check(
        self,
        symbol: str,
        side: str,
        current_balance: float,
        open_positions: Dict[str, dict],
        regime_state=None,
        quality_score: float = 50.0,
    ) -> Tuple[bool, str]:
        """
        Comprehensive pre-trade risk check.
        
        Returns:
            (approved, reason)
        """
        self._open_symbols = set(open_positions.keys())
        
        # 1. Daily loss limit (absolute USD)
        daily_loss_usd = getattr(settings, 'DAILY_LOSS_LIMIT_USD', 5.0)
        if self._daily_pnl < 0 and abs(self._daily_pnl) >= daily_loss_usd:
            return False, f"Daily USD loss limit (${self._daily_pnl:.2f} / -${daily_loss_usd})"
        
        # 2. Max open positions
        if len(open_positions) >= settings.MAX_OPEN_POSITIONS:
            return False, f"Max positions ({len(open_positions)}/{settings.MAX_OPEN_POSITIONS})"
        
        # 3. Already have this symbol
        if symbol in open_positions:
            return False, f"Already have position in {symbol}"
        
        # 4. Correlation check
        for group in CORRELATED_GROUPS:
            if symbol in group:
                for existing in open_positions:
                    if existing in group:
                        return False, f"Correlated with open position {existing}"
        
        # 5. Cooldown
        if symbol in self._last_trade_times:
            elapsed = (datetime.now() - self._last_trade_times[symbol]).total_seconds() / 60
            cooldown = settings.TRADE_COOLDOWN_MINUTES
            if elapsed < cooldown:
                return False, f"Cooldown ({elapsed:.0f}/{cooldown} min)"
        
        # 6. Trade frequency throttle
        now = datetime.now()
        self._trades_last_hour = [t for t in self._trades_last_hour if (now - t).total_seconds() < 3600]
        if len(self._trades_last_hour) >= self._max_trades_per_hour:
            return False, f"Max trades/hour reached ({self._max_trades_per_hour})"
        
        # 7. Consecutive loss protection — v6.0: Reduced from 5 → 3
        if self._consecutive_losses >= 3:
            # v6.0: After 3 losses, something is wrong — stop and reassess
            return False, f"Consecutive loss protection ({self._consecutive_losses} losses in a row, cooling down)"
        
        # 8. Bad trading hours
        if getattr(settings, 'TRADING_HOURS_ENABLED', False):
            from datetime import timezone
            utc_hour = datetime.now(timezone.utc).hour
            bad_hours = getattr(settings, 'BAD_TRADING_HOURS', [])
            if utc_hour in bad_hours:
                return False, f"Bad hour ({utc_hour:02d} UTC)"
        
        # 9. Quality gate — v6.0: Raised from 25 → 40. Old threshold never fired.
        if quality_score < 40:
            return False, f"Quality too low ({quality_score:.0f} < 40)"
        
        return True, "Approved"
    
    def compute_position_size(
        self,
        entry_price: float,
        risk_params: RiskParameters,
        current_balance: float,
        leverage: int = None,
        quality_score: float = 50.0,
    ) -> dict:
        """
        Compute position size with all adjustments.
        
        Returns dict with quantity, notional, margin, etc.
        """
        leverage = leverage or settings.LEVERAGE
        
        # Base risk per trade
        risk_pct = settings.RISK_PER_TRADE / 100
        risk_amount = current_balance * risk_pct
        
        # Apply size multipliers
        total_mult = risk_params.position_size_multiplier
        
        # Quality-based sizing
        if quality_score >= 70:
            total_mult *= 1.1
        elif quality_score < 40:
            total_mult *= 0.5
        
        # Consecutive loss reduction
        if self._consecutive_losses >= 3:
            total_mult *= 0.5
            logger.info(f"Risk reduced: {self._consecutive_losses} consecutive losses")
        elif self._consecutive_losses >= 2:
            total_mult *= 0.7
        
        # Apply multiplier
        adjusted_risk = risk_amount * total_mult
        
        # Compute position value from SL distance
        sl_distance = abs(entry_price - risk_params.stop_loss_price)
        sl_pct = sl_distance / entry_price if entry_price > 0 else 0.01
        
        if sl_pct > 0:
            position_value = adjusted_risk / sl_pct
        else:
            position_value = adjusted_risk / 0.01
        
        # Cap at max position size
        max_value = current_balance * (settings.MAX_POSITION_SIZE_PCT / 100) * leverage
        position_value = min(position_value, max_value)
        
        # Ensure minimum position ($1 notional minimum for most pairs)
        min_value = max(1.0, current_balance * 0.05 * leverage)
        position_value = max(position_value, min_value)
        
        quantity = position_value / entry_price if entry_price > 0 else 0
        margin = position_value / leverage
        
        return {
            'quantity': quantity,
            'notional_value': position_value,
            'margin_required': margin,
            'risk_amount': adjusted_risk,
            'stop_distance_pct': sl_pct * 100,
            'leverage': leverage,
            'size_multiplier': total_mult,
        }
    
    def record_trade_open(self, symbol: str, side: str):
        """Record that a trade was opened."""
        self._last_trade_times[symbol] = datetime.now()
        self._trades_last_hour.append(datetime.now())
        self._open_symbols.add(symbol)
    
    def record_trade_close(self, symbol: str, pnl: float):
        """Record trade closure for risk tracking."""
        self._daily_pnl += pnl
        self._daily_trades.append({
            'symbol': symbol,
            'pnl': pnl,
            'time': datetime.now(),
        })
        
        if pnl > 0:
            self._consecutive_losses = 0
        else:
            self._consecutive_losses += 1
        
        self._open_symbols.discard(symbol)
        
        if self._consecutive_losses >= 3:
            logger.warning(f"Risk alert: {self._consecutive_losses} consecutive losses")
    
    def reset_daily(self):
        """Reset daily tracking (call at start of each day)."""
        self._daily_trades.clear()
        self._daily_pnl = 0.0
        self._consecutive_losses = 0
        self._trades_last_hour.clear()
        logger.info("Daily risk stats reset")
    
    def get_risk_summary(self) -> dict:
        """Get current risk state summary."""
        return {
            'daily_pnl': self._daily_pnl,
            'daily_trades': len(self._daily_trades),
            'consecutive_losses': self._consecutive_losses,
            'trades_last_hour': len(self._trades_last_hour),
            'open_positions': len(self._open_symbols),
        }
