#!/usr/bin/env python3
"""
Quick Opportunity Scanner
Scans for immediate trading opportunities across multiple strategies
Run this to find the best current setups for your $5.85
"""
import sys
import time
from datetime import datetime

# Add project to path
sys.path.insert(0, '/Users/ubl/trading-bot')

from core.exchange import BinanceExchange
from indicators.technical import TechnicalIndicators
from strategies.quick_gains import QuickGainsStrategy, SCALP_PAIRS
from utils.logger import get_logger

logger = get_logger(__name__)


def scan_opportunities():
    """Scan all pairs for quick trading opportunities"""
    
    print("\n" + "="*60)
    print("🔍 QUICK OPPORTUNITY SCANNER")
    print(f"   Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("="*60)
    
    try:
        # Initialize
        exchange = BinanceExchange()
        strategy = QuickGainsStrategy(exchange)
        
        # Get balance
        balance = exchange.get_usdt_balance()
        print(f"\n💰 Available Balance: ${balance:.2f} USDT")
        
        if balance < 5:
            print("❌ Insufficient balance (min $5 required)")
            return
        
        all_signals = []
        
        # Scan each pair
        print("\n📊 Scanning pairs for opportunities...")
        print("-"*60)
        
        for symbol in SCALP_PAIRS:
            try:
                # Get 5-minute candles for scalping
                df = exchange.get_klines(symbol, "5m", 100)
                df = TechnicalIndicators.add_all_indicators(df)
                
                # Get funding rate
                funding = exchange.get_funding_rate(symbol)
                funding_rate = funding.get('current_rate', 0)
                
                # Get current price
                price = float(df.iloc[-1]['close'])
                
                # Scan all strategies
                signals = strategy.scan_all_strategies(symbol, df, funding_rate)
                
                if signals:
                    for sig in signals:
                        all_signals.append(sig)
                        print(f"\n✅ {symbol} @ ${price:.4f}")
                        print(f"   Strategy: {sig.strategy.value}")
                        print(f"   Signal: {sig.side}")
                        print(f"   Confidence: {sig.confidence:.0%}")
                        print(f"   Reason: {sig.reason}")
                        print(f"   Entry: ${sig.entry_price:.4f}")
                        print(f"   Stop Loss: ${sig.stop_loss:.4f}")
                        print(f"   Take Profit: ${sig.take_profit:.4f}")
                        print(f"   Suggested Leverage: {sig.leverage}x")
                        
                        # Calculate potential profit
                        if sig.side == "LONG":
                            profit_pct = ((sig.take_profit - sig.entry_price) / sig.entry_price) * 100
                            loss_pct = ((sig.entry_price - sig.stop_loss) / sig.entry_price) * 100
                        else:
                            profit_pct = ((sig.entry_price - sig.take_profit) / sig.entry_price) * 100
                            loss_pct = ((sig.stop_loss - sig.entry_price) / sig.entry_price) * 100
                        
                        print(f"   Potential: +{profit_pct * sig.leverage:.1f}% / -{loss_pct * sig.leverage:.1f}%")
                else:
                    print(f"   {symbol}: No signal")
                    
                time.sleep(0.2)  # Rate limiting
                
            except Exception as e:
                print(f"   {symbol}: Error - {str(e)[:50]}")
        
        # Summary
        print("\n" + "="*60)
        print("📈 SUMMARY")
        print("="*60)
        
        if all_signals:
            # Sort by confidence
            all_signals.sort(key=lambda x: x.confidence, reverse=True)
            
            print(f"\nFound {len(all_signals)} opportunities!")
            print("\n🏆 TOP OPPORTUNITY:")
            top = all_signals[0]
            print(f"   {top.symbol} - {top.side}")
            print(f"   Strategy: {top.strategy.value}")
            print(f"   Confidence: {top.confidence:.0%}")
            print(f"   {top.reason}")
            
            # Calculate position size for $5.85
            leverage = top.leverage
            risk_amount = balance * 0.30  # Risk 30% of balance on top signal
            position_size = (risk_amount * leverage) / top.entry_price
            
            print(f"\n💡 SUGGESTED TRADE:")
            print(f"   Amount: ${risk_amount:.2f} margin ({leverage}x leverage)")
            print(f"   Position Value: ${risk_amount * leverage:.2f}")
            
            if top.side == "LONG":
                profit_if_tp = (top.take_profit - top.entry_price) / top.entry_price * risk_amount * leverage
                loss_if_sl = (top.entry_price - top.stop_loss) / top.entry_price * risk_amount * leverage
            else:
                profit_if_tp = (top.entry_price - top.take_profit) / top.entry_price * risk_amount * leverage
                loss_if_sl = (top.stop_loss - top.entry_price) / top.entry_price * risk_amount * leverage
            
            print(f"   If TP hit: +${profit_if_tp:.2f}")
            print(f"   If SL hit: -${loss_if_sl:.2f}")
            
        else:
            print("\n⏳ No strong signals right now.")
            print("   The market may be consolidating.")
            print("   Try again in a few minutes or wait for volatility.")
        
        # Additional tips
        print("\n" + "="*60)
        print("💡 QUICK GAIN TIPS:")
        print("="*60)
        print("""
1. FUNDING RATE STRATEGY (Low Risk):
   - Check coins with extreme funding rates
   - Positive funding > 0.1%: Go SHORT (longs are overcrowded)
   - Negative funding < -0.1%: Go LONG (shorts are overcrowded)
   - Best time: 1-2 hours before funding payment

2. NEW LISTING PUMP (Higher Risk):
   - New Binance listings often pump 20-50% on day 1
   - Watch: binance.com/en/support/announcement
   - Enter early, exit fast

3. MOMENTUM SCALPING (Active Trading):
   - Use 1m or 5m timeframe
   - Enter on volume spikes
   - Quick 1-2% profits, tight stops

4. VOLATILITY HOURS:
   - Best times: 8-10 AM UTC (Asia open)
   - 1-3 PM UTC (Europe/US overlap)
   - Avoid weekends (lower volatility)
        """)
        
        print("\n⚠️  Remember: Higher leverage = Higher risk!")
        print("   Never risk more than you can afford to lose.")
        
    except Exception as e:
        print(f"\n❌ Error: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    scan_opportunities()
