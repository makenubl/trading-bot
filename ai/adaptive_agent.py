"""
Adaptive RL-Like Agent — Contextual Bandit for trade decision optimization.

This is NOT a full deep RL agent (which would require millions of episodes 
and a simulator). Instead, this is a practical **contextual bandit** that:

1. Observes market context (features) before each trade decision
2. Tracks the outcome (reward = PnL) of decisions in each context
3. Learns which contexts lead to profitable trades and adjusts confidence
4. Uses Thompson Sampling with dynamic exploration/exploitation balance

This gives RL-like adaptation (learning from experience) without the
massive computational overhead of training a DQN/PPO from scratch.
"""
import os
import json
import numpy as np
import threading
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple, List
from collections import defaultdict

from utils.logger import get_logger

logger = get_logger(__name__)

STATE_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ai_models", "rl_agent_state.json")


class AdaptiveAgent:
    """
    Contextual Bandit agent that learns from trade outcomes.
    
    Context bins: discretizes market state into regimes based on:
    - Volatility level (low/medium/high)
    - Trend strength (bear/neutral/bull)  
    - Volume level (low/normal/high)
    - RSI zone (oversold/neutral/overbought)
    - Hour of day bucket (asia/europe/us/overnight)
    
    Each context-action pair tracks win/loss counts (Beta distribution).
    Thompson Sampling selects whether to take the trade.
    """

    def __init__(self):
        self.lock = threading.Lock()
        
        # Beta distribution parameters for each (context, action)
        # alpha = wins + 1, beta = losses + 1 (prior = Beta(1,1) = uniform)
        self.context_stats: Dict[str, Dict[str, float]] = {}
        
        # Performance tracking
        self.total_decisions = 0
        self.total_trades_taken = 0
        self.total_trades_skipped = 0
        self.pnl_by_context: Dict[str, List[float]] = defaultdict(list)
        
        # Exploration parameters
        self.min_exploration = 0.1     # Always explore at least 10%
        self.exploration_decay = 0.995  # Slow decay
        self.exploration_rate = 0.3     # Start with 30% exploration
        
        # Outcome tracking
        self.total_outcomes = 0
        
        self._load_state()

    def discretize_context(self, indicators: Dict) -> str:
        """
        Convert continuous market indicators into a discrete context string.
        
        Returns: e.g. "vol:high|trend:bull|rsi:overbought|vol_ratio:high|hour:europe"
        """
        parts = []
        
        # Volatility (ATR %)
        atr_pct = indicators.get('atr_pct', 1.0)
        if atr_pct < 0.5:
            parts.append("atr:low")
        elif atr_pct < 1.5:
            parts.append("atr:med")
        else:
            parts.append("atr:high")
        
        # Trend (ADX + EMA alignment)
        adx = indicators.get('adx', 25)
        trend = indicators.get('trend', 0)
        ema_alignment = indicators.get('ema_alignment', 0)
        
        if adx < 20:
            parts.append("trend:flat")
        elif ema_alignment == 1 or trend == 1:
            parts.append("trend:bull")
        elif ema_alignment == -1 or trend == -1:
            parts.append("trend:bear")
        else:
            parts.append("trend:mixed")
        
        # RSI zone
        rsi = indicators.get('rsi', 50)
        if rsi < 30:
            parts.append("rsi:oversold")
        elif rsi < 45:
            parts.append("rsi:low")
        elif rsi <= 55:
            parts.append("rsi:neutral")
        elif rsi <= 70:
            parts.append("rsi:high")
        else:
            parts.append("rsi:overbought")
        
        # Volume
        vol_ratio = indicators.get('volume_ratio', 1.0)
        if vol_ratio < 0.5:
            parts.append("vol:low")
        elif vol_ratio < 1.5:
            parts.append("vol:normal")
        else:
            parts.append("vol:high")
        
        # Hour bucket
        hour = datetime.now(timezone.utc).hour
        if 0 <= hour < 8:
            parts.append("session:asia")
        elif 8 <= hour < 14:
            parts.append("session:europe")
        elif 14 <= hour < 22:
            parts.append("session:us")
        else:
            parts.append("session:late")
        
        # BB position
        bb_pos = indicators.get('bb_position', 0.5)
        if bb_pos < 0.2:
            parts.append("bb:lower")
        elif bb_pos > 0.8:
            parts.append("bb:upper")
        else:
            parts.append("bb:middle")
        
        return "|".join(parts)

    def should_take_trade(self, context: str, signal_strength: float) -> Tuple[bool, float, str]:
        """
        Decide whether to take a trade given the current context.
        
        Uses Thompson Sampling: sample from Beta(alpha, beta) for this context,
        if sample > threshold → take trade.
        
        Args:
            context: discretized market context string
            signal_strength: the rule-based signal strength (0-1)
            
        Returns:
            (should_trade: bool, adjusted_confidence: float, reason: str)
        """
        with self.lock:
            self.total_decisions += 1
            
            stats = self.context_stats.get(context, {"alpha": 1.0, "beta": 1.0, "count": 0})
            alpha = stats.get("alpha", 1.0)
            beta_param = stats.get("beta", 1.0)
            count = stats.get("count", 0)
            
            # Thompson Sampling: draw from Beta distribution
            sampled_prob = np.random.beta(alpha, beta_param)
            
            # Exploration: sometimes take trade regardless
            exploring = np.random.random() < self.exploration_rate
            
            # Context-based win rate (expected value of Beta)
            expected_win_rate = alpha / (alpha + beta_param)
            
            # Adjust signal confidence using learned context win rate
            # Blend: 60% rule-based signal + 40% RL learned rate
            if count >= 5:  # Only blend after enough observations
                adjusted = 0.6 * signal_strength + 0.4 * expected_win_rate
            else:
                adjusted = signal_strength  # Not enough data, trust the rules
            
            # Decision
            if count < 3:
                # Not enough data for this context — explore
                should_trade = True
                reason = f"Exploring (only {count} observations for this context)"
            elif exploring:
                should_trade = True
                reason = f"Exploration (rate={self.exploration_rate:.2f})"
            elif sampled_prob > 0.4:  # Thompson sample threshold
                should_trade = True
                reason = f"Context win rate: {expected_win_rate:.1%} ({count} obs, Thompson={sampled_prob:.2f})"
            else:
                should_trade = False
                reason = f"Context has poor win rate: {expected_win_rate:.1%} ({count} obs, Thompson={sampled_prob:.2f})"
            
            if should_trade:
                self.total_trades_taken += 1
            else:
                self.total_trades_skipped += 1
            
            return should_trade, round(adjusted, 3), reason

    def record_outcome(self, context: str, won: bool, pnl: float):
        """
        Update the agent with the result of a trade.
        
        Args:
            context: the discretized context when trade was entered
            won: True if trade was profitable
            pnl: actual PnL of the trade
        """
        with self.lock:
            if context not in self.context_stats:
                self.context_stats[context] = {"alpha": 1.0, "beta": 1.0, "count": 0}
            
            stats = self.context_stats[context]
            
            if won:
                stats["alpha"] += 1.0
            else:
                stats["beta"] += 1.0
            stats["count"] += 1
            self.total_outcomes += 1
            
            # Track PnL for analytics
            self.pnl_by_context[context].append(pnl)
            
            # Decay exploration rate
            self.exploration_rate = max(
                self.min_exploration,
                self.exploration_rate * self.exploration_decay
            )
            
            # Apply recency bias: slowly decay old observations (forget rate)
            # This prevents the agent from being anchored to very old data
            if stats["count"] > 50:
                decay = 0.98
                stats["alpha"] = max(1.0, stats["alpha"] * decay)
                stats["beta"] = max(1.0, stats["beta"] * decay)
            
            self._save_state()
    
    def get_context_report(self) -> List[Dict]:
        """Get a summary of learned contexts, sorted by win rate"""
        report = []
        for ctx, stats in self.context_stats.items():
            alpha = stats.get("alpha", 1)
            beta_param = stats.get("beta", 1)
            count = stats.get("count", 0)
            win_rate = alpha / (alpha + beta_param)
            pnls = self.pnl_by_context.get(ctx, [])
            avg_pnl = np.mean(pnls) if pnls else 0
            
            report.append({
                "context": ctx,
                "observations": count,
                "win_rate": round(win_rate * 100, 1),
                "avg_pnl": round(avg_pnl, 4),
                "total_pnl": round(sum(pnls), 4),
                "confidence": round(1.0 - 2.0 / (2.0 + count), 2),  # 0 = no data, ~1 = lots
            })
        
        return sorted(report, key=lambda x: x['win_rate'], reverse=True)

    def get_stats(self) -> Dict:
        """Get agent statistics"""
        contexts = self.get_context_report()
        profitable = [c for c in contexts if c['win_rate'] > 50 and c['observations'] >= 3]
        unprofitable = [c for c in contexts if c['win_rate'] <= 50 and c['observations'] >= 3]
        
        return {
            "total_decisions": self.total_decisions,
            "trades_taken": self.total_trades_taken,
            "trades_skipped": self.total_trades_skipped,
            "exploration_rate": round(self.exploration_rate * 100, 1),
            "unique_contexts": len(self.context_stats),
            "profitable_contexts": len(profitable),
            "unprofitable_contexts": len(unprofitable),
            "top_contexts": contexts[:5],
            "worst_contexts": contexts[-5:] if len(contexts) > 5 else [],
        }

    def save(self):
        """Public alias for _save_state — called by ai_strategy."""
        self._save_state()

    def load(self):
        """Public alias for _load_state — called by ai_strategy."""
        self._load_state()

    def _save_state(self):
        """Persist agent state to disk"""
        try:
            os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
            state = {
                "context_stats": self.context_stats,
                "pnl_by_context": dict(self.pnl_by_context),
                "total_decisions": self.total_decisions,
                "total_trades_taken": self.total_trades_taken,
                "total_trades_skipped": self.total_trades_skipped,
                "total_outcomes": self.total_outcomes,
                "exploration_rate": self.exploration_rate,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            with open(STATE_FILE, "w") as f:
                json.dump(state, f, indent=2)
        except Exception as e:
            logger.warning(f"Error saving RL state: {e}")

    def _load_state(self):
        """Load agent state from disk"""
        try:
            if not os.path.exists(STATE_FILE):
                return
            with open(STATE_FILE, "r") as f:
                state = json.load(f)
            self.context_stats = state.get("context_stats", {})
            self.pnl_by_context = defaultdict(list, {
                k: v for k, v in state.get("pnl_by_context", {}).items()
            })
            self.total_decisions = state.get("total_decisions", 0)
            self.total_trades_taken = state.get("total_trades_taken", 0)
            self.total_trades_skipped = state.get("total_trades_skipped", 0)
            self.total_outcomes = state.get("total_outcomes", 0)
            self.exploration_rate = state.get("exploration_rate", 0.3)
            logger.info(f"RL agent loaded: {len(self.context_stats)} contexts, {self.total_decisions} decisions, {self.total_outcomes} outcomes")
        except Exception as e:
            logger.warning(f"Error loading RL state: {e}")
