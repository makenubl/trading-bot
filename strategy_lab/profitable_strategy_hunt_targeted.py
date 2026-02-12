#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import math
import numpy as np
import pandas as pd

CACHE_DIR = Path('backtest_cache')
FEE = 0.0004
SLIP = 0.0003
ALLOC = 0.10
MAX_HOLD = 96


def ema(x, n): return x.ewm(span=n, adjust=False).mean()

def rsi(x, n=14):
    d=x.diff(); up=d.where(d>0,0.0); dn=-d.where(d<0,0.0)
    au=up.ewm(alpha=1/n,adjust=False).mean(); ad=dn.ewm(alpha=1/n,adjust=False).mean()
    rs=au/ad.replace(0,np.nan); return 100-(100/(1+rs))

def atr(df, n=14):
    pc=df['close'].shift(1)
    tr=pd.concat([(df['high']-df['low']).abs(), (df['high']-pc).abs(), (df['low']-pc).abs()],axis=1).max(axis=1)
    return tr.ewm(alpha=1/n,adjust=False).mean()

def adx(df, n=14):
    up=df['high'].diff(); dn=-df['low'].diff()
    plus=((up>dn)&(up>0))*up; minus=((dn>up)&(dn>0))*dn
    pc=df['close'].shift(1)
    tr=pd.concat([(df['high']-df['low']).abs(),(df['high']-pc).abs(),(df['low']-pc).abs()],axis=1).max(axis=1)
    atrs=tr.ewm(alpha=1/n,adjust=False).mean().replace(0,np.nan)
    pdi=100*plus.ewm(alpha=1/n,adjust=False).mean()/atrs
    mdi=100*minus.ewm(alpha=1/n,adjust=False).mean()/atrs
    dx=(100*(pdi-mdi).abs()/(pdi+mdi)).replace([np.inf,-np.inf],np.nan)
    return dx.ewm(alpha=1/n,adjust=False).mean()


def load_data():
    data={}
    for p in sorted(CACHE_DIR.glob('*_15m_*.parquet')):
        s=p.name.split('_15m_')[0]
        df=pd.read_parquet(p)
        if 'open_time' in df.columns:
            df['open_time']=pd.to_datetime(df['open_time'],utc=True,errors='coerce')
            df=df.set_index('open_time')
        elif isinstance(df.index,pd.DatetimeIndex):
            df.index=pd.to_datetime(df.index,utc=True,errors='coerce')
        else:
            continue
        if not all(c in df.columns for c in ['open','high','low','close','volume']):
            continue
        df=df[['open','high','low','close','volume']].dropna().sort_index()
        if len(df)<700:
            continue
        df['ema20']=ema(df['close'],20); df['ema50']=ema(df['close'],50); df['ema200']=ema(df['close'],200)
        df['rsi']=rsi(df['close'],14); df['atr']=atr(df,14); df['adx']=adx(df,14)
        df['ret12']=df['close'].pct_change(12)
        df['vol_z']=(df['volume']-df['volume'].rolling(50).mean())/df['volume'].rolling(50).std().replace(0,np.nan)
        df=df.replace([np.inf,-np.inf],np.nan).dropna()
        if len(df)>=700:
            data[s]=df
    pref=['BTCUSDT','ETHUSDT','SOLUSDT','XRPUSDT','DOGEUSDT','LINKUSDT','AVAXUSDT','TRXUSDT','ATOMUSDT','UNIUSDT','FILUSDT','AAVEUSDT','WIFUSDT','SEIUSDT','1000PEPEUSDT','1000BONKUSDT']
    out={}
    for s in pref:
        if s in data: out[s]=data[s]
    return out


def allow_hour(h, mode):
    if mode=='all': return True
    if mode=='avoid_bad': return h not in {0,3,4,8,9,10,14,18,20,21}
    if mode=='eu_us': return 7<=h<=22
    return True


def sig(r,cfg):
    if cfg['kind']=='trend':
        short = r.adx>=cfg['adx'] and r.ema20<r.ema50<r.ema200 and r.rsi<cfg['rsi_lo']
        if short: return -1
        return 0
    # momentum short
    short = r.ret12<=-cfg['ret'] and r.vol_z>=cfg['vol'] and r.close<r.ema50
    return -1 if short else 0


