"""
Smart ML Predictor v8.0 — Regime-Aware Adaptive Intelligence
=============================================================

ARCHITECTURE CHANGES from v7.0 (v2.0):
────────────────────────────────────────
Phase 1: DATA QUALITY — Shadow trade journal records taken, rejected, vetoed,
         and paper-simulated outcomes. Labels include would-have-won/lost.
Phase 2: REGIME-AWARE — Regime embedding (ADX bucket × ATR percentile × state)
         feeds into model. Per-regime sub-models when sample count permits.
Phase 3: SMART RETRAIN — PSI drift detector + precision decay trigger replace
         fixed 6h interval. Auto-disable on precision < 55% or regime mismatch.
Phase 4: CONFIDENCE-WEIGHTED RISK — ML confidence scales position size, SL/TP
         distance, and filter thresholds dynamically.
Phase 5: WALK-FORWARD VALIDATION — Expanding-window WF with Monte Carlo
         reshuffling for robust out-of-sample metrics.

HARD RULES
──────────
• No hard-coded blacklists
• No fixed stops — all SL/TP derived from ATR × confidence
• No time-only retrain — data drift triggers retrain
• No ML without regime context — regime is mandatory input
"""
import os
import json
import time
import math
import threading
import numpy as np
import pandas as pd
from collections import deque
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Tuple, List, Any
import joblib
import warnings
warnings.filterwarnings('ignore')

from utils.logger import get_logger

logger = get_logger(__name__)

MODEL_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ai_models_v8")
SHADOW_LOG = os.path.join(MODEL_DIR, "shadow_trades.json")


# ═════════════════════════════════════════════════════════════════════════════
#  PHASE 1 — DATA QUALITY: Shadow Trade Journal
# ═════════════════════════════════════════════════════════════════════════════

class ShadowTradeJournal:
    """
    Records ALL signals — taken, rejected, vetoed, near-entries — and tracks
    their hypothetical outcomes via paper simulation.

    Labels:
        action: 'taken' | 'rejected' | 'vetoed' | 'near_entry'
        outcome: 'won' | 'lost' | 'pending' | 'unknown'
        would_have_won: bool (for rejected/vetoed trades)
    """

    MAX_ENTRIES = 5000  # Rolling window

    def __init__(self):
        self._entries: deque = deque(maxlen=self.MAX_ENTRIES)
        self._pending: Dict[str, dict] = {}  # key = entry_id
        self._lock = threading.Lock()
        self._load()

    # ── Recording ──────────────────────────────────────────────────────────

    def record(
        self,
        symbol: str,
        direction: str,  # 'LONG' | 'SHORT'
        action: str,  # 'taken' | 'rejected' | 'vetoed' | 'near_entry'
        entry_price: float,
        ml_confidence: float,
        regime_label: str,
        agreement_score: float,
        features_snapshot: Optional[Dict] = None,
        veto_reason: str = "",
        layers_passed: int = 0,
    ):
        """Record a signal event (trade or non-trade)."""
        entry_id = f"{symbol}_{int(time.time()*1000)}"
        record = {
            'id': entry_id,
            'ts': datetime.now(timezone.utc).isoformat(),
            'symbol': symbol,
            'direction': direction,
            'action': action,
            'entry_price': entry_price,
            'ml_confidence': ml_confidence,
            'regime_label': regime_label,
            'agreement_score': agreement_score,
            'veto_reason': veto_reason,
            'layers_passed': layers_passed,
            'features': features_snapshot or {},
            # Outcome tracking
            'outcome': 'pending' if action in ('rejected', 'vetoed', 'near_entry') else 'unknown',
            'would_have_won': None,
            'paper_pnl_pct': None,
            'resolved_at': None,
        }

        with self._lock:
            self._entries.append(record)
            if action in ('rejected', 'vetoed', 'near_entry'):
                self._pending[entry_id] = record

    def resolve_pending(self, current_prices: Dict[str, float], horizon_bars: int = 8):
        """
        Resolve pending shadow trades: check if they would have won/lost.
        Called periodically from the trading loop.
        """
        now = datetime.now(timezone.utc)
        resolved_ids = []

        with self._lock:
            for eid, rec in list(self._pending.items()):
                rec_time = datetime.fromisoformat(rec['ts'])
                age_min = (now - rec_time).total_seconds() / 60

                # Wait at least horizon_bars × 15min before resolving
                if age_min < horizon_bars * 15:
                    continue

                symbol = rec['symbol']
                if symbol not in current_prices:
                    # If too old (>4h), mark as unknown
                    if age_min > 240:
                        rec['outcome'] = 'unknown'
                        rec['resolved_at'] = now.isoformat()
                        resolved_ids.append(eid)
                    continue

                current = current_prices[symbol]
                entry = rec['entry_price']
                direction = rec['direction']

                if direction == 'LONG':
                    pnl_pct = (current - entry) / entry * 100
                else:
                    pnl_pct = (entry - current) / entry * 100

                rec['paper_pnl_pct'] = round(pnl_pct, 4)
                rec['would_have_won'] = pnl_pct > 0.15  # Minimum 0.15% move
                rec['outcome'] = 'won' if rec['would_have_won'] else 'lost'
                rec['resolved_at'] = now.isoformat()
                resolved_ids.append(eid)

            for eid in resolved_ids:
                self._pending.pop(eid, None)

    # ── Data Access ────────────────────────────────────────────────────────

    def get_training_data(self) -> pd.DataFrame:
        """Return shadow journal as DataFrame for ML training enrichment."""
        with self._lock:
            if not self._entries:
                return pd.DataFrame()
            return pd.DataFrame(list(self._entries))

    def get_missed_opportunity_rate(self, lookback: int = 200) -> Dict[str, float]:
        """
        Calculate rate of rejected/vetoed trades that would have won.
        High rate = filters too aggressive.
        """
        with self._lock:
            recent = list(self._entries)[-lookback:]

        rejected = [e for e in recent if e['action'] in ('rejected', 'vetoed') and e['would_have_won'] is not None]
        if not rejected:
            return {'rate': 0.0, 'total': 0, 'would_have_won': 0}

        won_count = sum(1 for e in rejected if e['would_have_won'])
        return {
            'rate': won_count / len(rejected),
            'total': len(rejected),
            'would_have_won': won_count,
        }

    def get_regime_breakdown(self) -> Dict[str, Dict]:
        """Performance stats per regime label."""
        with self._lock:
            entries = list(self._entries)

        regime_stats: Dict[str, Dict] = {}
        for e in entries:
            rl = e.get('regime_label', 'unknown')
            if rl not in regime_stats:
                regime_stats[rl] = {'total': 0, 'taken': 0, 'won': 0, 'shadow_won': 0}
            regime_stats[rl]['total'] += 1
            if e['action'] == 'taken':
                regime_stats[rl]['taken'] += 1
            if e.get('would_have_won'):
                regime_stats[rl]['shadow_won'] += 1
        return regime_stats

    def _save(self):
        try:
            os.makedirs(MODEL_DIR, exist_ok=True)
            data = list(self._entries)[-2000:]  # Keep last 2000
            with open(SHADOW_LOG, 'w') as f:
                json.dump(data, f)
        except Exception as e:
            logger.debug(f"Shadow journal save failed: {e}")

    def _load(self):
        try:
            if os.path.exists(SHADOW_LOG):
                with open(SHADOW_LOG, 'r') as f:
                    data = json.load(f)
                self._entries = deque(data, maxlen=self.MAX_ENTRIES)
                pending_count = 0
                for e in self._entries:
                    if e.get('outcome') == 'pending':
                        self._pending[e['id']] = e
                        pending_count += 1
                logger.info(f"Shadow journal loaded: {len(self._entries)} entries, {pending_count} pending")
        except Exception as e:
            logger.debug(f"Shadow journal load failed: {e}")


