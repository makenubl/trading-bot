"""
Strategy Orchestrator v1.0 — Runtime Hot-Swap Without Restart
==============================================================
Selects and switches between trading strategies based on:
- Market regime (trending, ranging, volatile, compressed)
- Funding rate bias (crowded longs/shorts)
- Volatility state (ATR-based)
- Time-of-day patterns
- Recent performance feedback

Strategies are loaded once and switched atomically via a thread-safe reference.
No restart required — new market conditions → new strategy within the same scan cycle.

Architecture:
  StrategyOrchestrator
    ├── StrategyProfile (each strategy's metadata + fitness)
    ├── Regime-to-Strategy mapping
    ├── Performance tracker per strategy
    └── Hot-swap mechanism (atomic reference swap)
"""
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from typing import Dict, List, Optional, Callable, Any
import json
import os

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


class StrategyMode(Enum):
    """Available trading modes with distinct characteristics."""
    TREND_FOLLOWING = "trend_following"      # 15m trends, EMAs, breakouts
    SCALPING = "scalping"                     # 1m-5m, tight SL/TP, high frequency
    MEAN_REVERSION = "mean_reversion"         # RSI extremes, Bollinger bounces
    VOLATILITY_BREAKOUT = "volatility_breakout"  # ATR spikes, range breaks
    CONSERVATIVE = "conservative"             # Reduced size, wider stops, high quality only
    DISABLED = "disabled"                     # No trading (emergency/manual pause)


@dataclass
class StrategyProfile:
    """Metadata for a strategy mode."""
    mode: StrategyMode
    name: str
    description: str
    preferred_timeframe: str
    preferred_leverage_range: tuple  # (min, max)
    min_atr_pct: float  # Minimum ATR% to be active
    max_atr_pct: float  # Maximum ATR% to be active
    sl_multiplier: float  # Relative SL sizing (1.0 = default)
    tp_multiplier: float  # Relative TP sizing (1.0 = default)
    min_quality_score: int  # Minimum quality gate score
    min_agreement_score: float  # Minimum agreement threshold
    max_trades_per_hour: int
    suitable_regimes: list  # Which MarketRegime values work
    suitable_funding_bias: str  # "neutral", "positive", "negative", "any"
    weight_overrides: Dict[str, float] = field(default_factory=dict)


# Define strategy profiles
STRATEGY_PROFILES: Dict[StrategyMode, StrategyProfile] = {
    StrategyMode.TREND_FOLLOWING: StrategyProfile(
        mode=StrategyMode.TREND_FOLLOWING,
        name="Trend Following v1",
        description="Ride established 15m/1h trends with EMAs and momentum",
        preferred_timeframe="15m",
        preferred_leverage_range=(2, 5),
        min_atr_pct=0.3,
        max_atr_pct=3.0,
        sl_multiplier=1.0,
        tp_multiplier=1.2,
        min_quality_score=55,
        min_agreement_score=0.52,
        max_trades_per_hour=3,
        suitable_regimes=["trending_up", "trending_down", "weak_trend"],
        suitable_funding_bias="any",
        weight_overrides={"signal": 0.20, "mtf": 0.18, "ai": 0.30},
    ),
    StrategyMode.SCALPING: StrategyProfile(
        mode=StrategyMode.SCALPING,
        name="Scalping v1",
        description="Quick 1-5m entries with tight stops in active markets",
        preferred_timeframe="5m",
        preferred_leverage_range=(3, 5),
        min_atr_pct=0.5,
        max_atr_pct=2.0,
        sl_multiplier=0.6,
        tp_multiplier=0.5,
        min_quality_score=60,
        min_agreement_score=0.55,
        max_trades_per_hour=6,
        suitable_regimes=["trending_up", "trending_down", "high_vol_breakout"],
        suitable_funding_bias="any",
        weight_overrides={"signal": 0.25, "mtf": 0.08, "ai": 0.35},
    ),
    StrategyMode.MEAN_REVERSION: StrategyProfile(
        mode=StrategyMode.MEAN_REVERSION,
        name="Mean Reversion v1",
        description="Fade extremes in ranging/compressed markets",
        preferred_timeframe="15m",
        preferred_leverage_range=(1, 3),
        min_atr_pct=0.2,
        max_atr_pct=1.5,
        sl_multiplier=1.3,
        tp_multiplier=0.8,
        min_quality_score=65,
        min_agreement_score=0.55,
        max_trades_per_hour=2,
        suitable_regimes=["low_vol_compression", "ranging", "mean_reverting"],
        suitable_funding_bias="any",
        weight_overrides={"signal": 0.22, "regime": 0.18, "ai": 0.30},
    ),
    StrategyMode.VOLATILITY_BREAKOUT: StrategyProfile(
        mode=StrategyMode.VOLATILITY_BREAKOUT,
        name="Volatility Breakout v1",
        description="Catch volatility expansions from compression zones",
        preferred_timeframe="15m",
        preferred_leverage_range=(2, 4),
        min_atr_pct=0.8,
        max_atr_pct=5.0,
        sl_multiplier=1.5,
        tp_multiplier=2.0,
        min_quality_score=50,
        min_agreement_score=0.50,
        max_trades_per_hour=2,
        suitable_regimes=["high_vol_breakout", "low_vol_compression"],
        suitable_funding_bias="any",
        weight_overrides={"signal": 0.15, "regime": 0.20, "ai": 0.35},
    ),
    StrategyMode.CONSERVATIVE: StrategyProfile(
        mode=StrategyMode.CONSERVATIVE,
        name="Conservative v1",
        description="Minimal risk mode — only A+ setups with reduced size",
        preferred_timeframe="15m",
        preferred_leverage_range=(1, 2),
        min_atr_pct=0.0,
        max_atr_pct=99.0,
        sl_multiplier=1.5,
        tp_multiplier=1.0,
        min_quality_score=75,
        min_agreement_score=0.62,
        max_trades_per_hour=1,
        suitable_regimes=["trending_up", "trending_down", "ranging", "mean_reverting"],
        suitable_funding_bias="any",
        weight_overrides={"quality": 0.15, "ai": 0.30, "risk": 0.20},
    ),
}


