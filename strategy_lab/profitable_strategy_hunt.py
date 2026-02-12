#!/usr/bin/env python3
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List
import math
import numpy as np
import pandas as pd

CACHE_DIR = Path('backtest_cache')
FEE = 0.0004
SLIP = 0.0003
ALLOC = 0.10
MAX_HOLD = 96


@dataclass
class Trade:
    net_ret: float
    exit_time: pd.Timestamp


def ema(x, n):
    return x.ewm(span=n, adjust=False).mean()


def rsi(x, n=14):
    d = x.diff()
    up = d.where(d > 0, 0.0)
    dn = -d.where(d < 0, 0.0)
    au = up.ewm(alpha=1 / n, adjust=False).mean()
    ad = dn.ewm(alpha=1 / n, adjust=False).mean()
    rs = au / ad.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def atr(df, n=14):
    pc = df['close'].shift(1)
    tr = pd.concat([
        (df['high'] - df['low']).abs(),
        (df['high'] - pc).abs(),
        (df['low'] - pc).abs()
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def adx(df, n=14):
    up = df['high'].diff()
    dn = -df['low'].diff()
    plus_dm = ((up > dn) & (up > 0)) * up
    minus_dm = ((dn > up) & (dn > 0)) * dn

    pc = df['close'].shift(1)
    tr = pd.concat([
        (df['high'] - df['low']).abs(),
        (df['high'] - pc).abs(),
        (df['low'] - pc).abs()
    ], axis=1).max(axis=1)

    atr_s = tr.ewm(alpha=1 / n, adjust=False).mean().replace(0, np.nan)
    plus_di = 100 * plus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_s
    minus_di = 100 * minus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_s
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di)).replace([np.inf, -np.inf], np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def load_data() -> Dict[str, pd.DataFrame]:
    data = {}
    for p in sorted(CACHE_DIR.glob('*_15m_*.parquet')):
        symbol = p.name.split('_15m_')[0]
        try:
            df = pd.read_parquet(p)
        except Exception:
            continue

        if 'open_time' in df.columns:
            df['open_time'] = pd.to_datetime(df['open_time'], utc=True, errors='coerce')
            df = df.set_index('open_time')
        elif isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df.index, utc=True, errors='coerce')
        else:
            continue

        if not all(c in df.columns for c in ['open', 'high', 'low', 'close', 'volume']):
            continue

        df = df[['open', 'high', 'low', 'close', 'volume']].dropna().sort_index()
        if len(df) < 700:
            continue

        df['ema20'] = ema(df['close'], 20)
        df['ema50'] = ema(df['close'], 50)
        df['ema200'] = ema(df['close'], 200)
        df['rsi'] = rsi(df['close'], 14)
        df['atr'] = atr(df, 14)
        df['adx'] = adx(df, 14)
        m = df['close'].rolling(20).mean()
        sd = df['close'].rolling(20).std()
        df['bb_up'] = m + 2 * sd
        df['bb_dn'] = m - 2 * sd
        df['ret12'] = df['close'].pct_change(12)
        df['vol_z'] = (df['volume'] - df['volume'].rolling(50).mean()) / df['volume'].rolling(50).std().replace(0, np.nan)
        df = df.replace([np.inf, -np.inf], np.nan).dropna()

        if len(df) >= 700:
            data[symbol] = df

    return data


def pick_universe(all_symbols: List[str], name: str) -> List[str]:
    majors = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'DOGEUSDT', 'LINKUSDT', 'AVAXUSDT', 'TRXUSDT', 'ATOMUSDT', 'UNIUSDT', 'FILUSDT', 'AAVEUSDT']
    memes = ['WIFUSDT', 'SEIUSDT', '1000PEPEUSDT', '1000BONKUSDT', 'DOGEUSDT', 'XRPUSDT', 'SOLUSDT']

    if name == 'majors':
        return [s for s in majors if s in all_symbols]
    if name == 'memes':
        return [s for s in memes if s in all_symbols]
    if name == 'all':
        return sorted(all_symbols)
    return []


def signal(row, cfg):
    k = cfg['kind']

    if k == 'trend':
        long = row.adx >= cfg['adx'] and row.ema20 > row.ema50 > row.ema200 and row.rsi > cfg['rsi_hi']
        short = row.adx >= cfg['adx'] and row.ema20 < row.ema50 < row.ema200 and row.rsi < cfg['rsi_lo']
    elif k == 'momentum':
        long = row.ret12 >= cfg['ret'] and row.vol_z >= cfg['vol'] and row.close > row.ema50
        short = row.ret12 <= -cfg['ret'] and row.vol_z >= cfg['vol'] and row.close < row.ema50
    else:  # reversion
        long = row.adx <= cfg['adx'] and row.rsi <= cfg['rsi_low'] and row.close < row.bb_dn
        short = row.adx <= cfg['adx'] and row.rsi >= cfg['rsi_high'] and row.close > row.bb_up

    if cfg['direction'] == 'short_only':
        return -1 if short else 0
    if cfg['direction'] == 'long_only':
        return 1 if long else 0

    if long:
        return 1
    if short:
        return -1
    return 0


