#!/usr/bin/env python3
"""
DEEP FLAW ANALYSIS — v2.5.0 OPTIMAL (standalone)
Runs 150-day simulation and analyzes every angle for hidden risks.
No dependency on optimize.py — self-contained.
"""
import sys, os
sys.path.insert(0, '/Users/ubl/trading-bot')
os.chdir('/Users/ubl/trading-bot')
from dotenv import load_dotenv
load_dotenv()

import pandas as pd
import numpy as np
from pathlib import Path
import math

# ─── v2.5.0 Settings ────────────────────────────────────────────────────────
LEVERAGE = 5
STOP_LOSS_PCT = 0.8
TAKE_PROFIT_PCT = 6.0
BREAKEVEN_ACTIVATION_PCT = 99.0
BREAKEVEN_BUFFER_PCT = 0.1
MIN_SIGNAL_STRENGTH = 0.45
MIN_SIGNAL_STRENGTH_VOLATILE = 0.40
STARTING_CAPITAL = 40.0
RISK_PER_TRADE_PCT = 0.5
MAX_POSITION_SIZE_PCT = 15
TRADING_FEE_PCT = 0.04
TRADE_COOLDOWN_MINUTES = 60
MAX_OPEN_POSITIONS = 5
MIN_ADX_THRESHOLD = 25
MIN_VOLUME_RATIO = 0.5
RSI_OVERSOLD = 45
RSI_OVERBOUGHT = 55
BAD_TRADING_HOURS = [0, 3, 4, 6, 20, 21]  # v2.6.0
BAD_TRADING_DAYS = [0, 2, 4, 6]  # v2.6.0 added Sunday

TEST_COINS = [
    'DOGEUSDT','1000FLOKIUSDT','1000PEPEUSDT','SOLUSDT','WIFUSDT',
    'XRPUSDT','NEARUSDT','DOTUSDT','ALGOUSDT',
]

# ─── Load cached data ────────────────────────────────────────────────────────
cache_dir = Path('data/cache')

def load_cached(symbol, interval):
    p = cache_dir / f"{symbol}_{interval}.parquet"
    if p.exists():
        df = pd.read_parquet(p)
        df.index = pd.to_datetime(df.index)
        for col in ['open','high','low','close','volume']:
            if col in df.columns:
                df[col] = df[col].astype(float)
        return df
    return None

def add_indicators(df):
    c = df['close']
    df['ema9'] = c.ewm(span=9).mean()
    df['ema21'] = c.ewm(span=21).mean()
    df['ema50'] = c.ewm(span=50).mean()
    delta = c.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    df['rsi'] = 100 - (100 / (1 + rs))
    df['bb_mid'] = c.rolling(20).mean()
    std = c.rolling(20).std()
    df['bb_upper'] = df['bb_mid'] + 2 * std
    df['bb_lower'] = df['bb_mid'] - 2 * std
    ema12 = c.ewm(span=12).mean()
    ema26 = c.ewm(span=26).mean()
    df['macd'] = ema12 - ema26
    df['macd_signal'] = df['macd'].ewm(span=9).mean()
    df['macd_histogram'] = df['macd'] - df['macd_signal']
    h, l = df['high'], df['low']
    tr = pd.concat([h-l, (h-c.shift()).abs(), (l-c.shift()).abs()], axis=1).max(axis=1)
    df['atr'] = tr.rolling(14).mean()
    df['vol_ma'] = df['volume'].rolling(20).mean()
    df['vol_ratio'] = df['volume'] / df['vol_ma'].replace(0, np.nan)
    plus_dm = h.diff().clip(lower=0)
    minus_dm = (-l.diff()).clip(lower=0)
    mask = plus_dm < minus_dm
    plus_dm[mask] = 0
    minus_dm[~mask] = 0
    atr14 = tr.rolling(14).mean()
    plus_di = 100 * (plus_dm.rolling(14).mean() / atr14.replace(0, np.nan))
    minus_di = 100 * (minus_dm.rolling(14).mean() / atr14.replace(0, np.nan))
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan))
    df['adx'] = dx.rolling(14).mean()
    return df

