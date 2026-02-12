"""
Multi-Timeframe Neural Ensemble.

Combines LSTM + CNN predictions across multiple timeframes (1m, 5m, 15m, 1h)
into a single directional signal using learned or fixed weights.
"""
import numpy as np
import pandas as pd
from typing import Dict, Optional, List

from ai.neural.lstm_predictor import LSTMPricePredictor
from ai.neural.cnn_pattern import CNNPatternPredictor
from utils.logger import get_logger

logger = get_logger(__name__)


class MultiTimeframeNeuralEnsemble:
    """
    Ensembles LSTM + CNN direction predictions, optionally across
    multiple timeframes fed by the caller.

    Usage:
        ensemble = MultiTimeframeNeuralEnsemble()
        ensemble.train(df_15m)               # train on primary TF
        prediction = ensemble.predict(df_15m) # aggregate prediction
    """

    # Weights: LSTM tends to capture trends, CNN captures patterns
    LSTM_WEIGHT = 0.55
    CNN_WEIGHT = 0.45

    def __init__(self):
        self.lstm = LSTMPricePredictor(window_size=30, epochs=50)
        self.cnn = CNNPatternPredictor(window_size=30, epochs=50)
        self._lstm_ready = False
        self._cnn_ready = False

    def train(self, df: pd.DataFrame) -> Dict:
        """Train both LSTM and CNN on the same data."""
        results = {}
        try:
            lstm_res = self.lstm.train(df)
            self._lstm_ready = True
            results['lstm'] = lstm_res
        except Exception as e:
            logger.warning(f"[NeuralEnsemble] LSTM training failed: {e}")
            results['lstm'] = {'error': str(e)}

        try:
            cnn_res = self.cnn.train(df)
            self._cnn_ready = True
            results['cnn'] = cnn_res
        except Exception as e:
            logger.warning(f"[NeuralEnsemble] CNN training failed: {e}")
            results['cnn'] = {'error': str(e)}

        return results

    def predict(self, df: pd.DataFrame, df_higher: Optional[pd.DataFrame] = None) -> Dict:
        """
        Get ensembled prediction.
        
        If df_higher is provided, also runs prediction on that timeframe
        and blends (80% primary, 20% higher TF).
        """
        predictions = []
        weights = []

        # Primary timeframe
        if self._lstm_ready:
            p = self.lstm.predict(df)
            if p['confidence'] > 0:
                predictions.append(p)
                weights.append(self.LSTM_WEIGHT)

        if self._cnn_ready:
            p = self.cnn.predict(df)
            if p['confidence'] > 0:
                predictions.append(p)
                weights.append(self.CNN_WEIGHT)

        if not predictions:
            return {
                'direction': 'NEUTRAL',
                'confidence': 0.0,
                'probabilities': {'LONG': 0.33, 'NEUTRAL': 0.34, 'SHORT': 0.33},
                'sources': [],
            }

        # Weighted probability blending
        dir_map = {'LONG': 2, 'NEUTRAL': 1, 'SHORT': 0}
        prob_sum = np.zeros(3, dtype=np.float64)
        total_weight = sum(weights)

        for pred, w in zip(predictions, weights):
            probs = pred.get('probabilities', {})
            for d, idx in dir_map.items():
                prob_sum[idx] += probs.get(d, 0.33) * (w / total_weight)

        # Higher timeframe blend
        if df_higher is not None and (self._lstm_ready or self._cnn_ready):
            htf_preds = []
            if self._lstm_ready:
                htf_preds.append(self.lstm.predict(df_higher))
            if self._cnn_ready:
                htf_preds.append(self.cnn.predict(df_higher))

            htf_probs = np.zeros(3, dtype=np.float64)
            for p in htf_preds:
                for d, idx in dir_map.items():
                    htf_probs[idx] += p.get('probabilities', {}).get(d, 0.33) / len(htf_preds)

            # Blend: 80% primary, 20% higher TF
            prob_sum = 0.8 * prob_sum + 0.2 * htf_probs

        # Normalise
        prob_sum /= prob_sum.sum()

        directions = ['SHORT', 'NEUTRAL', 'LONG']
        pred_idx = int(np.argmax(prob_sum))
        confidence = float(prob_sum[pred_idx])

        return {
            'direction': directions[pred_idx],
            'confidence': confidence,
            'probabilities': {d: float(prob_sum[i]) for i, d in enumerate(directions)},
            'sources': [{'model': type(p).__name__ if hasattr(p, '__name__') else 'model',
                         'direction': pred.get('direction'), 'confidence': pred.get('confidence')}
                        for pred in predictions],
        }

    def load(self) -> bool:
        """Load saved models."""
        lstm_ok = self.lstm.load()
        cnn_ok = self.cnn.load()
        self._lstm_ready = lstm_ok
        self._cnn_ready = cnn_ok
        return lstm_ok or cnn_ok

    def is_ready(self) -> bool:
        return self._lstm_ready or self._cnn_ready

    def get_stats(self) -> Dict:
        return {
            'lstm_ready': self._lstm_ready,
            'cnn_ready': self._cnn_ready,
        }
