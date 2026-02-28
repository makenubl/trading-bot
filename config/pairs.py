"""
Trading Pairs Configuration
Now supports dynamic pair discovery!
"""
from typing import List, Optional
from . import settings

# =============================================================================
# ACTIVE TRADING PAIRS (Static fallback)
# =============================================================================
# These pairs will be actively traded if dynamic discovery fails
TRADING_PAIRS = [
    # Major coins (keep these)
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "DOGEUSDT",

    # V4+ Universe (proven profitable, backtest-validated)
    "XRPUSDT",     # V4/V5 universe, strong performer
    "LINKUSDT",    # V4/V5 universe, removed from blacklist (+1.18% OOS)
    "AVAXUSDT",    # V4+ universe, removed from blacklist (+1.38% OOS)
    "FILUSDT",     # V4 universe
    "IMXUSDT",     # V4+ universe
    "ONDOUSDT",    # V4+ universe
    "LDOUSDT",     # V4+ universe
    "MANAUSDT",    # V4+ universe

    # Expanded universe (30+ coins) - high volume, liquid
    "UNIUSDT",     # DeFi blue chip
    "ATOMUSDT",    # Cosmos ecosystem
    "XLMUSDT",     # Stellar
    "ETCUSDT",     # Ethereum Classic
    "VETUSDT",     # VeChain supply chain
    "ICPUSDT",     # Internet Computer
    "ALGOUSDT",    # Algorand
    "QNTUSDT",     # Quant
    "HBARUSDT",    # Hedera
    "EGLDUSDT",    # MultiversX (Elrond)
    "SANDUSDT",    # Sandbox metaverse
    "AXSUSDT",     # Axie Infinity gaming
    "THETAUSDT",   # Theta streaming
    # "FTMUSDT",     # Fantom → Rebranded to Sonic (S), delisted from Binance Futures
    "XTZUSDT",     # Tezos
    # "EOSUSDT",     # EOS → Symbol closed on Binance Futures
    "ARUSDT",      # Arweave storage
    "GRTUSDT",     # The Graph indexing
    # "FLOWUSDT",    # Flow → Leverage 15x not supported, low volume
    "RUNEUSDT",    # THORChain

    # Invalid symbols (don't exist on Binance Futures)
    # "PEPEUSDT",    # Invalid symbol
    # "SHIBUSDT",    # Invalid symbol
    # "FLOKIUSDT",   # Invalid symbol
]

# Enable dynamic pair discovery
DYNAMIC_PAIRS_ENABLED = False  # DISABLED - dynamic was selecting junk coins

# Pairs to never trade (problematic or delisted)
BLACKLISTED_PAIRS = [
    "1000SHIBUSDT",  # -84.2% (31% WR)
    "STXUSDT",       # -128.0% (26% WR)
    # "LINKUSDT",    # v4+: REMOVED from blacklist — profitable in v4+ universe (+1.18% OOS)
    "ADAUSDT",       # -16.0% (32% WR)
    "INJUSDT",       # -8.0% (33% WR)
    "TIAUSDT",       # -4.0% (33% WR)
    "SENTUSDT",      # -4.0% (33% WR)
    # "BTCUSDT",     # REMOVED - needed for hybrid strategy
    # "ETHUSDT",     # REMOVED - needed for hybrid strategy
    "LUNAUSDT",
    "USTCUSDT",
    # Added from performance analysis (Feb 2026)
    # "AVAXUSDT",    # v4+: REMOVED from blacklist — profitable in v4+ universe (+1.38% OOS)
    "RENDERUSDT",    # 0% WR, -$1.32 PnL
    "APTUSDT",       # 30.6% WR, -$112.94 PnL (6-month backtest)
    # Added from 90-day backtest analysis (Feb 2026) - structurally unprofitable
    "BNBUSDT",       # 27.0% WR, -1045% PnL (worst coin across both periods)
    "LTCUSDT",       # 30.7% WR, -495% PnL (consistent loser)
    "ARBUSDT",       # 30.9% WR, -491% PnL (consistent loser)
    # Added from live trading analysis (Feb 6 2026)
    "SEIUSDT",       # 14% WR, -$1.70 PnL across 7 trades (worst live performer)
    # Added from 90-day v2.3.1 backtest analysis (Feb 7 2026) - structural bleeders
    "ENAUSDT",       # 56.1% WR but -$3.32 PnL over 66 trades (worst coin in 90d backtest)
    "SUIUSDT",       # 58.6% WR but -$2.30 PnL over 87 trades (high trade count, low edge)
    "FETUSDT",       # 61.0% WR but -$1.96 PnL over 59 trades (wins too small vs losses)
    # v2.6.0 — deep analysis losers (150-day backtest)
    "OPUSDT",        # 8.6% WR, -$3.84 over 70 trades (worst coin)
    "AAVEUSDT",      # 10.0% WR, -$2.44 over 40 trades
    "TRXUSDT",       # 8.0% WR, -$1.47 over 25 trades
    "1000BONKUSDT",  # 13.0% WR, -$1.65 over 69 trades
    # v2.7.0 — 1-year optimization (365d backtest, 17 configs tested)
    "DOTUSDT",       # 10.5% WR, -$7.54 over 365d — structural loser, removing = +$54 PnL, -5.7% DD
    "NEARUSDT",      # 11.0% WR, -$2.24 over 365d — marginal loser, removing = +$50 PnL
    # v3.1.1 — 6-month IS backtest with maker fees (test_improvements.py, 19 configs)
    "WIFUSDT",       # 13.6% WR, -$7.67 over 522 IS trades — worst coin, removing = IS PF 1.01→1.09
]

