#!/usr/bin/env python3
from pathlib import Path
import math
import numpy as np
import pandas as pd

CACHE_DIR=Path('backtest_cache')
FEE=0.0004
SLIP=0.0003
ALLOC=0.10
MAX_HOLD=96
SYMS=['BTCUSDT','ETHUSDT','SOLUSDT','XRPUSDT','DOGEUSDT']


def ema(x,n): return x.ewm(span=n,adjust=False).mean()
def rsi(x,n=14):
    d=x.diff(); up=d.where(d>0,0.0); dn=-d.where(d<0,0.0)
    au=up.ewm(alpha=1/n,adjust=False).mean(); ad=dn.ewm(alpha=1/n,adjust=False).mean()
    rs=au/ad.replace(0,np.nan); return 100-(100/(1+rs))
def atr(df,n=14):
    pc=df['close'].shift(1)
    tr=pd.concat([(df['high']-df['low']).abs(),(df['high']-pc).abs(),(df['low']-pc).abs()],axis=1).max(axis=1)
    return tr.ewm(alpha=1/n,adjust=False).mean()
def adx(df,n=14):
    up=df['high'].diff(); dn=-df['low'].diff()
    plus=((up>dn)&(up>0))*up; minus=((dn>up)&(dn>0))*dn
    pc=df['close'].shift(1)
    tr=pd.concat([(df['high']-df['low']).abs(),(df['high']-pc).abs(),(df['low']-pc).abs()],axis=1).max(axis=1)
    atrs=tr.ewm(alpha=1/n,adjust=False).mean().replace(0,np.nan)
    pdi=100*plus.ewm(alpha=1/n,adjust=False).mean()/atrs
    mdi=100*minus.ewm(alpha=1/n,adjust=False).mean()/atrs
    dx=(100*(pdi-mdi).abs()/(pdi+mdi)).replace([np.inf,-np.inf],np.nan)
    return dx.ewm(alpha=1/n,adjust=False).mean()


def load():
    out={}
    for p in sorted(CACHE_DIR.glob('*_15m_*.parquet')):
        s=p.name.split('_15m_')[0]
        if s not in SYMS: continue
        df=pd.read_parquet(p)
        if 'open_time' in df.columns:
            df['open_time']=pd.to_datetime(df['open_time'],utc=True,errors='coerce')
            df=df.set_index('open_time')
        elif isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df.index, utc=True, errors='coerce')
        else:
            continue
        if not all(c in df.columns for c in ['open','high','low','close','volume']):
            continue
        df=df[['open','high','low','close','volume']].dropna().sort_index()
        df['ema20']=ema(df['close'],20); df['ema50']=ema(df['close'],50); df['ema200']=ema(df['close'],200)
        df['rsi']=rsi(df['close'],14); df['atr']=atr(df,14); df['adx']=adx(df,14)
        df['ret12']=df['close'].pct_change(12); df=df.replace([np.inf,-np.inf],np.nan).dropna()
        out[s]=df
    return out


