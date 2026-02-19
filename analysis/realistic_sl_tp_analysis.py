"""
Realistic SL/TP Analysis - Simulates actual trade holding periods
Measures how often SL and TP are hit over typical trade durations
"""

import ccxt
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
load_dotenv()

exchange = ccxt.binance({
    'apiKey': os.getenv('BINANCE_API_KEY'),
    'secret': os.getenv('BINANCE_API_SECRET'),
    'options': {'defaultType': 'future'}
})

MAJOR_COINS = ['BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'SOLUSDT', 'XRPUSDT', 'ADAUSDT', 'DOGEUSDT']
ALT_COINS = ['AVAXUSDT', 'DOTUSDT', 'LINKUSDT', 'UNIUSDT', 'ATOMUSDT', 'LTCUSDT', 'ETCUSDT',
             'FILUSDT', 'NEARUSDT', 'APTUSDT']


def simulate_trades(symbol, sl_pct=2.2, tp_pct=4.4, lookback_days=30, max_hold_candles=40):
    """
    Simulate trades with SL/TP and measure outcomes

    Parameters:
    - sl_pct: Stop loss percentage
    - tp_pct: Take profit percentage
    - max_hold_candles: Max holding period (40 candles = 10 hours with 15m candles)

    Returns dict with trade statistics
    """

    try:
        # Fetch 15m candles
        since = exchange.parse8601((datetime.now() - timedelta(days=lookback_days)).isoformat())
        candles = exchange.fetch_ohlcv(symbol, '15m', since=since, limit=1000)

        if len(candles) < 100:
            return None

        df = pd.DataFrame(candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])

        # Simulate LONG trades at every candle
        long_trades = []
        for i in range(len(df) - max_hold_candles):
            entry_price = df.iloc[i]['open']
            sl_price = entry_price * (1 - sl_pct / 100)
            tp_price = entry_price * (1 + tp_pct / 100)

            # Check subsequent candles for SL/TP hit
            hit_sl = False
            hit_tp = False
            holding_candles = 0
            final_pnl = 0

            for j in range(i + 1, min(i + max_hold_candles + 1, len(df))):
                candle_low = df.iloc[j]['low']
                candle_high = df.iloc[j]['high']
                candle_close = df.iloc[j]['close']
                holding_candles += 1

                # Check SL hit (low touches SL)
                if candle_low <= sl_price:
                    hit_sl = True
                    final_pnl = -sl_pct
                    break

                # Check TP hit (high touches TP)
                if candle_high >= tp_price:
                    hit_tp = True
                    final_pnl = tp_pct
                    break

            # If neither hit, exit at close of last candle
            if not hit_sl and not hit_tp:
                final_close = df.iloc[min(i + max_hold_candles, len(df) - 1)]['close']
                final_pnl = ((final_close - entry_price) / entry_price) * 100

            long_trades.append({
                'hit_sl': hit_sl,
                'hit_tp': hit_tp,
                'holding_candles': holding_candles,
                'pnl': final_pnl
            })

        # Simulate SHORT trades
        short_trades = []
        for i in range(len(df) - max_hold_candles):
            entry_price = df.iloc[i]['open']
            sl_price = entry_price * (1 + sl_pct / 100)
            tp_price = entry_price * (1 - tp_pct / 100)

            hit_sl = False
            hit_tp = False
            holding_candles = 0
            final_pnl = 0

            for j in range(i + 1, min(i + max_hold_candles + 1, len(df))):
                candle_low = df.iloc[j]['low']
                candle_high = df.iloc[j]['high']
                candle_close = df.iloc[j]['close']
                holding_candles += 1

                # Check SL hit (high touches SL)
                if candle_high >= sl_price:
                    hit_sl = True
                    final_pnl = -sl_pct
                    break

                # Check TP hit (low touches TP)
                if candle_low <= tp_price:
                    hit_tp = True
                    final_pnl = tp_pct
                    break

            if not hit_sl and not hit_tp:
                final_close = df.iloc[min(i + max_hold_candles, len(df) - 1)]['close']
                final_pnl = ((entry_price - final_close) / entry_price) * 100

            short_trades.append({
                'hit_sl': hit_sl,
                'hit_tp': hit_tp,
                'holding_candles': holding_candles,
                'pnl': final_pnl
            })

        # Calculate statistics
        long_df = pd.DataFrame(long_trades)
        short_df = pd.DataFrame(short_trades)

        results = {
            'symbol': symbol,
            'total_samples': len(long_trades),

            # LONG stats
            'long_sl_hit_rate': (long_df['hit_sl'].sum() / len(long_df)) * 100,
            'long_tp_hit_rate': (long_df['hit_tp'].sum() / len(long_df)) * 100,
            'long_neither_rate': ((~long_df['hit_sl'] & ~long_df['hit_tp']).sum() / len(long_df)) * 100,
            'long_avg_pnl': long_df['pnl'].mean(),
            'long_win_rate': (long_df['pnl'] > 0).sum() / len(long_df) * 100,
            'long_avg_hold': long_df['holding_candles'].mean() * 15 / 60,  # Convert to hours

            # SHORT stats
            'short_sl_hit_rate': (short_df['hit_sl'].sum() / len(short_df)) * 100,
            'short_tp_hit_rate': (short_df['hit_tp'].sum() / len(short_df)) * 100,
            'short_neither_rate': ((~short_df['hit_sl'] & ~short_df['hit_tp']).sum() / len(short_df)) * 100,
            'short_avg_pnl': short_df['pnl'].mean(),
            'short_win_rate': (short_df['pnl'] > 0).sum() / len(short_df) * 100,
            'short_avg_hold': short_df['holding_candles'].mean() * 15 / 60,

            # Combined
            'avg_sl_hit_rate': ((long_df['hit_sl'].sum() + short_df['hit_sl'].sum()) /
                               (len(long_df) + len(short_df))) * 100,
            'avg_tp_hit_rate': ((long_df['hit_tp'].sum() + short_df['hit_tp'].sum()) /
                               (len(long_df) + len(short_df))) * 100,
            'avg_win_rate': ((long_df['pnl'] > 0).sum() + (short_df['pnl'] > 0).sum()) /
                           (len(long_df) + len(short_df)) * 100,
        }

        return results

    except Exception as e:
        print(f"Error simulating {symbol}: {e}")
        return None


