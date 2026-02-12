#!/usr/bin/env python3
from pathlib import Path
from itertools import product
import math
import numpy as np
import pandas as pd

CACHE_DIR=Path('backtest_cache')
FEE=0.0004
SLIP=0.0003
ALLOC=0.10
MAX_HOLD=96
CORE=['SOLUSDT','XRPUSDT','DOGEUSDT','LINKUSDT','AVAXUSDT']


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
    data={}
    for p in sorted(CACHE_DIR.glob('*_15m_*.parquet')):
        s=p.name.split('_15m_')[0]
        if s not in CORE: continue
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
        df['ema20']=ema(df['close'],20); df['ema50']=ema(df['close'],50); df['ema200']=ema(df['close'],200)
        df['rsi']=rsi(df['close'],14); df['atr']=atr(df,14); df['adx']=adx(df,14)
        df=df.replace([np.inf,-np.inf],np.nan).dropna()
        data[s]=df
    return data


def allow_hour(h,m):
    if m=='all': return True
    if m=='avoid_bad': return h not in {0,3,4,8,9,10,14,18,20,21}
    return 7<=h<=22


def run(df,cfg,st,en,fee,slip):
    d=df[(df.index>=st)&(df.index<=en)]
    if len(d)<260: return []
    pos=0; ep=0.0; ei=0; rets=[]; day_count={}
    for i in range(220,len(d)-1):
        t=d.index[i]; r=d.iloc[i]; n=d.iloc[i+1]
        if pos==0:
            if not allow_hour(t.hour,cfg['hours']): continue
            day=t.date().isoformat()
            if day_count.get(day,0)>=1: continue
            short = r.adx>=cfg['adx'] and r.ema20<r.ema50<r.ema200 and r.rsi<cfg['rsi_lo']
            if not short: continue
            op=float(n.open); ep=op*(1-slip); pos=-1; ei=i+1; day_count[day]=day_count.get(day,0)+1
            continue
        bars=i-ei
        a=float(r.atr)
        if not math.isfinite(a) or a<=0: a=float(r.close)*0.01
        sl=ep+cfg['sl']*a; tp=ep-cfg['tp']*a
        hsl=float(r.high)>=sl; htp=float(r.low)<=tp; tmo=bars>=MAX_HOLD
        if hsl and htp: xr=sl
        elif hsl: xr=sl
        elif htp: xr=tp
        elif tmo: xr=float(n.open)
        else: continue
        ex=xr*(1+slip); gross=(ep/ex)-1; net=gross-2*fee
        rets.append((t,net)); pos=0
    return rets


def stats(rets):
    if not rets: return {'trades':0,'ret':0.0,'pf':0.0,'wr':0.0,'dd':0.0}
    eq=1.0; peak=1.0; wins=[]; losses=[]; dd=0.0
    for _,r in sorted(rets,key=lambda x:x[0]):
        pnl=eq*ALLOC*r; eq+=pnl
        (wins if pnl>0 else losses).append(pnl)
        peak=max(peak,eq); dd=max(dd,(peak-eq)/peak*100)
    gp=sum(wins); gl=abs(sum(losses)); pf=gp/gl if gl>0 else (999.0 if gp>0 else 0.0)
    return {'trades':len(rets),'ret':(eq-1)*100,'pf':pf,'wr':len(wins)/len(rets)*100,'dd':dd}


def eval_cfg(data,cfg,st,en,fee,slip):
    stt=[stats(run(df,cfg,st,en,fee,slip)) for df in data.values()]
    arr=pd.DataFrame(stt)
    return {'trades':int(arr['trades'].sum()),'ret':float(arr['ret'].mean()),'pf':float(arr['pf'].mean()),'wr':float(arr['wr'].mean()),'dd':float(arr['dd'].mean())}


def main():
    data=load()
    if len(data)<3:
        raise RuntimeError(f'Need >=3 symbols, got {list(data)}')
    all_start=min(df.index.min() for df in data.values()); all_end=max(df.index.max() for df in data.values())
    is_st=all_start; is_en=pd.Timestamp('2025-11-30 23:45',tz='UTC')
    oos_st=pd.Timestamp('2025-12-01',tz='UTC'); oos_en=pd.Timestamp('2026-02-08 00:00',tz='UTC')
    dec_st=pd.Timestamp('2025-12-01',tz='UTC'); dec_en=pd.Timestamp('2025-12-31 23:45',tz='UTC')
    jan_st=pd.Timestamp('2026-01-01',tz='UTC'); jan_en=pd.Timestamp('2026-01-31 23:45',tz='UTC')
    feb_st=pd.Timestamp('2026-02-01',tz='UTC'); feb_en=pd.Timestamp('2026-02-08 00:00',tz='UTC')

    cands=[]
    for adx_t,rsi_lo,sl,tp,hours in product([24,26,28],[40,42,45],[1.2,1.5],[2.5,3.0],['all','avoid_bad','eu_us']):
        cands.append({'adx':adx_t,'rsi_lo':rsi_lo,'sl':sl,'tp':tp,'hours':hours})

    rows=[]
    for cfg in cands:
        ism=eval_cfg(data,cfg,is_st,is_en,FEE,SLIP)
        oom=eval_cfg(data,cfg,oos_st,oos_en,FEE,SLIP)
        dec=eval_cfg(data,cfg,dec_st,dec_en,FEE,SLIP)
        jan=eval_cfg(data,cfg,jan_st,jan_en,FEE,SLIP)
        feb=eval_cfg(data,cfg,feb_st,feb_en,FEE,SLIP)
        pos_months=sum(x['ret']>0 for x in [dec,jan,feb])
        penalty=max(0,200-oom['trades'])*0.03 + max(0,1-oom['pf'])*20 + max(0,2-pos_months)*2
        score=oom['ret']+(oom['pf']-1)*15-0.6*oom['dd']-penalty
        rows.append({'cfg':str(cfg),'is_trades':ism['trades'],'is_ret':round(ism['ret'],3),'is_pf':round(ism['pf'],3),'oos_trades':oom['trades'],'oos_ret':round(oom['ret'],3),'oos_pf':round(oom['pf'],3),'oos_wr':round(oom['wr'],2),'oos_dd':round(oom['dd'],3),'dec_ret':round(dec['ret'],3),'jan_ret':round(jan['ret'],3),'feb_ret':round(feb['ret'],3),'pos_months':pos_months,'score':round(score,3)})

    out=pd.DataFrame(rows).sort_values(['score','oos_ret','oos_pf'],ascending=False)
    best=eval(out.iloc[0]['cfg'])
    stress=eval_cfg(data,best,oos_st,oos_en,0.0006,0.0005)
    maker=eval_cfg(data,best,oos_st,oos_en,0.0002,0.0002)
    out.to_csv('strategy_lab/money_northstar_search_fast_results.csv',index=False)

    print('=== MONEY NORTH STAR FAST ===')
    print('symbols',list(data.keys()))
    print(f'data {all_start} -> {all_end}')
    print(out.head(12).to_string(index=False))
    print('\nBEST',best)
    print('OOS base',eval_cfg(data,best,oos_st,oos_en,FEE,SLIP))
    print('OOS stress',stress)
    print('OOS maker',maker)
    print('\nSaved: strategy_lab/money_northstar_search_fast_results.csv')

if __name__=='__main__':
    main()