def run(df,cfg,st,en):
    d=df[(df.index>=st)&(df.index<=en)]
    pos=0; ep=0.0; ei=0; rets=[]
    for i in range(220,len(d)-1):
        r=d.iloc[i]; n=d.iloc[i+1]
        if pos==0:
            if cfg['kind']=='trend':
                long = r.adx>=cfg['adx'] and r.ema20>r.ema50>r.ema200 and r.rsi>cfg.get('rhi',55)
                short= r.adx>=cfg['adx'] and r.ema20<r.ema50<r.ema200 and r.rsi<cfg.get('rlo',45)
            else:
                long = r.ret12>=cfg['ret'] and r.close>r.ema50
                short= r.ret12<=-cfg['ret'] and r.close<r.ema50
            s=0
            if cfg['dir']=='short' and short: s=-1
            if cfg['dir']=='both':
                if long: s=1
                elif short: s=-1
            if s==0: continue
            op=float(n.open); ep=op*(1+SLIP) if s==1 else op*(1-SLIP); pos=s; ei=i+1; continue
        a=float(r.atr)
        if not math.isfinite(a) or a<=0: a=float(r.close)*0.01
        if pos==1:
            sl,tp=ep-cfg['sl']*a,ep+cfg['tp']*a
            hsl,htp=float(r.low)<=sl,float(r.high)>=tp
        else:
            sl,tp=ep+cfg['sl']*a,ep-cfg['tp']*a
            hsl,htp=float(r.high)>=sl,float(r.low)<=tp
        tmo=(i-ei)>=MAX_HOLD
        if hsl and htp: xr=sl
        elif hsl: xr=sl
        elif htp: xr=tp
        elif tmo: xr=float(n.open)
        else: continue
        if pos==1:
            ex=xr*(1-SLIP); gross=(ex/ep)-1
        else:
            ex=xr*(1+SLIP); gross=(ep/ex)-1
        rets.append(gross-2*FEE); pos=0
    return rets


def stats(rets):
    if not rets: return (0,0.0,0.0,0.0,0.0)
    eq=1.0; peak=1.0; wins=[]; losses=[]; dd=0.0
    for r in rets:
        pnl=eq*ALLOC*r; eq+=pnl
        (wins if pnl>0 else losses).append(pnl)
        peak=max(peak,eq); dd=max(dd,(peak-eq)/peak*100)
    gp=sum(wins); gl=abs(sum(losses)); pf=gp/gl if gl>0 else 0.0
    return (len(rets),(eq-1)*100,pf,len(wins)/len(rets)*100,dd)


def eval_all(data,cfg,st,en):
    s=[]
    for sym in data:
        s.append(stats(run(data[sym],cfg,st,en)))
    arr=np.array(s,float)
    return {'trades':int(arr[:,0].sum()),'ret':float(arr[:,1].mean()),'pf':float(arr[:,2].mean()),'wr':float(arr[:,3].mean()),'dd':float(arr[:,4].mean())}


def main():
    data=load()
    all_start=min(df.index.min() for df in data.values()); all_end=max(df.index.max() for df in data.values())
    split=pd.Timestamp('2025-12-01',tz='UTC')
    is_st,is_en=all_start,split-pd.Timedelta(minutes=15)
    oos_st,oos_en=split,all_end
    cands=[
        {'kind':'trend','dir':'short','adx':22,'rlo':45,'sl':1.5,'tp':2.5},
        {'kind':'trend','dir':'short','adx':26,'rlo':42,'sl':1.5,'tp':3.0},
        {'kind':'trend','dir':'both','adx':26,'rhi':58,'rlo':42,'sl':1.5,'tp':3.0},
        {'kind':'mom','dir':'short','ret':0.015,'sl':1.5,'tp':2.5},
        {'kind':'mom','dir':'short','ret':0.020,'sl':1.5,'tp':2.5},
        {'kind':'mom','dir':'both','ret':0.020,'sl':1.5,'tp':2.5},
    ]
    rows=[]
    for cfg in cands:
        is_m=eval_all(data,cfg,is_st,is_en); oo=eval_all(data,cfg,oos_st,oos_en)
        rows.append({'cfg':str(cfg),'is_trades':is_m['trades'],'is_ret':round(is_m['ret'],3),'is_pf':round(is_m['pf'],3),'oos_trades':oo['trades'],'oos_ret':round(oo['ret'],3),'oos_pf':round(oo['pf'],3),'oos_wr':round(oo['wr'],2),'oos_dd':round(oo['dd'],3)})
    out=pd.DataFrame(rows).sort_values(['oos_ret','oos_pf'],ascending=False)
    out.to_csv('strategy_lab/profit_hunt_micro_results.csv',index=False)
    print('=== MICRO PROFIT HUNT ===')
    print(out.to_string(index=False))
    print('\nSaved: strategy_lab/profit_hunt_micro_results.csv')

if __name__=='__main__':
    main()
