"""
Find Optimal Take Profit
Tests different TP values to find the best balance of hit rate and reward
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

TEST_COINS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'AVAXUSDT', 'LINKUSDT']
SL_PCT = 2.2
TP_OPTIONS = [2.0, 2.5, 3.0, 3.5, 4.0, 4.4, 5.0]


def test_tp_value(symbol, sl_pct, tp_pct, lookback_days=30, max_hold_candles=40):
    """Test a specific TP value and return hit rates"""

    try:
        since = exchange.parse8601((datetime.now() - timedelta(days=lookback_days)).isoformat())
        candles = exchange.fetch_ohlcv(symbol, '15m', since=since, limit=1000)

        if len(candles) < 100:
            return None

        df = pd.DataFrame(candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])

        # Simulate both LONG and SHORT
        sl_hits = 0
        tp_hits = 0
        total_trades = 0
        total_pnl = 0

        for i in range(len(df) - max_hold_candles):
            # LONG trade
            entry = df.iloc[i]['open']
            sl_price = entry * (1 - sl_pct / 100)
            tp_price = entry * (1 + tp_pct / 100)

            for j in range(i + 1, min(i + max_hold_candles + 1, len(df))):
                if df.iloc[j]['low'] <= sl_price:
                    sl_hits += 1
                    total_pnl -= sl_pct
                    break
                if df.iloc[j]['high'] >= tp_price:
                    tp_hits += 1
                    total_pnl += tp_pct
                    break

            total_trades += 1

            # SHORT trade
            entry = df.iloc[i]['open']
            sl_price = entry * (1 + sl_pct / 100)
            tp_price = entry * (1 - tp_pct / 100)

            for j in range(i + 1, min(i + max_hold_candles + 1, len(df))):
                if df.iloc[j]['high'] >= sl_price:
                    sl_hits += 1
                    total_pnl -= sl_pct
                    break
                if df.iloc[j]['low'] <= tp_price:
                    tp_hits += 1
                    total_pnl += tp_pct
                    break

            total_trades += 1

        return {
            'sl_hit_rate': (sl_hits / total_trades) * 100,
            'tp_hit_rate': (tp_hits / total_trades) * 100,
            'avg_pnl': total_pnl / total_trades,
            'total_trades': total_trades
        }

    except Exception as e:
        return None


def main():
    print("=" * 80)
    print("OPTIMAL TAKE PROFIT FINDER")
    print("=" * 80)
    print()
    print(f"Testing TP values: {TP_OPTIONS}")
    print(f"Fixed SL: {SL_PCT}%")
    print(f"Test Coins: {', '.join(TEST_COINS)}")
    print()

    results = {}

    for tp_pct in TP_OPTIONS:
        print(f"Testing TP = {tp_pct}%...", end=' ')

        tp_results = []
        for symbol in TEST_COINS:
            result = test_tp_value(symbol, SL_PCT, tp_pct)
            if result:
                tp_results.append(result)

        if tp_results:
            avg_sl_hit = np.mean([r['sl_hit_rate'] for r in tp_results])
            avg_tp_hit = np.mean([r['tp_hit_rate'] for r in tp_results])
            avg_pnl = np.mean([r['avg_pnl'] for r in tp_results])

            results[tp_pct] = {
                'sl_hit': avg_sl_hit,
                'tp_hit': avg_tp_hit,
                'avg_pnl': avg_pnl,
                'expectancy': avg_pnl,  # Expected value per trade
            }

            print(f"✅ (TP hit: {avg_tp_hit:.1f}%, EV: {avg_pnl:+.2f}%)")
        else:
            print("❌")

    print()
    print("=" * 80)
    print("RESULTS COMPARISON")
    print("=" * 80)
    print()

    print(f"{'TP %':<8} | {'SL Hit':<10} | {'TP Hit':<10} | {'Avg P&L':<10} | {'R:R':<8} | Score")
    print("-" * 70)

    for tp_pct in sorted(results.keys()):
        r = results[tp_pct]
        rr_ratio = tp_pct / SL_PCT

        # Calculate "score" - balance of TP hit rate and reward
        # Higher TP hit rate = good, higher TP = good
        score = r['tp_hit'] * tp_pct / 100  # Weighted by actual achievability

        status = ""
        if r['avg_pnl'] > 0:
            status = "✅"
        elif r['avg_pnl'] > -0.2:
            status = "⚠️ "
        else:
            status = "❌"

        print(f"{tp_pct:<8.1f} | {r['sl_hit']:<10.1f} | {r['tp_hit']:<10.1f} | "
              f"{r['avg_pnl']:+<10.2f} | {rr_ratio:<8.2f} | {score:<6.2f} {status}")

    print()
    print("=" * 80)
    print("💡 RECOMMENDATION")
    print("=" * 80)
    print()

    # Find best TP by score
    best_tp = max(results.keys(), key=lambda k: results[k]['tp_hit'] * k / 100)
    best_result = results[best_tp]

    # Find most profitable
    most_profitable_tp = max(results.keys(), key=lambda k: results[k]['avg_pnl'])
    most_profitable = results[most_profitable_tp]

    print(f"Best TP by Hit Rate × Reward: {best_tp}%")
    print(f"  • TP Hit Rate: {best_result['tp_hit']:.1f}%")
    print(f"  • Avg P&L: {best_result['avg_pnl']:+.2f}%")
    print(f"  • R:R Ratio: {best_tp / SL_PCT:.2f}:1")
    print()

    print(f"Most Profitable TP: {most_profitable_tp}%")
    print(f"  • TP Hit Rate: {most_profitable['tp_hit']:.1f}%")
    print(f"  • Avg P&L: {most_profitable['avg_pnl']:+.2f}%")
    print(f"  • R:R Ratio: {most_profitable_tp / SL_PCT:.2f}:1")
    print()

    # Strategic recommendation
    print("For 85%+ Win Rate Strategy (Order Flow + Market Signals + GPT):")
    print()

    if best_result['tp_hit'] < 15:
        recommended_tp = 2.5
        print(f"🎯 RECOMMENDED: {recommended_tp}% TP")
        print(f"   • Conservative but achievable")
        print(f"   • R:R = {recommended_tp / SL_PCT:.2f}:1")
        print(f"   • With 85% win rate → positive expectancy")
    elif best_result['tp_hit'] >= 20:
        print(f"🎯 RECOMMENDED: Keep current {best_tp}% TP")
        print(f"   • Hit rate of {best_result['tp_hit']:.1f}% is solid")
        print(f"   • Good risk/reward balance")
    else:
        recommended_tp = round(best_tp * 0.9, 1)
        print(f"🎯 RECOMMENDED: {recommended_tp}% TP")
        print(f"   • Slightly lower than best tested")
        print(f"   • Increases hit rate margin")
        print(f"   • R:R = {recommended_tp / SL_PCT:.2f}:1")

    print()
    print("Remember: These numbers are based on RANDOM entries.")
    print("With your 3-layer strategy, you should see MUCH better results!")
    print()


if __name__ == "__main__":
    main()
