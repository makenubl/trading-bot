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
import os
import json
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
from ai.coin_pattern_learner import CoinPatternLearner

# Optional AI modules
try:
    from ai.ml_predictor import MLPredictor
    ML_AVAILABLE = True
except ImportError:
    ML_AVAILABLE = False

# v8.0: Smart ML Predictor v8 — regime-aware adaptive intelligence
try:
    from ai.smart_ml_v8 import SmartMLPredictorV8, compute_regime_features, ConfidenceRiskScaler
    SMART_ML_V8_AVAILABLE = True
except ImportError:
    SMART_ML_V8_AVAILABLE = False

# Legacy v7 fallback
try:
    from ai.smart_ml_predictor import SmartMLPredictor
    SMART_ML_AVAILABLE = True
except ImportError:
    SMART_ML_AVAILABLE = False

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
    
    STRATEGY_VERSION = "8.0.0"

    # v8.0 default, overridden at runtime from settings when available
    MIN_AGREEMENT_SCORE = 0.52

    # v8.0: Rebalanced — ML + regime form decision core
    WEIGHT_REGIME = 0.12
    WEIGHT_QUALITY = 0.08
    WEIGHT_MTF = 0.13
    WEIGHT_SIGNAL = 0.17
    WEIGHT_AI = 0.35  # v8.0: ML is primary, regime-aware
    WEIGHT_RISK = 0.15
    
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
        self.coin_learner = CoinPatternLearner()
        
        # Optional AI modules
        self.ml_predictor: Optional[object] = None
        self.smart_ml: Optional[object] = None       # v8.0: SmartML v8
        self.smart_ml_legacy: Optional[object] = None  # v7 fallback
        self.rl_agent: Optional[object] = None
        self.sentiment: Optional[object] = None

        self._exchange = None
        self._initialized = False
        self._ml_ready = False
        self._smart_ml_ready = False

        # Runtime-tunable thresholds (v8.1)
        self.min_agreement_score = float(getattr(settings, 'MASTER_MIN_AGREEMENT_SCORE', self.MIN_AGREEMENT_SCORE))
        self.min_rr_floor = float(getattr(settings, 'MASTER_MIN_RR', 1.8))
        self.ml_veto_confidence = float(getattr(settings, 'MASTER_ML_VETO_CONFIDENCE', 0.60))
        self.exhaustion_atr_mult = float(getattr(settings, 'MASTER_EXHAUSTION_ATR_MULT', 2.0))
        self.setup_gate.MIN_TRADE_SCORE = int(getattr(settings, 'MASTER_MIN_SETUP_SCORE', self.setup_gate.MIN_TRADE_SCORE))
        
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
        
        # v8.0: Live scan tracking for dashboard
        self._scan_results: Dict[str, dict] = {}  # symbol -> last scan result
        self._scan_lock = threading.RLock()
        self._last_scan_time: Optional[str] = None
    
    def get_name(self) -> str:
        return "Master Engine"
    
    def initialize(self, exchange=None):
        """Initialize all components."""
        self._exchange = exchange
        logger.info("=" * 60)
        logger.info("INITIALIZING MASTER TRADING ENGINE v8.0")
        logger.info("=" * 60)
        
        # Core strategy
        self.strategy = SmartMomentumStrategy(exchange)
        
        # v8.0: Smart ML v8 — regime-aware adaptive intelligence
        if SMART_ML_V8_AVAILABLE:
            try:
                self.smart_ml = SmartMLPredictorV8()
                if self.smart_ml.is_trained:
                    self._smart_ml_ready = True
                    logger.info(f"SmartML v8 loaded: {self.smart_ml.accuracy*100:.1f}% acc, regime={self.smart_ml._current_regime}")
                else:
                    logger.info("SmartML v8 not yet trained — will train on first data")
            except Exception as e:
                logger.warning(f"SmartML v8 init failed: {e}")
                import traceback; traceback.print_exc()
        
        # v7 legacy fallback
        if self.smart_ml is None and SMART_ML_AVAILABLE:
            try:
                self.smart_ml_legacy = SmartMLPredictor()
                if self.smart_ml_legacy.is_trained:
                    self._smart_ml_ready = True
                    logger.info(f"SmartML v7 fallback loaded: {self.smart_ml_legacy.accuracy*100:.1f}%")
            except Exception as e:
                logger.warning(f"SmartML v7 fallback failed: {e}")
        
        # Legacy ML predictor (fallback)
        if ML_AVAILABLE:
            try:
                self.ml_predictor = MLPredictor()
                self.ml_predictor.load()
                if self.ml_predictor.models:
                    self._ml_ready = True
                    logger.info("Legacy ML predictor loaded (fallback)")
                else:
                    logger.info("No legacy ML models yet")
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
        ml_status = 'v8-ON' if (self.smart_ml and self._smart_ml_ready) else ('v8-TRAINING' if self.smart_ml else ('v7-ON' if self.smart_ml_legacy else 'OFF'))
        logger.info(f"Master Trading Engine v8.0 READY")
        logger.info(f"Layers: Regime + Quality + MTF + Signal + SmartML({ml_status}) + Risk + SetupGate")
        logger.info(f"Min Agreement: {self.min_agreement_score} | Min Setup Score: {self.setup_gate.MIN_TRADE_SCORE}")
        logger.info(f"SmartML={ml_status} LegacyML={'ON' if self._ml_ready else 'OFF'} RL={'ON' if self.rl_agent else 'OFF'}")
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
        approved_bias: Optional[Dict] = None,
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
        
        # v8.0: Track what happens per-symbol for dashboard visibility
        scan_entry = {
            'symbol': symbol,
            'time': datetime.now().isoformat(),
            'layers_passed': 0,
            'result': 'rejected',  # updated to 'approved' if we make it through
            'veto_layer': None,
            'veto_reason': None,
            'regime': None,
            'quality_score': None,
            'mtf_alignment': None,
            'signal_type': None,
            'signal_strength': None,
            'ml_direction': None,
            'ml_confidence': None,
            'ml_risk_adj': None,
            'agreement_score': None,
            'setup_grade': None,
            'rr_ratio': None,
            'price': None,
            'notes': [],
        }
        
        def _veto(layer: int, layer_name: str, reason: str):
            """Record veto and store scan result."""
            scan_entry['layers_passed'] = layer
            scan_entry['veto_layer'] = layer_name
            scan_entry['veto_reason'] = reason
            scan_entry['notes'] = notes if notes else []
            with self._scan_lock:
                self._scan_results[symbol] = scan_entry
                self._last_scan_time = scan_entry['time']
                self._save_scan_status()
        
        # Ensure indicators
        if len(df_15m) < 50:
            _veto(0, 'data', 'insufficient_candles')
            return None
        
        if 'ema_fast' not in df_15m.columns:
            df_15m = TechnicalIndicators.add_all_indicators(df_15m)
        
        if df_1h is not None and len(df_1h) >= 50 and 'ema_fast' not in df_1h.columns:
            df_1h = TechnicalIndicators.add_all_indicators(df_1h)
        
        if df_4h is not None and len(df_4h) >= 50 and 'ema_fast' not in df_4h.columns:
            df_4h = TechnicalIndicators.add_all_indicators(df_4h)
        
        # Capture latest price early
        scan_entry['price'] = float(df_15m.iloc[-1]['close'])
        
        agreement_score = 0.0
        notes = []
        
        # =====================================================================
        # LAYER 1: REGIME CLASSIFICATION
        # =====================================================================
        regime_state = self.regime_classifier.classify(df_15m, symbol)
        scan_entry['regime'] = regime_state.regime.value
        scan_entry['layers_passed'] = 1
        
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
        
        scan_entry['quality_score'] = round(quality.quality_score, 1)
        if not quality.tradeable:
            self._stats['quality_vetoes'] += 1
            _veto(2, 'quality', f'not_tradeable (score={quality.quality_score:.0f})')
            return None
        
        scan_entry['layers_passed'] = 2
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
        scan_entry['mtf_alignment'] = mtf.alignment.value
        scan_entry['layers_passed'] = 3
        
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
            _veto(4, 'signal', 'no_signal_generated')
            return None  # No signal = no trade
        
        self._stats['signals_generated'] += 1
        signal_dir = signal.signal_type.name  # 'LONG' or 'SHORT'
        entry_price = signal.entry_price
        signal_strength = signal.strength
        layers_passed = 4  # Made it through L1-L4
        ml_confidence = 0.0  # Initialize early — updated in Layer 5
        ml_risk_adj = {}    # Initialize early — populated in Layer 5
        
        scan_entry['signal_type'] = signal_dir
        scan_entry['signal_strength'] = round(signal.strength, 3)
        scan_entry['layers_passed'] = 4

        # Pattern learner: adapt by symbol + UTC hour + side history
        bias = self.coin_learner.get_bias(symbol, signal_dir, datetime.utcnow().hour)
        if bias.get('agreement_boost'):
            agreement_score += float(bias['agreement_boost'])
        if bias.get('hour_multiplier', 1.0) != 1.0:
            signal_strength *= float(bias['hour_multiplier'])
        if bias.get('side_multiplier', 1.0) != 1.0:
            signal_strength *= float(bias['side_multiplier'])

        # Approved-history adaptive bias from bot loop (symbol/hour execution quality)
        if approved_bias:
            approved_agree = float(approved_bias.get('agreement_boost', 0.0) or 0.0)
            if approved_agree:
                agreement_score += approved_agree

            strength_mult = float(approved_bias.get('signal_strength_multiplier', 1.0) or 1.0)
            if strength_mult != 1.0:
                signal_strength *= strength_mult

            approved_notes = approved_bias.get('notes') or []
            if approved_notes:
                notes.extend([f"AH:{n}" for n in approved_notes[:2]])

        signal_strength = max(0.0, min(1.0, signal_strength))
        if bias.get('optimized_leverage'):
            signal.indicators = signal.indicators or {}
            signal.indicators['optimized_leverage'] = int(bias['optimized_leverage'])
        if bias.get('notes'):
            notes.extend(bias['notes'])
        
        # v8.0: Compute regime features once for all downstream use
        regime_feat = None
        if SMART_ML_V8_AVAILABLE:
            try:
                regime_feat = compute_regime_features(df_15m)
            except Exception:
                regime_feat = None
        
        # Helper to record shadow trades at veto points
        def _shadow(action: str, veto_reason: str, lp: int = layers_passed):
            if self.smart_ml and hasattr(self.smart_ml, 'record_shadow'):
                try:
                    self.smart_ml.record_shadow(
                        symbol=symbol, direction=signal_dir, action=action,
                        entry_price=entry_price,
                        ml_confidence=ml_confidence,
                        agreement_score=agreement_score,
                        veto_reason=veto_reason, layers_passed=lp,
                    )
                except Exception:
                    pass
        
        # v6.1: Momentum exhaustion filter
        if len(df_15m) >= 5:
            recent_move = abs(df_15m.iloc[-1]['close'] - df_15m.iloc[-4]['close'])
            current_atr = df_15m.iloc[-1].get('atr', df_15m.iloc[-1]['close'] * 0.01)
            if not (math.isnan(current_atr) or current_atr <= 0):
                if recent_move > current_atr * self.exhaustion_atr_mult:
                    move_dir = 1 if df_15m.iloc[-1]['close'] > df_15m.iloc[-4]['close'] else -1
                    if (signal_dir == 'LONG' and move_dir == 1) or (signal_dir == 'SHORT' and move_dir == -1):
                        self._stats.setdefault('exhaustion_vetoes', 0)
                        self._stats['exhaustion_vetoes'] += 1
                        _shadow('vetoed', 'momentum_exhaustion')
                        _veto(4, 'momentum', f'exhausted_move (>{self.exhaustion_atr_mult:.1f}x ATR in signal dir)')
                        return None
        
        # MTF checks
        if signal_dir == 'LONG' and mtf.alignment not in [
            TimeframeAlignment.STRONG_BULLISH, TimeframeAlignment.WEAK_BULLISH
        ]:
            self._stats['mtf_vetoes'] += 1
            logger.info(f"[MTF VETO] {symbol}: Long requires bullish MTF, got {mtf.alignment.value}")
            _shadow('vetoed', f'mtf_long_block:{mtf.alignment.value}')
            _veto(4, 'mtf', f'LONG needs bullish MTF, got {mtf.alignment.value}')
            return None
        
        mtf_approved, mtf_reason = self.mtf_engine.validate_signal_direction(
            signal_dir, mtf, regime_state
        )
        if not mtf_approved:
            self._stats['mtf_vetoes'] += 1
            logger.info(f"[MTF VETO] {symbol}: {mtf_reason}")
            _shadow('vetoed', f'mtf_dir:{mtf_reason}')
            _veto(4, 'mtf', mtf_reason)
            return None
        
        # Direction bias from quality filter
        if quality.direction_bias == 'skip':
            self._stats['quality_vetoes'] += 1
            _shadow('vetoed', 'quality_skip')
            _veto(4, 'quality_dir', 'direction_bias=skip')
            return None
        elif quality.direction_bias == 'long_only' and signal_dir == 'SHORT':
            self._stats['quality_vetoes'] += 1
            _shadow('vetoed', 'quality_long_only')
            _veto(4, 'quality_dir', f'quality says long_only but signal={signal_dir}')
            return None
        elif quality.direction_bias == 'short_only' and signal_dir == 'LONG':
            self._stats['quality_vetoes'] += 1
            _shadow('vetoed', 'quality_short_only')
            _veto(4, 'quality_dir', f'quality says short_only but signal={signal_dir}')
            return None
        
        # Regime direction check
        if signal_dir == 'LONG' and not regime_state.allow_trend_following and not regime_state.allow_mean_reversion:
            self._stats['regime_vetoes'] += 1
            _shadow('vetoed', 'regime_no_longs')
            _veto(4, 'regime', f'regime={regime_state.regime.value} blocks LONG')
            return None
        
        # Apply MTF confidence boost to signal
        signal_strength = signal.strength + mtf.confidence_boost
        signal_strength = max(0.0, min(1.0, signal_strength))
        
        agreement_score += signal_strength * self.WEIGHT_SIGNAL
        layers_passed = 5
        
        # =====================================================================
        # LAYER 5: SMART ML v8.0 — REGIME-AWARE DECISION MAKER
        # =====================================================================
        ai_score = 0.5
        ml_direction = None
        
        # v8.0: SmartML with regime context + confidence risk scaling
        if self._smart_ml_ready and self.smart_ml and self.smart_ml.is_reliable():
            try:
                ml_pred = self.smart_ml.predict(df_15m, regime_features=regime_feat)
                ml_direction = ml_pred.get('direction', 'NEUTRAL')
                ml_confidence = ml_pred.get('confidence', 0.0)
                should_trade_ml = ml_pred.get('should_trade', False)
                ml_risk_adj = ml_pred.get('risk_adjustments', {})
                
                if ml_direction == signal_dir and should_trade_ml:
                    # ML agrees + high confidence → strong boost
                    ai_score = 0.5 + 0.4 * ml_confidence
                    notes.append(f"ML8={ml_direction}({ml_confidence:.0%})")
                elif ml_direction == signal_dir:
                    # ML agrees but low confidence → mild boost
                    ai_score = 0.5 + 0.2 * ml_confidence
                    notes.append(f"ML8weak={ml_direction}({ml_confidence:.0%})")
                elif ml_direction != 'NEUTRAL' and ml_direction != signal_dir:
                    # ML DISAGREES → veto if confident
                    if ml_confidence >= self.ml_veto_confidence:
                        self._stats['ai_vetoes'] += 1
                        logger.info(f"[ML8 VETO] {symbol}: ML={ml_direction}@{ml_confidence:.0%} vs signal={signal_dir}")
                        _shadow('vetoed', f'ml_disagree:{ml_direction}@{ml_confidence:.0%}')
                        scan_entry['ml_direction'] = ml_direction
                        scan_entry['ml_confidence'] = round(ml_confidence, 3)
                        _veto(5, 'ml_v8', f'ML says {ml_direction}@{ml_confidence:.0%} vs signal {signal_dir}')
                        return None
                    else:
                        ai_score = 0.5 - 0.2 * ml_confidence
                        notes.append(f"ML8disagree({ml_direction},{ml_confidence:.0%})")
                else:
                    ai_score = 0.45
                    notes.append("ML8 neutral")
            except Exception as e:
                logger.debug(f"SmartML v8 prediction failed: {e}")
        
        # v7 fallback (only if v8 not available)
        elif self.smart_ml_legacy and hasattr(self.smart_ml_legacy, 'predict'):
            try:
                ml_pred = self.smart_ml_legacy.predict(df_15m)
                ml_direction = ml_pred.get('direction', 'NEUTRAL')
                ml_confidence = ml_pred.get('confidence', 0.0)
                if ml_direction == signal_dir and ml_pred.get('should_trade', False):
                    ai_score = 0.5 + 0.3 * ml_confidence
                    notes.append(f"ML7={ml_direction}({ml_confidence:.0%})")
                elif ml_direction != 'NEUTRAL' and ml_direction != signal_dir and ml_confidence >= 0.60:
                    self._stats['ai_vetoes'] += 1
                    _shadow('vetoed', f'ml7_disagree:{ml_direction}')
                    scan_entry['ml_direction'] = ml_direction
                    scan_entry['ml_confidence'] = round(ml_confidence, 3)
                    _veto(5, 'ml_v7', f'ML7 says {ml_direction} vs signal {signal_dir}')
                    return None
            except Exception as e:
                logger.debug(f"SmartML v7 prediction failed: {e}")
        
        # Legacy ML fallback
        elif self._ml_ready and self.ml_predictor:
            try:
                ml_pred = self.ml_predictor.predict(df_15m)
                if ml_pred:
                    ml_dir = ml_pred.get('direction', 'NEUTRAL')
                    ml_conf = ml_pred.get('confidence', 0.5)
                    if ml_dir == signal_dir:
                        ai_score += 0.2 * ml_conf
                    elif ml_dir != 'NEUTRAL' and ml_conf > 0.75:
                        self._stats['ai_vetoes'] += 1
                        _shadow('vetoed', f'legacy_ml_disagree')
                        _veto(5, 'ml_legacy', f'LegacyML says {ml_dir} vs signal {signal_dir}')
                        return None
            except Exception as e:
                logger.debug(f"Legacy ML prediction failed: {e}")
        
        # RL agent (supplementary)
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
                    ai_score -= 0.1  # RL disagrees — mild penalty
                elif should_trade:
                    ai_score += 0.1 * rl_conf  # RL agrees — mild boost
            except Exception as e:
                logger.debug(f"RL decision failed: {e}")
        
        ai_score = max(0.0, min(1.0, ai_score))
        agreement_score += ai_score * self.WEIGHT_AI
        
        # Update scan_entry with ML/Layer 5 results
        scan_entry['ml_direction'] = ml_direction
        scan_entry['ml_confidence'] = round(ml_confidence, 3) if ml_confidence else 0.0
        scan_entry['ml_risk_adj'] = ml_risk_adj if ml_risk_adj else None
        scan_entry['layers_passed'] = 5
        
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
        
        # v8.0: Apply ML confidence-based SL/TP scaling
        if ml_risk_adj:
            sl_mult = ml_risk_adj.get('sl_multiplier', 1.0)
            tp_mult = ml_risk_adj.get('tp_multiplier', 1.0)
            entry = signal.entry_price
            
            # Scale SL distance by confidence multiplier
            orig_sl_dist = abs(risk_params.stop_loss_price - entry)
            new_sl_dist = orig_sl_dist * sl_mult
            if signal_dir == 'LONG':
                risk_params.stop_loss_price = entry - new_sl_dist
            else:
                risk_params.stop_loss_price = entry + new_sl_dist
            risk_params.stop_loss_pct = (new_sl_dist / entry) * 100
            
            # Scale TP distance by confidence multiplier
            orig_tp_dist = abs(risk_params.take_profit_price - entry)
            new_tp_dist = orig_tp_dist * tp_mult
            if signal_dir == 'LONG':
                risk_params.take_profit_price = entry + new_tp_dist
            else:
                risk_params.take_profit_price = entry - new_tp_dist
            risk_params.take_profit_pct = (new_tp_dist / entry) * 100
            
            # Recalculate R:R
            if new_sl_dist > 0:
                risk_params.risk_reward_ratio = new_tp_dist / new_sl_dist
            
            notes.append(f"ConfScale(SL×{sl_mult:.2f},TP×{tp_mult:.2f})")
        
        # v8.0: Confidence-adaptive R:R minimum
        base_min_rr = self.min_rr_floor
        min_rr = ml_risk_adj.get('min_rr_override', base_min_rr) if ml_risk_adj else base_min_rr
        if risk_params.risk_reward_ratio < min_rr:
            self._stats['risk_vetoes'] += 1
            _shadow('vetoed', f'rr_low:{risk_params.risk_reward_ratio:.2f}<{min_rr:.2f}')
            logger.info(f"[RISK] {symbol}: R:R too low ({risk_params.risk_reward_ratio:.2f} < {min_rr:.2f})")
            scan_entry['rr_ratio'] = round(risk_params.risk_reward_ratio, 2)
            _veto(6, 'risk_rr', f'R:R {risk_params.risk_reward_ratio:.2f} < min {min_rr:.2f}')
            return None
        
        scan_entry['rr_ratio'] = round(risk_params.risk_reward_ratio, 2)
        scan_entry['layers_passed'] = 6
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
            _veto(7, 'integrated_risk', risk_reason)
            return None
        
        scan_entry['layers_passed'] = 7
        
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
            _shadow('rejected', f'setup_gate:{setup.grade.value}({setup.score:.0f})')
            scan_entry['setup_grade'] = setup.grade.value
            _veto(8, 'setup_gate', f'grade={setup.grade.value} score={setup.score:.0f}/100')
            return None
        
        # =====================================================================
        # FINAL AGREEMENT CHECK (v8.0: threshold 0.52 base)
        # =====================================================================
        min_threshold = self.min_agreement_score
        if regime_state.regime in [MarketRegime.HIGH_VOL_BREAKOUT, MarketRegime.LOW_VOL_COMPRESSION]:
            min_threshold += 0.05

        if approved_bias:
            min_threshold += float(approved_bias.get('min_threshold_delta', 0.0) or 0.0)
            min_threshold = max(0.45, min(0.75, min_threshold))
        
        if agreement_score < min_threshold:
            _shadow('rejected', f'agreement:{agreement_score:.3f}<{min_threshold:.3f}')
            logger.info(
                f"[AGREEMENT] {symbol}: Score {agreement_score:.3f} < {min_threshold:.3f} "
                f"(regime={regime_state.regime.value}, quality={quality.quality_score:.0f})"
            )
            scan_entry['agreement_score'] = round(agreement_score, 3)
            _veto(8, 'agreement', f'score {agreement_score:.3f} < {min_threshold:.3f}')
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
        
        # Position sizing — scaled by setup quality + ML confidence
        base_position_size = self.risk_engine.compute_position_size(
            entry_price=signal.entry_price,
            risk_params=risk_params,
            current_balance=current_balance,
            quality_score=quality.quality_score,
        )
        # v8.0: Combine setup gate multiplier with ML confidence size multiplier
        ml_size_mult = ml_risk_adj.get('size_multiplier', 1.0) if ml_risk_adj else 1.0
        combined_size_mult = setup.size_multiplier * ml_size_mult
        
        position_size = {
            k: (v * combined_size_mult if k in ('quantity', 'notional_value', 'margin_required', 'risk_amount') else v)
            for k, v in base_position_size.items()
        }
        
        # v8.0: Record shadow trade for taken signals
        _shadow('taken', f'{setup.grade.value}|agree={agreement_score:.3f}|conf={ml_confidence:.0%}')
        
        # v8.0: Record approval in scan tracking
        scan_entry['result'] = 'approved'
        scan_entry['layers_passed'] = 8
        scan_entry['agreement_score'] = round(agreement_score, 3)
        scan_entry['setup_grade'] = setup.grade.value
        scan_entry['notes'] = notes
        with self._scan_lock:
            self._scan_results[symbol] = scan_entry
            self._last_scan_time = scan_entry['time']
            self._save_scan_status()
        
        logger.info(
            f"[APPROVED {setup.grade.value}] {symbol} {signal_dir} | "
            f"Setup={setup.score:.0f}/100 Agreement={agreement_score:.3f} "
            f"MLconf={ml_confidence:.0%} | "
            f"SL={risk_params.stop_loss_pct:.2f}% TP={risk_params.take_profit_pct:.2f}% "
            f"R:R={risk_params.risk_reward_ratio:.1f} | "
            f"Regime={regime_state.regime.value} Quality={quality.quality_score:.0f} "
            f"MTF={mtf.alignment.value} | Size={combined_size_mult:.0%}"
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
            'ml_confidence': ml_confidence,
            'ml_risk_adj': ml_risk_adj,
        }
    
    def validate_signal(self, signal: TradingSignal, df_higher_tf: pd.DataFrame) -> bool:
        """
        Compatibility method for main.py.
        In v5.0, validation is done inside analyze(), so this always returns True.
        """
        return True
    
    def record_trade_outcome(self, symbol: str, won: bool, pnl: float, pnl_pct: float,
                              side: str, duration_min: float = 0.0, df: pd.DataFrame = None,
                              leverage: Optional[int] = None, hour_utc: Optional[int] = None):
        """
        Record trade outcome for learning.
        Updates quality filter, RL agent, SmartML v8, and risk engine.
        """
        # v8.0: Update SmartML v8 with outcome (regime-aware tracking)
        if self.smart_ml and hasattr(self.smart_ml, 'record_outcome'):
            try:
                self.smart_ml.record_outcome(side, pnl, side)
            except Exception as e:
                logger.debug(f"SmartML v8 outcome recording failed: {e}")
        elif self.smart_ml_legacy:
            try:
                self.smart_ml_legacy.record_outcome(side, pnl)
            except Exception as e:
                logger.debug(f"SmartML v7 outcome recording failed: {e}")
        
        # Update quality filter
        self.quality_filter.record_trade_result(symbol, pnl, side, duration_min)

        # Update coin/time/side/leverage learner
        try:
            self.coin_learner.record_trade(
                symbol=symbol,
                side=side,
                won=won,
                pnl=pnl,
                leverage=leverage,
                hour_utc=hour_utc,
            )
        except Exception as e:
            logger.debug(f"Pattern learner update failed: {e}")
        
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
        
        # v8.0: Add SmartML v8 stats
        if self.smart_ml and hasattr(self.smart_ml, 'shadow_journal'):
            try:
                sj = self.smart_ml.shadow_journal
                stats['shadow_trades'] = len(sj.entries) if sj else 0
                stats['missed_opp_rate'] = sj.get_missed_opportunity_rate() if sj else 0.0
                stats['regime_breakdown'] = sj.get_regime_breakdown() if sj else {}
            except Exception:
                pass
        if self.smart_ml and hasattr(self.smart_ml, 'drift_detector'):
            try:
                dd = self.smart_ml.drift_detector
                stats['drift_psi_threshold'] = dd.PSI_THRESHOLD if dd else 0.15
                precision, n = dd.get_rolling_precision() if dd else (1.0, 0)
                stats['ml_precision'] = precision
                stats['ml_precision_samples'] = n
            except Exception:
                pass
        
        return stats
    
    # ── Scan Status Persistence (for dashboard) ──────────────────────────
    
    ENGINE_STATUS_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "engine_status.json")
    
    def _save_scan_status(self):
        """Persist scan results + engine status to JSON for dashboard to read."""
        try:
            status = self.get_engine_status()
            os.makedirs(os.path.dirname(self.ENGINE_STATUS_FILE), exist_ok=True)
            with open(self.ENGINE_STATUS_FILE, 'w') as f:
                json.dump(status, f, default=str)
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"Failed to save engine status: {e}")
    
    def get_engine_status(self) -> dict:
        """
        v8.0: Comprehensive engine status for dashboard.
        Returns ML state, scan results per coin, veto reasons, shadow stats.
        """
        status = {}
        
        # ML Engine Status
        ml_info = {
            'version': self.STRATEGY_VERSION,
            'ml_type': 'none',
            'ml_ready': False,
            'accuracy': None,
            'regime': None,
            'training_samples': None,
            'is_reliable': False,
            'last_train': None,
            'drift_status': 'unknown',
            'precision': None,
            'precision_samples': 0,
        }
        
        if self.smart_ml and hasattr(self.smart_ml, 'VERSION'):
            ml_info['ml_type'] = f'SmartML v{self.smart_ml.VERSION}'
            ml_info['ml_ready'] = self._smart_ml_ready
            ml_info['accuracy'] = round(self.smart_ml.accuracy, 3) if hasattr(self.smart_ml, 'accuracy') and self.smart_ml.accuracy else None
            ml_info['regime'] = getattr(self.smart_ml, '_current_regime', None)
            ml_info['training_samples'] = getattr(self.smart_ml, 'training_samples', None)
            ml_info['is_reliable'] = self.smart_ml.is_reliable() if hasattr(self.smart_ml, 'is_reliable') else False
            ml_info['last_train'] = self.smart_ml.last_train_time.isoformat() if hasattr(self.smart_ml, 'last_train_time') and self.smart_ml.last_train_time else None
            
            # Drift detector status
            if hasattr(self.smart_ml, 'drift_detector') and self.smart_ml.drift_detector:
                dd = self.smart_ml.drift_detector
                prec, n = dd.get_rolling_precision()
                ml_info['precision'] = round(prec, 3)
                ml_info['precision_samples'] = n
                ml_info['drift_status'] = 'stable'
                disabled, d_reason = dd.should_disable()
                if disabled:
                    ml_info['drift_status'] = f'DISABLED: {d_reason}'
                elif prec < 0.60 and n >= 10:
                    ml_info['drift_status'] = f'degraded (prec={prec:.0%})'
            
            # Confidence risk scaler info
            if hasattr(self.smart_ml, 'risk_scaler'):
                ml_info['risk_scaler'] = 'ConfidenceRiskScaler active'
        elif self.smart_ml_legacy:
            ml_info['ml_type'] = 'SmartML v7 (legacy)'
            ml_info['ml_ready'] = self._smart_ml_ready
        
        status['ml'] = ml_info
        
        # Shadow Journal Stats
        shadow_stats = {'total': 0, 'taken': 0, 'vetoed': 0, 'rejected': 0, 'missed_rate': 0.0}
        if self.smart_ml and hasattr(self.smart_ml, 'shadow_journal') and self.smart_ml.shadow_journal:
            sj = self.smart_ml.shadow_journal
            shadow_stats['total'] = len(sj._entries)
            for e in sj._entries:
                action = e.get('action', '')
                if action == 'taken':
                    shadow_stats['taken'] += 1
                elif action == 'vetoed':
                    shadow_stats['vetoed'] += 1
                elif action == 'rejected':
                    shadow_stats['rejected'] += 1
            try:
                shadow_stats['missed_rate'] = round(sj.get_missed_opportunity_rate(), 3)
                shadow_stats['regime_breakdown'] = sj.get_regime_breakdown()
            except Exception:
                pass
        status['shadow'] = shadow_stats

        # Pattern learner summaries
        try:
            status['pattern_profiles'] = self.coin_learner.get_top_profitable(50)
        except Exception:
            status['pattern_profiles'] = []
        
        # Per-symbol scan results (the main attraction for dashboard)
        with self._scan_lock:
            status['coin_scans'] = dict(self._scan_results)
            status['last_scan_time'] = self._last_scan_time
        
        # Pipeline stats
        status['pipeline'] = dict(self._stats)
        
        # Layer weights for display
        status['weights'] = {
            'regime': self.WEIGHT_REGIME,
            'quality': self.WEIGHT_QUALITY,
            'mtf': self.WEIGHT_MTF,
            'signal': self.WEIGHT_SIGNAL,
            'ai': self.WEIGHT_AI,
            'risk': self.WEIGHT_RISK,
        }
        
        return status
    
    def get_regime_for_symbol(self, symbol: str) -> Optional[RegimeState]:
        """Get cached regime for a symbol."""
        return self.regime_classifier.get_cached_regime(symbol)

    # Background ML training
    def train_ml_if_needed(self, df: pd.DataFrame):
        """Train SmartML v8 (drift-based) and legacy ML models in background."""
        if len(df) < 200:
            return
        
        # v8.0: Drift-based retraining (PSI + precision decay)
        if self.smart_ml and hasattr(self.smart_ml, 'needs_retrain'):
            should_train = False
            retrain_reason = ""
            
            if not self._smart_ml_ready:
                should_train = True
                retrain_reason = "initial_training"
            else:
                try:
                    should_train, retrain_reason = self.smart_ml.needs_retrain(df)
                except Exception as e:
                    logger.debug(f"SmartML v8 retrain check failed: {e}")
                    should_train = False
            
            if should_train:
                def _train_v8():
                    try:
                        logger.info(f"[SmartML v8] Training started (reason: {retrain_reason})...")
                        # Compute regime features for training context
                        try:
                            regime_feat = compute_regime_features(df) if SMART_ML_V8_AVAILABLE else None
                        except Exception:
                            regime_feat = None
                        
                        metrics = self.smart_ml.train(df, regime_features=regime_feat)
                        if 'error' not in metrics:
                            self._smart_ml_ready = True
                            logger.info(f"[SmartML v8] Training complete: {metrics}")
                        else:
                            logger.warning(f"[SmartML v8] Training issue: {metrics}")
                    except Exception as e:
                        logger.warning(f"[SmartML v8] Training failed: {e}")
                
                t = threading.Thread(target=_train_v8, daemon=True, name="SmartML-v8-Train")
                t.start()
        
        # v7 fallback training
        elif self.smart_ml_legacy and (not self._smart_ml_ready or 
                                        (hasattr(self.smart_ml_legacy, 'needs_retrain') and self.smart_ml_legacy.needs_retrain())):
            def _train_v7():
                try:
                    logger.info("[SmartML v7] Background training started...")
                    metrics = self.smart_ml_legacy.train(df)
                    if 'error' not in metrics:
                        self._smart_ml_ready = True
                        logger.info(f"[SmartML v7] Training complete: {metrics}")
                    else:
                        logger.warning(f"[SmartML v7] Training issue: {metrics}")
                except Exception as e:
                    logger.warning(f"[SmartML v7] Training failed: {e}")
            
            t = threading.Thread(target=_train_v7, daemon=True, name="SmartML-v7-Train")
            t.start()
        
        # Legacy ML (fallback)
        if not self._ml_ready and self.ml_predictor is not None:
            def _train_legacy():
                try:
                    logger.info("[LegacyML] Background training started...")
                    self.ml_predictor.train(df)
                    self.ml_predictor.save()
                    self._ml_ready = True
                    logger.info("[LegacyML] Training complete")
                except Exception as e:
                    logger.warning(f"[LegacyML] Training failed: {e}")
            
            t = threading.Thread(target=_train_legacy, daemon=True, name="LegacyML-Train")
            t.start()
