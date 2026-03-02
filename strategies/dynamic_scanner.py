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
from fundamentals.cryptorank import get_cryptorank

logger = get_logger(__name__)

# Cache file for tracking known symbols
CACHE_FILE = "data/market_cache.json"
TOP50_SNAPSHOT_FILE = "data/market_watch_top50.json"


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

    def _load_top50_snapshot(self) -> Optional[dict]:
        try:
            if not os.path.exists(TOP50_SNAPSHOT_FILE):
                return None
            with open(TOP50_SNAPSHOT_FILE, 'r') as f:
                data = json.load(f)
            ts = data.get('ts', 0)
            if time.time() - ts <= int(getattr(settings, 'MARKET_WATCH_REFRESH_SECONDS', 120)):
                return data
        except Exception:
            return None
        return None

    def _save_top50_snapshot(self, payload: dict):
        try:
            os.makedirs(os.path.dirname(TOP50_SNAPSHOT_FILE), exist_ok=True)
            payload = dict(payload)
            payload['ts'] = time.time()
            with open(TOP50_SNAPSHOT_FILE, 'w') as f:
                json.dump(payload, f)
        except Exception as e:
            logger.debug(f"Failed to save top50 snapshot: {e}")

    def get_multi_source_top50(self, limit: int = 50) -> Dict[str, List[Dict]]:
        """
        Build a ranked watchlist from Binance + CoinGecko + CryptoRank.
        Returns watchlist, gainers, losers and source metadata.
        """
        cached = self._load_top50_snapshot()
        if cached:
            return {
                'watchlist': cached.get('watchlist', [])[:limit],
                'gainers': cached.get('gainers', [])[:limit],
                'losers': cached.get('losers', [])[:limit],
                'sources': cached.get('sources', {}),
                'updated_at': cached.get('updated_at'),
            }

        available = set(self.get_all_futures_symbols())
        ticker_to_symbol = {}
        for sym in available:
            ticker = sym.replace('USDT', '').replace('1000', '')
            if ticker and ticker not in ticker_to_symbol:
                ticker_to_symbol[ticker] = sym

        merged: Dict[str, dict] = {}

        def _upsert(symbol: str, score: float, change_24h: Optional[float], volume_24h: Optional[float], source: str):
            if symbol not in available:
                return
            if symbol not in merged:
                merged[symbol] = {
                    'symbol': symbol,
                    'score': 0.0,
                    'change_24h': change_24h if change_24h is not None else 0.0,
                    'volume_24h': volume_24h if volume_24h is not None else 0.0,
                    'sources': set(),
                }
            row = merged[symbol]
            row['score'] += float(score)
            if change_24h is not None and abs(change_24h) > abs(row.get('change_24h', 0.0)):
                row['change_24h'] = float(change_24h)
            if volume_24h is not None and volume_24h > row.get('volume_24h', 0.0):
                row['volume_24h'] = float(volume_24h)
            row['sources'].add(source)

        # Binance movers (real-time exchange-driven)
        movers = self.get_top_movers(50)
        for idx, item in enumerate(movers.get('gainers', [])):
            _upsert(item['symbol'], score=120 - idx, change_24h=item.get('change_pct'), volume_24h=item.get('volume'), source='binance')
        for idx, item in enumerate(movers.get('losers', [])):
            _upsert(item['symbol'], score=120 - idx, change_24h=item.get('change_pct'), volume_24h=item.get('volume'), source='binance')

        # CoinGecko (trending + top movers mapped to Binance symbols)
        try:
            cg = get_coingecko()
            for idx, sym in enumerate(cg.get_tradeable_trending(list(available))[:50]):
                _upsert(sym, score=100 - idx, change_24h=None, volume_24h=None, source='coingecko_trending')
            cg_movers = cg.get_top_movers(50)
            for idx, c in enumerate(cg_movers.get('gainers', [])):
                bsym = ticker_to_symbol.get((c.get('symbol') or '').upper())
                if bsym:
                    _upsert(bsym, score=90 - idx, change_24h=c.get('change_24h'), volume_24h=c.get('volume_24h'), source='coingecko_movers')
            for idx, c in enumerate(cg_movers.get('losers', [])):
                bsym = ticker_to_symbol.get((c.get('symbol') or '').upper())
                if bsym:
                    _upsert(bsym, score=90 - idx, change_24h=c.get('change_24h'), volume_24h=c.get('volume_24h'), source='coingecko_movers')
        except Exception as e:
            logger.warning(f"CoinGecko market watch merge skipped: {e}")

        # CryptoRank movers mapped to Binance symbols
        try:
            cr = get_cryptorank()
            cr_movers = cr.get_top_movers(50)
            for idx, c in enumerate(cr_movers.get('gainers', [])):
                bsym = ticker_to_symbol.get((c.get('symbol') or '').upper())
                if bsym:
                    _upsert(bsym, score=80 - idx, change_24h=c.get('change_24h'), volume_24h=c.get('volume_24h'), source='cryptorank')
            for idx, c in enumerate(cr_movers.get('losers', [])):
                bsym = ticker_to_symbol.get((c.get('symbol') or '').upper())
                if bsym:
                    _upsert(bsym, score=80 - idx, change_24h=c.get('change_24h'), volume_24h=c.get('volume_24h'), source='cryptorank')
        except Exception as e:
            logger.warning(f"CryptoRank market watch merge skipped: {e}")

        rows = list(merged.values())
        rows.sort(key=lambda x: (x['score'], abs(x.get('change_24h', 0.0))), reverse=True)

        watchlist = []
        for row in rows[:limit]:
            watchlist.append({
                'symbol': row['symbol'],
                'score': round(row['score'], 2),
                'change_24h': round(float(row.get('change_24h', 0.0)), 3),
                'volume_24h': float(row.get('volume_24h', 0.0)),
                'sources': sorted(list(row.get('sources', set()))),
            })

        gainers = sorted(watchlist, key=lambda x: x.get('change_24h', 0.0), reverse=True)[:limit]
        losers = sorted(watchlist, key=lambda x: x.get('change_24h', 0.0))[:limit]

        payload = {
            'watchlist': watchlist,
            'gainers': gainers,
            'losers': losers,
            'sources': {
                'binance': True,
                'coingecko': True,
                'cryptorank': True,
            },
            'updated_at': datetime.now().isoformat(),
        }
        self._save_top50_snapshot(payload)
        return payload
    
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


