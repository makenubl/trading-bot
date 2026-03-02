"""
Coin Pattern Learner
--------------------
Learns profitable symbol/time/side/leverage patterns from closed trades.
Data is persisted to disk and queried by the master engine before execution.
"""
import json
import os
import threading
from datetime import datetime, timezone
from typing import Dict, Optional

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)

_LEARN_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "ai_coin_patterns.json")


class CoinPatternLearner:
    def __init__(self):
        self._lock = threading.RLock()
        self._state = {
            "updated_at": None,
            "coins": {},
        }
        self._min_symbol_samples = int(getattr(settings, "AI_MIN_SYMBOL_SAMPLES", 8))
        self._min_hour_samples = int(getattr(settings, "AI_MIN_HOUR_SAMPLES", 4))
        self._min_leverage_samples = int(getattr(settings, "AI_MIN_LEVERAGE_SAMPLES", 4))
        self._load()

    def _load(self):
        try:
            if os.path.exists(_LEARN_FILE):
                with open(_LEARN_FILE, "r") as f:
                    payload = json.load(f)
                if isinstance(payload, dict):
                    self._state = payload
        except Exception as e:
            logger.debug(f"CoinPatternLearner load failed: {e}")

    def _save(self):
        try:
            os.makedirs(os.path.dirname(_LEARN_FILE), exist_ok=True)
            self._state["updated_at"] = datetime.now(timezone.utc).isoformat()
            with open(_LEARN_FILE, "w") as f:
                json.dump(self._state, f)
        except Exception as e:
            logger.debug(f"CoinPatternLearner save failed: {e}")

    @staticmethod
    def _bucket(store: Dict[str, dict], key: str) -> dict:
        if key not in store:
            store[key] = {"trades": 0, "wins": 0, "pnl": 0.0}
        return store[key]

    def record_trade(
        self,
        symbol: str,
        side: str,
        won: bool,
        pnl: float,
        leverage: Optional[int] = None,
        hour_utc: Optional[int] = None,
    ):
        symbol = (symbol or "").upper()
        side = (side or "").upper()
        if side not in {"LONG", "SHORT"} or not symbol:
            return

        if hour_utc is None:
            hour_utc = datetime.utcnow().hour

        with self._lock:
            coins = self._state.setdefault("coins", {})
            coin = coins.setdefault(symbol, {
                "trades": 0,
                "wins": 0,
                "pnl": 0.0,
                "side": {},
                "hour": {},
                "leverage": {},
            })

            coin["trades"] += 1
            coin["wins"] += 1 if won else 0
            coin["pnl"] += float(pnl)

            side_bucket = self._bucket(coin["side"], side)
            side_bucket["trades"] += 1
            side_bucket["wins"] += 1 if won else 0
            side_bucket["pnl"] += float(pnl)

            h_key = str(int(hour_utc) % 24)
            hour_bucket = self._bucket(coin["hour"], h_key)
            hour_bucket["trades"] += 1
            hour_bucket["wins"] += 1 if won else 0
            hour_bucket["pnl"] += float(pnl)

            if leverage:
                l_key = str(int(leverage))
                lev_bucket = self._bucket(coin["leverage"], l_key)
                lev_bucket["trades"] += 1
                lev_bucket["wins"] += 1 if won else 0
                lev_bucket["pnl"] += float(pnl)

            self._save()

    def get_bias(self, symbol: str, signal_side: str, hour_utc: Optional[int] = None) -> dict:
        symbol = (symbol or "").upper()
        signal_side = (signal_side or "").upper()
        if hour_utc is None:
            hour_utc = datetime.utcnow().hour

        result = {
            "side_multiplier": 1.0,
            "agreement_boost": 0.0,
            "hour_multiplier": 1.0,
            "preferred_side": None,
            "optimized_leverage": None,
            "notes": [],
        }

        with self._lock:
            coin = self._state.get("coins", {}).get(symbol)
            if not coin:
                return result

            total = int(coin.get("trades", 0))
            if total < self._min_symbol_samples:
                return result

            side_stats = coin.get("side", {})
            long_stats = side_stats.get("LONG", {"trades": 0, "wins": 0, "pnl": 0.0})
            short_stats = side_stats.get("SHORT", {"trades": 0, "wins": 0, "pnl": 0.0})

            def wr(stats: dict) -> float:
                t = float(stats.get("trades", 0))
                return (float(stats.get("wins", 0)) / t) if t > 0 else 0.0

            long_wr = wr(long_stats)
            short_wr = wr(short_stats)

            if long_stats.get("trades", 0) >= self._min_symbol_samples and long_wr - short_wr >= 0.12:
                result["preferred_side"] = "LONG"
            elif short_stats.get("trades", 0) >= self._min_symbol_samples and short_wr - long_wr >= 0.12:
                result["preferred_side"] = "SHORT"

            if result["preferred_side"]:
                if result["preferred_side"] == signal_side:
                    result["agreement_boost"] = 0.04
                    result["side_multiplier"] = 1.10
                    result["notes"].append(f"Pattern side favorable: {result['preferred_side']}")
                else:
                    result["agreement_boost"] = -0.06
                    result["side_multiplier"] = 0.75
                    result["notes"].append(f"Pattern side unfavorable: prefer {result['preferred_side']}")

            hour_key = str(int(hour_utc) % 24)
            hour_stats = coin.get("hour", {}).get(hour_key)
            if hour_stats and hour_stats.get("trades", 0) >= self._min_hour_samples:
                hour_wr = wr(hour_stats)
                if hour_wr >= 0.60:
                    result["hour_multiplier"] = 1.12
                    result["notes"].append(f"Hour {hour_key} UTC favorable")
                elif hour_wr <= 0.35:
                    result["hour_multiplier"] = 0.75
                    result["notes"].append(f"Hour {hour_key} UTC weak")

            lev_choice = self._choose_leverage(coin)
            if lev_choice is not None:
                result["optimized_leverage"] = lev_choice
                result["notes"].append(f"Leverage bias: {lev_choice}x")

        return result

    def _choose_leverage(self, coin: dict) -> Optional[int]:
        leverage_stats = coin.get("leverage", {})
        if not leverage_stats:
            return None

        best = None
        best_score = -10**9
        min_lev = int(getattr(settings, "AI_MIN_OPT_LEVERAGE", 2))
        max_lev = int(getattr(settings, "AI_MAX_OPT_LEVERAGE", 10))

        for lev_str, stats in leverage_stats.items():
            trades = int(stats.get("trades", 0))
            if trades < self._min_leverage_samples:
                continue
            lev = int(lev_str)
            if lev < min_lev or lev > max_lev:
                continue
            wr = (stats.get("wins", 0) / trades) if trades > 0 else 0.0
            avg_pnl = (stats.get("pnl", 0.0) / trades) if trades > 0 else 0.0
            score = (wr * 100.0) + (avg_pnl * 20.0)
            if score > best_score:
                best_score = score
                best = lev

        return best

    def get_top_profitable(self, limit: int = 50) -> list:
        with self._lock:
            rows = []
            for symbol, coin in self._state.get("coins", {}).items():
                trades = int(coin.get("trades", 0))
                if trades < self._min_symbol_samples:
                    continue
                wins = int(coin.get("wins", 0))
                pnl = float(coin.get("pnl", 0.0))
                wr = (wins / trades) * 100.0 if trades else 0.0
                rows.append({
                    "symbol": symbol,
                    "trades": trades,
                    "win_rate": round(wr, 1),
                    "net_pnl": round(pnl, 4),
                    "optimized_leverage": self._choose_leverage(coin),
                })

            rows.sort(key=lambda x: (x["net_pnl"], x["win_rate"]), reverse=True)
            return rows[:limit]
