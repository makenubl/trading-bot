"""
Meta-Controller: Regime-Aware AI Ensemble.

The top-level decision layer that:
  1. Detects current market regime (trending / ranging / volatile / breakout)
  2. Dynamically weights all strategy sources:
     - Rule-based (MultiFactorStrategy)
     - Deep RL (DQN / PPO)
     - Neural Networks (LSTM + CNN ensemble)
     - Scalping Strategies (Grid, MarketMaker, Momentum, MeanReversion)
     - ML Ensemble (XGBoost + LightGBM + MLP)
     - Genetic Algorithm parameter overrides
     - Sentiment
  3. Resolves conflicts when models disagree
  4. Produces a final unified TradingSignal

This replaces the simpler AIEnsembleStrategy as the primary decision layer.
"""
import os
import time
import json
import threading
import traceback
import numpy as np
import pandas as pd
from typing import Dict, Optional, List, Tuple
from dataclasses import dataclass, field
from enum import Enum

from strategies.strategy import MultiFactorStrategy, TradingSignal, SignalType
from ai.scalping_strategies import (
    GridScalper, MarketMaker, MomentumScalper, MeanReversionScalper,
    ScalpSignal, get_all_signals,
)
from utils.logger import get_logger
from config import settings

logger = get_logger(__name__)

MODELS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ai_models")


# ─────────────────────────── Regime Detection ────────────────────────────────

class MarketRegime(Enum):
    TRENDING_UP = "trending_up"
    TRENDING_DOWN = "trending_down"
    RANGING = "ranging"
    VOLATILE = "volatile"
    BREAKOUT = "breakout"


def detect_regime(df: pd.DataFrame) -> Tuple[MarketRegime, Dict]:
    """
    Classify market regime from recent candle data.
    
    Uses ADX, ATR ratio, EMA alignment, and BB width.
    """
    if len(df) < 50:
        return MarketRegime.RANGING, {'adx': 0, 'atr_ratio': 0, 'bb_width': 0}

    latest = df.iloc[-1]
    adx = float(latest.get('adx', 20))
    atr_pct = float(latest.get('atr_pct', 1.0))
    bb_width = float(latest.get('bb_width', 0.02))
    ema_9 = float(latest.get('ema_9', latest['close']))
    ema_21 = float(latest.get('ema_21', latest['close']))
    ema_50 = float(latest.get('ema_50', latest['close']))
    close = float(latest['close'])

    # ATR ratio: current ATR vs 50-period average
    atr_vals = df['atr_pct'].tail(50) if 'atr_pct' in df.columns else pd.Series([1.0])
    atr_ratio = atr_pct / atr_vals.mean() if atr_vals.mean() > 0 else 1.0

    # BB squeeze detection
    bb_widths = df['bb_width'].tail(50) if 'bb_width' in df.columns else pd.Series([0.02])
    bb_ratio = bb_width / bb_widths.mean() if bb_widths.mean() > 0 else 1.0

    info = {
        'adx': adx, 'atr_ratio': round(atr_ratio, 2),
        'bb_width': round(bb_width, 4), 'bb_ratio': round(bb_ratio, 2),
    }

    # ── Classification ──
    # Breakout: BB was squeezed, now expanding + high ADX
    if bb_ratio > 1.5 and adx > 25 and atr_ratio > 1.3:
        return MarketRegime.BREAKOUT, info

    # Volatile: very high ATR ratio
    if atr_ratio > 1.8 or adx > 40:
        return MarketRegime.VOLATILE, info

    # Trending: ADX > 25 + EMA alignment
    if adx > 25:
        if ema_9 > ema_21 > ema_50:
            return MarketRegime.TRENDING_UP, info
        elif ema_9 < ema_21 < ema_50:
            return MarketRegime.TRENDING_DOWN, info

    # Ranging: low ADX
    return MarketRegime.RANGING, info


# ─────────────────────── Regime-Based Weight Profiles ────────────────────────

