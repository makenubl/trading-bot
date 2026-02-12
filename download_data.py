#!/usr/bin/env python3
"""
Historical Data Downloader
===========================
Downloads and caches 4+ months of Binance Futures kline data locally
so backtests run instantly without API calls.

Saves to:  data/cache/<SYMBOL>_<INTERVAL>.parquet

Usage:
  python download_data.py            # Download all (default 150 days)
  python download_data.py 180        # Download 180 days
  python download_data.py 120 --csv  # Download 120 days, save as CSV too
"""
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from binance.client import Client
import os
import sys
import time
from glob import glob
from dotenv import load_dotenv

load_dotenv()

# ============================================================================
# CONFIGURATION
# ============================================================================
DEFAULT_DAYS = 150  # 4+ months with buffer for indicator warmup

# All coins we want data for — test coins + BTC for regime
COINS = [
    # BTC for regime detection (daily)
    'BTCUSDT',
    # Production static pairs
    'DOGEUSDT', '1000FLOKIUSDT', '1000PEPEUSDT', 'SOLUSDT', 'WIFUSDT',
    # Scanner picks (profitable)
    'XRPUSDT', 'NEARUSDT', 'OPUSDT', '1000BONKUSDT', 'TRXUSDT', 'DOTUSDT',
    # Extras for testing
    'AAVEUSDT', 'ALGOUSDT',
    # Previously tested (for comparison runs)
    'ENAUSDT', 'SUIUSDT', 'FETUSDT',
    # More potential candidates
    '1000SHIBUSDT', 'MATICUSDT',
]

# Timeframes to download
TIMEFRAMES = {
    '15m': '15m',   # Primary trading timeframe
    '1h': '1h',     # HTF validation
    '1d': '1d',     # Regime detection (BTC only uses this, but good to have)
}

CACHE_DIR = os.path.join(os.path.dirname(__file__), 'data', 'cache')


# ============================================================================
# DOWNLOAD ENGINE
# ============================================================================
def fetch_klines(client, symbol, interval, days):
    """Fetch historical klines with pagination and rate limiting"""
    all_klines = []
    start_time = datetime.now() - timedelta(days=days + 30)  # Extra for warmup
    end_time = datetime.now()

    current_start = int(start_time.timestamp() * 1000)
    end_ts = int(end_time.timestamp() * 1000)

    while current_start < end_ts:
        for attempt in range(5):
            try:
                time.sleep(0.25)
                klines = client.futures_klines(
                    symbol=symbol,
                    interval=interval,
                    startTime=current_start,
                    limit=1500
                )
                break
            except Exception as e:
                if '1003' in str(e) or 'Too many' in str(e):
                    wait = 30 * (attempt + 1)
                    print(f" ⏳ rate limited, waiting {wait}s...", end='', flush=True)
                    time.sleep(wait)
                elif '-1121' in str(e) or 'Invalid symbol' in str(e):
                    return None, f"Invalid symbol"
                else:
                    if attempt == 4:
                        return None, str(e)
                    time.sleep(5)
        else:
            return None, "Failed after 5 retries"

        if not klines:
            break

        all_klines.extend(klines)
        current_start = klines[-1][0] + 1

        if len(klines) < 1500:
            break

    if not all_klines:
        return None, "No data returned"

    df = pd.DataFrame(all_klines, columns=[
        'timestamp', 'open', 'high', 'low', 'close', 'volume',
        'close_time', 'quote_volume', 'trades',
        'taker_buy_base', 'taker_buy_quote', 'ignore'
    ])

    df = df.drop_duplicates(subset=['timestamp'])
    for col in ['open', 'high', 'low', 'close', 'volume', 'quote_volume',
                'taker_buy_base', 'taker_buy_quote']:
        df[col] = df[col].astype(float)
    df['trades'] = df['trades'].astype(int)
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
    df.set_index('timestamp', inplace=True)
    df = df.sort_index()

    # Drop unnecessary columns to save space
    df = df[['open', 'high', 'low', 'close', 'volume', 'quote_volume', 'trades']]

    return df, None


