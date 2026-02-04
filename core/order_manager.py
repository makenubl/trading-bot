"""
Order Manager - Handles order execution and management
"""
from typing import Optional, Dict
from datetime import datetime

from core import BinanceExchange
from strategies import TradingSignal, SignalType
from risk import RiskManager
from config import settings, pairs
from utils.logger import get_logger

logger = get_logger(__name__)


class OrderManager:
    """Manages order execution, modification, and tracking"""
    
    def __init__(self, exchange: BinanceExchange, risk_manager: RiskManager):
        self.exchange = exchange
        self.risk_manager = risk_manager
        self.pending_orders: Dict[str, dict] = {}
    
    def execute_signal(self, signal: TradingSignal) -> Optional[dict]:
        """
        Execute a trading signal
        
        Args:
            signal: TradingSignal to execute
        
        Returns:
            Order result dict or None if execution failed
        """
        symbol = signal.symbol
        
        # Check if we can open position
        can_open, reason = self.risk_manager.can_open_position(symbol)
        if not can_open:
            logger.warning(f"Cannot open position for {symbol}: {reason}")
            return None
        
        # Get pair config
        pair_config = pairs.get_pair_config(symbol)
        leverage = pair_config.get('leverage', settings.LEVERAGE)
        
        # Set leverage
        self.exchange.set_leverage(symbol, leverage)
        self.exchange.set_margin_type(symbol, "CROSSED")
        
        # Calculate position size
        position_info = self.risk_manager.calculate_position_size(signal, leverage)
        quantity = position_info['quantity']
        
        # Round to valid precision
        quantity = self.exchange.round_quantity(symbol, quantity)
        
        # Validate minimum notional
        notional = quantity * signal.entry_price
        if notional < pair_config.get('min_notional', 10):
            logger.warning(f"Order notional ${notional:.2f} below minimum for {symbol}")
            return None
        
        # Determine order side
        if signal.signal_type == SignalType.LONG:
            side = "BUY"
            sl_side = "SELL"
        else:
            side = "SELL"
            sl_side = "BUY"
        
        try:
            # Place entry order
            logger.info(f"Executing {signal.signal_type.name} for {symbol}: {quantity} @ market")
            
            if settings.USE_MARKET_ORDERS:
                entry_order = self.exchange.place_market_order(
                    symbol=symbol,
                    side=side,
                    quantity=quantity
                )
            else:
                # Use limit order slightly above/below market
                price = signal.entry_price
                if signal.signal_type == SignalType.LONG:
                    price = price * (1 + settings.LIMIT_ORDER_OFFSET_PCT / 100)
                else:
                    price = price * (1 - settings.LIMIT_ORDER_OFFSET_PCT / 100)
                price = self.exchange.round_price(symbol, price)
                
                entry_order = self.exchange.place_limit_order(
                    symbol=symbol,
                    side=side,
                    quantity=quantity,
                    price=price
                )
            
            if not entry_order:
                logger.error(f"Failed to place entry order for {symbol}")
                return None
            
            # Get actual fill price
            fill_price = float(entry_order.get('avgPrice', signal.entry_price))
            if fill_price == 0:
                fill_price = signal.entry_price
            
            # Calculate stop loss and take profit based on fill price
            stop_loss = self.exchange.round_price(symbol, signal.stop_loss)
            take_profit = self.exchange.round_price(symbol, signal.take_profit)
            
            # Place stop loss order
            try:
                sl_order = self.exchange.place_stop_loss(
                    symbol=symbol,
                    side=sl_side,
                    quantity=quantity,
                    stop_price=stop_loss
                )
                logger.info(f"Stop loss placed for {symbol} @ {stop_loss}")
            except Exception as e:
                logger.error(f"Failed to place stop loss for {symbol}: {e}")
                sl_order = None
            
            # Place take profit order
            try:
                tp_order = self.exchange.place_take_profit(
                    symbol=symbol,
                    side=sl_side,
                    quantity=quantity,
                    take_profit_price=take_profit
                )
                logger.info(f"Take profit placed for {symbol} @ {take_profit}")
            except Exception as e:
                logger.error(f"Failed to place take profit for {symbol}: {e}")
                tp_order = None
            
            # Register position with risk manager
            margin_used = (quantity * fill_price) / leverage
            self.risk_manager.register_position(
                symbol=symbol,
                side='LONG' if signal.signal_type == SignalType.LONG else 'SHORT',
                quantity=quantity,
                entry_price=fill_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                margin_used=margin_used
            )
            
            result = {
                'symbol': symbol,
                'side': side,
                'quantity': quantity,
                'entry_price': fill_price,
                'stop_loss': stop_loss,
                'take_profit': take_profit,
                'leverage': leverage,
                'margin_used': margin_used,
                'entry_order_id': entry_order.get('orderId'),
                'sl_order_id': sl_order.get('orderId') if sl_order else None,
                'tp_order_id': tp_order.get('orderId') if tp_order else None,
                'executed_at': datetime.now().isoformat(),
            }
            
            logger.info(
                f"Position opened: {signal.signal_type.name} {quantity} {symbol} @ {fill_price} | "
                f"SL: {stop_loss} | TP: {take_profit}"
            )
            
            return result
            
        except Exception as e:
            logger.error(f"Error executing signal for {symbol}: {e}")
            return None
    
    def close_position(self, symbol: str, reason: str = "manual") -> Optional[dict]:
        """
        Close an open position
        
        Args:
            symbol: Trading pair symbol
            reason: Reason for closing
        
        Returns:
            Close order result or None
        """
        position = self.risk_manager.get_position(symbol)
        if not position:
            logger.warning(f"No open position found for {symbol}")
            return None
        
        try:
            # Cancel existing orders
            self.exchange.cancel_all_orders(symbol)
            
            # Determine close side
            close_side = "SELL" if position['side'] == 'LONG' else "BUY"
            
            # Place close order
            close_order = self.exchange.place_market_order(
                symbol=symbol,
                side=close_side,
                quantity=position['quantity'],
                reduce_only=True
            )
            
            if not close_order:
                logger.error(f"Failed to close position for {symbol}")
                return None
            
            # Get exit price
            exit_price = float(close_order.get('avgPrice', 0))
            if exit_price == 0:
                exit_price = self.exchange.get_current_price(symbol)
            
            # Calculate PnL
            if position['side'] == 'LONG':
                pnl = (exit_price - position['entry_price']) * position['quantity']
            else:
                pnl = (position['entry_price'] - exit_price) * position['quantity']
            
            # Update risk manager
            self.risk_manager.close_position(symbol, exit_price, pnl)
            
            logger.info(f"Position closed for {symbol}: PnL ${pnl:.2f} ({reason})")
            
            return {
                'symbol': symbol,
                'exit_price': exit_price,
                'pnl': pnl,
                'reason': reason,
            }
            
        except Exception as e:
            logger.error(f"Error closing position for {symbol}: {e}")
            return None
    
    def update_stop_loss(self, symbol: str, new_stop: float) -> bool:
        """
        Update stop loss for a position (trailing stop)
        
        Args:
            symbol: Trading pair symbol
            new_stop: New stop loss price
        
        Returns:
            True if successful
        """
        position = self.risk_manager.get_position(symbol)
        if not position:
            return False
        
        try:
            # Cancel existing stop loss
            orders = self.exchange.get_open_orders(symbol)
            for order in orders:
                if order.get('type') == 'STOP_MARKET':
                    self.exchange.cancel_order(symbol, order['orderId'])
            
            # Place new stop loss
            close_side = "SELL" if position['side'] == 'LONG' else "BUY"
            new_stop = self.exchange.round_price(symbol, new_stop)
            
            self.exchange.place_stop_loss(
                symbol=symbol,
                side=close_side,
                quantity=position['quantity'],
                stop_price=new_stop
            )
            
            # Update risk manager
            self.risk_manager.update_position_stops(symbol, new_stop)
            
            logger.info(f"Stop loss updated for {symbol}: {new_stop}")
            return True
            
        except Exception as e:
            logger.error(f"Error updating stop loss for {symbol}: {e}")
            return False
    
    def check_and_update_trailing_stops(self):
        """Check all positions and update trailing stops if needed"""
        for symbol, position in self.risk_manager.open_positions.items():
            try:
                current_price = self.exchange.get_current_price(symbol)
                entry_price = position['entry_price']
                current_stop = position['stop_loss']
                side = position['side']
                
                # Check if trailing stop should be updated
                if settings.TRAILING_STOP_ENABLED:
                    if side == 'LONG':
                        profit_pct = ((current_price - entry_price) / entry_price) * 100
                        if profit_pct >= settings.TRAILING_STOP_ACTIVATION_PCT:
                            # Trail stop up
                            new_stop = current_price * (1 - settings.TRAILING_STOP_CALLBACK_PCT / 100)
                            if new_stop > current_stop:
                                self.update_stop_loss(symbol, new_stop)
                    
                    else:  # SHORT
                        profit_pct = ((entry_price - current_price) / entry_price) * 100
                        if profit_pct >= settings.TRAILING_STOP_ACTIVATION_PCT:
                            # Trail stop down
                            new_stop = current_price * (1 + settings.TRAILING_STOP_CALLBACK_PCT / 100)
                            if new_stop < current_stop:
                                self.update_stop_loss(symbol, new_stop)
                                
            except Exception as e:
                logger.error(f"Error checking trailing stop for {symbol}: {e}")
    
    def sync_positions(self):
        """Sync positions with exchange"""
        try:
            exchange_positions = self.exchange.get_positions()
            
            # Check for positions closed on exchange but not in our records
            tracked_symbols = set(self.risk_manager.open_positions.keys())
            exchange_symbols = {p['symbol'] for p in exchange_positions}
            
            # Positions that were closed externally (SL/TP hit)
            closed_externally = tracked_symbols - exchange_symbols
            for symbol in closed_externally:
                logger.info(f"Position {symbol} was closed externally (SL/TP hit)")
                position = self.risk_manager.open_positions.get(symbol)
                if position:
                    # Get approximate exit price
                    try:
                        exit_price = self.exchange.get_current_price(symbol)
                        if position['side'] == 'LONG':
                            pnl = (exit_price - position['entry_price']) * position['quantity']
                        else:
                            pnl = (position['entry_price'] - exit_price) * position['quantity']
                        self.risk_manager.close_position(symbol, exit_price, pnl)
                    except:
                        self.risk_manager.open_positions.pop(symbol, None)
            
            return True
            
        except Exception as e:
            logger.error(f"Error syncing positions: {e}")
            return False