# =============================================================================
# PAIR-SPECIFIC SETTINGS
# =============================================================================
PAIR_CONFIG = {
    "BTCUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 100,
        "price_precision": 2,
        "qty_precision": 3,
    },
    "ETHUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 2,
        "qty_precision": 3,
    },
    "SOLUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 3,
        "qty_precision": 0,
    },
    "DOGEUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.0,
        "min_notional": 20,
        "price_precision": 5,
        "qty_precision": 0,
    },
    "PEPEUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.0,
        "min_notional": 20,
        "price_precision": 8,
        "qty_precision": 0,
    },
    "SHIBUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.0,
        "min_notional": 20,
        "price_precision": 8,
        "qty_precision": 0,
    },
    "WIFUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.0,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "FLOKIUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.0,
        "min_notional": 20,
        "price_precision": 8,
        "qty_precision": 0,
    },
    # V4+ Universe additions
    "XRPUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "LINKUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 3,
        "qty_precision": 2,
    },
    "AVAXUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 2,
        "qty_precision": 2,
    },
    "FILUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 3,
        "qty_precision": 2,
    },
    "IMXUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "ONDOUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "LDOUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "MANAUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    # Expanded universe coins
    "UNIUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 3,
        "qty_precision": 2,
    },
    "ATOMUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 3,
        "qty_precision": 2,
    },
    "XLMUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 5,
        "qty_precision": 0,
    },
    "ETCUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 3,
        "qty_precision": 2,
    },
    "VETUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 6,
        "qty_precision": 0,
    },
    "ICPUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 3,
        "qty_precision": 2,
    },
    "ALGOUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "QNTUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 2,
        "qty_precision": 2,
    },
    "HBARUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 5,
        "qty_precision": 0,
    },
    "EGLDUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 2,
        "qty_precision": 2,
    },
    "SANDUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "AXSUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 3,
        "qty_precision": 2,
    },
    "THETAUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "FTMUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "XTZUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "EOSUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "ARUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 3,
        "qty_precision": 2,
    },
    "GRTUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 5,
        "qty_precision": 0,
    },
    "FLOWUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "RUNEUSDT": {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
        "price_precision": 4,
        "qty_precision": 1,
    },
}


def get_pair_config(symbol: str) -> dict:
    """Get configuration for a specific pair"""
    default_config = {
        "enabled": True,
        "leverage": 15,
        "risk_per_trade": 1.5,
        "min_notional": 20,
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


def get_active_pairs() -> list:
    """
    Get list of trading pairs - uses dynamic discovery if enabled.
    Scans top movers (gainers/losers with volume) instead of fixed list.
    """
    global _exchange_ref

    strategy_name = getattr(settings, "ACTIVE_STRATEGY", "").strip().lower()
    if strategy_name in {"momentum_short_v5", "momentum_v5", "v5"}:
        return list(getattr(settings, "V5_UNIVERSE", ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]))
    if strategy_name in {"v4_plus", "v4+", "v4", "momentum_short_v4"}:
        return list(getattr(settings, "V4_PLUS_UNIVERSE", ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]))

    # GPT strategy: merge CORE_UNIVERSE + dynamic scanner movers
    if strategy_name in {"gpt", "ai_gpt", "gpt_strategy", "ai"}:
        try:
            from strategies.gpt_strategy import GPTStrategy
            core = list(GPTStrategy.CORE_UNIVERSE)
        except Exception:
            core = []
        # Add dynamic scanner movers on top
        if DYNAMIC_PAIRS_ENABLED and _exchange_ref is not None:
            try:
                from strategies.dynamic_scanner import get_recommended_pairs
                dynamic = get_recommended_pairs(_exchange_ref)
                if dynamic:
                    for p in dynamic:
                        if p not in core:
                            core.append(p)
            except Exception:
                pass
        # Filter blacklist
        return [p for p in core if p not in BLACKLISTED_PAIRS]

    # HYBRID_OF / ORDERFLOW strategies: Use static TRADING_PAIRS only (no dynamic)
    # These strategies need consistent WebSocket connections, dynamic pairs would break them
    if strategy_name in {"hybrid_of", "orderflow_gpt", "orderflow", "order_flow", "of", "microstructure"}:
        active = []
        for pair in TRADING_PAIRS:
            config = get_pair_config(pair)
            if config.get("enabled", True) and pair not in BLACKLISTED_PAIRS:
                active.append(pair)
        return active

    # Try dynamic pairs first (top movers) - only for non-OrderFlow strategies
    if DYNAMIC_PAIRS_ENABLED and _exchange_ref is not None:
        try:
            from strategies.dynamic_scanner import get_recommended_pairs
            dynamic = get_recommended_pairs(_exchange_ref)
            if dynamic and len(dynamic) > 0:
                # Filter out blacklisted pairs
                return [p for p in dynamic if p not in BLACKLISTED_PAIRS]
        except Exception as e:
            pass

    # Fallback to static pairs
    active = []
    for pair in TRADING_PAIRS:
        config = get_pair_config(pair)
        if config.get("enabled", True) and pair not in BLACKLISTED_PAIRS:
            active.append(pair)
    return active