print("📁 Loading data...")
btc_daily = load_cached('BTCUSDT', '1d')
btc_daily['ema50'] = btc_daily['close'].ewm(span=50).mean()
btc_daily['ema200'] = btc_daily['close'].ewm(span=200).mean()

regimes = {}
for dt in btc_daily.index:
    row = btc_daily.loc[:dt].iloc[-1]
    if row['ema50'] < row['ema200']:
        regimes[dt.date()] = 'BEAR'
    elif row['ema50'] > row['ema200'] * 1.02:
        regimes[dt.date()] = 'BULL'
    else:
        regimes[dt.date()] = 'SIDEWAYS'

def get_regime(dt):
    d = dt.date() if hasattr(dt, 'date') else dt
    dates = sorted([x for x in regimes.keys() if x <= d])
    return regimes[dates[-1]] if dates else 'UNKNOWN'

coin_data = {}
for sym in TEST_COINS:
    df15 = load_cached(sym, '15m')
    df1h = load_cached(sym, '1h')
    if df15 is not None and df1h is not None:
        df15 = add_indicators(df15)
        df1h = add_indicators(df1h)
        coin_data[sym] = {'15m': df15, '1h': df1h}

print(f"   Loaded {len(coin_data)} coins")

# ─── Signal Generation ──────────────────────────────────────────────────────
def generate_signal(row_15m, row_1h, symbol):
    close = row_15m['close']
    rsi = row_15m['rsi']
    ema9 = row_15m['ema9']
    ema21 = row_15m['ema21']
    macd_hist = row_15m['macd_histogram']
    bb_lower = row_15m['bb_lower']
    bb_upper = row_15m['bb_upper']
    vol_ratio = row_15m.get('vol_ratio', 1.0)
    adx = row_15m.get('adx', 25)
    if any(pd.isna(x) for x in [rsi, ema9, ema21, macd_hist, bb_lower, bb_upper]):
        return 0, 0
    if pd.isna(adx): adx = 25
    if pd.isna(vol_ratio): vol_ratio = 1.0
    long_score = 0.0
    short_score = 0.0
    if rsi < RSI_OVERSOLD: long_score += 0.25
    if rsi > RSI_OVERBOUGHT: short_score += 0.25
    if ema9 > ema21: long_score += 0.2
    if ema9 < ema21: short_score += 0.2
    if macd_hist > 0: long_score += 0.2
    if macd_hist < 0: short_score += 0.2
    if close < bb_lower: long_score += 0.2
    if close > bb_upper: short_score += 0.2
    if vol_ratio > MIN_VOLUME_RATIO:
        long_score += 0.15
        short_score += 0.15
    if not pd.isna(row_1h.get('ema9', np.nan)) and not pd.isna(row_1h.get('ema21', np.nan)):
        if row_1h['ema9'] > row_1h['ema21']: long_score += 0.1
        if row_1h['ema9'] < row_1h['ema21']: short_score += 0.1
    if MIN_ADX_THRESHOLD > 0 and adx < MIN_ADX_THRESHOLD:
        return 0, 0
    volatile = any(v in symbol for v in ['DOGE','PEPE','SHIB','WIF','FLOKI','BONK'])
    min_str = MIN_SIGNAL_STRENGTH_VOLATILE if volatile else MIN_SIGNAL_STRENGTH
    if long_score < min_str: long_score = 0
    if short_score < min_str: short_score = 0
    return long_score, short_score

# ─── Simulation ──────────────────────────────────────────────────────────────
print("🔄 Running simulation...")
all_times = set()
for sym, data in coin_data.items():
    all_times.update(data['15m'].index)
test_times = sorted(all_times)

# Limit to 150 days from latest data (matching backtest)
from datetime import datetime, timedelta
cutoff = pd.Timestamp(datetime.now() - timedelta(days=150))
test_times = [t for t in test_times if t >= cutoff]
print(f"   {len(test_times)} time steps from {test_times[0]} to {test_times[-1]}")

capital = STARTING_CAPITAL
open_positions = []
closed_trades = []
cooldowns = {}

