"""
Deep Coin Research Tool
========================
Uses CoinGecko to find the best trading opportunities.
Run anytime to get fresh market intelligence.

Usage:
    python coin_research.py              # Full research report
    python coin_research.py --trending   # Trending coins only
    python coin_research.py --score HYPE # Score a specific coin
"""
import sys
import os

# Fix Windows console encoding
if sys.stdout.encoding != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if sys.stderr.encoding != 'utf-8':
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fundamentals.coingecko import get_coingecko
from config.pairs import TRADING_PAIRS, BLACKLISTED_PAIRS


def print_header(title: str):
    print(f"\n{'='*70}")
    print(f"  {title}")
    print(f"{'='*70}")


def run_full_research():
    """Full market research report"""
    cg = get_coingecko()

    # =============================================
    # 1. GLOBAL MARKET
    # =============================================
    print_header("GLOBAL CRYPTO MARKET")
    g = cg.get_global_market()
    if g:
        mc = g.get('total_market_cap_usd', 0)
        vol = g.get('total_volume_usd', 0)
        mc_ch = g.get('market_cap_change_24h', 0)
        btc = g.get('btc_dominance', 0)
        eth = g.get('eth_dominance', 0)
        print(f"  Total Market Cap:  ${mc/1e12:.3f}T  ({mc_ch:+.2f}% 24h)")
        print(f"  24h Volume:        ${vol/1e9:.1f}B")
        print(f"  BTC Dominance:     {btc:.1f}%")
        print(f"  ETH Dominance:     {eth:.1f}%")
        print(f"  Active Coins:      {g.get('active_cryptocurrencies', 0):,}")

        # Market sentiment
        if mc_ch > 2:
            print(f"  Sentiment:         BULLISH (market up {mc_ch:.1f}%)")
        elif mc_ch < -2:
            print(f"  Sentiment:         BEARISH (market down {mc_ch:.1f}%)")
        else:
            print(f"  Sentiment:         NEUTRAL (sideways {mc_ch:.1f}%)")

    # =============================================
    # 2. TRENDING COINS
    # =============================================
    print_header("TRENDING COINS (Most Searched on CoinGecko)")
    trending = cg.get_trending_coins()
    for i, c in enumerate(trending, 1):
        sym = c['symbol']
        change = c.get('price_change_24h', 0)
        rank = c.get('market_cap_rank', '?')
        mcap = c.get('market_cap', 'N/A')
        bn_sym = f"{sym}USDT"
        on_binance = "YES" if bn_sym not in BLACKLISTED_PAIRS else "BLACKLISTED"
        print(f"  {i:2d}. {sym:<10s} #{rank:<5} {change:+7.1f}% 24h  MCap: {mcap}  Binance: {on_binance}")

    # =============================================
    # 3. TRENDING CATEGORIES
    # =============================================
    print_header("TRENDING CATEGORIES (Sector Momentum)")
    cats = cg.get_trending_categories()
    for c in cats:
        name = c.get('name', '')
        change = c.get('market_cap_change_24h', 0)
        coins = c.get('coins_count', 0)
        mc = c.get('market_cap', 0)
        print(f"  {name:<30s} {change:+7.1f}% 24h  ({coins} coins, MCap: ${mc/1e9:.1f}B)")

    # =============================================
    # 4. TOP GAINERS
    # =============================================
    print_header("TOP 24H GAINERS (CoinGecko)")
    movers = cg.get_top_movers(20)
    gainers = movers.get('gainers', [])[:20]
    print(f"  {'#':<4} {'Symbol':<10} {'Price':>12} {'24h':>8} {'7d':>8} {'Volume':>14} {'MCap Rank':>10} {'Score':>7}")
    print(f"  {'-'*4} {'-'*10} {'-'*12} {'-'*8} {'-'*8} {'-'*14} {'-'*10} {'-'*7}")
    for i, c in enumerate(gainers, 1):
        score = cg.score_coin(c)
        vol_str = f"${c['volume_24h']/1e6:.0f}M"
        price_str = f"${c['price']:.4f}" if c['price'] < 1 else f"${c['price']:.2f}"
        print(f"  {i:<4} {c['symbol']:<10} {price_str:>12} {c['change_24h']:>+7.1f}% {c.get('change_7d', 0):>+7.1f}% {vol_str:>14} #{c.get('market_cap_rank', '?'):<8} {score:>5.0f}/100")

    # =============================================
    # 5. TOP LOSERS
    # =============================================
    print_header("TOP 24H LOSERS (CoinGecko)")
    losers = movers.get('losers', [])[:15]
    print(f"  {'#':<4} {'Symbol':<10} {'Price':>12} {'24h':>8} {'7d':>8} {'Volume':>14}")
    print(f"  {'-'*4} {'-'*10} {'-'*12} {'-'*8} {'-'*8} {'-'*14}")
    for i, c in enumerate(losers, 1):
        vol_str = f"${c['volume_24h']/1e6:.0f}M"
        price_str = f"${c['price']:.4f}" if c['price'] < 1 else f"${c['price']:.2f}"
        print(f"  {i:<4} {c['symbol']:<10} {price_str:>12} {c['change_24h']:>+7.1f}% {c.get('change_7d', 0):>+7.1f}% {vol_str:>14}")

    # =============================================
    # 6. RECOMMENDED NEW ADDITIONS
    # =============================================
    print_header("RECOMMENDED NEW COINS TO ADD")
    current_pairs = set(TRADING_PAIRS)
    new_candidates = []
    for c in gainers:
        sym = c.get('symbol', '')
        binance_sym = f"{sym}USDT"
        score = cg.score_coin(c)
        if binance_sym not in current_pairs and binance_sym not in BLACKLISTED_PAIRS and score >= 60:
            new_candidates.append((binance_sym, c['name'], score, c['change_24h'], c['volume_24h']))

    if new_candidates:
        new_candidates.sort(key=lambda x: x[2], reverse=True)
        for sym, name, score, change, vol in new_candidates[:15]:
            print(f"  ADD:  {sym:<16s} ({name}) Score: {score:.0f}/100  24h: {change:+.1f}%  Vol: ${vol/1e6:.0f}M")
    else:
        print("  No new recommendations at this time.")

    # =============================================
    # 7. COINS TO REVIEW
    # =============================================
    print_header("COINS TO REVIEW (In your list, now dropping)")
    for c in losers[:10]:
        sym = c.get('symbol', '')
        binance_sym = f"{sym}USDT"
        if binance_sym in current_pairs:
            print(f"  REVIEW: {binance_sym:<16s} 24h: {c['change_24h']:+.1f}%  7d: {c.get('change_7d', 0):+.1f}%")

    # =============================================
    # 8. CURRENT WATCHLIST SCORES
    # =============================================
    print_header("CURRENT WATCHLIST HEALTH CHECK")
    all_market_data = {c.get('symbol', ''): c for c in gainers + losers}
    scored_pairs = []
    for pair in TRADING_PAIRS:
        ticker = pair.replace('USDT', '').replace('1000', '')
        if ticker in all_market_data:
            coin = all_market_data[ticker]
            score = cg.score_coin(coin)
            scored_pairs.append((pair, score, coin.get('change_24h', 0)))

    scored_pairs.sort(key=lambda x: x[1], reverse=True)
    for pair, score, change in scored_pairs:
        status = "OK" if score >= 55 else "WARN" if score >= 40 else "WEAK"
        print(f"  [{status:4s}] {pair:<16s} Score: {score:.0f}/100  24h: {change:+.1f}%")

    print(f"\n  Scored {len(scored_pairs)}/{len(TRADING_PAIRS)} pairs (rest not in top 500 by mcap)")

    print_header("RESEARCH COMPLETE")
    print(f"  Data source: CoinGecko (free API)")
    print(f"  Pairs in watchlist: {len(TRADING_PAIRS)}")
    print(f"  Blacklisted: {len(BLACKLISTED_PAIRS)}")
    print()