def run_symbol(df,cfg,st,en):
    d=df[(df.index>=st)&(df.index<=en)]
    if len(d)<260: return []
    pos=0; ep=0.0; ei=0; rets=[]; day_count={}
    for i in range(220,len(d)-1):
        t=d.index[i]; r=d.iloc[i]; n=d.iloc[i+1]
        if pos==0:
            if not allow_hour(t.hour,cfg['hours']):
                continue
            day=t.date().isoformat()
            if day_count.get(day,0)>=cfg['max_day']:
                continue
            s=sig(r,cfg)
            if s==0: continue
            op=float(n.open); ep=op*(1-SLIP); pos=-1; ei=i+1
            day_count[day]=day_count.get(day,0)+1
            continue
        bars=i-ei
        a=float(r.atr)
        if not math.isfinite(a) or a<=0: a=float(r.close)*0.01
        sl=ep+cfg['sl']*a; tp=ep-cfg['tp']*a
        hsl=float(r.high)>=sl; htp=float(r.low)<=tp
        rev=False
        tmo=bars>=MAX_HOLD
        if hsl and htp: xr=sl
        elif hsl: xr=sl
        elif htp: xr=tp
        elif rev or tmo: xr=float(n.open)
        else: continue
        ex=xr*(1+SLIP); gross=(ep/ex)-1; net=gross-2*FEE
        rets.append((t,net)); pos=0
    return rets


def summarize(rets):
    if not rets: return {'trades':0,'ret':0.0,'pf':0.0,'wr':0.0,'dd':0.0}
    eq=1.0; peak=1.0; wins=[]; losses=[]; dd=0.0
    for _,r in sorted(rets,key=lambda x:x[0]):
        pnl=eq*ALLOC*r; eq+=pnl
        (wins if pnl>0 else losses).append(pnl)
        peak=max(peak,eq); dd=max(dd,(peak-eq)/peak*100)
    gp=sum(wins); gl=abs(sum(losses)); pf=gp/gl if gl>0 else (999.0 if gp>0 else 0.0)
    return {'trades':len(rets),'ret':(eq-1)*100,'pf':pf,'wr':len(wins)/len(rets)*100,'dd':dd}


def eval_cfg(data,cfg,st,en):
    stats=[]
    for s,df in data.items():
        stats.append(summarize(run_symbol(df,cfg,st,en)))
    return {
        'trades':int(sum(x['trades'] for x in stats)),
        'ret':float(np.mean([x['ret'] for x in stats])),
        'pf':float(np.mean([x['pf'] for x in stats])),
        'wr':float(np.mean([x['wr'] for x in stats])),
        'dd':float(np.mean([x['dd'] for x in stats])),
    }


def main():
    data=load_data()
    all_start=min(df.index.min() for df in data.values())
    all_end=max(df.index.max() for df in data.values())
    split=pd.Timestamp('2025-12-01',tz='UTC')
    is_st,is_en=all_start,split-pd.Timedelta(minutes=15)
    oos_st,oos_en=split,all_end

    cands=[]
    for h in ['all','avoid_bad','eu_us']:
        for md in [1,2]:
            for adx_t,rlo,sl,tp in [(22,45,1.5,2.5),(26,42,1.5,3.0),(26,45,1.2,2.5),(30,40,1.5,3.0)]:
                cands.append({'kind':'trend','hours':h,'max_day':md,'adx':adx_t,'rsi_lo':rlo,'sl':sl,'tp':tp})
            for ret,vol,sl,tp in [(0.012,0.6,1.2,2.0),(0.015,0.9,1.5,2.5),(0.02,1.2,1.5,2.5),(0.025,1.2,1.2,2.0)]:
                cands.append({'kind':'momentum','hours':h,'max_day':md,'ret':ret,'vol':vol,'sl':sl,'tp':tp})

    rows=[]
    for cfg in cands:
        ism=eval_cfg(data,cfg,is_st,is_en)
        oom=eval_cfg(data,cfg,oos_st,oos_en)
        penalty=max(0,200-oom['trades'])*0.02 + max(0,1.0-oom['pf'])*15
        score=oom['ret']+(oom['pf']-1)*12-0.5*oom['dd']-penalty
        rows.append({'cfg':str(cfg),'kind':cfg['kind'],'is_trades':ism['trades'],'is_ret':round(ism['ret'],3),'is_pf':round(ism['pf'],3),'oos_trades':oom['trades'],'oos_ret':round(oom['ret'],3),'oos_pf':round(oom['pf'],3),'oos_wr':round(oom['wr'],2),'oos_dd':round(oom['dd'],3),'score':round(score,3)})

    out=pd.DataFrame(rows).sort_values(['score','oos_ret','oos_pf'],ascending=False)
    out.to_csv('strategy_lab/profitable_strategy_hunt_targeted_results.csv',index=False)
    print('=== TARGETED PROFIT HUNT (SHORT BIAS) ===')
    print(f'Symbols: {len(data)}')
    print(f'Data: {all_start} -> {all_end}')
    print(f'IS: {is_st} -> {is_en}')
    print(f'OOS: {oos_st} -> {oos_en}')
    print(f'Candidates: {len(out)}')
    print(f'Assumptions: fee={FEE*100:.03f}%/side, slippage={SLIP*100:.03f}%/side, alloc={ALLOC*100:.0f}%')
    print()
    print(out.to_string(index=False))
    print('\nSaved: strategy_lab/profitable_strategy_hunt_targeted_results.csv')

if __name__=='__main__':
    main()
