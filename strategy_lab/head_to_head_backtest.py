#!/usr/bin/env python3
"""
Head-to-Head Backtest: multifactor_v3 (current bot) vs v4 momentum-short (proven)
==================================================================================
Same data, same fees, same period, same position sizing.
This tells us definitively which strategy to deploy.
"""
from __future__ import annotations
import sys, os, json, math
from pathlib import Path
from typing import Dict, List, Tuple, Optional
from collections import defaultdict

import numpy as np
import pandas as pd
import ta

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ─── Data loading (reuse cached 15m parquet from backtest_cache) ───
CACHE_DIR = ROOT / "backtest_cache"

# v4 universe
V4_SYMBOLS = ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]

# Periods (same as v4 test report)
IS_START  = "2025-08-01"
IS_END    = "2025-11-30 23:45"
OOS_START = "2025-12-01"
OOS_END   = "2026-02-08 00:00"

# Cost model
FEE  = 0.0004   # 0.04% per side
SLIP = 0.0003   # 0.03% slippage per side
ALLOC = 2.0     # position fraction (2x = 200% of 10% slice)
MAX_HOLD = 96   # bars

# Bad hours (v4 profile)
BAD_HOURS = {0, 3, 4, 8, 9, 10, 14, 18, 20, 21}


def load_15m(symbol: str) -> Optional[pd.DataFrame]:
    files = sorted(CACHE_DIR.glob(f"{symbol}_15m_*.parquet"))
    if not files:
        return None
    df = pd.read_parquet(files[0])
    if "open_time" in df.columns:
        df["open_time"] = pd.to_datetime(df["open_time"], utc=True, errors="coerce")
        df = df.set_index("open_time")
    elif isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    df = df[["open", "high", "low", "close", "volume"]].dropna().sort_index()
    return df


def add_v4_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Minimal indicators for momentum-short signal."""
    d = df.copy()
    d["ema50"] = d["close"].ewm(span=50, adjust=False).mean()
    d["ret12"] = d["close"].pct_change(12)
    d["vol_z"] = (
        (d["volume"] - d["volume"].rolling(50).mean())
        / d["volume"].rolling(50).std().replace(0, pd.NA)
    )
    pc = d["close"].shift(1)
    tr = pd.concat([
        (d["high"] - d["low"]).abs(),
        (d["high"] - pc).abs(),
        (d["low"] - pc).abs(),
    ], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
    d = d.replace([np.inf, -np.inf], np.nan).dropna()
    return d


def add_multifactor_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Full indicator set matching the multifactor_v3 strategy."""
    d = df.copy()
    # EMAs
    d['ema_fast'] = ta.trend.ema_indicator(d['close'], window=9)
    d['ema_medium'] = ta.trend.ema_indicator(d['close'], window=21)
    d['ema_slow'] = ta.trend.ema_indicator(d['close'], window=50)
    # RSI
    d['rsi'] = ta.momentum.rsi(d['close'], window=14)
    # MACD
    d['macd'] = ta.trend.macd(d['close'], window_fast=12, window_slow=26)
    d['macd_signal'] = ta.trend.macd_signal(d['close'], window_fast=12, window_slow=26, window_sign=9)
    d['macd_hist'] = ta.trend.macd_diff(d['close'], window_fast=12, window_slow=26, window_sign=9)
    # Bollinger Bands
    bb = ta.volatility.BollingerBands(d['close'], window=20, window_dev=2.0)
    d['bb_upper'] = bb.bollinger_hband()
    d['bb_lower'] = bb.bollinger_lband()
    d['bb_middle'] = bb.bollinger_mavg()
    d['bb_width'] = (d['bb_upper'] - d['bb_lower']) / d['bb_middle']
    d['bb_position'] = (d['close'] - d['bb_lower']) / (d['bb_upper'] - d['bb_lower'])
    # ATR
    d['atr'] = ta.volatility.average_true_range(d['high'], d['low'], d['close'], window=14)
    d['atr_pct'] = d['atr'] / d['close'] * 100
    # ADX
    d['adx'] = ta.trend.adx(d['high'], d['low'], d['close'], window=14)
    # Stochastic
    stoch = ta.momentum.StochasticOscillator(d['high'], d['low'], d['close'], window=14, smooth_window=3)
    d['stoch_k'] = stoch.stoch()
    d['stoch_d'] = stoch.stoch_signal()
    # Volume
    d['volume_ma'] = d['volume'].rolling(window=20).mean()
    d['volume_ratio'] = d['volume'] / d['volume_ma']
    # OBV
    d['obv'] = ta.volume.on_balance_volume(d['close'], d['volume'])
    d['obv_ema'] = d['obv'].ewm(span=20).mean()
    # Trend
    d['trend'] = np.where(
        (d['ema_fast'] > d['ema_medium']) & (d['ema_medium'] > d['ema_slow']), 1,
        np.where(
            (d['ema_fast'] < d['ema_medium']) & (d['ema_medium'] < d['ema_slow']), -1, 0
        )
    )
    d = d.replace([np.inf, -np.inf], np.nan).dropna()
    return d