for t in test_times:
    regime = get_regime(t)
    hour = t.hour
    dow = t.weekday()

    # Check exits
    for pos in open_positions[:]:
        sym = pos['symbol']
        if sym not in coin_data or t not in coin_data[sym]['15m'].index:
            continue
        candle = coin_data[sym]['15m'].loc[t]

        if not pos.get('be_active') and BREAKEVEN_ACTIVATION_PCT < 50:
            if pos['side'] == 'SHORT':
                unr = ((pos['entry'] - candle['low']) / pos['entry']) * 100
            else:
                unr = ((candle['high'] - pos['entry']) / pos['entry']) * 100
            if unr >= BREAKEVEN_ACTIVATION_PCT:
                pos['be_active'] = True
                if pos['side'] == 'LONG':
                    pos['sl'] = pos['entry'] * (1 + BREAKEVEN_BUFFER_PCT / 100)
                else:
                    pos['sl'] = pos['entry'] * (1 - BREAKEVEN_BUFFER_PCT / 100)

        exit_price = None
        exit_reason = None
        if pos['side'] == 'SHORT':
            if candle['high'] >= pos['sl']:
                exit_price = pos['sl']; exit_reason = 'BE' if pos.get('be_active') else 'SL'
            elif candle['low'] <= pos['tp']:
                exit_price = pos['tp']; exit_reason = 'TP'
        else:
            if candle['low'] <= pos['sl']:
                exit_price = pos['sl']; exit_reason = 'BE' if pos.get('be_active') else 'SL'
            elif candle['high'] >= pos['tp']:
                exit_price = pos['tp']; exit_reason = 'TP'

        if exit_price:
            if pos['side'] == 'SHORT':
                pnl = pos['qty'] * (pos['entry'] - exit_price)
            else:
                pnl = pos['qty'] * (exit_price - pos['entry'])
            fee = pos['qty'] * exit_price * TRADING_FEE_PCT / 100
            pnl -= fee
            capital += pnl
            closed_trades.append({
                'symbol': sym, 'side': pos['side'],
                'entry': pos['entry'], 'exit': exit_price,
                'pnl': pnl, 'reason': exit_reason,
                'entry_time': str(pos['entry_time']),
                'exit_time': str(t), 'qty': pos['qty'],
            })
            open_positions.remove(pos)
            cooldowns[sym] = t

    # Check entries
    if regime == 'BULL': continue
    if hour in BAD_TRADING_HOURS: continue
    if dow in BAD_TRADING_DAYS: continue
    if len(open_positions) >= MAX_OPEN_POSITIONS: continue

    for sym, data in coin_data.items():
        if sym in [p['symbol'] for p in open_positions]: continue
        if len(open_positions) >= MAX_OPEN_POSITIONS: break
        if t not in data['15m'].index: continue
        if sym in cooldowns:
            if (t - cooldowns[sym]).total_seconds() / 60 < TRADE_COOLDOWN_MINUTES: continue
        row_15m = data['15m'].loc[t]
        h_times = data['1h'].index[data['1h'].index <= t]
        if len(h_times) == 0: continue
        row_1h = data['1h'].loc[h_times[-1]]
        long_s, short_s = generate_signal(row_15m, row_1h, sym)
        if regime == 'BEAR': long_s = 0
        if short_s > long_s and short_s > 0:
            side = 'SHORT'; entry = row_15m['close']
            sl = entry * (1 + STOP_LOSS_PCT / 100); tp = entry * (1 - TAKE_PROFIT_PCT / 100)
        elif long_s > short_s and long_s > 0:
            side = 'LONG'; entry = row_15m['close']
            sl = entry * (1 - STOP_LOSS_PCT / 100); tp = entry * (1 + TAKE_PROFIT_PCT / 100)
        else: continue
        risk_amount = capital * RISK_PER_TRADE_PCT / 100
        stop_dist = abs(entry - sl) / entry
        if stop_dist <= 0: continue
        position_value = risk_amount / stop_dist
        max_val = capital * MAX_POSITION_SIZE_PCT / 100 * LEVERAGE
        position_value = min(position_value, max_val)
        qty = position_value / entry
        fee = qty * entry * TRADING_FEE_PCT / 100
        capital -= fee
        open_positions.append({
            'symbol': sym, 'side': side, 'entry': entry,
            'sl': sl, 'tp': tp, 'qty': qty,
            'entry_time': t, 'be_active': False,
        })

