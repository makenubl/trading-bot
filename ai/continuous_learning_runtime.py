from __future__ import annotations

import json
import math
import os
import random
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _bucket_context(volatility_regime: str, market_session: str, trend_bucket: str) -> str:
    return f"{volatility_regime}|{market_session}|{trend_bucket}"


@dataclass
class BetaStat:
    alpha: float = 1.0
    beta: float = 1.0

    def update(self, success: bool, weight: float = 1.0) -> None:
        if success:
            self.alpha += weight
        else:
            self.beta += weight

    @property
    def mean(self) -> float:
        denom = self.alpha + self.beta
        return self.alpha / denom if denom > 0 else 0.5

    @property
    def samples(self) -> float:
        return self.alpha + self.beta - 2.0


class FastAdaptiveControl:
    """Layer 1: minute-level bounded behavior updates from rolling outcomes."""

    def __init__(self) -> None:
        self.window = int(getattr(settings, "CONTINUOUS_AI_FAST_WINDOW", 200))
        self.min_samples = int(getattr(settings, "CONTINUOUS_AI_FAST_MIN_SAMPLES", 8))
        self.global_hist: Deque[int] = deque(maxlen=self.window)
        self.symbol_hist: Dict[str, Deque[int]] = defaultdict(lambda: deque(maxlen=self.window))
        self.symbol_hour_hist: Dict[str, Dict[int, Deque[int]]] = defaultdict(lambda: defaultdict(lambda: deque(maxlen=self.window // 2)))

    def update(self, symbol: str, hour_utc: int, success: bool) -> None:
        val = 1 if success else 0
        self.global_hist.append(val)
        self.symbol_hist[symbol].append(val)
        self.symbol_hour_hist[symbol][hour_utc].append(val)

    def _rate(self, hist: Deque[int]) -> float:
        if not hist:
            return 0.5
        return sum(hist) / len(hist)

    def get_bias(self, symbol: str, hour_utc: int) -> Dict[str, Any]:
        base_rate = self._rate(self.global_hist)
        sym_hist = self.symbol_hist.get(symbol, deque())
        hr_hist = self.symbol_hour_hist.get(symbol, {}).get(hour_utc, deque())

        sym_rate = self._rate(sym_hist)
        hr_rate = self._rate(hr_hist)

        sym_ready = len(sym_hist) >= self.min_samples
        hr_ready = len(hr_hist) >= max(4, self.min_samples // 2)

        sym_edge = (sym_rate - base_rate) if sym_ready else 0.0
        hr_edge = (hr_rate - base_rate) if hr_ready else 0.0
        total_edge = sym_edge * 0.7 + hr_edge * 0.3

        agreement_boost = _clamp(total_edge * 0.12, -0.05, 0.05)
        signal_strength_multiplier = _clamp(1.0 + total_edge * 0.20, 0.92, 1.08)
        min_threshold_delta = _clamp(-total_edge * 0.10, -0.03, 0.03)

        notes = []
        if sym_ready:
            notes.append(f"L1 sym_edge={sym_edge:+.3f}")
        if hr_ready:
            notes.append(f"L1 hr_edge={hr_edge:+.3f}")

        return {
            "agreement_boost": round(agreement_boost, 4),
            "signal_strength_multiplier": round(signal_strength_multiplier, 4),
            "min_threshold_delta": round(min_threshold_delta, 4),
            "base_rate": round(base_rate, 4),
            "symbol_rate": round(sym_rate, 4),
            "hour_rate": round(hr_rate, 4),
            "symbol_samples": len(sym_hist),
            "hour_samples": len(hr_hist),
            "notes": notes,
        }


class OnlineSymbolHourEdgeModel:
    """Layer 2A: online Bayesian symbol-hour edge model (incremental, no retrain)."""

    def __init__(self) -> None:
        self.global_stat = BetaStat()
        self.symbol_stats: Dict[str, BetaStat] = defaultdict(BetaStat)
        self.symbol_hour_stats: Dict[str, Dict[int, BetaStat]] = defaultdict(lambda: defaultdict(BetaStat))

    def update(self, symbol: str, hour_utc: int, success: bool, weight: float = 1.0) -> None:
        self.global_stat.update(success, weight)
        self.symbol_stats[symbol].update(success, weight)
        self.symbol_hour_stats[symbol][hour_utc].update(success, weight)

    def probability(self, symbol: str, hour_utc: int, min_symbol_samples: int, min_hour_samples: int) -> Dict[str, float]:
        g = self.global_stat.mean
        s = self.symbol_stats[symbol]
        h = self.symbol_hour_stats[symbol][hour_utc]

        sym_conf = _clamp(s.samples / max(1.0, float(min_symbol_samples)), 0.0, 1.0)
        hr_conf = _clamp(h.samples / max(1.0, float(min_hour_samples)), 0.0, 1.0)

        sym_p = s.mean
        hr_p = h.mean

        blended = (g * (1.0 - sym_conf) + sym_p * sym_conf) * 0.7 + (g * (1.0 - hr_conf) + hr_p * hr_conf) * 0.3
        return {
            "global": g,
            "symbol": sym_p,
            "hour": hr_p,
            "blended": _clamp(blended, 0.01, 0.99),
            "symbol_samples": s.samples,
            "hour_samples": h.samples,
        }


class ContextualBandit:
    """Layer 2B: contextual multi-armed bandit (Thompson/UCB) for coin prioritization."""

    def __init__(self) -> None:
        self.method = str(getattr(settings, "CONTINUOUS_AI_BANDIT_METHOD", "thompson")).lower().strip()
        self.symbol_context_stats: Dict[str, Dict[str, BetaStat]] = defaultdict(lambda: defaultdict(BetaStat))
        self.total_pulls = 0

    def update(self, symbol: str, context_key: str, success: bool, weight: float = 1.0) -> None:
        self.total_pulls += 1
        self.symbol_context_stats[symbol][context_key].update(success, weight)

    def score(self, symbol: str, context_key: str) -> Tuple[float, float]:
        stat = self.symbol_context_stats[symbol][context_key]
        if self.method == "ucb":
            pulls = max(1.0, stat.samples)
            ucb = stat.mean + math.sqrt(2.0 * math.log(max(2.0, self.total_pulls + 1)) / pulls)
            conf = _clamp(pulls / 24.0, 0.0, 1.0)
            return ucb, conf

        # Default Thompson Sampling
        draw = random.betavariate(max(1e-6, stat.alpha), max(1e-6, stat.beta))
        conf = _clamp(stat.samples / 24.0, 0.0, 1.0)
        return draw, conf


class BoundedLeverageIntelligence:
    """Layer 3: bounded leverage proposal from confidence/context/drawdown."""

    def __init__(self) -> None:
        self.min_leverage = int(getattr(settings, "CONTINUOUS_AI_MIN_LEVERAGE", 2))
        self.max_leverage = int(getattr(settings, "CONTINUOUS_AI_MAX_LEVERAGE", 8))
        self.drawdown_reduce_start = float(getattr(settings, "CONTINUOUS_AI_DD_REDUCE_START", 0.06))
        self.drawdown_hard_cap = float(getattr(settings, "CONTINUOUS_AI_DD_HARD_CAP", 0.12))

    def suggest(
        self,
        base_leverage: int,
        confidence: float,
        volatility_regime: str,
        liquidity_score: float,
        drawdown_pct: float,
        aggressiveness: float,
    ) -> Dict[str, Any]:
        base = float(base_leverage)
        conf_term = _clamp((confidence - 0.5) * 2.0, -1.0, 1.0)
        liq_term = _clamp((liquidity_score - 0.5) * 2.0, -1.0, 1.0)

        vol_mult = {
            "high": 0.75,
            "extreme": 0.60,
            "normal": 1.0,
            "low": 1.08,
        }.get((volatility_regime or "normal").lower(), 1.0)

        proposed = base * (1.0 + conf_term * 0.28 * aggressiveness + liq_term * 0.18 * aggressiveness)
        proposed *= vol_mult

        if drawdown_pct >= self.drawdown_reduce_start:
            dd_span = max(1e-6, self.drawdown_hard_cap - self.drawdown_reduce_start)
            dd_factor = _clamp(1.0 - (drawdown_pct - self.drawdown_reduce_start) / dd_span, 0.45, 1.0)
            proposed *= dd_factor

        bounded = int(round(_clamp(proposed, self.min_leverage, self.max_leverage)))
        return {
            "leverage": bounded,
            "base": int(base_leverage),
            "vol_mult": round(vol_mult, 3),
            "drawdown_pct": round(drawdown_pct, 4),
        }


class SafetyGovernor:
    """Global safety and governance controls for learning."""

    def __init__(self) -> None:
        self.freeze_threshold = float(getattr(settings, "CONTINUOUS_AI_FREEZE_DRAWDOWN", 0.09))
        self.manual_freeze = False
        self.learning_frozen = False
        self.safety_mode = False
        self.last_alert: Optional[str] = None

    def evaluate(self, drawdown_pct: float) -> Dict[str, Any]:
        auto_freeze = drawdown_pct >= self.freeze_threshold
        self.learning_frozen = bool(self.manual_freeze or auto_freeze)
        self.safety_mode = bool(auto_freeze)
        if auto_freeze:
            self.last_alert = f"Learning frozen: drawdown {drawdown_pct*100:.2f}% >= {self.freeze_threshold*100:.2f}%"
        return {
            "learning_frozen": self.learning_frozen,
            "manual_freeze": self.manual_freeze,
            "safety_mode": self.safety_mode,
            "drawdown_pct": round(drawdown_pct, 4),
            "alert": self.last_alert,
        }


class ContinuousLearningRuntime:
    """Orchestrates all 4 layers, persists state, and exposes explainable runtime state."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.state_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "continuous_ai_state.json")

        self.enabled = bool(getattr(settings, "CONTINUOUS_AI_ENABLED", True))
        self.layer_enabled = {
            "layer1": bool(getattr(settings, "CONTINUOUS_AI_LAYER1_ENABLED", True)),
            "layer2": bool(getattr(settings, "CONTINUOUS_AI_LAYER2_ENABLED", True)),
            "layer3": bool(getattr(settings, "CONTINUOUS_AI_LAYER3_ENABLED", True)),
            "layer4": True,
        }
        self.aggressiveness = float(getattr(settings, "CONTINUOUS_AI_AGGRESSIVENESS", 0.55))

        self.min_symbol_samples = int(getattr(settings, "CONTINUOUS_AI_MIN_SYMBOL_SAMPLES", 12))
        self.min_hour_samples = int(getattr(settings, "CONTINUOUS_AI_MIN_HOUR_SAMPLES", 20))

        self.fast = FastAdaptiveControl()
        self.edge = OnlineSymbolHourEdgeModel()
        self.bandit = ContextualBandit()
        self.leverage_ai = BoundedLeverageIntelligence()
        self.safety = SafetyGovernor()

        self.scan_cycle = 0
        self.last_snapshot_at = _now_iso()
        self.last_market_regime = "unknown"
        self.last_prioritized: List[str] = []
        self.last_context: Dict[str, Any] = {}
        self.exploration_ratio = 0.0

        self.timeline: Deque[Dict[str, Any]] = deque(maxlen=1000)
        self.decision_log: Deque[Dict[str, Any]] = deque(maxlen=300)
        self.shadow_stats = {
            "live_total": 0,
            "live_success": 0,
            "shadow_total": 0,
            "shadow_success": 0,
            "promotion_count": 0,
            "rollback_count": 0,
            "last_promotion_reason": "",
            "last_rollback_reason": "",
        }

        self._load_state()

    def _load_state(self) -> None:
        try:
            if not os.path.exists(self.state_path):
                return
            with open(self.state_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            self.scan_cycle = int(payload.get("scan_cycle", 0))
            self.last_snapshot_at = payload.get("last_snapshot_at", _now_iso())
            self.last_market_regime = payload.get("last_market_regime", "unknown")
            self.last_prioritized = list(payload.get("last_prioritized", []))
            self.exploration_ratio = float(payload.get("exploration_ratio", 0.0))
            self.aggressiveness = float(payload.get("aggressiveness", self.aggressiveness))
            self.layer_enabled.update(payload.get("layer_enabled", {}))
            self.shadow_stats.update(payload.get("shadow_stats", {}))
            for item in payload.get("timeline", [])[-500:]:
                self.timeline.append(item)
            for item in payload.get("decision_log", [])[-200:]:
                self.decision_log.append(item)
        except Exception as exc:
            logger.warning(f"Continuous AI state load failed: {exc}")

    def _save_state(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            payload = {
                "scan_cycle": self.scan_cycle,
                "last_snapshot_at": self.last_snapshot_at,
                "last_market_regime": self.last_market_regime,
                "last_prioritized": self.last_prioritized[:100],
                "exploration_ratio": self.exploration_ratio,
                "aggressiveness": self.aggressiveness,
                "layer_enabled": self.layer_enabled,
                "shadow_stats": self.shadow_stats,
                "timeline": list(self.timeline)[-500:],
                "decision_log": list(self.decision_log)[-200:],
            }
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning(f"Continuous AI state save failed: {exc}")

    def _market_session(self, hour_utc: int) -> str:
        if 0 <= hour_utc < 8:
            return "asia"
        if 8 <= hour_utc < 16:
            return "europe"
        return "us"

    def _trend_bucket(self, trend_strength: float) -> str:
        if trend_strength >= 0.65:
            return "strong"
        if trend_strength >= 0.45:
            return "moderate"
        return "weak"

    def _vol_regime(self, volatility_score: float) -> str:
        if volatility_score >= 0.85:
            return "extreme"
        if volatility_score >= 0.65:
            return "high"
        if volatility_score <= 0.30:
            return "low"
        return "normal"

    def build_context(self, hour_utc: int, market_regime: str, trend_strength: float, volatility_score: float) -> Dict[str, Any]:
        session = self._market_session(hour_utc)
        trend_bucket = self._trend_bucket(trend_strength)
        vol_regime = self._vol_regime(volatility_score)
        return {
            "hour_utc": int(hour_utc),
            "market_regime": (market_regime or "unknown").lower(),
            "trend_strength": float(trend_strength),
            "trend_bucket": trend_bucket,
            "volatility_score": float(volatility_score),
            "volatility_regime": vol_regime,
            "market_session": session,
            "context_key": _bucket_context(vol_regime, session, trend_bucket),
        }

    def evaluate_safety(self, drawdown_pct: float) -> Dict[str, Any]:
        with self.lock:
            out = self.safety.evaluate(drawdown_pct)
            self.timeline.append({"ts": _now_iso(), "type": "safety", **out})
            self._save_state()
            return out

    def rank_symbols(self, symbols: List[str], context: Dict[str, Any]) -> List[str]:
        if not symbols:
            return symbols
        with self.lock:
            if not self.enabled or self.safety.learning_frozen or not self.layer_enabled.get("layer2", True):
                return list(symbols)

            key = context.get("context_key", "normal|us|weak")
            scored = []
            explore_n = max(1, int(len(symbols) * _clamp(0.12 + (1.0 - self.aggressiveness) * 0.20, 0.08, 0.35)))

            for symbol in symbols:
                bandit_score, bandit_conf = self.bandit.score(symbol, key)
                edge = self.edge.probability(symbol, int(context.get("hour_utc", 0)), self.min_symbol_samples, self.min_hour_samples)
                blended_score = bandit_score * 0.7 + edge["blended"] * 0.3
                scored.append((symbol, blended_score, bandit_conf, edge["blended"]))

            scored.sort(key=lambda x: x[1], reverse=True)
            head = [x[0] for x in scored[: max(1, len(scored) - explore_n)]]
            tail = [x[0] for x in scored[max(1, len(scored) - explore_n):]]
            random.shuffle(tail)
            prioritized = head + tail
            self.exploration_ratio = len(tail) / max(1, len(prioritized))
            self.last_prioritized = prioritized[:]
            self.last_context = dict(context)
            return prioritized

    def get_trade_bias(self, symbol: str, context: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            hour_utc = int(context.get("hour_utc", 0))
            reasons: List[str] = []

            l1 = self.fast.get_bias(symbol, hour_utc) if self.layer_enabled.get("layer1", True) else {
                "agreement_boost": 0.0,
                "signal_strength_multiplier": 1.0,
                "min_threshold_delta": 0.0,
                "notes": ["L1 disabled"],
            }
            reasons.extend(l1.get("notes", []))

            edge = self.edge.probability(symbol, hour_utc, self.min_symbol_samples, self.min_hour_samples)
            l2_adj = (edge["blended"] - edge["global"]) if self.layer_enabled.get("layer2", True) else 0.0
            reasons.append(f"L2 edge={l2_adj:+.3f}")

            agreement_boost = l1["agreement_boost"] + _clamp(l2_adj * 0.10, -0.03, 0.03)
            strength_mult = l1["signal_strength_multiplier"] * _clamp(1.0 + l2_adj * 0.12, 0.94, 1.06)
            threshold_delta = l1["min_threshold_delta"] + _clamp(-l2_adj * 0.08, -0.02, 0.02)

            out = {
                "agreement_boost": round(_clamp(agreement_boost, -0.08, 0.08), 4),
                "signal_strength_multiplier": round(_clamp(strength_mult, 0.90, 1.10), 4),
                "min_threshold_delta": round(_clamp(threshold_delta, -0.05, 0.05), 4),
                "confidence_score": round(edge["blended"], 4),
                "reasons": reasons,
                "layers": {
                    "layer1": l1,
                    "layer2": edge,
                },
            }
            return out

    def suggest_leverage(self, symbol: str, base_leverage: int, signal_confidence: float, context: Dict[str, Any], liquidity_score: float, drawdown_pct: float) -> Dict[str, Any]:
        with self.lock:
            if not self.layer_enabled.get("layer3", True):
                return {"leverage": int(base_leverage), "base": int(base_leverage), "disabled": True}
            return self.leverage_ai.suggest(
                base_leverage=base_leverage,
                confidence=signal_confidence,
                volatility_regime=str(context.get("volatility_regime", "normal")),
                liquidity_score=float(liquidity_score),
                drawdown_pct=float(drawdown_pct),
                aggressiveness=float(self.aggressiveness),
            )

    def record_decision(self, decision: Dict[str, Any]) -> None:
        with self.lock:
            enriched = {"ts": _now_iso(), **decision}
            self.decision_log.append(enriched)
            self.timeline.append({"ts": enriched["ts"], "type": "decision", "symbol": decision.get("symbol"), "action": decision.get("action"), "reason": decision.get("reason")})
            self._save_state()

    def record_trade_outcome(self, symbol: str, hour_utc: int, success: bool, pnl: float, context: Dict[str, Any], live_taken: bool = True, shadow_taken: bool = True) -> None:
        with self.lock:
            if not self.safety.learning_frozen and self.enabled:
                self.fast.update(symbol, hour_utc, success)
                self.edge.update(symbol, hour_utc, success)
                self.bandit.update(symbol, str(context.get("context_key", "normal|us|weak")), success)

            if live_taken:
                self.shadow_stats["live_total"] += 1
                if success:
                    self.shadow_stats["live_success"] += 1
            if shadow_taken:
                self.shadow_stats["shadow_total"] += 1
                if success:
                    self.shadow_stats["shadow_success"] += 1

            self.timeline.append({
                "ts": _now_iso(),
                "type": "outcome",
                "symbol": symbol,
                "success": bool(success),
                "pnl": round(float(pnl), 6),
                "hour": int(hour_utc),
            })
            self._save_state()

    def on_scan_cycle(self, market_regime: str) -> None:
        with self.lock:
            self.scan_cycle += 1
            self.last_market_regime = market_regime
            self.last_snapshot_at = _now_iso()
            self._save_state()

    def set_control(self, layer: str, enabled: Optional[bool] = None, freeze_learning: Optional[bool] = None, aggressiveness: Optional[float] = None) -> Dict[str, Any]:
        with self.lock:
            if layer in self.layer_enabled and enabled is not None:
                self.layer_enabled[layer] = bool(enabled)
            if freeze_learning is not None:
                self.safety.manual_freeze = bool(freeze_learning)
            if aggressiveness is not None:
                self.aggressiveness = _clamp(float(aggressiveness), 0.1, 1.0)
            self._save_state()
            return self.get_runtime_snapshot()

    def get_runtime_snapshot(self) -> Dict[str, Any]:
        with self.lock:
            global_rate = self.edge.global_stat.mean
            symbols = []
            for symbol, st in list(self.edge.symbol_stats.items())[:80]:
                symbols.append({
                    "symbol": symbol,
                    "prob": round(st.mean, 4),
                    "samples": round(st.samples, 2),
                })
            symbols.sort(key=lambda x: (x["prob"], x["samples"]), reverse=True)

            hour_probs = []
            for hour in range(24):
                agg = []
                for sym in self.edge.symbol_hour_stats.keys():
                    stat = self.edge.symbol_hour_stats[sym].get(hour)
                    if stat and stat.samples > 0:
                        agg.append(stat.mean)
                mean_h = sum(agg) / len(agg) if agg else global_rate
                hour_probs.append({"hour": hour, "prob": round(mean_h, 4), "count": len(agg)})

            live_total = max(1, self.shadow_stats["live_total"])
            shadow_total = max(1, self.shadow_stats["shadow_total"])

            return {
                "timestamp": _now_iso(),
                "enabled": self.enabled,
                "scan_cycle": self.scan_cycle,
                "system_state": {
                    "learning_frozen": self.safety.learning_frozen,
                    "manual_freeze": self.safety.manual_freeze,
                    "safety_mode": self.safety.safety_mode,
                    "market_regime": self.last_market_regime,
                    "prioritized_symbols": self.last_prioritized[:20],
                    "current_context": self.last_context,
                    "exploration_ratio": round(self.exploration_ratio, 4),
                    "aggressiveness": round(self.aggressiveness, 3),
                    "layer_enabled": dict(self.layer_enabled),
                },
                "learning_insights": {
                    "global_success_prob": round(global_rate, 4),
                    "symbol_probs": symbols[:30],
                    "hour_probs": hour_probs,
                    "learning_rate_dynamic": round(_clamp(0.15 + self.aggressiveness * 0.35, 0.1, 0.5), 4),
                    "exploit_ratio": round(1.0 - self.exploration_ratio, 4),
                },
                "decision_explanations": list(self.decision_log)[-50:],
                "risk_safety": {
                    "learning_frozen": self.safety.learning_frozen,
                    "safety_mode": self.safety.safety_mode,
                    "last_alert": self.safety.last_alert,
                    "active_constraints": {
                        "min_leverage": self.leverage_ai.min_leverage,
                        "max_leverage": self.leverage_ai.max_leverage,
                        "freeze_drawdown_threshold": self.safety.freeze_threshold,
                    },
                    "rollback_count": self.shadow_stats.get("rollback_count", 0),
                },
                "shadow_mode": {
                    **self.shadow_stats,
                    "live_success_rate": round(self.shadow_stats["live_success"] / live_total, 4),
                    "shadow_success_rate": round(self.shadow_stats["shadow_success"] / shadow_total, 4),
                },
                "timeline": list(self.timeline)[-200:],
            }


_RUNTIME_SINGLETON: Optional[ContinuousLearningRuntime] = None


def get_continuous_learning_runtime() -> ContinuousLearningRuntime:
    global _RUNTIME_SINGLETON
    if _RUNTIME_SINGLETON is None:
        _RUNTIME_SINGLETON = ContinuousLearningRuntime()
    return _RUNTIME_SINGLETON
