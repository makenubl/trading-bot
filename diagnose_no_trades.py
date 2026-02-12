"""
Diagnose why the bot is not taking any trades.
Checks every filter layer and reports what's blocking.
"""
import math
from datetime import datetime, timezone
from config import settings
from core.exchange import BinanceExchange
from core.regime_detector import RegimeDetector
from strategies.strategy import MultiFactorStrategy, SignalType
from indicators.technical import TechnicalIndicators
from config import pairs

print("=" * 70)
print("  TRADE DIAGNOSIS - Why No Trades?")
print("=" * 70)

ex = BinanceExchange()
strategy = MultiFactorStrategy()

# =====================================================================
# LAYER 1: TIME FILTERS
# =====================================================================
print("\n--- LAYER 1: TIME FILTERS ---")
utc_now = datetime.now(timezone.utc)
utc_hour = utc_now.hour
weekday = utc_now.weekday()
day_names = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

print(f"  Current UTC time: {utc_now.strftime('%Y-%m-%d %H:%M:%S')}")
print(f"  Current UTC hour: {utc_hour}")
print(f"  Current day:      {day_names[weekday]}")

# Hours filter
hours_enabled = getattr(settings, 'TRADING_HOURS_ENABLED', False)
bad_hours = getattr(settings, 'BAD_TRADING_HOURS', [])
hour_blocked = hours_enabled and utc_hour in bad_hours
print(f"\n  TRADING_HOURS_ENABLED: {hours_enabled}")
print(f"  BAD_TRADING_HOURS:    {bad_hours}")
print(f"  Current hour blocked: {'YES <<<< BLOCKER' if hour_blocked else 'No'}")

# Days filter
days_enabled = getattr(settings, 'TRADING_DAYS_ENABLED', False)
bad_days = getattr(settings, 'BAD_TRADING_DAYS', [])
day_blocked = days_enabled and weekday in bad_days
print(f"\n  TRADING_DAYS_ENABLED: {days_enabled}")
print(f"  BAD_TRADING_DAYS:     {bad_days}")
print(f"  Current day blocked:  {'YES <<<< BLOCKER' if day_blocked else 'No'}")

# =====================================================================
# LAYER 2: RISK MANAGER
# =====================================================================
print("\n--- LAYER 2: RISK / CAPITAL ---")
balance = ex.get_total_balance()
avail = ex.get_usdt_balance()
positions = ex.get_positions()
print(f"  Total balance:     ${balance:.4f}")
print(f"  Available balance: ${avail:.4f}")
print(f"  Open positions:    {len(positions)}")
print(f"  MAX_OPEN_POSITIONS:{settings.MAX_OPEN_POSITIONS}")
print(f"  MAX_DAILY_TRADES:  {getattr(settings, 'MAX_DAILY_TRADES', 50)}")
pos_blocked = len(positions) >= settings.MAX_OPEN_POSITIONS
print(f"  Positions blocked: {'YES <<<< BLOCKER' if pos_blocked else 'No'}")

# =====================================================================
# LAYER 3: REGIME DETECTION
# =====================================================================
print("\n--- LAYER 3: REGIME DETECTION ---")
regime_enabled = getattr(settings, 'REGIME_DETECTION_ENABLED', False)
print(f"  REGIME_DETECTION_ENABLED: {regime_enabled}")

if regime_enabled:
    rd = RegimeDetector(ex)
    regime_state = rd.get_regime()
    print(f"  Regime:      {regime_state.regime.value}")
    print(f"  BTC Price:   ${regime_state.btc_price:.0f}")
    print(f"  Allow Longs: {regime_state.allow_longs}")
    print(f"  Allow Shorts:{regime_state.allow_shorts}")
    print(f"  Size Mult:   {regime_state.position_size_multiplier}")
    regime_blocked = not regime_state.allow_longs and not regime_state.allow_shorts
    print(f"  ALL BLOCKED: {'YES <<<< BLOCKER' if regime_blocked else 'No'}")
else:
    print(f"  SHORTS_ONLY_MODE: {getattr(settings, 'SHORTS_ONLY_MODE', False)}")
    regime_blocked = False

# =====================================================================
# LAYER 4: SIGNAL STRENGTH THRESHOLDS
# =====================================================================
print("\n--- LAYER 4: SIGNAL THRESHOLDS ---")
print(f"  MIN_SIGNAL_STRENGTH:          {settings.MIN_SIGNAL_STRENGTH}")
print(f"  MIN_SIGNAL_STRENGTH_VOLATILE: {settings.MIN_SIGNAL_STRENGTH_VOLATILE}")
print(f"  MIN_ADX_THRESHOLD:            {getattr(settings, 'MIN_ADX_THRESHOLD', 0)}")
print(f"  MIN_VOLUME_RATIO:             {settings.MIN_VOLUME_RATIO}")
print(f"  USE_MARKET_ORDERS:            {settings.USE_MARKET_ORDERS}")
print(f"  LIMIT_ORDER_OFFSET_PCT:       {getattr(settings, 'LIMIT_ORDER_OFFSET_PCT', 0)}%")

# =====================================================================
# LAYER 5: SCAN ACTUAL PAIRS
# =====================================================================
print("\n--- LAYER 5: SCANNING PAIRS FOR SIGNALS ---")
active_pairs = pairs.get_active_pairs()
print(f"  Active pairs: {len(active_pairs)}")
print(f"  Pairs: {', '.join(active_pairs[:10])}{'...' if len(active_pairs) > 10 else ''}")

