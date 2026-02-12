#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
from typing import Dict
import math
import numpy as np
import pandas as pd

CACHE_DIR = Path('backtest_cache')
FEE = 0.0004
SLIP = 0.0003
ALLOC = 0.10
SYMBOL_LIMIT = 16
MAX_HOLD = 96


def ema(x, n): return x.ewm(span=n, adjust=False).mean()

def rsi(x, n=14):
    d = x.diff(); up = d.where(d > 0, 0.0); dn = -d.where(d < 0, 0.0)
    au = up.ewm(alpha=1/n, adjust=False).mean(); ad = dn.ewm(alpha=1/n, adjust=False).mean()
    rs = au / ad.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

def atr(df, n=14):
    pc = df['close'].shift(1)
    tr = pd.concat([(df['high']-df['low']).abs(), (df['high']-pc).abs(), (df['low']-pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1/n, adjust=False).mean()

def adx(df, n=14):
    up = df['high'].diff(); dn = -df['low'].diff()
    plus_dm = ((up > dn) & (up > 0)) * up
    minus_dm = ((dn > up) & (dn > 0)) * dn
    pc = df['close'].shift(1)
    tr = pd.concat([(df['high']-df['low']).abs(), (df['high']-pc).abs(), (df['low']-pc).abs()], axis=1).max(axis=1)
    atrs = tr.ewm(alpha=1/n, adjust=False).mean().replace(0, np.nan)
    plus_di = 100 * plus_dm.ewm(alpha=1/n, adjust=False).mean() / atrs
    minus_di = 100 * minus_dm.ewm(alpha=1/n, adjust=False).mean() / atrs
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di)).replace([np.inf, -np.inf], np.nan)
    return dx.ewm(alpha=1/n, adjust=False).mean()


def load_data() -> Dict[str, pd.DataFrame]:
    files = sorted(CACHE_DIR.glob('*_15m_*.parquet'))
    data = {}
    for p in files:
        s = p.name.split('_15m_')[0]
        df = pd.read_parquet(p)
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
        if len(df) < 600:
            continue
        df['ema20'] = ema(df['close'], 20)
        df['ema50'] = ema(df['close'], 50)
        df['ema200'] = ema(df['close'], 200)
        df['rsi'] = rsi(df['close'], 14)
        df['atr'] = atr(df, 14)
        df['adx'] = adx(df, 14)
        m = df['close'].rolling(20).mean(); sd = df['close'].rolling(20).std()
        df['bb_up'] = m + 2 * sd; df['bb_dn'] = m - 2 * sd
        df['ret12'] = df['close'].pct_change(12)
        df['vol_z'] = (df['volume'] - df['volume'].rolling(50).mean()) / df['volume'].rolling(50).std().replace(0, np.nan)
        df = df.replace([np.inf, -np.inf], np.nan).dropna()
        data[s] = df

    pref = ['BTCUSDT','ETHUSDT','SOLUSDT','XRPUSDT','DOGEUSDT','LINKUSDT','AVAXUSDT','TRXUSDT','ATOMUSDT','UNIUSDT','FILUSDT','AAVEUSDT','WIFUSDT','SEIUSDT','1000PEPEUSDT','1000BONKUSDT']
    out = {}
    for s in pref:
        if s in data:
            out[s] = data[s]
    return dict(list(out.items())[:SYMBOL_LIMIT])


def sig(row, cfg):
    k = cfg['kind']
    if k == 'trend':
        if row.adx >= cfg['adx'] and row.ema20 > row.ema50 > row.ema200 and row.rsi > cfg['rsi_hi']: return 1
        if row.adx >= cfg['adx'] and row.ema20 < row.ema50 < row.ema200 and row.rsi < cfg['rsi_lo']: return -1
        return 0
    if k == 'reversion':
        if row.adx <= cfg['adx'] and row.rsi <= cfg['rsi_low'] and row.close < row.bb_dn: return 1
        if row.adx <= cfg['adx'] and row.rsi >= cfg['rsi_high'] and row.close > row.bb_up: return -1
        return 0
    if k == 'momentum':
        if row.ret12 >= cfg['ret'] and row.vol_z >= cfg['vol'] and row.close > row.ema50: return 1
        if row.ret12 <= -cfg['ret'] and row.vol_z >= cfg['vol'] and row.close < row.ema50: return -1
        return 0
    return 0


def test_symbol(df, cfg, st, en):
    d = df[(df.index >= st) & (df.index <= en)]
    if len(d) < 260: return []
    pos = 0; ep = 0.0; ei = 0; rets = []
    for i in range(220, len(d)-1):
        r = d.iloc[i]; n = d.iloc[i+1]
        if pos == 0:
            s = sig(r, cfg)
            if s == 0: continue
            op = float(n.open)
            ep = op*(1+SLIP) if s == 1 else op*(1-SLIP)
            pos = s; ei = i+1; continue

        bars = i-ei
        a = float(r.atr)
        if not math.isfinite(a) or a <= 0: a = float(r.close)*0.01
        slm, tpm = cfg['sl'], cfg['tp']
        if pos == 1:
            sl, tp = ep-slm*a, ep+tpm*a
            hsl, htp = float(r.low) <= sl, float(r.high) >= tp
        else:
            sl, tp = ep+slm*a, ep-tpm*a
            hsl, htp = float(r.high) >= sl, float(r.low) <= tp
        rev = sig(r, cfg) == -pos
        tmo = bars >= MAX_HOLD
        if hsl and htp: xr = sl
        elif hsl: xr = sl
        elif htp: xr = tp
        elif rev or tmo: xr = float(n.open)
        else: continue

        if pos == 1:
            ex = xr*(1-SLIP); gross = (ex/ep)-1
        else:
            ex = xr*(1+SLIP); gross = (ep/ex)-1
        net = gross - 2*FEE
        rets.append(net)
        pos = 0
    return rets


