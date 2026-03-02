"""
Trading Pairs Configuration — v6.1 Optimized
Backtested 3-month: +58.5% ROI, 59.2% WR, PF 1.48 (Nov 2025 – Feb 2026)
"""
from typing import List, Optional
from . import settings

# =============================================================================
# ACTIVE TRADING PAIRS — v6.1 Optimized (7 coins)
# =============================================================================
# These 7 coins were selected through iterative backtest optimization.
# Each coin is net-profitable or diversification-positive over 3 months.
TRADING_PAIRS = [
    "XRPUSDT",        # Top performer: +$61.93, 72% WR (25 trades)
    "ENAUSDT",         # Strong: +$21.07, 69% WR (18 trades)
    "1000SHIBUSDT",    # Solid: +$17.46, 57% WR (20 trades)
    "1000PEPEUSDT",    # Positive: +$12.14, 50% WR (21 trades)
    "DOGEUSDT",        # Positive: +$11.16, 57% WR (16 trades)
    "1000FLOKIUSDT",   # Marginal: +$2.42, 52% WR (23 trades)
    "FETUSDT",         # Diversification: -$9.26, 50% WR (19 trades)
]

# Dynamic pair discovery control (settings-driven)
DYNAMIC_PAIRS_ENABLED = getattr(settings, "DYNAMIC_PAIRS_ENABLED", True)

# Pairs to never trade (problematic or delisted) — applies to LONG strategies
BLACKLISTED_PAIRS = [
    "STXUSDT",       # -128.0% (26% WR)
    "LINKUSDT",      # -48.3% (31% WR)
    "ADAUSDT",       # -16.0% (32% WR)
    "INJUSDT",       # -8.0% (33% WR)
    "TIAUSDT",       # -4.0% (33% WR)
    "SENTUSDT",      # -4.0% (33% WR)
    "BTCUSDT",
    "ETHUSDT",
    "LUNAUSDT",
    "USTCUSDT",
    "AVAXUSDT",      # 25% WR, -$1.43 PnL
    "RENDERUSDT",    # 0% WR, -$1.32 PnL
    "APTUSDT",       # 30.6% WR, -$112.94 PnL
    "BNBUSDT",       # 27.0% WR, -1045% PnL
    "LTCUSDT",       # 30.7% WR, -495% PnL
    "ARBUSDT",       # 30.9% WR, -491% PnL
    "SEIUSDT",       # 14% WR, -$1.70 PnL
    "OPUSDT",        # 8.6% WR, -$3.84 PnL
    "AAVEUSDT",      # 10.0% WR, -$2.44 PnL
    "TRXUSDT",       # 8.0% WR, -$1.47 PnL
    "DOTUSDT",       # 10.5% WR, -$7.54 PnL
    "NEARUSDT",      # 11.0% WR, -$2.24 PnL
    "WIFUSDT",       # 13.6% WR, -$7.67 PnL
    "1000BONKUSDT",  # 0/6 wins (0% WR)
    "SOLUSDT",       # Removed from v6.1 — not in optimized set
    "SUIUSDT",       # v6.1: net-negative (-$16.33), removed from optimized set
    "FHEUSDT",       # -60% crash, extreme volatility risk
]

# Minimal blacklist for SHORTS mode — only truly broken / delisted coins
# During BTC downtrends, most coins are valid short candidates.
# The signal engine's 7-layer quality filter handles risk.
SHORTS_BLACKLIST = [
    "LUNAUSDT",      # Delisted / broken
    "USTCUSDT",      # Delisted / broken
    "FHEUSDT",       # -60% crash, circuit-breaker risk
]

# =============================================================================
# PAIR-SPECIFIC SETTINGS
# =============================================================================
PAIR_CONFIG = {
    "BTCUSDT": {
        "enabled": True,
        "leverage": getattr(settings, 'LEVERAGE', 5),
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 2,
        "qty_precision": 3,
    },
    "ETHUSDT": {
        "enabled": True,
        "leverage": getattr(settings, 'LEVERAGE', 5),
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 2,
        "qty_precision": 3,
    },
    "SOLUSDT": {
        "enabled": True,
        "leverage": getattr(settings, 'LEVERAGE', 5),
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 3,
        "qty_precision": 0,
    },
    "DOGEUSDT": {
        "enabled": True,
        "leverage": getattr(settings, 'LEVERAGE', 5),
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 5,
        "qty_precision": 0,
    },
    "1000PEPEUSDT": {
        "enabled": True,
        "leverage": getattr(settings, 'LEVERAGE', 5),
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 7,
        "qty_precision": 0,
    },
    "1000SHIBUSDT": {
        "enabled": True,
        "leverage": getattr(settings, 'LEVERAGE', 5),
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 6,
        "qty_precision": 0,
    },
    "WIFUSDT": {
        "enabled": True,
        "leverage": getattr(settings, 'LEVERAGE', 5),
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "1000FLOKIUSDT": {
        "enabled": True,
        "leverage": getattr(settings, 'LEVERAGE', 5),
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 5,
        "qty_precision": 0,
    },
}


def get_pair_config(symbol: str) -> dict:
    """Get configuration for a specific pair"""
    default_config = {
        "enabled": True,
        "leverage": getattr(settings, 'LEVERAGE', 5),
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 2,
        "qty_precision": 3,
    }
    return PAIR_CONFIG.get(symbol, default_config)


# Store exchange reference for dynamic scanning
_exchange_ref = None


def set_exchange(exchange):
    """Set exchange reference for dynamic pair discovery"""
    global _exchange_ref
    _exchange_ref = exchange


def get_active_pairs(shorts_mode: bool = False) -> list:
    """
    Get list of trading pairs - uses dynamic discovery if enabled.
    Scans top movers (gainers/losers with volume) instead of fixed list.

    shorts_mode=True: bypass the long-based blacklist, use minimal SHORTS_BLACKLIST.
    This lets ALL CoinGecko/Binance/CryptoRank movers reach the signal engine
    during BTC downtrends / risk-off shorts-only periods.
    """
    global _exchange_ref

    strategy_name = getattr(settings, "ACTIVE_STRATEGY", "").strip().lower()
    if strategy_name in {"momentum_short_v5", "momentum_v5", "v5"}:
        return list(getattr(settings, "V5_UNIVERSE", ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]))
    
    target_pairs = max(1, min(100, int(getattr(settings, "ACTIVE_PAIRS_TARGET", 50))))
    if shorts_mode:
        target_pairs = 100  # Wider scan for shorts — let signal engine filter

    blacklist = SHORTS_BLACKLIST if shorts_mode else BLACKLISTED_PAIRS

    # Try dynamic pairs first (top movers)
    if DYNAMIC_PAIRS_ENABLED and _exchange_ref is not None:
        try:
            from strategies.dynamic_scanner import get_recommended_pairs
            dynamic = get_recommended_pairs(_exchange_ref, shorts_mode=shorts_mode)
            if dynamic and len(dynamic) > 0:
                # Filter out blacklisted pairs
                filtered = [p for p in dynamic if p not in blacklist]
                if len(filtered) >= target_pairs:
                    return filtered[:target_pairs]
                # Top up from static optimized list when dynamic list is short
                static_topup = [p for p in TRADING_PAIRS if p not in filtered and p not in blacklist]
                return (filtered + static_topup)[:target_pairs]
        except Exception as e:
            pass
    
    # Fallback to static pairs
    active = []
    for pair in TRADING_PAIRS:
        config = get_pair_config(pair)
        if config.get("enabled", True) and pair not in blacklist:
            active.append(pair)
    return active[:target_pairs]
