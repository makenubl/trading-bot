"""
Dynamic Market Scanner
Automatically discovers new listings, trending coins, and opportunities
Now powered by CoinGecko + Binance data for deep market intelligence
"""
import time
import json
import os
from datetime import datetime, timedelta
from typing import List, Dict, Optional
import requests

from config import settings
from utils.logger import get_logger
from fundamentals.coingecko import get_coingecko

logger = get_logger(__name__)

# Cache file for tracking known symbols
CACHE_FILE = "data/market_cache.json"


class DynamicMarketScanner:
    """
    Dynamically scans for:
    1. New Binance Futures listings
    2. Top gainers/losers
    3. High volume movers
    4. Unusual funding rates
    """
    
    def __init__(self, exchange):
        self.exchange = exchange
        self.known_symbols = set()
        self.new_listings = []
        self.last_scan_time = None
        self._load_cache()
    
    def _load_cache(self):
        """Load cached data"""
        try:
            if os.path.exists(CACHE_FILE):
                with open(CACHE_FILE, 'r') as f:
                    data = json.load(f)
                    self.known_symbols = set(data.get('known_symbols', []))
                    self.last_scan_time = data.get('last_scan_time')
                    logger.info(f"Loaded {len(self.known_symbols)} known symbols from cache")
        except Exception as e:
            logger.error(f"Error loading cache: {e}")
            self.known_symbols = set()
    
    def _save_cache(self):
        """Save cache data"""
        try:
            os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
            with open(CACHE_FILE, 'w') as f:
                json.dump({
                    'known_symbols': list(self.known_symbols),
                    'last_scan_time': datetime.now().isoformat(),
                }, f)
        except Exception as e:
            logger.error(f"Error saving cache: {e}")
    
    def get_all_futures_symbols(self) -> List[str]:
        """Get all available USDT perpetual futures symbols"""
        try:
            exchange_info = self.exchange.client.futures_exchange_info()
            symbols = []
            
            for s in exchange_info.get('symbols', []):
                # Only USDT perpetuals that are trading
                if (s.get('quoteAsset') == 'USDT' and 
                    s.get('contractType') == 'PERPETUAL' and
                    s.get('status') == 'TRADING'):
                    symbols.append(s['symbol'])
            
            return symbols
        except Exception as e:
            logger.error(f"Error getting futures symbols: {e}")
            return []
    
    def detect_new_listings(self) -> List[str]:
        """
        Detect newly listed futures pairs
        New listings often pump 20-100% on first day!
        """
        current_symbols = set(self.get_all_futures_symbols())
        
        if not self.known_symbols:
            # First run - save current symbols
            self.known_symbols = current_symbols
            self._save_cache()
            logger.info(f"Initialized with {len(current_symbols)} symbols")
            return []
        
        # Find new symbols
        new_symbols = current_symbols - self.known_symbols
        
        if new_symbols:
            logger.info(f"🚀 NEW LISTINGS DETECTED: {new_symbols}")
            self.new_listings = list(new_symbols)
            
            # Update known symbols
            self.known_symbols = current_symbols
            self._save_cache()
        
        return list(new_symbols)
    
    def get_top_movers(self, limit: int = 20) -> Dict[str, List[Dict]]:
        """
        Get top gainers and losers in the last 24h
        These often have momentum for scalping
        """
        try:
            tickers = self.exchange.client.futures_ticker()
            
            # Filter USDT pairs and sort
            usdt_tickers = [
                t for t in tickers 
                if t['symbol'].endswith('USDT') and float(t.get('quoteVolume', 0)) > 1000000
            ]
            
            # Sort by price change
            sorted_tickers = sorted(
                usdt_tickers, 
                key=lambda x: float(x.get('priceChangePercent', 0)),
                reverse=True
            )
            
            gainers = []
            losers = []
            
            for t in sorted_tickers[:limit]:
                gainers.append({
                    'symbol': t['symbol'],
                    'price': float(t['lastPrice']),
                    'change_pct': float(t['priceChangePercent']),
                    'volume': float(t['quoteVolume']),
                })
            
            for t in sorted_tickers[-limit:]:
                losers.append({
                    'symbol': t['symbol'],
                    'price': float(t['lastPrice']),
                    'change_pct': float(t['priceChangePercent']),
                    'volume': float(t['quoteVolume']),
                })
            
            losers.reverse()  # Most negative first
            
            return {
                'gainers': gainers,
                'losers': losers
            }
            
        except Exception as e:
            logger.error(f"Error getting top movers: {e}")
            return {'gainers': [], 'losers': []}
    
    def get_high_volume_alerts(self, volume_threshold: float = 3.0) -> List[Dict]:
        """
        Find coins with unusual volume spikes
        High volume = potential big move incoming
        """
        alerts = []
        
        try:
            tickers = self.exchange.client.futures_ticker()
            
            for t in tickers:
                if not t['symbol'].endswith('USDT'):
                    continue
                
                # We need historical volume to compare
                # For now, use high 24h volume as a proxy
                volume = float(t.get('quoteVolume', 0))
                
                # Alert if volume > $100M (major activity)
                if volume > 50_000_000:
                    alerts.append({
                        'symbol': t['symbol'],
                        'price': float(t['lastPrice']),
                        'change_pct': float(t['priceChangePercent']),
                        'volume_usd': volume,
                        'reason': 'High 24h volume'
                    })
            
            # Sort by volume
            alerts.sort(key=lambda x: x['volume_usd'], reverse=True)
            return alerts[:20]
            
        except Exception as e:
            logger.error(f"Error getting volume alerts: {e}")
            return []
    
    def get_extreme_funding_rates(self) -> Dict[str, List[Dict]]:
        """
        Find coins with extreme funding rates
        
        High positive funding (>0.05%) = too many longs, potential SHORT
        High negative funding (<-0.05%) = too many shorts, potential LONG
        
        This is a proven alpha strategy!
        """
        extreme_positive = []
        extreme_negative = []
        
        try:
            # Get all funding rates
            funding_rates = self.exchange.client.futures_funding_rate()
            
            # Get unique symbols with latest funding
            latest_funding = {}
            for fr in funding_rates:
                symbol = fr['symbol']
                if symbol not in latest_funding:
                    latest_funding[symbol] = float(fr['fundingRate'])
            
            for symbol, rate in latest_funding.items():
                if not symbol.endswith('USDT'):
                    continue
                
                try:
                    ticker = self.exchange.client.futures_symbol_ticker(symbol=symbol)
                    price = float(ticker['price'])
                except:
                    price = 0
                
                data = {
                    'symbol': symbol,
                    'funding_rate': rate,
                    'funding_pct': rate * 100,
                    'price': price,
                    'annual_rate': rate * 3 * 365 * 100,  # Annualized
                }
                
                # Extreme positive (>0.05% = 0.15% daily = 54% annual)
                if rate >= 0.0005:
                    data['signal'] = 'SHORT'
                    data['reason'] = f'Overcrowded longs paying {rate*100:.3f}% per 8h'
                    extreme_positive.append(data)
                
                # Extreme negative
                elif rate <= -0.0005:
                    data['signal'] = 'LONG'
                    data['reason'] = f'Overcrowded shorts paying {abs(rate)*100:.3f}% per 8h'
                    extreme_negative.append(data)
            
            # Sort by extremity
            extreme_positive.sort(key=lambda x: x['funding_rate'], reverse=True)
            extreme_negative.sort(key=lambda x: x['funding_rate'])
            
            return {
                'short_opportunities': extreme_positive[:10],
                'long_opportunities': extreme_negative[:10]
            }
            
        except Exception as e:
            logger.error(f"Error getting funding rates: {e}")
            return {'short_opportunities': [], 'long_opportunities': []}
    
    def get_volatility_leaders(self, limit: int = 10) -> List[Dict]:
        """
        Find most volatile coins (good for scalping)
        High ATR% = more profit potential
        """
        volatility_list = []
        
        try:
            symbols = self.get_all_futures_symbols()[:50]  # Top 50 by volume
            
            for symbol in symbols:
                try:
                    klines = self.exchange.client.futures_klines(
                        symbol=symbol,
                        interval='1h',
                        limit=24
                    )
                    
                    if len(klines) < 24:
                        continue
                    
                    # Calculate ATR-like volatility
                    ranges = []
                    for k in klines:
                        high = float(k[2])
                        low = float(k[3])
                        close = float(k[4])
                        range_pct = ((high - low) / close) * 100
                        ranges.append(range_pct)
                    
                    avg_range = sum(ranges) / len(ranges)
                    
                    volatility_list.append({
                        'symbol': symbol,
                        'avg_hourly_range_pct': avg_range,
                        'price': float(klines[-1][4]),
                    })
                    
                    time.sleep(0.1)  # Rate limiting
                    
                except Exception as e:
                    continue
            
            # Sort by volatility
            volatility_list.sort(key=lambda x: x['avg_hourly_range_pct'], reverse=True)
            return volatility_list[:limit]
            
        except Exception as e:
            logger.error(f"Error getting volatility leaders: {e}")
            return []
    
    def full_market_scan(self) -> Dict:
        """
        Comprehensive market scan - run this periodically
        Returns all opportunities found
        """
        logger.info("Starting full market scan...")
        
        results = {
            'timestamp': datetime.now().isoformat(),
            'new_listings': [],
            'top_gainers': [],
            'top_losers': [],
            'funding_shorts': [],
            'funding_longs': [],
            'high_volume': [],
            'most_volatile': [],
        }
        
        # 1. Check for new listings (HIGHEST PRIORITY)
        new_listings = self.detect_new_listings()
        if new_listings:
            results['new_listings'] = new_listings
            logger.info(f"🚀 NEW LISTINGS: {new_listings}")
        
        # 2. Get top movers
        movers = self.get_top_movers(10)
        results['top_gainers'] = movers.get('gainers', [])[:5]
        results['top_losers'] = movers.get('losers', [])[:5]
        
        # 3. Get funding rate opportunities
        funding = self.get_extreme_funding_rates()
        results['funding_shorts'] = funding.get('short_opportunities', [])[:5]
        results['funding_longs'] = funding.get('long_opportunities', [])[:5]
        
        # 4. High volume alerts
        results['high_volume'] = self.get_high_volume_alerts()[:5]
        
        logger.info(f"Scan complete. Found {len(results['new_listings'])} new listings, "
                   f"{len(results['funding_shorts'])} short opps, {len(results['funding_longs'])} long opps")
        
        return results
    
    def get_best_opportunities(self) -> List[Dict]:
        """
        Get the best current opportunities ranked by potential
        """
        opportunities = []
        
        scan = self.full_market_scan()
        
        # Priority 1: New listings (highest potential)
        for symbol in scan['new_listings']:
            opportunities.append({
                'symbol': symbol,
                'type': 'NEW_LISTING',
                'priority': 1,
                'potential': 'HIGH',
                'action': 'LONG',
                'reason': 'New listing - often pumps 20-100%',
            })
        
        # Priority 2: Extreme funding rates
        for opp in scan['funding_shorts']:
            opportunities.append({
                'symbol': opp['symbol'],
                'type': 'FUNDING_FADE',
                'priority': 2,
                'potential': 'MEDIUM',
                'action': 'SHORT',
                'reason': opp['reason'],
                'funding_rate': opp['funding_rate'],
            })
        
        for opp in scan['funding_longs']:
            opportunities.append({
                'symbol': opp['symbol'],
                'type': 'FUNDING_FADE',
                'priority': 2,
                'potential': 'MEDIUM',
                'action': 'LONG',
                'reason': opp['reason'],
                'funding_rate': opp['funding_rate'],
            })
        
        # Priority 3: DISABLED - Falling knife logic removed
        # Backtesting showed longing coins down 10%+ is a losing strategy
        # These are falling knives, not bounces - most continue falling
        # for loser in scan['top_losers'][:3]:
        #     if loser['change_pct'] < -10:
        #         opportunities.append({...})
        
        # Priority 4: Big gainers (momentum continuation)
        for gainer in scan['top_gainers'][:3]:
            if gainer['change_pct'] > 10:  # Up more than 10%
                opportunities.append({
                    'symbol': gainer['symbol'],
                    'type': 'MOMENTUM',
                    'priority': 4,
                    'potential': 'MEDIUM',
                    'action': 'LONG',
                    'reason': f"Up {gainer['change_pct']:.1f}% - strong momentum",
                    'price': gainer['price'],
                })
        
        # Sort by priority
        opportunities.sort(key=lambda x: x['priority'])
        
        return opportunities


