"""
Master Trading Engine v5.0
===========================
Unified strategy that orchestrates ALL trading decisions through a layered pipeline:

Layer 1: Market Regime Classification (AdvancedRegimeClassifier)
Layer 2: Symbol Quality Assessment (SymbolQualityFilter)
Layer 3: Multi-Timeframe Confirmation (MultiTimeframeEngine)
Layer 4: Signal Generation (SmartMomentumStrategy) 
Layer 5: AI Ensemble Validation (ML + RL + Sentiment)
Layer 6: Volatility-Adaptive Risk (VolatilityRiskEngine)
Layer 7: Position Sizing + Integrated Risk (IntegratedRiskEngine)

ALL layers must approve before a trade is taken.
Each layer can modify, reduce, or veto the signal.

Targets (from Phase 1 analysis):
- Win rate: 22% -> >45%
- R:R: maintain >2.5
- Reduce premature stop-outs (68% of losses in <10 min)
- Quality over quantity
"""
import math
import time
import threading
import pandas as pd
from typing import Optional, Dict, Tuple, List
from datetime import datetime

from config import settings
from indicators import TechnicalIndicators
from strategies.strategy import TradingSignal, SignalType
from strategies.smart_momentum import SmartMomentumStrategy
from strategies.setup_quality import SetupQualityGate, SetupGrade
from ai.regime_classifier import AdvancedRegimeClassifier, MarketRegime, RegimeState
from ai.symbol_quality import SymbolQualityFilter
from ai.multi_timeframe import MultiTimeframeEngine, TimeframeAlignment
from risk.volatility_risk import VolatilityRiskEngine
from risk.integrated_risk import IntegratedRiskEngine
from utils.logger import get_logger

# Optional AI modules
try:
    from ai.ml_predictor import MLPredictor
    ML_AVAILABLE = True
except ImportError:
    ML_AVAILABLE = False

try:
    from ai.adaptive_agent import AdaptiveAgent
    RL_AVAILABLE = True
except ImportError:
    RL_AVAILABLE = False

try:
    from ai.sentiment import SentimentAnalyzer
    SENTIMENT_AVAILABLE = True
except ImportError:
    SENTIMENT_AVAILABLE = False

logger = get_logger(__name__)


