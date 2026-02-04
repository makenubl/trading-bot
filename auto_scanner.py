#!/usr/bin/env python3
"""
Auto-Updating Opportunity Scanner
Continuously monitors market for new opportunities including:
- New coin listings (HIGHEST PRIORITY)
- Extreme funding rates
- Top gainers/losers
- Volume spikes

Run this and let it alert you to opportunities!
"""
import warnings
warnings.filterwarnings('ignore')

import time
import os
import sys
from datetime import datetime
from colorama import init, Fore, Style

# Initialize colorama for colored output
init()

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.exchange import BinanceExchange
from strategies.dynamic_scanner import DynamicMarketScanner, get_recommended_pairs
from indicators.technical import TechnicalIndicators
from strategies.quick_gains import QuickGainsStrategy

# How often to scan (in seconds)
FULL_SCAN_INTERVAL = 300      # Full scan every 5 minutes
NEW_LISTING_CHECK = 60        # Check for new listings every 1 minute
OPPORTUNITY_SCAN = 120        # Scan opportunities every 2 minutes

# Alert settings
ALERT_SOUND = True  # Set to True if you want terminal beep

def print_header():
    """Print scanner header"""
    os.system('clear' if os.name != 'nt' else 'cls')
    print(f"{Fore.CYAN}{'='*70}")
    print(f"🤖 AUTO OPPORTUNITY SCANNER v2.0")
    print(f"   Auto-detects: New listings, Funding rates, Momentum, Volume")
    print(f"   Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*70}{Style.RESET_ALL}")

def alert(message: str):
    """Sound/visual alert for important opportunities"""
    print(f"\n{Fore.YELLOW}🔔 ALERT: {message}{Style.RESET_ALL}")
    if ALERT_SOUND:
        print('\a')  # Terminal beep

def format_money(amount: float) -> str:
    """Format money amount"""
    if amount >= 1_000_000_000:
        return f"${amount/1_000_000_000:.2f}B"
    elif amount >= 1_000_000:
        return f"${amount/1_000_000:.2f}M"
    elif amount >= 1_000:
        return f"${amount/1_000:.2f}K"
    return f"${amount:.2f}"

def display_new_listings(new_listings: list):
    """Display new listings with urgency"""
    if new_listings:
        print(f"\n{Fore.RED}{'🚀'*10}")
        print(f"🚀🚀🚀 NEW FUTURES LISTINGS DETECTED! 🚀🚀🚀")
        print(f"{'🚀'*10}{Style.RESET_ALL}")
        for symbol in new_listings:
            print(f"\n   {Fore.GREEN}>>> {symbol} <<<{Style.RESET_ALL}")
            print(f"   ⚡ New listings often pump 20-100% on day 1!")
            print(f"   💡 Consider a LONG position with tight stop loss")
            alert(f"NEW LISTING: {symbol}")

def display_funding_opportunities(funding_shorts: list, funding_longs: list):
    """Display funding rate opportunities"""
    if funding_shorts or funding_longs:
        print(f"\n{Fore.MAGENTA}💰 FUNDING RATE OPPORTUNITIES{Style.RESET_ALL}")
        print("-" * 50)
        
        if funding_shorts:
            print(f"\n{Fore.RED}SHORT opportunities (overcrowded longs):{Style.RESET_ALL}")
            for opp in funding_shorts[:3]:
                rate = opp['funding_rate'] * 100
                print(f"   {opp['symbol']}: Funding {rate:+.4f}%/8h = {rate*3:.2f}%/day")
                print(f"      → Short gets paid {abs(rate*3):.2f}%/day by longs")
        
        if funding_longs:
            print(f"\n{Fore.GREEN}LONG opportunities (overcrowded shorts):{Style.RESET_ALL}")
            for opp in funding_longs[:3]:
                rate = opp['funding_rate'] * 100
                print(f"   {opp['symbol']}: Funding {rate:+.4f}%/8h = {rate*3:.2f}%/day")
                print(f"      → Long gets paid {abs(rate*3):.2f}%/day by shorts")

