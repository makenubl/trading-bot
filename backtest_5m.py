
import os, sys
sys.path.insert(0, '/Users/ubl/trading-bot')
from dotenv import load_dotenv
load_dotenv()

import pandas as pd
import numpy as np
from binance.client import Client

client = Client(os.getenv('BINANCE_API_KEY'), os.getenv('BINANCE_API_SECRET'))

LEVERAGE = 5
VOLATILE_COINS = ['DOGEUSDT', 'PEPEUSDT', 'SHIBUSDT', 'WIFUSDT', 'FLOKIUSDT', 'BONKUSDT', '1000PEPEUSDT', '1000SHIBUSDT']
TRADING_PAIRS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'DOGEUSDT', 'WIFUSDT', 'BNBUSDT', 'XRPUSDT', 'ARBUSDT']

print("="*70)
print("5-MONTH BACKTEST - ALL VARIABLE COMBINATIONS")
print("="*70)

scenarios = [
    {'SL': 0.8, 'TP': 1.6, 'TRAIL': True, 'T_ACT': 1.5, 'T_CB': 0.8, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'CURRENT'},
    {'SL': 0.5, 'TP': 1.0, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'ULTRA_TIGHT'},
    {'SL': 0.6, 'TP': 1.2, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'TIGHT'},
    {'SL': 0.8, 'TP': 1.6, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'NO_TRAIL'},
    {'SL': 0.8, 'TP': 2.4, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'ASYM_1_3'},
    {'SL': 1.0, 'TP': 2.0, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'WIDER'},
    {'SL': 1.2, 'TP': 2.5, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'ORIGINAL'},
    {'SL': 0.5, 'TP': 1.0, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.50, 'MIN_VOL': 1.2, 'name': 'ULTRA_LOW_SIG'},
    {'SL': 0.5, 'TP': 1.0, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.65, 'MIN_VOL': 1.2, 'name': 'ULTRA_HIGH_SIG'},
    {'SL': 0.5, 'TP': 1.0, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.0, 'name': 'ULTRA_LOW_VOL'},
    {'SL': 0.5, 'TP': 1.0, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.5, 'name': 'ULTRA_HIGH_VOL'},
    {'SL': 0.4, 'TP': 0.8, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'MICRO_SCALP'},
    {'SL': 0.6, 'TP': 1.8, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'TIGHT_1_3'},
    {'SL': 0.5, 'TP': 1.5, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'ULTRA_1_3'},
    {'SL': 0.8, 'TP': 1.6, 'TRAIL': True, 'T_ACT': 6.0, 'T_CB': 0.4, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'LATE_TRAIL'},
    {'SL': 0.6, 'TP': 1.0, 'TRAIL': False, 'T_ACT': 0, 'T_CB': 0, 'MIN_SIG': 0.60, 'MIN_VOL': 1.2, 'name': 'BALANCED'},
]

def fetch_data(symbol):
    try:
        all_k = []
        end = None
        for _ in range(4):
            p = {'symbol': symbol, 'interval': '1h', 'limit': 1000}
            if end: p['endTime'] = end
            k = client.futures_klines(**p)
            if not k: break
            all_k = k + all_k
            end = k[0][0] - 1
        if len(all_k) < 1000: return None
        df = pd.DataFrame(all_k, columns=['ts','o','h','l','c','v','ct','qv','t','tb','tq','i'])
        df['ts'] = pd.to_datetime(df['ts'], unit='ms')
        df.set_index('ts', inplace=True)
        df = df[~df.index.duplicated(keep='first')]
        for col in ['o','h','l','c','v']: df[col] = df[col].astype(float)
        df = df.rename(columns={'o':'open','h':'high','l':'low','c':'close','v':'volume'})
        return df.sort_index()
    except: return None

