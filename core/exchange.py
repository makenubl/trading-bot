"""
Binance Futures Exchange Interface
"""
import time
from typing import Optional, Dict, List, Any
from binance.client import Client
from binance.exceptions import BinanceAPIException
import pandas as pd

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)


class BinanceExchange:
    """Binance Futures API wrapper using python-binance Client"""
    
    def __init__(self):
        self.api_key = settings.BINANCE_API_KEY
        self.api_secret = settings.BINANCE_API_SECRET
        
        # Initialize client with server time sync to avoid timestamp errors
        self.client = Client(self.api_key, self.api_secret)
        
        # Sync time with Binance server to fix timestamp drift
        try:
            server_time = self.client.get_server_time()
            local_time = int(time.time() * 1000)
            self.client.timestamp_offset = server_time['serverTime'] - local_time
            logger.info(f"Time offset with Binance server: {self.client.timestamp_offset}ms")
        except Exception as e:
            logger.warning(f"Could not sync server time: {e}")
        
        # Cache for exchange info
        self._exchange_info = None
        self._exchange_info_time = 0
        
        logger.info("Binance exchange initialized")

    @staticmethod
    def _is_post_only_rejection(error: BinanceAPIException) -> bool:
        """Return True when Binance rejects a post-only order."""
        # python-binance exposes code/message inconsistently across versions,
        # so check both structured code and normalized text.
        try:
            code = int(getattr(error, "code", 0))
        except Exception:
            code = 0

        if code in (-5022, -5028):
            return True

        msg = str(error).lower()
        keywords = (
            "post only",
            "post-only",
            "gtx",
            "could not be executed as maker",
            "would be immediately",
        )
        return any(k in msg for k in keywords)
    
    # =========================================================================
    # ACCOUNT METHODS
    # =========================================================================
    
    def get_account_balance(self) -> Dict[str, float]:
        """Get futures account balance"""
        try:
            account = self.client.futures_account()
            balances = {}
            
            for asset in account.get('assets', []):
                if float(asset['walletBalance']) > 0:
                    balances[asset['asset']] = {
                        'wallet_balance': float(asset['walletBalance']),
                        'unrealized_pnl': float(asset['unrealizedProfit']),
                        'margin_balance': float(asset['marginBalance']),
                        'available_balance': float(asset['availableBalance']),
                    }
            
            return balances
        except BinanceAPIException as e:
            logger.error(f"Error getting account balance: {e}")
            raise
    
    def get_usdt_balance(self) -> float:
        """Get available USDT balance (free cash for new trades)"""
        balances = self.get_account_balance()
        usdt = balances.get('USDT', {})
        return usdt.get('available_balance', 0.0)
    
    def get_total_balance(self) -> float:
        """Get total wallet balance (includes margin in positions + unrealized PnL)"""
        balances = self.get_account_balance()
        usdt = balances.get('USDT', {})
        # margin_balance = wallet_balance + unrealized_pnl
        return usdt.get('margin_balance', usdt.get('wallet_balance', 0.0))
    
    def get_positions(self) -> List[Dict]:
        """Get all open positions"""
        try:
            account = self.client.futures_account()
            positions = []
            
            for pos in account.get('positions', []):
                amt = float(pos['positionAmt'])
                if amt != 0:
                    positions.append({
                        'symbol': pos['symbol'],
                        'side': 'LONG' if amt > 0 else 'SHORT',
                        'size': abs(amt),
                        'entry_price': float(pos['entryPrice']),
                        'mark_price': float(pos['markPrice']) if 'markPrice' in pos else 0,
                        'unrealized_pnl': float(pos['unrealizedProfit']),
                        'leverage': int(pos['leverage']),
                        'margin_type': pos.get('marginType', 'CROSSED'),
                    })
            
            return positions
        except BinanceAPIException as e:
            logger.error(f"Error getting positions: {e}")
            raise
    
    def get_position(self, symbol: str) -> Optional[Dict]:
        """Get position for specific symbol"""
        positions = self.get_positions()
        for pos in positions:
            if pos['symbol'] == symbol:
                return pos
        return None
    
    # =========================================================================
    # MARKET DATA METHODS
    # =========================================================================
    
    def get_klines(self, symbol: str, interval: str, limit: int = 200) -> pd.DataFrame:
        """Get candlestick data as DataFrame"""
        try:
            klines = self.client.futures_klines(
                symbol=symbol,
                interval=interval,
                limit=limit
            )
            
            df = pd.DataFrame(klines, columns=[
                'open_time', 'open', 'high', 'low', 'close', 'volume',
                'close_time', 'quote_volume', 'trades', 'taker_buy_base',
                'taker_buy_quote', 'ignore'
            ])
            
            # Convert to proper types
            df['open_time'] = pd.to_datetime(df['open_time'], unit='ms')
            df['close_time'] = pd.to_datetime(df['close_time'], unit='ms')
            
            for col in ['open', 'high', 'low', 'close', 'volume', 'quote_volume']:
                df[col] = df[col].astype(float)
            
            df.set_index('open_time', inplace=True)
            
            return df
        except BinanceAPIException as e:
            logger.error(f"Error getting klines for {symbol}: {e}")
            raise
    
    def get_current_price(self, symbol: str) -> float:
        """Get current mark price"""
        try:
            ticker = self.client.futures_mark_price(symbol=symbol)
            return float(ticker['markPrice'])
        except BinanceAPIException as e:
            logger.error(f"Error getting price for {symbol}: {e}")
            raise
    
    def get_funding_rate(self, symbol: str) -> Dict[str, float]:
        """Get current and predicted funding rate"""
        try:
            funding = self.client.futures_funding_rate(symbol=symbol, limit=1)
            mark_price = self.client.futures_mark_price(symbol=symbol)
            
            return {
                'current_rate': float(funding[0]['fundingRate']) if funding else 0,
                'predicted_rate': float(mark_price.get('lastFundingRate', 0)),
                'next_funding_time': mark_price.get('nextFundingTime', 0),
            }
        except BinanceAPIException as e:
            logger.error(f"Error getting funding rate for {symbol}: {e}")
            return {'current_rate': 0, 'predicted_rate': 0, 'next_funding_time': 0}
    
    def get_open_interest(self, symbol: str) -> float:
        """Get open interest"""
        try:
            oi = self.client.futures_open_interest(symbol=symbol)
            return float(oi['openInterest'])
        except BinanceAPIException as e:
            logger.error(f"Error getting open interest for {symbol}: {e}")
            return 0.0
    
    def get_ticker_24h(self, symbol: str) -> Dict:
        """Get 24h ticker stats"""
        try:
            ticker = self.client.futures_ticker(symbol=symbol)
            return {
                'price_change_pct': float(ticker['priceChangePercent']),
                'volume': float(ticker['volume']),
                'quote_volume': float(ticker['quoteVolume']),
                'high': float(ticker['highPrice']),
                'low': float(ticker['lowPrice']),
                'last_price': float(ticker['lastPrice']),
            }
        except BinanceAPIException as e:
            logger.error(f"Error getting 24h ticker for {symbol}: {e}")
            raise
    
    # =========================================================================
    # TRADING METHODS
    # =========================================================================
    
    def set_leverage(self, symbol: str, leverage: int) -> bool:
        """Set leverage for a symbol"""
        try:
            self.client.futures_change_leverage(symbol=symbol, leverage=leverage)
            logger.info(f"Set leverage for {symbol} to {leverage}x")
            return True
        except BinanceAPIException as e:
            if "No need to change leverage" in str(e):
                return True
            logger.error(f"Error setting leverage for {symbol}: {e}")
            return False
    
    def set_margin_type(self, symbol: str, margin_type: str = "CROSSED") -> bool:
        """Set margin type (CROSSED or ISOLATED)"""
        try:
            self.client.futures_change_margin_type(symbol=symbol, marginType=margin_type)
            logger.info(f"Set margin type for {symbol} to {margin_type}")
            return True
        except BinanceAPIException as e:
            if "No need to change margin type" in str(e):
                return True
            logger.error(f"Error setting margin type for {symbol}: {e}")
            return False
    
    def place_market_order(
        self,
        symbol: str,
        side: str,  # BUY or SELL
        quantity: float,
        reduce_only: bool = False
    ) -> Optional[Dict]:
        """Place a market order"""
        try:
            params = {
                'symbol': symbol,
                'side': side,
                'type': 'MARKET',
                'quantity': quantity,
            }
            
            if reduce_only:
                params['reduceOnly'] = True
            
            order = self.client.futures_create_order(**params)
            logger.info(f"Market order placed: {side} {quantity} {symbol}")
            return order
        except BinanceAPIException as e:
            logger.error(f"Error placing market order: {e}")
            raise
    
    def place_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: float,
        price: float,
        reduce_only: bool = False,
        time_in_force: str = "GTC",
        post_only: bool = False
    ) -> Optional[Dict]:
        """Place a limit order. If post_only=True, uses GTX to ensure maker fee."""
        try:
            # v3.1.0: GTX = post-only, guarantees maker fee (0.02% vs 0.04% taker)
            tif = "GTX" if post_only else time_in_force
            
            params = {
                'symbol': symbol,
                'side': side,
                'type': 'LIMIT',
                'quantity': quantity,
                'price': price,
                'timeInForce': tif,
            }
            
            if reduce_only:
                params['reduceOnly'] = True
            
            order = self.client.futures_create_order(**params)
            fee_type = "MAKER(GTX)" if post_only else tif
            logger.info(f"Limit order placed [{fee_type}]: {side} {quantity} {symbol} @ {price}")
            return order
        except BinanceAPIException as e:
            # If post-only rejected (would take liquidity), fall back to GTC.
            if post_only and self._is_post_only_rejection(e):
                logger.warning(
                    f"Post-only rejected for {symbol} (code={getattr(e, 'code', 'n/a')}), "
                    "retrying with GTC"
                )
                return self.place_limit_order(symbol, side, quantity, price, reduce_only, 'GTC', False)
            logger.error(f"Error placing limit order: {e}")
            raise
    
    def place_stop_loss(
        self,
        symbol: str,
        side: str,  # SELL for long positions, BUY for short
        quantity: float,
        stop_price: float
    ) -> Optional[Dict]:
        """Place a stop-loss order using quantity-based reduceOnly (most reliable)"""
        try:
            order = self.client.futures_create_order(
                symbol=symbol,
                side=side,
                type='STOP_MARKET',
                quantity=quantity,
                stopPrice=stop_price,
                reduceOnly=True,
                workingType='MARK_PRICE'
            )
            logger.info(f"Stop-loss placed: {side} {symbol} @ {stop_price} qty={quantity} (reduceOnly)")
            return order
        except BinanceAPIException as e:
            # Fallback to closePosition if quantity-based fails
            if 'reduceOnly' in str(e) or 'quantity' in str(e).lower() or 'notional' in str(e).lower():
                logger.warning(f"reduceOnly SL failed for {symbol}, trying closePosition")
                try:
                    order = self.client.futures_create_order(
                        symbol=symbol,
                        side=side,
                        type='STOP_MARKET',
                        stopPrice=stop_price,
                        closePosition=True,
                        workingType='MARK_PRICE',
                        priceProtect=True
                    )
                    logger.info(f"Stop-loss placed: {side} {symbol} @ {stop_price} (closePosition fallback)")
                    return order
                except Exception as e2:
                    logger.error(f"Both SL methods failed for {symbol}: {e2}")
                    raise
            logger.error(f"Error placing stop-loss: {e}")
            raise
    
    def place_take_profit(
        self,
        symbol: str,
        side: str,
        quantity: float,
        take_profit_price: float
    ) -> Optional[Dict]:
        """Place a take-profit order using quantity-based reduceOnly (most reliable)"""
        try:
            order = self.client.futures_create_order(
                symbol=symbol,
                side=side,
                type='TAKE_PROFIT_MARKET',
                quantity=quantity,
                stopPrice=take_profit_price,
                reduceOnly=True,
                workingType='MARK_PRICE'
            )
            logger.info(f"Take-profit placed: {side} {symbol} @ {take_profit_price} qty={quantity} (reduceOnly)")
            return order
        except BinanceAPIException as e:
            # Fallback to closePosition if quantity-based fails
            if 'reduceOnly' in str(e) or 'quantity' in str(e).lower() or 'notional' in str(e).lower():
                logger.warning(f"reduceOnly TP failed for {symbol}, trying closePosition")
                try:
                    order = self.client.futures_create_order(
                        symbol=symbol,
                        side=side,
                        type='TAKE_PROFIT_MARKET',
                        stopPrice=take_profit_price,
                        closePosition=True,
                        workingType='MARK_PRICE',
                        priceProtect=True
                    )
                    logger.info(f"Take-profit placed: {side} {symbol} @ {take_profit_price} (closePosition fallback)")
                    return order
                except Exception as e2:
                    logger.error(f"Both TP methods failed for {symbol}: {e2}")
                    raise
            logger.error(f"Error placing take-profit: {e}")
            raise
    
    def cancel_order(self, symbol: str, order_id: int, is_algo: bool = False) -> bool:
        """Cancel a specific order (regular or algo)"""
        try:
            if is_algo:
                return self.cancel_algo_order(symbol, order_id)
            self.client.futures_cancel_order(symbol=symbol, orderId=order_id)
            logger.info(f"Order {order_id} cancelled for {symbol}")
            return True
        except BinanceAPIException as e:
            # If regular cancel fails, try as algo order
            if 'Unknown order' in str(e) or '-2011' in str(e):
                logger.debug(f"Regular cancel failed for {order_id}, trying algo cancel")
                return self.cancel_algo_order(symbol, order_id)
            logger.error(f"Error cancelling order: {e}")
            return False
    
    def cancel_all_orders(self, symbol: str) -> bool:
        """Cancel all open orders for a symbol (regular + algo)"""
        success = True
        try:
            self.client.futures_cancel_all_open_orders(symbol=symbol)
            logger.info(f"All regular orders cancelled for {symbol}")
        except BinanceAPIException as e:
            logger.error(f"Error cancelling regular orders: {e}")
            success = False
        
        # Also cancel algo/conditional orders
        try:
            algo_orders = self.get_algo_orders(symbol=symbol)
            for o in algo_orders:
                algo_id = o.get('algoId')
                if algo_id:
                    self.cancel_algo_order(symbol, algo_id)
        except Exception as e:
            logger.error(f"Error cancelling algo orders for {symbol}: {e}")
            success = False
        
        return success
    
    def get_open_orders(self, symbol: Optional[str] = None, include_algo: bool = True) -> List[Dict]:
        """Get all open orders including conditional/algo orders (SL/TP)"""
        all_orders = []
        
        try:
            if symbol:
                orders = self.client.futures_get_open_orders(symbol=symbol)
            else:
                orders = self.client.futures_get_open_orders()
            all_orders.extend(orders)
        except BinanceAPIException as e:
            logger.error(f"Error getting regular orders: {e}")
        
        if include_algo:
            try:
                algo_orders = self.get_algo_orders(symbol=symbol)
                all_orders.extend(algo_orders)
            except Exception as e:
                logger.error(f"Error getting algo orders: {e}")
        
        return all_orders
    
    def get_algo_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        """Get conditional/algo orders from Binance algo orders system"""
        import hmac
        import hashlib
        import requests
        
        try:
            base_url = "https://fapi.binance.com"
            # Use client's timestamp offset for correct server time
            timestamp = int(time.time() * 1000) + getattr(self.client, 'timestamp_offset', 0)
            
            if symbol:
                query_string = f"symbol={symbol}&timestamp={timestamp}"
            else:
                query_string = f"timestamp={timestamp}"
            
            signature = hmac.new(self.api_secret.encode(), query_string.encode(), hashlib.sha256).hexdigest()
            headers = {'X-MBX-APIKEY': self.api_key}
            url = f"{base_url}/fapi/v1/openAlgoOrders?{query_string}&signature={signature}"
            
            response = requests.get(url, headers=headers, timeout=10)
            data = response.json()
            
            # Handle both list and dict (error) responses
            if isinstance(data, dict) and 'orders' in data:
                algo_orders = data['orders']
            elif isinstance(data, list):
                algo_orders = data
            else:
                if isinstance(data, dict) and 'code' in data:
                    logger.debug(f"Algo orders response: {data}")
                return []
            
            normalized = []
            for o in algo_orders:
                normalized.append({
                    'orderId': o.get('algoId'),
                    'algoId': o.get('algoId'),
                    'symbol': o.get('symbol'),
                    'type': o.get('orderType'),
                    'side': o.get('side'),
                    'stopPrice': o.get('triggerPrice'),
                    'origQty': o.get('quantity'),
                    'status': o.get('algoStatus'),
                    'isAlgoOrder': True,
                })
            return normalized
        except Exception as e:
            logger.error(f"Error fetching algo orders: {e}")
            return []
    
    def cancel_algo_order(self, symbol: str, algo_id: int) -> bool:
        """Cancel a specific algo/conditional order"""
        import hmac
        import hashlib
        import requests
        
        try:
            base_url = "https://fapi.binance.com"
            timestamp = int(time.time() * 1000) + getattr(self.client, 'timestamp_offset', 0)
            query_string = f"symbol={symbol}&algoId={algo_id}&timestamp={timestamp}"
            signature = hmac.new(self.api_secret.encode(), query_string.encode(), hashlib.sha256).hexdigest()
            headers = {'X-MBX-APIKEY': self.api_key}
            url = f"{base_url}/fapi/v1/algoOrder?{query_string}&signature={signature}"
            
            response = requests.delete(url, headers=headers, timeout=10)
            if response.status_code == 200:
                logger.info(f"Algo order {algo_id} cancelled for {symbol}")
                return True
            else:
                logger.warning(f"Algo cancel response {response.status_code}: {response.text}")
                return False
        except Exception as e:
            logger.error(f"Error canceling algo order: {e}")
            return False
    
    # =========================================================================
    # UTILITY METHODS
    # =========================================================================
    
    def get_exchange_info(self, symbol: str = None) -> Dict:
        """Get exchange info (cached for 1 hour)"""
        current_time = time.time()
        
        if self._exchange_info is None or (current_time - self._exchange_info_time) > 3600:
            self._exchange_info = self.client.futures_exchange_info()
            self._exchange_info_time = current_time
        
        if symbol:
            for s in self._exchange_info.get('symbols', []):
                if s['symbol'] == symbol:
                    return s
            return {}
        
        return self._exchange_info
    
    def get_symbol_precision(self, symbol: str) -> Dict[str, int]:
        """Get price and quantity precision for a symbol"""
        info = self.get_exchange_info(symbol)
        
        price_precision = 2
        qty_precision = 3
        
        for f in info.get('filters', []):
            if f['filterType'] == 'PRICE_FILTER':
                tick_size = f['tickSize'].rstrip('0')
                if '.' in tick_size:
                    price_precision = len(tick_size.split('.')[-1])
                else:
                    price_precision = 0
            elif f['filterType'] == 'LOT_SIZE':
                step_size = f['stepSize'].rstrip('0')
                if '.' in step_size:
                    qty_precision = len(step_size.split('.')[-1])
                else:
                    qty_precision = 0  # Whole numbers only (DOGE, SHIB)
        
        return {
            'price_precision': price_precision,
            'qty_precision': qty_precision,
        }
    
    def round_price(self, symbol: str, price: float) -> float:
        """Round price to valid precision"""
        precision = self.get_symbol_precision(symbol)
        return round(price, precision['price_precision'])
    
    def round_quantity(self, symbol: str, quantity: float) -> float:
        """Round quantity to valid precision"""
        precision = self.get_symbol_precision(symbol)
        return round(quantity, precision['qty_precision'])
    
    def test_connection(self) -> bool:
        """Test API connection"""
        try:
            self.client.futures_ping()
            logger.info("Binance connection test successful")
            return True
        except Exception as e:
            logger.error(f"Binance connection test failed: {e}")
            return False