print(f"   Done: {len(closed_trades)} trades")

# ═══════════════════════════════════════════════════════════════════════════════
# ANALYSIS
# ═══════════════════════════════════════════════════════════════════════════════
df = pd.DataFrame(closed_trades)
total_pnl = df['pnl'].sum()
wins = df[df['pnl'] > 0]
losses = df[df['pnl'] < 0]

print(f"\n{'='*80}")
print(f"  DEEP FLAW ANALYSIS — v2.5.0 OPTIMAL ({len(closed_trades)} trades, ${total_pnl:.2f})")
print(f"{'='*80}")

# 1. DRAWDOWN
cumulative = df['pnl'].cumsum()
running_max = cumulative.cummax()
drawdown = cumulative - running_max
print(f"\n1. 📉 DRAWDOWN ANALYSIS:")
print(f"   Max drawdown: ${drawdown.min():.2f}")
print(f"   At trade #: {drawdown.idxmin()}")
in_dd = False; dd_count = 0
for v in drawdown:
    if v < -3 and not in_dd: in_dd = True; dd_count += 1
    elif v >= -0.5: in_dd = False
print(f"   Drawdown periods > $3: {dd_count}")

# 2. LOSING STREAKS
streaks = []; cur = 0
for p in df['pnl']:
    if p < 0: cur += 1
    else:
        if cur > 0: streaks.append(cur)
        cur = 0
if cur > 0: streaks.append(cur)
print(f"\n2. 🔴 LOSING STREAKS:")
print(f"   Max: {max(streaks)} trades in a row")
print(f"   Avg: {np.mean(streaks):.1f}")
print(f"   > 10: {sum(1 for s in streaks if s > 10)}")
print(f"   > 15: {sum(1 for s in streaks if s > 15)}")
print(f"   > 20: {sum(1 for s in streaks if s > 20)}")
max_streak = max(streaks); scnt = 0; worst_si = 0; si = 0
for i, p in enumerate(df['pnl']):
    if p < 0:
        if scnt == 0: si = i
        scnt += 1
        if scnt == max_streak: worst_si = si
    else: scnt = 0
worst_pnl = df.iloc[worst_si:worst_si+max_streak]['pnl'].sum()
print(f"   Worst streak: {max_streak} trades = ${worst_pnl:.2f}")

# 3. MONTHLY
print(f"\n3. 📅 MONTHLY BREAKDOWN:")
df['month'] = pd.to_datetime(df['entry_time']).dt.to_period('M')
for m, g in df.groupby('month'):
    w = (g['pnl'] > 0).sum(); wr = w/len(g)*100; pnl = g['pnl'].sum()
    marker = "✅" if pnl > 0 else "❌"
    print(f"   {marker} {m}: {len(g):3d} trades, {wr:.1f}% WR, ${pnl:+.2f}")

# 4. HOUR OF DAY
print(f"\n4. ⏰ HOUR ANALYSIS (UTC) — looking for hidden bad hours:")
df['hour'] = pd.to_datetime(df['entry_time']).dt.hour
for h in range(24):
    hg = df[df['hour'] == h]
    if len(hg) > 0:
        pnl = hg['pnl'].sum(); wr = (hg['pnl']>0).sum()/len(hg)*100
        marker = "🔴" if pnl < -1 else ("🟢" if pnl > 2 else "⚪")
        blocked = " 🚫BLOCKED" if h in BAD_TRADING_HOURS else ""
        print(f"   {marker} {h:02d}:00 — {len(hg):3d} trades, {wr:5.1f}% WR, ${pnl:+7.2f}{blocked}")

