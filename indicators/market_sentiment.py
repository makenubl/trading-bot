"""
Market Sentiment Module — External Data Feeds for Signal Quality
Fetches real-time sentiment data to filter bad trades and boost good ones.

Data Sources:
  1. Crypto Fear & Greed Index (alternative.me) — crowd psychology
  2. BTC Dominance (CoinGecko) — altcoin rotation signal
  3. Binance Liquidation Proxy — leveraged crowd positioning
  4. Top Gainers/Losers (Binance) — momentum context
"""
import time
import math
from typing import Dict, Optional
from utils.logger import get_logger

logger = get_logger(__name__)

# Cache to avoid hammering APIs on every 15s scan
_cache: Dict[str, dict] = {}
_CACHE_TTL = 300  # 5 minutes


def _is_cached(key: str) -> bool:
    entry = _cache.get(key)
    if entry and (time.time() - entry['ts']) < _CACHE_TTL:
        return True
    return False


def _get_cached(key: str):
    return _cache.get(key, {}).get('data')


def _set_cache(key: str, data):
    _cache[key] = {'data': data, 'ts': time.time()}


# =========================================================================
# 1. FEAR & GREED INDEX
# =========================================================================
def get_fear_greed_index() -> Dict:
    """
    Fetch Crypto Fear & Greed Index (0=Extreme Fear, 100=Extreme Greed).
    
    Trading logic:
      - Extreme Fear (0-25): Contrarian BUY — crowd is panicking
      - Fear (25-40): Mild BUY bias
      - Neutral (40-60): No edge
      - Greed (60-75): Mild SELL bias
      - Extreme Greed (75-100): Contrarian SELL — crowd euphoric
    
    Returns:
        {'value': int, 'label': str, 'signal': int, 'strength': float}
    """
    if _is_cached('fear_greed'):
        return _get_cached('fear_greed')

    try:
        import requests
        resp = requests.get(
            'https://api.alternative.me/fng/?limit=1&format=json',
            timeout=8
        )
        data = resp.json()
        value = int(data['data'][0]['value'])
        label = data['data'][0]['value_classification']
    except Exception as e:
        logger.debug(f"Fear & Greed fetch failed: {e}")
        result = {'value': 50, 'label': 'Neutral', 'signal': 0, 'strength': 0.0}
        _set_cache('fear_greed', result)
        return result

    # Convert to trading signal
    if value <= 20:
        signal, strength = 1, 0.9   # Strong long bias (extreme fear)
    elif value <= 30:
        signal, strength = 1, 0.5   # Moderate long bias
    elif value <= 40:
        signal, strength = 1, 0.2   # Mild long bias
    elif value <= 60:
        signal, strength = 0, 0.0   # Neutral
    elif value <= 75:
        signal, strength = -1, 0.3  # Mild short bias
    elif value <= 85:
        signal, strength = -1, 0.6  # Moderate short bias
    else:
        signal, strength = -1, 0.9  # Strong short bias (extreme greed)

    result = {
        'value': value,
        'label': label,
        'signal': signal,      # 1=long bias, -1=short bias, 0=neutral
        'strength': strength,   # 0.0 to 1.0
    }
    _set_cache('fear_greed', result)
    logger.info(f"Fear & Greed: {value} ({label}) → signal={signal}, strength={strength:.1f}")
    return result


# =========================================================================
# 2. BTC DOMINANCE
# =========================================================================
def get_btc_dominance() -> Dict:
    """
    Fetch BTC Dominance percentage.
    
    Trading logic:
      - Rising BTC dominance → money flowing into BTC, alts weak (short alts)
      - Falling BTC dominance → alt season starting (long alts)
      - >60% dominance → alt caution
      - <55% dominance → alt season
    
    Returns:
        {'dominance': float, 'signal': int, 'strength': float}
    """
    if _is_cached('btc_dom'):
        return _get_cached('btc_dom')

    try:
        import requests
        resp = requests.get(
            'https://api.coingecko.com/api/v3/global',
            timeout=8
        )
        data = resp.json()
        dominance = data['data']['market_cap_percentage']['btc']
    except Exception as e:
        logger.debug(f"BTC dominance fetch failed: {e}")
        result = {'dominance': 50.0, 'signal': 0, 'strength': 0.0}
        _set_cache('btc_dom', result)
        return result

    # Signal for altcoin trading
    if dominance > 62:
        signal, strength = -1, 0.6  # Alts weak, short bias
    elif dominance > 58:
        signal, strength = -1, 0.2  # Mild alt caution
    elif dominance < 50:
        signal, strength = 1, 0.5   # Alt season, long alts
    elif dominance < 54:
        signal, strength = 1, 0.2   # Mild alt optimism
    else:
        signal, strength = 0, 0.0   # Neutral

    result = {
        'dominance': round(dominance, 2),
        'signal': signal,
        'strength': strength,
    }
    _set_cache('btc_dom', result)
    logger.info(f"BTC Dominance: {dominance:.1f}% → signal={signal}")
    return result


