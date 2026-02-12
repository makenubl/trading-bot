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
    # === TIER 1: HOT TRENDING (Coinbase/CryptoRank top movers + massive volume) ===
    "BERAUSDT",       # Berachain: +47% 24h, $1.5B vol — CryptoRank #1 trending
    "ASTERUSDT",      # Aster: +12.5%, $308M vol — CryptoRank top gainer, DeFi
    "MEUSDT",         # Magic Eden: +44%, $99M vol — Coinbase top mover, NFT
    "TNSRUSDT",       # Tensor: +28%, $90M vol — Coinbase/CryptoRank gainer
    "DYMUSDT",        # Dymension: +25%, $67M vol — CryptoRank gainer, Chain
    "PIPPINUSDT",     # Pippin: +7%, $641M vol — massive vol newcomer
    "MOVEUSDT",       # Movement: +19%, $35M vol — CryptoRank gainer, Chain
    "GRASSUSDT",      # Grass: +20%, $20M vol — CryptoRank gainer
    # === TIER 2: STRONG MOMENTUM + HIGH LIQUIDITY ===
    "HYPEUSDT",       # Hyperliquid: +6%, $379M vol — PROVEN winner in live trading
    "ZECUSDT",        # Zcash: +3%, $480M vol — high vol, active
    "SOLUSDT",        # Solana: +0.6%, $2.5B vol — highest altcoin volume
    "DOGEUSDT",       # Dogecoin: +3%, $464M vol — massive volume
    "TRUMPUSDT",      # Trump: +6%, $68M vol — political meme momentum
    "WLDUSDT",        # World: +7%, $62M vol — Worldcoin narrative
    "SUSDT",          # Sonic: +16%, $30M vol — CryptoRank gainer
    "FILUSDT",        # Filecoin: +5%, $90M vol — solid volume
    "TAOUSDT",        # Bittensor: +7%, $78M vol — AI narrative
    "LINEAUSDT",      # Linea: +12%, $91M vol — CryptoRank trending
    # === TIER 3: SOLID MID-CAPS ===
    "PENGUUSDT",      # Pudgy Penguins: +8%, $46M vol
    "HBARUSDT",       # Hedera: +7%, $44M vol — HBAR strong 7d
    "ATOMUSDT",       # Cosmos: +6%, $34M vol
    "TONUSDT",        # Toncoin: +4%, $30M vol
    "ONDOUSDT",       # Ondo Finance: +6%, $29M vol — RWA narrative
    "JUPUSDT",        # Jupiter: +3%, $23M vol — Solana DeFi
    "ICPUSDT",        # Internet Computer: +5%, $28M vol
    "PUMPUSDT",       # pump.fun: +4%, $69M vol
    "SAGAUSDT",       # Saga: +17%, $17M vol — CryptoRank gainer
    "IPUSDT",         # Story Protocol: -0.5%, $21M vol — new narrative
    # === TIER 4: CLASSIC ALTS WITH VOLUME ===
    "BCHUSDT",        # Bitcoin Cash: $144M vol
    "DASHUSDT",       # Dash: +2%, $49M vol
]

# Enable dynamic pair discovery
DYNAMIC_PAIRS_ENABLED = True

# Pairs to never trade (problematic or delisted)
BLACKLISTED_PAIRS = [
    # \"1000SHIBUSDT\",  # v3.3.0: removed from blacklist, re-added to trading pairs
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
    # Added from performance analysis (Feb 2026)
    "AVAXUSDT",      # 25% WR, -$1.43 PnL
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
    # \"1000BONKUSDT\",  # v3.3.0: removed from blacklist to allow more pairs
    # v2.7.0 — 1-year optimization (365d backtest, 17 configs tested)
    "DOTUSDT",       # 10.5% WR, -$7.54 over 365d — structural loser, removing = +$54 PnL, -5.7% DD
    "NEARUSDT",      # 11.0% WR, -$2.24 over 365d — marginal loser, removing = +$50 PnL
    # v3.1.1 — 6-month IS backtest with maker fees (test_improvements.py, 19 configs)
    "WIFUSDT",       # 13.6% WR, -$7.67 over 522 IS trades — worst coin, removing = IS PF 1.01→1.09
    # v4.0.0 — Live trade analysis (Feb 11 2026): 0% win rate coins
    "1000BONKUSDT",  # 0/6 wins (0% WR), -$0.31 PnL — noisy meme coin
    "1000PEPEUSDT",  # 0/3 wins (0% WR), -$0.03 PnL — noisy meme coin
    "XRPUSDT",       # 0/4 wins (0% WR), -$0.19 PnL — consistently stops out
    # v5.0.1 — Coinbase/CryptoRank research cleanup (Feb 12 2026)
    "1000SHIBUSDT",  # No edge, meme bleed
    "1000FLOKIUSDT", # No edge, meme bleed
    "FHEUSDT",       # -60% crash, extreme volatility risk
]

# =============================================================================
# PAIR-SPECIFIC SETTINGS
# =============================================================================
PAIR_CONFIG = {
    "BTCUSDT": {
        "enabled": True,
        "leverage": 10,
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 2,
        "qty_precision": 3,
    },
    "ETHUSDT": {
        "enabled": True,
        "leverage": 10,
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 2,
        "qty_precision": 3,
    },
    "SOLUSDT": {
        "enabled": True,
        "leverage": 10,
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 3,
        "qty_precision": 0,
    },
    "DOGEUSDT": {
        "enabled": True,
        "leverage": 10,
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 5,
        "qty_precision": 0,
    },
    "1000PEPEUSDT": {
        "enabled": True,
        "leverage": 10,
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 7,
        "qty_precision": 0,
    },
    "1000SHIBUSDT": {
        "enabled": True,
        "leverage": 10,
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 6,
        "qty_precision": 0,
    },
    "WIFUSDT": {
        "enabled": True,
        "leverage": 10,
        "risk_per_trade": 3.0,
        "min_notional": 5,
        "price_precision": 4,
        "qty_precision": 1,
    },
    "1000FLOKIUSDT": {
        "enabled": True,
        "leverage": 10,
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
        "leverage": 10,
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


def get_active_pairs() -> list:
    """
    Get list of trading pairs - uses dynamic discovery if enabled.
    Scans top movers (gainers/losers with volume) instead of fixed list.
    """
    global _exchange_ref

    strategy_name = getattr(settings, "ACTIVE_STRATEGY", "").strip().lower()
    if strategy_name in {"momentum_short_v5", "momentum_v5", "v5"}:
        return list(getattr(settings, "V5_UNIVERSE", ["XRPUSDT", "LINKUSDT", "AVAXUSDT", "FILUSDT"]))
    
    # Try dynamic pairs first (top movers)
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