# 5. DAY OF WEEK
print(f"\n5. 📆 DAY OF WEEK:")
df['dow'] = pd.to_datetime(df['entry_time']).dt.dayofweek
days_names = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun']
for d in range(7):
    dg = df[df['dow'] == d]
    if len(dg) > 0:
        pnl = dg['pnl'].sum(); wr = (dg['pnl']>0).sum()/len(dg)*100
        blocked = " 🚫BLOCKED" if d in BAD_TRADING_DAYS else ""
        marker = "✅" if pnl > 0 else "❌"
        print(f"   {marker} {days_names[d]:3s}: {len(dg):3d} trades, {wr:5.1f}% WR, ${pnl:+7.2f}{blocked}")

# 6. COIN ANALYSIS
print(f"\n6. 🪙 PER-COIN ANALYSIS:")
coin_stats = df.groupby('symbol').agg(
    trades=('pnl', 'count'), pnl=('pnl', 'sum'),
    wr=('pnl', lambda x: (x>0).sum()/len(x)*100),
).sort_values('pnl', ascending=False)
for sym, row in coin_stats.iterrows():
    marker = "✅" if row['pnl'] > 0 else "❌"
    pct = row['pnl']/total_pnl*100 if total_pnl > 0 else 0
    print(f"   {marker} {sym:18s}: {int(row['trades']):3d} trades, {row['wr']:5.1f}% WR, ${row['pnl']:+7.2f} ({pct:5.1f}%)")
neg = coin_stats[coin_stats['pnl'] < 0]
if len(neg) > 0:
    print(f"\n   ⚠️ {len(neg)} LOSING coins — candidates for blacklist!")
    for sym, row in neg.iterrows():
        print(f"     → {sym}: ${row['pnl']:.2f} over {int(row['trades'])} trades")
else:
    print(f"   ✅ ALL {len(coin_stats)} coins profitable!")
top_pnl = coin_stats.iloc[0]['pnl']
print(f"   Top coin: {coin_stats.index[0]} = ${top_pnl:.2f} ({top_pnl/total_pnl*100:.0f}% of total)")

# 7. R:R DISTRIBUTION
print(f"\n7. 📊 RISK-REWARD DISTRIBUTION:")
print(f"   Wins:   n={len(wins)}, avg=${wins['pnl'].mean():.3f}, med=${wins['pnl'].median():.3f}, max=${wins['pnl'].max():.3f}")
print(f"   Losses: n={len(losses)}, avg=${losses['pnl'].mean():.3f}, med=${losses['pnl'].median():.3f}, worst=${losses['pnl'].min():.3f}")
print(f"   Win/Loss ratio: {wins['pnl'].mean()/abs(losses['pnl'].mean()):.2f}x")
sorted_wins = wins['pnl'].sort_values(ascending=False)
top5_pnl = sorted_wins.head(5).sum()
top10_pnl = sorted_wins.head(10).sum()
top20_pnl = sorted_wins.head(20).sum()
print(f"\n   ⚠️ PNL CONCENTRATION:")
print(f"   Top 5 trades:  ${top5_pnl:.2f} ({top5_pnl/total_pnl*100:.0f}% of total)")
print(f"   Top 10 trades: ${top10_pnl:.2f} ({top10_pnl/total_pnl*100:.0f}% of total)")
print(f"   Top 20 trades: ${top20_pnl:.2f} ({top20_pnl/total_pnl*100:.0f}% of total)")

# 8. KELLY & RISK OF RUIN
wr_pct = len(wins)/len(df)
avg_w = wins['pnl'].mean()
avg_l = abs(losses['pnl'].mean())
kelly = wr_pct - (1 - wr_pct) / (avg_w / avg_l)
print(f"\n8. ☠️  KELLY & RISK OF RUIN:")
print(f"   Win rate: {wr_pct*100:.1f}%")
print(f"   Avg win: ${avg_w:.3f} | Avg loss: ${avg_l:.3f}")
print(f"   Kelly criterion: {kelly*100:.1f}%")
print(f"   Assessment: {'POSITIVE EDGE ✅' if kelly > 0.05 else 'MARGINAL ⚠️' if kelly > 0 else 'NO EDGE ❌'}")

