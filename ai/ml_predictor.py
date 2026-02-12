"""
ML Price Predictor — Gradient Boosting + Neural Net ensemble for short-term
price direction prediction.

Uses XGBoost and LightGBM as primary models, with an MLP neural net for
diversity. Ensemble vote determines final prediction.

Self-training: Automatically collects data and retrains periodically.
"""
import os
import json
import time
import threading
import numpy as np
import pandas as pd
from datetime import datetime, timezone
from typing import Optional, Dict, Tuple, List
import joblib
import warnings
warnings.filterwarnings('ignore')

from utils.logger import get_logger
from ai.feature_engine import engineer_features, prepare_training_data, FEATURE_COLS

logger = get_logger(__name__)

MODEL_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ai_models")
STATS_FILE = os.path.join(MODEL_DIR, "predictor_stats.json")


class MLPredictor:
    """
    Ensemble ML predictor for short-term crypto price direction.

    Models:
        - XGBoost classifier (gradient boosting)
        - LightGBM classifier (gradient boosting, different algorithm)
        - MLP neural net (sklearn) for diversity

    Prediction = weighted ensemble of all models.
    """

    def __init__(self, model_name: str = "default"):
        self.model_name = model_name
        self.models = {}
        self.model_weights = {}
        self.is_trained = False
        self.training_samples = 0
        self.last_train_time = None
        self.feature_cols = []
        self.accuracy = 0.0
        self.stats = {
            "predictions_made": 0,
            "correct_predictions": 0,
            "last_accuracy": 0.0,
            "train_count": 0,
            "last_train_samples": 0,
        }

        # Ensure model directory exists
        os.makedirs(MODEL_DIR, exist_ok=True)

        # Try to load existing model
        self._load_models()

    def train(self, df: pd.DataFrame, horizon: int = 3, threshold_pct: float = 0.15) -> Dict:
        """
        Train the ensemble on historical candle data.

        Args:
            df: OHLCV DataFrame with indicators already added
            horizon: bars to look ahead for label
            threshold_pct: min % move for directional label

        Returns:
            Training metrics dict
        """
        try:
            X, y = prepare_training_data(df, horizon=horizon, threshold_pct=threshold_pct)

            if len(X) < 100:
                logger.warning(f"Not enough training data: {len(X)} samples (need 100+)")
                return {"error": "insufficient_data", "samples": len(X)}

            self.feature_cols = list(X.columns)

            # Split: train on first 80%, validate on last 20%
            split_idx = int(len(X) * 0.8)
            X_train, X_val = X.iloc[:split_idx], X.iloc[split_idx:]
            y_train, y_val = y.iloc[:split_idx], y.iloc[split_idx:]

            # Convert to binary classification (up = 1, not-up = 0)
            y_train_bin = (y_train == 1).astype(int)
            y_val_bin = (y_val == 1).astype(int)

            metrics = {}

            # ── Model 1: XGBoost ──
            try:
                from xgboost import XGBClassifier
                xgb_model = XGBClassifier(
                    n_estimators=200,
                    max_depth=5,
                    learning_rate=0.05,
                    subsample=0.8,
                    colsample_bytree=0.8,
                    reg_alpha=0.1,
                    reg_lambda=1.0,
                    min_child_weight=5,
                    eval_metric='logloss',
                    use_label_encoder=False,
                    random_state=42,
                    n_jobs=-1,
                    verbosity=0,
                )
                xgb_model.fit(X_train, y_train_bin)
                xgb_acc = (xgb_model.predict(X_val) == y_val_bin).mean()
                self.models['xgboost'] = xgb_model
                self.model_weights['xgboost'] = max(0.1, xgb_acc)
                metrics['xgboost_accuracy'] = round(xgb_acc * 100, 1)
                logger.info(f"XGBoost trained: {xgb_acc*100:.1f}% accuracy on validation")
            except Exception as e:
                logger.warning(f"XGBoost training failed: {e}")

            # ── Model 2: LightGBM ──
            try:
                from lightgbm import LGBMClassifier
                lgbm_model = LGBMClassifier(
                    n_estimators=200,
                    max_depth=5,
                    learning_rate=0.05,
                    subsample=0.8,
                    colsample_bytree=0.8,
                    reg_alpha=0.1,
                    reg_lambda=1.0,
                    min_child_weight=5,
                    random_state=42,
                    n_jobs=-1,
                    verbose=-1,
                )
                lgbm_model.fit(X_train, y_train_bin)
                lgbm_acc = (lgbm_model.predict(X_val) == y_val_bin).mean()
                self.models['lightgbm'] = lgbm_model
                self.model_weights['lightgbm'] = max(0.1, lgbm_acc)
                metrics['lightgbm_accuracy'] = round(lgbm_acc * 100, 1)
                logger.info(f"LightGBM trained: {lgbm_acc*100:.1f}% accuracy on validation")
            except Exception as e:
                logger.warning(f"LightGBM training failed: {e}")

            # ── Model 3: MLP Neural Net ──
            try:
                from sklearn.neural_network import MLPClassifier
                from sklearn.preprocessing import StandardScaler

                scaler = StandardScaler()
                X_train_scaled = scaler.fit_transform(X_train)
                X_val_scaled = scaler.transform(X_val)

                mlp_model = MLPClassifier(
                    hidden_layer_sizes=(128, 64, 32),
                    activation='relu',
                    solver='adam',
                    alpha=0.001,
                    batch_size=64,
                    learning_rate='adaptive',
                    learning_rate_init=0.001,
                    max_iter=200,
                    early_stopping=True,
                    validation_fraction=0.15,
                    random_state=42,
                    verbose=False,
                )
                mlp_model.fit(X_train_scaled, y_train_bin)
                mlp_acc = (mlp_model.predict(X_val_scaled) == y_val_bin).mean()
                self.models['mlp'] = mlp_model
                self.models['mlp_scaler'] = scaler
                self.model_weights['mlp'] = max(0.1, mlp_acc)
                metrics['mlp_accuracy'] = round(mlp_acc * 100, 1)
                logger.info(f"MLP trained: {mlp_acc*100:.1f}% accuracy on validation")
            except Exception as e:
                logger.warning(f"MLP training failed: {e}")

            if not self.models:
                logger.error("No models trained successfully!")
                return {"error": "all_models_failed"}

            # ── Ensemble validation ──
            ensemble_preds = self._ensemble_predict(X_val)
            ensemble_acc = (ensemble_preds == y_val_bin).mean()
            metrics['ensemble_accuracy'] = round(ensemble_acc * 100, 1)

            self.is_trained = True
            self.training_samples = len(X)
            self.last_train_time = datetime.now(timezone.utc)
            self.accuracy = ensemble_acc

            self.stats['train_count'] += 1
            self.stats['last_accuracy'] = round(ensemble_acc * 100, 1)
            self.stats['last_train_samples'] = len(X)

            # Feature importance (from XGBoost)
            if 'xgboost' in self.models:
                importances = self.models['xgboost'].feature_importances_
                top_features = sorted(
                    zip(self.feature_cols, importances),
                    key=lambda x: x[1], reverse=True
                )[:10]
                metrics['top_features'] = [
                    {"name": name, "importance": round(float(imp), 4)}
                    for name, imp in top_features
                ]

            metrics['total_samples'] = len(X)
            metrics['train_samples'] = len(X_train)
            metrics['val_samples'] = len(X_val)
            metrics['models_trained'] = list(self.models.keys())

            # Save models
            self._save_models()
            self._save_stats()

            logger.info(f"Ensemble trained: {ensemble_acc*100:.1f}% acc on {len(X)} samples, {len(self.models)} models")
            return metrics

        except Exception as e:
            logger.error(f"Training failed: {e}")
            return {"error": str(e)}

    def predict(self, df: pd.DataFrame) -> Dict:
        """
        Predict direction for the latest candle.

        Args:
            df: OHLCV DataFrame with indicators

        Returns:
            {
                'direction': 'LONG' | 'SHORT' | 'NEUTRAL',
                'confidence': 0.0-1.0,
                'up_probability': float,
                'model_votes': {...},
            }
        """
        if not self.is_trained or not self.models:
            return {
                'direction': 'NEUTRAL',
                'confidence': 0.0,
                'up_probability': 0.5,
                'model_votes': {},
                'reason': 'Model not trained'
            }

        try:
            features = engineer_features(df)
            if len(features) == 0:
                return {'direction': 'NEUTRAL', 'confidence': 0.0, 'up_probability': 0.5, 'model_votes': {}}

            # Use the last row (current candle)
            latest = features.iloc[[-1]]

            # Ensure columns match training
            for col in self.feature_cols:
                if col not in latest.columns:
                    latest[col] = 0.0
            latest = latest[self.feature_cols]

            # Get predictions from each model
            votes = {}
            probas = {}

            if 'xgboost' in self.models:
                xgb_proba = self.models['xgboost'].predict_proba(latest)[0]
                probas['xgboost'] = float(xgb_proba[1]) if len(xgb_proba) > 1 else 0.5
                votes['xgboost'] = 'UP' if probas['xgboost'] > 0.5 else 'DOWN'

            if 'lightgbm' in self.models:
                lgbm_proba = self.models['lightgbm'].predict_proba(latest)[0]
                probas['lightgbm'] = float(lgbm_proba[1]) if len(lgbm_proba) > 1 else 0.5
                votes['lightgbm'] = 'UP' if probas['lightgbm'] > 0.5 else 'DOWN'

            if 'mlp' in self.models and 'mlp_scaler' in self.models:
                scaled = self.models['mlp_scaler'].transform(latest)
                mlp_proba = self.models['mlp'].predict_proba(scaled)[0]
                probas['mlp'] = float(mlp_proba[1]) if len(mlp_proba) > 1 else 0.5
                votes['mlp'] = 'UP' if probas['mlp'] > 0.5 else 'DOWN'

            # Weighted ensemble probability
            if probas:
                total_weight = sum(self.model_weights.get(m, 0.5) for m in probas)
                weighted_proba = sum(
                    probas[m] * self.model_weights.get(m, 0.5)
                    for m in probas
                ) / total_weight
            else:
                weighted_proba = 0.5

            # Determine direction with confidence thresholds
            confidence = abs(weighted_proba - 0.5) * 2  # 0-1 scale
            if weighted_proba > 0.58:
                direction = 'LONG'
            elif weighted_proba < 0.42:
                direction = 'SHORT'
            else:
                direction = 'NEUTRAL'

            self.stats['predictions_made'] += 1

            return {
                'direction': direction,
                'confidence': round(confidence, 3),
                'up_probability': round(weighted_proba, 4),
                'model_votes': votes,
                'model_probas': {k: round(v, 4) for k, v in probas.items()},
            }

        except Exception as e:
            logger.error(f"Prediction error: {e}")
            return {
                'direction': 'NEUTRAL',
                'confidence': 0.0,
                'up_probability': 0.5,
                'model_votes': {},
                'error': str(e)
            }

    def _ensemble_predict(self, X: pd.DataFrame) -> np.ndarray:
        """Weighted ensemble prediction across all models"""
        all_probas = []
        weights = []

        if 'xgboost' in self.models:
            proba = self.models['xgboost'].predict_proba(X)
            all_probas.append(proba[:, 1] if proba.shape[1] > 1 else proba[:, 0])
            weights.append(self.model_weights.get('xgboost', 0.5))

        if 'lightgbm' in self.models:
            proba = self.models['lightgbm'].predict_proba(X)
            all_probas.append(proba[:, 1] if proba.shape[1] > 1 else proba[:, 0])
            weights.append(self.model_weights.get('lightgbm', 0.5))

        if 'mlp' in self.models and 'mlp_scaler' in self.models:
            X_scaled = self.models['mlp_scaler'].transform(X)
            proba = self.models['mlp'].predict_proba(X_scaled)
            all_probas.append(proba[:, 1] if proba.shape[1] > 1 else proba[:, 0])
            weights.append(self.model_weights.get('mlp', 0.5))

        if not all_probas:
            return np.zeros(len(X))

        weights = np.array(weights)
        weighted = np.average(np.column_stack(all_probas), axis=1, weights=weights)
        return (weighted > 0.5).astype(int)

    def _save_models(self):
        """Save trained models to disk"""
        try:
            for name, model in self.models.items():
                path = os.path.join(MODEL_DIR, f"{self.model_name}_{name}.pkl")
                joblib.dump(model, path)

            meta = {
                "feature_cols": self.feature_cols,
                "model_weights": self.model_weights,
                "training_samples": self.training_samples,
                "accuracy": self.accuracy,
                "last_train_time": self.last_train_time.isoformat() if self.last_train_time else None,
                "models": list(self.models.keys()),
            }
            with open(os.path.join(MODEL_DIR, f"{self.model_name}_meta.json"), "w") as f:
                json.dump(meta, f, indent=2)

            logger.info(f"Models saved to {MODEL_DIR}")
        except Exception as e:
            logger.error(f"Error saving models: {e}")

    def _load_models(self):
        """Load models from disk"""
        try:
            meta_path = os.path.join(MODEL_DIR, f"{self.model_name}_meta.json")
            if not os.path.exists(meta_path):
                return

            with open(meta_path, "r") as f:
                meta = json.load(f)

            self.feature_cols = meta.get("feature_cols", [])
            self.model_weights = meta.get("model_weights", {})
            self.training_samples = meta.get("training_samples", 0)
            self.accuracy = meta.get("accuracy", 0)

            for name in meta.get("models", []):
                path = os.path.join(MODEL_DIR, f"{self.model_name}_{name}.pkl")
                if os.path.exists(path):
                    self.models[name] = joblib.load(path)

            if self.models:
                self.is_trained = True
                logger.info(f"Loaded {len(self.models)} models ({self.accuracy*100:.1f}% accuracy)")

        except Exception as e:
            logger.warning(f"Error loading models: {e}")

    def _save_stats(self):
        """Save prediction stats"""
        try:
            with open(STATS_FILE, "w") as f:
                json.dump(self.stats, f, indent=2)
        except:
            pass

    def save(self):
        """Public alias for _save_models — called by ai_strategy."""
        self._save_models()
        self._save_stats()

    def load(self):
        """Public alias for _load_models — called by ai_strategy."""
        self._load_models()

    def get_stats(self) -> Dict:
        """Get predictor statistics"""
        return {
            **self.stats,
            "is_trained": self.is_trained,
            "models_count": len(self.models),
            "models": list(self.models.keys()),
            "training_samples": self.training_samples,
            "accuracy": round(self.accuracy * 100, 1),
            "last_train_time": self.last_train_time.isoformat() if self.last_train_time else None,
        }