def run_trending_only():
    """Quick trending report"""
    cg = get_coingecko()
    print_header("COINGECKO TRENDING COINS")
    trending = cg.get_trending_coins()
    for i, c in enumerate(trending, 1):
        sym = c['symbol']
        change = c.get('price_change_24h', 0)
        rank = c.get('market_cap_rank', '?')
        mcap = c.get('market_cap', 'N/A')
        print(f"  {i:2d}. {sym:<10s} #{rank:<5} {change:+7.1f}% 24h  MCap: {mcap}")

    print_header("TRENDING CATEGORIES")
    cats = cg.get_trending_categories()
    for c in cats:
        print(f"  {c.get('name', ''):<30s} {c.get('market_cap_change_24h', 0):+7.1f}% 24h")
    print()


def score_coin(ticker: str):
    """Score a specific coin"""
    cg = get_coingecko()
    cg_id = cg.binance_to_cg_id(f"{ticker.upper()}USDT")
    if not cg_id:
        # Try direct
        cg_id = ticker.lower()

    print_header(f"DEEP RESEARCH: {ticker.upper()}")
    details = cg.get_coin_details(cg_id)
    if not details:
        print(f"  Could not find coin '{ticker}' on CoinGecko")
        return

    # Display all info
    print(f"  Name:            {details['name']} ({details['symbol']})")
    print(f"  Market Cap Rank: #{details['market_cap_rank']}")
    print(f"  Price:           ${details['price_usd']:.6f}")
    print(f"  Market Cap:      ${details['market_cap']/1e6:.1f}M")
    print(f"  24h Volume:      ${details['total_volume']/1e6:.1f}M")
    print(f"  Vol/MCap Ratio:  {details['total_volume']/details['market_cap']:.3f}" if details['market_cap'] > 0 else "")
    print()
    print(f"  24h Change:      {details['change_24h']:+.2f}%")
    print(f"  7d Change:       {details['change_7d']:+.2f}%")
    print(f"  30d Change:      {details['change_30d']:+.2f}%")
    print(f"  24h High/Low:    ${details['high_24h']:.6f} / ${details['low_24h']:.6f}")
    print(f"  ATH:             ${details['ath']:.4f} ({details['ath_change_pct']:+.1f}% from ATH)")
    print()
    print(f"  Supply:          {details['circulating_supply']:,.0f} / {details['total_supply'] or 'N/A'}")
    print()
    print(f"  -- Community --")
    print(f"  Twitter:         {details['twitter_followers']:,}")
    print(f"  Reddit:          {details['reddit_subscribers']:,}")
    print(f"  Telegram:        {details['telegram_members']:,}")
    print()
    print(f"  -- Development --")
    print(f"  GitHub Stars:    {details['github_stars']:,}")
    print(f"  GitHub Forks:    {details['github_forks']:,}")
    print(f"  Commits (4w):    {details['github_commits_4w']}")
    print(f"  Contributors:    {details['github_contributors']}")
    print()
    if details.get('categories'):
        print(f"  Categories:      {', '.join(details['categories'][:5])}")
    if details.get('description'):
        print(f"  Description:     {details['description'][:300]}...")

    # Score
    score_data = {
        'change_24h': details['change_24h'],
        'change_7d': details['change_7d'],
        'vol_to_mcap': details['total_volume'] / details['market_cap'] if details['market_cap'] > 0 else 0,
        'market_cap_rank': details['market_cap_rank'],
        'twitter_followers': details['twitter_followers'],
        'reddit_subscribers': details['reddit_subscribers'],
        'github_commits_4w': details['github_commits_4w'],
    }
    score = cg.score_coin(score_data)
    print(f"\n  === COMPOSITE SCORE: {score:.0f}/100 ===")
    if score >= 70:
        print(f"  Verdict: STRONG BUY candidate")
    elif score >= 55:
        print(f"  Verdict: MODERATE - worth watching")
    elif score >= 40:
        print(f"  Verdict: WEAK - proceed with caution")
    else:
        print(f"  Verdict: AVOID - too many red flags")
    print()


if __name__ == '__main__':
    if len(sys.argv) > 1:
        if sys.argv[1] == '--trending':
            run_trending_only()
        elif sys.argv[1] == '--score' and len(sys.argv) > 2:
            score_coin(sys.argv[2])
        else:
            print("Usage:")
            print("  python coin_research.py              # Full report")
            print("  python coin_research.py --trending   # Trending only")
            print("  python coin_research.py --score HYPE # Score a coin")
    else:
        run_full_research()