# Monte Carlo risk of ruin
print(f"\n   Monte Carlo (10K simulations, ruin = capital < $5):")
ruin_count = 0
n_sims = 10000
trade_pnls = df['pnl'].values
np.random.seed(42)
final_capitals = []
for _ in range(n_sims):
    sim_capital = STARTING_CAPITAL
    shuffled = np.random.choice(trade_pnls, size=len(trade_pnls), replace=True)
    ruined = False
    for p in shuffled:
        sim_capital += p
        if sim_capital <= 5:
            ruin_count += 1
            ruined = True
            break
    final_capitals.append(sim_capital if not ruined else 0)
print(f"   Ruin probability: {ruin_count/n_sims*100:.1f}%")
finals = np.array(final_capitals)
print(f"   Median final capital: ${np.median(finals):.2f}")
print(f"   10th percentile: ${np.percentile(finals, 10):.2f}")
print(f"   90th percentile: ${np.percentile(finals, 90):.2f}")

# 9. WORST/BEST DAYS
df['date'] = pd.to_datetime(df['entry_time']).dt.date
daily = df.groupby('date')['pnl'].agg(['sum','count'])
print(f"\n9. 📉 WORST 5 DAYS:")
for d, r in daily.nsmallest(5, 'sum').iterrows():
    print(f"   {d}: ${r['sum']:.2f} ({int(r['count'])} trades)")
print(f"   📈 BEST 5 DAYS:")
for d, r in daily.nlargest(5, 'sum').iterrows():
    print(f"   {d}: ${r['sum']:.2f} ({int(r['count'])} trades)")
losing_days = (daily['sum'] < 0).sum()
print(f"\n   Losing days: {losing_days}/{len(daily)} ({losing_days/len(daily)*100:.0f}%)")

# 10. DRAWDOWN TIMELINE
print(f"\n10. 📉 DRAWDOWN TIMELINE:")
cap = STARTING_CAPITAL; peak = cap; max_dd_pct = 0
max_dd_trade = 0; max_dd_cap = cap; max_dd_peak = cap
for i, p in enumerate(df['pnl']):
    cap += p
    if cap > peak: peak = cap
    dd = (peak - cap) / peak * 100
    if dd > max_dd_pct:
        max_dd_pct = dd; max_dd_trade = i
        max_dd_cap = cap; max_dd_peak = peak
print(f"   Peak before DD: ${max_dd_peak:.2f}")
print(f"   Bottom of DD:   ${max_dd_cap:.2f}")
print(f"   Max DD: {max_dd_pct:.1f}% (trade #{max_dd_trade})")
print(f"   Date: {df.iloc[max_dd_trade]['entry_time']}")

# 11. WEEKLY PnL
print(f"\n11. 📆 WEEKLY PnL:")
df['week'] = pd.to_datetime(df['entry_time']).dt.isocalendar().week.astype(int)
df['year'] = pd.to_datetime(df['entry_time']).dt.year
weekly = df.groupby(['year', 'week'])['pnl'].agg(['sum', 'count'])
losing_weeks = 0
for (y, w), r in weekly.iterrows():
    marker = "✅" if r['sum'] > 0 else "❌"
    if r['sum'] < 0: losing_weeks += 1
    print(f"   {marker} {y}-W{w:02d}: {int(r['count']):3d} trades, ${r['sum']:+7.2f}")
print(f"\n   Losing weeks: {losing_weeks}/{len(weekly)} ({losing_weeks/len(weekly)*100:.0f}%)")

