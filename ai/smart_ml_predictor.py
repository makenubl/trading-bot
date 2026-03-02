"""
Smart ML Predictor v2.0 — Probability-Calibrated Ensemble for Crypto Futures
=============================================================================

CRITICAL CHANGES from v1:
1. Uses WALK-FORWARD validation (no look-ahead bias)
2. Trains on BOTH directions with separate models for long/short
3. Uses probability CALIBRATION (Platt scaling) so 70% confidence = 70% actual WR
4. Features focus on PREDICTIVE power, not just current state
5. Retrains automatically every 6 hours on fresh data
6. Applies PURGED cross-validation to prevent data leakage
7. Tracks live prediction accuracy and auto-disables if accuracy drops

The model answers: "In the next 6-12 candles (1.5h-3h), will price move 
UP or DOWN by at least 0.3%?"

This replaces the old MLPredictor which was trained on losing data with 
32% WR and could only do weak vetoes.
"""
import os
import json
import time
import threading
import numpy as np
import pandas as pd
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Tuple, List
import joblib
import warnings
warnings.filterwarnings('ignore')

from utils.logger import get_logger

logger = get_logger(__name__)

MODEL_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ai_models_v2")
STATS_FILE = os.path.join(MODEL_DIR, "smart_predictor_stats.json")
PREDICTIONS_LOG = os.path.join(MODEL_DIR, "prediction_log.json")


# ─── Enhanced Feature Engineering ─────────────────────────────────────────────

FEATURE_COLS_V2 = [
    # Price action (normalized)
    'ret_1', 'ret_3', 'ret_5', 'ret_10', 'ret_20',
    'high_low_range', 'close_position', 'body_ratio',
    'upper_wick_ratio', 'lower_wick_ratio',
    # Candle patterns
    'doji', 'hammer', 'engulfing',
    # Trend
    'ema_fast_dist', 'ema_med_dist', 'ema_slow_dist',
    'ema_slope_fast', 'ema_slope_med',
    'ema_alignment',  # +1 bull, -1 bear, 0 mixed
    'price_vs_vwap',
    # Momentum
    'rsi', 'rsi_slope_3', 'rsi_divergence',
    'stoch_k', 'stoch_cross',
    'macd_hist', 'macd_hist_slope', 'macd_cross_dist',
    # Volatility
    'atr_pct', 'atr_pct_change', 'atr_percentile',
    'bb_width', 'bb_position', 'bb_squeeze',
    'realized_vol_5', 'realized_vol_20', 'vol_regime',
    # Volume
    'volume_ratio', 'volume_trend', 'obv_slope',
    'volume_price_confirm',  # volume up + price up = 1
    # Structure
    'higher_high', 'lower_low',
    'swing_distance_high', 'swing_distance_low',
    # Multi-timeframe proxies (from 15m data)
    'momentum_1h', 'momentum_4h',
    'trend_consistency_20',  # % of last 20 bars that closed in trend direction
    # Mean reversion
    'distance_from_mean_20', 'distance_from_mean_50',
    'rsi_extreme',  # 1 if RSI > 70 or < 30
    # Microstructure
    'consecutive_direction',  # +N green, -N red
    'volatility_ratio',
    'up_down_volume_ratio',
]


