#!/usr/bin/env python3
"""18-Month Backtest for 5 Major Coins"""
import os, sys, pandas as pd
from datetime import datetime, timedelta
from dotenv import load_dotenv
load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from binance.client import Client
from strategies.strategy import MultiFactorStrategy

TEST_PAIRS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'BNBUSDT']
CAPITAL, LEVERAGE, SL, TP = 25.0, 5, 1.2, 2.5

def fetch_data(client, symbol, months=18):
    print(f"  Fetching {symbol}...", end=" ", flush=True)
    all_k = []
    end = datetime.now()
    for _ in range(months):
        try:
            k = client.futures_klines(symbol=symbol, interval='1h', endTime=int(end.timestamp()*1000), limit=720)
            if not k: break
            all_k = k + all_k
            end = datetime.fromtimestamp(k[0][0]/1000) - timedelta(hours=1)
        except: break
    if not all_k: return None
    df = pd.DataFrame(all_k, columns=['ts','o','h','l','c','v','ct','qv','t','tb','tq','i'])
    df['ts'] = pd.to_datetime(df['ts'], unit='ms')
    for c in ['o','h','l','c','v']: df[c] = df[c].astype(float)
    df = df.rename(columns={'ts':'timestamp','o':'open','h':'high','l':'low','c':'close','v':'volume'})
    df = df.drop_duplicates('timestamp').sort_values('timestamp')
    print(f"{len(df)} candles")
    return df

def simulate(strat, df, sym):
    trades, pos = [], None
    for i in range(100, len(df)-24, 4):
        h, p, t = df.iloc[:i+1].copy(), df.iloc[i]['close'], df.iloc[i]['timestamp']
        try: sig = strat.analyze(h, sym)
        except: continue
        if pos:
            e = pos['e']
            if pos['s']=='LONG': pnl = (p-e)/e*100; sl_hit = p <= e*(1-SL/100); tp_hit = p >= e*(1+TP/100)
            else: pnl = (e-p)/e*100; sl_hit = p >= e*(1+SL/100); tp_hit = p <= e*(1-TP/100)
            reason = 'TP' if tp_hit else ('SL' if sl_hit else ('TIMEOUT' if i-pos['i']>48 else None))
            if reason:
                pnl = TP if reason=='TP' else (-SL if reason=='SL' else pnl)
                trades.append({'sym':sym,'side':pos['s'],'pnl':pnl,'reason':reason,'time':t})
                pos = None
        if not pos and sig.signal_type.name in ['LONG','SHORT'] and sig.strength >= 0.60:
            pos = {'s':sig.signal_type.name,'e':p,'i':i}
    return trades

def run():
    print("\n"+"="*60+"\n  18-MONTH BACKTEST - 5 MAJORS\n"+"="*60)
    client = Client(os.environ.get('BINANCE_API_KEY'), os.environ.get('BINANCE_API_SECRET'))
    strat = MultiFactorStrategy()
    all_t = []
    for sym in TEST_PAIRS:
        df = fetch_data(client, sym)
        if df is not None and len(df)>200:
            t = simulate(strat, df, sym)
            all_t.extend(t)
            print(f"    {sym}: {len(t)} trades")
    if not all_t: print("No trades!"); return
    wins = [t for t in all_t if t['pnl']>0]
    losses = [t for t in all_t if t['pnl']<=0]
    wr = len(wins)/len(all_t)*100
    total_pnl = sum(t['pnl'] for t in all_t)
    avg_w = sum(t['pnl'] for t in wins)/len(wins) if wins else 0
    avg_l = sum(t['pnl'] for t in losses)/len(losses) if losses else 0
    cap = CAPITAL
    for t in all_t: cap += cap*0.01*(t['pnl']/SL)*LEVERAGE
    print(f"\n{'='*60}\n  RESULTS\n{'='*60}")
    print(f"Total: {len(all_t)} | Wins: {len(wins)} ({wr:.1f}%) | Losses: {len(losses)}")
    print(f"Avg Win: +{avg_w:.2f}% | Avg Loss: {avg_l:.2f}%")
    print(f"Total PnL: {total_pnl:+.1f}%")
    print(f"\nStarting: ${CAPITAL} → Final: ${cap:.2f}")
    print(f"Return: {((cap/CAPITAL)-1)*100:.1f}%")
    for sym in TEST_PAIRS:
        st = [t for t in all_t if t['sym']==sym]
        if st:
            sw = len([t for t in st if t['pnl']>0])
            print(f"{sym}: {len(st)} trades, WR: {sw/len(st)*100:.1f}%, PnL: {sum(t['pnl'] for t in st):+.1f}%")

if __name__ == '__main__': run()
