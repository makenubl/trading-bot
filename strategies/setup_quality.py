"""
Setup Quality Gate — "Best Setup Only" Filter
===============================================
This module enforces an A+ trade setup requirement. Instead of taking
any signal that passes the 7-layer pipeline, we demand confluence of
multiple high-probability conditions before risking capital.

Philosophy:
    The best traders don't take every signal — they wait for the PERFECT
    setup where trend, momentum, volume, timeframes, and risk/reward ALL
    align. One great trade beats ten mediocre ones.

A+ Setup requires ALL of:
    1. Strong MTF alignment (not conflicting/neutral)
    2. Signal strength well above minimum (top quartile)
    3. Trend + momentum in same direction
    4. Volume confirmation (real participation)
    5. Clean R:R (>= 2.0)
    6. Regime supports the direction
    7. Agreement score in top tier

Grading:
    A+ (90-100) = Perfect confluence — full size
    A  (80-89)  = Strong setup — full size
    B+ (70-79)  = Good setup — 70% size
    B  (60-69)  = Acceptable — 50% size (only in strong trends)
    C  (below 60) = REJECT — don't trade

Created: 2026-02-12
"""
import math
from dataclasses import dataclass
from typing import Optional, Tuple
from enum import Enum

from utils.logger import get_logger

logger = get_logger(__name__)


class SetupGrade(Enum):
    """Trade setup quality grade"""
    A_PLUS = "A+"    # Perfect — full size, high conviction
    A = "A"          # Strong — full size
    B_PLUS = "B+"    # Good — reduced size
    B = "B"          # Acceptable — half size, only in trends
    C = "C"          # Reject — don't trade
    F = "F"          # Garbage — hard reject


@dataclass
class SetupAssessment:
    """Complete setup quality assessment"""
    grade: SetupGrade
    score: float              # 0-100 composite score
    take_trade: bool          # Final verdict
    size_multiplier: float    # Position size adjustment (0.0-1.0)
    reasons: list             # Why this grade was given
    deductions: list          # What lowered the score
    
    @property
    def is_a_grade(self) -> bool:
        return self.grade in [SetupGrade.A_PLUS, SetupGrade.A]