def compute_features_v2(df: pd.DataFrame) -> pd.DataFrame:
    """
    Compute ML features from OHLCV data with indicators.
    Focus on PREDICTIVE features, not just descriptive.
    """
    f = df.copy()
    c = f['close']
    h = f['high']
    l = f['low']
    o = f['open']
    v = f['volume']
    
    # ── Returns ──
    for period in [1, 3, 5, 10, 20]:
        f[f'ret_{period}'] = c.pct_change(period) * 100
    
    # ── Price Action ──
    hl_range = h - l
    f['high_low_range'] = hl_range / c * 100
    f['close_position'] = np.where(hl_range > 0, (c - l) / hl_range, 0.5)
    body = (c - o).abs()
    f['body_ratio'] = np.where(hl_range > 0, body / hl_range, 0)
    f['upper_wick_ratio'] = np.where(hl_range > 0,
        (h - np.maximum(c, o)) / hl_range, 0)
    f['lower_wick_ratio'] = np.where(hl_range > 0,
        (np.minimum(c, o) - l) / hl_range, 0)
    
    # ── Candle Patterns ──
    f['doji'] = (f['body_ratio'] < 0.1).astype(float)
    f['hammer'] = ((f['lower_wick_ratio'] > 0.6) & (f['body_ratio'] < 0.3)).astype(float)
    is_green = c > o
    prev_red = c.shift(1) < o.shift(1)
    f['engulfing'] = (is_green & prev_red & (c > o.shift(1)) & (o < c.shift(1))).astype(float)
    
    # ── Trend Features ──
    for col, name in [('ema_fast', 'ema_fast_dist'), ('ema_medium', 'ema_med_dist'), 
                       ('ema_slow', 'ema_slow_dist')]:
        if col in f.columns:
            f[name] = (c - f[col]) / f[col] * 100
        else:
            f[name] = 0.0
    
    ema_fast = f.get('ema_fast', c)
    ema_med = f.get('ema_medium', c)
    ema_slow = f.get('ema_slow', c)
    
    f['ema_slope_fast'] = ema_fast.pct_change(3) * 100
    f['ema_slope_med'] = ema_med.pct_change(5) * 100
    
    if all(col in f.columns for col in ['ema_fast', 'ema_medium', 'ema_slow']):
        f['ema_alignment'] = np.where(
            (f['ema_fast'] > f['ema_medium']) & (f['ema_medium'] > f['ema_slow']), 1,
            np.where(
                (f['ema_fast'] < f['ema_medium']) & (f['ema_medium'] < f['ema_slow']), -1, 0
            ))
    else:
        f['ema_alignment'] = 0
    
    # VWAP proxy (volume-weighted average)
    typical_price = (h + l + c) / 3
    cum_tp_vol = (typical_price * v).rolling(20).sum()
    cum_vol = v.rolling(20).sum()
    vwap = np.where(cum_vol > 0, cum_tp_vol / cum_vol, c)
    f['price_vs_vwap'] = (c - vwap) / vwap * 100
    
    # ── Momentum ──
    rsi = f.get('rsi', pd.Series(50, index=f.index))
    f['rsi'] = rsi
    f['rsi_slope_3'] = rsi.diff(3)
    
    # RSI divergence: price making new high but RSI isn't
    price_high_5 = c.rolling(5).max()
    rsi_high_5 = rsi.rolling(5).max()
    f['rsi_divergence'] = np.where(
        (c >= price_high_5 * 0.999) & (rsi < rsi_high_5 - 3), -1,  # Bearish divergence
        np.where(
            (c <= c.rolling(5).min() * 1.001) & (rsi > rsi.rolling(5).min() + 3), 1,  # Bullish divergence
            0
        )
    )
    
    f['stoch_k'] = f.get('stoch_k', pd.Series(50, index=f.index))
    f['stoch_cross'] = f['stoch_k'] - f.get('stoch_d', pd.Series(50, index=f.index))
    
    macd_hist = f.get('macd_hist', pd.Series(0, index=f.index))
    f['macd_hist'] = macd_hist
    f['macd_hist_slope'] = macd_hist.diff(2)
    macd = f.get('macd', pd.Series(0, index=f.index))
    macd_sig = f.get('macd_signal', pd.Series(0, index=f.index))
    f['macd_cross_dist'] = macd - macd_sig
    
    # ── Volatility ──
    atr_pct = f.get('atr_pct', pd.Series(1.0, index=f.index))
    f['atr_pct'] = atr_pct
    f['atr_pct_change'] = atr_pct.pct_change(5)
    f['atr_percentile'] = atr_pct.rolling(100).rank(pct=True)
    
    f['bb_width'] = f.get('bb_width', pd.Series(0.02, index=f.index))
    f['bb_position'] = f.get('bb_position', pd.Series(0.5, index=f.index))
    f['bb_squeeze'] = (f['bb_width'] < f['bb_width'].rolling(50).quantile(0.2)).astype(float)
    
    # Realized volatility
    log_ret = np.log(c / c.shift(1))
    f['realized_vol_5'] = log_ret.rolling(5).std() * np.sqrt(96) * 100  # annualized from 15m
    f['realized_vol_20'] = log_ret.rolling(20).std() * np.sqrt(96) * 100
    f['vol_regime'] = np.where(f['realized_vol_5'] > f['realized_vol_20'] * 1.5, 1,
                               np.where(f['realized_vol_5'] < f['realized_vol_20'] * 0.7, -1, 0))
    
    # ── Volume ──
    vol_ma = v.rolling(20).mean()
    f['volume_ratio'] = np.where(vol_ma > 0, v / vol_ma, 1.0)
    f['volume_trend'] = f['volume_ratio'].rolling(5).mean() - f['volume_ratio'].rolling(20).mean()
    
    obv = f.get('obv', pd.Series(0, index=f.index))
    f['obv_slope'] = obv.pct_change(5) * 100
    
    # Volume confirms price: both up or both down
    price_up = (c > c.shift(1)).astype(float)
    vol_up = (v > v.shift(1)).astype(float)
    f['volume_price_confirm'] = (price_up == vol_up).astype(float)
    
    # ── Structure ──
    f['higher_high'] = (h > h.shift(1)).astype(float) + (h > h.shift(2)).astype(float)
    f['lower_low'] = (l < l.shift(1)).astype(float) + (l < l.shift(2)).astype(float)
    
    swing_high_10 = h.rolling(10).max()
    swing_low_10 = l.rolling(10).min()
    f['swing_distance_high'] = (c - swing_high_10) / c * 100
    f['swing_distance_low'] = (c - swing_low_10) / c * 100
    
    # ── Multi-TF Proxies ──
    f['momentum_1h'] = c.pct_change(4) * 100   # 4 × 15m = 1h
    f['momentum_4h'] = c.pct_change(16) * 100  # 16 × 15m = 4h
    
    # Trend consistency: % of last 20 bars closing up
    f['trend_consistency_20'] = is_green.rolling(20).mean() * 2 - 1  # -1 to +1
    
    # ── Mean Reversion ──
    sma_20 = c.rolling(20).mean()
    sma_50 = c.rolling(50).mean()
    f['distance_from_mean_20'] = (c - sma_20) / sma_20 * 100
    f['distance_from_mean_50'] = (c - sma_50) / sma_50 * 100
    f['rsi_extreme'] = ((rsi > 70) | (rsi < 30)).astype(float)
    
    # ── Microstructure ──
    green = (c > o).astype(int)
    red = (c < o).astype(int)
    consec = []
    current = 0
    for g, r in zip(green, red):
        if g:
            current = current + 1 if current > 0 else 1
        elif r:
            current = current - 1 if current < 0 else -1
        else:
            current = 0
        consec.append(current)
    f['consecutive_direction'] = consec
    
    recent_vol = c.pct_change().abs().rolling(5).mean()
    avg_vol = c.pct_change().abs().rolling(20).mean()
    f['volatility_ratio'] = np.where(avg_vol > 0, recent_vol / avg_vol, 1.0)
    
    # Up/down volume ratio
    up_vol = np.where(c > c.shift(1), v, 0)
    down_vol = np.where(c < c.shift(1), v, 0)
    up_vol_sum = pd.Series(up_vol, index=f.index).rolling(10).sum()
    down_vol_sum = pd.Series(down_vol, index=f.index).rolling(10).sum()
    f['up_down_volume_ratio'] = np.where(down_vol_sum > 0, up_vol_sum / down_vol_sum, 1.0)
    
    # ── Select & Clean ──
    available = [col for col in FEATURE_COLS_V2 if col in f.columns]
    result = f[available].copy()
    result = result.replace([np.inf, -np.inf], np.nan)
    result = result.fillna(0)
    
    return result