REGIME_WEIGHTS = {
    # Format: {source: weight}
    # Weights are normalised to sum = 1.0 at runtime
    MarketRegime.TRENDING_UP: {
        'rule_based': 0.20,
        'deep_rl': 0.15,
        'neural': 0.20,
        'momentum': 0.25,
        'grid': 0.00,
        'market_maker': 0.00,
        'mean_reversion': 0.05,
        'ml_ensemble': 0.10,
        'sentiment': 0.05,
    },
    MarketRegime.TRENDING_DOWN: {
        'rule_based': 0.20,
        'deep_rl': 0.15,
        'neural': 0.20,
        'momentum': 0.25,
        'grid': 0.00,
        'market_maker': 0.00,
        'mean_reversion': 0.05,
        'ml_ensemble': 0.10,
        'sentiment': 0.05,
    },
    MarketRegime.RANGING: {
        'rule_based': 0.15,
        'deep_rl': 0.10,
        'neural': 0.10,
        'momentum': 0.05,
        'grid': 0.25,
        'market_maker': 0.15,
        'mean_reversion': 0.15,
        'ml_ensemble': 0.05,
        'sentiment': 0.00,
    },
    MarketRegime.VOLATILE: {
        'rule_based': 0.20,
        'deep_rl': 0.20,
        'neural': 0.15,
        'momentum': 0.15,
        'grid': 0.00,
        'market_maker': 0.00,
        'mean_reversion': 0.10,
        'ml_ensemble': 0.10,
        'sentiment': 0.10,
    },
    MarketRegime.BREAKOUT: {
        'rule_based': 0.15,
        'deep_rl': 0.15,
        'neural': 0.20,
        'momentum': 0.30,
        'grid': 0.00,
        'market_maker': 0.00,
        'mean_reversion': 0.00,
        'ml_ensemble': 0.10,
        'sentiment': 0.10,
    },
}


# ─────────────────────── Vote Aggregation ────────────────────────────────────

@dataclass
class StrategyVote:
    """Single strategy's vote."""
    source: str
    direction: str   # 'LONG', 'SHORT', 'NEUTRAL'
    confidence: float  # 0-1
    weight: float      # regime-adjusted weight
    reasons: List[str] = field(default_factory=list)


def aggregate_votes(votes: List[StrategyVote]) -> Dict:
    """
    Aggregate weighted votes into final direction + confidence.
    
    Method: weighted probability accumulation with conflict penalty.
    """
    if not votes:
        return {'direction': 'NEUTRAL', 'confidence': 0.0, 'reasons': []}

    long_score = 0.0
    short_score = 0.0
    neutral_score = 0.0
    all_reasons = []

    for v in votes:
        weighted = v.confidence * v.weight
        if v.direction == 'LONG':
            long_score += weighted
        elif v.direction == 'SHORT':
            short_score += weighted
        else:
            neutral_score += weighted
        if v.direction != 'NEUTRAL':
            all_reasons.extend(v.reasons[:2])

    total = long_score + short_score + neutral_score
    if total < 0.01:
        return {'direction': 'NEUTRAL', 'confidence': 0.0, 'reasons': []}

    # Conflict penalty: if both long and short have significant votes
    conflict_ratio = min(long_score, short_score) / max(long_score, short_score, 0.001)
    conflict_penalty = conflict_ratio * 0.3  # Up to 30% confidence reduction

    if long_score > short_score and long_score > neutral_score:
        direction = 'LONG'
        raw_confidence = long_score / total
    elif short_score > long_score and short_score > neutral_score:
        direction = 'SHORT'
        raw_confidence = short_score / total
    else:
        direction = 'NEUTRAL'
        raw_confidence = 0.0

    confidence = max(0, raw_confidence - conflict_penalty)

    return {
        'direction': direction,
        'confidence': confidence,
        'long_score': long_score,
        'short_score': short_score,
        'neutral_score': neutral_score,
        'conflict_penalty': conflict_penalty,
        'reasons': all_reasons,
        'n_votes': len(votes),
        'n_agree': sum(1 for v in votes if v.direction == direction),
    }


# ─────────────────────── META CONTROLLER ─────────────────────────────────────