@dataclass
class StrategyPerformance:
    """Track recent performance for each strategy mode."""
    mode: StrategyMode
    trades_taken: int = 0
    wins: int = 0
    losses: int = 0
    total_pnl: float = 0.0
    last_switch_time: Optional[datetime] = None
    consecutive_losses: int = 0
    times_selected: int = 0

    @property
    def win_rate(self) -> float:
        total = self.wins + self.losses
        return (self.wins / total * 100) if total > 0 else 50.0  # Default 50% for unknown

    @property
    def avg_pnl(self) -> float:
        return (self.total_pnl / self.trades_taken) if self.trades_taken > 0 else 0.0


class StrategyOrchestrator:
    """
    Runtime strategy selector and hot-swap controller.

    Thread-safe — can be called from trading loop concurrently.
    Switches strategies atomically without restart.
    """

    STATE_FILE = os.path.join("data", "strategy_orchestrator_state.json")
    MIN_SWITCH_INTERVAL_SEC = 300  # 5 min minimum between switches

    def __init__(self):
        self._lock = threading.RLock()

        # Current active mode (atomic reference)
        self._active_mode: StrategyMode = StrategyMode.TREND_FOLLOWING
        self._active_profile: StrategyProfile = STRATEGY_PROFILES[self._active_mode]

        # Performance tracking per mode
        self._performance: Dict[StrategyMode, StrategyPerformance] = {
            mode: StrategyPerformance(mode=mode) for mode in StrategyMode if mode != StrategyMode.DISABLED
        }

        # Last regime seen (for change detection)
        self._last_regime: str = "unknown"
        self._last_atr_pct: float = 1.0
        self._last_funding_bias: str = "neutral"
        self._last_switch_time: datetime = datetime.now(timezone.utc) - timedelta(hours=1)

        # Manual override (from dashboard)
        self._manual_override: Optional[StrategyMode] = None
        self._override_until: Optional[datetime] = None

        # Callbacks — called on strategy switch
        self._on_switch_callbacks: List[Callable] = []

        self._load_state()
        logger.info(f"StrategyOrchestrator initialized: active={self._active_mode.value}")

    # =========================================================================
    # CORE: SELECT OPTIMAL STRATEGY
    # =========================================================================

    def select_strategy(
        self,
        regime: str,
        atr_pct: float,
        funding_rate: Optional[float] = None,
        hour_utc: int = 12,
        consecutive_losses: int = 0,
        drawdown_pct: float = 0.0,
    ) -> StrategyProfile:
        """
        Select the best strategy for current market conditions.
        Called every scan cycle. Only switches if conditions warrant it.

        Returns the active StrategyProfile (may or may not have changed).
        """
        with self._lock:
            # Check manual override
            if self._manual_override and self._manual_override != StrategyMode.DISABLED:
                if self._override_until and datetime.now(timezone.utc) > self._override_until:
                    logger.info(f"Manual override expired, returning to auto mode")
                    self._manual_override = None
                    self._override_until = None
                else:
                    if self._active_mode != self._manual_override:
                        self._switch_to(self._manual_override, f"manual_override")
                    return self._active_profile

            # Emergency: switch to conservative or disable
            if drawdown_pct >= 8.0 or consecutive_losses >= 4:
                if self._active_mode != StrategyMode.CONSERVATIVE:
                    self._switch_to(
                        StrategyMode.CONSERVATIVE,
                        f"Emergency: dd={drawdown_pct:.1f}% cl={consecutive_losses}"
                    )
                return self._active_profile

            # Determine funding bias
            funding_bias = "neutral"
            if funding_rate is not None:
                if funding_rate > 0.0003:
                    funding_bias = "positive"  # Crowded longs → prefer shorts/mean reversion
                elif funding_rate < -0.0003:
                    funding_bias = "negative"  # Crowded shorts → prefer longs

            # Score each candidate strategy
            scores: Dict[StrategyMode, float] = {}
            regime_lower = regime.lower() if regime else "unknown"

            for mode, profile in STRATEGY_PROFILES.items():
                if mode == StrategyMode.DISABLED:
                    continue

                score = 0.0

                # Regime fitness (0-40 points)
                if regime_lower in profile.suitable_regimes:
                    score += 40
                elif regime_lower == "unknown":
                    score += 15  # Neutral for unknown
                else:
                    score += 5  # Not ideal but not impossible

                # ATR fitness (0-25 points)
                if profile.min_atr_pct <= atr_pct <= profile.max_atr_pct:
                    # Best score when ATR is in the middle of the range
                    range_mid = (profile.min_atr_pct + profile.max_atr_pct) / 2
                    distance = abs(atr_pct - range_mid) / max(profile.max_atr_pct - profile.min_atr_pct, 0.01)
                    score += 25 * (1 - distance * 0.5)
                else:
                    score += 5

                # Recent performance (0-20 points)
                perf = self._performance.get(mode)
                if perf and perf.trades_taken >= 3:
                    if perf.win_rate >= 55:
                        score += 20
                    elif perf.win_rate >= 45:
                        score += 12
                    elif perf.win_rate >= 35:
                        score += 5
                    else:
                        score -= 5  # Penalty for poor performance
                else:
                    score += 10  # Neutral for untested

                # Stability bonus — avoid frequent switching (0-15 points)
                if mode == self._active_mode:
                    score += 15  # Prefer staying in current mode

                # Consecutive loss penalty — push toward conservative
                if consecutive_losses >= 2 and mode == StrategyMode.CONSERVATIVE:
                    score += 10
                elif consecutive_losses >= 2 and mode == StrategyMode.SCALPING:
                    score -= 10  # Avoid scalping when on a losing streak

                scores[mode] = score

            # Select highest scoring mode
            best_mode = max(scores, key=scores.get)
            best_score = scores[best_mode]

            # Only switch if significantly better AND enough time has passed
            current_score = scores.get(self._active_mode, 0)
            time_since_last = (datetime.now(timezone.utc) - self._last_switch_time).total_seconds()

            should_switch = (
                best_mode != self._active_mode
                and best_score > current_score + 10  # Need 10+ point advantage
                and time_since_last > self.MIN_SWITCH_INTERVAL_SEC
            )

            if should_switch:
                self._switch_to(
                    best_mode,
                    f"auto: {regime_lower} atr={atr_pct:.2f}% score={best_score:.0f}>{current_score:.0f}"
                )

            # Update tracking
            self._last_regime = regime_lower
            self._last_atr_pct = atr_pct
            self._last_funding_bias = funding_bias

            return self._active_profile

    # =========================================================================
    # HOT-SWAP MECHANISM
    # =========================================================================

    def _switch_to(self, new_mode: StrategyMode, reason: str):
        """Atomically switch the active strategy. Already under lock."""
        old_mode = self._active_mode
        self._active_mode = new_mode
        self._active_profile = STRATEGY_PROFILES.get(new_mode, STRATEGY_PROFILES[StrategyMode.TREND_FOLLOWING])
        self._last_switch_time = datetime.now(timezone.utc)

        perf = self._performance.get(new_mode)
        if perf:
            perf.times_selected += 1
            perf.last_switch_time = self._last_switch_time

        logger.info(
            f"[ORCHESTRATOR] Strategy switch: {old_mode.value} → {new_mode.value} | "
            f"Reason: {reason}"
        )

        # Notify callbacks
        for cb in self._on_switch_callbacks:
            try:
                cb(old_mode, new_mode, reason)
            except Exception as e:
                logger.error(f"Switch callback error: {e}")

        self._save_state()

    # =========================================================================
    # APPLY PROFILE TO ENGINE
    # =========================================================================

    def apply_to_engine(self, engine) -> dict:
        """
        Apply current strategy profile overrides to the MasterTradingEngine.
        Called each scan cycle to ensure engine parameters match active strategy.

        Returns dict of applied overrides for logging.
        """
        with self._lock:
            profile = self._active_profile
            overrides = {}

            # Agreement score threshold
            if hasattr(engine, 'min_agreement_score'):
                engine.min_agreement_score = profile.min_agreement_score
                overrides['min_agreement_score'] = profile.min_agreement_score

            # Setup gate quality threshold
            if hasattr(engine, 'setup_gate') and hasattr(engine.setup_gate, 'MIN_TRADE_SCORE'):
                engine.setup_gate.MIN_TRADE_SCORE = profile.min_quality_score
                overrides['min_quality_score'] = profile.min_quality_score

            # Weight overrides
            for name, weight in profile.weight_overrides.items():
                attr = f"WEIGHT_{name.upper()}"
                if hasattr(engine, attr):
                    setattr(engine, attr, weight)
                    overrides[attr] = weight

            # R:R multiplier via exhaustion threshold
            if hasattr(engine, 'exhaustion_atr_mult'):
                # More aggressive TP for scalping, wider for trend following
                engine.exhaustion_atr_mult = 2.0 * profile.tp_multiplier
                overrides['exhaustion_atr_mult'] = engine.exhaustion_atr_mult

            return overrides

    def get_risk_overrides(self) -> dict:
        """Get risk parameter overrides from active strategy for the risk engine."""
        with self._lock:
            profile = self._active_profile
            return {
                "sl_multiplier": profile.sl_multiplier,
                "tp_multiplier": profile.tp_multiplier,
                "leverage_range": profile.preferred_leverage_range,
                "max_trades_per_hour": profile.max_trades_per_hour,
            }

    # =========================================================================
    # PERFORMANCE FEEDBACK
    # =========================================================================

    def record_trade_result(self, pnl: float, won: bool):
        """Record trade result for the currently active strategy."""
        with self._lock:
            perf = self._performance.get(self._active_mode)
            if not perf:
                return

            perf.trades_taken += 1
            perf.total_pnl += pnl
            if won:
                perf.wins += 1
                perf.consecutive_losses = 0
            else:
                perf.losses += 1
                perf.consecutive_losses += 1

            self._save_state()

    # =========================================================================
    # MANUAL CONTROLS (from dashboard)
    # =========================================================================

    def set_manual_override(self, mode: str, duration_minutes: int = 60) -> bool:
        """Set manual strategy override from dashboard."""
        with self._lock:
            try:
                new_mode = StrategyMode(mode)
            except ValueError:
                logger.warning(f"Invalid strategy mode: {mode}")
                return False

            if new_mode == StrategyMode.DISABLED:
                self._manual_override = StrategyMode.DISABLED
                self._override_until = None  # Indefinite
                logger.info(f"[ORCHESTRATOR] Trading DISABLED by manual override")
                self._save_state()
                return True

            self._manual_override = new_mode
            self._override_until = datetime.now(timezone.utc) + timedelta(minutes=duration_minutes)
            logger.info(
                f"[ORCHESTRATOR] Manual override: {new_mode.value} for {duration_minutes} min"
            )
            self._save_state()
            return True

    def clear_manual_override(self):
        """Clear manual override, return to auto mode."""
        with self._lock:
            self._manual_override = None
            self._override_until = None
            logger.info("[ORCHESTRATOR] Manual override cleared → auto mode")
            self._save_state()

    def is_trading_enabled(self) -> bool:
        """Check if trading is enabled (not manually disabled)."""
        with self._lock:
            return self._manual_override != StrategyMode.DISABLED

    # =========================================================================
    # CALLBACKS
    # =========================================================================

    def on_strategy_switch(self, callback: Callable):
        """Register callback for strategy switch events."""
        self._on_switch_callbacks.append(callback)

    # =========================================================================
    # REPORTING
    # =========================================================================

    @property
    def active_mode(self) -> StrategyMode:
        return self._active_mode

    @property
    def active_profile(self) -> StrategyProfile:
        return self._active_profile

    def get_status(self) -> dict:
        """Get orchestrator status for dashboard."""
        with self._lock:
            return {
                "active_strategy": self._active_mode.value,
                "active_name": self._active_profile.name,
                "active_description": self._active_profile.description,
                "preferred_timeframe": self._active_profile.preferred_timeframe,
                "leverage_range": list(self._active_profile.preferred_leverage_range),
                "manual_override": self._manual_override.value if self._manual_override else None,
                "override_expires": self._override_until.isoformat() if self._override_until else None,
                "last_regime": self._last_regime,
                "last_atr_pct": self._last_atr_pct,
                "last_switch_time": self._last_switch_time.isoformat(),
                "performance": {
                    mode.value: {
                        "trades": perf.trades_taken,
                        "wins": perf.wins,
                        "losses": perf.losses,
                        "win_rate": perf.win_rate,
                        "total_pnl": perf.total_pnl,
                        "times_selected": perf.times_selected,
                    }
                    for mode, perf in self._performance.items()
                },
                "available_strategies": [
                    {
                        "mode": mode.value,
                        "name": p.name,
                        "description": p.description,
                    }
                    for mode, p in STRATEGY_PROFILES.items()
                ],
            }

    # =========================================================================
    # STATE PERSISTENCE
    # =========================================================================

    def _load_state(self):
        if not os.path.exists(self.STATE_FILE):
            return
        try:
            with open(self.STATE_FILE, 'r') as f:
                data = json.load(f)

            # Restore active mode
            if data.get('active_mode'):
                try:
                    self._active_mode = StrategyMode(data['active_mode'])
                    self._active_profile = STRATEGY_PROFILES.get(
                        self._active_mode, STRATEGY_PROFILES[StrategyMode.TREND_FOLLOWING]
                    )
                except ValueError:
                    pass

            # Restore performance
            for mode_str, perf_data in data.get('performance', {}).items():
                try:
                    mode = StrategyMode(mode_str)
                    if mode in self._performance:
                        p = self._performance[mode]
                        p.trades_taken = perf_data.get('trades', 0)
                        p.wins = perf_data.get('wins', 0)
                        p.losses = perf_data.get('losses', 0)
                        p.total_pnl = perf_data.get('total_pnl', 0.0)
                        p.times_selected = perf_data.get('times_selected', 0)
                except ValueError:
                    pass

            # Restore manual override
            override = data.get('manual_override')
            if override:
                try:
                    self._manual_override = StrategyMode(override)
                    exp = data.get('override_until')
                    if exp:
                        self._override_until = datetime.fromisoformat(exp)
                except (ValueError, TypeError):
                    pass

            logger.info(f"[ORCHESTRATOR] State restored: active={self._active_mode.value}")
        except Exception as e:
            logger.error(f"[ORCHESTRATOR] State load failed: {e}")

    def _save_state(self):
        try:
            os.makedirs(os.path.dirname(self.STATE_FILE), exist_ok=True)
            data = {
                'active_mode': self._active_mode.value,
                'manual_override': self._manual_override.value if self._manual_override else None,
                'override_until': self._override_until.isoformat() if self._override_until else None,
                'last_regime': self._last_regime,
                'last_atr_pct': self._last_atr_pct,
                'last_switch_time': self._last_switch_time.isoformat(),
                'performance': {
                    mode.value: {
                        'trades': perf.trades_taken,
                        'wins': perf.wins,
                        'losses': perf.losses,
                        'total_pnl': perf.total_pnl,
                        'times_selected': perf.times_selected,
                    }
                    for mode, perf in self._performance.items()
                },
                'updated': datetime.now(timezone.utc).isoformat(),
            }
            with open(self.STATE_FILE, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"[ORCHESTRATOR] State save failed: {e}")


# Singleton accessor
_instance: Optional[StrategyOrchestrator] = None
_instance_lock = threading.Lock()


def get_strategy_orchestrator() -> StrategyOrchestrator:
    """Get or create the singleton StrategyOrchestrator."""
    global _instance
    if _instance is None:
        with _instance_lock:
            if _instance is None:
                _instance = StrategyOrchestrator()
    return _instance