signal_results = []
for symbol in active_pairs[:20]:  # Test first 20
    try:
        df = ex.get_klines(symbol, settings.PRIMARY_TIMEFRAME, settings.CANDLE_LIMIT)
        df = TechnicalIndicators.add_all_indicators(df)
        
        latest = df.iloc[-1]
        rsi = latest.get('rsi', 50)
        adx = latest.get('adx', 0)
        volume_ratio = latest.get('volume_ratio', 1.0)
        
        # Check data quality
        if rsi == 100.0 or rsi == 0.0 or (isinstance(volume_ratio, float) and math.isnan(volume_ratio)):
            signal_results.append((symbol, 'BAD_DATA', f'rsi={rsi}, vol={volume_ratio}', 0))
            continue
        
        # Get funding
        funding = ex.get_funding_rate(symbol)
        
        # Generate signal
        signal = strategy.analyze(df, symbol, 
                                  funding_rate=funding['current_rate'],
                                  predicted_funding=funding['predicted_rate'])
        
        if signal is None:
            signal_results.append((symbol, 'NO_SIGNAL', 'None returned', 0))
            continue
            
        if signal.signal_type == SignalType.NEUTRAL:
            signal_results.append((symbol, 'NEUTRAL', f'str={signal.strength:.3f}', signal.strength))
            continue
        
        # Check higher TF
        df_higher = ex.get_klines(symbol, settings.HIGHER_TIMEFRAME, settings.CANDLE_LIMIT)
        df_higher = TechnicalIndicators.add_all_indicators(df_higher)
        htf_valid = strategy.validate_signal(signal, df_higher)
        
        # Check funding skip
        funding_blocked = (signal.signal_type == SignalType.SHORT 
                          and settings.FUNDING_SKIP_SHORTS_ENABLED
                          and funding['current_rate'] is not None
                          and funding['current_rate'] < settings.FUNDING_SKIP_SHORTS_THRESHOLD)
        
        # Check regime direction
        regime_dir_blocked = False
        if regime_enabled:
            if signal.signal_type == SignalType.LONG and not regime_state.allow_longs:
                regime_dir_blocked = True
            elif signal.signal_type == SignalType.SHORT and not regime_state.allow_shorts:
                regime_dir_blocked = True
        
        status = signal.signal_type.name
        blockers = []
        if not htf_valid:
            blockers.append('HTF_REJECT')
        if funding_blocked:
            blockers.append('FUNDING_SKIP')
        if regime_dir_blocked:
            blockers.append('REGIME_DIR')
        
        if blockers:
            status += f' BLOCKED({",".join(blockers)})'
        else:
            status += ' >>> TRADEABLE <<<'
        
        signal_results.append((symbol, status, f'str={signal.strength:.3f} rsi={rsi:.1f} adx={adx:.1f} reasons={signal.reasons[:2]}', signal.strength))
        
    except Exception as e:
        signal_results.append((symbol, 'ERROR', str(e)[:60], 0))

# Print results sorted by strength
signal_results.sort(key=lambda x: x[3], reverse=True)
print(f"\n  {'Symbol':<18} {'Status':<35} Details")
print(f"  {'-'*16}  {'-'*33}  {'-'*50}")
for sym, status, detail, strength in signal_results:
    color = ''
    if 'TRADEABLE' in status:
        color = '*** '
    elif 'BLOCKED' in status:
        color = '!!! '
    print(f"  {color}{sym:<16}  {status:<33}  {detail}")

# =====================================================================
# SUMMARY
# =====================================================================
print("\n" + "=" * 70)
print("  DIAGNOSIS SUMMARY")
print("=" * 70)

blockers_found = []
if hour_blocked:
    blockers_found.append(f"HOUR FILTER: UTC hour {utc_hour} is in BAD_TRADING_HOURS {bad_hours}")
if day_blocked:
    blockers_found.append(f"DAY FILTER: {day_names[weekday]} is in BAD_TRADING_DAYS")
if pos_blocked:
    blockers_found.append(f"POSITIONS: {len(positions)}/{settings.MAX_OPEN_POSITIONS} positions open")
if regime_blocked:
    blockers_found.append(f"REGIME: {regime_state.regime.value} blocks all directions")

tradeable = sum(1 for _, s, _, _ in signal_results if 'TRADEABLE' in s)
neutrals = sum(1 for _, s, _, _ in signal_results if s in ('NEUTRAL', 'NO_SIGNAL'))
blocked_signals = sum(1 for _, s, _, _ in signal_results if 'BLOCKED' in s)
errors = sum(1 for _, s, _, _ in signal_results if s == 'ERROR')

if blockers_found:
    print("\n  ACTIVE BLOCKERS:")
    for b in blockers_found:
        print(f"    [X] {b}")

print(f"\n  SIGNAL SCAN ({len(signal_results)} pairs):")
print(f"    Tradeable signals: {tradeable}")
print(f"    Blocked signals:   {blocked_signals}")
print(f"    Neutral/no signal: {neutrals}")
print(f"    Errors:           {errors}")

if blockers_found:
    print("\n  >>> The bot cannot trade because of the active blockers above.")
    print("  >>> Even if a tradeable signal exists, these filters prevent execution.")
elif tradeable == 0 and blocked_signals > 0:
    print("\n  >>> Signals ARE being generated but get blocked by HTF/funding/regime filters.")
elif tradeable == 0:
    print(f"\n  >>> No signals meet MIN_SIGNAL_STRENGTH={settings.MIN_SIGNAL_STRENGTH}")
    print(f"  >>> Consider lowering it (e.g., 0.45-0.55) for more trades.")
else:
    print(f"\n  >>> {tradeable} tradeable signal(s) found! The bot should be taking trades.")

print("=" * 70)
