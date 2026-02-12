"""
Scalper Strategy v3.0 — Mean-Reversion Only Engine
=====================================================
v3.0 is a COMPLETE REWRITE based on empirical research data.

WHAT CHANGED FROM v2.0:
  - REMOVED Momentum mode entirely (proven noise: 45.4% WR, negative PnL)
  - REMOVED signal strength scoring (no correlation with outcomes)
  - REMOVED acceleration-based entries (random walk on 1m)
  - KEPT Mean-Reversion (53.8% WR, +0.017% PnL — real edge)
  - ADDED Bollinger Band confirmation
  - ADDED time-of-day filter
  - ADDED volume exhaustion detection (fading volume = reversal coming)
  - ADDED candle rejection pattern detection
  - CHANGED SL/TP: wide SL (2.5x ATR), tight TP (1.0x ATR)
  - CHANGED max hold: 10min (research: MR resolves in 3-10 candles)

THE EDGE: Price stretched far from VWAP + RSI extreme + volume fading
           + momentum decelerating = high probability snap-back.
"""
import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import Optional, List
from datetime import datetime, timezone

from scalper import scalper_config as cfg


@dataclass
class ScalpSignal:
    """A scalping signal — v3.0 MR only"""
    symbol: str
    side: str           # 'LONG' or 'SHORT'
    strength: float     # 0.0 - 1.0
    entry_price: float
    stop_loss: float
    take_profit: float
    reasons: List[str]
    timestamp: pd.Timestamp
    mode: str = 'MR'   # Always 'MR' in v3.0
    
    @property
    def is_valid(self) -> bool:
        return self.strength >= cfg.MIN_SIGNAL_STRENGTH