# ═════════════════════════════════════════════════════════════════════════════
#  PHASE 2 — REGIME-AWARE: Regime Embedding + Bucketing
# ═════════════════════════════════════════════════════════════════════════════

def compute_regime_features(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Compute regime context for ML input.
    Returns a dict of regime features to be appended to the feature vector.
    """
    c = df['close']
    h = df['high']
    l = df['low']

    # ADX bucket (trend strength)
    adx = df.iloc[-1].get('adx', 20)
    if math.isnan(adx):
        adx = 20
    adx_bucket = 0 if adx < 15 else (1 if adx < 25 else (2 if adx < 40 else 3))
    # 0=no_trend, 1=weak_trend, 2=strong_trend, 3=extreme_trend

    # ATR percentile bucket (volatility)
    atr_pct = df.iloc[-1].get('atr_pct', 1.0)
    if math.isnan(atr_pct):
        atr_pct = 1.0
    atr_history = df['high'].rolling(14).max() - df['low'].rolling(14).min()
    atr_norm = atr_history / c
    atr_percentile = (atr_norm.rank(pct=True).iloc[-1] * 100) if len(atr_norm.dropna()) > 20 else 50
    atr_bucket = 0 if atr_percentile < 25 else (1 if atr_percentile < 50 else (2 if atr_percentile < 75 else 3))
    # 0=low_vol, 1=normal_vol, 2=high_vol, 3=extreme_vol

    # Market state detection
    bb_width = df.iloc[-1].get('bb_width', 0.02)
    if isinstance(bb_width, float) and math.isnan(bb_width):
        bb_width = 0.02

    bb_width_pctile = 50.0
    if 'bb_width' in df.columns:
        bw_series = df['bb_width'].dropna()
        if len(bw_series) > 20:
            bb_width_pctile = float(bw_series.rank(pct=True).iloc[-1] * 100)

    # State classification
    if bb_width_pctile < 20 and adx < 20:
        market_state = 'squeeze'
        state_id = 0
    elif bb_width_pctile > 80 and adx > 30:
        market_state = 'expansion'
        state_id = 1
    elif adx >= 25:
        market_state = 'trend'
        state_id = 2
    else:
        market_state = 'range'
        state_id = 3

    # Regime composite label for journaling
    regime_label = f"{market_state}_adx{adx_bucket}_vol{atr_bucket}"

    # Numeric features for model input
    return {
        'adx_bucket': adx_bucket,
        'atr_bucket': atr_bucket,
        'state_id': state_id,
        'market_state': market_state,
        'regime_label': regime_label,
        'adx_raw': float(adx),
        'atr_pct_raw': float(atr_pct),
        'atr_percentile': float(atr_percentile),
        'bb_width_pctile': float(bb_width_pctile),
        # One-hot for state (no ordinal assumption)
        'is_squeeze': 1.0 if state_id == 0 else 0.0,
        'is_expansion': 1.0 if state_id == 1 else 0.0,
        'is_trend': 1.0 if state_id == 2 else 0.0,
        'is_range': 1.0 if state_id == 3 else 0.0,
    }


# ═════════════════════════════════════════════════════════════════════════════
#  PHASE 2 — FEATURE ENGINEERING V3 (regime-augmented)
# ═════════════════════════════════════════════════════════════════════════════

FEATURE_COLS_V3 = [
    # ── Price action ──
    'ret_1', 'ret_3', 'ret_5', 'ret_10', 'ret_20',
    'high_low_range', 'close_position', 'body_ratio',
    'upper_wick_ratio', 'lower_wick_ratio',
    # ── Candle patterns ──
    'doji', 'hammer', 'engulfing',
    # ── Trend ──
    'ema_fast_dist', 'ema_med_dist', 'ema_slow_dist',
    'ema_slope_fast', 'ema_slope_med',
    'ema_alignment', 'price_vs_vwap',
    # ── Momentum ──
    'rsi', 'rsi_slope_3', 'rsi_divergence',
    'stoch_k', 'stoch_cross',
    'macd_hist', 'macd_hist_slope', 'macd_cross_dist',
    # ── Volatility ──
    'atr_pct', 'atr_pct_change', 'atr_percentile',
    'bb_width', 'bb_position', 'bb_squeeze',
    'realized_vol_5', 'realized_vol_20', 'vol_regime',
    # ── Volume ──
    'volume_ratio', 'volume_trend', 'obv_slope',
    'volume_price_confirm',
    # ── Structure ──
    'higher_high', 'lower_low',
    'swing_distance_high', 'swing_distance_low',
    # ── Multi-TF proxies ──
    'momentum_1h', 'momentum_4h',
    'trend_consistency_20',
    # ── Mean reversion ──
    'distance_from_mean_20', 'distance_from_mean_50',
    'rsi_extreme',
    # ── Microstructure ──
    'consecutive_direction', 'volatility_ratio', 'up_down_volume_ratio',
    # ── v8.0: Regime embedding (Phase 2) ──
    'adx_bucket', 'atr_bucket',
    'is_squeeze', 'is_expansion', 'is_trend', 'is_range',
    'adx_raw', 'atr_pct_raw', 'atr_percentile_feat', 'bb_width_pctile',
    # ── v8.0: Interaction features ──
    'rsi_x_regime',       # RSI weighted by trend state
    'vol_x_momentum',     # Volume × momentum interaction
    'trend_strength_score',  # Combined trend measure
]


def compute_features_v3(df: pd.DataFrame, regime_features: Optional[Dict] = None) -> pd.DataFrame:
    """
    Compute ML features with regime embedding (v8.0).
    Builds on v2 features + adds regime context + interaction terms.
    """
    # Import v2 feature computation
    from ai.smart_ml_predictor import compute_features_v2
    f = compute_features_v2(df)

    # Append regime features
    if regime_features:
        for col in ['adx_bucket', 'atr_bucket', 'is_squeeze', 'is_expansion',
                     'is_trend', 'is_range', 'adx_raw', 'atr_pct_raw', 'bb_width_pctile']:
            f[col] = regime_features.get(col, 0.0)
        f['atr_percentile_feat'] = regime_features.get('atr_percentile', 50.0)
    else:
        # Compute inline if no regime dict provided
        for col in ['adx_bucket', 'atr_bucket', 'is_squeeze', 'is_expansion',
                     'is_trend', 'is_range', 'adx_raw', 'atr_pct_raw',
                     'atr_percentile_feat', 'bb_width_pctile']:
            f[col] = 0.0

    # Interaction features
    rsi = f.get('rsi', pd.Series(50.0, index=f.index))
    f['rsi_x_regime'] = rsi * f.get('adx_bucket', 0) / 3.0  # Normalize
    f['vol_x_momentum'] = f.get('volume_ratio', 1.0) * f.get('momentum_1h', 0.0)

    # Combined trend strength
    adx = f.get('adx_raw', 20.0) if 'adx_raw' in f.columns else 20.0
    ema_align = f.get('ema_alignment', 0.0)
    f['trend_strength_score'] = (adx / 50.0) * abs(ema_align)

    # Select only v3 feature columns
    available = [col for col in FEATURE_COLS_V3 if col in f.columns]
    result = f[available].copy()
    result = result.replace([np.inf, -np.inf], np.nan).fillna(0)
    return result


def create_labels_v3(
    df: pd.DataFrame,
    horizon: int = 8,
    threshold_pct: float = 0.3,
) -> pd.Series:
    """
    Enhanced labeling that considers max favorable excursion (MFE)
    and max adverse excursion (MAE) for more nuanced labels.
    """
    close = df['close']
    high = df['high']
    low = df['low']
    labels = pd.Series(0, index=df.index, dtype=int)

    for i in range(len(df) - horizon):
        entry = close.iloc[i]
        future_highs = high.iloc[i+1:i+1+horizon]
        future_lows = low.iloc[i+1:i+1+horizon]

        mfe_long = (future_highs.max() - entry) / entry * 100
        mae_long = (entry - future_lows.min()) / entry * 100
        mfe_short = (entry - future_lows.min()) / entry * 100
        mae_short = (future_highs.max() - entry) / entry * 100

        # Long: good MFE, favorable ratio
        long_score = mfe_long - mae_long * 0.5
        short_score = mfe_short - mae_short * 0.5

        if long_score >= threshold_pct and long_score > short_score * 1.2:
            labels.iloc[i] = 1
        elif short_score >= threshold_pct and short_score > long_score * 1.2:
            labels.iloc[i] = -1

    return labels


# ═════════════════════════════════════════════════════════════════════════════
#  PHASE 3 — SMART RETRAINING: PSI Drift + Precision Decay
# ═════════════════════════════════════════════════════════════════════════════

class DriftDetector:
    """
    Detects feature distribution drift (PSI) and precision decay.
    Triggers retraining only when statistically warranted.
    """

    PSI_THRESHOLD = 0.15        # PSI > 0.15 = significant drift
    PRECISION_FLOOR = 0.55      # Auto-disable below this
    DECAY_WINDOW = 30           # Rolling window for precision
    MIN_SAMPLES_FOR_PSI = 50

    def __init__(self):
        self.reference_distribution: Optional[np.ndarray] = None
        self.reference_means: Optional[np.ndarray] = None
        self.reference_stds: Optional[np.ndarray] = None
        self.prediction_log: deque = deque(maxlen=200)
        self.regime_at_train: Optional[str] = None

    def set_reference(self, X_train: pd.DataFrame, regime_label: str):
        """Store training data distribution as reference."""
        self.reference_means = X_train.mean().values
        self.reference_stds = X_train.std().values + 1e-8
        self.regime_at_train = regime_label
        # Store histogram bins for PSI
        self._ref_histograms = {}
        for i, col in enumerate(X_train.columns):
            vals = X_train[col].dropna().values
            if len(vals) > 10:
                hist, bin_edges = np.histogram(vals, bins=10, density=True)
                self._ref_histograms[col] = (hist + 1e-8, bin_edges)

    def compute_psi(self, X_current: pd.DataFrame) -> float:
        """
        Population Stability Index across all features.
        PSI > 0.1 = some drift, > 0.2 = significant shift.
        """
        if not self._ref_histograms or len(X_current) < self.MIN_SAMPLES_FOR_PSI:
            return 0.0

        psi_values = []
        for col in X_current.columns:
            if col not in self._ref_histograms:
                continue
            ref_hist, bin_edges = self._ref_histograms[col]
            vals = X_current[col].dropna().values
            if len(vals) < 10:
                continue
            curr_hist, _ = np.histogram(vals, bins=bin_edges, density=True)
            curr_hist = curr_hist + 1e-8
            # PSI formula
            psi = np.sum((curr_hist - ref_hist) * np.log(curr_hist / ref_hist))
            psi_values.append(abs(psi))

        return float(np.mean(psi_values)) if psi_values else 0.0

    def record_prediction(self, predicted_dir: str, actual_won: Optional[bool] = None):
        """Record a prediction for precision tracking."""
        self.prediction_log.append({
            'ts': time.time(),
            'direction': predicted_dir,
            'won': actual_won,
        })

    def update_outcome(self, actual_won: bool):
        """Update the most recent unresolved prediction."""
        for entry in reversed(self.prediction_log):
            if entry['won'] is None:
                entry['won'] = actual_won
                break

    def get_rolling_precision(self) -> Tuple[float, int]:
        """Get rolling precision over last DECAY_WINDOW resolved predictions."""
        resolved = [p for p in self.prediction_log if p['won'] is not None]
        recent = resolved[-self.DECAY_WINDOW:]
        if len(recent) < 5:
            return 1.0, len(recent)  # Not enough data → assume OK
        precision = sum(1 for p in recent if p['won']) / len(recent)
        return precision, len(recent)

    def should_retrain(self, X_current: pd.DataFrame, current_regime: str) -> Tuple[bool, str]:
        """
        Determine if model should retrain. Returns (should_retrain, reason).
        Replaces fixed time-based retraining.
        """
        reasons = []

        # 1. PSI drift check
        psi = self.compute_psi(X_current)
        if psi > self.PSI_THRESHOLD:
            reasons.append(f"PSI drift={psi:.3f}>{self.PSI_THRESHOLD}")

        # 2. Precision decay
        precision, n_samples = self.get_rolling_precision()
        if n_samples >= 10 and precision < 0.60:
            reasons.append(f"precision_decay={precision:.1%}")

        # 3. Regime mismatch
        if self.regime_at_train and current_regime != self.regime_at_train:
            reasons.append(f"regime_shift={self.regime_at_train}->{current_regime}")

        if reasons:
            return True, "; ".join(reasons)
        return False, "stable"

    def should_disable(self) -> Tuple[bool, str]:
        """Check if model should be disabled entirely."""
        precision, n_samples = self.get_rolling_precision()
        if n_samples >= 15 and precision < self.PRECISION_FLOOR:
            return True, f"precision={precision:.1%}<{self.PRECISION_FLOOR:.0%} over {n_samples} trades"
        return False, ""


# ═════════════════════════════════════════════════════════════════════════════
#  PHASE 4 — CONFIDENCE-WEIGHTED RISK
# ═════════════════════════════════════════════════════════════════════════════

class ConfidenceRiskScaler:
    """
    Scales position size and SL/TP based on ML confidence.

    High confidence → larger size, tighter SL, wider TP
    Low confidence  → smaller size, wider SL, tighter TP (or reject)
    """

    # Confidence buckets for position sizing
    SIZE_MAP = {
        # (min_conf, max_conf): size_multiplier
        (0.50, 0.58): 0.4,   # Low confidence → 40% size
        (0.58, 0.65): 0.6,   # Moderate → 60%
        (0.65, 0.72): 0.8,   # Good → 80%
        (0.72, 0.80): 1.0,   # High → full size
        (0.80, 1.00): 1.15,  # Very high → slight oversize
    }

    # SL multiplier: higher confidence = tighter SL (less room needed)
    SL_MAP = {
        (0.50, 0.58): 1.3,   # Low conf → 30% wider SL
        (0.58, 0.65): 1.15,
        (0.65, 0.72): 1.0,   # Base
        (0.72, 0.80): 0.9,
        (0.80, 1.00): 0.85,  # High conf → tighter SL
    }

    # TP multiplier: higher confidence = let TP stretch
    TP_MAP = {
        (0.50, 0.58): 0.80,  # Low conf → tighter TP (take profit early)
        (0.58, 0.65): 0.90,
        (0.65, 0.72): 1.0,
        (0.72, 0.80): 1.15,
        (0.80, 1.00): 1.30,  # High conf → wider TP
    }

    @classmethod
    def get_size_multiplier(cls, confidence: float) -> float:
        for (lo, hi), mult in cls.SIZE_MAP.items():
            if lo <= confidence < hi:
                return mult
        return 0.5  # Default conservative

    @classmethod
    def get_sl_multiplier(cls, confidence: float) -> float:
        for (lo, hi), mult in cls.SL_MAP.items():
            if lo <= confidence < hi:
                return mult
        return 1.2

    @classmethod
    def get_tp_multiplier(cls, confidence: float) -> float:
        for (lo, hi), mult in cls.TP_MAP.items():
            if lo <= confidence < hi:
                return mult
        return 0.85

    @classmethod
    def compute_risk_adjustments(cls, confidence: float) -> Dict[str, float]:
        """Compute all risk adjustments based on ML confidence."""
        return {
            'size_multiplier': cls.get_size_multiplier(confidence),
            'sl_multiplier': cls.get_sl_multiplier(confidence),
            'tp_multiplier': cls.get_tp_multiplier(confidence),
            'confidence': confidence,
            'min_rr_override': 1.5 if confidence >= 0.72 else 1.8,  # Relax R:R for high conf
        }


# ═════════════════════════════════════════════════════════════════════════════
#  PHASE 5 — WALK-FORWARD VALIDATION + MONTE CARLO
# ═════════════════════════════════════════════════════════════════════════════

class WalkForwardValidator:
    """
    Expanding-window walk-forward validation with Monte Carlo reshuffling.
    """

    def __init__(self, n_splits: int = 3, test_ratio: float = 0.2):
        self.n_splits = n_splits
        self.test_ratio = test_ratio
        self.fold_metrics: List[Dict] = []

    def validate(
        self,
        X: pd.DataFrame,
        y: pd.Series,
        train_fn,  # fn(X_train, y_train) -> model
        predict_fn,  # fn(model, X_test) -> predictions
        regime_labels: Optional[pd.Series] = None,
    ) -> Dict:
        """
        Run expanding-window WF validation.
        Returns per-fold and aggregate metrics.
        """
        n = len(X)
        min_train = max(int(n * 0.4), 50)
        test_size = max(int(n * self.test_ratio), 20)
        self.fold_metrics = []

        for fold in range(self.n_splits):
            train_end = min_train + fold * test_size
            test_end = train_end + test_size

            if test_end > n:
                break

            X_train = X.iloc[:train_end]
            X_test = X.iloc[train_end:test_end]
            y_train = y.iloc[:train_end]
            y_test = y.iloc[train_end:test_end]

            model = train_fn(X_train, y_train)
            preds = predict_fn(model, X_test)

            accuracy = (preds == y_test).mean()
            precision_pos = y_test[preds == 1].mean() if (preds == 1).sum() > 0 else 0
            precision_neg = (y_test[preds == -1] == -1).mean() if (preds == -1).sum() > 0 else 0

            fold_result = {
                'fold': fold,
                'train_size': len(X_train),
                'test_size': len(X_test),
                'accuracy': float(accuracy),
                'precision_long': float(precision_pos),
                'precision_short': float(precision_neg),
            }

            # Regime-specific breakdown
            if regime_labels is not None:
                regime_test = regime_labels.iloc[train_end:test_end]
                for regime_val in regime_test.unique():
                    mask = regime_test == regime_val
                    if mask.sum() >= 3:
                        fold_result[f'acc_{regime_val}'] = float((preds[mask] == y_test[mask]).mean())

            self.fold_metrics.append(fold_result)

        # Aggregate
        if not self.fold_metrics:
            return {'error': 'no_folds'}

        return {
            'n_folds': len(self.fold_metrics),
            'mean_accuracy': float(np.mean([f['accuracy'] for f in self.fold_metrics])),
            'mean_precision_long': float(np.mean([f['precision_long'] for f in self.fold_metrics])),
            'mean_precision_short': float(np.mean([f['precision_short'] for f in self.fold_metrics])),
            'folds': self.fold_metrics,
        }

    def monte_carlo_test(
        self,
        pnl_series: List[float],
        n_simulations: int = 500,
    ) -> Dict:
        """
        Monte Carlo trade reshuffling.
        Determines if strategy edge is significant vs random ordering.
        """
        if len(pnl_series) < 10:
            return {'significant': False, 'reason': 'too_few_trades'}

        actual_cum = np.cumsum(pnl_series)
        actual_final = actual_cum[-1]
        actual_max_dd = self._max_drawdown(actual_cum)

        sim_finals = []
        sim_max_dds = []
        for _ in range(n_simulations):
            shuffled = np.random.permutation(pnl_series)
            cum = np.cumsum(shuffled)
            sim_finals.append(cum[-1])
            sim_max_dds.append(self._max_drawdown(cum))

        # p-value: fraction of simulations beating actual
        p_value = np.mean([1 for s in sim_finals if s >= actual_final])
        dd_percentile = np.percentile(sim_max_dds, 95)

        return {
            'actual_pnl': float(actual_final),
            'actual_max_dd': float(actual_max_dd),
            'sim_mean_pnl': float(np.mean(sim_finals)),
            'sim_p_value': float(p_value),
            'sim_dd_95pct': float(dd_percentile),
            'significant': p_value < 0.10,  # 90% confidence
            'n_simulations': n_simulations,
        }

    @staticmethod
    def _max_drawdown(equity_curve: np.ndarray) -> float:
        peak = np.maximum.accumulate(equity_curve)
        dd = (peak - equity_curve)
        return float(np.max(dd)) if len(dd) > 0 else 0.0


# ═════════════════════════════════════════════════════════════════════════════
#  MAIN MODEL: SmartMLPredictor v8.0
# ═════════════════════════════════════════════════════════════════════════════

class SmartMLPredictorV8:
    """
    Regime-Aware Adaptive ML Predictor v8.0

    Integrates all phases:
    - Shadow trade journal (data quality)
    - Regime-embedded features (context-aware)
    - PSI drift-triggered retraining (smart retrain)
    - Confidence-scaled risk (dynamic sizing)
    - Walk-forward validated (robust metrics)
    """

    VERSION = "8.0.0"

    def __init__(self):
        # Models
        self.long_model = None
        self.short_model = None
        self.scaler = None
        self.feature_cols: List[str] = []
        self.is_trained = False

        # Metrics
        self.accuracy = 0.0
        self.long_accuracy = 0.0
        self.short_accuracy = 0.0
        self.long_precision = 0.0
        self.short_precision = 0.0
        self.training_samples = 0
        self.last_train_time: Optional[datetime] = None

        # v8.0 components
        self.shadow_journal = ShadowTradeJournal()
        self.drift_detector = DriftDetector()
        self.wf_validator = WalkForwardValidator(n_splits=3)
        self.wf_metrics: Dict = {}

        # Live tracking
        self.prediction_count = 0
        self.correct_count = 0
        self.live_predictions: deque = deque(maxlen=100)
        self.live_accuracy = 0.0

        # Regime sub-model tracking
        self._regime_performance: Dict[str, Dict] = {}  # regime_label -> {wins, losses, precision}
        self._current_regime: str = "unknown"
        self._disabled = False
        self._disable_reason = ""

        # Thread safety
        self._train_lock = threading.Lock()
        self._predict_lock = threading.Lock()

        os.makedirs(MODEL_DIR, exist_ok=True)
        self._load()

    # ─── Training ──────────────────────────────────────────────────────────

    def train(self, df: pd.DataFrame, regime_features: Optional[Dict] = None) -> Dict:
        """
        Train with regime-aware features and walk-forward validation.
        """
        with self._train_lock:
            return self._train_impl(df, regime_features)

    def _train_impl(self, df: pd.DataFrame, regime_features: Optional[Dict] = None) -> Dict:
        try:
            if len(df) < 200:
                return {"error": "insufficient_data", "samples": len(df)}

            # Compute regime if not provided
            if regime_features is None:
                regime_features = compute_regime_features(df)

            self._current_regime = regime_features.get('regime_label', 'unknown')

            # Compute v3 features (regime-augmented)
            features = compute_features_v3(df, regime_features)
            labels = create_labels_v3(df, horizon=8, threshold_pct=0.3)

            # Align
            common_idx = features.dropna(how='any').index.intersection(labels.dropna().index)
            common_idx = common_idx[:-8]

            X = features.loc[common_idx]
            y = labels.loc[common_idx]

            mask = y != 0
            X_dir = X[mask]
            y_dir = y[mask]

            if len(X_dir) < 50:
                return {"error": "insufficient_directional_samples", "samples": len(X_dir)}

            self.feature_cols = list(X.columns)

            # Walk-forward split
            split_idx = int(len(X_dir) * 0.7)
            X_train = X_dir.iloc[:split_idx]
            X_val = X_dir.iloc[split_idx:]
            y_train = y_dir.iloc[:split_idx]
            y_val = y_dir.iloc[split_idx:]

            # Scale
            from sklearn.preprocessing import RobustScaler
            self.scaler = RobustScaler()
            X_train_s = pd.DataFrame(
                self.scaler.fit_transform(X_train),
                columns=X_train.columns, index=X_train.index
            )
            X_val_s = pd.DataFrame(
                self.scaler.transform(X_val),
                columns=X_val.columns, index=X_val.index
            )

            # Set drift reference distribution
            self.drift_detector.set_reference(X_train_s, self._current_regime)

            metrics = {}

            # Binary labels
            y_train_long = (y_train == 1).astype(int)
            y_val_long = (y_val == 1).astype(int)
            y_train_short = (y_train == -1).astype(int)
            y_val_short = (y_val == -1).astype(int)

            # ── Train XGBoost models ──
            try:
                from xgboost import XGBClassifier
                from sklearn.calibration import CalibratedClassifierCV
                try:
                    from sklearn.frozen import FrozenEstimator
                    USE_FROZEN = True
                except ImportError:
                    USE_FROZEN = False

                # LONG model
                xgb_long = XGBClassifier(
                    n_estimators=350,
                    max_depth=4,
                    learning_rate=0.025,
                    subsample=0.70,
                    colsample_bytree=0.70,
                    reg_alpha=0.8,
                    reg_lambda=2.5,
                    min_child_weight=12,
                    gamma=0.15,
                    scale_pos_weight=len(y_train_long[y_train_long == 0])/max(1, len(y_train_long[y_train_long == 1])),
                    eval_metric='logloss',
                    random_state=42,
                    n_jobs=-1,
                    verbosity=0,
                )
                xgb_long.fit(X_train_s, y_train_long)

                if USE_FROZEN:
                    self.long_model = CalibratedClassifierCV(FrozenEstimator(xgb_long), method='isotonic')
                else:
                    self.long_model = CalibratedClassifierCV(xgb_long, cv=3, method='isotonic')
                self.long_model.fit(X_val_s, y_val_long)

                long_proba = self.long_model.predict_proba(X_val_s)[:, 1]
                long_pred = (long_proba > 0.5).astype(int)
                long_acc = float((long_pred == y_val_long).mean())
                long_pred_mask = long_pred == 1
                long_prec = float(y_val_long[long_pred_mask].mean()) if long_pred_mask.sum() > 0 else 0

                self.long_accuracy = long_acc
                self.long_precision = long_prec
                metrics['long_accuracy'] = round(long_acc * 100, 1)
                metrics['long_precision'] = round(long_prec * 100, 1)

                # SHORT model
                xgb_short = XGBClassifier(
                    n_estimators=350,
                    max_depth=4,
                    learning_rate=0.025,
                    subsample=0.70,
                    colsample_bytree=0.70,
                    reg_alpha=0.8,
                    reg_lambda=2.5,
                    min_child_weight=12,
                    gamma=0.15,
                    scale_pos_weight=len(y_train_short[y_train_short == 0])/max(1, len(y_train_short[y_train_short == 1])),
                    eval_metric='logloss',
                    random_state=42,
                    n_jobs=-1,
                    verbosity=0,
                )
                xgb_short.fit(X_train_s, y_train_short)

                if USE_FROZEN:
                    self.short_model = CalibratedClassifierCV(FrozenEstimator(xgb_short), method='isotonic')
                else:
                    self.short_model = CalibratedClassifierCV(xgb_short, cv=3, method='isotonic')
                self.short_model.fit(X_val_s, y_val_short)

                short_proba = self.short_model.predict_proba(X_val_s)[:, 1]
                short_pred = (short_proba > 0.5).astype(int)
                short_acc = float((short_pred == y_val_short).mean())
                short_pred_mask = short_pred == 1
                short_prec = float(y_val_short[short_pred_mask].mean()) if short_pred_mask.sum() > 0 else 0

                self.short_accuracy = short_acc
                self.short_precision = short_prec
                metrics['short_accuracy'] = round(short_acc * 100, 1)
                metrics['short_precision'] = round(short_prec * 100, 1)

            except Exception as e:
                logger.error(f"XGBoost training failed: {e}")
                return {"error": str(e)}

            # ── Walk-Forward Validation (Phase 5) ──
            try:
                # Create regime labels for WF
                regime_series = pd.Series('unknown', index=X_dir.index)
                for idx in X_dir.index:
                    adx_b = int(X_dir.loc[idx].get('adx_bucket', 0))
                    is_trend = int(X_dir.loc[idx].get('is_trend', 0))
                    regime_series.loc[idx] = f"adx{adx_b}_{'trend' if is_trend else 'other'}"

                def _wf_train(Xtr, ytr):
                    m = XGBClassifier(n_estimators=200, max_depth=4, learning_rate=0.03,
                                      verbosity=0, random_state=42)
                    m.fit(Xtr, (ytr == 1).astype(int))
                    return m

                def _wf_predict(m, Xte):
                    proba = m.predict_proba(Xte)[:, 1]
                    preds = pd.Series(0, index=Xte.index)
                    preds[proba > 0.55] = 1
                    preds[proba < 0.45] = -1
                    return preds

                X_dir_scaled = pd.DataFrame(
                    self.scaler.transform(X_dir), columns=X_dir.columns, index=X_dir.index
                )
                self.wf_metrics = self.wf_validator.validate(
                    X_dir_scaled, y_dir, _wf_train, _wf_predict, regime_series
                )
                metrics['walk_forward'] = self.wf_metrics
            except Exception as e:
                logger.debug(f"Walk-forward validation skipped: {e}")

            # Feature importance
            top_features = sorted(
                zip(self.feature_cols, xgb_long.feature_importances_),
                key=lambda x: x[1], reverse=True
            )[:15]
            metrics['top_features'] = [
                {"name": n, "importance": round(float(v), 4)} for n, v in top_features
            ]

            # Finalize
            self.is_trained = True
            self.training_samples = len(X_dir)
            self.last_train_time = datetime.now(timezone.utc)
            self.accuracy = (long_acc + short_acc) / 2
            self._disabled = False
            self._disable_reason = ""

            metrics.update({
                'version': self.VERSION,
                'total_samples': len(X),
                'directional_samples': len(X_dir),
                'long_samples': int((y_dir == 1).sum()),
                'short_samples': int((y_dir == -1).sum()),
                'regime': self._current_regime,
            })

            self._save()
            self.shadow_journal._save()

            logger.info(
                f"SmartML v8 trained: {len(X_dir)} samples | "
                f"Long={long_acc*100:.1f}%acc/{long_prec*100:.1f}%prec | "
                f"Short={short_acc*100:.1f}%acc/{short_prec*100:.1f}%prec | "
                f"Regime={self._current_regime}"
            )
            return metrics

        except Exception as e:
            logger.error(f"SmartML v8 training failed: {e}")
            import traceback
            traceback.print_exc()
            return {"error": str(e)}

    # ─── Prediction ────────────────────────────────────────────────────────

    def predict(self, df: pd.DataFrame, regime_features: Optional[Dict] = None) -> Dict:
        """
        Predict with regime context and confidence-weighted risk output.
        """
        if self._disabled:
            return self._neutral(f"Model disabled: {self._disable_reason}")

        if not self.is_trained or self.long_model is None:
            return self._neutral("Model not trained")

        with self._predict_lock:
            return self._predict_impl(df, regime_features)

    def _predict_impl(self, df: pd.DataFrame, regime_features: Optional[Dict] = None) -> Dict:
        try:
            if regime_features is None:
                regime_features = compute_regime_features(df)

            self._current_regime = regime_features.get('regime_label', 'unknown')
            features = compute_features_v3(df, regime_features)

            if len(features) == 0:
                return self._neutral("No features")

            latest = features.iloc[[-1]]

            # Ensure columns match
            for col in self.feature_cols:
                if col not in latest.columns:
                    latest[col] = 0.0
            latest = latest[self.feature_cols]

            latest_scaled = pd.DataFrame(
                self.scaler.transform(latest),
                columns=latest.columns, index=latest.index
            )

            # Calibrated probabilities
            long_prob = float(self.long_model.predict_proba(latest_scaled)[0, 1])
            short_prob = float(self.short_model.predict_proba(latest_scaled)[0, 1])

            # Decision logic
            if long_prob > 0.55 and short_prob > 0.55:
                return self._neutral("Conflicting signals")

            direction = 'NEUTRAL'
            confidence = 0.0
            should_trade = False

            if long_prob >= 0.55 and long_prob > short_prob * 1.3:
                direction = 'LONG'
                confidence = long_prob
                should_trade = confidence >= 0.58
            elif short_prob >= 0.55 and short_prob > long_prob * 1.3:
                direction = 'SHORT'
                confidence = short_prob
                should_trade = confidence >= 0.58
            else:
                return self._neutral(f"Low confidence (L:{long_prob:.2f} S:{short_prob:.2f})")

            # Phase 4: Confidence-weighted risk adjustments
            risk_adj = ConfidenceRiskScaler.compute_risk_adjustments(confidence)

            # Regime-specific confidence adjustment
            regime_perf = self._regime_performance.get(self._current_regime)
            if regime_perf and regime_perf.get('total', 0) >= 5:
                regime_wr = regime_perf.get('wins', 0) / regime_perf['total']
                if regime_wr < 0.40:
                    # Bad regime for this model — reduce confidence
                    confidence *= 0.85
                    risk_adj = ConfidenceRiskScaler.compute_risk_adjustments(confidence)
                    should_trade = confidence >= 0.60  # Stricter in bad regimes

            self.prediction_count += 1
            self.drift_detector.record_prediction(direction)

            return {
                'direction': direction,
                'confidence': round(confidence, 3),
                'long_prob': round(long_prob, 4),
                'short_prob': round(short_prob, 4),
                'should_trade': should_trade,
                'reason': f"{direction}({confidence:.0%}) regime={self._current_regime}",
                'regime_label': self._current_regime,
                'regime_features': regime_features,
                # Phase 4: Risk scaling
                'risk_adjustments': risk_adj,
            }

        except Exception as e:
            logger.error(f"SmartML v8 prediction error: {e}")
            return self._neutral(f"Error: {e}")

    def _neutral(self, reason: str) -> Dict:
        return {
            'direction': 'NEUTRAL', 'confidence': 0.0,
            'long_prob': 0.0, 'short_prob': 0.0,
            'should_trade': False, 'reason': reason,
            'regime_label': self._current_regime,
            'regime_features': {},
            'risk_adjustments': ConfidenceRiskScaler.compute_risk_adjustments(0.0),
        }

    # ─── Outcome Recording ─────────────────────────────────────────────────

    def record_outcome(self, predicted_dir: str, actual_pnl: float, side: str = ""):
        """Track live prediction accuracy + regime performance."""
        won = (predicted_dir == 'LONG' and actual_pnl > 0) or \
              (predicted_dir == 'SHORT' and actual_pnl < 0)

        if won:
            self.correct_count += 1

        self.live_predictions.append({
            'time': datetime.now(timezone.utc).isoformat(),
            'predicted': predicted_dir,
            'pnl': actual_pnl,
            'correct': won,
            'regime': self._current_regime,
        })

        # Update live accuracy
        if len(self.live_predictions) >= 5:
            self.live_accuracy = sum(1 for p in self.live_predictions if p['correct']) / len(self.live_predictions)

        # Update drift detector
        self.drift_detector.update_outcome(won)

        # Update regime performance
        rl = self._current_regime
        if rl not in self._regime_performance:
            self._regime_performance[rl] = {'wins': 0, 'losses': 0, 'total': 0, 'pnl': 0.0}
        self._regime_performance[rl]['total'] += 1
        self._regime_performance[rl]['pnl'] += actual_pnl
        if won:
            self._regime_performance[rl]['wins'] += 1
        else:
            self._regime_performance[rl]['losses'] += 1

        # Check auto-disable
        should_disable, reason = self.drift_detector.should_disable()
        if should_disable:
            self._disabled = True
            self._disable_reason = reason
            logger.warning(f"[SmartML v8] AUTO-DISABLED: {reason}")

    # ─── Shadow Trade Recording ────────────────────────────────────────────

    def record_shadow(
        self,
        symbol: str,
        direction: str,
        action: str,
        entry_price: float,
        ml_confidence: float,
        agreement_score: float,
        features_snapshot: Optional[Dict] = None,
        veto_reason: str = "",
        layers_passed: int = 0,
    ):
        """Record a signal to the shadow journal."""
        self.shadow_journal.record(
            symbol=symbol,
            direction=direction,
            action=action,
            entry_price=entry_price,
            ml_confidence=ml_confidence,
            regime_label=self._current_regime,
            agreement_score=agreement_score,
            features_snapshot=features_snapshot,
            veto_reason=veto_reason,
            layers_passed=layers_passed,
        )

    # ─── Smart Retrain Check ──────────────────────────────────────────────

    def needs_retrain(self, df: Optional[pd.DataFrame] = None) -> bool:
        """
        Phase 3: Smart retrain based on drift/decay, NOT fixed time.
        Falls back to 8h interval if no drift data available.
        """
        if not self.is_trained:
            return True
        if self.last_train_time is None:
            return True

        # Try drift-based check first
        if df is not None and len(df) >= 50:
            try:
                regime_feat = compute_regime_features(df)
                features = compute_features_v3(df, regime_feat)
                latest_100 = features.tail(100)
                if self.scaler is not None and len(latest_100) >= 50:
                    latest_scaled = pd.DataFrame(
                        self.scaler.transform(latest_100[self.feature_cols] if all(c in latest_100.columns for c in self.feature_cols) else latest_100),
                        columns=self.feature_cols if all(c in latest_100.columns for c in self.feature_cols) else latest_100.columns,
                    )
                    should, reason = self.drift_detector.should_retrain(
                        latest_scaled, regime_feat.get('regime_label', 'unknown')
                    )
                    if should:
                        logger.info(f"[SmartML v8] Retrain triggered: {reason}")
                        return True
            except Exception as e:
                logger.debug(f"Drift check failed: {e}")

        # Fallback: time-based (8h max staleness)
        hours_since = (datetime.now(timezone.utc) - self.last_train_time).total_seconds() / 3600
        return hours_since >= 8.0

    def is_reliable(self) -> bool:
        """Check if model is reliable enough for live trading."""
        if self._disabled:
            return False
        if not self.is_trained:
            return False
        if len(self.live_predictions) >= 15 and self.live_accuracy < 0.45:
            return False
        return True

    # ─── Persistence ───────────────────────────────────────────────────────

    def _save(self):
        try:
            os.makedirs(MODEL_DIR, exist_ok=True)
            if self.long_model:
                joblib.dump(self.long_model, os.path.join(MODEL_DIR, "v8_long_model.pkl"))
            if self.short_model:
                joblib.dump(self.short_model, os.path.join(MODEL_DIR, "v8_short_model.pkl"))
            if self.scaler:
                joblib.dump(self.scaler, os.path.join(MODEL_DIR, "v8_scaler.pkl"))

            meta = {
                "version": self.VERSION,
                "feature_cols": self.feature_cols,
                "accuracy": self.accuracy,
                "long_accuracy": self.long_accuracy,
                "short_accuracy": self.short_accuracy,
                "long_precision": self.long_precision,
                "short_precision": self.short_precision,
                "training_samples": self.training_samples,
                "last_train_time": self.last_train_time.isoformat() if self.last_train_time else None,
                "prediction_count": self.prediction_count,
                "correct_count": self.correct_count,
                "live_accuracy": self.live_accuracy,
                "current_regime": self._current_regime,
                "regime_performance": self._regime_performance,
                "disabled": self._disabled,
                "disable_reason": self._disable_reason,
                "wf_metrics": self.wf_metrics,
            }
            with open(os.path.join(MODEL_DIR, "v8_meta.json"), "w") as f:
                json.dump(meta, f, indent=2, default=str)

            logger.info(f"SmartML v8 saved to {MODEL_DIR}")
        except Exception as e:
            logger.error(f"SmartML v8 save error: {e}")

    def _load(self):
        try:
            meta_path = os.path.join(MODEL_DIR, "v8_meta.json")
            if not os.path.exists(meta_path):
                return

            with open(meta_path, "r") as f:
                meta = json.load(f)

            self.feature_cols = meta.get("feature_cols", [])
            self.accuracy = meta.get("accuracy", 0)
            self.long_accuracy = meta.get("long_accuracy", 0)
            self.short_accuracy = meta.get("short_accuracy", 0)
            self.long_precision = meta.get("long_precision", 0)
            self.short_precision = meta.get("short_precision", 0)
            self.training_samples = meta.get("training_samples", 0)
            self.prediction_count = meta.get("prediction_count", 0)
            self.correct_count = meta.get("correct_count", 0)
            self.live_accuracy = meta.get("live_accuracy", 0)
            self._current_regime = meta.get("current_regime", "unknown")
            self._regime_performance = meta.get("regime_performance", {})
            self._disabled = meta.get("disabled", False)
            self._disable_reason = meta.get("disable_reason", "")
            self.wf_metrics = meta.get("wf_metrics", {})

            lt = meta.get("last_train_time")
            if lt:
                self.last_train_time = datetime.fromisoformat(lt)

            long_path = os.path.join(MODEL_DIR, "v8_long_model.pkl")
            short_path = os.path.join(MODEL_DIR, "v8_short_model.pkl")
            scaler_path = os.path.join(MODEL_DIR, "v8_scaler.pkl")

            if all(os.path.exists(p) for p in [long_path, short_path, scaler_path]):
                self.long_model = joblib.load(long_path)
                self.short_model = joblib.load(short_path)
                self.scaler = joblib.load(scaler_path)
                self.is_trained = True
                logger.info(
                    f"SmartML v8 loaded: {self.accuracy*100:.1f}% acc, "
                    f"{self.training_samples} samples, regime={self._current_regime}"
                )
        except Exception as e:
            logger.warning(f"SmartML v8 load error: {e}")

    # ─── Stats ─────────────────────────────────────────────────────────────

    def get_stats(self) -> Dict:
        precision, n_prec = self.drift_detector.get_rolling_precision()
        missed = self.shadow_journal.get_missed_opportunity_rate()
        return {
            "version": self.VERSION,
            "is_trained": self.is_trained,
            "is_reliable": self.is_reliable(),
            "disabled": self._disabled,
            "disable_reason": self._disable_reason,
            "accuracy": round(self.accuracy * 100, 1),
            "long_accuracy": round(self.long_accuracy * 100, 1),
            "short_accuracy": round(self.short_accuracy * 100, 1),
            "long_precision": round(self.long_precision * 100, 1),
            "short_precision": round(self.short_precision * 100, 1),
            "training_samples": self.training_samples,
            "prediction_count": self.prediction_count,
            "live_accuracy": round(self.live_accuracy * 100, 1) if self.live_predictions else "N/A",
            "rolling_precision": round(precision * 100, 1),
            "rolling_precision_n": n_prec,
            "current_regime": self._current_regime,
            "regime_performance": self._regime_performance,
            "missed_opportunity_rate": missed,
            "last_train_time": self.last_train_time.isoformat() if self.last_train_time else None,
            "walk_forward": self.wf_metrics,
            "shadow_journal_size": len(self.shadow_journal._entries),
        }