def get_recommended_pairs(exchange, shorts_mode: bool = False) -> List[str]:
    """
    Dynamically get recommended trading pairs based on current market.
    Now combines 3 data sources:
    1. Binance Futures top movers (real-time)
    2. CoinGecko trending + gainers/losers (social momentum)
    3. Curated high-ROI coins (backtested)

    shorts_mode=True: use minimal SHORTS_BLACKLIST instead of full blacklist,
    and expand scan to 100 symbols so all movers reach the signal engine.
    """
    scanner = DynamicMarketScanner(exchange)
    if shorts_mode:
        from config.pairs import SHORTS_BLACKLIST as blacklist
    else:
        from config.pairs import BLACKLISTED_PAIRS as blacklist

    target = max(12, min(100, int(getattr(settings, 'MARKET_WATCH_TOP_N', 50))))
    if shorts_mode:
        target = 100  # Wider scan — let all CoinGecko/Binance movers through
    multi = scanner.get_multi_source_top50(limit=target)

    recommended: List[str] = []
    for row in multi.get('watchlist', []):
        symbol = row.get('symbol')
        if not symbol:
            continue
        if symbol in blacklist:
            continue
        if not symbol.isascii():
            continue
        recommended.append(symbol)

    mode_tag = " [SHORTS MODE]" if shorts_mode else ""
    logger.info(f"Dynamic scanner selected {len(recommended)} symbols from Binance+CoinGecko+CryptoRank{mode_tag}")
    return recommended[:100]