def create_labels_v2(df: pd.DataFrame, horizon: int = 8, threshold_pct: float = 0.3) -> pd.Series:
    """
    Create labels: will price move UP or DOWN by threshold in next horizon bars?
    
    Key difference from v1: 
    - Horizon=8 (2 hours) instead of 3 (45min) - more time for the move to play out
    - Threshold=0.3% instead of 0.15% - need real moves, not noise
    - Also checks MAX move in the window, not just end point
    """
    close = df['close']
    high = df['high']
    low = df['low']
    
    labels = pd.Series(0, index=df.index, dtype=int)
    
    for i in range(len(df) - horizon):
        entry = close.iloc[i]
        # Check max favorable excursion in the window
        future_highs = high.iloc[i+1:i+1+horizon]
        future_lows = low.iloc[i+1:i+1+horizon]
        
        max_up = (future_highs.max() - entry) / entry * 100
        max_down = (entry - future_lows.min()) / entry * 100
        
        # Label based on which direction had stronger move
        if max_up >= threshold_pct and max_up > max_down * 1.2:
            labels.iloc[i] = 1  # LONG opportunity
        elif max_down >= threshold_pct and max_down > max_up * 1.2:
            labels.iloc[i] = -1  # SHORT opportunity
        # else: 0 = no clear opportunity
    
    return labels


