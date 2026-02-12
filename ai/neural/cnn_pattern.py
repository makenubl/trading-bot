"""
1D-CNN Candlestick Pattern Recogniser.

Detects short-term price patterns from raw OHLCV sequences using
multi-scale 1D convolutions (inspired by InceptionNet / multi-kernel CNNs).

Architecture:
  - Multi-kernel 1D convolutions (kernel sizes 3, 5, 7, 11)
  - Batch normalisation + residual connections
  - Global average pooling
  - FC head → 3-class softmax (UP / DOWN / NEUTRAL)

Designed to capture candlestick formations, micro-structure patterns,
and order-flow signatures at different temporal scales.
"""
import os
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.optim as optim
from torch.utils.data import Dataset, DataLoader
from typing import Dict, Optional, List

from utils.logger import get_logger

logger = get_logger(__name__)

MODELS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "ai_models")


# ─────────────────────────── Dataset ─────────────────────────────────────────

class CandlePatternDataset(Dataset):
    """Window-based dataset with channels = features."""

    def __init__(self, features: np.ndarray, labels: np.ndarray, window: int = 30):
        self.window = window
        self.features = features.astype(np.float32)
        self.labels = labels.astype(np.int64)

    def __len__(self):
        return max(0, len(self.features) - self.window)

    def __getitem__(self, idx):
        # Shape: (channels=n_features, seq_len=window)
        x = self.features[idx:idx + self.window].T  # Transpose: (features, time)
        y = self.labels[idx + self.window - 1]
        return torch.from_numpy(x.copy()), torch.tensor(y)


# ─────────────────────────── Multi-Scale Conv Block ──────────────────────────

class InceptionBlock(nn.Module):
    """Multi-kernel convolution block (Inception-style for 1D time series)."""

    def __init__(self, in_channels: int, out_channels: int):
        super().__init__()
        n = out_channels // 4

        self.branch3 = nn.Sequential(
            nn.Conv1d(in_channels, n, kernel_size=3, padding=1),
            nn.BatchNorm1d(n),
            nn.ReLU(),
        )
        self.branch5 = nn.Sequential(
            nn.Conv1d(in_channels, n, kernel_size=5, padding=2),
            nn.BatchNorm1d(n),
            nn.ReLU(),
        )
        self.branch7 = nn.Sequential(
            nn.Conv1d(in_channels, n, kernel_size=7, padding=3),
            nn.BatchNorm1d(n),
            nn.ReLU(),
        )
        self.branch11 = nn.Sequential(
            nn.Conv1d(in_channels, out_channels - 3 * n, kernel_size=11, padding=5),
            nn.BatchNorm1d(out_channels - 3 * n),
            nn.ReLU(),
        )

    def forward(self, x):
        return torch.cat([
            self.branch3(x),
            self.branch5(x),
            self.branch7(x),
            self.branch11(x),
        ], dim=1)


# ─────────────────────────── CNN Model ───────────────────────────────────────

