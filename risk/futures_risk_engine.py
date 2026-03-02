"""
Futures Risk Engine v2.0 — Unified Production Risk Management
==============================================================
Replaces scattered risk logic with a single source of truth.

Key features:
- Liquidation price calculation & monitoring
- ISOLATED margin enforcement
- API health circuit breaker
- Daily/drawdown kill-switches
- Consecutive loss cooldown
- Funding fee tracking
- Position-level risk scoring
- Thread-safe state management

Designed for $10-100 accounts with 1-5x leverage.
"""
import math
import os
import json
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, date, timezone, timedelta
from typing import Dict, List, Optional, Tuple
from collections import defaultdict
from enum import Enum

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


# =============================================================================
# DATA STRUCTURES
# =============================================================================

class RiskLevel(Enum):
    NORMAL = "normal"
    ELEVATED = "elevated"
    HIGH = "high"
    CRITICAL = "critical"
    EMERGENCY = "emergency"


@dataclass
class PositionRisk:
    """Risk metrics for a single position."""
    symbol: str
    side: str
    size: float
    entry_price: float
    mark_price: float
    stop_loss: float
    take_profit: float
    leverage: int
    margin_used: float
    margin_type: str  # ISOLATED or CROSSED
    liquidation_price: float
    unrealized_pnl: float
    unrealized_pnl_pct: float
    distance_to_liquidation_pct: float
    distance_to_stop_loss_pct: float
    risk_score: float  # 0-100, higher = more dangerous
    opened_at: str
    funding_fees_paid: float = 0.0
    is_emergency: bool = False


@dataclass
class DailyRiskState:
    """Daily risk tracking with UTC timezone awareness."""
    date: date
    starting_balance: float
    current_balance: float
    peak_balance: float
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    total_fees: float = 0.0
    funding_fees: float = 0.0
    trades_opened: int = 0
    trades_closed: int = 0
    wins: int = 0
    losses: int = 0
    consecutive_losses: int = 0
    max_consecutive_losses: int = 0
    max_drawdown_pct: float = 0.0
    cooldown_until: Optional[datetime] = None
    emergency_mode: bool = False
    emergency_reason: str = ""

    @property
    def pnl_pct(self) -> float:
        if self.starting_balance <= 0:
            return 0.0
        return ((self.current_balance - self.starting_balance) / self.starting_balance) * 100

    @property
    def win_rate(self) -> float:
        total = self.wins + self.losses
        return (self.wins / total * 100) if total > 0 else 0.0

    @property
    def current_drawdown_pct(self) -> float:
        if self.peak_balance <= 0:
            return 0.0
        return ((self.peak_balance - self.current_balance) / self.peak_balance) * 100


# Correlated pairs — max 1 from each group
CORRELATED_GROUPS = [
    {'BTCUSDT', 'ETHUSDT'},
    {'SOLUSDT', 'AVAXUSDT', 'NEARUSDT', 'APTUSDT', 'SUIUSDT'},
    {'DOGEUSDT', '1000PEPEUSDT', 'WIFUSDT', '1000SHIBUSDT', '1000BONKUSDT'},
    {'XRPUSDT', 'ADAUSDT', 'XLMUSDT'},
    {'ARBUSDT', 'OPUSDT', 'MATICUSDT', 'STRKUSDT'},
]