# 12. EDGE FRAGILITY
print(f"\n12. 🧪 EDGE FRAGILITY TEST:")
# Avg risk per trade (what we actually risk, not notional)
avg_risk = STARTING_CAPITAL * RISK_PER_TRADE_PCT / 100  # $0.20 per trade
# Fee impact: extra 0.04% on position_value; but position_value ~ risk/stop_dist = $0.20/0.008 = $25
# Per-trade extra cost = $25 * 0.04% * 2 (entry+exit) = ~$0.02
avg_pos_val = avg_risk / (STOP_LOSS_PCT / 100)  # ~$25 notional
extra_fee_per_trade = avg_pos_val * 0.04 / 100 * 2  # both sides
total_extra_fees = extra_fee_per_trade * len(df)
print(f"   Avg position value: ~${avg_pos_val:.2f} (risk ${avg_risk:.2f} / SL {STOP_LOSS_PCT}%)")
print(f"   Extra fee cost (2x fees): ${total_extra_fees:.2f} over {len(df)} trades")
print(f"   If fees 2x (0.08%): PnL → ${total_pnl - total_extra_fees:.2f}")
slip_per_trade = avg_pos_val * 0.05 / 100 * 2
total_slip = slip_per_trade * len(df)
print(f"   If 0.05% slippage:  PnL → ${total_pnl - total_slip:.2f}")
print(f"   If both:            PnL → ${total_pnl - total_extra_fees - total_slip:.2f}")
print(f"   Edge survives? {'YES ✅' if (total_pnl - total_extra_fees - total_slip) > 0 else 'NO ❌'}")

# 13. REGIME CHANGE RISK
print(f"\n13. ⚠️  REGIME CHANGE RISK:")
bear_days = sum(1 for r in regimes.values() if r == 'BEAR')
sideways_days = sum(1 for r in regimes.values() if r == 'SIDEWAYS')
bull_days = sum(1 for r in regimes.values() if r == 'BULL')
print(f"   Bear: {bear_days} days | Sideways: {sideways_days} | Bull: {bull_days}")
print(f"   Current action on BULL: PAUSE (no trading)")
print(f"   If BTC rallies → bot stops entirely (safe but no PnL)")

# Sideways performance
try:
    sideways_trades = df[df.apply(lambda r: get_regime(pd.to_datetime(r['entry_time'])) == 'SIDEWAYS', axis=1)]
    if len(sideways_trades) > 0:
        sw_pnl = sideways_trades['pnl'].sum()
        sw_wr = (sideways_trades['pnl']>0).sum()/len(sideways_trades)*100
        print(f"   Sideways trades: {len(sideways_trades)} trades, {sw_wr:.0f}% WR, ${sw_pnl:+.2f}")
except:
    pass

# 14. CONSECUTIVE WINS (to check if wins cluster)
print(f"\n14. 🟢 WINNING STREAKS:")
win_streaks = []; cur = 0
for p in df['pnl']:
    if p > 0: cur += 1
    else:
        if cur > 0: win_streaks.append(cur)
        cur = 0
if cur > 0: win_streaks.append(cur)
print(f"   Max: {max(win_streaks)} trades in a row")
print(f"   Avg: {np.mean(win_streaks):.1f}")
print(f"   Win clusters > 3: {sum(1 for s in win_streaks if s > 3)}")

# ─── FINAL SUMMARY ──────────────────────────────────────────────────────────
print(f"\n{'='*80}")
print(f"  📋 SUMMARY OF FINDINGS")
print(f"{'='*80}")
print(f"  Total PnL: ${total_pnl:.2f} (+{total_pnl/STARTING_CAPITAL*100:.0f}% ROI)")
print(f"  Trades: {len(df)} | WR: {len(wins)/len(df)*100:.1f}% | PF: {wins['pnl'].sum()/abs(losses['pnl'].sum()):.2f}")
print(f"  Max DD: {max_dd_pct:.1f}% | Max Losing Streak: {max(streaks)}")
print(f"  Kelly: {kelly*100:.1f}% | Monte Carlo Ruin: {ruin_count/n_sims*100:.1f}%")
print(f"  Edge after fees+slip: {'SURVIVES ✅' if (total_pnl - total_extra_fees - total_slip) > 0 else 'DIES ❌'}")
print(f"  Losing weeks: {losing_weeks}/{len(weekly)} ({losing_weeks/len(weekly)*100:.0f}%)")
print(f"  Losing days: {losing_days}/{len(daily)} ({losing_days/len(daily)*100:.0f}%)")
print(f"{'='*80}")
