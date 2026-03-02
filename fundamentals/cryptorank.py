"""
CryptoRank Market Intelligence (optional)
----------------------------------------
Uses CryptoRank public API when available.
If API key is missing or endpoint is unavailable, methods return empty results safely.
"""
import os
import time
from typing import Dict, List, Optional

import requests

from utils.logger import get_logger

logger = get_logger(__name__)

_BASE_URL = "https://api.cryptorank.io/v1"
_REQUEST_TIMEOUT = 15
_CACHE_TTL_SECONDS = 180


class CryptoRankResearch:
    def __init__(self):
        self.api_key = os.getenv("CRYPTORANK_API_KEY", "").strip()
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/json",
            "User-Agent": "TradingBot/8.0",
        })
        self._cache: Dict[str, dict] = {}

    def _cache_get(self, key: str):
        obj = self._cache.get(key)
        if not obj:
            return None
        if (time.time() - obj.get("ts", 0)) > _CACHE_TTL_SECONDS:
            return None
        return obj.get("data")

    def _cache_set(self, key: str, data):
        self._cache[key] = {"ts": time.time(), "data": data}

    def _get(self, endpoint: str, params: Optional[dict] = None, cache_key: Optional[str] = None):
        if cache_key:
            cached = self._cache_get(cache_key)
            if cached is not None:
                return cached

        req_params = dict(params or {})
        if self.api_key:
            req_params["api_key"] = self.api_key

        url = f"{_BASE_URL}/{endpoint.lstrip('/')}"
        try:
            resp = self.session.get(url, params=req_params, timeout=_REQUEST_TIMEOUT)
            if resp.status_code >= 400:
                logger.debug(f"CryptoRank API unavailable ({resp.status_code}) for {endpoint}")
                return None
            payload = resp.json()
            data = payload.get("data", payload)
            if cache_key:
                self._cache_set(cache_key, data)
            return data
        except Exception as e:
            logger.debug(f"CryptoRank request failed ({endpoint}): {e}")
            return None

    @staticmethod
    def _normalize_entry(row: dict) -> Optional[dict]:
        try:
            symbol = str(row.get("symbol") or "").upper().strip()
            if not symbol:
                return None

            price = row.get("price")
            if isinstance(price, dict):
                price = price.get("USD")
            price = float(price or 0)

            change_24h = (
                row.get("percentChange24h")
                or row.get("change24h")
                or row.get("priceChange24h")
                or row.get("priceChangePercentage24h")
                or 0
            )
            change_24h = float(change_24h or 0)

            volume = (
                row.get("volume24h")
                or row.get("totalVolume24h")
                or row.get("volume")
                or 0
            )
            if isinstance(volume, dict):
                volume = volume.get("USD") or volume.get("usd") or 0
            volume = float(volume or 0)

            rank = row.get("rank") or row.get("marketCapRank") or 9999
            rank = int(rank)

            return {
                "symbol": symbol,
                "price": price,
                "change_24h": change_24h,
                "volume_24h": volume,
                "rank": rank,
                "source": "cryptorank",
            }
        except Exception:
            return None

    def get_top_movers(self, limit: int = 50) -> Dict[str, List[dict]]:
        """
        Returns top gainers and losers from CryptoRank universe.
        Safely returns empty lists when API is not available.
        """
        raw = self._get(
            "currencies",
            params={"limit": 300},
            cache_key="cryptorank_currencies",
        )
        if not isinstance(raw, list):
            return {"gainers": [], "losers": []}

        normalized: List[dict] = []
        for item in raw:
            row = self._normalize_entry(item)
            if not row:
                continue
            if row["volume_24h"] < 1_000_000:
                continue
            normalized.append(row)

        if not normalized:
            return {"gainers": [], "losers": []}

        sorted_rows = sorted(normalized, key=lambda x: x["change_24h"], reverse=True)
        gainers = sorted_rows[:limit]
        losers = sorted_rows[-limit:]
        losers.reverse()

        return {"gainers": gainers, "losers": losers}


_instance = None


def get_cryptorank() -> CryptoRankResearch:
    global _instance
    if _instance is None:
        _instance = CryptoRankResearch()
    return _instance