class FuturesRiskEngine:
    """
    Production risk engine for Binance USDT-M Futures.
    Thread-safe, designed for $10-100 accounts.
    """

    STATE_FILE = os.path.join("data", "futures_risk_state.json")

    # Default limits (overridable via settings)
    DEFAULT_MAX_RISK_PER_TRADE_PCT = 1.5    # Max 1.5% of account per trade
    DEFAULT_MAX_POSITION_SIZE_PCT = 30.0     # Max 30% of account in one position
    DEFAULT_MAX_OPEN_POSITIONS = 2           # Conservative for small accounts
    DEFAULT_MAX_DAILY_LOSS_PCT = 5.0         # 5% daily loss = stop trading
    DEFAULT_MAX_DRAWDOWN_PCT = 10.0          # 10% drawdown = emergency mode
    DEFAULT_CONSECUTIVE_LOSS_COOLDOWN = 3    # 3 consecutive losses = cooldown
    DEFAULT_COOLDOWN_MINUTES = 60            # 1 hour cooldown
    DEFAULT_MAX_LEVERAGE = 5                 # Never exceed 5x
    DEFAULT_MIN_LEVERAGE = 1                 # Minimum 1x
    DEFAULT_LIQUIDATION_BUFFER_PCT = 5.0     # Emergency close at 5% from liquidation
    DEFAULT_API_FAILURE_THRESHOLD = 5        # 5 consecutive API failures = emergency

    def __init__(self, starting_capital: float = 10.0):
        self._lock = threading.RLock()

        # Limits from settings with safe defaults
        self.max_risk_per_trade_pct = float(getattr(settings, 'RISK_PER_TRADE', self.DEFAULT_MAX_RISK_PER_TRADE_PCT))
        self.max_position_size_pct = float(getattr(settings, 'MAX_POSITION_SIZE_PCT', self.DEFAULT_MAX_POSITION_SIZE_PCT))
        self.max_open_positions = int(getattr(settings, 'MAX_OPEN_POSITIONS', self.DEFAULT_MAX_OPEN_POSITIONS))
        self.max_daily_loss_pct = self.DEFAULT_MAX_DAILY_LOSS_PCT
        self.max_drawdown_pct = self.DEFAULT_MAX_DRAWDOWN_PCT
        self.consecutive_loss_limit = int(getattr(settings, 'MAX_CONSECUTIVE_LOSSES', self.DEFAULT_CONSECUTIVE_LOSS_COOLDOWN))
        self.cooldown_minutes = int(getattr(settings, 'TRADE_COOLDOWN_MINUTES', self.DEFAULT_COOLDOWN_MINUTES))
        self.max_leverage = int(getattr(settings, 'CONTINUOUS_AI_MAX_LEVERAGE', self.DEFAULT_MAX_LEVERAGE))
        self.min_leverage = int(getattr(settings, 'CONTINUOUS_AI_MIN_LEVERAGE', self.DEFAULT_MIN_LEVERAGE))
        self.liquidation_buffer_pct = self.DEFAULT_LIQUIDATION_BUFFER_PCT
        self.api_failure_threshold = self.DEFAULT_API_FAILURE_THRESHOLD

        # State
        self.daily_state = DailyRiskState(
            date=self._utc_today(),
            starting_balance=starting_capital,
            current_balance=starting_capital,
            peak_balance=starting_capital,
        )
        self.positions: Dict[str, PositionRisk] = {}
        self.trade_history: List[dict] = []
        self.last_trade_time: Dict[str, datetime] = {}

        # API health tracking
        self._api_failure_count = 0
        self._last_api_success = time.time()
        self._api_healthy = True

        # Hourly trade frequency tracking
        self._trades_this_hour: List[datetime] = []
        self._max_trades_per_hour = int(getattr(settings, 'MAX_TRADES_PER_HOUR', 4))

        # Funding fee accumulation per position
        self._funding_accumulator: Dict[str, float] = {}

        self._load_state()
        logger.info(
            f"FuturesRiskEngine initialized: ${starting_capital:.2f} capital, "
            f"max_lev={self.max_leverage}x, max_pos={self.max_open_positions}, "
            f"risk/trade={self.max_risk_per_trade_pct}%"
        )

    # =========================================================================
    # LIQUIDATION PRICE CALCULATION (CRITICAL)
    # =========================================================================

    @staticmethod
    def calculate_liquidation_price(
        entry_price: float,
        side: str,
        leverage: int,
        margin_type: str = "ISOLATED",
        maintenance_margin_rate: float = 0.004,  # 0.4% for most USDT-M contracts
    ) -> float:
        """
        Calculate estimated liquidation price for a Binance USDT-M Futures position.

        For ISOLATED margin:
          LONG:  liq = entry * (1 - 1/leverage + MMR)
          SHORT: liq = entry * (1 + 1/leverage - MMR)

        For CROSSED margin (approximation; actual depends on account balance):
          Much harder to compute exactly — use a conservative estimate.
        """
        if leverage <= 0:
            leverage = 1
        if entry_price <= 0:
            return 0.0

        mmr = maintenance_margin_rate

        if margin_type == "ISOLATED":
            if side == "LONG":
                liq = entry_price * (1 - (1 / leverage) + mmr)
            else:
                liq = entry_price * (1 + (1 / leverage) - mmr)
        else:
            # CROSSED margin — conservative estimate
            # Actual liquidation depends on total account balance
            if side == "LONG":
                liq = entry_price * (1 - (1 / leverage) * 0.9 + mmr)
            else:
                liq = entry_price * (1 + (1 / leverage) * 0.9 - mmr)

        return max(0.0, liq)

    def check_liquidation_proximity(self, symbol: str, current_price: float) -> Optional[dict]:
        """
        Check if current price is dangerously close to liquidation.
        Returns warning/emergency info if needed.
        """
        with self._lock:
            pos = self.positions.get(symbol)
            if not pos:
                return None

            liq = pos.liquidation_price
            if liq <= 0:
                return None

            if pos.side == "LONG":
                distance_pct = ((current_price - liq) / current_price) * 100
            else:
                distance_pct = ((liq - current_price) / current_price) * 100

            pos.distance_to_liquidation_pct = distance_pct
            pos.mark_price = current_price

            if distance_pct <= 1.0:
                pos.is_emergency = True
                return {
                    "level": "EMERGENCY",
                    "symbol": symbol,
                    "action": "CLOSE_IMMEDIATELY",
                    "distance_pct": distance_pct,
                    "liquidation_price": liq,
                    "current_price": current_price,
                }
            elif distance_pct <= self.liquidation_buffer_pct:
                return {
                    "level": "WARNING",
                    "symbol": symbol,
                    "action": "REDUCE_OR_CLOSE",
                    "distance_pct": distance_pct,
                    "liquidation_price": liq,
                    "current_price": current_price,
                }
            return None

    # =========================================================================
    # POSITION SIZING (Small Capital Optimized)
    # =========================================================================

    def calculate_position_size(
        self,
        entry_price: float,
        stop_loss: float,
        leverage: int,
        side: str,
        symbol: str = "",
        signal_strength: float = 0.5,
        quality_score: float = 50.0,
    ) -> dict:
        """
        Calculate risk-based position size for small accounts ($10-100).

        Rules:
        1. Never risk more than max_risk_per_trade_pct of account
        2. Position value capped at max_position_size_pct * leverage
        3. Reduce size on consecutive losses
        4. Reduce size on elevated drawdown
        5. Bonus for high quality setups (capped)
        """
        with self._lock:
            balance = self.daily_state.current_balance

        if balance <= 0 or entry_price <= 0 or leverage <= 0:
            return {"quantity": 0, "notional": 0, "margin": 0, "risk_amount": 0, "leverage": leverage}

        # Clamp leverage
        leverage = max(self.min_leverage, min(leverage, self.max_leverage))

        # Base risk amount
        risk_pct = self.max_risk_per_trade_pct / 100.0
        risk_amount = balance * risk_pct

        # Apply multipliers
        multiplier = 1.0

        # Consecutive loss reduction
        with self._lock:
            cl = self.daily_state.consecutive_losses
        if cl >= 4:
            multiplier *= 0.3
        elif cl >= 3:
            multiplier *= 0.5
        elif cl >= 2:
            multiplier *= 0.7

        # Drawdown reduction (scale down linearly from 5% to max%)
        with self._lock:
            dd = self.daily_state.current_drawdown_pct
        if dd >= self.max_drawdown_pct * 0.8:
            multiplier *= 0.3
        elif dd >= self.max_drawdown_pct * 0.5:
            multiplier *= 0.5
        elif dd >= 5.0:
            multiplier *= 0.7

        # Quality bonus (small)
        if quality_score >= 80:
            multiplier *= 1.1
        elif quality_score < 40:
            multiplier *= 0.6

        # Strong signal bonus
        if signal_strength >= 0.8:
            multiplier *= 1.05

        multiplier = max(0.2, min(1.2, multiplier))
        risk_amount *= multiplier

        # Calculate position value from stop distance
        stop_distance = abs(entry_price - stop_loss)
        stop_pct = stop_distance / entry_price if entry_price > 0 else 0.01

        if stop_pct > 0:
            position_value = risk_amount / stop_pct
        else:
            position_value = risk_amount / 0.01  # Fallback 1% stop

        # Cap at max position size
        max_value = balance * (self.max_position_size_pct / 100) * leverage
        position_value = min(position_value, max_value)

        # Ensure minimum viable trade ($5 notional for most pairs)
        min_value = max(5.0, balance * 0.05 * leverage)
        position_value = max(position_value, min(min_value, max_value))

        quantity = position_value / entry_price
        margin = position_value / leverage

        # Verify margin doesn't exceed available
        with self._lock:
            used_margin = sum(p.margin_used for p in self.positions.values())
        available = balance - used_margin
        if margin > available * 0.95:
            margin = available * 0.90
            position_value = margin * leverage
            quantity = position_value / entry_price

        return {
            "quantity": quantity,
            "notional": position_value,
            "margin": margin,
            "risk_amount": risk_amount,
            "leverage": leverage,
            "stop_distance_pct": stop_pct * 100,
            "size_multiplier": multiplier,
        }

    # =========================================================================
    # DYNAMIC LEVERAGE
    # =========================================================================

    def calculate_optimal_leverage(
        self,
        atr_pct: float,
        signal_strength: float = 0.5,
        regime: str = "unknown",
    ) -> int:
        """
        Calculate optimal leverage based on volatility, signal quality, and regime.
        Conservative approach for small accounts.
        """
        # Base leverage from ATR%
        if atr_pct <= 0.5:
            base_lev = 5
        elif atr_pct <= 1.0:
            base_lev = 4
        elif atr_pct <= 2.0:
            base_lev = 3
        elif atr_pct <= 3.0:
            base_lev = 2
        else:
            base_lev = 1

        # Reduce in high-vol or unknown regimes
        if regime in ("high_vol_breakout", "extreme", "unknown"):
            base_lev = max(1, base_lev - 1)

        # Reduce on consecutive losses
        with self._lock:
            cl = self.daily_state.consecutive_losses
        if cl >= 3:
            base_lev = max(1, base_lev - 2)
        elif cl >= 2:
            base_lev = max(1, base_lev - 1)

        # Weak signal → lower leverage
        if signal_strength < 0.5:
            base_lev = max(1, base_lev - 1)

        return max(self.min_leverage, min(base_lev, self.max_leverage))

    # =========================================================================
    # PRE-TRADE RISK CHECKS
    # =========================================================================

    def can_trade(self) -> Tuple[bool, str]:
        """Top-level trading permission check."""
        with self._lock:
            self._ensure_day_rollover()

            # Emergency mode
            if self.daily_state.emergency_mode:
                return False, f"EMERGENCY: {self.daily_state.emergency_reason}"

            # API health
            if not self._api_healthy:
                return False, "API unhealthy — consecutive failures exceeded threshold"

            # Daily loss limit
            daily_loss_usd = getattr(settings, 'DAILY_LOSS_LIMIT_USD', 2.0)
            if self.daily_state.realized_pnl < 0 and abs(self.daily_state.realized_pnl) >= daily_loss_usd:
                return False, f"Daily loss limit (${self.daily_state.realized_pnl:.2f} / -${daily_loss_usd})"

            # Drawdown kill-switch
            dd = self.daily_state.current_drawdown_pct
            if dd >= self.max_drawdown_pct:
                self.daily_state.emergency_mode = True
                self.daily_state.emergency_reason = f"Drawdown {dd:.1f}% >= {self.max_drawdown_pct}%"
                return False, self.daily_state.emergency_reason

            # Max positions
            if len(self.positions) >= self.max_open_positions:
                return False, f"Max positions ({len(self.positions)}/{self.max_open_positions})"

            # Cooldown
            if self.daily_state.cooldown_until:
                now = datetime.now(timezone.utc)
                if now < self.daily_state.cooldown_until:
                    remaining = (self.daily_state.cooldown_until - now).total_seconds() / 60
                    return False, f"Cooldown active ({remaining:.0f} min remaining)"
                else:
                    self.daily_state.cooldown_until = None

            # Hourly trade limit
            now = datetime.now(timezone.utc)
            self._trades_this_hour = [
                t for t in self._trades_this_hour
                if (now - t).total_seconds() < 3600
            ]
            if len(self._trades_this_hour) >= self._max_trades_per_hour:
                return False, f"Hourly limit ({len(self._trades_this_hour)}/{self._max_trades_per_hour})"

            # Max daily trades
            max_daily = int(getattr(settings, 'MAX_DAILY_TRADES', 5))
            if self.daily_state.trades_opened >= max_daily:
                return False, f"Daily trade limit ({self.daily_state.trades_opened}/{max_daily})"

            return True, "OK"

    def can_open_position(self, symbol: str, side: str = "") -> Tuple[bool, str]:
        """Symbol-specific pre-trade check."""
        can, reason = self.can_trade()
        if not can:
            return False, reason

        with self._lock:
            # Already have this symbol
            if symbol in self.positions:
                return False, f"Already have position in {symbol}"

            # Correlation check
            if getattr(settings, 'ENFORCE_CORRELATION_BLOCK', True):
                for group in CORRELATED_GROUPS:
                    if symbol in group:
                        for existing in self.positions:
                            if existing in group:
                                return False, f"Correlated with {existing}"

            # Symbol cooldown
            if getattr(settings, 'ENFORCE_SYMBOL_COOLDOWN', True):
                if symbol in self.last_trade_time:
                    elapsed = (datetime.now(timezone.utc) - self.last_trade_time[symbol]).total_seconds() / 60
                    cd = self.cooldown_minutes
                    if elapsed < cd:
                        return False, f"Cooldown {elapsed:.0f}/{cd} min for {symbol}"

        return True, "OK"

    # =========================================================================
    # POSITION LIFECYCLE
    # =========================================================================

    def register_position(
        self,
        symbol: str,
        side: str,
        size: float,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        leverage: int,
        margin_used: float,
        margin_type: str = "ISOLATED",
    ) -> PositionRisk:
        """Register a new position with full risk metrics."""
        liq_price = self.calculate_liquidation_price(entry_price, side, leverage, margin_type)

        if side == "LONG":
            dist_to_liq = ((entry_price - liq_price) / entry_price) * 100 if entry_price > 0 else 0
            dist_to_sl = ((entry_price - stop_loss) / entry_price) * 100 if entry_price > 0 else 0
        else:
            dist_to_liq = ((liq_price - entry_price) / entry_price) * 100 if entry_price > 0 else 0
            dist_to_sl = ((stop_loss - entry_price) / entry_price) * 100 if entry_price > 0 else 0

        # Risk score: 0=safe, 100=dangerous
        risk_score = 0
        if dist_to_liq > 0:
            risk_score = max(0, min(100, 100 - (dist_to_liq * 5)))  # 20% from liq = score 0
        if leverage > 3:
            risk_score += (leverage - 3) * 10

        pos = PositionRisk(
            symbol=symbol,
            side=side,
            size=size,
            entry_price=entry_price,
            mark_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            leverage=leverage,
            margin_used=margin_used,
            margin_type=margin_type,
            liquidation_price=liq_price,
            unrealized_pnl=0.0,
            unrealized_pnl_pct=0.0,
            distance_to_liquidation_pct=dist_to_liq,
            distance_to_stop_loss_pct=dist_to_sl,
            risk_score=risk_score,
            opened_at=datetime.now(timezone.utc).isoformat(),
        )

        with self._lock:
            self.positions[symbol] = pos
            self.last_trade_time[symbol] = datetime.now(timezone.utc)
            self.daily_state.trades_opened += 1
            self._trades_this_hour.append(datetime.now(timezone.utc))
            self._funding_accumulator[symbol] = 0.0
            self._save_state()

        logger.info(
            f"[RISK] Registered {side} {symbol}: lev={leverage}x margin=${margin_used:.2f} "
            f"liq={liq_price:.4f} ({dist_to_liq:.1f}% away) risk_score={risk_score}"
        )
        return pos

    def close_position(self, symbol: str, exit_price: float, raw_pnl: float, actual_commission: float = 0.0) -> dict:
        """
        Record position closure with accurate P&L tracking.

        Args:
            symbol: Trading pair
            exit_price: Actual fill price
            raw_pnl: PnL as reported (Binance already includes fees in realized PnL)
            actual_commission: If available from trade records; 0 if PnL is already net
        """
        with self._lock:
            pos = self.positions.pop(symbol, None)
            if not pos:
                logger.warning(f"Close called for unknown position: {symbol}")
                return {}

            # Use raw PnL — Binance's realized PnL from websocket/API already
            # includes maker/taker fees. Only subtract if we have separate commission.
            funding = self._funding_accumulator.pop(symbol, 0.0)
            net_pnl = raw_pnl - actual_commission - funding

            is_win = net_pnl > 0

            self.daily_state.realized_pnl += net_pnl
            self.daily_state.total_fees += actual_commission
            self.daily_state.funding_fees += funding
            self.daily_state.trades_closed += 1

            if is_win:
                self.daily_state.wins += 1
                self.daily_state.consecutive_losses = 0
            else:
                self.daily_state.losses += 1
                self.daily_state.consecutive_losses += 1
                self.daily_state.max_consecutive_losses = max(
                    self.daily_state.max_consecutive_losses,
                    self.daily_state.consecutive_losses,
                )

                # Trigger cooldown on consecutive losses
                if self.daily_state.consecutive_losses >= self.consecutive_loss_limit:
                    self.daily_state.cooldown_until = datetime.now(timezone.utc) + timedelta(
                        minutes=self.cooldown_minutes
                    )
                    logger.warning(
                        f"[RISK] Cooldown triggered: {self.daily_state.consecutive_losses} "
                        f"consecutive losses. Trading paused for {self.cooldown_minutes} min."
                    )

            pnl_pct = (net_pnl / pos.margin_used * 100) if pos.margin_used > 0 else 0

            record = {
                "symbol": symbol,
                "side": pos.side,
                "entry_price": pos.entry_price,
                "exit_price": exit_price,
                "quantity": pos.size,
                "pnl": net_pnl,
                "pnl_raw": raw_pnl,
                "commission": actual_commission,
                "funding_fees": funding,
                "pnl_pct": pnl_pct,
                "leverage": pos.leverage,
                "margin_type": pos.margin_type,
                "opened_at": pos.opened_at,
                "closed_at": datetime.now(timezone.utc).isoformat(),
                "won": is_win,
            }
            self.trade_history.append(record)
            self._save_state()

        logger.info(
            f"[RISK] Closed {symbol}: {'WIN' if is_win else 'LOSS'} ${net_pnl:+.4f} "
            f"({pnl_pct:+.2f}%) fees=${actual_commission:.4f} funding=${funding:.4f}"
        )
        return record

    def record_funding_fee(self, symbol: str, fee_amount: float):
        """Track funding fee charged/received for accurate P&L."""
        with self._lock:
            if symbol in self._funding_accumulator:
                self._funding_accumulator[symbol] += fee_amount
                logger.debug(f"Funding fee for {symbol}: ${fee_amount:+.6f} (total: ${self._funding_accumulator[symbol]:+.6f})")

    # =========================================================================
    # API HEALTH MONITORING
    # =========================================================================

    def record_api_success(self):
        """Record successful API call."""
        with self._lock:
            self._api_failure_count = 0
            self._last_api_success = time.time()
            if not self._api_healthy:
                self._api_healthy = True
                logger.info("[RISK] API health restored")

    def record_api_failure(self, error: str = ""):
        """Record API failure. Trigger emergency after threshold."""
        with self._lock:
            self._api_failure_count += 1
            if self._api_failure_count >= self.api_failure_threshold:
                self._api_healthy = False
                self.daily_state.emergency_mode = True
                self.daily_state.emergency_reason = f"API failure: {self._api_failure_count} consecutive errors"
                logger.error(
                    f"[RISK] API EMERGENCY: {self._api_failure_count} failures. "
                    f"Last error: {error}. All positions should be closed!"
                )

    def is_api_healthy(self) -> bool:
        with self._lock:
            return self._api_healthy

    # =========================================================================
    # BALANCE & DRAWDOWN TRACKING
    # =========================================================================

    def update_balance(self, new_balance: float):
        """Update current balance and recalculate drawdown."""
        with self._lock:
            self._ensure_day_rollover()
            self.daily_state.current_balance = new_balance

            if new_balance > self.daily_state.peak_balance:
                self.daily_state.peak_balance = new_balance

            dd = self.daily_state.current_drawdown_pct
            self.daily_state.max_drawdown_pct = max(self.daily_state.max_drawdown_pct, dd)

            # Check drawdown kill-switch
            if dd >= self.max_drawdown_pct and not self.daily_state.emergency_mode:
                self.daily_state.emergency_mode = True
                self.daily_state.emergency_reason = f"Max drawdown {dd:.1f}% reached"
                logger.error(f"[RISK] DRAWDOWN KILL-SWITCH: {dd:.1f}% >= {self.max_drawdown_pct}%")

            self._save_state()

    # =========================================================================
    # POSITION MONITORING
    # =========================================================================

    def update_position_prices(self, prices: Dict[str, float]) -> List[dict]:
        """
        Update mark prices for all positions. Returns list of alerts.
        Should be called from position monitor loop.
        """
        alerts = []
        with self._lock:
            for symbol, pos in self.positions.items():
                price = prices.get(symbol)
                if not price or price <= 0:
                    continue

                pos.mark_price = price

                # Calculate unrealized PnL
                if pos.side == "LONG":
                    pos.unrealized_pnl = (price - pos.entry_price) * pos.size
                    pos.distance_to_liquidation_pct = (
                        ((price - pos.liquidation_price) / price) * 100
                        if pos.liquidation_price > 0 else 999
                    )
                else:
                    pos.unrealized_pnl = (pos.entry_price - price) * pos.size
                    pos.distance_to_liquidation_pct = (
                        ((pos.liquidation_price - price) / price) * 100
                        if pos.liquidation_price > 0 else 999
                    )

                pos.unrealized_pnl_pct = (
                    (pos.unrealized_pnl / pos.margin_used * 100) if pos.margin_used > 0 else 0
                )

                # Recalculate risk score
                risk = 0
                if pos.distance_to_liquidation_pct < 20:
                    risk = max(0, 100 - pos.distance_to_liquidation_pct * 5)
                if pos.leverage > 3:
                    risk += (pos.leverage - 3) * 5
                if pos.unrealized_pnl_pct < -50:
                    risk += 20
                pos.risk_score = min(100, risk)

                # Check liquidation proximity
                alert = self.check_liquidation_proximity(symbol, price)
                if alert:
                    alerts.append(alert)

            # Update total unrealized PnL
            self.daily_state.unrealized_pnl = sum(p.unrealized_pnl for p in self.positions.values())

        return alerts

    def get_risk_level(self) -> RiskLevel:
        """Get current overall risk level."""
        with self._lock:
            if self.daily_state.emergency_mode:
                return RiskLevel.EMERGENCY
            if not self._api_healthy:
                return RiskLevel.CRITICAL

            dd = self.daily_state.current_drawdown_pct
            if dd >= self.max_drawdown_pct * 0.8:
                return RiskLevel.CRITICAL
            if dd >= self.max_drawdown_pct * 0.5:
                return RiskLevel.HIGH

            cl = self.daily_state.consecutive_losses
            if cl >= self.consecutive_loss_limit:
                return RiskLevel.HIGH
            if cl >= 2:
                return RiskLevel.ELEVATED

            max_risk = max((p.risk_score for p in self.positions.values()), default=0)
            if max_risk >= 80:
                return RiskLevel.HIGH
            if max_risk >= 50:
                return RiskLevel.ELEVATED

            return RiskLevel.NORMAL

    # =========================================================================
    # REPORTING
    # =========================================================================

    def get_risk_summary(self) -> dict:
        """Get comprehensive risk summary for dashboard."""
        with self._lock:
            return {
                "risk_level": self.get_risk_level().value,
                "balance": self.daily_state.current_balance,
                "daily_pnl": self.daily_state.realized_pnl,
                "daily_pnl_pct": self.daily_state.pnl_pct,
                "unrealized_pnl": self.daily_state.unrealized_pnl,
                "max_drawdown_pct": self.daily_state.max_drawdown_pct,
                "current_drawdown_pct": self.daily_state.current_drawdown_pct,
                "consecutive_losses": self.daily_state.consecutive_losses,
                "trades_today": self.daily_state.trades_opened,
                "wins": self.daily_state.wins,
                "losses": self.daily_state.losses,
                "win_rate": self.daily_state.win_rate,
                "total_fees": self.daily_state.total_fees,
                "funding_fees": self.daily_state.funding_fees,
                "open_positions": len(self.positions),
                "max_positions": self.max_open_positions,
                "api_healthy": self._api_healthy,
                "emergency_mode": self.daily_state.emergency_mode,
                "emergency_reason": self.daily_state.emergency_reason,
                "cooldown_active": self.daily_state.cooldown_until is not None and datetime.now(timezone.utc) < self.daily_state.cooldown_until if self.daily_state.cooldown_until else False,
                "positions": {
                    sym: {
                        "side": p.side,
                        "entry": p.entry_price,
                        "mark": p.mark_price,
                        "pnl": p.unrealized_pnl,
                        "pnl_pct": p.unrealized_pnl_pct,
                        "leverage": p.leverage,
                        "liquidation": p.liquidation_price,
                        "dist_to_liq_pct": p.distance_to_liquidation_pct,
                        "risk_score": p.risk_score,
                        "margin_type": p.margin_type,
                    }
                    for sym, p in self.positions.items()
                },
            }

    def get_daily_report(self) -> dict:
        """Get daily report compatible with existing code."""
        with self._lock:
            return {
                "date": self.daily_state.date.isoformat(),
                "starting_balance": self.daily_state.starting_balance,
                "current_balance": self.daily_state.current_balance,
                "pnl": self.daily_state.realized_pnl,
                "pnl_pct": self.daily_state.pnl_pct,
                "trades": self.daily_state.trades_opened,
                "wins": self.daily_state.wins,
                "losses": self.daily_state.losses,
                "win_rate": self.daily_state.win_rate,
                "max_drawdown": self.daily_state.max_drawdown_pct,
                "open_positions": len(self.positions),
                "total_fees": self.daily_state.total_fees,
                "funding_fees": self.daily_state.funding_fees,
            }

    # =========================================================================
    # STATE PERSISTENCE
    # =========================================================================

    def _utc_today(self) -> date:
        return datetime.now(timezone.utc).date()

    def _ensure_day_rollover(self):
        """Reset daily stats at UTC midnight."""
        today = self._utc_today()
        if self.daily_state.date != today:
            logger.info(f"[RISK] UTC day rollover: {self.daily_state.date} → {today}")
            old_balance = self.daily_state.current_balance
            self.daily_state = DailyRiskState(
                date=today,
                starting_balance=old_balance,
                current_balance=old_balance,
                peak_balance=old_balance,
            )
            self._save_state()

    def _load_state(self):
        """Load persisted state."""
        if not os.path.exists(self.STATE_FILE):
            return
        try:
            with open(self.STATE_FILE, 'r') as f:
                data = json.load(f)

            today_str = self._utc_today().isoformat()
            if data.get('date') == today_str:
                self.daily_state.realized_pnl = data.get('realized_pnl', 0.0)
                self.daily_state.trades_opened = data.get('trades_opened', 0)
                self.daily_state.trades_closed = data.get('trades_closed', 0)
                self.daily_state.wins = data.get('wins', 0)
                self.daily_state.losses = data.get('losses', 0)
                self.daily_state.consecutive_losses = data.get('consecutive_losses', 0)
                self.daily_state.total_fees = data.get('total_fees', 0.0)
                self.daily_state.funding_fees = data.get('funding_fees', 0.0)
                logger.info(f"[RISK] Loaded daily state: {self.daily_state.trades_opened} trades, PnL ${self.daily_state.realized_pnl:.2f}")

            self.trade_history = data.get('trade_history', [])[-200:]
            self.daily_state.current_balance = data.get('current_balance', self.daily_state.starting_balance)
            self.daily_state.peak_balance = data.get('peak_balance', self.daily_state.current_balance)
        except Exception as e:
            logger.error(f"[RISK] Failed to load state: {e}")

    def _save_state(self):
        """Persist state to disk."""
        try:
            os.makedirs(os.path.dirname(self.STATE_FILE), exist_ok=True)
            data = {
                'date': self.daily_state.date.isoformat(),
                'current_balance': self.daily_state.current_balance,
                'peak_balance': self.daily_state.peak_balance,
                'realized_pnl': self.daily_state.realized_pnl,
                'trades_opened': self.daily_state.trades_opened,
                'trades_closed': self.daily_state.trades_closed,
                'wins': self.daily_state.wins,
                'losses': self.daily_state.losses,
                'consecutive_losses': self.daily_state.consecutive_losses,
                'total_fees': self.daily_state.total_fees,
                'funding_fees': self.daily_state.funding_fees,
                'trade_history': self.trade_history[-200:],
                'last_updated': datetime.now(timezone.utc).isoformat(),
            }
            with open(self.STATE_FILE, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"[RISK] Failed to save state: {e}")

    # =========================================================================
    # COMPATIBILITY LAYER (drop-in for existing RiskManager)
    # =========================================================================

    @property
    def current_capital(self) -> float:
        return self.daily_state.current_balance

    @property
    def open_positions(self) -> Dict[str, dict]:
        """Return positions in old format for backward compatibility."""
        with self._lock:
            return {
                sym: {
                    "side": p.side,
                    "quantity": p.size,
                    "entry_price": p.entry_price,
                    "stop_loss": p.stop_loss,
                    "take_profit": p.take_profit,
                    "margin_used": p.margin_used,
                    "leverage": p.leverage,
                    "opened_at": p.opened_at,
                }
                for sym, p in self.positions.items()
            }

    def get_position(self, symbol: str) -> Optional[dict]:
        """Get position in old format."""
        with self._lock:
            p = self.positions.get(symbol)
            if not p:
                return None
            return {
                "side": p.side,
                "quantity": p.size,
                "entry_price": p.entry_price,
                "stop_loss": p.stop_loss,
                "take_profit": p.take_profit,
                "margin_used": p.margin_used,
                "leverage": p.leverage,
                "opened_at": p.opened_at,
            }

    def update_capital(self, balance: float):
        """Compatibility wrapper."""
        self.update_balance(balance)

    def reset_daily_stats(self):
        """Compatibility wrapper."""
        with self._lock:
            self._ensure_day_rollover()

    def update_position_stops(self, symbol: str, new_stop: float):
        """Update stop loss for a position."""
        with self._lock:
            if symbol in self.positions:
                self.positions[symbol].stop_loss = new_stop
