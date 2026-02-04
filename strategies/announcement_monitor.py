"""
Binance Announcement Scraper
Monitors Binance for new listings BEFORE they go live!
"""
import requests
import re
import time
import json
import os
from datetime import datetime
from typing import List, Dict, Optional

from utils.logger import get_logger

logger = get_logger(__name__)

ANNOUNCEMENT_CACHE = "data/announcements.json"

class BinanceAnnouncementMonitor:
    """
    Monitor Binance announcements for:
    1. New futures listings
    2. Delisting warnings
    3. Important market updates
    """
    
    # Binance API endpoints
    ANNOUNCEMENT_API = "https://www.binance.com/bapi/composite/v1/public/cms/article/catalog/list/query"
    
    def __init__(self):
        self.seen_articles = set()
        self._load_cache()
    
    def _load_cache(self):
        """Load previously seen articles"""
        try:
            if os.path.exists(ANNOUNCEMENT_CACHE):
                with open(ANNOUNCEMENT_CACHE, 'r') as f:
                    data = json.load(f)
                    self.seen_articles = set(data.get('seen_ids', []))
        except:
            self.seen_articles = set()
    
    def _save_cache(self):
        """Save seen articles"""
        try:
            os.makedirs(os.path.dirname(ANNOUNCEMENT_CACHE), exist_ok=True)
            with open(ANNOUNCEMENT_CACHE, 'w') as f:
                json.dump({
                    'seen_ids': list(self.seen_articles),
                    'last_check': datetime.now().isoformat()
                }, f)
        except Exception as e:
            logger.error(f"Error saving announcement cache: {e}")
    
    def get_new_listing_announcements(self) -> List[Dict]:
        """
        Get new cryptocurrency listing announcements from Binance
        Returns announcements about new Futures perpetual contracts
        """
        try:
            # Binance announcement API
            payload = {
                "catalogId": 48,  # New Cryptocurrency Listing category
                "pageNo": 1,
                "pageSize": 20
            }
            
            headers = {
                'User-Agent': 'Mozilla/5.0',
                'Content-Type': 'application/json'
            }
            
            response = requests.post(
                self.ANNOUNCEMENT_API,
                json=payload,
                headers=headers,
                timeout=10
            )
            
            if response.status_code != 200:
                return []
            
            data = response.json()
            articles = data.get('data', {}).get('articles', [])
            
            new_listings = []
            futures_keywords = ['perpetual', 'futures', 'usd-m', 'usdt']
            
            for article in articles:
                article_id = article.get('id')
                title = article.get('title', '').lower()
                
                # Check if it's a futures listing
                if any(kw in title for kw in futures_keywords):
                    if article_id not in self.seen_articles:
                        # Extract symbol from title
                        symbols = self._extract_symbols(article.get('title', ''))
                        
                        new_listings.append({
                            'id': article_id,
                            'title': article.get('title'),
                            'release_date': article.get('releaseDate'),
                            'symbols': symbols,
                            'code': article.get('code'),
                        })
                        
                        self.seen_articles.add(article_id)
            
            if new_listings:
                self._save_cache()
            
            return new_listings
            
        except Exception as e:
            logger.error(f"Error fetching announcements: {e}")
            return []
    
    def _extract_symbols(self, title: str) -> List[str]:
        """Extract cryptocurrency symbols from announcement title"""
        # Common patterns: "Binance Futures Will Launch USDⓈ-M LAYER Perpetual Contract"
        # Pattern: uppercase letters followed by USDT or USD
        
        # Remove common non-symbol words
        title_clean = title.upper()
        
        # Look for patterns like "XYZ PERPETUAL" or "XYZUSDT"
        patterns = [
            r'\b([A-Z]{2,10})(?:USDT|USD)\b',  # BTCUSDT, ETHUSDT
            r'\b([A-Z]{2,10})\s+PERPETUAL\b',   # TOKEN PERPETUAL
            r'LAUNCH.*?\b([A-Z]{2,10})\b',       # Launch TOKEN
            r'LIST.*?\b([A-Z]{2,10})\b',         # List TOKEN
        ]
        
        symbols = []
        for pattern in patterns:
            matches = re.findall(pattern, title_clean)
            symbols.extend(matches)
        
        # Filter out common words
        exclude = {'BINANCE', 'FUTURES', 'LAUNCH', 'WILL', 'THE', 'AND', 'FOR', 
                   'USD', 'USDT', 'PERPETUAL', 'CONTRACT', 'MARGIN'}
        symbols = [s for s in symbols if s not in exclude]
        
        return list(set(symbols))
    
    def check_delisting_warnings(self) -> List[Dict]:
        """Check for delisting announcements"""
        try:
            payload = {
                "catalogId": 161,  # Delisting category
                "pageNo": 1,
                "pageSize": 10
            }
            
            headers = {
                'User-Agent': 'Mozilla/5.0',
                'Content-Type': 'application/json'
            }
            
            response = requests.post(
                self.ANNOUNCEMENT_API,
                json=payload,
                headers=headers,
                timeout=10
            )
            
            if response.status_code != 200:
                return []
            
            data = response.json()
            articles = data.get('data', {}).get('articles', [])
            
            warnings = []
            for article in articles:
                article_id = article.get('id')
                if article_id not in self.seen_articles:
                    symbols = self._extract_symbols(article.get('title', ''))
                    warnings.append({
                        'id': article_id,
                        'title': article.get('title'),
                        'symbols': symbols,
                    })
                    self.seen_articles.add(article_id)
            
            return warnings
            
        except Exception as e:
            logger.error(f"Error checking delisting: {e}")
            return []


def check_for_new_listings() -> Dict:
    """
    Quick check for new Binance Futures listings
    Returns dict with new listings info
    """
    monitor = BinanceAnnouncementMonitor()
    
    listings = monitor.get_new_listing_announcements()
    delistings = monitor.check_delisting_warnings()
    
    return {
        'new_futures_listings': listings,
        'delisting_warnings': delistings,
        'checked_at': datetime.now().isoformat()
    }


if __name__ == "__main__":
    print("Checking Binance announcements...")
    
    result = check_for_new_listings()
    
    if result['new_futures_listings']:
        print("\n🚀 NEW FUTURES LISTINGS:")
        for listing in result['new_futures_listings']:
            print(f"  - {listing['title']}")
            print(f"    Symbols: {listing['symbols']}")
    else:
        print("\n✓ No new futures listings")
    
    if result['delisting_warnings']:
        print("\n⚠️ DELISTING WARNINGS:")
        for warning in result['delisting_warnings']:
            print(f"  - {warning['title']}")
    else:
        print("✓ No delisting warnings")
