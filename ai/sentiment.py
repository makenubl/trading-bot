"""
Sentiment Integrator — Fetches market sentiment from public APIs.

Sources:
  1. Crypto Fear & Greed Index (alternative.me)
  2. Binance long/short ratio (built-in exchange data)

Returns a sentiment score from -1.0 (extreme fear/bearish) to +1.0 (extreme greed/bullish).
"""
import os
import json
import time
import requests
import threading
from datetime import datetime, timezone
from typing import Dict, Optional

from utils.logger import get_logger

logger = get_logger(__name__)

CACHE_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ai_models", "sentiment_cache.json")


class SentimentAnalyzer:
    """
    Multi-source sentiment analyzer for crypto markets.
    
    Sentiment score range:
      -1.0 = Extreme Fear (contrarian bullish signal for mean-reversion)
      -0.5 = Fear  
       0.0 = Neutral
      +0.5 = Greed
      +1.0 = Extreme Greed (contrarian bearish signal)
    """

    def __init__(self):
        self._cache = {}
        self._cache_time = 0
        self._cache_ttl = 300  # 5 minutes cache
        self._lock = threading.Lock()
        self._load_cache()

    def get_sentiment(self, exchange=None) -> Dict:
        """
        Get aggregated sentiment data.
        
        Args:
            exchange: optional BinanceExchange instance for long/short ratio
            
        Returns:
            {
                'score': float (-1 to +1),
                'label': str (e.g. "Fear", "Greed"),
                'fear_greed_index': int (0-100),
                'long_short_ratio': float,
                'signals': {
                    'fear_greed': 'bullish' | 'bearish' | 'neutral',
                    'long_short': 'bullish' | 'bearish' | 'neutral',
                },
                'updated_at': str,
            }
        """
        with self._lock:
            now = time.time()
            if self._cache and now - self._cache_time < self._cache_ttl:
                return self._cache

        result = {
            'score': 0.0,
            'label': 'Neutral',
            'fear_greed_index': 50,
            'long_short_ratio': 1.0,
            'signals': {},
            'updated_at': datetime.now(timezone.utc).isoformat(),
        }

        scores = []

        # ── Source 1: Fear & Greed Index ──
        try:
            fg = self._fetch_fear_greed()
            if fg is not None:
                result['fear_greed_index'] = fg['value']
                result['label'] = fg['label']
                
                # Convert 0-100 to sentiment signal
                # Contrarian approach: extreme fear = bullish opportunity,
                # extreme greed = bearish warning
                fg_score = (fg['value'] - 50) / 50  # -1 to +1
                scores.append(fg_score)
                
                if fg['value'] < 25:
                    result['signals']['fear_greed'] = 'bullish'  # Contrarian
                elif fg['value'] > 75:
                    result['signals']['fear_greed'] = 'bearish'  # Contrarian
                else:
                    result['signals']['fear_greed'] = 'neutral'
        except Exception as e:
            logger.debug(f"Fear & Greed fetch failed: {e}")

        # ── Source 2: Long/Short Ratio (Binance) ──
        if exchange:
            try:
                ls = self._fetch_long_short_ratio(exchange)
                if ls is not None:
                    result['long_short_ratio'] = ls
                    
                    # >1 = more longs (crowd bullish → contrarian bearish)
                    # <1 = more shorts (crowd bearish → contrarian bullish)
                    if ls > 1.5:
                        ls_score = -0.5  # Too many longs, bearish signal
                        result['signals']['long_short'] = 'bearish'
                    elif ls < 0.7:
                        ls_score = 0.5   # Too many shorts, bullish signal
                        result['signals']['long_short'] = 'bullish'
                    else:
                        ls_score = 0.0
                        result['signals']['long_short'] = 'neutral'
                    scores.append(ls_score)
            except Exception as e:
                logger.debug(f"Long/short ratio fetch failed: {e}")

        # ── Aggregate Score ──
        if scores:
            result['score'] = round(sum(scores) / len(scores), 3)

        # Cache result
        with self._lock:
            self._cache = result
            self._cache_time = time.time()
            self._save_cache()

        return result

    def get_trading_adjustment(self, exchange=None) -> Dict:
        """
        Get adjustments for trading decisions based on sentiment.
        
        Returns:
            {
                'long_multiplier': float (0.5-1.5),
                'short_multiplier': float (0.5-1.5),
                'confidence_boost': float (-0.1 to +0.1),
                'recommendation': str,
            }
        """
        sentiment = self.get_sentiment(exchange)
        score = sentiment['score']
        fg = sentiment['fear_greed_index']
        
        # Default: no adjustment
        adj = {
            'long_multiplier': 1.0,
            'short_multiplier': 1.0,
            'confidence_boost': 0.0,
            'recommendation': 'neutral',
        }
        
        # Extreme Fear (FG < 20): boost longs, reduce shorts
        if fg < 20:
            adj['long_multiplier'] = 1.3
            adj['short_multiplier'] = 0.7
            adj['confidence_boost'] = 0.05
            adj['recommendation'] = 'favor_longs'
        
        # Fear (FG 20-35): slight long bias
        elif fg < 35:
            adj['long_multiplier'] = 1.15
            adj['short_multiplier'] = 0.85
            adj['confidence_boost'] = 0.03
            adj['recommendation'] = 'slight_long_bias'
        
        # Greed (FG 65-80): slight short bias
        elif fg > 65:
            adj['long_multiplier'] = 0.85
            adj['short_multiplier'] = 1.15
            adj['confidence_boost'] = 0.03
            adj['recommendation'] = 'slight_short_bias'
        
        # Extreme Greed (FG > 80): boost shorts, reduce longs
        elif fg > 80:
            adj['long_multiplier'] = 0.7
            adj['short_multiplier'] = 1.3
            adj['confidence_boost'] = 0.05
            adj['recommendation'] = 'favor_shorts'
        
        return adj

    def _fetch_fear_greed(self) -> Optional[Dict]:
        """Fetch Crypto Fear & Greed Index from alternative.me"""
        try:
            resp = requests.get(
                "https://api.alternative.me/fng/?limit=1",
                timeout=10
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get('data'):
                    entry = data['data'][0]
                    return {
                        'value': int(entry['value']),
                        'label': entry['value_classification'],
                        'timestamp': entry['timestamp'],
                    }
        except Exception as e:
            logger.debug(f"Fear & Greed API error: {e}")
        return None

    def _fetch_long_short_ratio(self, exchange) -> Optional[float]:
        """Fetch BTC global long/short ratio from Binance"""
        try:
            result = exchange.client.futures_global_longshort_ratio(
                symbol='BTCUSDT', period='1h', limit=1
            )
            if result:
                return float(result[0]['longShortRatio'])
        except Exception as e:
            logger.debug(f"Long/short ratio API error: {e}")
        return None

    def _save_cache(self):
        """Save cache to disk"""
        try:
            os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
            with open(CACHE_FILE, "w") as f:
                json.dump(self._cache, f, indent=2)
        except:
            pass

    def _load_cache(self):
        """Load cache from disk"""
        try:
            if os.path.exists(CACHE_FILE):
                with open(CACHE_FILE, "r") as f:
                    self._cache = json.load(f)
        except:
            pass

    def get_stats(self) -> Dict:
        """Get sentiment stats for the dashboard"""
        s = self._cache or {}
        return {
            'score': s.get('score', 0),
            'label': s.get('label', 'Unknown'),
            'fear_greed_index': s.get('fear_greed_index', 50),
            'long_short_ratio': s.get('long_short_ratio', 1.0),
            'signals': s.get('signals', {}),
            'updated_at': s.get('updated_at'),
        }
