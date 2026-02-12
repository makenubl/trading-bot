"""
CoinGecko Market Intelligence Module
=====================================
Deep research engine using CoinGecko free API:
- Trending coins (top 15 most searched)
- Top gainers/losers (24h price action)
- Market cap & volume analysis
- Category momentum (DeFi, AI, Meme, L2, etc.)
- Coin fundamentals (market cap, volume, supply)
- Smart coin scoring for trading decisions

Free API: 30 calls/min, no key needed
"""
import time
import json
import os
import threading
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
import requests

from utils.logger import get_logger

logger = get_logger(__name__)

# === Config ===
BASE_URL = "https://api.coingecko.com/api/v3"
CACHE_DIR = "data/cache"
CACHE_TTL_MINUTES = 10  # CoinGecko updates trending every 10min
REQUEST_DELAY = 2.5  # Stay under 30 calls/min limit
MAX_RETRIES = 3


class CoinGeckoResearch:
    """
    Deep crypto research engine powered by CoinGecko.
    Provides trending coins, gainers/losers, category analysis,
    and a composite score for each coin.
    """

    def __init__(self):
        self._session = requests.Session()
        self._session.headers.update({
            "Accept": "application/json",
            "User-Agent": "TradingBot/5.1"
        })
        self._last_request_time = 0
        self._lock = threading.Lock()
        self._cache = {}
        os.makedirs(CACHE_DIR, exist_ok=True)
        self._load_disk_cache()
        logger.info("CoinGecko Research engine initialized")

    # =========================================================================
    # HTTP helpers with rate-limiting + caching
    # =========================================================================
    def _rate_limit(self):
        """Enforce rate limit (max 30 req/min = 1 per 2s)"""
        with self._lock:
            elapsed = time.time() - self._last_request_time
            if elapsed < REQUEST_DELAY:
                time.sleep(REQUEST_DELAY - elapsed)
            self._last_request_time = time.time()

    def _get(self, endpoint: str, params: dict = None, cache_key: str = None) -> Optional[dict]:
        """GET with caching + rate limiting + retries"""
        # Check memory cache
        if cache_key and cache_key in self._cache:
            entry = self._cache[cache_key]
            age_min = (time.time() - entry['ts']) / 60
            if age_min < CACHE_TTL_MINUTES:
                return entry['data']

        self._rate_limit()
        url = f"{BASE_URL}/{endpoint}"

        for attempt in range(MAX_RETRIES):
            try:
                resp = self._session.get(url, params=params, timeout=15)
                if resp.status_code == 429:
                    # Rate limited — back off
                    wait = 30 * (attempt + 1)
                    logger.warning(f"CoinGecko rate limited, waiting {wait}s...")
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                data = resp.json()
                # Cache result
                if cache_key:
                    self._cache[cache_key] = {'data': data, 'ts': time.time()}
                return data
            except requests.exceptions.RequestException as e:
                if attempt < MAX_RETRIES - 1:
                    time.sleep(5 * (attempt + 1))
                else:
                    logger.error(f"CoinGecko API error ({endpoint}): {e}")
                    return None
        return None

    def _load_disk_cache(self):
        """Load persistent cache from disk"""
        cache_file = os.path.join(CACHE_DIR, "coingecko_cache.json")
        try:
            if os.path.exists(cache_file):
                with open(cache_file, 'r') as f:
                    self._cache = json.load(f)
                logger.info(f"Loaded CoinGecko cache ({len(self._cache)} entries)")
        except Exception:
            self._cache = {}

    def _save_disk_cache(self):
        """Persist cache to disk"""
        cache_file = os.path.join(CACHE_DIR, "coingecko_cache.json")
        try:
            # Only save fresh entries
            fresh = {k: v for k, v in self._cache.items()
                     if (time.time() - v.get('ts', 0)) < 3600}
            with open(cache_file, 'w') as f:
                json.dump(fresh, f, indent=2, default=str)
        except Exception as e:
            logger.error(f"Cache save error: {e}")

    # =========================================================================
    # 1. TRENDING COINS (top 15 most searched in 24h)
    # =========================================================================
    def get_trending_coins(self) -> List[Dict]:
        """
        Get top 15 trending coins on CoinGecko.
        These are the most searched coins — early signal for momentum.
        """
        data = self._get("search/trending", cache_key="trending")
        if not data:
            return []

        trending = []
        for item in data.get('coins', []):
            coin = item.get('item', {})
            price_data = coin.get('data', {})
            price_change = price_data.get('price_change_percentage_24h', {})
            change_usd = price_change.get('usd', 0) if isinstance(price_change, dict) else 0

            trending.append({
                'id': coin.get('id', ''),
                'symbol': coin.get('symbol', '').upper(),
                'name': coin.get('name', ''),
                'market_cap_rank': coin.get('market_cap_rank', 9999),
                'price_usd': price_data.get('price', 0),
                'price_change_24h': change_usd,
                'market_cap': price_data.get('market_cap', '$0'),
                'total_volume': price_data.get('total_volume', '$0'),
                'score': coin.get('score', 99),  # 0=most trending
            })

        logger.info(f"CoinGecko trending: {len(trending)} coins fetched")
        return trending

    # =========================================================================
    # 2. TRENDING CATEGORIES (market sector momentum)
    # =========================================================================
    def get_trending_categories(self) -> List[Dict]:
        """
        Get top trending categories (DeFi, AI, Meme, L2, etc.)
        Useful for sector rotation signals.
        """
        data = self._get("search/trending", cache_key="trending")
        if not data:
            return []

        categories = []
        for cat in data.get('categories', []):
            cat_data = cat.get('data', {})
            change = cat_data.get('market_cap_change_percentage_24h', {})
            change_usd = change.get('usd', 0) if isinstance(change, dict) else 0

            categories.append({
                'id': cat.get('id', 0),
                'name': cat.get('name', ''),
                'market_cap': cat_data.get('market_cap', 0),
                'market_cap_change_24h': change_usd,
                'coins_count': cat.get('coins_count', 0),
                'slug': cat.get('slug', ''),
            })

        return categories

    # =========================================================================
    # 3. TOP GAINERS & LOSERS (24h movers from market data)
    # =========================================================================
    def get_top_movers(self, limit: int = 50) -> Dict[str, List[Dict]]:
        """
        Get top gainers and losers from CoinGecko market data.
        Filters for coins with:
        - Market cap > $10M (real projects)
        - 24h volume > $1M (tradeable)
        """
        # CoinGecko markets endpoint: top 250 coins by market cap
        all_coins = []
        for page in [1, 2]:
            data = self._get(
                "coins/markets",
                params={
                    'vs_currency': 'usd',
                    'order': 'market_cap_desc',
                    'per_page': 250,
                    'page': page,
                    'sparkline': 'false',
                    'price_change_percentage': '1h,24h,7d',
                },
                cache_key=f"markets_page{page}"
            )
            if data:
                all_coins.extend(data)
            if page == 1:
                time.sleep(REQUEST_DELAY)

        if not all_coins:
            return {'gainers': [], 'losers': []}

        # Filter real tradeable coins
        filtered = []
        for c in all_coins:
            mc = c.get('market_cap', 0) or 0
            vol = c.get('total_volume', 0) or 0
            change = c.get('price_change_percentage_24h', 0) or 0
            if mc > 10_000_000 and vol > 1_000_000:
                filtered.append({
                    'id': c.get('id', ''),
                    'symbol': (c.get('symbol', '') or '').upper(),
                    'name': c.get('name', ''),
                    'price': c.get('current_price', 0),
                    'market_cap': mc,
                    'volume_24h': vol,
                    'change_1h': c.get('price_change_percentage_1h_in_currency', 0) or 0,
                    'change_24h': change,
                    'change_7d': c.get('price_change_percentage_7d_in_currency', 0) or 0,
                    'market_cap_rank': c.get('market_cap_rank', 9999),
                    'vol_to_mcap': vol / mc if mc > 0 else 0,
                })

        # Sort for gainers (desc) and losers (asc)
        by_change = sorted(filtered, key=lambda x: x['change_24h'], reverse=True)
        gainers = by_change[:limit]
        losers = by_change[-limit:]
        losers.reverse()

        logger.info(f"CoinGecko movers: {len(gainers)} gainers, {len(losers)} losers")
        return {'gainers': gainers, 'losers': losers}

    # =========================================================================
    # 4. GLOBAL MARKET OVERVIEW
    # =========================================================================
    def get_global_market(self) -> Dict:
        """
        Global crypto market stats:
        - Total market cap, BTC dominance, market sentiment
        """
        data = self._get("global", cache_key="global_market")
        if not data:
            return {}

        gd = data.get('data', {})
        return {
            'total_market_cap_usd': gd.get('total_market_cap', {}).get('usd', 0),
            'total_volume_usd': gd.get('total_volume', {}).get('usd', 0),
            'btc_dominance': gd.get('market_cap_percentage', {}).get('btc', 0),
            'eth_dominance': gd.get('market_cap_percentage', {}).get('eth', 0),
            'market_cap_change_24h': gd.get('market_cap_change_percentage_24h_usd', 0),
            'active_cryptocurrencies': gd.get('active_cryptocurrencies', 0),
            'markets': gd.get('markets', 0),
            'updated_at': datetime.fromtimestamp(gd.get('updated_at', 0)).isoformat() if gd.get('updated_at') else '',
        }

    # =========================================================================
    # 5. COIN DETAIL LOOKUP
    # =========================================================================
    def get_coin_details(self, coin_id: str) -> Optional[Dict]:
        """
        Get detailed info for a specific coin by CoinGecko ID.
        Includes: description, links, community data, dev activity.
        """
        data = self._get(
            f"coins/{coin_id}",
            params={
                'localization': 'false',
                'tickers': 'false',
                'market_data': 'true',
                'community_data': 'true',
                'developer_data': 'true',
            },
            cache_key=f"coin_{coin_id}"
        )
        if not data:
            return None

        md = data.get('market_data', {})
        community = data.get('community_data', {})
        dev = data.get('developer_data', {})

        return {
            'id': data.get('id'),
            'symbol': (data.get('symbol', '') or '').upper(),
            'name': data.get('name', ''),
            'description': (data.get('description', {}).get('en', '') or '')[:500],
            'categories': data.get('categories', []),
            'market_cap_rank': data.get('market_cap_rank', 9999),
            'price_usd': md.get('current_price', {}).get('usd', 0),
            'market_cap': md.get('market_cap', {}).get('usd', 0),
            'total_volume': md.get('total_volume', {}).get('usd', 0),
            'circulating_supply': md.get('circulating_supply', 0),
            'total_supply': md.get('total_supply', 0),
            'max_supply': md.get('max_supply', 0),
            'ath': md.get('ath', {}).get('usd', 0),
            'ath_change_pct': md.get('ath_change_percentage', {}).get('usd', 0),
            'atl': md.get('atl', {}).get('usd', 0),
            'change_24h': md.get('price_change_percentage_24h', 0),
            'change_7d': md.get('price_change_percentage_7d', 0),
            'change_30d': md.get('price_change_percentage_30d', 0),
            'high_24h': md.get('high_24h', {}).get('usd', 0),
            'low_24h': md.get('low_24h', {}).get('usd', 0),
            # Community signals
            'twitter_followers': community.get('twitter_followers', 0),
            'reddit_subscribers': community.get('reddit_subscribers', 0),
            'telegram_members': community.get('telegram_channel_user_count', 0),
            # Dev activity
            'github_forks': dev.get('forks', 0),
            'github_stars': dev.get('stars', 0),
            'github_commits_4w': dev.get('commit_count_4_weeks', 0),
            'github_contributors': dev.get('pull_request_contributors', 0),
        }

    # =========================================================================
    # 6. SYMBOL MAPPING: CoinGecko ID <-> Binance symbol
    # =========================================================================
    _SYMBOL_TO_CG_ID = None

    def _build_symbol_map(self) -> Dict[str, str]:
        """Build mapping from ticker symbols to CoinGecko IDs"""
        if CoinGeckoResearch._SYMBOL_TO_CG_ID is not None:
            return CoinGeckoResearch._SYMBOL_TO_CG_ID

        cache_file = os.path.join(CACHE_DIR, "cg_symbol_map.json")
        # Try disk cache first (valid for 24h)
        if os.path.exists(cache_file):
            try:
                with open(cache_file, 'r') as f:
                    cached = json.load(f)
                if time.time() - cached.get('ts', 0) < 86400:
                    CoinGeckoResearch._SYMBOL_TO_CG_ID = cached.get('map', {})
                    return CoinGeckoResearch._SYMBOL_TO_CG_ID
            except Exception:
                pass

        # Fetch coin list from API
        data = self._get("coins/list", params={'include_platform': 'false'}, cache_key="coins_list")
        if not data:
            CoinGeckoResearch._SYMBOL_TO_CG_ID = {}
            return {}

        # Build symbol -> id map (prefer higher ranked / more well-known)
        symbol_map = {}
        for coin in data:
            sym = (coin.get('symbol', '') or '').upper()
            cg_id = coin.get('id', '')
            if sym and cg_id:
                # If duplicate symbol, keep the shorter/simpler ID (usually the main coin)
                if sym not in symbol_map or len(cg_id) < len(symbol_map[sym]):
                    symbol_map[sym] = cg_id

        CoinGeckoResearch._SYMBOL_TO_CG_ID = symbol_map

        # Save to disk
        try:
            with open(cache_file, 'w') as f:
                json.dump({'ts': time.time(), 'map': symbol_map}, f)
        except Exception:
            pass

        logger.info(f"Built CoinGecko symbol map: {len(symbol_map)} coins")
        return symbol_map

    def binance_to_cg_id(self, binance_symbol: str) -> Optional[str]:
        """Convert Binance symbol (e.g., 'HYPEUSDT') to CoinGecko ID"""
        symbol_map = self._build_symbol_map()
        # Strip 'USDT' suffix and handle '1000' prefix
        ticker = binance_symbol.replace('USDT', '').replace('1000', '')
        return symbol_map.get(ticker)

    # =========================================================================
    # 7. COMPOSITE COIN SCORING (the brain)
    # =========================================================================
    def score_coin(self, coin_data: Dict) -> float:
        """
        Score a coin 0-100 based on multiple CoinGecko factors.
        Higher = more attractive for trading.

        Factors:
        - Momentum (24h, 7d price change)
        - Volume/MCap ratio (liquidity health)
        - Market cap rank (lower = more stable)
        - Trending status
        - Community activity
        - Dev activity
        """
        score = 50.0  # Base score

        # --- Momentum (0-25 pts) ---
        change_24h = coin_data.get('change_24h', 0) or 0
        change_7d = coin_data.get('change_7d', 0) or 0

        # 24h momentum: +5-15% is ideal for scalping
        if 3 <= change_24h <= 20:
            score += min(15, change_24h * 0.8)
        elif 0 < change_24h < 3:
            score += change_24h * 2
        elif -5 < change_24h < 0:
            score += 2  # Small dip = buy opportunity
        elif change_24h < -10:
            score -= 10  # Falling knife penalty

        # 7d trend alignment
        if change_7d > 5 and change_24h > 0:
            score += 10  # Strong uptrend continuation
        elif change_7d < -10:
            score -= 5  # Downtrend penalty

        # --- Volume health (0-15 pts) ---
        vol_mcap = coin_data.get('vol_to_mcap', 0) or 0
        if 0.1 <= vol_mcap <= 0.5:
            score += 10  # Healthy volume
        elif vol_mcap > 0.5:
            score += 15  # Exceptional volume = high interest
        elif vol_mcap > 0.05:
            score += 5
        # Low volume penalty
        if vol_mcap < 0.01:
            score -= 10

        # --- Market cap rank (0-10 pts) ---
        rank = coin_data.get('market_cap_rank', 9999) or 9999
        if rank <= 50:
            score += 10
        elif rank <= 100:
            score += 8
        elif rank <= 200:
            score += 5
        elif rank <= 500:
            score += 2

        # --- Community (0-10 pts) ---
        twitter = coin_data.get('twitter_followers', 0) or 0
        reddit = coin_data.get('reddit_subscribers', 0) or 0
        total_community = twitter + reddit
        if total_community > 500_000:
            score += 10
        elif total_community > 100_000:
            score += 7
        elif total_community > 10_000:
            score += 3

        # --- Dev activity (0-10 pts) ---
        commits = coin_data.get('github_commits_4w', 0) or 0
        if commits > 100:
            score += 10
        elif commits > 30:
            score += 6
        elif commits > 5:
            score += 3

        return max(0.0, min(100.0, score))

    # =========================================================================
    # 8. MASTER RESEARCH: Find best trading candidates
    # =========================================================================
    def discover_opportunities(self, binance_symbols: List[str] = None) -> Dict:
        """
        Full market research combining all CoinGecko data.
        Returns ranked opportunities with scores.

        Args:
            binance_symbols: Current Binance futures symbols to cross-reference
        """
        logger.info("CoinGecko deep research starting...")
        results = {
            'timestamp': datetime.now().isoformat(),
            'global_market': {},
            'trending_coins': [],
            'trending_categories': [],
            'top_gainers': [],
            'top_losers': [],
            'recommended_additions': [],  # New coins to add to watchlist
            'recommended_removals': [],   # Coins to consider removing
            'category_momentum': {},
        }

        # 1. Global market context
        results['global_market'] = self.get_global_market()

        # 2. Trending coins
        trending = self.get_trending_coins()
        results['trending_coins'] = trending

        # 3. Trending categories
        categories = self.get_trending_categories()
        results['trending_categories'] = categories

        # 4. Top movers
        movers = self.get_top_movers(30)
        results['top_gainers'] = movers.get('gainers', [])[:20]
        results['top_losers'] = movers.get('losers', [])[:20]

        # 5. Cross-reference with Binance futures
        if binance_symbols:
            binance_tickers = set()
            for sym in binance_symbols:
                ticker = sym.replace('USDT', '').replace('1000', '')
                binance_tickers.add(ticker)

            # Find trending coins available on Binance Futures
            for coin in trending:
                sym = coin.get('symbol', '')
                if sym in binance_tickers:
                    coin['on_binance_futures'] = True
                    coin['binance_symbol'] = f"{sym}USDT"
                else:
                    coin['on_binance_futures'] = False

            # Find top gainers available on Binance Futures
            for coin in results['top_gainers']:
                sym = coin.get('symbol', '')
                if sym in binance_tickers:
                    coin['on_binance_futures'] = True
                    coin['binance_symbol'] = f"{sym}USDT"

                    # Score the coin
                    coin['cg_score'] = self.score_coin(coin)

                    # Recommend high-scoring coins not in current watchlist
                    if coin['cg_score'] >= 65:
                        results['recommended_additions'].append({
                            'symbol': f"{sym}USDT",
                            'name': coin.get('name', ''),
                            'score': coin['cg_score'],
                            'change_24h': coin.get('change_24h', 0),
                            'volume': coin.get('volume_24h', 0),
                            'market_cap': coin.get('market_cap', 0),
                            'reason': self._explain_score(coin),
                        })

        # Sort recommendations by score
        results['recommended_additions'].sort(key=lambda x: x['score'], reverse=True)

        # 6. Category momentum analysis
        for cat in categories:
            results['category_momentum'][cat.get('name', '')] = {
                'change_24h': cat.get('market_cap_change_24h', 0),
                'coins_count': cat.get('coins_count', 0),
            }

        # Save cache
        self._save_disk_cache()

        logger.info(f"CoinGecko research complete: "
                    f"{len(trending)} trending, "
                    f"{len(results['recommended_additions'])} recommended additions")

        return results

    def _explain_score(self, coin: Dict) -> str:
        """Generate human-readable reason for a coin's score"""
        reasons = []
        change = coin.get('change_24h', 0) or 0
        vol_mcap = coin.get('vol_to_mcap', 0) or 0
        rank = coin.get('market_cap_rank', 9999) or 9999

        if change > 10:
            reasons.append(f"Strong momentum +{change:.1f}%")
        elif change > 3:
            reasons.append(f"Positive momentum +{change:.1f}%")
        elif change < -10:
            reasons.append(f"Sharp drop {change:.1f}% (caution)")

        if vol_mcap > 0.3:
            reasons.append("Very high volume/mcap")
        elif vol_mcap > 0.1:
            reasons.append("Healthy volume")

        if rank <= 50:
            reasons.append(f"Top {rank} coin")
        elif rank <= 200:
            reasons.append(f"Top {rank}")

        return " | ".join(reasons) if reasons else "Moderate signals"

    # =========================================================================
    # 9. GET TRADEABLE TRENDING (for dynamic scanner integration)
    # =========================================================================
    def get_tradeable_trending(self, available_binance_symbols: List[str]) -> List[str]:
        """
        Get trending coins that are available on Binance Futures.
        Returns list of Binance symbol strings like ['HYPEUSDT', 'BERAUSDT', ...]
        """
        binance_tickers = {}
        for sym in available_binance_symbols:
            ticker = sym.replace('USDT', '').replace('1000', '')
            binance_tickers[ticker] = sym

        tradeable = []

        # From trending
        trending = self.get_trending_coins()
        for coin in trending:
            sym = coin.get('symbol', '')
            if sym in binance_tickers:
                tradeable.append(binance_tickers[sym])

        # From top gainers
        movers = self.get_top_movers(30)
        for coin in movers.get('gainers', [])[:20]:
            sym = coin.get('symbol', '')
            if sym in binance_tickers and binance_tickers[sym] not in tradeable:
                change = coin.get('change_24h', 0) or 0
                vol = coin.get('volume_24h', 0) or 0
                # Only add if meaningful movement + volume
                if change > 3 and vol > 5_000_000:
                    tradeable.append(binance_tickers[sym])

        return tradeable

    # =========================================================================
    # 10. QUICK REPORT (for dashboard/logging)
    # =========================================================================
    def quick_report(self) -> str:
        """Generate a quick text summary of market conditions"""
        lines = []
        lines.append("=== CoinGecko Market Intel ===")

        # Global
        g = self.get_global_market()
        if g:
            mc = g.get('total_market_cap_usd', 0)
            mc_change = g.get('market_cap_change_24h', 0)
            btc_dom = g.get('btc_dominance', 0)
            lines.append(f"Market Cap: ${mc/1e12:.2f}T ({mc_change:+.1f}%) | BTC Dom: {btc_dom:.1f}%")

        # Trending
        trending = self.get_trending_coins()
        if trending:
            top3 = [f"{c['symbol']}({c['price_change_24h']:+.1f}%)" for c in trending[:5]]
            lines.append(f"Trending: {', '.join(top3)}")

        # Categories
        cats = self.get_trending_categories()
        if cats:
            cat_strs = [f"{c['name']}({c['market_cap_change_24h']:+.1f}%)" for c in cats[:3]]
            lines.append(f"Hot Categories: {', '.join(cat_strs)}")

        return "\n".join(lines)


# === Singleton instance ===
_instance = None


def get_coingecko() -> CoinGeckoResearch:
    """Get singleton CoinGecko research instance"""
    global _instance
    if _instance is None:
        _instance = CoinGeckoResearch()
    return _instance