# =========================================================================
# 3. LIQUIDATION MOMENTUM (via Binance Open Interest + Funding)
# =========================================================================
def get_liquidation_sentiment(exchange, symbol: str) -> Dict:
    """
    Estimate crowd positioning using open interest changes + funding rate.
    When OI spikes + extreme funding → liquidation cascade likely.
    
    Returns:
        {'oi': float, 'funding': float, 'signal': int, 'strength': float, 'reasoning': str}
    """
    cache_key = f'liq_{symbol}'
    if _is_cached(cache_key):
        return _get_cached(cache_key)

    try:
        oi = exchange.get_open_interest(symbol)
        funding_data = exchange.get_funding_rate(symbol)
        funding = funding_data.get('current_rate', 0) or 0
    except Exception as e:
        logger.debug(f"Liquidation data fetch failed for {symbol}: {e}")
        result = {'oi': 0, 'funding': 0, 'signal': 0, 'strength': 0.0, 'reasoning': 'No data'}
        _set_cache(cache_key, result)
        return result

    signal = 0
    strength = 0.0
    reasoning = "Normal positioning"

    # Extreme positive funding + high OI = longs overleveraged → short signal
    if funding > 0.0005:  # 0.05%+
        signal = -1
        strength = min(1.0, funding / 0.001)
        reasoning = f"Longs overleveraged (funding={funding*100:.4f}%)"
    # Extreme negative funding = shorts overleveraged → long signal
    elif funding < -0.0005:
        signal = 1
        strength = min(1.0, abs(funding) / 0.001)
        reasoning = f"Shorts overleveraged (funding={funding*100:.4f}%)"

    result = {
        'oi': oi,
        'funding': funding,
        'signal': signal,
        'strength': strength,
        'reasoning': reasoning,
    }
    _set_cache(cache_key, result)
    return result


# =========================================================================
# 4. AGGREGATE MARKET SCORE
# =========================================================================
def get_market_context(exchange=None, symbol: str = None) -> Dict:
    """
    Aggregate all sentiment data into a single market context score.
    
    Returns:
        {
            'score': float (-1.0 to 1.0),  # Negative=bearish, Positive=bullish
            'should_trade': bool,
            'bias': str,  # 'LONG', 'SHORT', 'NEUTRAL'
            'confidence': float (0-1),
            'details': dict
        }
    """
    fg = get_fear_greed_index()
    btc_dom = get_btc_dominance()
    
    liq = {'signal': 0, 'strength': 0.0}
    if exchange and symbol:
        liq = get_liquidation_sentiment(exchange, symbol)

    # Weighted aggregate score
    # Fear & Greed: 40% weight (strongest contrarian signal)
    # Liquidation sentiment: 35% weight (direct positioning data)
    # BTC Dominance: 25% weight (macro context)
    score = (
        fg['signal'] * fg['strength'] * 0.40 +
        liq['signal'] * liq['strength'] * 0.35 +
        btc_dom['signal'] * btc_dom['strength'] * 0.25
    )

    # Determine bias
    if score > 0.15:
        bias = 'LONG'
    elif score < -0.15:
        bias = 'SHORT'
    else:
        bias = 'NEUTRAL'

    # Should we trade at all?
    # Skip during extreme indecision (FG=45-55 AND no liquidation signal)
    should_trade = True
    if 42 <= fg['value'] <= 58 and abs(liq.get('signal', 0)) == 0:
        should_trade = True  # Still trade, just no sentiment edge

    confidence = min(1.0, abs(score) * 2)

    result = {
        'score': round(score, 3),
        'should_trade': should_trade,
        'bias': bias,
        'confidence': round(confidence, 3),
        'fear_greed': fg,
        'btc_dominance': btc_dom,
        'liquidation': liq,
    }

    return result
