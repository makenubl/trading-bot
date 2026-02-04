"""
Trading Pairs Configuration
Now supports dynamic pair discovery!
"""
from typing import List, Optional

# =============================================================================
# ACTIVE TRADING PAIRS (Static fallback)
# =============================================================================
# These pairs will be actively traded if dynamic discovery fails
TRADING_PAIRS = [
    "BTCUSDT",
    "ETHUSDT", 
    "SOLUSDT",
]

# Enable dynamic pair discovery
DYNAMIC_PAIRS_ENABLED = True

# =============================================================================
# DYNAMIC PAIR DISCOVERY
# =============================================================================
def get_dynamic_pairs(exchange=None) -> List[str]:
    """
    Dynamically get best trading pairs based on current market conditions.
    Falls back to static TRADING_PAIRS if exchange not available.
    """
    if not DYNAMIC_PAIRS_ENABLED or exchange is None:
        return TRADING_PAIRS
    
    try:
        from strategies.dynamic_scanner import get_recommended_pairs
        dynamic = get_recommended_pairs(exchange)
        if dynamic:
            return dynamic
    except Exception:
        pass
    
    return TRADING_PAIRS

# =============================================================================
# PAIR-SPECIFIC SETTINGS
# =============================================================================
# Override default settings for specific pairs
PAIR_CONFIG = {
    "BTCUSDT": {
        "enabled": True,
        "leverage": 3,
        "risk_per_trade": 1.5,
        "min_notional": 10,  # Minimum order value in USDT
        "price_precision": 1,  # Decimal places for price
        "qty_precision": 3,    # Decimal places for quantity
    },
    "ETHUSDT": {
        "enabled": True,
        "leverage": 3,
        "risk_per_trade": 1.5,
        "min_notional": 10,
        "price_precision": 2,
        "qty_precision": 3,
    },
    "SOLUSDT": {
        "enabled": True,
        "leverage": 3,
        "risk_per_trade": 1.5,
        "min_notional": 5,
        "price_precision": 3,
        "qty_precision": 0,
    },
}

# =============================================================================
# PAIR FILTERS
# =============================================================================
# Minimum 24h volume in USDT to consider a pair
MIN_24H_VOLUME = 50_000_000  # $50M minimum

# Pairs to never trade (blacklist)
BLACKLISTED_PAIRS = [
    # Add any pairs you want to exclude
]

# =============================================================================
# CORRELATION SETTINGS
# =============================================================================
# Don't open positions on highly correlated pairs simultaneously
CORRELATION_GROUPS = {
    "btc_correlated": ["BTCUSDT"],
    "eth_ecosystem": ["ETHUSDT"],
    "alt_l1": ["SOLUSDT"],
}

# Maximum positions per correlation group
MAX_PER_CORRELATION_GROUP = 1


def get_pair_config(symbol: str) -> dict:
    """Get configuration for a specific pair"""
    default_config = {
        "enabled": True,
        "leverage": 3,
        "risk_per_trade": 1.5,
        "min_notional": 10,
        "price_precision": 2,
        "qty_precision": 3,
    }
    return PAIR_CONFIG.get(symbol, default_config)


def get_active_pairs() -> list:
    """Get list of enabled trading pairs"""
    active = []
    for pair in TRADING_PAIRS:
        config = get_pair_config(pair)
        if config.get("enabled", True) and pair not in BLACKLISTED_PAIRS:
            active.append(pair)
    return active