def allow_hour(ts: pd.Timestamp, mode: str) -> bool:
    h = ts.hour
    if mode == 'all':
        return True
    if mode == 'avoid_bad':
        return h not in {0, 3, 4, 8, 9, 10, 14, 18, 20, 21}
    if mode == 'eu_us':
        return 7 <= h <= 22
    if mode == 'asia':
        return 0 <= h <= 11
    return True


def test_symbol(df: pd.DataFrame, cfg: dict, start: pd.Timestamp, end: pd.Timestamp) -> List[Trade]:
    d = df[(df.index >= start) & (df.index <= end)]
    if len(d) < 260:
        return []

    pos = 0
    ep = 0.0
    ent_i = 0
    trades: List[Trade] = []
    trades_per_day = {}

    for i in range(220, len(d) - 1):
        t = d.index[i]
        r = d.iloc[i]
        n = d.iloc[i + 1]

        if pos == 0:
            if not allow_hour(t, cfg['hours']):
                continue
            day = t.date().isoformat()
            if trades_per_day.get(day, 0) >= cfg['max_day']:
                continue

            s = signal(r, cfg)
            if s == 0:
                continue

            op = float(n.open)
            ep = op * (1 + SLIP) if s == 1 else op * (1 - SLIP)
            pos = s
            ent_i = i + 1
            trades_per_day[day] = trades_per_day.get(day, 0) + 1
            continue

        bars = i - ent_i
        a = float(r.atr)
        if not math.isfinite(a) or a <= 0:
            a = float(r.close) * 0.01

        slm, tpm = cfg['sl'], cfg['tp']
        if pos == 1:
            sl, tp = ep - slm * a, ep + tpm * a
            hit_sl, hit_tp = float(r.low) <= sl, float(r.high) >= tp
        else:
            sl, tp = ep + slm * a, ep - tpm * a
            hit_sl, hit_tp = float(r.high) >= sl, float(r.low) <= tp

        rev = signal(r, cfg) == -pos
        tmo = bars >= MAX_HOLD

        if hit_sl and hit_tp:
            exit_raw = sl
        elif hit_sl:
            exit_raw = sl
        elif hit_tp:
            exit_raw = tp
        elif rev or tmo:
            exit_raw = float(n.open)
        else:
            continue

        if pos == 1:
            ex = exit_raw * (1 - SLIP)
            gross = (ex / ep) - 1
        else:
            ex = exit_raw * (1 + SLIP)
            gross = (ep / ex) - 1

        net = gross - 2 * FEE
        trades.append(Trade(net_ret=net, exit_time=t))
        pos = 0

    return trades


def summarize(trades: List[Trade]) -> dict:
    if not trades:
        return {'trades': 0, 'ret': 0.0, 'pf': 0.0, 'wr': 0.0, 'dd': 0.0}

    eq = 1.0
    peak = 1.0
    wins, losses = [], []
    dd = 0.0

    for tr in sorted(trades, key=lambda x: x.exit_time):
        pnl = eq * ALLOC * tr.net_ret
        eq += pnl
        if pnl > 0:
            wins.append(pnl)
        else:
            losses.append(pnl)
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100)

    gp = sum(wins)
    gl = abs(sum(losses))
    pf = gp / gl if gl > 0 else (999.0 if gp > 0 else 0.0)

    return {
        'trades': len(trades),
        'ret': (eq - 1.0) * 100,
        'pf': pf,
        'wr': (len(wins) / len(trades)) * 100,
        'dd': dd,
    }


def evaluate(data: Dict[str, pd.DataFrame], cfg: dict, st: pd.Timestamp, en: pd.Timestamp) -> dict:
    per_symbol = []
    for s in cfg['symbols']:
        t = test_symbol(data[s], cfg, st, en)
        per_symbol.append(summarize(t))

    if not per_symbol:
        return {'trades': 0, 'ret': 0.0, 'pf': 0.0, 'wr': 0.0, 'dd': 0.0}

    return {
        'trades': int(sum(x['trades'] for x in per_symbol)),
        'ret': float(np.mean([x['ret'] for x in per_symbol])),
        'pf': float(np.mean([x['pf'] for x in per_symbol])),
        'wr': float(np.mean([x['wr'] for x in per_symbol])),
        'dd': float(np.mean([x['dd'] for x in per_symbol])),
    }