# ─── Strategy A: v4 Momentum-Short (proven) ───
def v4_signal(row) -> int:
    """Returns -1 for short, 0 for no signal."""
    ret12 = float(row["ret12"])
    vol_z = float(row["vol_z"])
    close = float(row["close"])
    ema50 = float(row["ema50"])
    if not (math.isfinite(ret12) and math.isfinite(vol_z)):
        return 0
    if ret12 <= -0.012 and vol_z >= 0.8 and close < ema50:
        return -1
    return 0


# ─── Strategy B: multifactor_v3 (current bot, simplified for backtest) ───
def multifactor_signal(df: pd.DataFrame, idx: int, symbol: str) -> Tuple[int, float, float]:
    """
    Replicate the multifactor_v3 signal logic from strategies/strategy.py.
    Returns (direction, strength, sl_pct).
    direction: 1=LONG, -1=SHORT, 0=NEUTRAL
    """
    if idx < 50:
        return 0, 0.0, 0.008

    latest = df.iloc[idx]
    prev = df.iloc[idx - 1]
    window = df.iloc[max(0, idx-200):idx+1]

    rsi = latest['rsi']
    if math.isnan(rsi) or rsi == 0 or rsi == 100:
        return 0, 0.0, 0.008

    volume_ratio = latest.get('volume_ratio', 1.0)
    if math.isnan(volume_ratio):
        volume_ratio = 1.0

    long_score = 0.0
    short_score = 0.0
    confirmations_long = 0
    confirmations_short = 0

    # 1. MOMENTUM (4 bars = 1h on 15m)
    if idx >= 4:
        price_1h_ago = df.iloc[idx - 4]['close']
        pch = ((latest['close'] - price_1h_ago) / price_1h_ago) * 100
        if abs(pch) > 3.0:
            if pch > 0: long_score += 0.35; confirmations_long += 1
            else: short_score += 0.35; confirmations_short += 1
        elif abs(pch) > 1.5:
            if pch > 0: long_score += 0.20; confirmations_long += 1
            else: short_score += 0.20; confirmations_short += 1
        elif abs(pch) > 0.5:
            if pch > 0: long_score += 0.10
            else: short_score += 0.10

    # 2. TREND
    trend = latest['trend']
    if trend == 1: long_score += 0.25; confirmations_long += 1
    elif trend == -1: short_score += 0.25; confirmations_short += 1
    if latest['close'] > latest['ema_fast'] > latest['ema_medium']: long_score += 0.05
    elif latest['close'] < latest['ema_fast'] < latest['ema_medium']: short_score += 0.05

    # 3. RSI (with v4.0 thresholds: 35/65)
    RSI_OB = 65
    RSI_OS = 35
    if rsi < RSI_OS: long_score += 0.15; confirmations_long += 1
    elif rsi > RSI_OB: short_score += 0.15; confirmations_short += 1

    # RSI divergence from price
    if latest['close'] > prev['close'] and latest['rsi'] < prev['rsi']: short_score += 0.05
    elif latest['close'] < prev['close'] and latest['rsi'] > prev['rsi']: long_score += 0.05

    # 4. MACD
    macd_hist = latest['macd_hist']
    prev_macd_hist = prev['macd_hist']
    if not math.isnan(macd_hist) and not math.isnan(prev_macd_hist):
        if macd_hist > 0 and macd_hist > prev_macd_hist: long_score += 0.10; confirmations_long += 1
        elif macd_hist < 0 and macd_hist < prev_macd_hist: short_score += 0.10; confirmations_short += 1
    if not math.isnan(prev['macd']) and not math.isnan(latest['macd']):
        if prev['macd'] < prev['macd_signal'] and latest['macd'] > latest['macd_signal']: long_score += 0.10
        elif prev['macd'] > prev['macd_signal'] and latest['macd'] < latest['macd_signal']: short_score += 0.10

    # 5. BOLLINGER BANDS
    bb_position = latest['bb_position']
    if not math.isnan(bb_position):
        if bb_position < 0.1: long_score += 0.15; confirmations_long += 1
        elif bb_position > 0.9: short_score += 0.15; confirmations_short += 1

    # 6. VOLUME
    if volume_ratio >= 0.5:
        if long_score > short_score: long_score += 0.10
        elif short_score > long_score: short_score += 0.10
    if latest['obv'] > latest['obv_ema']: long_score += 0.03
    else: short_score += 0.03

    # 7. STOCHASTIC
    stk = latest['stoch_k']; std = latest['stoch_d']
    if not math.isnan(stk) and not math.isnan(std):
        if stk < 20 and stk > std: long_score += 0.10; confirmations_long += 1
        elif stk > 80 and stk < std: short_score += 0.10; confirmations_short += 1

    # 8. DIVERGENCE (simplified)
    if len(window) >= 12:
        recent = window.tail(10)
        cur = window.iloc[-1]
        min_idx_loc = recent['close'].idxmin()
        max_idx_loc = recent['close'].idxmax()
        rsi_at_min = recent.loc[min_idx_loc, 'rsi']
        rsi_at_max = recent.loc[max_idx_loc, 'rsi']
        if cur['close'] <= recent['close'].min() * 1.01 and cur['rsi'] > rsi_at_min + 5:
            s = min(1.0, (cur['rsi'] - rsi_at_min) / 20)
            long_score += 0.25 * s; confirmations_long += 1
        if cur['close'] >= recent['close'].max() * 0.99 and cur['rsi'] < rsi_at_max - 5:
            s = min(1.0, (rsi_at_max - cur['rsi']) / 20)
            short_score += 0.25 * s; confirmations_short += 1

    # ADX filter (v4.0: MIN_ADX_THRESHOLD = 22)
    adx = latest['adx'] if not math.isnan(latest['adx']) else 20.0
    if adx < 22:
        long_score = 0.0
        short_score = 0.0

    # ADX regime adjustment
    avg_bb = window['bb_width'].rolling(20).mean().iloc[-1] if len(window) > 20 else latest['bb_width']
    if adx < 20 and (not math.isnan(avg_bb) and latest['bb_width'] < avg_bb * 0.8):
        long_score *= 0.5; short_score *= 0.5
    elif adx < 20:
        long_score *= 0.7; short_score *= 0.7
    elif adx > 40:
        long_score *= 1.15; short_score *= 1.15

    # Bear market protection
    is_bear = (latest['ema_fast'] < latest['ema_medium'] < latest['ema_slow'] and
               latest['close'] < latest['ema_slow'])
    if is_bear:
        long_score *= 0.3; short_score *= 1.1

    long_score = min(1.0, long_score)
    short_score = min(1.0, short_score)

    # Confluence gate: need MIN_CONFIRMATIONS (3) independent indicators
    MIN_CONFIRMATIONS = 3
    MIN_STRENGTH = 0.67

    # Dynamic SL tiers
    atr_pct = latest['atr_pct'] if not math.isnan(latest.get('atr_pct', float('nan'))) else 1.0
    sl_pct = 0.008
    for atr_min, atr_max, tier_sl in [(0.0, 0.8, 0.6), (0.8, 1.5, 0.8), (1.5, 99.0, 1.5)]:
        if atr_min <= atr_pct < atr_max:
            sl_pct = tier_sl / 100
            break

    if long_score > short_score and long_score >= MIN_STRENGTH and confirmations_long >= MIN_CONFIRMATIONS:
        return 1, long_score, sl_pct
    elif short_score > long_score and short_score >= MIN_STRENGTH and confirmations_short >= MIN_CONFIRMATIONS:
        return -1, short_score, sl_pct
    return 0, max(long_score, short_score), sl_pct


