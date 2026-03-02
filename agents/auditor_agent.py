"""
Post-Trade Auditor — Observer & Learner
=========================================
Records EVERY supervisor decision (approved AND rejected).
Computes performance by regime / strategy / hour / weekday.
Provides adaptive parameter adjustments fed back into Strategy Agent.

Storage: JSON-based trade journal at data/trade_journal.json
         Stats cache at data/auditor_stats.json

100 % free, open-source — uses only Python stdlib + numpy.
"""
from __future__ import annotations

import json
import os
import time
import threading
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from utils.logger import get_logger

logger = get_logger("agent.auditor")

JOURNAL_PATH = os.path.join("data", "trade_journal.json")
STATS_PATH = os.path.join("data", "auditor_stats.json")
MAX_JOURNAL_SIZE = 2000  # Keep last N decisions


class AuditorAgent:
    """
    Observer agent — learns from every decision the supervisor makes.

    Flow:
      1. record_decision() — called by Supervisor for EVERY tick
      2. record_outcome()  — called when a trade closes (win/loss/pnl)
      3. get_adjustments()  — StrategyAgent queries this for learned biases
      4. _recompute_stats() — periodic aggregation
    """

    NAME = "auditor"

    def __init__(self):
        self._lock = threading.Lock()
        self._journal: List[dict] = []       # In-memory decision log
        self._outcomes: Dict[str, dict] = {}  # token → outcome
        self._stats: Dict[str, Any] = {}     # Aggregated performance stats
        self._dirty = False
        self._last_save = 0
        self._last_recompute = 0
        self._load()

    # ==================================================================
    # Public API
    # ==================================================================

    def record_decision(self, decision) -> None:
        """
        Record a supervisor decision (trade or no-trade).

        Args:
            decision: SupervisorDecision dataclass or dict
        """
        with self._lock:
            entry = self._decision_to_dict(decision)
            self._journal.append(entry)
            if len(self._journal) > MAX_JOURNAL_SIZE:
                self._journal = self._journal[-MAX_JOURNAL_SIZE:]
            self._dirty = True
            self._maybe_save()

    def record_outcome(self, token_or_symbol: str, won: bool, pnl: float,
                       pnl_pct: float = 0.0, duration_s: float = 0,
                       side: str = "", extra: dict = None) -> None:
        """
        Record the outcome of a closed trade.

        Args:
            token_or_symbol: Approval token (SUP-xxx) or symbol
            won: True if profitable
            pnl: Realized PnL in USD
            pnl_pct: PnL as percentage
            duration_s: Trade duration in seconds
            side: LONG or SHORT
            extra: Additional data dict
        """
        with self._lock:
            outcome = {
                "token": token_or_symbol,
                "won": won,
                "pnl": pnl,
                "pnl_pct": pnl_pct,
                "duration_s": duration_s,
                "side": side,
                "closed_at": datetime.now(timezone.utc).isoformat(),
                "extra": extra or {},
            }
            self._outcomes[token_or_symbol] = outcome

            # Attach outcome to journal entry
            for entry in reversed(self._journal):
                if (entry.get("token") == token_or_symbol or
                        entry.get("symbol") == token_or_symbol):
                    entry["outcome"] = outcome
                    break

            self._dirty = True
            self._maybe_save()

            # Trigger stats recompute
            self._recompute_stats()

    def get_adjustments(self, strategy_name: str, regime: str) -> dict:
        """
        Return learned parameter adjustments for a strategy+regime combo.

        Returns dict with:
          - size_factor: float (0.5 to 1.5)
          - confidence_penalty: float (0 to 0.3)
          - notes: list of str
        """
        key = f"{strategy_name}_{regime}"
        with self._lock:
            adj = self._stats.get("adjustments", {}).get(key)
            if adj:
                return adj

        # Default: no adjustment
        return {
            "size_factor": 1.0,
            "confidence_penalty": 0.0,
            "notes": ["No data yet — using defaults"],
        }

    def get_performance_summary(self) -> dict:
        """Return current performance stats for dashboard display."""
        with self._lock:
            return {
                "total_decisions": len(self._journal),
                "total_trades": self._stats.get("total_trades", 0),
                "total_wins": self._stats.get("total_wins", 0),
                "total_losses": self._stats.get("total_losses", 0),
                "win_rate": self._stats.get("win_rate", 0.0),
                "total_pnl": self._stats.get("total_pnl", 0.0),
                "avg_pnl": self._stats.get("avg_pnl", 0.0),
                "best_strategy": self._stats.get("best_strategy", "N/A"),
                "best_regime": self._stats.get("best_regime", "N/A"),
                "by_strategy": self._stats.get("by_strategy", {}),
                "by_regime": self._stats.get("by_regime", {}),
                "by_hour": self._stats.get("by_hour", {}),
                "by_weekday": self._stats.get("by_weekday", {}),
                "last_updated": self._stats.get("last_updated", ""),
            }

    def notify(self, decision) -> None:
        """Alias for record_decision — called by Supervisor._finalize()."""
        self.record_decision(decision)

    # ==================================================================
    # Statistics computation
    # ==================================================================

    def _recompute_stats(self) -> None:
        """Recompute aggregate stats from journal with outcomes."""
        now = time.time()
        if now - self._last_recompute < 60:  # At most once per minute
            return
        self._last_recompute = now

        try:
            # Collect all trades with outcomes
            trades = [e for e in self._journal if e.get("outcome")]

            if not trades:
                return

            total = len(trades)
            wins = sum(1 for t in trades if t["outcome"].get("won"))
            losses = total - wins
            total_pnl = sum(float(t["outcome"].get("pnl", 0)) for t in trades)
            avg_pnl = total_pnl / total if total > 0 else 0

            # By strategy
            by_strategy = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0})
            for t in trades:
                strat = t.get("strategy", "unknown")
                by_strategy[strat]["trades"] += 1
                if t["outcome"].get("won"):
                    by_strategy[strat]["wins"] += 1
                by_strategy[strat]["pnl"] += float(t["outcome"].get("pnl", 0))

            # By regime
            by_regime = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0})
            for t in trades:
                reg = t.get("regime", "UNKNOWN")
                by_regime[reg]["trades"] += 1
                if t["outcome"].get("won"):
                    by_regime[reg]["wins"] += 1
                by_regime[reg]["pnl"] += float(t["outcome"].get("pnl", 0))

            # By hour
            by_hour = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0})
            for t in trades:
                hour = t.get("hour_utc", 0)
                by_hour[hour]["trades"] += 1
                if t["outcome"].get("won"):
                    by_hour[hour]["wins"] += 1
                by_hour[hour]["pnl"] += float(t["outcome"].get("pnl", 0))

            # By weekday
            by_weekday = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0})
            for t in trades:
                wd = t.get("weekday", 0)
                by_weekday[wd]["trades"] += 1
                if t["outcome"].get("won"):
                    by_weekday[wd]["wins"] += 1
                by_weekday[wd]["pnl"] += float(t["outcome"].get("pnl", 0))

            # Compute win rates
            def _add_wr(group: dict) -> dict:
                out = {}
                for k, v in group.items():
                    v_copy = dict(v)
                    v_copy["win_rate"] = (v["wins"] / v["trades"] * 100) if v["trades"] > 0 else 0
                    out[str(k)] = v_copy
                return out

            # Best strategy (by win rate, min 3 trades)
            best_strat = "N/A"
            best_wr = 0
            for s, v in by_strategy.items():
                if v["trades"] >= 3:
                    wr = v["wins"] / v["trades"]
                    if wr > best_wr:
                        best_wr = wr
                        best_strat = s

            # Best regime
            best_reg = "N/A"
            best_reg_wr = 0
            for r, v in by_regime.items():
                if v["trades"] >= 3:
                    wr = v["wins"] / v["trades"]
                    if wr > best_reg_wr:
                        best_reg_wr = wr
                        best_reg = r

            # Compute adjustments (the key learning output)
            adjustments = self._compute_adjustments(by_strategy, by_regime)

            self._stats = {
                "total_trades": total,
                "total_wins": wins,
                "total_losses": losses,
                "win_rate": (wins / total * 100) if total > 0 else 0,
                "total_pnl": total_pnl,
                "avg_pnl": avg_pnl,
                "best_strategy": best_strat,
                "best_regime": best_reg,
                "by_strategy": _add_wr(by_strategy),
                "by_regime": _add_wr(by_regime),
                "by_hour": _add_wr(by_hour),
                "by_weekday": _add_wr(by_weekday),
                "adjustments": adjustments,
                "last_updated": datetime.now(timezone.utc).isoformat(),
            }

            logger.info(f"[Auditor] Stats recomputed: {total} trades, "
                        f"{wins}W/{losses}L ({self._stats['win_rate']:.0f}% WR), "
                        f"PnL=${total_pnl:.4f}")

        except Exception as e:
            logger.error(f"[Auditor] Stats recompute error: {e}")

    def _compute_adjustments(self, by_strategy: dict, by_regime: dict) -> dict:
        """
        Compute per-strategy+regime adjustments based on observed performance.

        Rules:
          - Win rate < 30% (min 5 trades) → size_factor 0.5, confidence_penalty 0.15
          - Win rate 30-45% → size_factor 0.7, confidence_penalty 0.08
          - Win rate 45-60% → no change
          - Win rate > 60% → size_factor 1.2
          - Negative PnL after 10+ trades → confidence_penalty 0.10
        """
        adjustments = {}

        for strat, sv in by_strategy.items():
            for reg, rv in by_regime.items():
                key = f"{strat}_{reg}"

                # Find trades matching both strategy and regime
                # (We approximate from individual stats; full join would need raw data)
                min_trades = min(sv["trades"], rv["trades"])
                if min_trades < 3:
                    continue

                # Use strategy-level win rate as primary
                wr = sv["wins"] / sv["trades"] if sv["trades"] > 0 else 0.5
                pnl = sv["pnl"]

                adj = {"size_factor": 1.0, "confidence_penalty": 0.0, "notes": []}

                if sv["trades"] >= 5:
                    if wr < 0.30:
                        adj["size_factor"] = 0.5
                        adj["confidence_penalty"] = 0.15
                        adj["notes"].append(f"Low WR {wr:.0%} ({sv['trades']} trades)")
                    elif wr < 0.45:
                        adj["size_factor"] = 0.7
                        adj["confidence_penalty"] = 0.08
                        adj["notes"].append(f"Below-avg WR {wr:.0%}")
                    elif wr > 0.60:
                        adj["size_factor"] = 1.2
                        adj["notes"].append(f"Strong WR {wr:.0%}")

                if sv["trades"] >= 10 and pnl < 0:
                    adj["confidence_penalty"] = max(adj["confidence_penalty"], 0.10)
                    adj["notes"].append(f"Negative PnL ${pnl:.4f} after {sv['trades']} trades")

                adjustments[key] = adj

        return adjustments

    # ==================================================================
    # Persistence
    # ==================================================================

    def _decision_to_dict(self, decision) -> dict:
        """Convert SupervisorDecision (or dict) to storable dict."""
        now = datetime.now(timezone.utc)
        if isinstance(decision, dict):
            d = dict(decision)
        else:
            d = {
                "action": getattr(decision, 'action', 'UNKNOWN'),
                "symbol": getattr(decision, 'symbol', ''),
                "side": getattr(decision, 'side', ''),
                "strategy": getattr(decision, 'strategy', ''),
                "confidence": float(getattr(decision, 'confidence', 0)),
                "token": getattr(decision, 'approval_token', ''),
                "reasons": list(getattr(decision, 'reasons', [])),
                "vetoed_by": getattr(decision, 'vetoed_by', ''),
            }

            # Extract regime from verdicts (regime is nested under data sub-dict)
            verdicts = getattr(decision, 'verdicts', {})
            btc_data = verdicts.get("btc_regime", {})
            if isinstance(btc_data, dict):
                d["regime"] = btc_data.get("data", {}).get("regime", "UNKNOWN")
            else:
                d["regime"] = getattr(btc_data, 'data', {}).get("regime", "UNKNOWN") \
                    if hasattr(btc_data, 'data') else "UNKNOWN"

        d["timestamp"] = now.isoformat()
        d["hour_utc"] = now.hour
        d["weekday"] = now.weekday()
        return d

    def _maybe_save(self) -> None:
        """Save to disk at most every 60 seconds."""
        now = time.time()
        if now - self._last_save < 60:
            return
        self._save()

    def _save(self) -> None:
        """Persist journal and stats to disk."""
        try:
            os.makedirs("data", exist_ok=True)

            with open(JOURNAL_PATH, 'w', encoding='utf-8') as f:
                json.dump(self._journal[-MAX_JOURNAL_SIZE:], f,
                          indent=1, default=str, ensure_ascii=False)

            if self._stats:
                with open(STATS_PATH, 'w', encoding='utf-8') as f:
                    json.dump(self._stats, f, indent=1, default=str,
                              ensure_ascii=False)

            self._last_save = time.time()
            self._dirty = False
            logger.debug(f"[Auditor] Saved {len(self._journal)} journal entries")
        except Exception as e:
            logger.error(f"[Auditor] Save error: {e}")

    def _load(self) -> None:
        """Load existing journal and stats from disk."""
        try:
            if os.path.exists(JOURNAL_PATH):
                with open(JOURNAL_PATH, 'r', encoding='utf-8') as f:
                    self._journal = json.load(f)
                logger.info(f"[Auditor] Loaded {len(self._journal)} journal entries")
        except Exception as e:
            logger.warning(f"[Auditor] Journal load failed: {e}")
            self._journal = []

        try:
            if os.path.exists(STATS_PATH):
                with open(STATS_PATH, 'r', encoding='utf-8') as f:
                    self._stats = json.load(f)
                logger.info(f"[Auditor] Loaded stats: {self._stats.get('total_trades', 0)} historical trades")
        except Exception as e:
            logger.warning(f"[Auditor] Stats load failed: {e}")
            self._stats = {}

    def force_save(self) -> None:
        """Force immediate save (call on bot shutdown)."""
        with self._lock:
            self._save()