class CNNPatternRecogniser(nn.Module):
    """
    Multi-scale 1D-CNN for candlestick pattern recognition.
    
    Input:  (batch, channels=n_features, seq_len=window)
    Output: (batch, 3)  → logits for DOWN / NEUTRAL / UP
    """

    def __init__(self, input_channels: int, num_classes: int = 3, base_filters: int = 64):
        super().__init__()

        # Input projection
        self.input_conv = nn.Sequential(
            nn.Conv1d(input_channels, base_filters, kernel_size=1),
            nn.BatchNorm1d(base_filters),
            nn.ReLU(),
        )

        # Multi-scale blocks
        self.block1 = InceptionBlock(base_filters, base_filters * 2)
        self.block2 = InceptionBlock(base_filters * 2, base_filters * 2)

        # Residual projection
        self.residual = nn.Conv1d(base_filters, base_filters * 2, kernel_size=1)

        # Global average pooling is applied in forward()

        # Classifier
        self.classifier = nn.Sequential(
            nn.Linear(base_filters * 2, base_filters),
            nn.ReLU(),
            nn.Dropout(0.3),
            nn.Linear(base_filters, num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, channels, seq_len)
        h = self.input_conv(x)
        residual = self.residual(h)

        h = self.block1(h)
        h = h + residual  # Residual connection
        h = self.block2(h)

        # Global average pooling
        h = h.mean(dim=-1)  # (batch, filters)

        return self.classifier(h)

    def predict_proba(self, x: torch.Tensor) -> torch.Tensor:
        return torch.softmax(self.forward(x), dim=-1)


# ─────────────────────────── Trainer ─────────────────────────────────────────

class CNNPatternPredictor:
    """
    High-level CNN pattern prediction with training and inference.
    
    Features: raw OHLCV + candlestick micro-structure metrics.
    """

    FEATURE_COLS = [
        'open', 'high', 'low', 'close', 'volume',
        'rsi', 'macd_hist', 'bb_position', 'atr_pct',
        'adx', 'volume_ratio', 'stoch_k', 'stoch_d',
        'price_change_1', 'price_change_5',
    ]

    def __init__(
        self,
        window_size: int = 30,
        lr: float = 1e-3,
        batch_size: int = 64,
        epochs: int = 50,
        horizon: int = 3,
        threshold_pct: float = 0.15,
    ):
        self.window_size = window_size
        self.lr = lr
        self.batch_size = batch_size
        self.epochs = epochs
        self.horizon = horizon
        self.threshold_pct = threshold_pct

        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.model: Optional[CNNPatternRecogniser] = None
        self.feature_mean: Optional[np.ndarray] = None
        self.feature_std: Optional[np.ndarray] = None
        self._trained = False

    def _get_features(self, df: pd.DataFrame):
        cols = [c for c in self.FEATURE_COLS if c in df.columns]
        data = df[cols].values.astype(np.float32)
        data = np.nan_to_num(data, nan=0.0, posinf=0.0, neginf=0.0)
        return data, cols

    def _create_labels(self, df: pd.DataFrame) -> np.ndarray:
        close = df['close'].values
        future_ret = np.zeros(len(close), dtype=np.float32)
        for i in range(len(close) - self.horizon):
            future_ret[i] = (close[i + self.horizon] - close[i]) / close[i] * 100
        labels = np.ones(len(close), dtype=np.int64)
        labels[future_ret > self.threshold_pct] = 2
        labels[future_ret < -self.threshold_pct] = 0
        return labels

    def train(self, df: pd.DataFrame) -> Dict:
        logger.info("[CNN] Preparing data...")
        features, cols = self._get_features(df)
        labels = self._create_labels(df)
        input_channels = features.shape[1]

        split = int(len(features) * 0.8)
        train_feat, val_feat = features[:split], features[split:]
        train_labels, val_labels = labels[:split], labels[split:]

        self.feature_mean = train_feat.mean(axis=0)
        self.feature_std = train_feat.std(axis=0)
        self.feature_std[self.feature_std < 1e-8] = 1.0
        train_feat = (train_feat - self.feature_mean) / self.feature_std
        val_feat = (val_feat - self.feature_mean) / self.feature_std

        train_ds = CandlePatternDataset(train_feat, train_labels, self.window_size)
        val_ds = CandlePatternDataset(val_feat, val_labels, self.window_size)
        train_loader = DataLoader(train_ds, batch_size=self.batch_size, shuffle=True)
        val_loader = DataLoader(val_ds, batch_size=self.batch_size)

        self.model = CNNPatternRecogniser(input_channels=input_channels).to(self.device)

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

        logger.info(f"[CNN] Training: {len(train_ds)} samples, {input_channels} channels")

        for epoch in range(1, self.epochs + 1):
            self.model.train()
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
                train_correct += (logits.argmax(1) == y).sum().item()
                train_total += len(y)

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

            val_acc = val_correct / max(val_total, 1)
            scheduler.step(val_loss / max(val_total, 1))

            if epoch % 10 == 0 or epoch == 1:
                logger.info(
                    f"[CNN] Epoch {epoch}/{self.epochs} | "
                    f"Train Acc={train_correct/max(train_total,1):.3f} | Val Acc={val_acc:.3f}"
                )

            if val_acc > best_val_acc:
                best_val_acc = val_acc
                best_state = {k: v.cpu().clone() for k, v in self.model.state_dict().items()}
                patience_counter = 0
            else:
                patience_counter += 1
                if patience_counter >= 15:
                    logger.info(f"[CNN] Early stopping at epoch {epoch}")
                    break

        if best_state:
            self.model.load_state_dict(best_state)
        self._trained = True
        self.save()
        logger.info(f"[CNN] Training complete — best val accuracy: {best_val_acc:.3f}")
        return {'val_accuracy': best_val_acc, 'epochs_trained': epoch, 'input_channels': input_channels}

    def predict(self, df: pd.DataFrame) -> Dict:
        if not self._trained or self.model is None:
            return {'direction': 'NEUTRAL', 'confidence': 0.0, 'probabilities': {}}

        features, _ = self._get_features(df)
        if len(features) < self.window_size:
            return {'direction': 'NEUTRAL', 'confidence': 0.0, 'probabilities': {}}

        window = features[-self.window_size:]
        window = (window - self.feature_mean) / self.feature_std
        window = np.nan_to_num(window, nan=0.0, posinf=0.0, neginf=0.0)

        # Shape: (1, channels, seq_len)
        x = torch.FloatTensor(window.T).unsqueeze(0).to(self.device)
        self.model.eval()
        with torch.no_grad():
            probs = self.model.predict_proba(x).cpu().numpy()[0]

        directions = ['SHORT', 'NEUTRAL', 'LONG']
        pred_idx = int(np.argmax(probs))
        return {
            'direction': directions[pred_idx],
            'confidence': float(probs[pred_idx]),
            'probabilities': {d: float(p) for d, p in zip(directions, probs)},
        }

    def save(self, name: str = "cnn_pattern"):
        if self.model is None:
            return
        os.makedirs(MODELS_DIR, exist_ok=True)
        path = os.path.join(MODELS_DIR, f"{name}.pt")
        torch.save({
            'model': self.model.state_dict(),
            'feature_mean': self.feature_mean,
            'feature_std': self.feature_std,
            'window_size': self.window_size,
            'input_channels': self.model.input_conv[0].in_channels,
        }, path)

    def load(self, name: str = "cnn_pattern") -> bool:
        path = os.path.join(MODELS_DIR, f"{name}.pt")
        if not os.path.exists(path):
            return False
        checkpoint = torch.load(path, map_location=self.device, weights_only=False)
        self.feature_mean = checkpoint['feature_mean']
        self.feature_std = checkpoint['feature_std']
        self.window_size = checkpoint['window_size']
        self.model = CNNPatternRecogniser(
            input_channels=checkpoint['input_channels']
        ).to(self.device)
        self.model.load_state_dict(checkpoint['model'])
        self.model.eval()
        self._trained = True
        return True