def main():
    print("=" * 80)
    print("REALISTIC SL/TP ANALYSIS")
    print("=" * 80)
    print()
    print("Simulating trades with 2.2% SL / 4.4% TP")
    print("Max holding period: 10 hours (40 x 15-minute candles)")
    print("Lookback: 30 days")
    print()

    major_results = []
    alt_results = []

    print("📊 Analyzing Major Coins...")
    for symbol in MAJOR_COINS:
        print(f"  • {symbol}...", end=' ')
        result = simulate_trades(symbol)
        if result:
            major_results.append(result)
            print(f"✅ ({result['total_samples']} samples)")
        else:
            print("❌")

    print()
    print("📊 Analyzing Alt Coins...")
    for symbol in ALT_COINS:
        print(f"  • {symbol}...", end=' ')
        result = simulate_trades(symbol)
        if result:
            alt_results.append(result)
            print(f"✅ ({result['total_samples']} samples)")
        else:
            print("❌")

    print()
    print("=" * 80)
    print("RESULTS")
    print("=" * 80)
    print()

    # ===== MAJOR COINS =====
    if major_results:
        print("🔵 MAJOR COINS")
        print("-" * 80)

        avg_sl_hit = np.mean([r['avg_sl_hit_rate'] for r in major_results])
        avg_tp_hit = np.mean([r['avg_tp_hit_rate'] for r in major_results])
        avg_win_rate = np.mean([r['avg_win_rate'] for r in major_results])

        long_sl = np.mean([r['long_sl_hit_rate'] for r in major_results])
        long_tp = np.mean([r['long_tp_hit_rate'] for r in major_results])
        long_neither = np.mean([r['long_neither_rate'] for r in major_results])
        long_win_rate = np.mean([r['long_win_rate'] for r in major_results])
        long_avg_pnl = np.mean([r['long_avg_pnl'] for r in major_results])
        long_hold = np.mean([r['long_avg_hold'] for r in major_results])

        short_sl = np.mean([r['short_sl_hit_rate'] for r in major_results])
        short_tp = np.mean([r['short_tp_hit_rate'] for r in major_results])
        short_neither = np.mean([r['short_neither_rate'] for r in major_results])
        short_win_rate = np.mean([r['short_win_rate'] for r in major_results])
        short_avg_pnl = np.mean([r['short_avg_pnl'] for r in major_results])
        short_hold = np.mean([r['short_avg_hold'] for r in major_results])

        print(f"LONG Trades (Random Entry):")
        print(f"  • Stop Loss Hit:   {long_sl:.1f}%")
        print(f"  • Take Profit Hit: {long_tp:.1f}%")
        print(f"  • Neither Hit:     {long_neither:.1f}%")
        print(f"  • Win Rate:        {long_win_rate:.1f}%")
        print(f"  • Avg P&L:         {long_avg_pnl:+.2f}%")
        print(f"  • Avg Hold Time:   {long_hold:.1f} hours")
        print()

        print(f"SHORT Trades (Random Entry):")
        print(f"  • Stop Loss Hit:   {short_sl:.1f}%")
        print(f"  • Take Profit Hit: {short_tp:.1f}%")
        print(f"  • Neither Hit:     {short_neither:.1f}%")
        print(f"  • Win Rate:        {short_win_rate:.1f}%")
        print(f"  • Avg P&L:         {short_avg_pnl:+.2f}%")
        print(f"  • Avg Hold Time:   {short_hold:.1f} hours")
        print()

        print(f"Overall (LONG + SHORT):")
        print(f"  • Avg SL Hit Rate: {avg_sl_hit:.1f}%")
        print(f"  • Avg TP Hit Rate: {avg_tp_hit:.1f}%")
        print(f"  • Avg Win Rate:    {avg_win_rate:.1f}%")
        print()

        # Interpretation
        if avg_sl_hit < 20:
            print(f"✅ 2.2% SL: EXCELLENT (only {avg_sl_hit:.1f}% of trades hit SL)")
        elif avg_sl_hit < 35:
            print(f"✅ 2.2% SL: GOOD ({avg_sl_hit:.1f}% hit rate)")
        else:
            print(f"⚠️  2.2% SL: TOO TIGHT ({avg_sl_hit:.1f}% hit rate)")

        if avg_tp_hit > 30:
            print(f"✅ 4.4% TP: ACHIEVABLE ({avg_tp_hit:.1f}% hit rate)")
        elif avg_tp_hit > 20:
            print(f"✅ 4.4% TP: REASONABLE ({avg_tp_hit:.1f}% hit rate)")
        else:
            print(f"⚠️  4.4% TP: TOO AMBITIOUS (only {avg_tp_hit:.1f}% hit rate)")

        print()

    # ===== ALT COINS =====
    if alt_results:
        print("🟠 ALT COINS")
        print("-" * 80)

        avg_sl_hit = np.mean([r['avg_sl_hit_rate'] for r in alt_results])
        avg_tp_hit = np.mean([r['avg_tp_hit_rate'] for r in alt_results])
        avg_win_rate = np.mean([r['avg_win_rate'] for r in alt_results])

        long_sl = np.mean([r['long_sl_hit_rate'] for r in alt_results])
        long_tp = np.mean([r['long_tp_hit_rate'] for r in alt_results])
        long_win_rate = np.mean([r['long_win_rate'] for r in alt_results])
        long_avg_pnl = np.mean([r['long_avg_pnl'] for r in alt_results])

        short_sl = np.mean([r['short_sl_hit_rate'] for r in alt_results])
        short_tp = np.mean([r['short_tp_hit_rate'] for r in alt_results])
        short_win_rate = np.mean([r['short_win_rate'] for r in alt_results])
        short_avg_pnl = np.mean([r['short_avg_pnl'] for r in alt_results])

        print(f"LONG Trades:")
        print(f"  • SL Hit: {long_sl:.1f}% | TP Hit: {long_tp:.1f}%")
        print(f"  • Win Rate: {long_win_rate:.1f}% | Avg P&L: {long_avg_pnl:+.2f}%")
        print()

        print(f"SHORT Trades:")
        print(f"  • SL Hit: {short_sl:.1f}% | TP Hit: {short_tp:.1f}%")
        print(f"  • Win Rate: {short_win_rate:.1f}% | Avg P&L: {short_avg_pnl:+.2f}%")
        print()

        print(f"Overall:")
        print(f"  • Avg SL Hit Rate: {avg_sl_hit:.1f}%")
        print(f"  • Avg TP Hit Rate: {avg_tp_hit:.1f}%")
        print(f"  • Avg Win Rate:    {avg_win_rate:.1f}%")
        print()

        if avg_sl_hit < 20:
            print(f"✅ 2.2% SL: EXCELLENT (only {avg_sl_hit:.1f}% hit rate)")
        elif avg_sl_hit < 35:
            print(f"✅ 2.2% SL: GOOD ({avg_sl_hit:.1f}% hit rate)")
        else:
            print(f"⚠️  2.2% SL: TOO TIGHT ({avg_sl_hit:.1f}% hit rate)")

        if avg_tp_hit > 30:
            print(f"✅ 4.4% TP: ACHIEVABLE ({avg_tp_hit:.1f}% hit rate)")
        elif avg_tp_hit > 20:
            print(f"✅ 4.4% TP: REASONABLE ({avg_tp_hit:.1f}% hit rate)")
        else:
            print(f"⚠️  4.4% TP: TOO AMBITIOUS (only {avg_tp_hit:.1f}% hit rate)")

        print()

    # ===== FINAL VERDICT =====
    print("=" * 80)
    print("💡 FINAL VERDICT")
    print("=" * 80)
    print()

    if major_results and alt_results:
        major_sl = np.mean([r['avg_sl_hit_rate'] for r in major_results])
        major_tp = np.mean([r['avg_tp_hit_rate'] for r in major_results])
        major_win = np.mean([r['avg_win_rate'] for r in major_results])

        alt_sl = np.mean([r['avg_sl_hit_rate'] for r in alt_results])
        alt_tp = np.mean([r['avg_tp_hit_rate'] for r in alt_results])
        alt_win = np.mean([r['avg_win_rate'] for r in alt_results])

        overall_sl = (major_sl + alt_sl) / 2
        overall_tp = (major_tp + alt_tp) / 2
        overall_win = (major_win + alt_win) / 2

        print(f"With RANDOM entries (no strategy):")
        print(f"  • SL Hit Rate: {overall_sl:.1f}% (how often you get stopped out)")
        print(f"  • TP Hit Rate: {overall_tp:.1f}% (how often you hit target)")
        print(f"  • Win Rate: {overall_win:.1f}%")
        print()

        # Calculate expected value
        ev_per_trade = (overall_tp / 100 * 4.4) - (overall_sl / 100 * 2.2)
        print(f"Expected Value per trade (random entry): {ev_per_trade:+.2f}%")
        print()

        print("With STRATEGY (Order Flow + Market Signals + GPT):")
        print("  • Your bot has 3-layer filtering, so actual performance should be MUCH better")
        print("  • Target: 85-90% win rate with proper entry signals")
        print()

        if overall_sl < 25 and overall_tp > 25:
            print("✅ RECOMMENDATION: Keep 2.2% SL / 4.4% TP")
            print("   • SL protects against stop hunting")
            print("   • TP is achievable with good entries")
            print("   • 1:2 R/R is solid for 85%+ win rate strategy")
        elif overall_sl > 35:
            print("⚠️  RECOMMENDATION: Widen SL to 2.5-3.0%")
            print(f"   • Current {overall_sl:.1f}% SL hit rate is high")
        elif overall_tp < 20:
            print("⚠️  RECOMMENDATION: Lower TP to 3.0-3.5%")
            print(f"   • Current {overall_tp:.1f}% TP hit rate is low")

    print()


if __name__ == "__main__":
    main()
