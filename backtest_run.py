#!/usr/bin/env python3
import os, sys, json
import pandas as pd
import numpy as np
from datetime import datetime
from dotenv import load_dotenv
load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from binance.client import Client
from config import settings
from config.pairs import TRADING_PAIRS
from indicators.technical import TechnicalIndicators

VOLATILE_COINS = ['DOGEUSDT', 'PEPEUSDT', 'SHIBUSDT', 'WIFUSDT', 'FLOKIUSDT', 'BONKUSDT']

print("="*70)
print("COMPREHENSIVE SETTINGS BACKTEST")
print("="*70)
print(f"SL: {settings.DEFAULT_STOP_LOSS_PCT}% | TP: {settings.DEFAULT_TAKE_PROFIT_PCT}%")
print(f"MIN_SIGNAL: {settings.MIN_SIGNAL_STRENGTH} | VOLATILE: {settings.MIN_SIGNAL_STRENGTH_VOLATILE}")
print(f"MIN_VOLUME_RATIO: {settings.MIN_VOLUME_RATIO} | LEVERAGE: {settings.LEVERAGE}")
print(f"Pairs: {len(TRADING_PAIRS)} | Volatile: {len(VOLATILE_COINS)}")

client = Client(os.getenv('BINANCE_API_KEY'), os.getenv('BINANCE_API_SECRET'))

def fetch_data(symbol, days=7):
    try:
        k = client.futures_klines(symbol=symbol, interval='15m', limit=days*24*4)
        df = pd.DataFrame(k, columns=['ts','o','h','l','c','v','ct','qv','t','tb','tq','i'])
        df['ts'] = pd.to_datetime(df['ts'], unit='ms')
        df.set_index('ts', inplace=True)
        for col in ['o','h','l','c','v']: df[col] = df[col].astype(float)
        df = df.rename(columns={'o':'open','h':'high','l':'low','c':'close','v':'volume'})
        return df
    except: return None

def simulate(df, entry_idx, side, entry_price, sl_pct, tp_pct):
    sl = entry_price * (1 - sl_pct/100) if side == 'LONG' else entry_price * (1 + sl_pct/100)
    tp = entry_price * (1 + tp_pct/100) if side == 'LONG' else entry_price * (1 - tp_pct/100)
    for i in range(entry_idx + 1, min(entry_idx + 48, len(df))):
        h, l = df.iloc[i]['high'], df.iloc[i]['low']
        if side == 'LONG':
            if l <= sl: return -sl_pct * settings.LEVERAGE, 'SL'
            if h >= tp: return tp_pct * settings.LEVERAGE, 'TP'
        else:
            if h >= sl: return -sl_pct * settings.LEVERAGE, 'SL'
            if l <= tp: return tp_pct * settings.LEVERAGE, 'TP'
    ep = df.iloc[min(entry_idx + 48, len(df) - 1)]['close']
    pnl = ((ep - entry_price) / entry_price if side == 'LONG' else (entry_price - ep) / entry_price) * 100 * settings.LEVERAGE
    return pnl, 'TIMEOUT'

print("")
print("="*70)
print("PART 1: BACKTEST WHITELISTED COINS (7 Days)")
print("="*70)

