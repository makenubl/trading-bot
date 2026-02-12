"""
LSTM / GRU Price Direction Predictor.

Multi-layer LSTM with attention mechanism for short-term crypto price
direction prediction on 1m–15m candle data.

Architecture:
  - Input: sliding window of normalised features
  - 2-layer bidirectional LSTM (hidden=128)
  - Temporal attention
  - FC head → 3-class softmax (UP / DOWN / NEUTRAL)
"""
import os
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.optim as optim
from torch.utils.data import Dataset, DataLoader
from typing import Dict, List, Optional, Tuple

from utils.logger import get_logger

logger = get_logger(__name__)

MODELS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "ai_models")


# ─────────────────────────── Dataset ─────────────────────────────────────────

class TimeSeriesDataset(Dataset):
    """Sliding-window dataset for LSTM training."""

    def __init__(self, features: np.ndarray, labels: np.ndarray, window: int = 30):
        self.window = window
        self.features = features.astype(np.float32)
        self.labels = labels.astype(np.int64)
        self.n_samples = len(features) - window

    def __len__(self):
        return max(0, self.n_samples)

    def __getitem__(self, idx):
        x = self.features[idx:idx + self.window]
        y = self.labels[idx + self.window - 1]
        return torch.from_numpy(x), torch.tensor(y)


# ─────────────────────────── Attention Layer ─────────────────────────────────

class TemporalAttention(nn.Module):
    """Scaled dot-product attention over time steps."""

    def __init__(self, hidden_dim: int):
        super().__init__()
        self.attention = nn.Linear(hidden_dim, 1, bias=False)

    def forward(self, lstm_output: torch.Tensor) -> torch.Tensor:
        # lstm_output: (batch, seq_len, hidden_dim)
        scores = self.attention(lstm_output).squeeze(-1)  # (batch, seq_len)
        weights = torch.softmax(scores, dim=-1)  # (batch, seq_len)
        context = torch.bmm(weights.unsqueeze(1), lstm_output).squeeze(1)  # (batch, hidden_dim)
        return context, weights


# ─────────────────────────── LSTM Model ──────────────────────────────────────