def add_ind(df):
    delta = df['close'].diff()
    gain = (delta.where(delta > 0, 0)).rolling(14).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(14).mean()
    df['rsi'] = 100 - (100 / (1 + gain/loss))
    df['ema20'] = df['close'].ewm(span=20).mean()
    df['ema50'] = df['close'].ewm(span=50).mean()
    df['trend'] = np.where(df['ema20'] > df['ema50'], 1, -1)
    e12, e26 = df['close'].ewm(span=12).mean(), df['close'].ewm(span=26).mean()
    df['macd_hist'] = (e12 - e26) - (e12 - e26).ewm(span=9).mean()
    s20, st20 = df['close'].rolling(20).mean(), df['close'].rolling(20).std()
    df['bb_pos'] = (df['close'] - (s20 - 2*st20)) / (4*st20)
    df['vol_ratio'] = df['volume'] / df['volume'].rolling(20).mean()
    return df.dropna()

def sim(df, idx, side, ep, sl, tp, trail, t_act, t_cb):
    sl_p = ep * (1 - sl/100) if side == 'LONG' else ep * (1 + sl/100)
    tp_p = ep * (1 + tp/100) if side == 'LONG' else ep * (1 - tp/100)
    cur_sl, t_on = sl_p, False
    for i in range(idx + 1, min(idx + 24, len(df))):
        h, l, c = df.iloc[i]['high'], df.iloc[i]['low'], df.iloc[i]['close']
        pf = ((c - ep) / ep if side == 'LONG' else (ep - c) / ep) * 100 * LEVERAGE
        if trail and pf >= t_act:
            t_on = True
            ns = c * (1 - t_cb/100) if side == 'LONG' else c * (1 + t_cb/100)
            if (side == 'LONG' and ns > cur_sl) or (side == 'SHORT' and ns < cur_sl): cur_sl = ns
        if side == 'LONG':
            if l <= cur_sl: return ((cur_sl - ep) / ep) * 100 * LEVERAGE, 'T' if t_on else 'S'
            if h >= tp_p: return tp * LEVERAGE, 'P'
        else:
            if h >= cur_sl: return ((ep - cur_sl) / ep) * 100 * LEVERAGE, 'T' if t_on else 'S'
            if l <= tp_p: return tp * LEVERAGE, 'P'
    fc = df.iloc[min(idx + 23, len(df)-1)]['close']
    return ((fc - ep) / ep if side == 'LONG' else (ep - fc) / ep) * 100 * LEVERAGE, 'O'

def sig(row, prev, vol, ms, mv):
    ls, ss = 0.0, 0.0
    rsi, tr = row.get('rsi', 50), row.get('trend', 0)
    if tr == 1: ls += 0.25
    elif tr == -1: ss += 0.25
    if rsi < 30: ls += 0.15
    elif rsi > 70: ss += 0.15
    if rsi < 35: ss = 0
    elif rsi > 65: ls = 0
    mh, pmh = row.get('macd_hist', 0), prev.get('macd_hist', 0)
    if mh > 0 and mh > pmh: ls += 0.10
    elif mh < 0 and mh < pmh: ss += 0.10
    bb = row.get('bb_pos', 0.5)
    if bb < 0.1: ls += 0.15
    elif bb > 0.9: ss += 0.15
    vr = row.get('vol_ratio', 1)
    if vr >= mv:
        if ls > ss: ls += 0.10
        elif ss > ls: ss += 0.10
    th = ms - 0.10 if vol else ms
    if ls > ss and ls >= th: return 'LONG'
    elif ss > ls and ss >= th: return 'SHORT'
    return None

print("\nFetching 5 months data...")
data = {}
for s in TRADING_PAIRS:
    print(f"  {s}...", end=" ", flush=True)
    df = fetch_data(s)
    if df is not None and len(df) > 500:
        try:
            df = add_ind(df)
            data[s] = df
            print(f"OK ({len(df)} bars, {df.index[0].strftime('%Y-%m-%d')} to {df.index[-1].strftime('%Y-%m-%d')})")
        except: print("err")
    else: print("skip")