class MetaController:
    """
    Top-level AI decision engine.
    
    Combines all strategy sources with regime-aware dynamic weighting
    and conflict resolution.
    
    Usage:
        mc = MetaController()
        mc.initialize(exchange)
        signal = mc.analyze(df_primary, symbol, funding_rate=..., df_higher=...)
    """

    MIN_ENSEMBLE_STRENGTH = 0.45  # Lower than simple ensemble (AI has more sources)
    VETO_THRESHOLD = 0.75         # Confidence needed for any single source to veto

    def __init__(self):
        # Rule-based strategy
        self.rule_strategy: Optional[MultiFactorStrategy] = None

        # Deep RL agents (loaded on-demand)
        self._dqn_agent = None
        self._ppo_agent = None
        self._rl_env_state_dim = None

        # Neural predictor
        self._neural_ensemble = None

        # ML ensemble (existing XGBoost/LGB/MLP)
        self._ml_predictor = None

        # Sentiment
        self._sentiment = None

        # GA
        self._genetic_optimizer = None

        # Adaptive agent (Thompson Sampling)
        self._adaptive_agent = None

        # Scalping strategies
        self._grid = GridScalper()
        self._market_maker = MarketMaker()
        self._momentum = MomentumScalper()
        self._mean_reversion = MeanReversionScalper()

        # State
        self._initialized = False
        self._exchange = None
        self._last_regime = MarketRegime.RANGING
        self._last_regime_info = {}

        # Stats
        self._stats = {
            'signals_analyzed': 0,
            'regime_changes': 0,
            'votes_cast': 0,
            'vetoes': 0,
            'conflicts_resolved': 0,
            'regime_history': [],
        }

    def initialize(self, exchange=None):
        """Load all AI modules. Gracefully degrades if any fail."""
        self._exchange = exchange
        logger.info("[MetaController] Initializing all AI modules...")

        # Rule-based
        try:
            self.rule_strategy = MultiFactorStrategy(exchange)
            logger.info("[MetaController] ✓ Rule-based strategy loaded")
        except Exception as e:
            logger.warning(f"[MetaController] ✗ Rule-based strategy: {e}")

        # Deep RL
        try:
            from ai.deep_rl import DQNAgent, PPOAgent
            # Will load saved models if they exist
            # State dim will be set when first prediction is made
            self._dqn_agent = DQNAgent(state_dim=513)  # Placeholder, resized on first use
            if self._dqn_agent.load("dqn_best"):
                logger.info("[MetaController] ✓ DQN agent loaded")
            else:
                logger.info("[MetaController] ○ DQN agent: no saved model")

            self._ppo_agent = PPOAgent(state_dim=513)
            if self._ppo_agent.load("ppo_best"):
                logger.info("[MetaController] ✓ PPO agent loaded")
            else:
                logger.info("[MetaController] ○ PPO agent: no saved model")
        except Exception as e:
            logger.warning(f"[MetaController] ✗ Deep RL: {e}")

        # Neural ensemble
        try:
            from ai.neural import MultiTimeframeNeuralEnsemble
            self._neural_ensemble = MultiTimeframeNeuralEnsemble()
            if self._neural_ensemble.load():
                logger.info("[MetaController] ✓ Neural ensemble loaded")
            else:
                logger.info("[MetaController] ○ Neural ensemble: no saved models")
        except Exception as e:
            logger.warning(f"[MetaController] ✗ Neural ensemble: {e}")

        # ML ensemble
        try:
            from ai.ml_predictor import MLPredictor
            self._ml_predictor = MLPredictor()
            self._ml_predictor.load()
            if self._ml_predictor.models:
                logger.info("[MetaController] ✓ ML ensemble loaded")
            else:
                logger.info("[MetaController] ○ ML ensemble: no saved models")
        except Exception as e:
            logger.warning(f"[MetaController] ✗ ML ensemble: {e}")

        # Sentiment
        try:
            from ai.sentiment import SentimentAnalyzer
            self._sentiment = SentimentAnalyzer()
            logger.info("[MetaController] ✓ Sentiment analyzer loaded")
        except Exception as e:
            logger.warning(f"[MetaController] ✗ Sentiment: {e}")

        # GA
        try:
            from ai.genetic_optimizer import GeneticOptimizer
            self._genetic_optimizer = GeneticOptimizer()
            self._genetic_optimizer.load()
            overrides = self._genetic_optimizer.get_parameter_overrides()
            if overrides:
                self._apply_ga_overrides(overrides)
                logger.info(f"[MetaController] ✓ GA overrides applied: {list(overrides.keys())}")
            else:
                logger.info("[MetaController] ○ GA: no optimized parameters yet")
        except Exception as e:
            logger.warning(f"[MetaController] ✗ GA: {e}")

        # Adaptive RL agent
        try:
            from ai.adaptive_agent import AdaptiveAgent
            self._adaptive_agent = AdaptiveAgent()
            self._adaptive_agent.load()
            logger.info(f"[MetaController] ✓ Adaptive agent loaded ({self._adaptive_agent.total_outcomes} outcomes)")
        except Exception as e:
            logger.warning(f"[MetaController] ✗ Adaptive agent: {e}")

        self._initialized = True
        logger.info("[MetaController] Initialization complete")

    def analyze(
        self,
        df: pd.DataFrame,
        symbol: str,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None,
        df_higher: Optional[pd.DataFrame] = None,
    ) -> Optional[TradingSignal]:
        """
        Full meta-controller analysis pipeline.
        
        1. Detect market regime
        2. Collect votes from all sources
        3. Apply regime-based weighting
        4. Resolve conflicts
        5. Return final TradingSignal
        """
        if not self._initialized:
            if self.rule_strategy:
                return self.rule_strategy.analyze(df, symbol, funding_rate, predicted_funding)
            return None

        self._stats['signals_analyzed'] += 1

        # ── Step 1: Detect Regime ──
        regime, regime_info = detect_regime(df)
        if regime != self._last_regime:
            self._stats['regime_changes'] += 1
            logger.info(f"[MetaController] Regime change: {self._last_regime.value} → {regime.value}")
        self._last_regime = regime
        self._last_regime_info = regime_info

        weights = REGIME_WEIGHTS.get(regime, REGIME_WEIGHTS[MarketRegime.RANGING])

        # ── Step 2: Collect Votes ──
        votes: List[StrategyVote] = []

        # 2a: Rule-based
        rule_signal = self._get_rule_vote(df, symbol, funding_rate, predicted_funding, weights)
        if rule_signal:
            votes.append(rule_signal)

        # 2b: Deep RL
        rl_vote = self._get_rl_vote(df, weights)
        if rl_vote:
            votes.append(rl_vote)

        # 2c: Neural ensemble
        neural_vote = self._get_neural_vote(df, df_higher, weights)
        if neural_vote:
            votes.append(neural_vote)

        # 2d: ML ensemble
        ml_vote = self._get_ml_vote(df, weights)
        if ml_vote:
            votes.append(ml_vote)

        # 2e: Scalping strategies
        scalp_votes = self._get_scalp_votes(df, symbol, weights)
        votes.extend(scalp_votes)

        # 2f: Sentiment
        sent_vote = self._get_sentiment_vote(weights)
        if sent_vote:
            votes.append(sent_vote)

        self._stats['votes_cast'] += len(votes)

        if not votes:
            return self._neutral_signal(df, symbol)

        # ── Step 3: Aggregate ──
        result = aggregate_votes(votes)

        # ── Step 4: Conflict Resolution ──
        if result['conflict_penalty'] > 0.15:
            self._stats['conflicts_resolved'] += 1
            logger.debug(
                f"[MetaController] Conflict: L={result['long_score']:.2f} "
                f"S={result['short_score']:.2f} penalty={result['conflict_penalty']:.2f}"
            )

        # ── Step 5: Adaptive Agent Gate ──
        if self._adaptive_agent and result['direction'] != 'NEUTRAL':
            rl_ok = self._check_adaptive_gate(df, result['confidence'])
            if not rl_ok:
                self._stats['vetoes'] += 1
                result['direction'] = 'NEUTRAL'
                result['confidence'] = 0.0
                result['reasons'].append("RL_agent_veto")

        # ── Build Final Signal ──
        if result['direction'] == 'NEUTRAL' or result['confidence'] < self.MIN_ENSEMBLE_STRENGTH:
            return self._neutral_signal(df, symbol, result.get('reasons', []))

        close = float(df.iloc[-1]['close'])
        atr = float(df.iloc[-1].get('atr', close * 0.01))

        signal_type = SignalType.LONG if result['direction'] == 'LONG' else SignalType.SHORT
        side = 1 if signal_type == SignalType.LONG else -1

        # Dynamic SL/TP from ATR
        sl_pct = settings.DEFAULT_STOP_LOSS_PCT / 100
        tp_pct = settings.DEFAULT_TAKE_PROFIT_PCT / 100
        stop_loss = close * (1 - side * sl_pct)
        take_profit = close * (1 + side * tp_pct)

        reasons = result.get('reasons', [])
        reasons.insert(0, f"Meta_{regime.value}")
        reasons.insert(1, f"Votes={result['n_agree']}/{result['n_votes']}")

        return TradingSignal(
            symbol=symbol,
            signal_type=signal_type,
            strength=min(result['confidence'], 1.0),
            entry_price=close,
            stop_loss=stop_loss,
            take_profit=take_profit,
            reasons=reasons[:8],
            indicators=dict(df.iloc[-1]),
            timestamp=df.index[-1] if hasattr(df.index[-1], 'hour') else pd.Timestamp.now(),
        )

    # ──────────────────── Vote Collection Methods ─────────────────────────

    def _get_rule_vote(self, df, symbol, fr, pfr, weights) -> Optional[StrategyVote]:
        w = weights.get('rule_based', 0)
        if w == 0 or self.rule_strategy is None:
            return None
        try:
            signal = self.rule_strategy.analyze(df, symbol, fr, pfr)
            if signal is None:
                return None
            direction = signal.signal_type.name if signal.signal_type != SignalType.NEUTRAL else 'NEUTRAL'
            return StrategyVote(
                source='rule_based',
                direction=direction,
                confidence=signal.strength,
                weight=w,
                reasons=[f"Rule({signal.strength:.2f})"] + signal.reasons[:2],
            )
        except Exception as e:
            logger.debug(f"[MetaController] Rule vote error: {e}")
            return None

    def _get_rl_vote(self, df, weights) -> Optional[StrategyVote]:
        w = weights.get('deep_rl', 0)
        if w == 0:
            return None

        # Try DQN first, then PPO
        for agent, name in [(self._dqn_agent, 'DQN'), (self._ppo_agent, 'PPO')]:
            if agent is None:
                continue
            try:
                from ai.deep_rl.environment import TradingEnvironment
                env = TradingEnvironment(df, episode_length=1)
                obs, _ = env.reset()
                if name == 'DQN':
                    action, q_values = agent.predict(obs)
                    confidence = float(np.max(q_values) - np.mean(q_values))
                    confidence = min(max(confidence / 5.0, 0), 1.0)
                else:
                    action_val, value = agent.predict(obs)
                    action = int(round(float(action_val[0]) * 1.5 + 1.5))  # Map [-1,1] → [0,3]
                    action = max(0, min(3, action))
                    confidence = min(abs(float(action_val[0])), 1.0)

                direction_map = {0: 'NEUTRAL', 1: 'LONG', 2: 'SHORT', 3: 'NEUTRAL'}
                direction = direction_map.get(action, 'NEUTRAL')

                if direction != 'NEUTRAL' and confidence > 0.2:
                    return StrategyVote(
                        source='deep_rl',
                        direction=direction,
                        confidence=confidence,
                        weight=w,
                        reasons=[f"{name}_action={action}"],
                    )
            except Exception as e:
                logger.debug(f"[MetaController] {name} vote error: {e}")
        return None

    def _get_neural_vote(self, df, df_higher, weights) -> Optional[StrategyVote]:
        w = weights.get('neural', 0)
        if w == 0 or self._neural_ensemble is None or not self._neural_ensemble.is_ready():
            return None
        try:
            pred = self._neural_ensemble.predict(df, df_higher)
            if pred['direction'] != 'NEUTRAL' and pred['confidence'] > 0.4:
                return StrategyVote(
                    source='neural',
                    direction=pred['direction'],
                    confidence=pred['confidence'],
                    weight=w,
                    reasons=[f"Neural({pred['confidence']:.2f})"],
                )
        except Exception as e:
            logger.debug(f"[MetaController] Neural vote error: {e}")
        return None

    def _get_ml_vote(self, df, weights) -> Optional[StrategyVote]:
        w = weights.get('ml_ensemble', 0)
        if w == 0 or self._ml_predictor is None:
            return None
        try:
            pred = self._ml_predictor.predict(df)
            if pred.get('direction', 'NEUTRAL') != 'NEUTRAL' and pred.get('confidence', 0) > 0.4:
                return StrategyVote(
                    source='ml_ensemble',
                    direction=pred['direction'],
                    confidence=pred['confidence'],
                    weight=w,
                    reasons=[f"ML({pred['confidence']:.2f})"],
                )
        except Exception as e:
            logger.debug(f"[MetaController] ML vote error: {e}")
        return None

    def _get_scalp_votes(self, df, symbol, weights) -> List[StrategyVote]:
        votes = []
        scalpers = {
            'grid': (self._grid, weights.get('grid', 0)),
            'market_maker': (self._market_maker, weights.get('market_maker', 0)),
            'momentum': (self._momentum, weights.get('momentum', 0)),
            'mean_reversion': (self._mean_reversion, weights.get('mean_reversion', 0)),
        }
        for name, (strategy, w) in scalpers.items():
            if w == 0:
                continue
            try:
                sig = strategy.generate_signal(df, symbol)
                if sig and sig.is_valid:
                    votes.append(StrategyVote(
                        source=name,
                        direction=sig.direction,
                        confidence=sig.strength,
                        weight=w,
                        reasons=sig.reasons[:2],
                    ))
            except Exception as e:
                logger.debug(f"[MetaController] {name} vote error: {e}")
        return votes

    def _get_sentiment_vote(self, weights) -> Optional[StrategyVote]:
        w = weights.get('sentiment', 0)
        if w == 0 or self._sentiment is None:
            return None
        try:
            adj = self._sentiment.get_trading_adjustment(self._exchange)
            rec = adj.get('recommendation', 'neutral')
            if rec == 'neutral':
                return None
            direction = 'LONG' if 'long' in rec else 'SHORT'
            confidence = abs(adj.get('confidence_boost', 0)) * 10 + 0.3
            return StrategyVote(
                source='sentiment',
                direction=direction,
                confidence=min(confidence, 0.7),
                weight=w,
                reasons=[f"Sentiment_{rec}"],
            )
        except Exception as e:
            logger.debug(f"[MetaController] Sentiment vote error: {e}")
        return None

    def _check_adaptive_gate(self, df, strength) -> bool:
        """Let the adaptive agent veto low-quality contexts."""
        try:
            latest = df.iloc[-1]
            context = {
                'atr_pct': float(latest.get('atr', 0)) / float(latest['close']) * 100 if latest['close'] > 0 else 1.0,
                'ema_fast': float(latest.get('ema_9', latest['close'])),
                'ema_slow': float(latest.get('ema_50', latest['close'])),
                'close': float(latest['close']),
                'rsi': float(latest.get('rsi', 50)),
                'volume_ratio': float(latest.get('volume_ratio', 1.0)),
                'bb_pct': float(latest.get('bb_position', 0.5)),
                'hour': int(latest.name.hour) if hasattr(latest.name, 'hour') else 12,
            }
            decision = self._adaptive_agent.should_take_trade(context, strength)
            return decision.get('take_trade', True) if isinstance(decision, dict) else decision[0]
        except:
            return True

    def _neutral_signal(self, df, symbol, reasons=None):
        close = float(df.iloc[-1]['close'])
        return TradingSignal(
            symbol=symbol,
            signal_type=SignalType.NEUTRAL,
            strength=0.0,
            entry_price=close,
            stop_loss=close,
            take_profit=close,
            reasons=reasons or ['No_consensus'],
            indicators=dict(df.iloc[-1]),
            timestamp=df.index[-1] if hasattr(df.index[-1], 'hour') else pd.Timestamp.now(),
        )

    def _apply_ga_overrides(self, overrides):
        mapping = {
            'MIN_SIGNAL_STRENGTH': 'MIN_SIGNAL_STRENGTH',
            'RSI_OVERBOUGHT': 'RSI_OVERBOUGHT',
            'RSI_OVERSOLD': 'RSI_OVERSOLD',
            'STOP_LOSS_PCT': 'DEFAULT_STOP_LOSS_PCT',
            'TAKE_PROFIT_PCT': 'DEFAULT_TAKE_PROFIT_PCT',
            'MIN_ADX_THRESHOLD': 'MIN_ADX_THRESHOLD',
            'MIN_VOLUME_RATIO': 'MIN_VOLUME_RATIO',
            'EMA_FAST': 'EMA_FAST',
            'EMA_MEDIUM': 'EMA_MEDIUM',
            'EMA_SLOW': 'EMA_SLOW',
        }
        for ga_key, setting_key in mapping.items():
            if ga_key in overrides:
                val = overrides[ga_key]
                if ga_key in ('RSI_OVERBOUGHT', 'RSI_OVERSOLD', 'EMA_FAST', 'EMA_MEDIUM', 'EMA_SLOW', 'MIN_ADX_THRESHOLD'):
                    val = int(round(val))
                setattr(settings, setting_key, val)

    def record_trade_outcome(self, df: pd.DataFrame, won: bool, pnl_pct: float):
        """Feed outcome back to RL + adaptive agent."""
        if self._adaptive_agent:
            try:
                latest = df.iloc[-1]
                context = {
                    'atr_pct': float(latest.get('atr', 0)) / float(latest['close']) * 100 if latest['close'] > 0 else 1.0,
                    'ema_fast': float(latest.get('ema_9', latest['close'])),
                    'ema_slow': float(latest.get('ema_50', latest['close'])),
                    'close': float(latest['close']),
                    'rsi': float(latest.get('rsi', 50)),
                    'volume_ratio': float(latest.get('volume_ratio', 1.0)),
                    'bb_pct': float(latest.get('bb_position', 0.5)),
                    'hour': int(latest.name.hour) if hasattr(latest.name, 'hour') else 12,
                }
                self._adaptive_agent.record_outcome(context, won, pnl_pct)
                self._adaptive_agent.save()
            except:
                pass

    # ──────────────────── Stats / Dashboard ───────────────────────────────

    def get_regime(self) -> Dict:
        return {
            'regime': self._last_regime.value,
            'info': self._last_regime_info,
            'weights': {k: round(v, 2) for k, v in
                        REGIME_WEIGHTS.get(self._last_regime, {}).items()},
        }

    def get_stats(self) -> Dict:
        stats = dict(self._stats)
        stats['regime'] = self._last_regime.value
        stats['regime_info'] = self._last_regime_info
        stats['modules'] = {
            'rule_based': self.rule_strategy is not None,
            'dqn': self._dqn_agent is not None,
            'ppo': self._ppo_agent is not None,
            'neural': self._neural_ensemble is not None and self._neural_ensemble.is_ready(),
            'ml_ensemble': self._ml_predictor is not None,
            'sentiment': self._sentiment is not None,
            'ga': self._genetic_optimizer is not None,
            'adaptive_agent': self._adaptive_agent is not None,
            'grid': True,
            'market_maker': True,
            'momentum': True,
            'mean_reversion': True,
        }
        stats['weights'] = {k: round(v, 2) for k, v in
                            REGIME_WEIGHTS.get(self._last_regime, {}).items()}
        return stats