def build_candidates(all_symbols: List[str]) -> List[dict]:
    cands = []

    universes = ['majors', 'memes', 'all']
    hours_modes = ['all', 'avoid_bad', 'eu_us']
    directions = ['both', 'short_only']
    max_days = [1, 2]

    for uni in universes:
        syms = pick_universe(all_symbols, uni)
        if len(syms) < 3:
            continue

        for h in hours_modes:
            for d in directions:
                for md in max_days:
                    for adx_t, rhi, rlo, sl, tp in [
                        (22, 55, 45, 1.5, 2.5),
                        (26, 58, 42, 1.5, 3.0),
                        (26, 55, 45, 1.2, 2.5),
                    ]:
                        cands.append({
                            'kind': 'trend', 'adx': adx_t, 'rsi_hi': rhi, 'rsi_lo': rlo,
                            'sl': sl, 'tp': tp, 'direction': d, 'hours': h, 'max_day': md,
                            'symbols': syms, 'universe': uni
                        })

                    for ret, vol, sl, tp in [
                        (0.012, 0.6, 1.2, 2.0),
                        (0.015, 0.9, 1.5, 2.5),
                        (0.020, 1.2, 1.5, 2.5),
                    ]:
                        cands.append({
                            'kind': 'momentum', 'ret': ret, 'vol': vol,
                            'sl': sl, 'tp': tp, 'direction': d, 'hours': h, 'max_day': md,
                            'symbols': syms, 'universe': uni
                        })

                    for adx_t, lo, hi, sl, tp in [
                        (16, 25, 75, 1.0, 2.0),
                        (18, 28, 72, 1.0, 1.5),
                    ]:
                        cands.append({
                            'kind': 'reversion', 'adx': adx_t, 'rsi_low': lo, 'rsi_high': hi,
                            'sl': sl, 'tp': tp, 'direction': d, 'hours': h, 'max_day': md,
                            'symbols': syms, 'universe': uni
                        })

    return cands


def main():
    data = load_data()
    all_symbols = sorted(data.keys())

    if len(all_symbols) < 5:
        raise RuntimeError('Not enough symbols loaded')

    all_start = min(df.index.min() for df in data.values())
    all_end = max(df.index.max() for df in data.values())
    split = pd.Timestamp('2025-12-01', tz='UTC')

    is_st, is_en = all_start, split - pd.Timedelta(minutes=15)
    oos_st, oos_en = split, all_end

    rows = []
    candidates = build_candidates(all_symbols)

    for cfg in candidates:
        ism = evaluate(data, cfg, is_st, is_en)
        oom = evaluate(data, cfg, oos_st, oos_en)

        # reliability penalties
        p = 0.0
        if oom['trades'] < 200:
            p += (200 - oom['trades']) * 0.02
        if oom['pf'] < 1.0:
            p += (1.0 - oom['pf']) * 15.0

        score = oom['ret'] + (oom['pf'] - 1.0) * 12.0 - 0.5 * oom['dd'] - p

        rows.append({
            'kind': cfg['kind'],
            'universe': cfg['universe'],
            'direction': cfg['direction'],
            'hours': cfg['hours'],
            'max_day': cfg['max_day'],
            'symbols': len(cfg['symbols']),
            'cfg': str({k: v for k, v in cfg.items() if k not in ('symbols',)}),
            'is_trades': ism['trades'],
            'is_ret': round(ism['ret'], 3),
            'is_pf': round(ism['pf'], 3),
            'oos_trades': oom['trades'],
            'oos_ret': round(oom['ret'], 3),
            'oos_pf': round(oom['pf'], 3),
            'oos_wr': round(oom['wr'], 2),
            'oos_dd': round(oom['dd'], 3),
            'score': round(score, 3),
        })

    out = pd.DataFrame(rows).sort_values(['score', 'oos_ret', 'oos_pf'], ascending=False)
    out_path = Path('strategy_lab/profitable_strategy_hunt_results.csv')
    out.to_csv(out_path, index=False)

    print('=== PROFITABLE STRATEGY HUNT (REAL BINANCE CACHE) ===')
    print(f'Symbols loaded: {len(all_symbols)}')
    print(f'Data: {all_start} -> {all_end}')
    print(f'IS: {is_st} -> {is_en}')
    print(f'OOS: {oos_st} -> {oos_en}')
    print(f'Candidates tested: {len(out)}')
    print(f'Assumptions: fee={FEE*100:.03f}%/side, slippage={SLIP*100:.03f}%/side, alloc={ALLOC*100:.0f}%')
    print()
    print(out.head(20).to_string(index=False))
    print()
    print(f'Saved: {out_path}')


if __name__ == '__main__':
    main()