# =============================================================================
# INDICATORS — streamlined for MR
# =============================================================================
def add_scalper_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Add indicators for 1m MR scalping — v3.0."""
    df = df.copy()
    
    # --- Core EMAs ---
    df['ema_5'] = df['close'].ewm(span=5, adjust=False).mean()
    df['ema_8'] = df['close'].ewm(span=8, adjust=False).mean()
    df['ema_21'] = df['close'].ewm(span=21, adjust=False).mean()
    
    # EMA spread (regime proxy: tight = ranging)
    df['ema_spread_pct'] = ((df['ema_5'] - df['ema_21']) / df['ema_21']).abs() * 100
    
    # --- RSI-7 ---
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(window=7).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=7).mean()
    rs = gain / loss
    df['rsi'] = 100 - (100 / (1 + rs))
    
    # --- Volume ---
    df['volume_ma'] = df['volume'].rolling(20).mean()
    df['volume_ratio'] = df['volume'] / df['volume_ma']
    df['vol_accel'] = df['volume'] / df['volume'].shift(1).replace(0, np.nan)
    df['vol_accel'] = df['vol_accel'].fillna(1.0)
    
    # --- ATR-7 ---
    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df['atr'] = tr.rolling(7).mean()
    df['atr_pct'] = (df['atr'] / df['close']) * 100
    
    # --- Price Momentum & Deceleration ---
    df['momentum_1'] = df['close'].pct_change() * 100
    df['momentum_3'] = df['close'].pct_change(3) * 100
    df['price_accel'] = df['momentum_1'].abs() - df['momentum_1'].shift(1).abs()
    
    # --- Candle Structure ---
    body = abs(df['close'] - df['open'])
    wick = df['high'] - df['low']
    df['body_ratio'] = body / wick.replace(0, np.nan)
    df['body_ratio'] = df['body_ratio'].fillna(0.5)
    
    # Upper and lower wick ratios (for rejection detection)
    df['upper_wick'] = df['high'] - df[['open', 'close']].max(axis=1)
    df['lower_wick'] = df[['open', 'close']].min(axis=1) - df['low']
    df['upper_wick_ratio'] = df['upper_wick'] / wick.replace(0, np.nan)
    df['lower_wick_ratio'] = df['lower_wick'] / wick.replace(0, np.nan)
    df['upper_wick_ratio'] = df['upper_wick_ratio'].fillna(0)
    df['lower_wick_ratio'] = df['lower_wick_ratio'].fillna(0)
    
    # Candle direction
    df['candle_dir'] = np.sign(df['close'] - df['open'])
    
    # Consecutive candle direction (vectorized)
    is_green = (df['candle_dir'] > 0).astype(int)
    is_red = (df['candle_dir'] < 0).astype(int)
    green_groups = (is_green != is_green.shift()).cumsum()
    red_groups = (is_red != is_red.shift()).cumsum()
    df['consec_green'] = is_green.groupby(green_groups).cumsum()
    df['consec_red'] = is_red.groupby(red_groups).cumsum()
    
    # --- ORDER FLOW ---
    if 'taker_buy_base' in df.columns:
        df['taker_buy_base'] = df['taker_buy_base'].astype(float)
        df['taker_buy_ratio'] = df['taker_buy_base'] / df['volume'].replace(0, np.nan)
        df['taker_buy_ratio'] = df['taker_buy_ratio'].fillna(0.5)
        df['taker_flow_3'] = df['taker_buy_ratio'].rolling(3).mean()
    else:
        df['taker_buy_ratio'] = 0.5
        df['taker_flow_3'] = 0.5
    
    # --- VWAP ---
    typical_price = (df['high'] + df['low'] + df['close']) / 3
    cumvol = df['volume'].cumsum()
    cumtp = (typical_price * df['volume']).cumsum()
    df['vwap'] = cumtp / cumvol.replace(0, np.nan)
    df['vwap_dist'] = ((df['close'] - df['vwap']) / df['vwap']) * 100
    df['vwap_atr_dist'] = (df['close'] - df['vwap']) / df['atr'].replace(0, np.nan)
    df['vwap_atr_dist'] = df['vwap_atr_dist'].fillna(0)
    
    # --- BOLLINGER BANDS (new in v3.0) ---
    df['bb_mid'] = df['close'].rolling(cfg.BB_PERIOD).mean()
    bb_std = df['close'].rolling(cfg.BB_PERIOD).std()
    df['bb_upper'] = df['bb_mid'] + cfg.BB_STD * bb_std
    df['bb_lower'] = df['bb_mid'] - cfg.BB_STD * bb_std
    # %B: 0 = at lower band, 1 = at upper band, <0 or >1 = outside
    bb_width = df['bb_upper'] - df['bb_lower']
    df['bb_pct_b'] = (df['close'] - df['bb_lower']) / bb_width.replace(0, np.nan)
    df['bb_pct_b'] = df['bb_pct_b'].fillna(0.5)
    # Bandwidth (volatility measure)
    df['bb_bandwidth'] = (bb_width / df['bb_mid']) * 100
    
    # --- ADX for regime detection ---
    df['adx'] = _calc_adx(df, period=10)
    
    return df


def _calc_adx(df: pd.DataFrame, period: int = 10) -> pd.Series:
    """Calculate ADX for regime detection (short period for 1m)."""
    plus_dm = df['high'].diff()
    minus_dm = -df['low'].diff()
    
    plus_dm = plus_dm.where((plus_dm > minus_dm) & (plus_dm > 0), 0)
    minus_dm = minus_dm.where((minus_dm > plus_dm) & (minus_dm > 0), 0)
    
    high_low = df['high'] - df['low']
    high_close = np.abs(df['high'] - df['close'].shift())
    low_close = np.abs(df['low'] - df['close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    
    atr = tr.rolling(period).mean()
    plus_di = 100 * (plus_dm.rolling(period).mean() / atr.replace(0, np.nan))
    minus_di = 100 * (minus_dm.rolling(period).mean() / atr.replace(0, np.nan))
    
    dx = 100 * np.abs(plus_di - minus_di) / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.rolling(period).mean()
    return adx.fillna(20)


def add_5m_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Add indicators to 5m confirmation data."""
    df = df.copy()
    
    df['ema_9'] = df['close'].ewm(span=9, adjust=False).mean()
    df['ema_21'] = df['close'].ewm(span=21, adjust=False).mean()
    df['ema_50'] = df['close'].ewm(span=50, adjust=False).mean()
    
    df['trend_5m'] = 0
    df.loc[(df['ema_9'] > df['ema_21']) & (df['ema_21'] > df['ema_50']), 'trend_5m'] = 1
    df.loc[(df['ema_9'] < df['ema_21']) & (df['ema_21'] < df['ema_50']), 'trend_5m'] = -1
    
    # RSI 14 on 5m
    delta = df['close'].diff()
    gain = delta.where(delta > 0, 0).rolling(window=14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
    rs = gain / loss
    df['rsi_5m'] = 100 - (100 / (1 + rs))
    
    # Volume
    df['volume_ma_5m'] = df['volume'].rolling(20).mean()
    df['volume_ratio_5m'] = df['volume'] / df['volume_ma_5m']
    
    # 5m VWAP
    typical_price = (df['high'] + df['low'] + df['close']) / 3
    cumvol = df['volume'].cumsum()
    cumtp = (typical_price * df['volume']).cumsum()
    df['vwap_5m'] = cumtp / cumvol.replace(0, np.nan)
    
    return df


# =============================================================================
# SIGNAL GENERATION — MEAN-REVERSION ONLY (v3.0)
# =============================================================================
def generate_scalp_signal(
    df_1m: pd.DataFrame,
    df_5m: pd.DataFrame,
    symbol: str
) -> Optional[ScalpSignal]:
    """
    v3.0 MR-only signal engine.
    
    Step 1: Time-of-day filter (skip bad hours)
    Step 2: Regime check (must be ranging — ADX < 22)
    Step 3: Mean-reversion signal (VWAP + RSI + BB + candle structure)
    Step 4: Order flow + 5m confirmation
    Step 5: ATR-adaptive SL/TP (wide SL, tight TP)
    """
    if len(df_1m) < 30 or len(df_5m) < 20:
        return None
    
    latest = df_1m.iloc[-1]
    prev = df_1m.iloc[-2]
    latest_5m = df_5m.iloc[-1]
    
    entry_price = latest['close']
    timestamp = df_1m.index[-1]
    atr = latest.get('atr', 0)
    atr_pct = latest.get('atr_pct', 0.1)
    
    if pd.isna(atr) or atr <= 0:
        atr = entry_price * 0.002
        atr_pct = 0.2
    
    # =========================================================================
    # STEP 1: TIME-OF-DAY FILTER
    # =========================================================================
    if cfg.TIME_FILTER_ENABLED:
        try:
            current_hour = timestamp.hour
        except:
            current_hour = datetime.now(timezone.utc).hour
        
        if current_hour in cfg.BAD_HOURS:
            return None  # Skip known bad hours entirely
    
    # =========================================================================
    # STEP 2: REGIME CHECK — MR only works in ranging markets
    # =========================================================================
    adx = latest.get('adx', 20)
    ema_spread = latest.get('ema_spread_pct', 0.05)
    if pd.isna(adx):
        adx = 20
    if pd.isna(ema_spread):
        ema_spread = 0.05
    
    # Hard reject: market is trending strongly
    if adx > cfg.ADX_STRONG_TREND:
        return None
    
    # Soft reject: market is trending (ADX above MR threshold)
    if adx > cfg.ADX_MAX_FOR_MR:
        return None  # In v3.0 we're strict — MR only in ranging
    
    # Additional ranging confirmation via EMA spread
    is_tight_range = ema_spread < cfg.EMA_SPREAD_RANGING
    
    # =========================================================================
    # STEP 3: MEAN-REVERSION SIGNAL
    # =========================================================================
    mr = _mean_reversion_signal(df_1m, latest, prev, symbol, atr, atr_pct, is_tight_range)
    
    if mr is None:
        return None
    
    score = mr['score']
    side = mr['side']
    reasons = mr['reasons']
    
    # =========================================================================
    # STEP 4: ORDER FLOW + 5M CONFIRMATION
    # =========================================================================
    
    # --- Order Flow ---
    # For MR: we want to see the OPPOSING flow exhausting
    # If longing (fading a drop): buyers starting to show up OR sellers fading
    # If shorting (fading a rally): sellers showing up OR buyers fading
    taker_flow = latest.get('taker_flow_3', 0.5)
    if pd.isna(taker_flow):
        taker_flow = 0.5
    
    if side == 'LONG':
        # We're fading a drop — look for buy flow emerging
        if taker_flow >= cfg.MIN_TAKER_IMBALANCE:
            score += 0.08
            reasons.append(f"Flow buy {taker_flow:.0%}")
        elif taker_flow < 0.40:
            # Heavy selling still — too early to fade
            score *= 0.70
    elif side == 'SHORT':
        sell_flow = 1.0 - taker_flow
        if sell_flow >= cfg.MIN_TAKER_IMBALANCE:
            score += 0.08
            reasons.append(f"Flow sell {sell_flow:.0%}")
        elif sell_flow < 0.40:
            score *= 0.70
    
    # --- 5M RSI Confirmation ---
    # For MR: 5m RSI extreme helps confirm exhaustion on higher timeframe
    rsi_5m = latest_5m.get('rsi_5m', 50)
    if pd.isna(rsi_5m):
        rsi_5m = 50
    
    if side == 'LONG' and rsi_5m < cfg.FIVEM_RSI_OVERSOLD:
        score += 0.10
        reasons.append(f"5m RSI {rsi_5m:.0f}")
    elif side == 'SHORT' and rsi_5m > cfg.FIVEM_RSI_OVERBOUGHT:
        score += 0.10
        reasons.append(f"5m RSI {rsi_5m:.0f}")
    
    # --- Time-of-day BOOST (good hours) ---
    if cfg.TIME_FILTER_ENABLED:
        try:
            current_hour = timestamp.hour
        except:
            current_hour = datetime.now(timezone.utc).hour
        if current_hour in cfg.GOOD_HOURS:
            score += 0.05
            reasons.append(f"GoodHr({current_hour})")
    
    # --- Exhaustion Filter ---
    rsi = latest.get('rsi', 50)
    if pd.isna(rsi):
        rsi = 50
    if side == 'LONG' and rsi > cfg.RSI_EXHAUSTION_LONG:
        return None
    if side == 'SHORT' and rsi < cfg.RSI_EXHAUSTION_SHORT:
        return None
    
    # --- Consecutive Candle Check ---
    # For MR: many consecutive candles in ONE direction = good setup
    # (price extended too far = reversion likely)
    consec_green = latest.get('consec_green', 0)
    consec_red = latest.get('consec_red', 0)
    if side == 'SHORT' and consec_green >= 4:
        score += 0.05  # Long run of green = overbought, good for short MR
        reasons.append(f"ConsG{int(consec_green)}")
    elif side == 'LONG' and consec_red >= 4:
        score += 0.05  # Long run of red = oversold, good for long MR
        reasons.append(f"ConsR{int(consec_red)}")
    
    # =========================================================================
    # STEP 5: ATR-ADAPTIVE SL/TP (wide SL, tight TP)
    # =========================================================================
    final_score = min(1.0, score)
    if final_score < cfg.MIN_SIGNAL_STRENGTH:
        return None
    
    # Volatile coin adjustment
    is_volatile = any(v in symbol for v in cfg.VOLATILE_COINS)
    atr_mult = cfg.VOLATILE_ATR_BOOST if is_volatile else 1.0
    
    sl_distance = atr * cfg.ATR_SL_MULTIPLIER * atr_mult
    tp_distance = atr * cfg.ATR_TP_MULTIPLIER * atr_mult
    
    # Enforce SL floors/caps
    sl_pct = (sl_distance / entry_price) * 100
    sl_pct = max(cfg.MIN_SL_PCT, min(cfg.MAX_SL_PCT, sl_pct))
    sl_distance = entry_price * (sl_pct / 100)
    
    # Enforce TP floors/caps
    tp_pct = (tp_distance / entry_price) * 100
    tp_pct = max(cfg.MIN_TP_PCT, min(cfg.MAX_TP_PCT, tp_pct))
    tp_distance = entry_price * (tp_pct / 100)
    
    # For MR: we DON'T enforce minimum R:R ratio
    # Research shows tight TP with high WR is the edge
    # TP < SL is expected and correct for this strategy
    
    if side == 'LONG':
        sl = entry_price - sl_distance
        tp = entry_price + tp_distance
    else:
        sl = entry_price + sl_distance
        tp = entry_price - tp_distance
    
    return ScalpSignal(
        symbol=symbol,
        side=side,
        strength=final_score,
        entry_price=entry_price,
        stop_loss=sl,
        take_profit=tp,
        reasons=reasons,
        timestamp=timestamp,
        mode='MR'
    )


# =============================================================================
# MEAN-REVERSION SIGNAL (the ONLY signal mode in v3.0)
# =============================================================================
def _mean_reversion_signal(df_1m, latest, prev, symbol, atr, atr_pct, is_tight_range):
    """
    Mean-reversion signal — the proven edge.
    
    Research-backed conditions:
    1. Price stretched from VWAP (>1.2 ATR) — REQUIRED
    2. RSI extreme (< 28 or > 72) — REQUIRED
    3. Bollinger Band breach — STRONG confirmation
    4. Volume fading (exhaustion) — confirmation
    5. Momentum decelerating — confirmation
    6. Candle rejection pattern — confirmation
    
    Scoring: each layer adds to confidence. Need multiple confirmations.
    """
    score = 0.0
    side = None
    reasons = []
    
    # =====================================================
    # GATE 1: VWAP DEVIATION (REQUIRED)
    # =====================================================
    vwap_atr_dist = latest.get('vwap_atr_dist', 0)
    if pd.isna(vwap_atr_dist):
        return None
    
    abs_dist = abs(vwap_atr_dist)
    
    if abs_dist < cfg.VWAP_DEVIATION_ENTRY:
        return None  # Not stretched enough
    
    if vwap_atr_dist > cfg.VWAP_DEVIATION_ENTRY:
        side = 'SHORT'  # Price above VWAP → fade short
        # Score scales with deviation
        vwap_score = min(0.25, (abs_dist - 1.0) * 0.12)
        score += vwap_score
        reasons.append(f"VWAP+{abs_dist:.1f}ATR")
    elif vwap_atr_dist < -cfg.VWAP_DEVIATION_ENTRY:
        side = 'LONG'   # Price below VWAP → fade long
        vwap_score = min(0.25, (abs_dist - 1.0) * 0.12)
        score += vwap_score
        reasons.append(f"VWAP-{abs_dist:.1f}ATR")
    
    if side is None:
        return None
    
    # Bonus for strong deviation
    if abs_dist >= cfg.VWAP_DEVIATION_STRONG:
        score += 0.08
        reasons.append("VWAP-strong")
    
    # =====================================================
    # GATE 2: RSI EXTREME (REQUIRED)
    # =====================================================
    rsi = latest.get('rsi', 50)
    if pd.isna(rsi):
        rsi = 50
    
    rsi_pass = False
    if side == 'LONG' and rsi <= cfg.RSI_MR_OVERSOLD:
        rsi_pass = True
        score += 0.20
        reasons.append(f"RSI{rsi:.0f}")
        if rsi <= cfg.RSI_MR_EXTREME_LOW:
            score += 0.08
            reasons.append("RSI-extreme")
    elif side == 'SHORT' and rsi >= cfg.RSI_MR_OVERBOUGHT:
        rsi_pass = True
        score += 0.20
        reasons.append(f"RSI{rsi:.0f}")
        if rsi >= cfg.RSI_MR_EXTREME_HIGH:
            score += 0.08
            reasons.append("RSI-extreme")
    
    if not rsi_pass:
        # RSI not extreme enough — no MR signal
        return None
    
    # =====================================================
    # LAYER 3: BOLLINGER BAND (strong confirmation)
    # =====================================================
    bb_pct_b = latest.get('bb_pct_b', 0.5)
    if not pd.isna(bb_pct_b):
        if side == 'LONG' and bb_pct_b < 0.0:
            # Below lower BB — very stretched
            score += 0.15
            reasons.append(f"BB<0({bb_pct_b:.2f})")
        elif side == 'LONG' and bb_pct_b < 0.10:
            # Near lower BB
            score += 0.08
        elif side == 'SHORT' and bb_pct_b > 1.0:
            # Above upper BB — very stretched
            score += 0.15
            reasons.append(f"BB>1({bb_pct_b:.2f})")
        elif side == 'SHORT' and bb_pct_b > 0.90:
            # Near upper BB
            score += 0.08
    
    # =====================================================
    # LAYER 4: VOLUME EXHAUSTION
    # =====================================================
    vol_ratio = latest.get('volume_ratio', 1.0)
    vol_accel = latest.get('vol_accel', 1.0)
    if pd.isna(vol_ratio):
        vol_ratio = 1.0
    if pd.isna(vol_accel):
        vol_accel = 1.0
    
    if vol_ratio < cfg.MR_VOLUME_FADE_MAX:
        # Volume fading — exhaustion
        score += 0.10
        reasons.append(f"VolFade{vol_ratio:.1f}")
    elif vol_ratio > cfg.MR_VOLUME_SPIKE_REJECT:
        # High volume AT extreme — could be breakout, not reversion
        # Penalize but don't reject (could still revert with other confirmations)
        score *= 0.60
        reasons.append("VolSpike(penalty)")
    
    if vol_accel < 0.85:
        # Volume DECELERATING — sellers/buyers running out of steam
        score += 0.05
    
    # =====================================================
    # LAYER 5: MOMENTUM DECELERATION
    # =====================================================
    price_accel = latest.get('price_accel', 0)
    mom_1 = latest.get('momentum_1', 0)
    if not pd.isna(price_accel) and not pd.isna(mom_1):
        if price_accel < 0:
            # Momentum decelerating — the move is slowing down
            score += 0.08
            reasons.append("MomFade")
        elif price_accel > 0.05:
            # Still accelerating — maybe too early to fade
            score *= 0.75
    
    # =====================================================
    # LAYER 6: CANDLE REJECTION PATTERN
    # =====================================================
    body_ratio = latest.get('body_ratio', 0.5)
    candle_dir = latest.get('candle_dir', 0)
    upper_wick_r = latest.get('upper_wick_ratio', 0)
    lower_wick_r = latest.get('lower_wick_ratio', 0)
    
    if pd.isna(body_ratio):
        body_ratio = 0.5
    if pd.isna(candle_dir):
        candle_dir = 0
    if pd.isna(upper_wick_r):
        upper_wick_r = 0
    if pd.isna(lower_wick_r):
        lower_wick_r = 0
    
    # Look for rejection candle (wick pointing in direction of overextension)
    if side == 'LONG':
        # For long MR: long lower wick = sellers rejected
        if lower_wick_r >= cfg.MR_REJECTION_WICK_MIN:
            score += 0.10
            reasons.append("Rejection")
        # Or doji/hammer at bottom
        elif body_ratio <= cfg.MR_DOJI_MAX_BODY:
            score += 0.05
            reasons.append("Doji")
        # Best: candle reversed (closing green after red run)
        if candle_dir > 0:
            score += 0.05
    elif side == 'SHORT':
        # For short MR: long upper wick = buyers rejected
        if upper_wick_r >= cfg.MR_REJECTION_WICK_MIN:
            score += 0.10
            reasons.append("Rejection")
        elif body_ratio <= cfg.MR_DOJI_MAX_BODY:
            score += 0.05
            reasons.append("Doji")
        if candle_dir < 0:
            score += 0.05
    
    # =====================================================
    # BONUS: TIGHT RANGE (EMA convergence = more mean-reverting)
    # =====================================================
    if is_tight_range:
        score += 0.05
    
    return {'side': side, 'score': score, 'reasons': reasons, 'mode': 'MR'}
