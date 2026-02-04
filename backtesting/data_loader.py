"""Historical Data Loader"""
import os
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Optional, Dict, List
from pathlib import Path

try:
    from binance.client import Client
except ImportError:
    Client = None

class HistoricalDataLoader:
    TIMEFRAME_MAP = {
        '1m': Client.KLINE_INTERVAL_1MINUTE if Client else '1m',
        '5m': Client.KLINE_INTERVAL_5MINUTE if Client else '5m',
        '15m': Client.KLINE_INTERVAL_15MINUTE if Client else '15m',
        '1h': Client.KLINE_INTERVAL_1HOUR if Client else '1h',
        '4h': Client.KLINE_INTERVAL_4HOUR if Client else '4h',
        '1d': Client.KLINE_INTERVAL_1DAY if Client else '1d',
    }
    
    def __init__(self, cache_dir: str = 'data/cache', api_key: str = None, api_secret: str = None):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.api_key = api_key or os.environ.get('BINANCE_API_KEY', '')
        self.api_secret = api_secret or os.environ.get('BINANCE_API_SECRET', '')
        self._client = None
    
    @property
    def client(self):
        if self._client is None and Client:
            self._client = Client(self.api_key, self.api_secret)
        return self._client
    
    def _get_cache_path(self, symbol: str, timeframe: str, start: str, end: str) -> Path:
        return self.cache_dir / f"{symbol}_{timeframe}_{start}_{end}.parquet"
    
    def load_ohlcv(self, symbol: str, timeframe: str = '1h', start_date: str = None, end_date: str = None, use_cache: bool = True) -> Optional[pd.DataFrame]:
        if end_date is None:
            end_date = datetime.now().strftime('%Y-%m-%d')
        if start_date is None:
            start_date = (datetime.now() - timedelta(days=365)).strftime('%Y-%m-%d')
        
        cache_path = self._get_cache_path(symbol, timeframe, start_date, end_date)
        
        if use_cache and cache_path.exists():
            try:
                df = pd.read_parquet(cache_path)
                print(f"  Loaded {symbol} from cache: {len(df)} candles")
                return df
            except:
                pass
        
        df = self._fetch_from_binance(symbol, timeframe, start_date, end_date)
        
        if df is not None and len(df) > 0 and use_cache:
            try:
                df.to_parquet(cache_path)
            except:
                df.to_csv(cache_path.with_suffix('.csv'), index=False)
        
        return df
    
    def _fetch_from_binance(self, symbol: str, timeframe: str, start_date: str, end_date: str) -> Optional[pd.DataFrame]:
        if not self.client:
            return self._generate_synthetic_data(symbol, timeframe, start_date, end_date)
        
        try:
            interval = self.TIMEFRAME_MAP.get(timeframe, timeframe)
            start_ts = int(datetime.strptime(start_date, '%Y-%m-%d').timestamp() * 1000)
            end_ts = int(datetime.strptime(end_date, '%Y-%m-%d').timestamp() * 1000)
            
            all_klines = []
            current_start = start_ts
            
            while current_start < end_ts:
                klines = self.client.futures_klines(symbol=symbol, interval=interval, startTime=current_start, endTime=end_ts, limit=1500)
                if not klines:
                    break
                all_klines.extend(klines)
                current_start = klines[-1][0] + 1
                if len(klines) < 1500:
                    break
            
            if not all_klines:
                return None
            
            df = pd.DataFrame(all_klines, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume', 'close_time', 'quote_volume', 'trades', 'taker_buy_base', 'taker_buy_quote', 'ignore'])
            df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
            for col in ['open', 'high', 'low', 'close', 'volume']:
                df[col] = df[col].astype(float)
            df = df[['timestamp', 'open', 'high', 'low', 'close', 'volume']]
            df = df.drop_duplicates(subset=['timestamp']).sort_values('timestamp').reset_index(drop=True)
            print(f"  Fetched {symbol}: {len(df)} candles")
            return df
        except Exception as e:
            print(f"  Error fetching {symbol}: {e}")
            return self._generate_synthetic_data(symbol, timeframe, start_date, end_date)
    
    def _generate_synthetic_data(self, symbol: str, timeframe: str, start_date: str, end_date: str) -> pd.DataFrame:
        start = datetime.strptime(start_date, '%Y-%m-%d')
        end = datetime.strptime(end_date, '%Y-%m-%d')
        tf_hours = {'1m': 1/60, '5m': 5/60, '15m': 0.25, '1h': 1, '4h': 4, '1d': 24}
        hours = tf_hours.get(timeframe, 1)
        periods = int((end - start).total_seconds() / 3600 / hours)
        timestamps = pd.date_range(start=start, periods=periods, freq=f'{int(hours*60)}min')
        np.random.seed(hash(symbol) % 2**32)
        base_price = 45000 if 'BTC' in symbol else (2500 if 'ETH' in symbol else 100)
        returns = np.random.normal(0.0001, 0.02, periods)
        prices = base_price * np.cumprod(1 + returns)
        df = pd.DataFrame({
            'timestamp': timestamps[:len(prices)],
            'open': prices,
            'high': prices * (1 + np.abs(np.random.normal(0, 0.01, len(prices)))),
            'low': prices * (1 - np.abs(np.random.normal(0, 0.01, len(prices)))),
            'close': prices * (1 + np.random.normal(0, 0.005, len(prices))),
            'volume': np.random.uniform(100, 10000, len(prices))
        })
        print(f"  Generated synthetic data for {symbol}: {len(df)} candles")
        return df
    
    def load_multiple(self, symbols: List[str], timeframe: str = '1h', start_date: str = None, end_date: str = None) -> Dict[str, pd.DataFrame]:
        data = {}
        for symbol in symbols:
            df = self.load_ohlcv(symbol, timeframe, start_date, end_date)
            if df is not None and len(df) > 0:
                data[symbol] = df
        return data