all_trades = []
for symbol in TRADING_PAIRS:
    print(f"{symbol}...", end=" ", flush=True)
    df = fetch_data(symbol, 7)
    if df is None or len(df) < 100: print("skip"); continue
    try: df = TechnicalIndicators.add_all_indicators(df)
    except: print("err"); continue
    is_vol = symbol in VOLATILE_COINS
    trades = []
    last_i = 0
    for i in range(60, len(df) - 48, 4):
        if i < last_i + 8: continue
        row = df.iloc[i]
        prev = df.iloc[i-1]
        ls, ss = 0.0, 0.0
        rsi = row.get('rsi', 50)
        trend = row.get('trend', 0)
        if trend == 1: ls += 0.25
        elif trend == -1: ss += 0.25
        if rsi < 30: ls += 0.15
        elif rsi > 70: ss += 0.15
        if rsi < 35: ss = 0
        elif rsi > 65: ls = 0
        mh = row.get('macd_hist', 0)
        pmh = prev.get('macd_hist', 0)
        if mh > 0 and mh > pmh: ls += 0.10
        elif mh < 0 and mh < pmh: ss += 0.10
        bb = row.get('bb_position', 0.5)
        if bb < 0.1: ls += 0.15
        elif bb > 0.9: ss += 0.15
        vr = row.get('volume_ratio', 1)
        if vr >= settings.MIN_VOLUME_RATIO:
            if ls > ss: ls += 0.10
            elif ss > ls: ss += 0.10
        adx = row.get('adx', 25)
        if adx < 20: ls *= 0.8; ss *= 0.8
        th = settings.MIN_SIGNAL_STRENGTH_VOLATILE if is_vol else settings.MIN_SIGNAL_STRENGTH
        sig = None
        if ls > ss and ls >= th: sig = 'LONG'
        elif ss > ls and ss >= th: sig = 'SHORT'
        if sig:
            pnl, ex = simulate(df, i, sig, row['close'], settings.DEFAULT_STOP_LOSS_PCT, settings.DEFAULT_TAKE_PROFIT_PCT)
            trades.append({'symbol': symbol, 'side': sig, 'pnl': pnl, 'exit': ex})
            last_i = i
    if trades:
        w = len([t for t in trades if t['pnl'] > 0])
        p = sum(t['pnl'] for t in trades)
        print(f"{len(trades)}T, {w}W ({100*w/len(trades):.0f}%), {p:+.1f}%")
        all_trades.extend(trades)
    else: print("0T")

if all_trades:
    print("")
    print("-"*50)
    wins = [t for t in all_trades if t['pnl'] > 0]
    losses = [t for t in all_trades if t['pnl'] <= 0]
    print(f"TOTAL: {len(all_trades)} trades | WR: {100*len(wins)/len(all_trades):.1f}%")
    if wins: print(f"Avg Win: +{sum(t['pnl'] for t in wins)/len(wins):.2f}%")
    if losses: print(f"Avg Loss: {sum(t['pnl'] for t in losses)/len(losses):.2f}%")
    print(f"Total PnL: {sum(t['pnl'] for t in all_trades):+.1f}%")
    tp = len([t for t in all_trades if t['exit'] == 'TP'])
    sl = len([t for t in all_trades if t['exit'] == 'SL'])
    to = len([t for t in all_trades if t['exit'] == 'TIMEOUT'])
    print(f"Exits: TP={tp}, SL={sl}, Timeout={to}")

print("")
print("="*70)
print("PART 2: LAST 50% TRADES FROM LOG")
print("="*70)

try:
    with open('data/risk_state.json', 'r') as f: data = json.load(f)
    trades = data.get('trade_history', [])
    half = len(trades) // 2
    last = trades[half:]
    print(f"Total: {len(trades)} | Analyzing last 50%: {len(last)}")
    
    def gp(t): return t.get('pnl_percent', t.get('pnl_pct', 0))
    def gd(t): return t.get('pnl_usdt', t.get('pnl', 0))
    
    wins = [t for t in last if gp(t) > 0]
    losses = [t for t in last if gp(t) < 0]
    print(f"WR: {len(wins)}/{len(last)} = {100*len(wins)/len(last):.1f}%")
    print(f"Total PnL: ${sum(gd(t) for t in last):.2f} ({sum(gp(t) for t in last):.2f}%)")
    
    sl_acc = settings.DEFAULT_STOP_LOSS_PCT * settings.LEVERAGE
    slipped = [t for t in last if gp(t) < -sl_acc]
    print(f"Slippage (>{sl_acc}%): {len(slipped)} trades")
    
    if slipped:
        actual = sum(gd(t) for t in slipped)
        expected = sum(-sl_acc * (gd(t) / gp(t)) for t in slipped if gp(t) != 0)
        print(f"  Slippage Cost: ${abs(actual - expected):.2f}")
    
    corrected = 0
    for t in last:
        p, d = gp(t), gd(t)
        if p < -sl_acc and p != 0:
            corrected += -sl_acc * abs(d / p)
        else:
            corrected += d
    print(f"If SL worked: ${corrected:.2f} (vs ${sum(gd(t) for t in last):.2f})")
except Exception as e:
    print(f"Error: {e}")

print("")
print("="*70)
print("DONE")
print("="*70)