# ─── Simulation engine (shared for both strategies) ───
def simulate(data: Dict[str, pd.DataFrame], strategy: str,
             st: pd.Timestamp, en: pd.Timestamp) -> Dict:
    """Run backtest. strategy='v4' or 'multifactor'."""
    results_per_sym: Dict[str, List[Tuple[pd.Timestamp, float]]] = {}

    for sym, df in data.items():
        d = df[(df.index >= st) & (df.index <= en)]
        if len(d) < 260:
            results_per_sym[sym] = []
            continue

        pos = 0
        ep = 0.0
        ent_i = 0
        day_count: Dict[str, int] = {}
        rets: List[Tuple[pd.Timestamp, float]] = []

        for i in range(220, len(d) - 1):
            t = d.index[i]
            r = d.iloc[i]
            n = d.iloc[i + 1]

            if pos == 0:
                # Hour filter
                if t.hour in BAD_HOURS:
                    continue
                # Max 1 trade/day/symbol
                day = t.date().isoformat()
                if day_count.get(day, 0) >= 1:
                    continue

                if strategy == 'v4':
                    sig = v4_signal(r)
                    if sig == 0:
                        continue
                    direction = sig  # always -1 (short)
                else:  # multifactor
                    direction, strength, _ = multifactor_signal(d, d.index.get_loc(t), sym)
                    if direction == 0:
                        continue

                op = float(n.open)
                if direction == 1:
                    ep = op * (1 + SLIP)
                else:
                    ep = op * (1 - SLIP)
                pos = direction
                ent_i = i + 1
                day_count[day] = day_count.get(day, 0) + 1
                continue

            # Exit logic
            bars = i - ent_i
            a = float(r.atr) if hasattr(r, 'atr') and math.isfinite(float(r.atr)) else float(r.close) * 0.01

            if strategy == 'v4':
                sl_mult = 1.2
                tp_mult = 2.0
            else:
                sl_mult = 1.2
                tp_mult = 2.0  # Same TP/SL for fair comparison

            if pos == -1:  # SHORT
                sl = ep + sl_mult * a
                tp = ep - tp_mult * a
                hit_sl = float(r.high) >= sl
                hit_tp = float(r.low) <= tp
            else:  # LONG
                sl = ep - sl_mult * a
                tp = ep + tp_mult * a
                hit_sl = float(r.low) <= sl
                hit_tp = float(r.high) >= tp

            tmo = bars >= MAX_HOLD

            if hit_sl and hit_tp:
                xr = sl  # conservative
            elif hit_sl:
                xr = sl
            elif hit_tp:
                xr = tp
            elif tmo:
                xr = float(n.open)
            else:
                continue

            if pos == -1:
                ex = xr * (1 + SLIP)
                gross = (ep / ex) - 1.0
            else:
                ex = xr * (1 - SLIP)
                gross = (ex / ep) - 1.0

            net = gross - 2 * FEE
            rets.append((t, net))
            pos = 0

        results_per_sym[sym] = rets

    return results_per_sym