def get_recommended_pairs(exchange) -> List[str]:
    """
    Dynamically get recommended trading pairs based on current market.
    Now combines 3 data sources:
    1. Binance Futures top movers (real-time)
    2. CoinGecko trending + gainers (social momentum)
    3. Curated high-ROI coins (backtested)
    """
    scanner = DynamicMarketScanner(exchange)
    from config.pairs import BLACKLISTED_PAIRS
    
    # Get Binance top movers
    movers = scanner.get_top_movers(30)
    
    recommended = []
    seen = set()
    
    def _add(symbol):
        if symbol not in seen and symbol not in BLACKLISTED_PAIRS and symbol.isascii():
            seen.add(symbol)
            recommended.append(symbol)
    
    # === SOURCE 1: Binance top movers (real-time price action) ===
    for g in movers['gainers'][:7]:
        if g['volume'] > 50_000_000:
            _add(g['symbol'])
    for l in movers['losers'][:7]:
        if l['volume'] > 50_000_000:
            _add(l['symbol'])
    
    # === SOURCE 2: CoinGecko trending + top gainers (social momentum) ===
    try:
        cg = get_coingecko()
        all_binance_symbols = scanner.get_all_futures_symbols()
        
        # CoinGecko trending coins available on Binance Futures
        cg_trending = cg.get_tradeable_trending(all_binance_symbols)
        for sym in cg_trending:
            _add(sym)
        
        if cg_trending:
            logger.info(f"CoinGecko added {len(cg_trending)} trending coins: {cg_trending[:5]}")
    except Exception as e:
        logger.warning(f"CoinGecko integration skipped: {e}")
    
    # === SOURCE 3: Curated high-ROI coins (Coinbase/CryptoRank/CoinGecko research) ===
    established = [
        # Tier 1: Hot trending (CoinGecko/Coinbase/CryptoRank verified)
        'BERAUSDT', 'ASTERUSDT', 'MEUSDT', 'TNSRUSDT',
        'DYMUSDT', 'PIPPINUSDT', 'MOVEUSDT', 'GRASSUSDT',
        # Tier 2: Strong momentum + high liquidity
        'HYPEUSDT', 'ZECUSDT', 'SOLUSDT', 'DOGEUSDT',
        'TRUMPUSDT', 'WLDUSDT', 'SUSDT', 'FILUSDT',
        'TAOUSDT', 'LINEAUSDT',
        # Tier 3: Solid mid-caps
        'PENGUUSDT', 'HBARUSDT', 'ATOMUSDT', 'TONUSDT',
        'ONDOUSDT', 'JUPUSDT', 'ICPUSDT', 'PUMPUSDT',
        'SAGAUSDT', 'IPUSDT',
        # Tier 4: Classic alts with volume
        'BCHUSDT', 'DASHUSDT',
    ]
    for m in established:
        _add(m)
    
    return recommended[:100]