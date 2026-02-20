#!/usr/bin/env python3
"""
Test Order Flow Strategy - WebSocket Connections & Data Flow
============================================================

Run this script to verify:
1. WebSocket connections work
2. Order book data is received
3. Trades tape is working
4. Liquidation feed is active
5. Data processing is correct

Usage:
    python3 test_orderflow.py BTCUSDT 30

This will monitor BTCUSDT for 30 seconds and show live data.
"""

import asyncio
import sys
from datetime import datetime
from core.exchange import BinanceExchange
from strategies.orderflow_strategy import OrderFlowStrategy

async def test_orderflow_strategy(symbol: str = "BTCUSDT", duration: int = 30):
    """Test order flow strategy for specified duration"""

    print(f"\n{'='*70}")
    print(f"🧪 Testing Order Flow Strategy v1.0")
    print(f"{'='*70}\n")
    print(f"Symbol: {symbol}")
    print(f"Duration: {duration} seconds")
    print(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"\n{'='*70}\n")

    # Initialize
    exchange = BinanceExchange()
    strategy = OrderFlowStrategy(exchange)

    # Subscribe to WebSocket streams
    print("📡 Subscribing to WebSocket streams...")

    symbol_lower = symbol.lower()
    tasks = [
        asyncio.create_task(strategy._subscribe_order_book(symbol_lower)),
        asyncio.create_task(strategy._subscribe_trades(symbol_lower)),
        asyncio.create_task(strategy._subscribe_liquidations(symbol_lower)),
    ]

    # Run for specified duration
    print(f"✅ Subscriptions started\n")
    print("📊 Live Data Monitor:")
    print("-" * 70)

    # Monitor data for duration
    start_time = asyncio.get_event_loop().time()

    try:
        # Give streams time to connect and receive data
        await asyncio.sleep(5)

        # Print initial status
        print(f"\n{'='*70}")
        print("📈 DATA SNAPSHOT AFTER 5 SECONDS")
        print(f"{'='*70}\n")

        # Check order book
        if symbol in strategy.analyzer.order_books:
            ob = strategy.analyzer.order_books[symbol]
            print(f"✅ Order Book: CONNECTED")
            print(f"   - Bids: {len(ob.bids)} levels")
            print(f"   - Asks: {len(ob.asks)} levels")
            print(f"   - Imbalance: {ob.imbalance:+.2%}")
            bid_vol = sum(level.quantity for level in ob.bids[:10])
            ask_vol = sum(level.quantity for level in ob.asks[:10])
            print(f"   - Top 10 Bid Volume: {bid_vol:,.2f}")
            print(f"   - Top 10 Ask Volume: {ask_vol:,.2f}")
        else:
            print(f"❌ Order Book: NO DATA")

        print()

        # Check trades tape
        trades_count = len(strategy.analyzer.recent_trades.get(symbol, []))
        if trades_count > 0:
            print(f"✅ Trades Tape: CONNECTED")
            print(f"   - Trades received: {trades_count}")

            # Calculate buy/sell pressure
            buy_vol = strategy.analyzer.aggressive_buy_volume.get(symbol, 0)
            sell_vol = strategy.analyzer.aggressive_sell_volume.get(symbol, 0)
            total_vol = buy_vol + sell_vol

            if total_vol > 0:
                print(f"   - Total volume: {total_vol:,.2f}")
                print(f"   - Buy volume: {buy_vol:,.2f} ({buy_vol/total_vol*100:.1f}%)")
                print(f"   - Sell volume: {sell_vol:,.2f} ({sell_vol/total_vol*100:.1f}%)")
        else:
            print(f"❌ Trades Tape: NO DATA")

        print()

        # Check liquidations
        liq_count = len(strategy.analyzer.recent_liquidations.get(symbol, []))
        if liq_count > 0:
            print(f"✅ Liquidations: CONNECTED")
            print(f"   - Liquidation events: {liq_count}")

            liqs = strategy.analyzer.recent_liquidations[symbol]
            long_liqs = sum(l.quantity for l in liqs if l.side == 'SELL')
            short_liqs = sum(l.quantity for l in liqs if l.side == 'BUY')

            print(f"   - Long liquidations: {long_liqs:,.2f}")
            print(f"   - Short liquidations: {short_liqs:,.2f}")
        else:
            print(f"⚠️  Liquidations: NO DATA (normal if no liquidations occurred)")

        print(f"\n{'='*70}")
        print(f"⏳ Continuing to monitor for {duration - 5} more seconds...")
        print(f"{'='*70}\n")

        # Continue monitoring
        await asyncio.sleep(duration - 5)

        # Final snapshot
        print(f"\n{'='*70}")
        print(f"📊 FINAL SNAPSHOT AFTER {duration} SECONDS")
        print(f"{'='*70}\n")

        # Try to generate a signal
        print("🎯 Testing Signal Generation...")
        print("-" * 70)

        # Get 4h candles for HTF analysis
        df = exchange.get_klines(symbol, '4h', limit=100)

        # Analyze
        signal = strategy.analyze(df, symbol)

        if signal:
            print(f"\n✅ SIGNAL GENERATED!")
            print(f"   - Type: {signal.signal_type.name}")
            print(f"   - Strength: {signal.strength:.2%}")
            print(f"   - Entry: ${signal.entry_price:.4f}")
            print(f"   - Stop Loss: ${signal.stop_loss:.4f}")
            print(f"   - Take Profit: ${signal.take_profit:.4f}")
            print(f"   - Reasons:")
            for reason in signal.reasons:
                print(f"     • {reason}")
        else:
            print(f"\n⏸️  NO SIGNAL GENERATED")
            print(f"   This is EXPECTED for high-selectivity strategy")
            print(f"   Signals require:")
            print(f"   - 75%+ confidence")
            print(f"   - 4+ confluences")
            print(f"   - HTF alignment")
            print(f"   - Volatility expansion")

        print(f"\n{'='*70}")
        print("✅ Test Complete!")
        print(f"{'='*70}\n")

        # Data collection summary
        print("📋 Data Collection Summary:")
        print("-" * 70)
        print(f"Order Book Updates: {'✅ Active' if symbol in strategy.analyzer.order_books else '❌ Failed'}")
        print(f"Trades Tape: {'✅ Active' if len(strategy.analyzer.recent_trades.get(symbol, [])) > 0 else '❌ Failed'}")
        liq_count = len(strategy.analyzer.recent_liquidations.get(symbol, []))
        print(f"Liquidations: {'✅ Active' if liq_count > 0 else '⚠️  No events (normal)'}")
        print(f"\n🎯 Strategy is {'READY' if symbol in strategy.analyzer.order_books else 'NOT READY'} for live trading\n")

    except Exception as e:
        print(f"\n❌ Error during test: {e}")
        import traceback
        traceback.print_exc()

    finally:
        # Cleanup
        print("\n🧹 Cleaning up...")
        # Close all WebSocket connections
        for task in tasks:
            task.cancel()

        print("✅ Test completed\n")

def main():
    """Main entry point"""
    symbol = sys.argv[1] if len(sys.argv) > 1 else "BTCUSDT"
    duration = int(sys.argv[2]) if len(sys.argv) > 2 else 30

    # Convert to uppercase and add USDT if needed
    symbol = symbol.upper()
    if not symbol.endswith("USDT"):
        symbol = f"{symbol}USDT"

    # Run test
    asyncio.run(test_orderflow_strategy(symbol, duration))

if __name__ == "__main__":
    main()
