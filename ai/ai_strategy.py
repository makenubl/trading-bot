"""
AI Ensemble Strategy — Wraps the existing MultiFactorStrategy with AI enhancements.

Combines:
  1. ML price prediction (XGBoost + LightGBM + MLP ensemble)
  2. Adaptive RL agent (contextual bandit with Thompson Sampling)
  3. Sentiment analysis (Fear & Greed + long/short ratio)
  4. Genetic Algorithm parameter overrides

The AI layer acts as a *modifier* — it never issues trades on its own but
boosts / penalises / vetoes signals coming from the rule-based strategy.
"""
import os
import time
import threading
import traceback
import pandas as pd
from typing import Optional, Dict

from strategies.strategy import MultiFactorStrategy, TradingSignal, SignalType
from ai.ml_predictor import MLPredictor
from ai.adaptive_agent import AdaptiveAgent
from ai.sentiment import SentimentAnalyzer
from ai.genetic_optimizer import GeneticOptimizer
from utils.logger import get_logger
from config import settings

logger = get_logger(__name__)


class AIEnsembleStrategy:
    """
    Wraps ``MultiFactorStrategy`` with AI-powered enhancements.

    Usage:
        ai_strategy = AIEnsembleStrategy()
        ai_strategy.initialize(exchange)
        signal = ai_strategy.analyze(df, symbol, funding_rate, predicted_funding)
    """

    # ── Weights for final decision blending ──
    RULE_WEIGHT = 0.55          # Traditional rule-based signal
    ML_WEIGHT = 0.25            # ML prediction
    SENTIMENT_WEIGHT = 0.10     # Market sentiment
    RL_WEIGHT = 0.10            # RL agent approval

    # Confidence thresholds
    ML_VETO_THRESHOLD = 0.70    # ML confidence needed to veto a rule signal
    ML_BOOST_THRESHOLD = 0.60   # ML confidence needed to boost a signal
    MIN_ENSEMBLE_STRENGTH = 0.55  # Minimum blended strength to keep signal

    def __init__(self):
        # Core strategy
        self.strategy = MultiFactorStrategy()
        
        # AI modules
        self.ml_predictor = MLPredictor()
        self.adaptive_agent = AdaptiveAgent()
        self.sentiment = SentimentAnalyzer()
        self.genetic_optimizer: Optional[GeneticOptimizer] = None

        # State
        self._initialized = False
        self._exchange = None
        self._ml_ready = False
        self._ga_thread: Optional[threading.Thread] = None
        self._last_ga_run = 0
        self._ga_interval = 3600 * 6  # Run GA every 6 hours
        self._stats = {
            'signals_analyzed': 0,
            'signals_modified': 0,
            'signals_vetoed': 0,
            'signals_boosted': 0,
            'ml_predictions': 0,
            'rl_decisions': 0,
        }

    def initialize(self, exchange=None):
        """Initialize AI modules and load saved state."""
        self._exchange = exchange
        logger.info("Initializing AI Ensemble Strategy...")

        # 1. Load ML models (if previously trained)
        try:
            self.ml_predictor.load()
            if self.ml_predictor.models:
                self._ml_ready = True
                logger.info("ML predictor loaded with saved models")
            else:
                logger.info("No saved ML models found — will train on first data")
        except Exception as e:
            logger.warning(f"ML model loading failed: {e}")

        # 2. Load RL agent state
        try:
            self.adaptive_agent.load()
            logger.info(f"RL agent loaded — {self.adaptive_agent.total_outcomes} outcomes recorded")
        except Exception as e:
            logger.warning(f"RL agent loading failed: {e}")

        # 3. Initialize sentiment
        try:
            s = self.sentiment.get_sentiment(exchange)
            logger.info(f"Sentiment: {s['label']} (FG={s['fear_greed_index']}, score={s['score']:.2f})")
        except Exception as e:
            logger.warning(f"Sentiment fetch failed: {e}")

        # 4. Apply GA parameter overrides (if available)
        try:
            self.genetic_optimizer = GeneticOptimizer()
            self.genetic_optimizer.load()
            overrides = self.genetic_optimizer.get_parameter_overrides()
            if overrides:
                self._apply_parameter_overrides(overrides)
                logger.info(f"Applied GA parameter overrides: {list(overrides.keys())}")
        except Exception as e:
            logger.warning(f"GA optimizer loading failed: {e}")

        self._initialized = True
        logger.info("AI Ensemble Strategy initialized")

    def analyze(self, df: pd.DataFrame, symbol: str,
                funding_rate: Optional[float] = None,
                predicted_funding: Optional[float] = None) -> Optional[TradingSignal]:
        """
        Enhanced analysis pipeline:
        
        1. Run rule-based strategy → base TradingSignal
        2. Extract ML features → get ML prediction
        3. Get sentiment adjustment
        4. Consult RL agent
        5. Blend all sources → final TradingSignal
        """
        if not self._initialized:
            logger.warning("AI strategy not initialized, falling back to rule-based")
            return self.strategy.analyze(df, symbol, funding_rate, predicted_funding)

        self._stats['signals_analyzed'] += 1

        # ── Step 1: Rule-based signal ──
        base_signal = self.strategy.analyze(df, symbol, funding_rate, predicted_funding)
        if base_signal is None:
            return None

        # ── Step 2: ML prediction ──
        ml_prediction = self._get_ml_prediction(df)

        # ── Step 3: Sentiment ──
        sentiment_adj = self._get_sentiment_adjustment(base_signal)

        # ── Step 4: RL agent decision ──
        rl_decision = self._get_rl_decision(df, base_signal)

        # ── Step 5: Blend everything ──
        final_signal = self._blend_signals(
            base_signal, ml_prediction, sentiment_adj, rl_decision, symbol
        )

        # Background: try training ML if not ready
        if not self._ml_ready and len(df) >= 200:
            self._train_ml_background(df)

        # Background: periodic GA optimization
        self._maybe_run_ga(df)

        return final_signal

    def _get_ml_prediction(self, df: pd.DataFrame) -> Optional[Dict]:
        """Get ML prediction if model is ready."""
        if not self._ml_ready:
            return None
        
        try:
            prediction = self.ml_predictor.predict(df)
            self._stats['ml_predictions'] += 1
            return prediction
        except Exception as e:
            logger.debug(f"ML prediction failed: {e}")
            return None

    def _get_sentiment_adjustment(self, signal: TradingSignal) -> Dict:
        """Get sentiment-based adjustment."""
        try:
            return self.sentiment.get_trading_adjustment(self._exchange)
        except Exception:
            return {
                'long_multiplier': 1.0,
                'short_multiplier': 1.0,
                'confidence_boost': 0.0,
                'recommendation': 'neutral',
            }

    def _get_rl_decision(self, df: pd.DataFrame, signal: TradingSignal) -> Dict:
        """Consult RL agent about trade quality."""
        try:
            latest = df.iloc[-1]
            context = {
                'atr_pct': float(latest.get('atr', 0)) / float(latest['close']) * 100 if latest['close'] > 0 else 1.0,
                'ema_fast': float(latest.get('ema_9', latest['close'])),
                'ema_slow': float(latest.get('ema_50', latest['close'])),
                'close': float(latest['close']),
                'rsi': float(latest.get('rsi', 50)),
                'volume_ratio': float(latest.get('volume_ratio', 1.0)),
                'bb_pct': float(latest.get('bb_pct', 0.5)),
                'hour': int(latest.name.hour) if hasattr(latest.name, 'hour') else 12,
            }
            context_str = self.adaptive_agent.discretize_context(context)
            should_trade, adjusted_conf, reason = self.adaptive_agent.should_take_trade(context_str, signal.strength)
            self._stats['rl_decisions'] += 1
            return {'take_trade': should_trade, 'confidence': adjusted_conf, 'reason': reason}
        except Exception as e:
            logger.debug(f"RL decision failed: {e}")
            return {'take_trade': True, 'confidence': 0.5, 'reason': 'rl_error'}

    def _blend_signals(self, base_signal: TradingSignal,
                       ml_pred: Optional[Dict],
                       sentiment: Dict,
                       rl_decision: Dict,
                       symbol: str) -> Optional[TradingSignal]:
        """
        Blend rule-based signal with AI sources.
        
        Decision matrix:
          - If rule says NEUTRAL and ML isn't strongly disagreeing → NEUTRAL
          - If rule says LONG/SHORT, check ML agreement/disagreement
          - Apply sentiment multiplier
          - Let RL agent gate the trade
        """
        reasons = list(base_signal.reasons)
        
        # Start with base strength
        base_strength = base_signal.strength
        
        # If base is neutral, only override if ML is very confident
        if base_signal.signal_type == SignalType.NEUTRAL:
            if ml_pred and ml_pred.get('confidence', 0) > self.ML_VETO_THRESHOLD:
                ml_dir = ml_pred.get('direction', 'NEUTRAL')
                if ml_dir in ('LONG', 'SHORT'):
                    logger.info(f"[AI] ML override: neutral → {ml_dir} (conf={ml_pred['confidence']:.2f})")
                    reasons.append(f"AI_ML_override_{ml_dir}")
                    self._stats['signals_modified'] += 1
                    
                    new_type = SignalType.LONG if ml_dir == 'LONG' else SignalType.SHORT
                    new_strength = ml_pred['confidence'] * 0.8  # Discount ML-only signals
                    
                    return TradingSignal(
                        symbol=base_signal.symbol,
                        signal_type=new_type,
                        strength=min(new_strength, 1.0),
                        entry_price=base_signal.entry_price,
                        stop_loss=base_signal.stop_loss,
                        take_profit=base_signal.take_profit,
                        reasons=reasons,
                        indicators=base_signal.indicators,
                        timestamp=base_signal.timestamp,
                    )
            return base_signal  # Stay neutral

        # ── Base signal is LONG or SHORT — blend with AI ──
        blended_strength = base_strength

        # ── ML modifier ──
        if ml_pred and ml_pred.get('confidence', 0) > 0.4:
            ml_dir = ml_pred.get('direction', 'NEUTRAL')
            ml_conf = ml_pred['confidence']
            
            signal_dir = 'LONG' if base_signal.signal_type == SignalType.LONG else 'SHORT'
            
            if ml_dir == signal_dir:
                # ML agrees — boost
                boost = ml_conf * self.ML_WEIGHT
                blended_strength += boost
                reasons.append(f"AI_ML_agrees({ml_conf:.0%})")
                self._stats['signals_boosted'] += 1
                logger.debug(f"[AI] ML agrees with {signal_dir}, +{boost:.3f}")
                
            elif ml_dir != 'NEUTRAL' and ml_conf > self.ML_VETO_THRESHOLD:
                # ML strongly disagrees — veto
                logger.info(f"[AI] ML VETO: {signal_dir} signal vetoed by ML ({ml_dir} at {ml_conf:.0%})")
                reasons.append(f"AI_ML_veto({ml_dir}_{ml_conf:.0%})")
                self._stats['signals_vetoed'] += 1
                
                return TradingSignal(
                    symbol=base_signal.symbol,
                    signal_type=SignalType.NEUTRAL,
                    strength=0.0,
                    entry_price=base_signal.entry_price,
                    stop_loss=base_signal.stop_loss,
                    take_profit=base_signal.take_profit,
                    reasons=reasons,
                    indicators=base_signal.indicators,
                    timestamp=base_signal.timestamp,
                )
            elif ml_dir != 'NEUTRAL':
                # ML mildly disagrees — reduce strength
                penalty = ml_conf * self.ML_WEIGHT * 0.5
                blended_strength -= penalty
                reasons.append(f"AI_ML_caution({ml_dir}_{ml_conf:.0%})")

        # ── Sentiment modifier ──
        if base_signal.signal_type == SignalType.LONG:
            sent_mult = sentiment.get('long_multiplier', 1.0)
        else:
            sent_mult = sentiment.get('short_multiplier', 1.0)
        
        conf_boost = sentiment.get('confidence_boost', 0.0)
        blended_strength = blended_strength * (1.0 + (sent_mult - 1.0) * self.SENTIMENT_WEIGHT)
        blended_strength += conf_boost * self.SENTIMENT_WEIGHT
        
        if sentiment.get('recommendation', 'neutral') != 'neutral':
            reasons.append(f"AI_sentiment_{sentiment['recommendation']}")

        # ── RL agent gate ──
        if not rl_decision.get('take_trade', True):
            rl_conf = rl_decision.get('confidence', 0.5)
            if rl_conf > 0.65:
                # RL strongly opposes — veto
                logger.info(f"[AI] RL agent vetoed trade (conf={rl_conf:.2f})")
                reasons.append(f"AI_RL_veto({rl_conf:.0%})")
                self._stats['signals_vetoed'] += 1
                
                return TradingSignal(
                    symbol=base_signal.symbol,
                    signal_type=SignalType.NEUTRAL,
                    strength=0.0,
                    entry_price=base_signal.entry_price,
                    stop_loss=base_signal.stop_loss,
                    take_profit=base_signal.take_profit,
                    reasons=reasons,
                    indicators=base_signal.indicators,
                    timestamp=base_signal.timestamp,
                )
            else:
                # RL mildly opposes — reduce strength
                blended_strength *= 0.85
                reasons.append(f"AI_RL_caution({rl_conf:.0%})")
        else:
            rl_conf = rl_decision.get('confidence', 0.5)
            if rl_conf > 0.7:
                blended_strength *= 1.05  # Slight boost for RL approval
                reasons.append(f"AI_RL_approved({rl_conf:.0%})")

        # ── Final strength check ──
        blended_strength = max(0.0, min(1.0, blended_strength))

        if blended_strength < self.MIN_ENSEMBLE_STRENGTH:
            self._stats['signals_vetoed'] += 1
            reasons.append(f"AI_strength_too_low({blended_strength:.2f})")
            return TradingSignal(
                symbol=base_signal.symbol,
                signal_type=SignalType.NEUTRAL,
                strength=0.0,
                entry_price=base_signal.entry_price,
                stop_loss=base_signal.stop_loss,
                take_profit=base_signal.take_profit,
                reasons=reasons,
                indicators=base_signal.indicators,
                timestamp=base_signal.timestamp,
            )

        was_modified = abs(blended_strength - base_strength) > 0.01
        if was_modified:
            self._stats['signals_modified'] += 1
            logger.info(
                f"[AI] Signal modified: {base_strength:.3f} → {blended_strength:.3f} "
                f"({'+' if blended_strength > base_strength else ''}{blended_strength - base_strength:.3f})"
            )

        return TradingSignal(
            symbol=base_signal.symbol,
            signal_type=base_signal.signal_type,
            strength=blended_strength,
            entry_price=base_signal.entry_price,
            stop_loss=base_signal.stop_loss,
            take_profit=base_signal.take_profit,
            reasons=reasons,
            indicators=base_signal.indicators,
            timestamp=base_signal.timestamp,
        )

    def record_trade_outcome(self, df: pd.DataFrame, won: bool, pnl_pct: float):
        """
        Called after a trade closes — updates RL agent and tracks performance.
        """
        try:
            latest = df.iloc[-1] if len(df) > 0 else None
            if latest is not None:
                context = {
                    'atr_pct': float(latest.get('atr', 0)) / float(latest['close']) * 100 if latest['close'] > 0 else 1.0,
                    'ema_fast': float(latest.get('ema_9', latest['close'])),
                    'ema_slow': float(latest.get('ema_50', latest['close'])),
                    'close': float(latest['close']),
                    'rsi': float(latest.get('rsi', 50)),
                    'volume_ratio': float(latest.get('volume_ratio', 1.0)),
                    'bb_pct': float(latest.get('bb_pct', 0.5)),
                    'hour': int(latest.name.hour) if hasattr(latest.name, 'hour') else 12,
                }
                context_str = self.adaptive_agent.discretize_context(context)
                self.adaptive_agent.record_outcome(context_str, won, pnl_pct)
                self.adaptive_agent.save()
                logger.info(f"[AI] Trade outcome recorded: {'WIN' if won else 'LOSS'} {pnl_pct:+.2f}%")
        except Exception as e:
            logger.debug(f"Failed to record trade outcome: {e}")

    def _train_ml_background(self, df: pd.DataFrame):
        """Train ML models in the background using available data."""
        def _train():
            try:
                logger.info("[AI] Starting background ML training...")
                self.ml_predictor.train(df)
                self.ml_predictor.save()
                self._ml_ready = True
                logger.info("[AI] ML training complete — models saved")
            except Exception as e:
                logger.warning(f"[AI] ML training failed: {e}")
                logger.debug(traceback.format_exc())

        t = threading.Thread(target=_train, daemon=True, name="ML-Training")
        t.start()

    def _maybe_run_ga(self, df: pd.DataFrame):
        """Periodically run genetic optimization in background."""
        now = time.time()
        if now - self._last_ga_run < self._ga_interval:
            return
        if self._ga_thread and self._ga_thread.is_alive():
            return

        self._last_ga_run = now

        def _run_ga():
            try:
                if self.genetic_optimizer and len(df) >= 200:
                    logger.info("[AI] Starting background GA optimization...")
                    self.genetic_optimizer.evolve(
                        df, generations=10, population_size=20
                    )
                    self.genetic_optimizer.save()
                    overrides = self.genetic_optimizer.get_parameter_overrides()
                    if overrides:
                        self._apply_parameter_overrides(overrides)
                        logger.info(f"[AI] GA optimization complete — applied overrides: {list(overrides.keys())}")
            except Exception as e:
                logger.warning(f"[AI] GA optimization failed: {e}")

        self._ga_thread = threading.Thread(target=_run_ga, daemon=True, name="GA-Optimizer")
        self._ga_thread.start()

    def _apply_parameter_overrides(self, overrides: Dict):
        """Apply GA-discovered parameter overrides to settings."""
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
                # Integer parameters
                if ga_key in ('RSI_OVERBOUGHT', 'RSI_OVERSOLD', 'EMA_FAST', 'EMA_MEDIUM', 'EMA_SLOW', 'MIN_ADX_THRESHOLD'):
                    val = int(round(val))
                setattr(settings, setting_key, val)
                logger.debug(f"[AI] GA override: {setting_key} = {val}")

    def get_stats(self) -> Dict:
        """Get AI stats for dashboard."""
        stats = dict(self._stats)
        stats['ml_ready'] = self._ml_ready
        stats['rl_total_outcomes'] = self.adaptive_agent.total_outcomes
        stats['rl_exploration_rate'] = round(self.adaptive_agent.exploration_rate, 3)
        stats['ga_best_fitness'] = None
        if self.genetic_optimizer and self.genetic_optimizer.best_individual:
            stats['ga_best_fitness'] = round(self.genetic_optimizer.best_individual.fitness, 3)
        
        # Sentiment
        try:
            s = self.sentiment.get_stats()
            stats['sentiment'] = s
        except:
            stats['sentiment'] = None
        
        # ML model info
        if self._ml_ready:
            try:
                stats['ml_models'] = list(self.ml_predictor.model_weights.keys())
                stats['ml_weights'] = {k: round(v, 3) for k, v in self.ml_predictor.model_weights.items()}
            except:
                pass

        # RL context report
        try:
            stats['rl_report'] = self.adaptive_agent.get_context_report()
        except:
            stats['rl_report'] = {}

        return stats
