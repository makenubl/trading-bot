import os
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Dict, List, Optional

from config import settings
from utils.approved_trade_history import get_approved_history
from utils.logger import get_logger


logger = get_logger(__name__)


def _parse_hour(ts: Optional[str]) -> Optional[int]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.astimezone(timezone.utc).hour)
    except Exception:
        return None


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


class ApprovedTradeLearner:
    """
    Learns symbol/hour execution quality from approved trade outcomes.

    This learner focuses on what the system can directly optimize now:
    - Which symbols convert approved signals into actual executions more reliably
    - Which UTC hours show better conversion quality
    """

    def __init__(self):
        self.enabled = bool(getattr(settings, "APPROVED_LEARNING_ENABLED", True))
        self.lookback = int(getattr(settings, "APPROVED_LEARNING_LOOKBACK", 1200))
        self.refresh_seconds = int(getattr(settings, "APPROVED_LEARNING_REFRESH_SECONDS", 90))
        self.min_symbol_samples = int(getattr(settings, "APPROVED_LEARNING_MIN_SYMBOL_SAMPLES", 8))
        self.min_hour_samples = int(getattr(settings, "APPROVED_LEARNING_MIN_HOUR_SAMPLES", 24))
        self.hour_gate_enabled = bool(getattr(settings, "APPROVED_LEARNING_HOUR_GATE", True))

        self._lock = Lock()
        self._last_refresh_ts = 0.0
        self._global_rate = 0.5
        self._symbol_stats: Dict[str, Dict[str, float]] = {}
        self._hour_stats: Dict[int, Dict[str, float]] = {}

    def _now_ts(self) -> float:
        return datetime.now(timezone.utc).timestamp()

    def _is_noise_reason(self, reason: str) -> bool:
        if not reason:
            return False
        reason_l = reason.lower()
        noise_tokens = [
            "already have open position",
            "position already exists on exchange",
            "signal reversal",
            "cannot afford",
            "min notional",
            "order manager returned no execution result",
            "scan timeout",
        ]
        return any(token in reason_l for token in noise_tokens)

    def _refresh_locked(self) -> None:
        entries = get_approved_history(limit=self.lookback)
        if not entries:
            self._global_rate = 0.5
            self._symbol_stats = {}
            self._hour_stats = {}
            self._last_refresh_ts = self._now_ts()
            return

        symbol_tmp: Dict[str, Dict[str, float]] = {}
        hour_tmp: Dict[int, Dict[str, float]] = {}

        global_attempts = 0.0
        global_success = 0.0

        for entry in entries:
            outcome = str(entry.get("outcome") or "").lower()
            if outcome in {"", "pending"}:
                continue

            reason = str(entry.get("outcome_reason") or "")
            if outcome == "not_taken" and self._is_noise_reason(reason):
                continue

            symbol = str(entry.get("symbol") or "").upper()
            if not symbol:
                continue

            setup_grade = str(entry.get("setup_grade") or "").upper()
            agreement_score = _to_float(entry.get("agreement_score"), 0.5)
            strength = _to_float(entry.get("signal_strength"), 0.5)

            weight = 1.0
            if setup_grade == "A+":
                weight += 0.25
            elif setup_grade == "A":
                weight += 0.15
            if agreement_score >= 0.75:
                weight += 0.10
            if strength >= 0.8:
                weight += 0.05

            success = 1.0 if outcome == "taken" else 0.0

            sym_stats = symbol_tmp.setdefault(symbol, {"attempts": 0.0, "success": 0.0})
            sym_stats["attempts"] += weight
            sym_stats["success"] += weight * success

            approved_at = entry.get("approved_at")
            hour = _parse_hour(approved_at)
            if hour is not None:
                hr_stats = hour_tmp.setdefault(hour, {"attempts": 0.0, "success": 0.0})
                hr_stats["attempts"] += weight
                hr_stats["success"] += weight * success

            global_attempts += weight
            global_success += weight * success

        # Laplace smoothing to avoid brittle jumps
        self._global_rate = (global_success + 1.0) / (global_attempts + 2.0) if global_attempts > 0 else 0.5

        self._symbol_stats = {}
        for symbol, st in symbol_tmp.items():
            attempts = st["attempts"]
            success = st["success"]
            rate = (success + 1.0) / (attempts + 2.0)
            self._symbol_stats[symbol] = {
                "attempts": attempts,
                "success": success,
                "rate": rate,
                "edge": rate - self._global_rate,
            }

        self._hour_stats = {}
        for hour, st in hour_tmp.items():
            attempts = st["attempts"]
            success = st["success"]
            rate = (success + 1.0) / (attempts + 2.0)
            self._hour_stats[hour] = {
                "attempts": attempts,
                "success": success,
                "rate": rate,
                "edge": rate - self._global_rate,
            }

        self._last_refresh_ts = self._now_ts()

    def refresh_if_due(self, force: bool = False) -> None:
        if not self.enabled:
            return
        with self._lock:
            now = self._now_ts()
            if not force and (now - self._last_refresh_ts) < self.refresh_seconds:
                return
            self._refresh_locked()

    def rank_symbols(self, symbols: List[str]) -> List[str]:
        if not self.enabled or not symbols:
            return symbols
        self.refresh_if_due()

        def _score(symbol: str) -> float:
            st = self._symbol_stats.get(symbol.upper())
            if not st:
                return self._global_rate
            attempts = st.get("attempts", 0.0)
            confidence = min(1.0, attempts / max(1.0, float(self.min_symbol_samples)))
            return float(st.get("rate", self._global_rate)) * (0.4 + 0.6 * confidence)

        # Stable sort: best score first, preserve original order for ties
        return sorted(symbols, key=lambda s: _score(s), reverse=True)

    def is_hour_favorable(self, hour_utc: int) -> bool:
        if not self.enabled or not self.hour_gate_enabled:
            return True
        self.refresh_if_due()
        st = self._hour_stats.get(int(hour_utc))
        if not st:
            return True
        attempts = st.get("attempts", 0.0)
        if attempts < self.min_hour_samples:
            return True

        rate = float(st.get("rate", self._global_rate))
        # Allow hours close to baseline; block clearly weaker windows.
        return rate >= max(0.35, self._global_rate - 0.08)

    def get_engine_bias(self, symbol: str, hour_utc: Optional[int] = None) -> Dict[str, Any]:
        if not self.enabled:
            return {}

        self.refresh_if_due()
        symbol_u = (symbol or "").upper()
        hour = datetime.now(timezone.utc).hour if hour_utc is None else int(hour_utc)

        sym = self._symbol_stats.get(symbol_u)
        hr = self._hour_stats.get(hour)

        agreement_boost = 0.0
        min_threshold_delta = 0.0
        signal_strength_multiplier = 1.0
        notes: List[str] = []

        if sym and sym.get("attempts", 0.0) >= self.min_symbol_samples:
            edge = float(sym.get("edge", 0.0))
            agreement_boost += max(-0.04, min(0.04, edge * 0.20))
            min_threshold_delta += max(-0.03, min(0.03, -edge * 0.15))
            signal_strength_multiplier *= max(0.92, min(1.08, 1.0 + edge * 0.15))
            notes.append(f"sym_edge={edge:+.3f}")

        if hr and hr.get("attempts", 0.0) >= self.min_hour_samples:
            edge = float(hr.get("edge", 0.0))
            agreement_boost += max(-0.03, min(0.03, edge * 0.15))
            min_threshold_delta += max(-0.02, min(0.02, -edge * 0.10))
            signal_strength_multiplier *= max(0.95, min(1.05, 1.0 + edge * 0.10))
            notes.append(f"hour_edge={edge:+.3f}")

        return {
            "agreement_boost": round(agreement_boost, 4),
            "min_threshold_delta": round(min_threshold_delta, 4),
            "signal_strength_multiplier": round(signal_strength_multiplier, 4),
            "notes": notes,
            "global_rate": round(self._global_rate, 4),
        }


_learner_singleton: Optional[ApprovedTradeLearner] = None


def get_approved_trade_learner() -> ApprovedTradeLearner:
    global _learner_singleton
    if _learner_singleton is None:
        _learner_singleton = ApprovedTradeLearner()
    return _learner_singleton
