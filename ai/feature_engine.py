"""
AI Feature Engineering — Extract ML-ready features from OHLCV + indicators.

Converts raw candle data (with technical indicators already added) into
a rich feature matrix suitable for gradient boosting, neural nets, etc.
"""
import numpy as np
import pandas as pd
from typing import Tuple, List, Optional


# ─── Feature columns the ML models expect ────────────────────────────────────
FEATURE_COLS = [
    # Price action (normalized)
    'price_change_1', 'price_change_5', 'price_change_10',
    'high_low_range', 'close_position_in_range',
    'upper_shadow_pct', 'lower_shadow_pct', 'body_pct',
    # Trend
    'ema_fast_dist', 'ema_medium_dist', 'ema_slow_dist',
    'ema_fast_slope', 'ema_medium_slope',
    'ema_alignment',  # +1 bull, -1 bear, 0 mixed
    'trend',
    # Momentum
    'rsi', 'rsi_slope', 'rsi_distance_50',
    'stoch_k', 'stoch_d', 'stoch_cross',
    'macd_hist', 'macd_hist_slope', 'macd_cross_distance',
    # Volatility
    'atr_pct', 'atr_pct_change',
    'bb_width', 'bb_position', 'bb_squeeze',
    'adx', 'adx_slope',
    # Volume
    'volume_ratio', 'volume_trend',
    'obv_slope',
    # Multi-timeframe momentum
    'momentum_1h', 'momentum_4h',
    # Micro-structure
    'consecutive_green', 'consecutive_red',
    'volatility_ratio',  # recent vol vs average vol
]

# Labels
LABEL_COL = 'target'  # +1 = price goes up, -1 = price goes down