def display_top_movers(gainers: list, losers: list):
    """Display top gainers and losers"""
    print(f"\n{Fore.CYAN}📊 TOP MOVERS (24h){Style.RESET_ALL}")
    print("-" * 50)
    
    print(f"\n{Fore.GREEN}🚀 TOP GAINERS:{Style.RESET_ALL}")
    for g in gainers[:5]:
        vol = format_money(g['volume'])
        print(f"   {g['symbol']:12} {g['change_pct']:+6.2f}%  ${g['price']:<12.4f} Vol: {vol}")
    
    print(f"\n{Fore.RED}📉 TOP LOSERS:{Style.RESET_ALL}")
    for l in losers[:5]:
        vol = format_money(l['volume'])
        print(f"   {l['symbol']:12} {l['change_pct']:+6.2f}%  ${l['price']:<12.4f} Vol: {vol}")
        
        # Alert on big drops (potential bounce)
        if l['change_pct'] < -15:
            print(f"      {Fore.YELLOW}⚠️ Potential oversold bounce!{Style.RESET_ALL}")

def display_best_opportunities(opportunities: list, balance: float):
    """Display best opportunities with sizing"""
    if not opportunities:
        print(f"\n{Fore.YELLOW}⏳ No strong opportunities right now. Waiting...{Style.RESET_ALL}")
        return
    
    print(f"\n{Fore.GREEN}{'='*70}")
    print(f"🎯 TOP OPPORTUNITIES (Ranked by Priority)")
    print(f"{'='*70}{Style.RESET_ALL}")
    
    for i, opp in enumerate(opportunities[:5], 1):
        priority_color = {1: Fore.RED, 2: Fore.YELLOW, 3: Fore.CYAN, 4: Fore.WHITE}.get(opp['priority'], Fore.WHITE)
        
        print(f"\n{priority_color}#{i} [{opp['type']}] {opp['symbol']} - {opp['action']}{Style.RESET_ALL}")
        print(f"   Potential: {opp['potential']}")
        print(f"   Reason: {opp['reason']}")
        
        # Add position sizing suggestion
        risk_amount = balance * 0.25  # Risk 25% of balance
        leverage = 5  # Conservative leverage
        position_size = risk_amount * leverage
        
        print(f"   💡 Suggested: ${risk_amount:.2f} margin @ {leverage}x = ${position_size:.2f} position")

def run_technical_scan(exchange, scanner, quick_strategy, pairs: list) -> list:
    """Run technical analysis scan on pairs"""
    signals = []
    
    for symbol in pairs[:8]:
        try:
            df = exchange.get_klines(symbol, '5m', 100)
            df = TechnicalIndicators.add_all_indicators(df)
            
            funding = exchange.get_funding_rate(symbol)
            funding_rate = funding.get('current_rate', 0)
            
            pair_signals = quick_strategy.scan_all_strategies(symbol, df, funding_rate)
            signals.extend(pair_signals)
            
            time.sleep(0.2)
        except Exception as e:
            pass
    
    return signals