def summarize(rets: List[Tuple[pd.Timestamp, float]]) -> Dict:
    if not rets:
        return {"trades": 0, "ret": 0.0, "pf": 0.0, "wr": 0.0, "dd": 0.0}
    eq = 1.0
    peak = 1.0
    wins, losses = [], []
    dd = 0.0
    for _, r in sorted(rets, key=lambda x: x[0]):
        pnl = eq * (ALLOC / 10.0) * r  # ALLOC=2 means 20% of equity per trade
        eq += pnl
        if pnl > 0: wins.append(pnl)
        else: losses.append(pnl)
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100)
    gp = sum(wins)
    gl = abs(sum(losses))
    pf = gp / gl if gl > 0 else (999.0 if gp > 0 else 0.0)
    return {
        "trades": len(rets),
        "ret": (eq - 1.0) * 100,
        "pf": pf,
        "wr": 100.0 * len(wins) / len(rets),
        "dd": dd,
    }


def main():
    # Load data
    print("Loading data...")
    data_v4: Dict[str, pd.DataFrame] = {}
    data_mf: Dict[str, pd.DataFrame] = {}

    for sym in V4_SYMBOLS:
        raw = load_15m(sym)
        if raw is None or len(raw) < 700:
            print(f"  SKIP {sym}: insufficient data")
            continue
        data_v4[sym] = add_v4_indicators(raw)
        data_mf[sym] = add_multifactor_indicators(raw)
        print(f"  {sym}: {len(raw)} candles")

    if len(data_v4) < 3:
        print("ERROR: Need at least 3 symbols")
        return

    st_is = pd.Timestamp(IS_START, tz="UTC")
    en_is = pd.Timestamp(IS_END, tz="UTC")
    st_oos = pd.Timestamp(OOS_START, tz="UTC")
    en_oos = pd.Timestamp(OOS_END, tz="UTC")

    print(f"\nIS:  {IS_START} -> {IS_END}")
    print(f"OOS: {OOS_START} -> {OOS_END}")
    print(f"Fees: {FEE*100:.2f}%/side, Slip: {SLIP*100:.2f}%/side, Alloc: {ALLOC}")

    # Run both strategies
    for label, period_start, period_end in [("IN-SAMPLE", st_is, en_is), ("OUT-OF-SAMPLE", st_oos, en_oos)]:
        print(f"\n{'='*80}")
        print(f"  {label}")
        print(f"{'='*80}")

        for strat_name, data in [("v4 momentum-short", data_v4), ("multifactor_v3", data_mf)]:
            results = simulate(data, 'v4' if 'v4' in strat_name else 'multifactor',
                              period_start, period_end)

            # Aggregate
            all_rets = []
            sym_stats = []
            for sym in V4_SYMBOLS:
                if sym not in results:
                    continue
                rets = results[sym]
                all_rets.extend(rets)
                s = summarize(rets)
                sym_stats.append((sym, s))

            agg = summarize(all_rets)
            avg_ret = np.mean([s["ret"] for _, s in sym_stats]) if sym_stats else 0
            avg_pf = np.mean([s["pf"] for _, s in sym_stats]) if sym_stats else 0
            avg_wr = np.mean([s["wr"] for _, s in sym_stats]) if sym_stats else 0
            avg_dd = np.mean([s["dd"] for _, s in sym_stats]) if sym_stats else 0

            money = 50.0 * avg_ret / 100.0

            print(f"\n  {strat_name}:")
            print(f"    Avg Return:  {avg_ret:>7.2f}%   (${50+money:.2f} from $50)")
            print(f"    Avg PF:      {avg_pf:>7.2f}")
            print(f"    Avg WR:      {avg_wr:>7.1f}%")
            print(f"    Avg MaxDD:   {avg_dd:>7.1f}%")
            print(f"    Total Trades:{agg['trades']:>7}")

            coins_pos = sum(1 for _, s in sym_stats if s["ret"] > 0)
            print(f"    Coins +/-:   {coins_pos}/{len(sym_stats)}")

            for sym, s in sym_stats:
                m = "+" if s["ret"] > 0 else "-"
                print(f"      {m} {sym:<12} ret={s['ret']:>7.2f}%  pf={s['pf']:>5.2f}  wr={s['wr']:>5.1f}%  trades={s['trades']:>3}  dd={s['dd']:>5.1f}%")

    # Final verdict
    print(f"\n{'='*80}")
    print(f"  VERDICT")
    print(f"{'='*80}")

    # Run OOS one more time for comparison
    r_v4 = simulate(data_v4, 'v4', st_oos, en_oos)
    r_mf = simulate(data_mf, 'multifactor', st_oos, en_oos)

    v4_rets = [r for sym in V4_SYMBOLS if sym in r_v4 for r in r_v4[sym]]
    mf_rets = [r for sym in V4_SYMBOLS if sym in r_mf for r in r_mf[sym]]

    v4_s = summarize(v4_rets)
    mf_s = summarize(mf_rets)

    v4_avg = np.mean([summarize(r_v4.get(s, []))["ret"] for s in V4_SYMBOLS])
    mf_avg = np.mean([summarize(r_mf.get(s, []))["ret"] for s in V4_SYMBOLS])

    print(f"\n  OOS v4:          ret={v4_avg:>7.2f}%  trades={v4_s['trades']}  $50 -> ${50+50*v4_avg/100:.2f}")
    print(f"  OOS multifactor: ret={mf_avg:>7.2f}%  trades={mf_s['trades']}  $50 -> ${50+50*mf_avg/100:.2f}")

    if v4_avg > mf_avg:
        print(f"\n  >>> v4 WINS by {v4_avg - mf_avg:.2f}% — USE v4 MOMENTUM-SHORT <<<")
    elif mf_avg > v4_avg:
        print(f"\n  >>> MULTIFACTOR WINS by {mf_avg - v4_avg:.2f}% — USE MULTIFACTOR <<<")
    else:
        print(f"\n  >>> TIE — USE v4 (simpler, more robust) <<<")


if __name__ == "__main__":
    main()