class SetupQualityGate:
    """
    Evaluates whether a trade setup is truly A+ quality.
    
    Scoring (0-100):
        - MTF Alignment:     0-20 pts
        - Signal Strength:   0-20 pts  
        - Trend Confluence:  0-15 pts
        - Volume Profile:    0-10 pts
        - Risk/Reward:       0-15 pts
        - Regime Support:    0-10 pts
        - AI Agreement:      0-10 pts
    
    Must score >= 65 to trade. Below = reject.
    """
    
    # Minimum score to take ANY trade (v6.1: raised from 65 → 70)
    # B-grade trades were net losers (-$33.40 in backtest). Only B+ and above.
    MIN_TRADE_SCORE = 70
    
    # Grade thresholds
    GRADE_A_PLUS = 90
    GRADE_A = 80
    GRADE_B_PLUS = 70
    GRADE_B = 65  # Now rejected — kept for grading only
    
    def __init__(self):
        self._stats = {
            'assessed': 0,
            'approved': 0,
            'rejected': 0,
            'grade_counts': {'A+': 0, 'A': 0, 'B+': 0, 'B': 0, 'C': 0, 'F': 0},
        }
    
    def assess(
        self,
        symbol: str,
        signal_dir: str,           # 'LONG' or 'SHORT'
        signal_strength: float,    # 0.0-1.0 from SmartMomentum
        agreement_score: float,    # 0.0-1.0 from master engine
        mtf_alignment: str,        # TimeframeAlignment value
        mtf_confidence_boost: float,
        regime_value: str,         # MarketRegime value  
        regime_confidence: float,
        regime_allows_direction: bool,
        quality_score: float,      # 0-100 from SymbolQualityFilter
        risk_reward_ratio: float,
        volume_ratio: float,       # Current volume vs average
        adx: float,               # Trend strength
        rsi: float,
        ema_aligned: bool,         # Are EMAs stacked in signal direction?
        macd_agrees: bool,         # Is MACD histogram supporting direction?
        ai_score: float,           # 0.0-1.0 AI ensemble score
        higher_tf_trend: int,      # -1, 0, 1 from 4h timeframe
        funding_rate: Optional[float] = None,
    ) -> SetupAssessment:
        """
        Score the complete trade setup and decide if it's worth taking.
        """
        self._stats['assessed'] += 1
        
        score = 0.0
        reasons = []
        deductions = []
        
        # =================================================================
        # 1. MTF ALIGNMENT (0-20 points)
        # =================================================================
        mtf_pts = self._score_mtf(signal_dir, mtf_alignment, mtf_confidence_boost)
        score += mtf_pts
        if mtf_pts >= 18:
            reasons.append(f"MTF={mtf_alignment} (+{mtf_pts:.0f})")
        elif mtf_pts <= 5:
            deductions.append(f"Weak MTF={mtf_alignment} (+{mtf_pts:.0f})")
        
        # =================================================================
        # 2. SIGNAL STRENGTH (0-20 points)
        # =================================================================
        sig_pts = self._score_signal(signal_strength)
        score += sig_pts
        if sig_pts >= 16:
            reasons.append(f"Strong signal={signal_strength:.2f} (+{sig_pts:.0f})")
        elif sig_pts <= 8:
            deductions.append(f"Weak signal={signal_strength:.2f} (+{sig_pts:.0f})")
        
        # =================================================================
        # 3. TREND CONFLUENCE (0-15 points)
        # =================================================================
        trend_pts = self._score_trend_confluence(
            signal_dir, adx, ema_aligned, macd_agrees, higher_tf_trend
        )
        score += trend_pts
        if trend_pts >= 12:
            reasons.append(f"Trend confluence (+{trend_pts:.0f})")
        elif trend_pts <= 5:
            deductions.append(f"Poor trend alignment (+{trend_pts:.0f})")
        
        # =================================================================
        # 4. VOLUME PROFILE (0-10 points)
        # =================================================================
        vol_pts = self._score_volume(volume_ratio)
        score += vol_pts
        if vol_pts >= 8:
            reasons.append(f"Volume confirmed={volume_ratio:.1f}x (+{vol_pts:.0f})")
        elif vol_pts <= 3:
            deductions.append(f"Low volume={volume_ratio:.1f}x (+{vol_pts:.0f})")
        
        # =================================================================
        # 5. RISK/REWARD (0-15 points)
        # =================================================================
        rr_pts = self._score_risk_reward(risk_reward_ratio)
        score += rr_pts
        if rr_pts >= 12:
            reasons.append(f"R:R={risk_reward_ratio:.1f} (+{rr_pts:.0f})")
        elif rr_pts <= 5:
            deductions.append(f"Low R:R={risk_reward_ratio:.1f} (+{rr_pts:.0f})")
        
        # =================================================================
        # 6. REGIME SUPPORT (0-10 points)
        # =================================================================
        regime_pts = self._score_regime(
            signal_dir, regime_value, regime_confidence, regime_allows_direction
        )
        score += regime_pts
        if regime_pts >= 8:
            reasons.append(f"Regime={regime_value} supports (+{regime_pts:.0f})")
        elif regime_pts <= 3:
            deductions.append(f"Regime={regime_value} unsupportive (+{regime_pts:.0f})")
        
        # =================================================================
        # 7. AI AGREEMENT (0-10 points)
        # =================================================================
        ai_pts = self._score_ai(ai_score)
        score += ai_pts
        if ai_pts >= 8:
            reasons.append(f"AI agrees={ai_score:.2f} (+{ai_pts:.0f})")
        
        # =================================================================
        # HARD VETOES — Instant reject regardless of score
        # =================================================================
        hard_reject, reject_reason = self._check_hard_vetoes(
            signal_dir, mtf_alignment, higher_tf_trend, adx, volume_ratio,
            risk_reward_ratio, quality_score, regime_allows_direction, rsi
        )
        
        if hard_reject:
            deductions.append(f"HARD REJECT: {reject_reason}")
            return self._build_result(symbol, 0.0, SetupGrade.F, False, 0.0, reasons, deductions)
        
        # =================================================================
        # GRADE AND DECIDE
        # =================================================================
        grade = self._compute_grade(score)
        take_trade, size_mult = self._decide(grade, regime_value, signal_dir)
        
        result = self._build_result(symbol, score, grade, take_trade, size_mult, reasons, deductions)
        
        if take_trade:
            self._stats['approved'] += 1
            self._stats['grade_counts'][grade.value] += 1
            logger.info(
                f"[SETUP {grade.value}] {symbol} {signal_dir} | "
                f"Score={score:.0f}/100 | Size={size_mult:.0%} | "
                f"{', '.join(reasons[:3])}"
            )
        else:
            self._stats['rejected'] += 1
            self._stats['grade_counts'][grade.value] += 1
            logger.info(
                f"[SETUP REJECT] {symbol} {signal_dir} | "
                f"Score={score:.0f}/100 Grade={grade.value} | "
                f"{', '.join(deductions[:3])}"
            )
        
        return result
    
    # =====================================================================
    # SCORING FUNCTIONS
    # =====================================================================
    
    def _score_mtf(self, signal_dir: str, alignment: str, conf_boost: float) -> float:
        """Score multi-timeframe alignment (0-20 pts)"""
        pts = 0.0
        
        # Perfect alignment with signal direction
        if signal_dir == 'LONG' and alignment == 'strong_bullish':
            pts = 20.0
        elif signal_dir == 'SHORT' and alignment == 'strong_bearish':
            pts = 20.0
        # Weak alignment in signal direction
        elif signal_dir == 'LONG' and alignment == 'weak_bullish':
            pts = 14.0
        elif signal_dir == 'SHORT' and alignment == 'weak_bearish':
            pts = 14.0
        # Neutral — no edge from MTF
        elif alignment == 'neutral':
            pts = 6.0
        # Counter-trend (signal opposes MTF)
        elif signal_dir == 'LONG' and alignment in ('weak_bearish', 'strong_bearish'):
            pts = 0.0  # Trading against the trend
        elif signal_dir == 'SHORT' and alignment in ('weak_bullish', 'strong_bullish'):
            pts = 0.0  # Trading against the trend
        # Conflicting timeframes
        elif alignment == 'conflicting':
            pts = 2.0  # Very low — mixed signals
        
        # Bonus for positive confidence boost
        if conf_boost > 0:
            pts += min(conf_boost * 10, 4.0)  # Up to 4 bonus points
        
        return min(pts, 20.0)
    
    def _score_signal(self, strength: float) -> float:
        """Score signal strength (0-20 pts)"""
        if strength >= 0.85:
            return 20.0
        elif strength >= 0.75:
            return 18.0
        elif strength >= 0.65:
            return 15.0
        elif strength >= 0.55:
            return 12.0
        elif strength >= 0.50:
            return 10.0
        elif strength >= 0.45:
            return 7.0
        else:
            return max(0, strength * 12)
    
    def _score_trend_confluence(
        self, signal_dir: str, adx: float, ema_aligned: bool,
        macd_agrees: bool, htf_trend: int
    ) -> float:
        """Score trend alignment (0-15 pts)"""
        pts = 0.0
        
        # ADX (trend strength): 0-5 pts
        if adx >= 35:
            pts += 5.0  # Strong trend
        elif adx >= 25:
            pts += 4.0  # Good trend
        elif adx >= 20:
            pts += 2.5  # Moderate
        elif adx >= 18:
            pts += 1.0  # Weak
        # ADX < 18 = no points (choppy)
        
        # EMA alignment: 0-4 pts
        if ema_aligned:
            pts += 4.0
        
        # MACD agreement: 0-3 pts
        if macd_agrees:
            pts += 3.0
        
        # HTF trend matches signal: 0-3 pts
        if signal_dir == 'LONG' and htf_trend == 1:
            pts += 3.0  # 4h agrees with long
        elif signal_dir == 'SHORT' and htf_trend == -1:
            pts += 3.0  # 4h agrees with short
        elif htf_trend == 0:
            pts += 1.0  # Neutral is okay
        # HTF opposes = 0 pts
        
        return min(pts, 15.0)
    
    def _score_volume(self, volume_ratio: float) -> float:
        """Score volume confirmation (0-10 pts)"""
        if math.isnan(volume_ratio) or volume_ratio <= 0:
            return 0.0
        
        if volume_ratio >= 2.5:
            return 10.0  # Very strong participation
        elif volume_ratio >= 2.0:
            return 9.0
        elif volume_ratio >= 1.5:
            return 7.0
        elif volume_ratio >= 1.2:
            return 5.0
        elif volume_ratio >= 1.0:
            return 3.0  # Average volume
        elif volume_ratio >= 0.7:
            return 1.0  # Below average
        else:
            return 0.0  # Dead volume — no conviction
    
    def _score_risk_reward(self, rr: float) -> float:
        """Score risk/reward ratio (0-15 pts)"""
        if rr >= 4.0:
            return 15.0
        elif rr >= 3.5:
            return 14.0
        elif rr >= 3.0:
            return 12.0
        elif rr >= 2.5:
            return 10.0
        elif rr >= 2.0:
            return 7.0
        elif rr >= 1.5:
            return 4.0  # Barely acceptable
        else:
            return 0.0  # Below minimum
    
    def _score_regime(
        self, signal_dir: str, regime: str, confidence: float,
        allows_direction: bool
    ) -> float:
        """Score regime support (0-10 pts)"""
        if not allows_direction:
            return 0.0
        
        pts = 0.0
        
        # Regime naturally supports the direction
        if signal_dir == 'LONG' and regime == 'trending_up':
            pts = 10.0
        elif signal_dir == 'SHORT' and regime == 'trending_down':
            pts = 10.0
        # Breakout regime — neutral on direction
        elif regime == 'high_vol_breakout':
            pts = 5.0
        # Ranging — mean reversion setups
        elif regime == 'ranging':
            pts = 6.0  
        # Trading against the trend regime
        elif signal_dir == 'LONG' and regime == 'trending_down':
            pts = 1.0  # Counter-trend long in downtrend
        elif signal_dir == 'SHORT' and regime == 'trending_up':
            pts = 1.0  # Counter-trend short in uptrend
        # Low vol compression
        elif regime == 'low_vol_compression':
            pts = 3.0
        else:
            pts = 4.0  # Unknown/default
        
        # Scale by confidence
        pts *= min(confidence, 1.0)
        
        return min(pts, 10.0)
    
    def _score_ai(self, ai_score: float) -> float:
        """Score AI ensemble agreement (0-10 pts)"""
        # ai_score: 0.0 = AI strongly disagrees, 0.5 = neutral, 1.0 = strongly agrees
        if ai_score >= 0.8:
            return 10.0
        elif ai_score >= 0.65:
            return 8.0
        elif ai_score >= 0.5:
            return 5.0  # Neutral
        elif ai_score >= 0.35:
            return 2.0  # Mild disagreement
        else:
            return 0.0  # AI disagrees
    
    # =====================================================================
    # HARD VETOES — Non-negotiable rejection criteria
    # =====================================================================
    
    def _check_hard_vetoes(
        self, signal_dir: str, mtf_alignment: str, htf_trend: int,
        adx: float, volume_ratio: float, rr: float, quality_score: float,
        regime_allows: bool, rsi: float
    ) -> Tuple[bool, str]:
        """
        Check for conditions that should NEVER result in a trade.
        Any single condition = instant reject.
        """
        # 1. Counter-trend on strong MTF alignment
        if signal_dir == 'LONG' and mtf_alignment == 'strong_bearish':
            return True, "Long against STRONG bearish MTF"
        if signal_dir == 'SHORT' and mtf_alignment == 'strong_bullish':
            return True, "Short against STRONG bullish MTF"
        
        # 2. No trend at all (choppy market)
        if adx < 15 and volume_ratio < 0.8:
            return True, f"Choppy market (ADX={adx:.0f}, Vol={volume_ratio:.1f}x)"
        
        # 3. R:R below hard minimum
        if rr < 1.8:
            return True, f"R:R too low ({rr:.1f} < 1.8)"
        
        # 4. Very low quality symbol
        if quality_score < 40:
            return True, f"Low quality symbol (score={quality_score:.0f} < 40)"
        
        # 5. Regime doesn't support direction
        if not regime_allows:
            return True, "Regime blocks direction"
        
        # 6. Extreme RSI — chasing overbought/oversold
        if signal_dir == 'LONG' and rsi > 70:
            return True, f"Long with RSI={rsi:.0f} (overbought)"
        if signal_dir == 'SHORT' and rsi < 30:
            return True, f"Short with RSI={rsi:.0f} (oversold)"
        
        # 7. Dead volume
        if volume_ratio < 0.5:
            return True, f"Dead volume ({volume_ratio:.1f}x average)"
        
        # 8. Counter-trend long when 4h is strongly bearish
        if signal_dir == 'LONG' and htf_trend == -1 and mtf_alignment in ('conflicting', 'weak_bearish'):
            return True, "Long against bearish 4h + weak/conflicting MTF"
        
        # 9. Counter-trend short when 4h is strongly bullish
        if signal_dir == 'SHORT' and htf_trend == 1 and mtf_alignment in ('conflicting', 'weak_bullish'):
            return True, "Short against bullish 4h + weak/conflicting MTF"
        
        return False, ""
    
    # =====================================================================
    # GRADING AND DECISION
    # =====================================================================
    
    def _compute_grade(self, score: float) -> SetupGrade:
        """Convert numeric score to letter grade"""
        if score >= self.GRADE_A_PLUS:
            return SetupGrade.A_PLUS
        elif score >= self.GRADE_A:
            return SetupGrade.A
        elif score >= self.GRADE_B_PLUS:
            return SetupGrade.B_PLUS
        elif score >= self.GRADE_B:
            return SetupGrade.B
        elif score >= 50:
            return SetupGrade.C
        else:
            return SetupGrade.F
    
    def _decide(
        self, grade: SetupGrade, regime: str, signal_dir: str
    ) -> Tuple[bool, float]:
        """
        Final trade decision based on grade.
        
        Returns:
            (take_trade, size_multiplier)
        """
        if grade == SetupGrade.A_PLUS:
            # v6.1: A+ trades are consistently net losers (chasing exhausted moves).
            # Score > 80 means extreme alignment = move already happened.
            # Backtest: A-grade 32-39% WR vs B+ 46-49% WR across iterations.
            return False, 0.0
        
        elif grade == SetupGrade.A:
            # v6.1: Same as A+ — reject. B+ is the sweet spot.
            return False, 0.0
        
        elif grade == SetupGrade.B_PLUS:
            return True, 0.70  # 70% size — the proven money-maker
        
        elif grade == SetupGrade.B:
            # v6.1: B-grade trades are net losers in backtest (-$33.40, 25% WR).
            # Even in trending regimes, they don't have enough confluence.
            # Reject ALL B-grade setups.
            return False, 0.0
        
        else:
            # C and F — never trade
            return False, 0.0
    
    def _build_result(
        self, symbol: str, score: float, grade: SetupGrade,
        take_trade: bool, size_mult: float, reasons: list, deductions: list
    ) -> SetupAssessment:
        return SetupAssessment(
            grade=grade,
            score=score,
            take_trade=take_trade,
            size_multiplier=size_mult,
            reasons=reasons,
            deductions=deductions,
        )
    
    def get_stats(self) -> dict:
        """Get setup quality gate statistics."""
        total = self._stats['assessed'] or 1
        return {
            'assessed': self._stats['assessed'],
            'approved': self._stats['approved'],
            'rejected': self._stats['rejected'],
            'approval_rate': f"{self._stats['approved'] / total * 100:.1f}%",
            'grade_distribution': dict(self._stats['grade_counts']),
        }