def main():
    """Main auto-scanner loop"""
    print_header()
    print(f"\n{Fore.YELLOW}Initializing scanner...{Style.RESET_ALL}")
    
    try:
        exchange = BinanceExchange()
        scanner = DynamicMarketScanner(exchange)
        quick_strategy = QuickGainsStrategy(exchange)
        
        balance = exchange.get_usdt_balance()
        print(f"\n{Fore.GREEN}✅ Connected to Binance{Style.RESET_ALL}")
        print(f"💰 Balance: ${balance:.2f} USDT")
        
    except Exception as e:
        print(f"{Fore.RED}❌ Connection failed: {e}{Style.RESET_ALL}")
        return
    
    last_full_scan = 0
    last_listing_check = 0
    last_opportunity_scan = 0
    known_listings = set()
    
    print(f"\n{Fore.CYAN}Starting continuous monitoring...")
    print(f"Press Ctrl+C to stop{Style.RESET_ALL}\n")
    
    try:
        while True:
            current_time = time.time()
            
            # Check for new listings frequently (every minute)
            if current_time - last_listing_check >= NEW_LISTING_CHECK:
                new_listings = scanner.detect_new_listings()
                
                # Only alert on truly new listings (not seen this session)
                truly_new = [l for l in new_listings if l not in known_listings]
                if truly_new:
                    display_new_listings(truly_new)
                    known_listings.update(truly_new)
                
                last_listing_check = current_time
            
            # Full market scan (every 5 minutes)
            if current_time - last_full_scan >= FULL_SCAN_INTERVAL:
                print_header()
                
                # Refresh balance
                balance = exchange.get_usdt_balance()
                print(f"\n💰 Available Balance: ${balance:.2f} USDT")
                
                # Get full scan results
                scan_results = scanner.full_market_scan()
                
                # Display new listings
                display_new_listings(scan_results['new_listings'])
                
                # Display funding opportunities
                display_funding_opportunities(
                    scan_results['funding_shorts'],
                    scan_results['funding_longs']
                )
                
                # Display top movers
                display_top_movers(
                    scan_results['top_gainers'],
                    scan_results['top_losers']
                )
                
                # Get best opportunities
                opportunities = scanner.get_best_opportunities()
                display_best_opportunities(opportunities, balance)
                
                # Get dynamic pairs for technical scan
                dynamic_pairs = get_recommended_pairs(exchange)
                print(f"\n📋 Active monitoring: {', '.join(dynamic_pairs[:6])}...")
                
                last_full_scan = current_time
                last_opportunity_scan = current_time  # Reset opportunity scan too
            
            # Quick opportunity scan (every 2 minutes)
            elif current_time - last_opportunity_scan >= OPPORTUNITY_SCAN:
                print(f"\n{Fore.CYAN}[{datetime.now().strftime('%H:%M:%S')}] Quick scan...{Style.RESET_ALL}", end=" ")
                
                # Get dynamic pairs
                dynamic_pairs = get_recommended_pairs(exchange)
                
                # Run technical scan
                signals = run_technical_scan(exchange, scanner, quick_strategy, dynamic_pairs)
                
                if signals:
                    # Sort by confidence
                    signals.sort(key=lambda x: x.confidence, reverse=True)
                    top_signal = signals[0]
                    print(f"{Fore.GREEN}Found {len(signals)} signals!{Style.RESET_ALL}")
                    print(f"   Best: {top_signal.symbol} {top_signal.side} ({top_signal.confidence:.0%})")
                else:
                    print(f"No strong technical signals")
                
                last_opportunity_scan = current_time
            
            # Check funding every 2 minutes for extreme changes
            funding_opps = scanner.get_extreme_funding_rates()
            extreme_shorts = [f for f in funding_opps['short_opportunities'] if f['funding_rate'] > 0.001]
            extreme_longs = [f for f in funding_opps['long_opportunities'] if f['funding_rate'] < -0.001]
            
            if extreme_shorts:
                for opp in extreme_shorts[:1]:
                    rate = opp['funding_rate'] * 100
                    if rate > 0.1:  # Very extreme
                        alert(f"EXTREME FUNDING on {opp['symbol']}: {rate:.3f}% - Consider SHORT")
            
            if extreme_longs:
                for opp in extreme_longs[:1]:
                    rate = abs(opp['funding_rate']) * 100
                    if rate > 0.1:  # Very extreme
                        alert(f"EXTREME FUNDING on {opp['symbol']}: -{rate:.3f}% - Consider LONG")
            
            # Status indicator
            print(f".", end="", flush=True)
            
            # Sleep before next check
            time.sleep(10)
            
    except KeyboardInterrupt:
        print(f"\n\n{Fore.YELLOW}Scanner stopped by user.{Style.RESET_ALL}")
    except Exception as e:
        print(f"\n{Fore.RED}Error: {e}{Style.RESET_ALL}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()