class LSTMPredictor(nn.Module):
    """
    Bidirectional LSTM with temporal attention for price direction prediction.
    
    Output classes: 0=DOWN, 1=NEUTRAL, 2=UP
    """

    def __init__(
        self,
        input_dim: int,
        hidden_dim: int = 128,
        num_layers: int = 2,
        num_classes: int = 3,
        dropout: float = 0.3,
        bidirectional: bool = True,
    ):
        super().__init__()
        self.hidden_dim = hidden_dim
        self.num_layers = num_layers
        self.num_directions = 2 if bidirectional else 1

        # Input normalisation
        self.input_norm = nn.LayerNorm(input_dim)

        # LSTM
        self.lstm = nn.LSTM(
            input_size=input_dim,
            hidden_size=hidden_dim,
            num_layers=num_layers,
            batch_first=True,
            dropout=dropout if num_layers > 1 else 0,
            bidirectional=bidirectional,
        )

        # Attention
        self.attention = TemporalAttention(hidden_dim * self.num_directions)

        # Classification head
        self.classifier = nn.Sequential(
            nn.Linear(hidden_dim * self.num_directions, hidden_dim),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_dim // 2, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, seq_len, input_dim)
        x = self.input_norm(x)
        lstm_out, _ = self.lstm(x)  # (batch, seq_len, hidden*directions)
        context, attn_weights = self.attention(lstm_out)  # (batch, hidden*directions)
        logits = self.classifier(context)  # (batch, num_classes)
        return logits

    def predict_proba(self, x: torch.Tensor) -> torch.Tensor:
        logits = self.forward(x)
        return torch.softmax(logits, dim=-1)


# ─────────────────────────── Trainer ─────────────────────────────────────────

class LSTMPricePredictor:
    """
    High-level LSTM predictor with training, evaluation, and inference.
    
    Features: OHLCV + technical indicators.
    Labels: 3-class direction (DOWN=0, NEUTRAL=1, UP=2).
    """

    FEATURE_COLS = [
        'open', 'high', 'low', 'close', 'volume',
        'rsi', 'macd_hist', 'bb_position', 'atr_pct',
        'adx', 'volume_ratio', 'stoch_k', 'stoch_d',
        'ema_9', 'ema_21', 'ema_50', 'obv',
        'price_change_1', 'price_change_5',
    ]

    def __init__(
        self,
        window_size: int = 30,
        hidden_dim: int = 128,
        num_layers: int = 2,
        lr: float = 1e-3,
        batch_size: int = 64,
        epochs: int = 50,
        horizon: int = 3,
        threshold_pct: float = 0.15,
    ):
        self.window_size = window_size
        self.hidden_dim = hidden_dim
        self.num_layers = num_layers
        self.lr = lr
        self.batch_size = batch_size
        self.epochs = epochs
        self.horizon = horizon
        self.threshold_pct = threshold_pct

        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.model: Optional[LSTMPredictor] = None
        self.feature_mean: Optional[np.ndarray] = None
        self.feature_std: Optional[np.ndarray] = None
        self._trained = False

    def _get_features(self, df: pd.DataFrame) -> np.ndarray:
        cols = [c for c in self.FEATURE_COLS if c in df.columns]
        if not cols:
            raise ValueError("No matching feature columns in DataFrame")
        data = df[cols].values.astype(np.float32)
        data = np.nan_to_num(data, nan=0.0, posinf=0.0, neginf=0.0)
        return data, cols

    def _create_labels(self, df: pd.DataFrame) -> np.ndarray:
        """Create 3-class labels: 0=DOWN, 1=NEUTRAL, 2=UP."""
        close = df['close'].values
        future_return = np.zeros(len(close), dtype=np.float32)
        for i in range(len(close) - self.horizon):
            future_return[i] = (close[i + self.horizon] - close[i]) / close[i] * 100

        labels = np.ones(len(close), dtype=np.int64)  # Default NEUTRAL=1
        labels[future_return > self.threshold_pct] = 2   # UP
        labels[future_return < -self.threshold_pct] = 0  # DOWN
        return labels

    def train(self, df: pd.DataFrame) -> Dict:
        """Train LSTM on historical candle data."""
        logger.info("[LSTM] Preparing data...")
        features, cols = self._get_features(df)
        labels = self._create_labels(df)
        input_dim = features.shape[1]

        # Train/val split (temporal)
        split = int(len(features) * 0.8)
        train_feat, val_feat = features[:split], features[split:]
        train_labels, val_labels = labels[:split], labels[split:]

        # Normalise using training stats
        self.feature_mean = train_feat.mean(axis=0)
        self.feature_std = train_feat.std(axis=0)
        self.feature_std[self.feature_std < 1e-8] = 1.0
        train_feat = (train_feat - self.feature_mean) / self.feature_std
        val_feat = (val_feat - self.feature_mean) / self.feature_std

        # Datasets
        train_ds = TimeSeriesDataset(train_feat, train_labels, self.window_size)
        val_ds = TimeSeriesDataset(val_feat, val_labels, self.window_size)
        train_loader = DataLoader(train_ds, batch_size=self.batch_size, shuffle=True)
        val_loader = DataLoader(val_ds, batch_size=self.batch_size)

        # Model
        self.model = LSTMPredictor(
            input_dim=input_dim,
            hidden_dim=self.hidden_dim,
            num_layers=self.num_layers,
        ).to(self.device)

        # Class weights (handle imbalance)
        class_counts = np.bincount(train_labels, minlength=3).astype(np.float32)
        class_counts[class_counts == 0] = 1
        class_weights = 1.0 / class_counts
        class_weights /= class_weights.sum()
        weights_t = torch.FloatTensor(class_weights).to(self.device)

        criterion = nn.CrossEntropyLoss(weight=weights_t)
        optimizer = optim.Adam(self.model.parameters(), lr=self.lr, weight_decay=1e-5)
        scheduler = optim.lr_scheduler.ReduceLROnPlateau(optimizer, patience=5, factor=0.5)

        best_val_acc = 0.0
        best_state = None
        patience_counter = 0

        logger.info(f"[LSTM] Training: {len(train_ds)} samples, {len(val_ds)} val samples, {input_dim} features")

        for epoch in range(1, self.epochs + 1):
            # Train
            self.model.train()
            train_loss = 0.0
            train_correct = 0
            train_total = 0
            for x, y in train_loader:
                x, y = x.to(self.device), y.to(self.device)
                logits = self.model(x)
                loss = criterion(logits, y)
                optimizer.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(self.model.parameters(), 1.0)
                optimizer.step()
                train_loss += loss.item() * len(y)
                train_correct += (logits.argmax(1) == y).sum().item()
                train_total += len(y)

            # Validate
            self.model.eval()
            val_correct = 0
            val_total = 0
            val_loss = 0.0
            with torch.no_grad():
                for x, y in val_loader:
                    x, y = x.to(self.device), y.to(self.device)
                    logits = self.model(x)
                    loss = criterion(logits, y)
                    val_loss += loss.item() * len(y)
                    val_correct += (logits.argmax(1) == y).sum().item()
                    val_total += len(y)

            train_acc = train_correct / max(train_total, 1)
            val_acc = val_correct / max(val_total, 1)
            avg_val_loss = val_loss / max(val_total, 1)
            scheduler.step(avg_val_loss)

            if epoch % 10 == 0 or epoch == 1:
                logger.info(
                    f"[LSTM] Epoch {epoch}/{self.epochs} | "
                    f"Train Acc={train_acc:.3f} | Val Acc={val_acc:.3f} | "
                    f"Val Loss={avg_val_loss:.4f}"
                )

            if val_acc > best_val_acc:
                best_val_acc = val_acc
                best_state = {k: v.cpu().clone() for k, v in self.model.state_dict().items()}
                patience_counter = 0
            else:
                patience_counter += 1
                if patience_counter >= 15:
                    logger.info(f"[LSTM] Early stopping at epoch {epoch}")
                    break

        if best_state:
            self.model.load_state_dict(best_state)
        self._trained = True
        self.save()

        logger.info(f"[LSTM] Training complete — best val accuracy: {best_val_acc:.3f}")
        return {
            'val_accuracy': best_val_acc,
            'train_accuracy': train_acc,
            'epochs_trained': epoch,
            'input_dim': input_dim,
            'feature_columns': cols,
        }

    def predict(self, df: pd.DataFrame) -> Dict:
        """Predict direction for latest data."""
        if not self._trained or self.model is None:
            return {'direction': 'NEUTRAL', 'confidence': 0.0, 'probabilities': {}}

        features, _ = self._get_features(df)

        # Take last window_size rows
        if len(features) < self.window_size:
            return {'direction': 'NEUTRAL', 'confidence': 0.0, 'probabilities': {}}

        window = features[-self.window_size:]
        window = (window - self.feature_mean) / self.feature_std
        window = np.nan_to_num(window, nan=0.0, posinf=0.0, neginf=0.0)

        x = torch.FloatTensor(window).unsqueeze(0).to(self.device)
        self.model.eval()
        with torch.no_grad():
            probs = self.model.predict_proba(x).cpu().numpy()[0]

        directions = ['SHORT', 'NEUTRAL', 'LONG']
        pred_idx = int(np.argmax(probs))
        confidence = float(probs[pred_idx])

        return {
            'direction': directions[pred_idx],
            'confidence': confidence,
            'probabilities': {d: float(p) for d, p in zip(directions, probs)},
        }

    # ──────────── Persistence ──────────────

    def save(self, name: str = "lstm_predictor"):
        if self.model is None:
            return
        os.makedirs(MODELS_DIR, exist_ok=True)
        path = os.path.join(MODELS_DIR, f"{name}.pt")
        torch.save({
            'model': self.model.state_dict(),
            'feature_mean': self.feature_mean,
            'feature_std': self.feature_std,
            'window_size': self.window_size,
            'hidden_dim': self.hidden_dim,
            'num_layers': self.num_layers,
            'input_dim': self.model.input_norm.normalized_shape[0],
        }, path)
        logger.info(f"[LSTM] Saved to {path}")

    def load(self, name: str = "lstm_predictor") -> bool:
        path = os.path.join(MODELS_DIR, f"{name}.pt")
        if not os.path.exists(path):
            return False
        checkpoint = torch.load(path, map_location=self.device, weights_only=False)
        self.feature_mean = checkpoint['feature_mean']
        self.feature_std = checkpoint['feature_std']
        self.window_size = checkpoint['window_size']
        self.hidden_dim = checkpoint['hidden_dim']
        self.num_layers = checkpoint['num_layers']
        input_dim = checkpoint['input_dim']

        self.model = LSTMPredictor(
            input_dim=input_dim,
            hidden_dim=self.hidden_dim,
            num_layers=self.num_layers,
        ).to(self.device)
        self.model.load_state_dict(checkpoint['model'])
        self.model.eval()
        self._trained = True
        logger.info(f"[LSTM] Loaded from {path}")
        return True