def download_all(days=DEFAULT_DAYS, save_csv=False):
    """Download all data and save to cache"""
    os.makedirs(CACHE_DIR, exist_ok=True)

    print("=" * 70)
    print(f"  HISTORICAL DATA DOWNLOADER")
    print(f"  Period: {days} days ({days/30:.1f} months)")
    print(f"  Coins: {len(COINS)}")
    print(f"  Timeframes: {list(TIMEFRAMES.keys())}")
    print(f"  Cache dir: {CACHE_DIR}")
    print("=" * 70)

    client = Client(
        os.getenv('BINANCE_API_KEY'),
        os.getenv('BINANCE_API_SECRET')
    )

    results = {'success': [], 'failed': []}
    total_candles = 0
    total_size = 0

    for symbol in COINS:
        # Determine which timeframes to fetch
        if symbol == 'BTCUSDT':
            timeframes = TIMEFRAMES  # All timeframes including daily
        else:
            timeframes = {k: v for k, v in TIMEFRAMES.items() if k != '1d'}

        for tf_name, tf_interval in timeframes.items():
            cache_file = os.path.join(CACHE_DIR, f"{symbol}_{tf_name}.parquet")
            csv_file = os.path.join(CACHE_DIR, f"{symbol}_{tf_name}.csv")

            print(f"\n  📥 {symbol} {tf_name} ({days}d)...", end='', flush=True)

            df, error = fetch_klines(client, symbol, tf_interval, days)

            if df is not None:
                # Save as parquet (fast, compact)
                df.to_parquet(cache_file)
                file_size = os.path.getsize(cache_file)
                total_candles += len(df)
                total_size += file_size

                print(f" ✅ {len(df):,} candles ({file_size/1024:.0f}KB)")
                results['success'].append(f"{symbol}_{tf_name}")

                # Optionally save CSV for inspection
                if save_csv:
                    df.to_csv(csv_file)
                    print(f"       → CSV saved: {csv_file}")
            else:
                print(f" ❌ {error}")
                results['failed'].append(f"{symbol}_{tf_name}: {error}")

    # ---- Summary ----
    print("\n" + "=" * 70)
    print(f"  DOWNLOAD COMPLETE")
    print("=" * 70)
    print(f"\n  ✅ Success: {len(results['success'])} files")
    print(f"  ❌ Failed:  {len(results['failed'])} files")
    print(f"  📊 Total candles: {total_candles:,}")
    print(f"  💾 Total size: {total_size/1024/1024:.1f} MB")
    print(f"  📁 Cache dir: {CACHE_DIR}")

    if results['failed']:
        print(f"\n  Failed downloads:")
        for f in results['failed']:
            print(f"    ❌ {f}")

    # Save metadata
    import json
    meta = {
        'download_date': datetime.now().isoformat(),
        'days': days,
        'coins': COINS,
        'timeframes': list(TIMEFRAMES.keys()),
        'total_candles': total_candles,
        'total_size_bytes': total_size,
        'success': results['success'],
        'failed': results['failed'],
    }
    meta_file = os.path.join(CACHE_DIR, '_metadata.json')
    with open(meta_file, 'w') as f:
        json.dump(meta, f, indent=2)
    print(f"\n  📋 Metadata saved to {meta_file}")

    print("\n" + "=" * 70)
    return results


# ============================================================================
# LOADER — import this from backtest scripts
# ============================================================================
def load_cached(symbol, timeframe='15m'):
    """
    Load cached data for a symbol/timeframe.
    Returns DataFrame or None if not cached.
    
    Usage:
        from download_data import load_cached
        df = load_cached('DOGEUSDT', '15m')
    """
    cache_file = os.path.join(CACHE_DIR, f"{symbol}_{timeframe}.parquet")
    if os.path.exists(cache_file):
        try:
            return pd.read_parquet(cache_file)
        except Exception:
            # Fall back to CSV cache if parquet engine is unavailable in this environment.
            pass

    # Exact CSV name
    csv_exact = os.path.join(CACHE_DIR, f"{symbol}_{timeframe}.csv")
    csv_candidates = [csv_exact] if os.path.exists(csv_exact) else []

    # Dated CSV names, e.g. BTCUSDT_15m_2026-01-06_2026-02-05.csv
    csv_candidates.extend(sorted(glob(os.path.join(CACHE_DIR, f"{symbol}_{timeframe}_*.csv"))))
    if not csv_candidates:
        return None

    # Prefer the latest candidate (usually the most recent export).
    csv_path = csv_candidates[-1]
    try:
        df = pd.read_csv(csv_path)
    except Exception:
        return None

    if 'timestamp' in df.columns:
        df['timestamp'] = pd.to_datetime(df['timestamp'], errors='coerce')
        df = df.set_index('timestamp')
    elif len(df.columns) > 0:
        first_col = df.columns[0]
        parsed = pd.to_datetime(df[first_col], errors='coerce')
        if parsed.notna().sum() > 0:
            df[first_col] = parsed
            df = df.set_index(first_col)

    if not isinstance(df.index, pd.DatetimeIndex):
        return None

    # Keep canonical OHLCV columns when available.
    keep_cols = [c for c in ['open', 'high', 'low', 'close', 'volume'] if c in df.columns]
    if keep_cols:
        df = df[keep_cols]

    for col in ['open', 'high', 'low', 'close', 'volume']:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors='coerce')

    df = df.sort_index()
    df = df[~df.index.duplicated(keep='first')]
    df = df.dropna(how='all')
    return df


def load_all_cached():
    """
    Load all cached data.
    Returns dict: {symbol: {'15m': df, '1h': df}}
    """
    if not os.path.exists(CACHE_DIR):
        return {}

    data = {}
    for f in os.listdir(CACHE_DIR):
        if not f.endswith('.parquet'):
            continue
        parts = f.replace('.parquet', '').rsplit('_', 1)
        if len(parts) != 2:
            continue
        symbol, tf = parts
        if symbol not in data:
            data[symbol] = {}
        data[symbol][tf] = pd.read_parquet(os.path.join(CACHE_DIR, f))

    return data


def get_cache_info():
    """Get info about cached data"""
    if not os.path.exists(CACHE_DIR):
        return None

    meta_file = os.path.join(CACHE_DIR, '_metadata.json')
    if os.path.exists(meta_file):
        import json
        with open(meta_file) as f:
            return json.load(f)
    return None


if __name__ == '__main__':
    days = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DAYS
    save_csv = '--csv' in sys.argv
    download_all(days, save_csv)