def summarize(rets):
    if not rets: return {'trades':0,'ret':0.0,'pf':0.0,'wr':0.0,'dd':0.0}
    eq = 1.0; peak = 1.0; wins=[]; losses=[]; dd=0.0
    for r in rets:
        pnl = eq*ALLOC*r; eq += pnl
        (wins if pnl > 0 else losses).append(pnl)
        peak = max(peak, eq)
        dd = max(dd, (peak-eq)/peak*100)
    gp = sum(wins); gl = abs(sum(losses)); pf = gp/gl if gl > 0 else (999.0 if gp > 0 else 0.0)
    return {'trades':len(rets), 'ret':(eq-1)*100, 'pf':pf, 'wr':(len(wins)/len(rets))*100, 'dd':dd}


def eval_cfg(data, cfg, st, en):
    stats=[]
    for _, df in data.items():
        r = test_symbol(df, cfg, st, en)
        stats.append(summarize(r))
    return {
        'trades': int(sum(x['trades'] for x in stats)),
        'ret': float(np.mean([x['ret'] for x in stats])),
        'pf': float(np.mean([x['pf'] for x in stats])),
        'wr': float(np.mean([x['wr'] for x in stats])),
        'dd': float(np.mean([x['dd'] for x in stats])),
    }


def main():
    data = load_data()
    all_start = min(df.index.min() for df in data.values())
    all_end = max(df.index.max() for df in data.values())
    split = pd.Timestamp('2025-12-01', tz='UTC')
    is_st, is_en = all_start, split - pd.Timedelta(minutes=15)
    oos_st, oos_en = split, all_end

    cands = [
        {'kind':'trend','adx':22,'rsi_hi':55,'rsi_lo':45,'sl':1.5,'tp':2.5},
        {'kind':'trend','adx':26,'rsi_hi':58,'rsi_lo':42,'sl':1.5,'tp':3.0},
        {'kind':'trend','adx':18,'rsi_hi':52,'rsi_lo':48,'sl':1.2,'tp':2.0},
        {'kind':'reversion','adx':16,'rsi_low':25,'rsi_high':75,'sl':1.2,'tp':2.0},
        {'kind':'reversion','adx':18,'rsi_low':28,'rsi_high':72,'sl':1.0,'tp':1.5},
        {'kind':'reversion','adx':14,'rsi_low':22,'rsi_high':78,'sl':1.2,'tp':2.0},
        {'kind':'momentum','ret':0.015,'vol':0.9,'sl':1.5,'tp':2.5},
        {'kind':'momentum','ret':0.012,'vol':0.6,'sl':1.2,'tp':2.0},
        {'kind':'momentum','ret':0.020,'vol':1.2,'sl':1.5,'tp':2.5},
        {'kind':'momentum','ret':0.020,'vol':0.9,'sl':1.2,'tp':2.0},
        {'kind':'trend','adx':26,'rsi_hi':55,'rsi_lo':45,'sl':1.2,'tp':2.5},
        {'kind':'reversion','adx':16,'rsi_low':25,'rsi_high':75,'sl':1.0,'tp':2.0},
    ]

    rows=[]
    for cfg in cands:
        ism=eval_cfg(data, cfg, is_st, is_en)
        oom=eval_cfg(data, cfg, oos_st, oos_en)
        penalty = max(0, 200-oom['trades'])*0.02
        score = oom['ret'] + (oom['pf']-1)*10 - 0.5*oom['dd'] - penalty
        rows.append({
            'cfg':str(cfg), 'kind':cfg['kind'],
            'is_trades':ism['trades'],'is_ret':round(ism['ret'],3),'is_pf':round(ism['pf'],3),
            'oos_trades':oom['trades'],'oos_ret':round(oom['ret'],3),'oos_pf':round(oom['pf'],3),'oos_wr':round(oom['wr'],2),'oos_dd':round(oom['dd'],3),
            'score':round(score,3)
        })

    out=pd.DataFrame(rows).sort_values(['score','oos_ret','oos_pf'],ascending=False)
    out.to_csv('strategy_lab/new_strategy_grid_results_fast.csv',index=False)
    print('=== FAST GRID (REAL BINANCE CACHE) ===')
    print(f'Symbols: {len(data)}')
    print(f'Date range: {all_start} -> {all_end}')
    print(f'IS: {is_st} -> {is_en}')
    print(f'OOS: {oos_st} -> {oos_en}')
    print(f'Assumptions: fee={FEE*100:.03f}%/side, slippage={SLIP*100:.03f}%/side, alloc={ALLOC*100:.0f}%')
    print()
    print(out.to_string(index=False))
    print('\nSaved: strategy_lab/new_strategy_grid_results_fast.csv')

if __name__ == '__main__':
    main()