def engineer_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Take a DataFrame with OHLCV + indicators (from TechnicalIndicators.add_all_indicators)
    and compute ML-ready features.

    Returns a new DataFrame with feature columns + NaN-dropped.
    """
    f = df.copy()

    # ── Price Action Features ──
    f['high_low_range'] = (f['high'] - f['low']) / f['close'] * 100
    f['close_position_in_range'] = np.where(
        f['high'] != f['low'],
        (f['close'] - f['low']) / (f['high'] - f['low']),
        0.5
    )
    f['upper_shadow_pct'] = (f['high'] - np.maximum(f['open'], f['close'])) / f['close'] * 100
    f['lower_shadow_pct'] = (np.minimum(f['open'], f['close']) - f['low']) / f['close'] * 100
    f['body_pct'] = abs(f['close'] - f['open']) / f['close'] * 100

    # ── Trend Features ──
    for col, name in [('ema_fast', 'ema_fast_dist'), ('ema_medium', 'ema_medium_dist'), ('ema_slow', 'ema_slow_dist')]:
        if col in f.columns:
            f[name] = (f['close'] - f[col]) / f[col] * 100
        else:
            f[name] = 0.0

    f['ema_fast_slope'] = f.get('ema_fast', f['close']).pct_change(3) * 100
    f['ema_medium_slope'] = f.get('ema_medium', f['close']).pct_change(5) * 100

    # EMA alignment: +1 if bullish stack, -1 if bearish, 0 otherwise
    if all(c in f.columns for c in ['ema_fast', 'ema_medium', 'ema_slow']):
        f['ema_alignment'] = np.where(
            (f['ema_fast'] > f['ema_medium']) & (f['ema_medium'] > f['ema_slow']), 1,
            np.where(
                (f['ema_fast'] < f['ema_medium']) & (f['ema_medium'] < f['ema_slow']), -1, 0
            )
        )
    else:
        f['ema_alignment'] = 0

    if 'trend' not in f.columns:
        f['trend'] = 0

    # ── Momentum Features ──
    f['rsi'] = f.get('rsi', pd.Series(50, index=f.index))
    f['rsi_slope'] = f['rsi'].diff(3)
    f['rsi_distance_50'] = f['rsi'] - 50

    f['stoch_k'] = f.get('stoch_k', pd.Series(50, index=f.index))
    f['stoch_d'] = f.get('stoch_d', pd.Series(50, index=f.index))
    f['stoch_cross'] = f['stoch_k'] - f['stoch_d']

    f['macd_hist'] = f.get('macd_hist', pd.Series(0, index=f.index))
    f['macd_hist_slope'] = f['macd_hist'].diff(2)

    macd = f.get('macd', pd.Series(0, index=f.index))
    macd_sig = f.get('macd_signal', pd.Series(0, index=f.index))
    f['macd_cross_distance'] = macd - macd_sig

    # ── Volatility Features ──
    f['atr_pct'] = f.get('atr_pct', pd.Series(1.0, index=f.index))
    f['atr_pct_change'] = f['atr_pct'].pct_change(5)

    f['bb_width'] = f.get('bb_width', pd.Series(0.02, index=f.index))
    f['bb_position'] = f.get('bb_position', pd.Series(0.5, index=f.index))
    f['bb_squeeze'] = (f['bb_width'] < f['bb_width'].rolling(50).quantile(0.2)).astype(float)

    f['adx'] = f.get('adx', pd.Series(25, index=f.index))
    f['adx_slope'] = f['adx'].diff(3)

    # ── Volume Features ──
    f['volume_ratio'] = f.get('volume_ratio', pd.Series(1.0, index=f.index))
    f['volume_trend'] = f['volume_ratio'].rolling(5).mean() - f['volume_ratio'].rolling(20).mean()

    obv = f.get('obv', pd.Series(0, index=f.index))
    f['obv_slope'] = obv.pct_change(5) * 100

    # ── Multi-timeframe Momentum ──
    f['momentum_1h'] = f['close'].pct_change(4) * 100   # 4 × 15m = 1h
    f['momentum_4h'] = f['close'].pct_change(16) * 100  # 16 × 15m = 4h

    # ── Micro-structure ──
    is_green = (f['close'] > f['open']).astype(int)
    is_red = (f['close'] < f['open']).astype(int)

    # Consecutive candle counts
    consec_green = []
    consec_red = []
    cg = cr = 0
    for g, r in zip(is_green, is_red):
        if g:
            cg += 1
            cr = 0
        elif r:
            cr += 1
            cg = 0
        else:
            cg = cr = 0
        consec_green.append(cg)
        consec_red.append(cr)
    f['consecutive_green'] = consec_green
    f['consecutive_red'] = consec_red

    # Volatility ratio: recent 5-bar vol vs 20-bar average
    recent_vol = f['close'].pct_change().abs().rolling(5).mean()
    avg_vol = f['close'].pct_change().abs().rolling(20).mean()
    f['volatility_ratio'] = np.where(avg_vol > 0, recent_vol / avg_vol, 1.0)

    # Ensure price_change columns exist
    for pc in ['price_change_1', 'price_change_5', 'price_change_10']:
        if pc not in f.columns:
            period = int(pc.split('_')[-1])
            f[pc] = f['close'].pct_change(period) * 100

    # ── Select & clean ──
    available = [c for c in FEATURE_COLS if c in f.columns]
    result = f[available].copy()

    # Replace inf with NaN, then fill
    result = result.replace([np.inf, -np.inf], np.nan)
    result = result.fillna(0)

    return result


def create_labels(df: pd.DataFrame, horizon: int = 3, threshold_pct: float = 0.15) -> pd.Series:
    """
    Create classification labels: will price be up or down in `horizon` bars?

    Args:
        df: DataFrame with 'close' column
        horizon: number of bars to look ahead
        threshold_pct: minimum move (%) to count as directional (else = 0)

    Returns:
        Series of labels: +1 (up), -1 (down), 0 (neutral/flat)
    """
    future_return = df['close'].shift(-horizon) / df['close'] - 1
    future_return_pct = future_return * 100

    labels = pd.Series(0, index=df.index, dtype=int)
    labels[future_return_pct > threshold_pct] = 1
    labels[future_return_pct < -threshold_pct] = -1

    return labels


def prepare_training_data(
    df: pd.DataFrame,
    horizon: int = 3,
    threshold_pct: float = 0.15
) -> Tuple[pd.DataFrame, pd.Series]:
    """
    Full pipeline: raw data → features + labels, NaN-dropped.

    Args:
        df: OHLCV DataFrame with indicators added
        horizon: look-ahead bars for label
        threshold_pct: min move for directional label

    Returns:
        (X, y) — feature matrix and label series, aligned and clean
    """
    features = engineer_features(df)
    labels = create_labels(df, horizon=horizon, threshold_pct=threshold_pct)

    # Align indices
    common_idx = features.dropna().index.intersection(labels.dropna().index)
    # Remove last `horizon` rows (no future data for labels)
    if horizon > 0:
        common_idx = common_idx[:-horizon]

    X = features.loc[common_idx]
    y = labels.loc[common_idx]

    # Drop any remaining NaN rows
    mask = X.notna().all(axis=1) & y.notna()
    X = X[mask]
    y = y[mask]

    return X, y
