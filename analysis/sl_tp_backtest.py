"""
Stop Loss / Take Profit Backtesting Analysis
Analyzes historical price movements to validate SL/TP settings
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

# Initialize exchange
exchange = ccxt.binance({
    'apiKey': os.getenv('BINANCE_API_KEY'),
    'secret': os.getenv('BINANCE_API_SECRET'),
    'options': {'defaultType': 'future'}
})

# Coins from config/pairs.py
MAJOR_COINS = ['BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'SOLUSDT', 'XRPUSDT', 'ADAUSDT', 'DOGEUSDT', 'MATICUSDT']
ALT_COINS = [
    'AVAXUSDT', 'DOTUSDT', 'LINKUSDT', 'UNIUSDT', 'ATOMUSDT', 'LTCUSDT', 'ETCUSDT',
    'FILUSDT', 'NEARUSDT', 'APTUSDT', 'ARBUSDT', 'OPUSDT', 'ICPUSDT', 'INJUSDT',
    'STXUSDT', 'VETUSDT', 'HBARUSDT', 'IMXUSDT', 'ALGOUSDT', 'QNTUSDT', 'GRTUSDT',
    'AAVEUSDT', 'XLMUSDT', 'SANDUSDT'
]

ALL_COINS = MAJOR_COINS + ALT_COINS


def analyze_coin_volatility(symbol, timeframe='15m', lookback_days=30):
    """
    Analyze price movement patterns for a coin

    Returns dict with:
    - avg_wick_up: Average upward wick from open (%)
    - avg_wick_down: Average downward wick from open (%)
    - p95_wick_up: 95th percentile upward wick (%)
    - p95_wick_down: 95th percentile downward wick (%)
    - avg_candle_range: Average high-low range (%)
    - avg_winning_move: Average winning trade size (%)
    - avg_losing_move: Average losing trade size (%)
    """

    try:
        # Fetch historical data
        since = exchange.parse8601((datetime.now() - timedelta(days=lookback_days)).isoformat())
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)

        if len(ohlcv) < 100:
            return None

        df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])

        # Calculate wicks and ranges
        df['wick_up_pct'] = ((df['high'] - df['open']) / df['open']) * 100
        df['wick_down_pct'] = ((df['open'] - df['low']) / df['open']) * 100
        df['range_pct'] = ((df['high'] - df['low']) / df['open']) * 100
        df['close_pct'] = ((df['close'] - df['open']) / df['open']) * 100

        # Simulated trades: entry at open, measure max favorable/adverse move
        df['max_long_profit'] = ((df['high'] - df['open']) / df['open']) * 100  # If went LONG
        df['max_long_loss'] = ((df['low'] - df['open']) / df['open']) * 100      # Max adverse for LONG
        df['max_short_profit'] = ((df['open'] - df['low']) / df['open']) * 100   # If went SHORT
        df['max_short_loss'] = ((df['high'] - df['open']) / df['open']) * 100    # Max adverse for SHORT

        results = {
            'symbol': symbol,
            'data_points': len(df),

            # Wick analysis (noise that can trigger SL)
            'avg_wick_up': df['wick_up_pct'].mean(),
            'avg_wick_down': df['wick_down_pct'].mean(),
            'p95_wick_up': df['wick_up_pct'].quantile(0.95),
            'p95_wick_down': df['wick_down_pct'].quantile(0.95),
            'max_wick_up': df['wick_up_pct'].max(),
            'max_wick_down': df['wick_down_pct'].max(),

            # Range analysis
            'avg_range': df['range_pct'].mean(),
            'p95_range': df['range_pct'].quantile(0.95),

            # Trade simulation (LONG)
            'avg_long_profit_potential': df['max_long_profit'].mean(),
            'p95_long_profit': df['max_long_profit'].quantile(0.95),
            'avg_long_adverse_move': abs(df['max_long_loss'].mean()),
            'p95_long_adverse': abs(df['max_long_loss'].quantile(0.05)),  # 5th percentile = worst case

            # Trade simulation (SHORT)
            'avg_short_profit_potential': df['max_short_profit'].mean(),
            'p95_short_profit': df['max_short_profit'].quantile(0.95),
            'avg_short_adverse_move': df['max_short_loss'].mean(),
            'p95_short_adverse': df['max_short_loss'].quantile(0.95),  # 95th percentile = worst case

            # Close analysis
            'avg_close_move': df['close_pct'].mean(),
            'close_volatility': df['close_pct'].std(),
        }

        return results

    except Exception as e:
        print(f"Error analyzing {symbol}: {e}")
        return None


def analyze_sl_tp_effectiveness(results, sl_pct=2.2, tp_pct=4.4):
    """
    Analyze if SL/TP settings would work with historical data
    """

    # LONG trade analysis
    long_sl_survival_rate = (results['p95_long_adverse'] < sl_pct) * 100
    long_tp_reachable_rate = (results['p95_long_profit'] >= tp_pct) * 100

    # SHORT trade analysis
    short_sl_survival_rate = (results['p95_short_adverse'] < sl_pct) * 100
    short_tp_reachable_rate = (results['p95_short_profit'] >= tp_pct) * 100

    return {
        'long_sl_survival': long_sl_survival_rate,
        'long_tp_reachable': long_tp_reachable_rate,
        'short_sl_survival': short_sl_survival_rate,
        'short_tp_reachable': short_tp_reachable_rate,
        'avg_adverse_move': (results['avg_long_adverse_move'] + results['avg_short_adverse_move']) / 2,
        'p95_adverse_move': (results['p95_long_adverse'] + results['p95_short_adverse']) / 2,
    }


def main():
    print("=" * 80)
    print("STOP LOSS / TAKE PROFIT BACKTEST ANALYSIS")
    print("=" * 80)
    print()
    print("Analyzing 30 days of 15-minute candles...")
    print("Current Settings: 2.2% SL / 4.4% TP (1:2 R/R)")
    print()

    # Analyze all coins
    major_results = []
    alt_results = []

    print("📊 Analyzing Major Coins...")
    for symbol in MAJOR_COINS:
        print(f"  • {symbol}...", end=' ')
        result = analyze_coin_volatility(symbol)
        if result:
            major_results.append(result)
            print("✅")
        else:
            print("❌")

    print()
    print("📊 Analyzing Alt Coins...")
    for symbol in ALT_COINS[:10]:  # First 10 alts to save time
        print(f"  • {symbol}...", end=' ')
        result = analyze_coin_volatility(symbol)
        if result:
            alt_results.append(result)
            print("✅")
        else:
            print("❌")

    print()
    print("=" * 80)
    print("ANALYSIS RESULTS")
    print("=" * 80)
    print()

    # ===== MAJOR COINS ANALYSIS =====
    if major_results:
        print("🔵 MAJOR COINS (BTC, ETH, BNB, SOL, XRP, ADA, DOGE, MATIC)")
        print("-" * 80)

        avg_wick_up = np.mean([r['avg_wick_up'] for r in major_results])
        avg_wick_down = np.mean([r['avg_wick_down'] for r in major_results])
        p95_wick_up = np.mean([r['p95_wick_up'] for r in major_results])
        p95_wick_down = np.mean([r['p95_wick_down'] for r in major_results])
        avg_range = np.mean([r['avg_range'] for r in major_results])

        avg_long_adverse = np.mean([r['avg_long_adverse_move'] for r in major_results])
        p95_long_adverse = np.mean([r['p95_long_adverse'] for r in major_results])
        avg_short_adverse = np.mean([r['avg_short_adverse_move'] for r in major_results])
        p95_short_adverse = np.mean([r['p95_short_adverse'] for r in major_results])

        avg_long_profit = np.mean([r['avg_long_profit_potential'] for r in major_results])
        p95_long_profit = np.mean([r['p95_long_profit'] for r in major_results])
        avg_short_profit = np.mean([r['avg_short_profit_potential'] for r in major_results])
        p95_short_profit = np.mean([r['p95_short_profit'] for r in major_results])

        print(f"Average Wick (Noise):")
        print(f"  • Upward:   {avg_wick_up:.2f}% (95th: {p95_wick_up:.2f}%)")
        print(f"  • Downward: {avg_wick_down:.2f}% (95th: {p95_wick_down:.2f}%)")
        print(f"  • Range:    {avg_range:.2f}%")
        print()

        print(f"LONG Trade Analysis:")
        print(f"  • Avg Adverse Move:  {avg_long_adverse:.2f}% (need {2.2:.1f}% SL to survive)")
        print(f"  • 95th Adverse Move: {p95_long_adverse:.2f}% (worst case in 1/20 trades)")
        print(f"  • Avg Profit Potential: {avg_long_profit:.2f}%")
        print(f"  • 95th Profit Potential: {p95_long_profit:.2f}%")

        if p95_long_adverse <= 2.2:
            print(f"  ✅ 2.2% SL survives 95% of adverse moves")
        else:
            print(f"  ⚠️  2.2% SL might be too tight (p95 adverse: {p95_long_adverse:.2f}%)")

        if p95_long_profit >= 4.4:
            print(f"  ✅ 4.4% TP reachable in 95% of favorable moves")
        else:
            print(f"  ⚠️  4.4% TP might be too ambitious (p95 profit: {p95_long_profit:.2f}%)")
        print()

        print(f"SHORT Trade Analysis:")
        print(f"  • Avg Adverse Move:  {avg_short_adverse:.2f}%")
        print(f"  • 95th Adverse Move: {p95_short_adverse:.2f}%")
        print(f"  • Avg Profit Potential: {avg_short_profit:.2f}%")
        print(f"  • 95th Profit Potential: {p95_short_profit:.2f}%")

        if p95_short_adverse <= 2.2:
            print(f"  ✅ 2.2% SL survives 95% of adverse moves")
        else:
            print(f"  ⚠️  2.2% SL might be too tight (p95 adverse: {p95_short_adverse:.2f}%)")

        if p95_short_profit >= 4.4:
            print(f"  ✅ 4.4% TP reachable in 95% of favorable moves")
        else:
            print(f"  ⚠️  4.4% TP might be too ambitious (p95 profit: {p95_short_profit:.2f}%)")
        print()

    # ===== ALT COINS ANALYSIS =====
    if alt_results:
        print("🟠 ALT COINS (Sample: First 10)")
        print("-" * 80)

        avg_wick_up = np.mean([r['avg_wick_up'] for r in alt_results])
        avg_wick_down = np.mean([r['avg_wick_down'] for r in alt_results])
        p95_wick_up = np.mean([r['p95_wick_up'] for r in alt_results])
        p95_wick_down = np.mean([r['p95_wick_down'] for r in alt_results])
        avg_range = np.mean([r['avg_range'] for r in alt_results])

        avg_long_adverse = np.mean([r['avg_long_adverse_move'] for r in alt_results])
        p95_long_adverse = np.mean([r['p95_long_adverse'] for r in alt_results])
        avg_short_adverse = np.mean([r['avg_short_adverse_move'] for r in alt_results])
        p95_short_adverse = np.mean([r['p95_short_adverse'] for r in alt_results])

        avg_long_profit = np.mean([r['avg_long_profit_potential'] for r in alt_results])
        p95_long_profit = np.mean([r['p95_long_profit'] for r in alt_results])
        avg_short_profit = np.mean([r['avg_short_profit_potential'] for r in alt_results])
        p95_short_profit = np.mean([r['p95_short_profit'] for r in alt_results])

        print(f"Average Wick (Noise):")
        print(f"  • Upward:   {avg_wick_up:.2f}% (95th: {p95_wick_up:.2f}%)")
        print(f"  • Downward: {avg_wick_down:.2f}% (95th: {p95_wick_down:.2f}%)")
        print(f"  • Range:    {avg_range:.2f}%")
        print()

        print(f"LONG Trade Analysis:")
        print(f"  • Avg Adverse Move:  {avg_long_adverse:.2f}%")
        print(f"  • 95th Adverse Move: {p95_long_adverse:.2f}%")
        print(f"  • Avg Profit Potential: {avg_long_profit:.2f}%")
        print(f"  • 95th Profit Potential: {p95_long_profit:.2f}%")

        if p95_long_adverse <= 2.2:
            print(f"  ✅ 2.2% SL survives 95% of adverse moves")
        else:
            print(f"  ⚠️  2.2% SL might be too tight (p95 adverse: {p95_long_adverse:.2f}%)")

        if p95_long_profit >= 4.4:
            print(f"  ✅ 4.4% TP reachable in 95% of favorable moves")
        else:
            print(f"  ⚠️  4.4% TP might be too ambitious (p95 profit: {p95_long_profit:.2f}%)")
        print()

        print(f"SHORT Trade Analysis:")
        print(f"  • Avg Adverse Move:  {avg_short_adverse:.2f}%")
        print(f"  • 95th Adverse Move: {p95_short_adverse:.2f}%")
        print(f"  • Avg Profit Potential: {avg_short_profit:.2f}%")
        print(f"  • 95th Profit Potential: {p95_short_profit:.2f}%")

        if p95_short_adverse <= 2.2:
            print(f"  ✅ 2.2% SL survives 95% of adverse moves")
        else:
            print(f"  ⚠️  2.2% SL might be too tight (p95 adverse: {p95_short_adverse:.2f}%)")

        if p95_short_profit >= 4.4:
            print(f"  ✅ 4.4% TP reachable in 95% of favorable moves")
        else:
            print(f"  ⚠️  4.4% TP might be too ambitious (p95 profit: {p95_short_profit:.2f}%)")
        print()

    # ===== RECOMMENDATIONS =====
    print("=" * 80)
    print("💡 RECOMMENDATIONS")
    print("=" * 80)
    print()

    if major_results and alt_results:
        major_p95_adverse = (np.mean([r['p95_long_adverse'] for r in major_results]) +
                            np.mean([r['p95_short_adverse'] for r in major_results])) / 2
        alt_p95_adverse = (np.mean([r['p95_long_adverse'] for r in alt_results]) +
                          np.mean([r['p95_short_adverse'] for r in alt_results])) / 2

        major_p95_profit = (np.mean([r['p95_long_profit'] for r in major_results]) +
                           np.mean([r['p95_short_profit'] for r in major_results])) / 2
        alt_p95_profit = (np.mean([r['p95_long_profit'] for r in alt_results]) +
                         np.mean([r['p95_short_profit'] for r in alt_results])) / 2

        # SL Recommendation
        if major_p95_adverse <= 2.2 and alt_p95_adverse <= 2.2:
            print("✅ 2.2% SL: OPTIMAL")
            print(f"   • Survives 95% of adverse moves for both majors and alts")
        elif major_p95_adverse > 2.2 or alt_p95_adverse > 2.2:
            recommended_sl = max(major_p95_adverse, alt_p95_adverse) * 1.1  # 10% buffer
            print(f"⚠️  2.2% SL: TOO TIGHT")
            print(f"   • Recommended: {recommended_sl:.1f}% SL")
            print(f"   • Major coins p95 adverse: {major_p95_adverse:.2f}%")
            print(f"   • Alt coins p95 adverse: {alt_p95_adverse:.2f}%")

        print()

        # TP Recommendation
        if major_p95_profit >= 4.4 and alt_p95_profit >= 4.4:
            print("✅ 4.4% TP: ACHIEVABLE")
            print(f"   • Reachable in 95% of favorable moves")
        else:
            recommended_tp = min(major_p95_profit, alt_p95_profit) * 0.9  # 10% buffer
            print(f"⚠️  4.4% TP: TOO AMBITIOUS")
            print(f"   • Recommended: {recommended_tp:.1f}% TP")
            print(f"   • Major coins p95 profit: {major_p95_profit:.2f}%")
            print(f"   • Alt coins p95 profit: {alt_p95_profit:.2f}%")

        print()
        print(f"Risk/Reward: Currently 1:2 ({2.2:.1f}% risk for {4.4:.1f}% reward)")

    print()

    # Save detailed results
    output_file = 'analysis/sl_tp_backtest_results.csv'
    all_results = major_results + alt_results
    if all_results:
        df_results = pd.DataFrame(all_results)
        df_results.to_csv(output_file, index=False)
        print(f"📁 Detailed results saved to: {output_file}")

    print()


if __name__ == "__main__":
    main()