class MasterTradingEngine:
    """
    Master Trading Engine v5.0
    
    Orchestrates all analysis layers into a single decision pipeline.
    Each layer can boost, reduce, or veto a signal.
    
    Usage:
        engine = MasterTradingEngine()
        engine.initialize(exchange)
        
        # In trading loop:
        result = engine.analyze(symbol, df_15m, df_1h, df_4h, funding_rate)
        if result and result['signal'].is_valid:
            execute_trade(result)
    """
    
    STRATEGY_VERSION = "6.0.0"
    
    # v6.1: Raised from 0.60 → 0.62. Backtest showed 28% WR with 0.60.
    # Combined with B-grade elimination, this should push WR above 35%.
    MIN_AGREEMENT_SCORE = 0.62
    
    # Layer weights for agreement scoring
    WEIGHT_REGIME = 0.15
    WEIGHT_QUALITY = 0.10
    WEIGHT_MTF = 0.20
    WEIGHT_SIGNAL = 0.30
    WEIGHT_AI = 0.15
    WEIGHT_RISK = 0.10
    
    def __init__(self):
        # Core strategy
        self.strategy: Optional[SmartMomentumStrategy] = None
        
        # Analysis layers
        self.regime_classifier = AdvancedRegimeClassifier()
        self.quality_filter = SymbolQualityFilter()
        self.mtf_engine = MultiTimeframeEngine()
        self.vol_risk = VolatilityRiskEngine()
        self.risk_engine = IntegratedRiskEngine()
        self.setup_gate = SetupQualityGate()  # v6.0: Best-setup-only filter
        
        # Optional AI modules
        self.ml_predictor: Optional[object] = None
        self.rl_agent: Optional[object] = None
        self.sentiment: Optional[object] = None
        
        self._exchange = None
        self._initialized = False
        self._ml_ready = False
        
        # Statistics
        self._stats = {
            'total_analyzed': 0,
            'signals_generated': 0,
            'signals_approved': 0,
            'regime_vetoes': 0,
            'quality_vetoes': 0,
            'mtf_vetoes': 0,
            'ai_vetoes': 0,
            'risk_vetoes': 0,
        }
    
    def get_name(self) -> str:
        return "Master Engine"
    
    def initialize(self, exchange=None):
        """Initialize all components."""
        self._exchange = exchange
        logger.info("=" * 60)
        logger.info("INITIALIZING MASTER TRADING ENGINE v5.0")
        logger.info("=" * 60)
        
        # Core strategy
        self.strategy = SmartMomentumStrategy(exchange)
        
        # ML predictor
        if ML_AVAILABLE:
            try:
                self.ml_predictor = MLPredictor()
                self.ml_predictor.load()
                if self.ml_predictor.models:
                    self._ml_ready = True
                    logger.info("ML predictor loaded")
                else:
                    logger.info("No ML models yet - will train on first data")
            except Exception as e:
                logger.warning(f"ML init failed: {e}")
        
        # RL agent
        if RL_AVAILABLE:
            try:
                self.rl_agent = AdaptiveAgent()
                self.rl_agent.load()
                logger.info(f"RL agent loaded ({self.rl_agent.total_outcomes} outcomes)")
            except Exception as e:
                logger.warning(f"RL init failed: {e}")
        
        # Sentiment
        if SENTIMENT_AVAILABLE:
            try:
                self.sentiment = SentimentAnalyzer()
                logger.info("Sentiment analyzer loaded")
            except Exception as e:
                logger.warning(f"Sentiment init failed: {e}")
        
        self._initialized = True
        logger.info("Master Trading Engine v6.0 READY — BEST SETUP ONLY MODE")
        logger.info(f"Layers: Regime + Quality + MTF + Signal + AI + Risk + SetupGate")
        logger.info(f"Min Agreement: {self.MIN_AGREEMENT_SCORE} | Min Setup Score: {self.setup_gate.MIN_TRADE_SCORE}")
        logger.info(f"ML={'ON' if self._ml_ready else 'OFF'} RL={'ON' if self.rl_agent else 'OFF'} Sentiment={'ON' if self.sentiment else 'OFF'}")
        logger.info("=" * 60)
    
    def analyze(
        self,
        symbol: str,
        df_15m: pd.DataFrame,
        df_1h: Optional[pd.DataFrame] = None,
        df_4h: Optional[pd.DataFrame] = None,
        funding_rate: Optional[float] = None,
        predicted_funding: Optional[float] = None,
        current_balance: float = 0,
        open_positions: Optional[Dict] = None,
    ) -> Optional[dict]:
        """
        Full analysis pipeline through all layers.
        
        Returns:
            dict with 'signal', 'risk_params', 'position_size', 'agreement_score', 
            'regime', 'quality', 'mtf', 'notes'
            or None if no trade should be taken.
        """
        if not self._initialized:
            logger.warning("Engine not initialized")
            return None
        
        self._stats['total_analyzed'] += 1
        open_positions = open_positions or {}
        
        # Ensure indicators
        if len(df_15m) < 50:
            return None
        
        if 'ema_fast' not in df_15m.columns:
            df_15m = TechnicalIndicators.add_all_indicators(df_15m)
        
        if df_1h is not None and len(df_1h) >= 50 and 'ema_fast' not in df_1h.columns:
            df_1h = TechnicalIndicators.add_all_indicators(df_1h)
        
        if df_4h is not None and len(df_4h) >= 50 and 'ema_fast' not in df_4h.columns:
            df_4h = TechnicalIndicators.add_all_indicators(df_4h)
        
        agreement_score = 0.0
        notes = []
        
        # =====================================================================
        # LAYER 1: REGIME CLASSIFICATION
        # =====================================================================
        regime_state = self.regime_classifier.classify(df_15m, symbol)
        
        regime_score = regime_state.confidence
        if regime_state.regime == MarketRegime.LOW_VOL_COMPRESSION:
            regime_score *= 0.5  # Low confidence in compressions
            notes.append("LowVol compression")
        elif regime_state.regime in [MarketRegime.TRENDING_UP, MarketRegime.TRENDING_DOWN]:
            regime_score *= 1.2  # Boost in trends
            notes.append(f"Trend: {regime_state.regime.value}")
        
        agreement_score += min(regime_score, 1.0) * self.WEIGHT_REGIME
        
        # =====================================================================
        # LAYER 2: SYMBOL QUALITY
        # =====================================================================
        quality = self.quality_filter.assess_quality(symbol, df_15m, regime_state=regime_state)
        
        if not quality.tradeable:
            self._stats['quality_vetoes'] += 1
            return None
        
        quality_score_norm = quality.quality_score / 100.0
        agreement_score += quality_score_norm * self.WEIGHT_QUALITY
        
        # =====================================================================
        # LAYER 3: MULTI-TIMEFRAME CONFIRMATION
        # =====================================================================
        mtf = self.mtf_engine.analyze(df_15m, df_1h, df_4h, symbol, regime_state)
        
        # MTF confidence boost/penalty
        mtf_score = 0.5  # Base
        if mtf.alignment in [TimeframeAlignment.STRONG_BULLISH, TimeframeAlignment.STRONG_BEARISH]:
            mtf_score = 1.0
        elif mtf.alignment == TimeframeAlignment.CONFLICTING:
            mtf_score = 0.1
        elif mtf.alignment in [TimeframeAlignment.WEAK_BULLISH, TimeframeAlignment.WEAK_BEARISH]:
            mtf_score = 0.7
        
        agreement_score += mtf_score * self.WEIGHT_MTF
        
        # =====================================================================
        # LAYER 4: SIGNAL GENERATION
        # =====================================================================
        signal = self.strategy.analyze(
            df_15m, symbol,
            funding_rate=funding_rate,
            predicted_funding=predicted_funding,
            df_1h=df_1h,
        )
        
        if signal is None or signal.signal_type == SignalType.NEUTRAL:
            return None  # No signal = no trade
        
        self._stats['signals_generated'] += 1
        signal_dir = signal.signal_type.name  # 'LONG' or 'SHORT'
        
        # v6.1: Momentum exhaustion filter — don't chase moves that already happened
        # If price moved > 2x ATR in signal direction in last 4 bars, it's likely exhausted
        if len(df_15m) >= 5:
            recent_move = abs(df_15m.iloc[-1]['close'] - df_15m.iloc[-4]['close'])
            current_atr = df_15m.iloc[-1].get('atr', df_15m.iloc[-1]['close'] * 0.01)
            if not (math.isnan(current_atr) or current_atr <= 0):
                if recent_move > current_atr * 2.0:  # v6.1: tightened from 2.5 to 2.0
                    move_dir = 1 if df_15m.iloc[-1]['close'] > df_15m.iloc[-4]['close'] else -1
                    if (signal_dir == 'LONG' and move_dir == 1) or (signal_dir == 'SHORT' and move_dir == -1):
                        self._stats.setdefault('exhaustion_vetoes', 0)
                        self._stats['exhaustion_vetoes'] += 1
                        return None  # Don't chase
        
        # v6.1: Require at least weak_bullish MTF for longs (longs 39% WR in backtest)
        if signal_dir == 'LONG' and mtf.alignment not in [
            TimeframeAlignment.STRONG_BULLISH, TimeframeAlignment.WEAK_BULLISH
        ]:
            self._stats['mtf_vetoes'] += 1
            logger.info(f"[MTF VETO] {symbol}: Long requires bullish MTF, got {mtf.alignment.value}")
            return None
        
        # Validate signal direction against MTF
        mtf_approved, mtf_reason = self.mtf_engine.validate_signal_direction(
            signal_dir, mtf, regime_state
        )
        if not mtf_approved:
            self._stats['mtf_vetoes'] += 1
            logger.info(f"[MTF VETO] {symbol}: {mtf_reason}")
            return None
        
        # Direction bias from quality filter
        if quality.direction_bias == 'skip':
            self._stats['quality_vetoes'] += 1
            return None
        elif quality.direction_bias == 'long_only' and signal_dir == 'SHORT':
            self._stats['quality_vetoes'] += 1
            logger.info(f"[QUALITY] {symbol}: Short blocked (long_only bias)")
            return None
        elif quality.direction_bias == 'short_only' and signal_dir == 'LONG':
            self._stats['quality_vetoes'] += 1
            logger.info(f"[QUALITY] {symbol}: Long blocked (short_only bias)")
            return None
        
        # Regime direction check
        if signal_dir == 'LONG' and not regime_state.allow_trend_following and not regime_state.allow_mean_reversion:
            self._stats['regime_vetoes'] += 1
            return None
        
        # Apply MTF confidence boost to signal
        signal_strength = signal.strength + mtf.confidence_boost
        signal_strength = max(0.0, min(1.0, signal_strength))
        
        agreement_score += signal_strength * self.WEIGHT_SIGNAL
        
        # =====================================================================
        # LAYER 5: AI ENSEMBLE VALIDATION
        # =====================================================================
        ai_score = 0.5  # Default: neutral
        
        # ML prediction
        if self._ml_ready and self.ml_predictor:
            try:
                ml_pred = self.ml_predictor.predict(df_15m)
                if ml_pred:
                    ml_dir = ml_pred.get('direction', 'NEUTRAL')
                    ml_conf = ml_pred.get('confidence', 0.5)
                    
                    if ml_dir == signal_dir:
                        ai_score += 0.3 * ml_conf  # ML agrees
                        notes.append(f"ML agrees({ml_conf:.0%})")
                    elif ml_dir != 'NEUTRAL' and ml_conf > 0.85:
                        # v5.1: Raised from 0.70→0.85. ML model was trained on
                        # losing data (32% WR), so moderate-confidence vetoes
                        # were blocking good signals. Only veto at very high conf.
                        self._stats['ai_vetoes'] += 1
                        logger.info(f"[AI VETO] {symbol}: ML strongly disagrees ({ml_dir} at {ml_conf:.0%})")
                        return None
                    elif ml_dir != 'NEUTRAL':
                        ai_score -= 0.15 * ml_conf  # Mild disagreement
            except Exception as e:
                logger.debug(f"ML prediction failed: {e}")
        
        # RL agent
        if self.rl_agent:
            try:
                latest = df_15m.iloc[-1]
                context = {
                    'atr_pct': float(latest.get('atr', 0)) / float(latest['close']) * 100 if latest['close'] > 0 else 1.0,
                    'rsi': float(latest.get('rsi', 50)),
                    'volume_ratio': float(latest.get('volume_ratio', 1.0)),
                    'trend': int(latest.get('trend', 0)),
                }
                context_str = self.rl_agent.discretize_context(context)
                should_trade, rl_conf, rl_reason = self.rl_agent.should_take_trade(
                    context_str, signal_strength
                )
                
                if not should_trade and rl_conf > 0.80:
                    # v5.1: Raised from 0.65→0.80. Same rationale as ML veto.
                    self._stats['ai_vetoes'] += 1
                    logger.info(f"[RL VETO] {symbol}: RL opposes ({rl_reason}, conf={rl_conf:.2f})")
                    return None
                elif should_trade:
                    ai_score += 0.2 * rl_conf
            except Exception as e:
                logger.debug(f"RL decision failed: {e}")
        
        # Sentiment
        if self.sentiment and self._exchange:
            try:
                sent = self.sentiment.get_trading_adjustment(self._exchange)
                if signal_dir == 'LONG':
                    ai_score *= sent.get('long_multiplier', 1.0)
                else:
                    ai_score *= sent.get('short_multiplier', 1.0)
            except Exception:
                pass
        
        ai_score = max(0.0, min(1.0, ai_score))
        agreement_score += ai_score * self.WEIGHT_AI
        
        # =====================================================================
        # LAYER 6: VOLATILITY-ADAPTIVE RISK PARAMETERS
        # =====================================================================
        latest = df_15m.iloc[-1]
        atr = latest.get('atr', 0)
        if math.isnan(atr) or atr <= 0:
            atr = latest['close'] * 0.01
        
        risk_params = self.vol_risk.compute_risk_params(
            entry_price=signal.entry_price,
            side=signal_dir,
            atr=atr,
            df=df_15m,
            symbol=symbol,
            regime_state=regime_state,
        )
        
        # v6.0: Raised R:R minimum from 1.5 → 1.8 (setup gate also enforces this)
        if risk_params.risk_reward_ratio < 1.8:
            self._stats['risk_vetoes'] += 1
            logger.info(f"[RISK] {symbol}: R:R too low ({risk_params.risk_reward_ratio:.2f} < 1.8)")
            return None
        
        risk_score = min(1.0, risk_params.risk_reward_ratio / 5.0)
        agreement_score += risk_score * self.WEIGHT_RISK
        
        # =====================================================================
        # LAYER 7: INTEGRATED RISK CHECK
        # =====================================================================
        approved, risk_reason = self.risk_engine.pre_trade_check(
            symbol=symbol,
            side=signal_dir,
            current_balance=current_balance,
            open_positions=open_positions,
            regime_state=regime_state,
            quality_score=quality.quality_score,
        )
        
        if not approved:
            self._stats['risk_vetoes'] += 1
            logger.info(f"[RISK] {symbol}: {risk_reason}")
            return None
        
        # =====================================================================
        # LAYER 8: SETUP QUALITY GATE — "BEST SETUP ONLY" (v6.0)
        # =====================================================================
        # This is the most important filter. Even if all 7 layers pass,
        # we only take the trade if the COMPLETE SETUP scores A-grade.
        # This prevents marginal trades that individually pass each layer
        # but collectively lack the confluence for a high-probability trade.
        
        latest_for_setup = df_15m.iloc[-1]
        
        # Determine if EMAs are stacked in signal direction
        ema_fast_val = latest_for_setup.get('ema_fast', 0)
        ema_med_val = latest_for_setup.get('ema_medium', 0)
        ema_slow_val = latest_for_setup.get('ema_slow', 0)
        if signal_dir == 'LONG':
            ema_aligned = ema_fast_val > ema_med_val > ema_slow_val
        else:
            ema_aligned = ema_fast_val < ema_med_val < ema_slow_val
        
        # MACD histogram direction matches signal
        macd_hist = latest_for_setup.get('macd_hist', 0)
        macd_agrees = (signal_dir == 'LONG' and macd_hist > 0) or \
                      (signal_dir == 'SHORT' and macd_hist < 0)
        
        # Regime direction check
        regime_allows = True
        if signal_dir == 'LONG':
            regime_allows = regime_state.allow_trend_following or regime_state.allow_mean_reversion
        elif signal_dir == 'SHORT':
            regime_allows = regime_state.allow_trend_following or regime_state.allow_mean_reversion
        
        setup = self.setup_gate.assess(
            symbol=symbol,
            signal_dir=signal_dir,
            signal_strength=signal_strength,
            agreement_score=agreement_score,
            mtf_alignment=mtf.alignment.value,
            mtf_confidence_boost=mtf.confidence_boost,
            regime_value=regime_state.regime.value,
            regime_confidence=regime_state.confidence,
            regime_allows_direction=regime_allows,
            quality_score=quality.quality_score,
            risk_reward_ratio=risk_params.risk_reward_ratio,
            volume_ratio=float(latest_for_setup.get('volume_ratio', 1.0)),
            adx=float(latest_for_setup.get('adx', 20)),
            rsi=float(latest_for_setup.get('rsi', 50)),
            ema_aligned=ema_aligned,
            macd_agrees=macd_agrees,
            ai_score=ai_score,
            higher_tf_trend=mtf.higher_trend,
            funding_rate=funding_rate,
        )
        
        if not setup.take_trade:
            self._stats.setdefault('setup_rejects', 0)
            self._stats['setup_rejects'] += 1
            return None
        
        # =====================================================================
        # FINAL AGREEMENT CHECK (v6.0: threshold raised to 0.60)
        # =====================================================================
        min_threshold = self.MIN_AGREEMENT_SCORE
        if regime_state.regime in [MarketRegime.HIGH_VOL_BREAKOUT, MarketRegime.LOW_VOL_COMPRESSION]:
            min_threshold += 0.05  # 0.65 in uncertain regimes
        
        if agreement_score < min_threshold:
            logger.info(
                f"[AGREEMENT] {symbol}: Score {agreement_score:.3f} < {min_threshold:.3f} "
                f"(regime={regime_state.regime.value}, quality={quality.quality_score:.0f})"
            )
            return None
        
        self._stats['signals_approved'] += 1
        
        # Build the final enhanced signal with adaptive SL/TP
        enhanced_signal = TradingSignal(
            symbol=symbol,
            signal_type=signal.signal_type,
            strength=signal_strength,
            entry_price=signal.entry_price,
            stop_loss=risk_params.stop_loss_price,
            take_profit=risk_params.take_profit_price,
            reasons=signal.reasons + notes + [f"Setup={setup.grade.value}({setup.score:.0f})"],
            indicators=signal.indicators,
            timestamp=signal.timestamp,
        )
        
        # Position sizing — scaled by setup quality
        base_position_size = self.risk_engine.compute_position_size(
            entry_price=signal.entry_price,
            risk_params=risk_params,
            current_balance=current_balance,
            quality_score=quality.quality_score,
        )
        # base_position_size is a dict — scale the quantity by setup multiplier
        position_size = {
            k: (v * setup.size_multiplier if k in ('quantity', 'notional_value', 'margin_required', 'risk_amount') else v)
            for k, v in base_position_size.items()
        }
        
        logger.info(
            f"[APPROVED {setup.grade.value}] {symbol} {signal_dir} | "
            f"Setup={setup.score:.0f}/100 Agreement={agreement_score:.3f} | "
            f"SL={risk_params.stop_loss_pct:.2f}% TP={risk_params.take_profit_pct:.2f}% "
            f"R:R={risk_params.risk_reward_ratio:.1f} | "
            f"Regime={regime_state.regime.value} Quality={quality.quality_score:.0f} "
            f"MTF={mtf.alignment.value} | Size={setup.size_multiplier:.0%}"
        )
        
        return {
            'signal': enhanced_signal,
            'risk_params': risk_params,
            'position_size': position_size,
            'agreement_score': agreement_score,
            'setup_grade': setup.grade.value,
            'setup_score': setup.score,
            'regime': regime_state,
            'quality': quality,
            'mtf': mtf,
            'notes': notes,
        }
    
    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """
        Compatibility method for main.py.
        In v5.0, validation is done inside analyze(), so this always returns True.
        """
        return True
    
    def record_trade_outcome(self, symbol: str, won: bool, pnl: float, pnl_pct: float, 
                              side: str, duration_min: float, df: pd.DataFrame = None):
        """
        Record trade outcome for learning.
        Updates quality filter, RL agent, and risk engine.
        """
        # Update quality filter
        self.quality_filter.record_trade_result(symbol, pnl, side, duration_min)
        
        # Update RL agent
        if self.rl_agent and df is not None and len(df) > 0:
            try:
                latest = df.iloc[-1]
                context = {
                    'atr_pct': float(latest.get('atr', 0)) / float(latest['close']) * 100 if latest['close'] > 0 else 1.0,
                    'rsi': float(latest.get('rsi', 50)),
                    'volume_ratio': float(latest.get('volume_ratio', 1.0)),
                    'trend': int(latest.get('trend', 0)),
                }
                context_str = self.rl_agent.discretize_context(context)
                self.rl_agent.record_outcome(context_str, won, pnl_pct)
                self.rl_agent.save()
            except Exception as e:
                logger.debug(f"RL outcome recording failed: {e}")
        
        # Update risk engine
        self.risk_engine.record_trade_close(symbol, pnl)
        
        logger.info(f"[LEARN] {symbol}: {'WIN' if won else 'LOSS'} ${pnl:+.4f} ({pnl_pct:+.2f}%) {duration_min:.0f}min")
    
    def get_stats(self) -> dict:
        """Get engine statistics for dashboard."""
        stats = dict(self._stats)
        stats['version'] = self.STRATEGY_VERSION
        stats['approval_rate'] = (
            self._stats['signals_approved'] / max(1, self._stats['signals_generated']) * 100
        )
        stats['ml_ready'] = self._ml_ready
        stats['risk_summary'] = self.risk_engine.get_risk_summary()
        stats['setup_gate'] = self.setup_gate.get_stats()
        return stats
    
    def get_regime_for_symbol(self, symbol: str) -> Optional[RegimeState]:
        """Get cached regime for a symbol."""
        return self.regime_classifier.get_cached_regime(symbol)

    # Background ML training
    def train_ml_if_needed(self, df: pd.DataFrame):
        """Train ML models in background if not ready."""
        if self._ml_ready or self.ml_predictor is None:
            return
        if len(df) < 200:
            return
        
        def _train():
            try:
                logger.info("[ML] Background training started...")
                self.ml_predictor.train(df)
                self.ml_predictor.save()
                self._ml_ready = True
                logger.info("[ML] Training complete")
            except Exception as e:
                logger.warning(f"[ML] Training failed: {e}")
        
        t = threading.Thread(target=_train, daemon=True, name="ML-Train")
        t.start()