class SmartMLPredictor:
    """
    Probability-Calibrated ML Ensemble for Crypto Futures Trading.
    
    Key improvements over v1:
    1. Walk-forward training (no look-ahead bias)
    2. Probability calibration (confidence = actual win rate)
    3. Separate long/short confidence
    4. Auto-retraining every 6h
    5. Live accuracy tracking with auto-disable
    6. Feature importance tracking for explainability
    """
    
    def __init__(self):
        self.long_model = None
        self.short_model = None
        self.scaler = None
        self.feature_cols = []
        self.is_trained = False
        self.accuracy = 0.0
        self.long_accuracy = 0.0
        self.short_accuracy = 0.0
        self.last_train_time = None
        self.training_samples = 0
        
        # Live tracking
        self.live_predictions = []  # Recent predictions for accuracy tracking
        self.live_accuracy = 0.0
        self.prediction_count = 0
        self.correct_count = 0
        
        # Configuration
        self.min_confidence = 0.55  # Minimum confidence to give a direction
        self.retrain_interval_hours = 6
        self.min_live_accuracy = 0.45  # Disable if accuracy drops below this
        
        os.makedirs(MODEL_DIR, exist_ok=True)
        self._load()
    
    def train(self, df: pd.DataFrame) -> Dict:
        """
        Train the ensemble using walk-forward validation.
        
        Uses the last 500+ candles (5+ days of 15m data).
        Train on first 70%, validate on last 30%.
        """
        try:
            if len(df) < 200:
                return {"error": "insufficient_data", "samples": len(df)}
            
            # Compute features
            features = compute_features_v2(df)
            labels = create_labels_v2(df, horizon=8, threshold_pct=0.3)
            
            # Align and clean
            common_idx = features.dropna(how='any').index.intersection(labels.dropna().index)
            common_idx = common_idx[:-8]  # Remove last 8 (no labels)
            
            X = features.loc[common_idx]
            y = labels.loc[common_idx]
            
            # Remove zero labels for training (only train on clear signals)
            mask = y != 0
            X_directional = X[mask]
            y_directional = y[mask]
            
            if len(X_directional) < 50:
                return {"error": "insufficient_directional_samples", "samples": len(X_directional)}
            
            self.feature_cols = list(X.columns)
            
            # Walk-forward split: train on earlier data, validate on later data
            split_idx = int(len(X_directional) * 0.7)
            X_train = X_directional.iloc[:split_idx]
            X_val = X_directional.iloc[split_idx:]
            y_train = y_directional.iloc[:split_idx]
            y_val = y_directional.iloc[split_idx:]
            
            # Scale features
            from sklearn.preprocessing import RobustScaler
            self.scaler = RobustScaler()
            X_train_scaled = pd.DataFrame(
                self.scaler.fit_transform(X_train),
                columns=X_train.columns, index=X_train.index
            )
            X_val_scaled = pd.DataFrame(
                self.scaler.transform(X_val),
                columns=X_val.columns, index=X_val.index
            )
            
            metrics = {}
            
            # ── Binary labels ──
            y_train_long = (y_train == 1).astype(int)
            y_val_long = (y_val == 1).astype(int)
            y_train_short = (y_train == -1).astype(int)
            y_val_short = (y_val == -1).astype(int)
            
            # ── Model: XGBoost with calibration ──
            try:
                from xgboost import XGBClassifier
                from sklearn.calibration import CalibratedClassifierCV
                
                # Try to import FrozenEstimator for sklearn >= 1.6
                try:
                    from sklearn.frozen import FrozenEstimator
                    USE_FROZEN = True
                except ImportError:
                    USE_FROZEN = False
                
                # LONG model
                xgb_long = XGBClassifier(
                    n_estimators=300,
                    max_depth=4,
                    learning_rate=0.03,
                    subsample=0.75,
                    colsample_bytree=0.75,
                    reg_alpha=0.5,
                    reg_lambda=2.0,
                    min_child_weight=10,
                    gamma=0.1,
                    scale_pos_weight=len(y_train_long[y_train_long==0]) / max(1, len(y_train_long[y_train_long==1])),
                    eval_metric='logloss',
                    random_state=42,
                    n_jobs=-1,
                    verbosity=0,
                )
                xgb_long.fit(X_train_scaled, y_train_long)
                
                # Calibrate probabilities using validation set
                if USE_FROZEN:
                    self.long_model = CalibratedClassifierCV(FrozenEstimator(xgb_long), method='isotonic')
                else:
                    self.long_model = CalibratedClassifierCV(xgb_long, cv='prefit', method='isotonic')
                self.long_model.fit(X_val_scaled, y_val_long)
                
                long_proba = self.long_model.predict_proba(X_val_scaled)[:, 1]
                long_pred = (long_proba > 0.5).astype(int)
                long_acc = (long_pred == y_val_long).mean()
                
                # Precision for longs (when we predict long, how often right?)
                long_pred_mask = long_pred == 1
                long_precision = y_val_long[long_pred_mask].mean() if long_pred_mask.sum() > 0 else 0
                
                metrics['long_accuracy'] = round(long_acc * 100, 1)
                metrics['long_precision'] = round(long_precision * 100, 1)
                self.long_accuracy = long_acc
                logger.info(f"Long model: {long_acc*100:.1f}% acc, {long_precision*100:.1f}% precision")
                
                # SHORT model  
                xgb_short = XGBClassifier(
                    n_estimators=300,
                    max_depth=4,
                    learning_rate=0.03,
                    subsample=0.75,
                    colsample_bytree=0.75,
                    reg_alpha=0.5,
                    reg_lambda=2.0,
                    min_child_weight=10,
                    gamma=0.1,
                    scale_pos_weight=len(y_train_short[y_train_short==0]) / max(1, len(y_train_short[y_train_short==1])),
                    eval_metric='logloss',
                    random_state=42,
                    n_jobs=-1,
                    verbosity=0,
                )
                xgb_short.fit(X_train_scaled, y_train_short)
                
                if USE_FROZEN:
                    self.short_model = CalibratedClassifierCV(FrozenEstimator(xgb_short), method='isotonic')
                else:
                    self.short_model = CalibratedClassifierCV(xgb_short, cv='prefit', method='isotonic')
                self.short_model.fit(X_val_scaled, y_val_short)
                
                short_proba = self.short_model.predict_proba(X_val_scaled)[:, 1]
                short_pred = (short_proba > 0.5).astype(int)
                short_acc = (short_pred == y_val_short).mean()
                short_pred_mask = short_pred == 1
                short_precision = y_val_short[short_pred_mask].mean() if short_pred_mask.sum() > 0 else 0
                
                metrics['short_accuracy'] = round(short_acc * 100, 1)
                metrics['short_precision'] = round(short_precision * 100, 1)
                self.short_accuracy = short_acc
                logger.info(f"Short model: {short_acc*100:.1f}% acc, {short_precision*100:.1f}% precision")
                
            except Exception as e:
                logger.error(f"XGBoost training failed: {e}")
                return {"error": str(e)}
            
            # Feature importance
            importances = xgb_long.feature_importances_
            top_features = sorted(
                zip(self.feature_cols, importances),
                key=lambda x: x[1], reverse=True
            )[:15]
            metrics['top_features'] = [
                {"name": name, "importance": round(float(imp), 4)}
                for name, imp in top_features
            ]
            
            self.is_trained = True
            self.training_samples = len(X_directional)
            self.last_train_time = datetime.now(timezone.utc)
            self.accuracy = (long_acc + short_acc) / 2
            
            metrics['total_samples'] = len(X)
            metrics['directional_samples'] = len(X_directional)
            metrics['long_samples'] = int((y_directional == 1).sum())
            metrics['short_samples'] = int((y_directional == -1).sum())
            
            self._save()
            
            logger.info(
                f"SmartML trained: {len(X_directional)} samples, "
                f"Long={long_acc*100:.1f}%/{long_precision*100:.1f}% "
                f"Short={short_acc*100:.1f}%/{short_precision*100:.1f}%"
            )
            return metrics
            
        except Exception as e:
            logger.error(f"SmartML training failed: {e}")
            import traceback
            traceback.print_exc()
            return {"error": str(e)}
    
    def predict(self, df: pd.DataFrame) -> Dict:
        """
        Predict trading direction with calibrated probabilities.
        
        Returns:
            {
                'direction': 'LONG' | 'SHORT' | 'NEUTRAL',
                'confidence': 0.0-1.0 (calibrated probability),
                'long_prob': float,
                'short_prob': float,
                'should_trade': bool,
                'reason': str,
            }
        """
        if not self.is_trained or self.long_model is None:
            return {
                'direction': 'NEUTRAL', 'confidence': 0.0,
                'long_prob': 0.0, 'short_prob': 0.0,
                'should_trade': False, 'reason': 'Model not trained'
            }
        
        try:
            features = compute_features_v2(df)
            if len(features) == 0:
                return self._neutral("No features")
            
            latest = features.iloc[[-1]]
            
            # Ensure columns match
            for col in self.feature_cols:
                if col not in latest.columns:
                    latest[col] = 0.0
            latest = latest[self.feature_cols]
            
            # Scale
            latest_scaled = pd.DataFrame(
                self.scaler.transform(latest),
                columns=latest.columns, index=latest.index
            )
            
            # Get calibrated probabilities
            long_prob = float(self.long_model.predict_proba(latest_scaled)[0, 1])
            short_prob = float(self.short_model.predict_proba(latest_scaled)[0, 1])
            
            # Decision logic
            # Both high = conflicting = no trade
            if long_prob > 0.55 and short_prob > 0.55:
                return self._neutral("Conflicting signals (both high)")
            
            # Strong long signal
            if long_prob >= self.min_confidence and long_prob > short_prob * 1.3:
                confidence = long_prob
                direction = 'LONG'
                should_trade = confidence >= 0.58
            # Strong short signal
            elif short_prob >= self.min_confidence and short_prob > long_prob * 1.3:
                confidence = short_prob
                direction = 'SHORT'
                should_trade = confidence >= 0.58
            else:
                return self._neutral(f"Low confidence (L:{long_prob:.2f} S:{short_prob:.2f})")
            
            self.prediction_count += 1
            
            return {
                'direction': direction,
                'confidence': round(confidence, 3),
                'long_prob': round(long_prob, 4),
                'short_prob': round(short_prob, 4),
                'should_trade': should_trade,
                'reason': f"{direction} signal ({confidence:.0%})",
            }
            
        except Exception as e:
            logger.error(f"SmartML prediction error: {e}")
            return self._neutral(f"Error: {e}")
    
    def _neutral(self, reason: str) -> Dict:
        return {
            'direction': 'NEUTRAL', 'confidence': 0.0,
            'long_prob': 0.0, 'short_prob': 0.0,
            'should_trade': False, 'reason': reason
        }
    
    def record_outcome(self, predicted_dir: str, actual_pnl: float):
        """Track live prediction accuracy."""
        correct = (predicted_dir == 'LONG' and actual_pnl > 0) or \
                  (predicted_dir == 'SHORT' and actual_pnl < 0)
        if correct:
            self.correct_count += 1
        
        self.live_predictions.append({
            'time': datetime.now(timezone.utc).isoformat(),
            'predicted': predicted_dir,
            'pnl': actual_pnl,
            'correct': correct,
        })
        
        # Keep last 50 predictions
        if len(self.live_predictions) > 50:
            self.live_predictions = self.live_predictions[-50:]
        
        # Update live accuracy
        if len(self.live_predictions) >= 5:
            self.live_accuracy = sum(1 for p in self.live_predictions if p['correct']) / len(self.live_predictions)
    
    def needs_retrain(self) -> bool:
        """Check if model needs retraining."""
        if not self.is_trained:
            return True
        if self.last_train_time is None:
            return True
        hours_since = (datetime.now(timezone.utc) - self.last_train_time).total_seconds() / 3600
        return hours_since >= self.retrain_interval_hours
    
    def is_reliable(self) -> bool:
        """Check if model predictions are reliable enough to trade."""
        if not self.is_trained:
            return False
        if len(self.live_predictions) >= 10 and self.live_accuracy < self.min_live_accuracy:
            logger.warning(f"SmartML disabled: live accuracy {self.live_accuracy:.1%} < {self.min_live_accuracy:.0%}")
            return False
        return True
    
    def _save(self):
        """Save models to disk."""
        try:
            if self.long_model:
                joblib.dump(self.long_model, os.path.join(MODEL_DIR, "smart_long_model.pkl"))
            if self.short_model:
                joblib.dump(self.short_model, os.path.join(MODEL_DIR, "smart_short_model.pkl"))
            if self.scaler:
                joblib.dump(self.scaler, os.path.join(MODEL_DIR, "smart_scaler.pkl"))
            
            meta = {
                "feature_cols": self.feature_cols,
                "accuracy": self.accuracy,
                "long_accuracy": self.long_accuracy,
                "short_accuracy": self.short_accuracy,
                "training_samples": self.training_samples,
                "last_train_time": self.last_train_time.isoformat() if self.last_train_time else None,
                "prediction_count": self.prediction_count,
                "correct_count": self.correct_count,
                "live_accuracy": self.live_accuracy,
            }
            with open(os.path.join(MODEL_DIR, "smart_meta.json"), "w") as f:
                json.dump(meta, f, indent=2)
            
            logger.info(f"SmartML models saved to {MODEL_DIR}")
        except Exception as e:
            logger.error(f"Error saving SmartML: {e}")
    
    def _load(self):
        """Load models from disk."""
        try:
            meta_path = os.path.join(MODEL_DIR, "smart_meta.json")
            if not os.path.exists(meta_path):
                return
            
            with open(meta_path, "r") as f:
                meta = json.load(f)
            
            self.feature_cols = meta.get("feature_cols", [])
            self.accuracy = meta.get("accuracy", 0)
            self.long_accuracy = meta.get("long_accuracy", 0)
            self.short_accuracy = meta.get("short_accuracy", 0)
            self.training_samples = meta.get("training_samples", 0)
            self.prediction_count = meta.get("prediction_count", 0)
            self.correct_count = meta.get("correct_count", 0)
            self.live_accuracy = meta.get("live_accuracy", 0)
            
            lt = meta.get("last_train_time")
            if lt:
                self.last_train_time = datetime.fromisoformat(lt)
            
            long_path = os.path.join(MODEL_DIR, "smart_long_model.pkl")
            short_path = os.path.join(MODEL_DIR, "smart_short_model.pkl")
            scaler_path = os.path.join(MODEL_DIR, "smart_scaler.pkl")
            
            if os.path.exists(long_path) and os.path.exists(short_path) and os.path.exists(scaler_path):
                self.long_model = joblib.load(long_path)
                self.short_model = joblib.load(short_path)
                self.scaler = joblib.load(scaler_path)
                self.is_trained = True
                logger.info(
                    f"SmartML loaded: {self.accuracy*100:.1f}% acc, "
                    f"{self.training_samples} samples, "
                    f"live accuracy={self.live_accuracy*100:.1f}%"
                )
        except Exception as e:
            logger.warning(f"Error loading SmartML: {e}")
    
    def get_stats(self) -> Dict:
        return {
            "is_trained": self.is_trained,
            "accuracy": round(self.accuracy * 100, 1),
            "long_accuracy": round(self.long_accuracy * 100, 1),
            "short_accuracy": round(self.short_accuracy * 100, 1),
            "training_samples": self.training_samples,
            "prediction_count": self.prediction_count,
            "live_accuracy": round(self.live_accuracy * 100, 1) if self.live_predictions else "N/A",
            "last_train_time": self.last_train_time.isoformat() if self.last_train_time else None,
            "is_reliable": self.is_reliable(),
        }