print(f"\nLoaded {len(data)} pairs, testing {len(scenarios)} scenarios...")
print("="*70)

results = []
for sc in scenarios:
    trades = []
    for sym, df in data.items():
        vol = sym in VOLATILE_COINS
        li = 0
        for i in range(60, len(df) - 24, 2):
            if i < li + 4: continue
            row, prev = df.iloc[i].to_dict(), df.iloc[i-1].to_dict()
            s = sig(row, prev, vol, sc['MIN_SIG'], sc['MIN_VOL'])
            if s:
                pnl, ex = sim(df, i, s, row['close'], sc['SL'], sc['TP'], sc['TRAIL'], sc['T_ACT'], sc['T_CB'])
                trades.append({'pnl': pnl, 'ex': ex})
                li = i
    if trades:
        w = [t for t in trades if t['pnl'] > 0]
        l = [t for t in trades if t['pnl'] <= 0]
        pnl = sum(t['pnl'] for t in trades)
        gp = sum(t['pnl'] for t in w) if w else 0
        gl = abs(sum(t['pnl'] for t in l)) if l else 1
        results.append({
            'name': sc['name'], 'p': sc,
            'n': len(trades), 'w': len(w), 'wr': len(w)/len(trades)*100,
            'pnl': pnl, 'pf': gp/gl if gl > 0 else 0,
            'aw': gp/len(w) if w else 0, 'al': sum(t['pnl'] for t in l)/len(l) if l else 0,
            'tp': len([t for t in trades if t['ex']=='P']),
            'sl': len([t for t in trades if t['ex']=='S']),
            'tr': len([t for t in trades if t['ex']=='T'])
        })

results.sort(key=lambda x: x['pnl'], reverse=True)

print("\n" + "="*70)
print("RESULTS RANKED BY PnL")
print("="*70)
print(f"\n{'#':<3} {'Scenario':<18} {'PnL':>9} {'WR':>7} {'PF':>6} {'Trades':>7} {'TP':>5} {'SL':>5}")
print("-"*70)
for i, r in enumerate(results, 1):
    print(f"{i:<3} {r['name']:<18} {r['pnl']:>+8.1f}% {r['wr']:>6.1f}% {r['pf']:>5.2f} {r['n']:>7} {r['tp']:>5} {r['sl']:>5}")

print("\n" + "="*70)
print("TOP 3 DETAILED")
print("="*70)
for i, r in enumerate(results[:3], 1):
    p = r['p']
    print(f"\n#{i} {r['name']}")
    print(f"   SL={p['SL']}% TP={p['TP']}% Trail={p['TRAIL']} MinSig={p['MIN_SIG']} MinVol={p['MIN_VOL']}")
    print(f"   {r['n']} trades, {r['wr']:.1f}% WR, PnL={r['pnl']:+.1f}%, PF={r['pf']:.2f}")
    print(f"   AvgWin=+{r['aw']:.2f}% AvgLoss={r['al']:.2f}%")

cur = next((r for r in results if r['name'] == 'CURRENT'), None)
best = results[0]
if cur:
    print("\n" + "="*70)
    print("RECOMMENDATION")
    print("="*70)
    print(f"\nCURRENT: #{results.index(cur)+1} with {cur['pnl']:+.1f}%")
    print(f"BEST: #{1} {best['name']} with {best['pnl']:+.1f}%")
    print(f"IMPROVEMENT: {best['pnl'] - cur['pnl']:+.1f}%")
    bp = best['p']
    print(f"\nRECOMMENDED:")
    print(f"  SL: 0.8 -> {bp['SL']}")
    print(f"  TP: 1.6 -> {bp['TP']}")
    print(f"  TRAILING: True -> {bp['TRAIL']}")
    print(f"  MIN_SIGNAL: 0.60 -> {bp['MIN_SIG']}")
    print(f"  MIN_VOLUME: 1.2 -> {bp['MIN_VOL']}")
