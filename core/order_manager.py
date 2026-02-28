"""
Order Manager - Handles order execution and management
"""
import math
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
        self.regime_detector = None  # Set via set_regime_detector()
    
    def set_regime_detector(self, regime_detector):
        """Set regime detector for direction gating"""
        self.regime_detector = regime_detector

    def _check_directional_conviction(self, signal_direction: str, signal_strength: float) -> tuple[bool, str]:
        """
        Check if we should allow this trade based on directional conviction.

        Market moves in ONE direction at a time. This prevents taking simultaneous
        LONG + SHORT positions that hedge each other out.

        Logic:
        1. Check all existing open positions
        2. If we have positions in one direction → only allow that direction
        3. If we have no positions → use market direction (BTC 4h trend) to decide
        4. Strong opposing signals (>= 0.70) can override if no positions exist yet

        Returns:
            (allowed: bool, reason: str)
        """
        # Get all open positions
        all_positions = self.risk_manager.get_all_positions()

        if not all_positions:
            # No positions open → use market direction as guide
            # Try to detect BTC market direction
            try:
                btc_df = self.exchange.get_klines('BTCUSDT', '4h', limit=50)
                if btc_df is not None and len(btc_df) >= 20:
                    close_prices = btc_df['close'].tolist()
                    current_price = close_prices[-1]

                    # Calculate EMAs
                    def calc_ema(prices, period):
                        if len(prices) < period:
                            return sum(prices) / len(prices)
                        multiplier = 2 / (period + 1)
                        ema = sum(prices[:period]) / period
                        for price in prices[period:]:
                            ema = (price * multiplier) + (ema * (1 - multiplier))
                        return ema

                    ema50 = calc_ema(close_prices, min(50, len(close_prices)))
                    ema200 = calc_ema(close_prices, min(200, len(close_prices))) if len(close_prices) >= 20 else ema50

                    # Determine market direction
                    if ema50 > ema200 and current_price > ema50:
                        market_direction = 'BULLISH'
                    elif ema50 < ema200 and current_price < ema50:
                        market_direction = 'BEARISH'
                    else:
                        market_direction = 'NEUTRAL'

                    # Allow trade if it aligns with market, or if signal is very strong
                    if market_direction == 'NEUTRAL' or signal_strength >= 0.70:
                        logger.info(f"✅ No positions open, market {market_direction} → allowing {signal_direction} (strength {signal_strength:.0%})")
                        return True, f"No positions, market {market_direction}, allowing {signal_direction}"

                    aligned = (market_direction == 'BULLISH' and signal_direction == 'LONG') or \
                             (market_direction == 'BEARISH' and signal_direction == 'SHORT')

                    if aligned:
                        logger.info(f"✅ No positions, market {market_direction} → {signal_direction} ALIGNED")
                        return True, f"Market {market_direction} aligns with {signal_direction}"
                    else:
                        logger.info(f"⚠️  No positions, but market {market_direction} opposes {signal_direction} (strength {signal_strength:.0%})")
                        if signal_strength < 0.65:
                            return False, f"Market {market_direction} opposes {signal_direction}, signal too weak ({signal_strength:.0%} < 65%)"
                        else:
                            logger.info(f"   Strong signal ({signal_strength:.0%}) → allowing counter-trend trade")
                            return True, f"Strong signal ({signal_strength:.0%}) overrides market direction"

            except Exception as e:
                logger.debug(f"Could not check market direction: {e}")
                # If we can't check market direction and no positions, allow trade
                return True, "No positions, market direction unknown, allowing trade"

            # Fallback: allow if no positions and couldn't determine market direction
            return True, "No positions open, allowing trade"

        # We have open positions → check their direction
        position_directions = set()
        long_count = 0
        short_count = 0

        for pos in all_positions:
            side = pos.get('side', '')
            if side == 'LONG':
                position_directions.add('LONG')
                long_count += 1
            elif side == 'SHORT':
                position_directions.add('SHORT')
                short_count += 1

        # If all positions are in one direction, only allow that direction
        if len(position_directions) == 1:
            existing_direction = list(position_directions)[0]

            if signal_direction == existing_direction:
                logger.info(f"✅ All {long_count + short_count} positions are {existing_direction} → allowing {signal_direction}")
                return True, f"Aligned with existing {existing_direction} positions"
            else:
                logger.warning(f"🚫 All {long_count + short_count} positions are {existing_direction}, blocking opposing {signal_direction}")
                logger.warning(f"   Reason: Market moves in ONE direction - avoid hedging LONG vs SHORT")
                return False, f"All positions are {existing_direction}, blocking opposing {signal_direction} to prevent hedging"

        # Mixed directions (should be rare with this system)
        logger.warning(f"⚠️  MIXED positions detected: {long_count} LONG, {short_count} SHORT")
        logger.warning(f"   This shouldn't happen with directional conviction enabled!")
        logger.warning(f"   Allowing {signal_direction} but consider closing opposing positions")
        return True, f"Mixed positions detected ({long_count}L/{short_count}S), allowing {signal_direction}"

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

        # ═══════════════════════════════════════════════════════════════════════
        # DIRECTIONAL CONVICTION CHECK — CRITICAL FOR PROFITABILITY
        # Market moves in ONE direction at a time. Taking simultaneous LONG + SHORT
        # creates hedging effect where profits cancel out losses.
        # Solution: Only allow positions in ONE direction per market cycle.
        # ═══════════════════════════════════════════════════════════════════════
        if getattr(settings, 'DIRECTIONAL_CONVICTION_ENABLED', True):
            signal_direction = "LONG" if signal.signal_type == SignalType.LONG else "SHORT"
            allowed, conviction_reason = self._check_directional_conviction(signal_direction, signal.strength)
            if not allowed:
                logger.warning(f"🚫 DIRECTIONAL CONVICTION blocked {signal_direction} on {symbol}")
                logger.warning(f"   {conviction_reason}")
                return None

        # Regime direction gate — block trades that conflict with current regime
        if self.regime_detector and getattr(settings, 'REGIME_DETECTION_ENABLED', False):
            direction = "LONG" if signal.signal_type == SignalType.LONG else "SHORT"
            allowed, regime_reason = self.regime_detector.should_allow_trade(direction)
            if not allowed:
                logger.info(f"Regime blocked {direction} on {symbol}: {regime_reason}")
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
        
        # Apply regime-based position size adjustment
        if self.regime_detector and getattr(settings, 'REGIME_DETECTION_ENABLED', False):
            regime_multiplier = self.regime_detector.get_position_size_multiplier()
            if regime_multiplier < 1.0:
                quantity *= regime_multiplier
                logger.info(f"{symbol}: Regime size adj {regime_multiplier:.0%} → qty={quantity}")
        
        # Get actual precision from exchange (not hardcoded config)
        symbol_precision = self.exchange.get_symbol_precision(symbol)
        qty_precision = symbol_precision['qty_precision']
        
        # Round to valid precision
        quantity = round(quantity, qty_precision)
        
        # Get minimum quantity step from precision
        min_qty_step = 10 ** (-qty_precision)  # e.g., 0.001 for precision 3
        if qty_precision == 0:
            min_qty_step = 1  # For coins like DOGE that trade in whole numbers
        
        logger.info(f"{symbol}: qty_precision={qty_precision}, min_qty_step={min_qty_step}")
        
        # Calculate minimum tradeable notional based on precision
        min_tradeable_notional = min_qty_step * signal.entry_price
        min_margin_needed = min_tradeable_notional / leverage
        
        # Check if we can afford the minimum trade
        available_balance = self.risk_manager.current_capital
        if min_margin_needed > available_balance * 0.95:
            logger.warning(f"Cannot afford {symbol}: min margin ${min_margin_needed:.2f} > balance ${available_balance:.2f}")
            return None
        
        # Validate minimum notional - Binance requires $20 minimum ($100 for BTC)
        notional = quantity * signal.entry_price
        min_notional = pair_config.get('min_notional', 20)
        
        if notional < min_notional:
            # Calculate minimum quantity needed for $5 notional
            min_qty_for_notional = min_notional / signal.entry_price
            # Round up to the precision step
            if qty_precision == 0:
                quantity = math.ceil(min_qty_for_notional)
            else:
                quantity = math.ceil(min_qty_for_notional * (10 ** qty_precision)) / (10 ** qty_precision)
            notional = quantity * signal.entry_price
            logger.info(f"Using min notional qty: {quantity} (${notional:.2f}) for {symbol}")
        
        # Refresh balance and check if we can afford this position
        try:
            available_balance = self.exchange.get_usdt_balance()
        except:
            pass  # Use previous balance if refresh fails
        margin_required = notional / leverage
        if margin_required > available_balance * 0.95:
            logger.warning(f"Cannot afford {symbol}: need ${margin_required:.2f} margin, have ${available_balance:.2f}")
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
            import time
            
            if settings.USE_MARKET_ORDERS:
                logger.info(f"Executing {signal.signal_type.name} for {symbol}: {quantity} @ market")
                entry_order = self.exchange.place_market_order(
                    symbol=symbol,
                    side=side,
                    quantity=quantity
                )
            else:
                # CONFIRMATION ENTRY: Use limit order in signal direction
                # This requires price to move in our favor before filling (avoids stop hunts)
                price = signal.entry_price
                offset_pct = getattr(settings, 'LIMIT_ORDER_OFFSET_PCT', 0.15) / 100
                
                if signal.signal_type == SignalType.LONG:
                    # For LONG: place limit ABOVE current price (buy only if price rises)
                    price = price * (1 + offset_pct)
                else:
                    # For SHORT: place limit BELOW current price (sell only if price drops)
                    price = price * (1 - offset_pct)
                price = self.exchange.round_price(symbol, price)
                
                # v3.1.0: Use post-only (GTX) for maker fees when enabled
                use_post_only = getattr(settings, 'USE_POST_ONLY_ORDERS', False)
                fee_label = "MAKER" if use_post_only else "TAKER"
                logger.info(f"CONFIRMATION ENTRY [{fee_label}] {signal.signal_type.name} for {symbol}: {quantity} @ {price}")
                
                entry_order = self.exchange.place_limit_order(
                    symbol=symbol,
                    side=side,
                    quantity=quantity,
                    price=price,
                    post_only=use_post_only
                )
                
                # Wait for confirmation fill with timeout
                if entry_order:
                    order_id = entry_order.get('orderId')
                    timeout_seconds = getattr(settings, 'CONFIRMATION_TIMEOUT_SECONDS', 300)
                    start_time = time.time()
                    filled = False
                    
                    while time.time() - start_time < timeout_seconds:
                        try:
                            order_status = self.exchange.client.futures_get_order(symbol=symbol, orderId=order_id)
                            status = order_status.get('status', '')
                            
                            if status == 'FILLED':
                                filled = True
                                entry_order = order_status
                                logger.info(f"CONFIRMATION FILLED: {symbol} @ {order_status.get('avgPrice')}")
                                break
                            elif status in ['CANCELED', 'EXPIRED', 'REJECTED']:
                                logger.warning(f"Order {status} for {symbol}")
                                return None
                        except Exception as e:
                            logger.warning(f"Error checking order status: {e}")
                        
                        time.sleep(10)  # Check every 10 seconds
                    
                    if not filled:
                        # Cancel unfilled order - no confirmation = no entry
                        logger.info(f"CONFIRMATION TIMEOUT: Canceling unfilled order for {symbol}")
                        try:
                            self.exchange.client.futures_cancel_order(symbol=symbol, orderId=order_id)
                        except:
                            pass
                        return None
            
            if not entry_order:
                logger.error(f"Failed to place entry order for {symbol}")
                return None
            
            # Get actual fill price - market orders may not have avgPrice immediately
            fill_price = float(entry_order.get('avgPrice', 0))
            if fill_price == 0:
                # Wait a moment for order to fill and fetch actual fill price
                time.sleep(0.5)
                try:
                    # Get the order status to get actual fill price
                    order_id = entry_order.get('orderId')
                    order_status = self.exchange.client.futures_get_order(symbol=symbol, orderId=order_id)
                    fill_price = float(order_status.get('avgPrice', 0))
                except:
                    pass
                
                # If still 0, use current market price
                if fill_price == 0:
                    fill_price = self.exchange.get_current_price(symbol)
                    logger.warning(f"Using current price for {symbol}: {fill_price}")
            # Validate fill_price is reasonable
            if fill_price <= 0:
                logger.error(f"Invalid fill price for {symbol}: {fill_price}, using signal entry price")
                fill_price = signal.entry_price
            
            # Calculate stop loss and take profit based on fill price
            stop_loss = self.exchange.round_price(symbol, signal.stop_loss)
            take_profit = self.exchange.round_price(symbol, signal.take_profit)
            
            # SAFETY: Validate SL/TP are reasonable, recalculate from fill_price if not
            if stop_loss <= 0 or take_profit <= 0:
                logger.warning(f"Invalid SL ({stop_loss}) or TP ({take_profit}) for {symbol}, recalculating from fill price")
                sl_pct = settings.DEFAULT_STOP_LOSS_PCT / 100
                tp_pct = settings.DEFAULT_TAKE_PROFIT_PCT / 100
                if signal.signal_type == SignalType.LONG:
                    stop_loss = self.exchange.round_price(symbol, fill_price * (1 - sl_pct))
                    take_profit = self.exchange.round_price(symbol, fill_price * (1 + tp_pct))
                else:  # SHORT
                    stop_loss = self.exchange.round_price(symbol, fill_price * (1 + sl_pct))
                    take_profit = self.exchange.round_price(symbol, fill_price * (1 - tp_pct))
                logger.info(f"Recalculated SL: {stop_loss}, TP: {take_profit}")
            
            # Final validation - SL/TP must be valid prices
            if stop_loss <= 0 or take_profit <= 0:
                logger.error(f"CRITICAL: Cannot calculate valid SL/TP for {symbol}! Aborting trade.")
                close_side = "SELL" if signal.signal_type == SignalType.LONG else "BUY"
                self.exchange.place_market_order(symbol, close_side, quantity, reduce_only=True)
                return None
            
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
            
            # SAFETY CHECK: If both SL and TP failed, close the position immediately
            if sl_order is None and tp_order is None:
                logger.error(f"CRITICAL: Both SL and TP failed for {symbol}! Closing position immediately.")
                try:
                    close_side = "SELL" if signal.signal_type == SignalType.LONG else "BUY"
                    self.exchange.place_market_order(symbol, close_side, quantity, reduce_only=True)
                    logger.warning(f"Position closed due to SL/TP failure for {symbol}")
                    return None
                except Exception as close_error:
                    logger.error(f"Failed to close unprotected position {symbol}: {close_error}")
            elif sl_order is None:
                logger.warning(f"WARNING: Position {symbol} has NO STOP LOSS - only TP at {take_profit}")
            elif tp_order is None:
                logger.warning(f"WARNING: Position {symbol} has NO TAKE PROFIT - only SL at {stop_loss}")
            
            # Register position with risk manager
            margin_used = (quantity * fill_price) / leverage
            
            # v4.0.0: Extract multi-level exit targets from signal
            take_profit_2 = getattr(signal, 'take_profit_2', 0.0)
            trailing_activation = getattr(signal, 'trailing_activation', 0.0)
            if take_profit_2:
                take_profit_2 = self.exchange.round_price(symbol, take_profit_2)
            if trailing_activation:
                trailing_activation = self.exchange.round_price(symbol, trailing_activation)
            
            self.risk_manager.register_position(
                symbol=symbol,
                side='LONG' if signal.signal_type == SignalType.LONG else 'SHORT',
                quantity=quantity,
                entry_price=fill_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                margin_used=margin_used,
                take_profit_2=take_profit_2,
                trailing_activation=trailing_activation,
            )
            
            result = {
                'symbol': symbol,
                'side': side,
                'quantity': quantity,
                'entry_price': fill_price,
                'stop_loss': stop_loss,
                'take_profit': take_profit,
                'take_profit_2': take_profit_2,
                'trailing_activation': trailing_activation,
                'leverage': leverage,
                'margin_used': margin_used,
                'entry_order_id': entry_order.get('orderId'),
                'sl_order_id': sl_order.get('orderId') if sl_order else None,
                'tp_order_id': tp_order.get('orderId') if tp_order else None,
                'executed_at': datetime.now().isoformat(),
            }
            
            tp2_info = f" | TP1(partial): {take_profit_2}" if take_profit_2 else ""
            logger.info(
                f"Position opened: {signal.signal_type.name} {quantity} {symbol} @ {fill_price} | "
                f"SL: {stop_loss} | TP: {take_profit}{tp2_info}"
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
        """Check all positions and update trailing stops if needed.
        v4.0.0: Uses per-signal trailing_activation if available."""
        for symbol, position in self.risk_manager.open_positions.items():
            try:
                current_price = self.exchange.get_current_price(symbol)
                entry_price = position['entry_price']
                current_stop = position['stop_loss']
                side = position['side']
                
                # Check if trailing stop should be updated
                if settings.TRAILING_STOP_ENABLED:
                    # v4.0.0: Use per-signal trailing activation price if set
                    trailing_activation_price = position.get('trailing_activation', 0.0)
                    
                    if side == 'LONG':
                        if trailing_activation_price and trailing_activation_price > 0:
                            # Activate trailing when price reaches the signal's target
                            should_trail = current_price >= trailing_activation_price
                        else:
                            # Fallback to percentage-based activation
                            profit_pct = ((current_price - entry_price) / entry_price) * 100
                            should_trail = profit_pct >= settings.TRAILING_STOP_ACTIVATION_PCT
                        
                        if should_trail:
                            new_stop = current_price * (1 - settings.TRAILING_STOP_CALLBACK_PCT / 100)
                            if new_stop > current_stop:
                                self.update_stop_loss(symbol, new_stop)
                                logger.info(f"{symbol} LONG trailing: price={current_price}, new SL={new_stop:.6f}")
                    
                    else:  # SHORT
                        if trailing_activation_price and trailing_activation_price > 0:
                            should_trail = current_price <= trailing_activation_price
                        else:
                            profit_pct = ((entry_price - current_price) / entry_price) * 100
                            should_trail = profit_pct >= settings.TRAILING_STOP_ACTIVATION_PCT
                        
                        if should_trail:
                            new_stop = current_price * (1 + settings.TRAILING_STOP_CALLBACK_PCT / 100)
                            if new_stop < current_stop:
                                self.update_stop_loss(symbol, new_stop)
                                logger.info(f"{symbol} SHORT trailing: price={current_price}, new SL={new_stop:.6f}")
                                
            except Exception as e:
                logger.error(f"Error checking trailing stop for {symbol}: {e}")
    
    def check_breakeven_stops(self):
        """Move stop to breakeven once position is 1% profitable"""
        for symbol, position in list(self.risk_manager.open_positions.items()):
            try:
                current_price = self.exchange.get_current_price(symbol)
                entry_price = position['entry_price']
                current_stop = position['stop_loss']
                side = position['side']
                
                # Check if we should move to breakeven
                if side == 'LONG':
                    profit_pct = ((current_price - entry_price) / entry_price) * 100
                    # Move to breakeven once sufficiently profitable
                    be_pct = getattr(settings, 'BREAKEVEN_ACTIVATION_PCT', 1.2)
                    if profit_pct >= be_pct and current_stop < entry_price:
                        breakeven_stop = entry_price * (1 + getattr(settings, 'BREAKEVEN_BUFFER_PCT', 0.1) / 100)  # Buffer above entry
                        breakeven_stop = self.exchange.round_price(symbol, breakeven_stop)
                        self.update_stop_loss(symbol, breakeven_stop)
                        logger.info(f"{symbol} LONG: Moved stop to breakeven @ {breakeven_stop}")
                else:  # SHORT
                    profit_pct = ((entry_price - current_price) / entry_price) * 100
                    # Move to breakeven once sufficiently profitable
                    be_pct = getattr(settings, 'BREAKEVEN_ACTIVATION_PCT', 1.2)
                    if profit_pct >= be_pct and current_stop > entry_price:
                        breakeven_stop = entry_price * (1 - getattr(settings, 'BREAKEVEN_BUFFER_PCT', 0.1) / 100)  # Buffer below entry
                        breakeven_stop = self.exchange.round_price(symbol, breakeven_stop)
                        self.update_stop_loss(symbol, breakeven_stop)
                        logger.info(f"{symbol} SHORT: Moved stop to breakeven @ {breakeven_stop}")
                        
            except Exception as e:
                logger.error(f"Error checking breakeven for {symbol}: {e}")

    def check_partial_take_profit(self):
        """
        v4.0.0: Close 50% of position at TP1 (take_profit_2), let rest ride to TP2.
        This locks in profit while allowing the remaining position to capture larger moves.
        """
        for symbol, position in list(self.risk_manager.open_positions.items()):
            try:
                tp1_price = position.get('take_profit_2', 0.0)
                if not tp1_price or tp1_price <= 0:
                    continue  # No TP1 set for this position
                
                if position.get('tp1_hit', False):
                    continue  # Already took partial profit
                
                current_price = self.exchange.get_current_price(symbol)
                entry_price = position['entry_price']
                side = position['side']
                quantity = position['quantity']
                
                # Check if TP1 is hit
                tp1_hit = False
                if side == 'LONG' and current_price >= tp1_price:
                    tp1_hit = True
                elif side == 'SHORT' and current_price <= tp1_price:
                    tp1_hit = True
                
                if not tp1_hit:
                    continue
                
                # Close 50% of position at TP1
                close_qty = quantity / 2.0
                
                # Round to exchange precision
                symbol_precision = self.exchange.get_symbol_precision(symbol)
                qty_precision = symbol_precision['qty_precision']
                close_qty = round(close_qty, qty_precision)
                
                # Ensure close_qty is valid (above min qty)
                min_qty_step = 10 ** (-qty_precision) if qty_precision > 0 else 1
                if close_qty < min_qty_step:
                    logger.info(f"{symbol}: TP1 hit but qty too small to split ({close_qty})")
                    continue
                
                close_side = "SELL" if side == 'LONG' else "BUY"
                
                logger.info(f"{symbol}: TP1 HIT @ {current_price:.6f}! Closing 50% ({close_qty})")
                
                try:
                    close_order = self.exchange.place_market_order(
                        symbol=symbol,
                        side=close_side,
                        quantity=close_qty,
                        reduce_only=True
                    )
                    
                    if close_order:
                        # Update position quantity
                        remaining_qty = round(quantity - close_qty, qty_precision)
                        position['quantity'] = remaining_qty
                        position['tp1_hit'] = True
                        
                        # Calculate partial PnL
                        if side == 'LONG':
                            partial_pnl = (current_price - entry_price) * close_qty
                        else:
                            partial_pnl = (entry_price - current_price) * close_qty
                        
                        logger.info(
                            f"{symbol}: Partial TP1 closed {close_qty} @ {current_price:.6f} "
                            f"(PnL: ${partial_pnl:.4f}). Remaining: {remaining_qty}"
                        )
                        
                        # Update SL/TP orders for remaining quantity
                        self.exchange.cancel_all_orders(symbol)
                        
                        stop_loss = self.exchange.round_price(symbol, position['stop_loss'])
                        take_profit = self.exchange.round_price(symbol, position['take_profit'])
                        sl_side = "SELL" if side == 'LONG' else "BUY"
                        
                        try:
                            self.exchange.place_stop_loss(symbol, sl_side, remaining_qty, stop_loss)
                        except Exception as e:
                            logger.error(f"{symbol}: Failed to re-place SL after partial TP: {e}")
                        
                        try:
                            self.exchange.place_take_profit(symbol, sl_side, remaining_qty, take_profit)
                        except Exception as e:
                            logger.error(f"{symbol}: Failed to re-place TP after partial TP: {e}")
                        
                        # Move stop to breakeven for remaining position
                        if side == 'LONG':
                            be_stop = entry_price * 1.001  # Tiny buffer above entry
                        else:
                            be_stop = entry_price * 0.999
                        be_stop = self.exchange.round_price(symbol, be_stop)
                        
                        if (side == 'LONG' and be_stop > position['stop_loss']) or \
                           (side == 'SHORT' and be_stop < position['stop_loss']):
                            self.update_stop_loss(symbol, be_stop)
                            logger.info(f"{symbol}: Moved SL to breakeven @ {be_stop} after partial TP")
                        
                except Exception as e:
                    logger.error(f"{symbol}: Failed to execute partial TP: {e}")
                    
            except Exception as e:
                logger.error(f"Error checking partial TP for {symbol}: {e}")

    @staticmethod
    def _timeframe_to_minutes(timeframe: str) -> int:
        """Convert timeframe string (e.g., 15m, 1h, 1d) into minutes."""
        if not timeframe:
            return 15
        tf = timeframe.strip().lower()
        if tf.endswith('m'):
            return int(tf[:-1])
        if tf.endswith('h'):
            return int(tf[:-1]) * 60
        if tf.endswith('d'):
            return int(tf[:-1]) * 24 * 60
        return 15

    def check_max_hold_time(self):
        """Close positions that exceed configured max hold bars."""
        if not getattr(settings, 'MAX_HOLD_ENABLED', False):
            return

        max_bars = int(getattr(settings, 'MAX_HOLD_BARS', 0))
        if max_bars <= 0:
            return

        timeframe = getattr(settings, 'PRIMARY_TIMEFRAME', '15m')
        tf_minutes = self._timeframe_to_minutes(timeframe)
        max_hold_minutes = max_bars * tf_minutes
        now = datetime.now()

        for symbol, position in list(self.risk_manager.open_positions.items()):
            opened_at_raw = position.get('opened_at')
            if not opened_at_raw:
                continue

            try:
                opened_at = datetime.fromisoformat(opened_at_raw)
            except Exception:
                logger.warning(f"{symbol}: invalid opened_at '{opened_at_raw}', skipping max-hold check")
                continue

            held_minutes = (now - opened_at).total_seconds() / 60.0
            if held_minutes >= max_hold_minutes:
                logger.info(
                    f"{symbol}: max hold reached ({held_minutes:.1f}m >= {max_hold_minutes}m), closing position"
                )
                self.close_position(symbol, reason=f"Max hold {max_bars} bars")
    
    def check_signal_reversal(self, symbol: str, new_signal) -> bool:
        """
        Check if there's a strong opposite signal and close position if so.
        Returns True if position was closed.
        """
        from strategies import SignalType
        
        position = self.risk_manager.get_position(symbol)
        if not position:
            return False
        
        # Only act on strong reversal signals (strength > 0.6)
        if new_signal.strength < 0.6:
            return False
        
        should_close = False
        reason = ""
        
        # Check for reversal
        if position['side'] == 'LONG' and new_signal.signal_type == SignalType.SHORT:
            should_close = True
            reason = f"Strong SHORT reversal signal ({new_signal.strength:.2f})"
        elif position['side'] == 'SHORT' and new_signal.signal_type == SignalType.LONG:
            should_close = True
            reason = f"Strong LONG reversal signal ({new_signal.strength:.2f})"
        
        if should_close:
            logger.warning(f"{symbol}: {reason} - Closing position early!")
            result = self.close_position(symbol, reason=f"Signal reversal: {reason}")
            return result is not None
        
        return False
    
    def sync_positions(self):
        """Sync positions with exchange — including adopting orphaned positions"""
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
                    try:
                        # Try to get actual fill price from recent trades (most accurate)
                        exit_price = None
                        try:
                            recent_trades = self.exchange.client.futures_account_trades(
                                symbol=symbol, limit=5
                            )
                            if recent_trades:
                                # Find the most recent trade that matches our position
                                for trade in reversed(recent_trades):
                                    trade_qty = float(trade.get('qty', 0))
                                    trade_side = trade.get('side', '')
                                    is_close = (
                                        (position['side'] == 'LONG' and trade_side == 'SELL') or
                                        (position['side'] == 'SHORT' and trade_side == 'BUY')
                                    )
                                    if is_close and trade_qty > 0:
                                        exit_price = float(trade['price'])
                                        commission = float(trade.get('commission', 0))
                                        logger.info(f"{symbol}: Got actual fill price ${exit_price} from trade history (fee: {commission})")
                                        break
                        except Exception as te:
                            logger.debug(f"Could not fetch trades for {symbol}: {te}")
                        
                        # Fallback: estimate from SL/TP proximity
                        if exit_price is None:
                            current_price = self.exchange.get_current_price(symbol)
                            sl_price = position.get('stop_loss', 0)
                            tp_price = position.get('take_profit', 0)
                            
                            if position['side'] == 'LONG':
                                if sl_price > 0 and current_price <= sl_price * 1.003:
                                    exit_price = sl_price
                                    logger.info(f"{symbol}: Estimated SL hit @ {sl_price}")
                                elif tp_price > 0 and current_price >= tp_price * 0.997:
                                    exit_price = tp_price
                                    logger.info(f"{symbol}: Estimated TP hit @ {tp_price}")
                                else:
                                    exit_price = current_price
                                    logger.warning(f"{symbol}: Using current price ${current_price} (couldn't determine SL/TP)")
                            else:
                                if sl_price > 0 and current_price >= sl_price * 0.997:
                                    exit_price = sl_price
                                    logger.info(f"{symbol}: Estimated SL hit @ {sl_price}")
                                elif tp_price > 0 and current_price <= tp_price * 1.003:
                                    exit_price = tp_price
                                    logger.info(f"{symbol}: Estimated TP hit @ {tp_price}")
                                else:
                                    exit_price = current_price
                                    logger.warning(f"{symbol}: Using current price ${current_price} (couldn't determine SL/TP)")
                        
                        # Calculate PnL
                        if position['side'] == 'LONG':
                            pnl = (exit_price - position['entry_price']) * position['quantity']
                        else:
                            pnl = (position['entry_price'] - exit_price) * position['quantity']
                        
                        self.risk_manager.close_position(symbol, exit_price, pnl)
                    except Exception as e:
                        logger.error(f"Error closing tracked position {symbol}: {e}")
                        self.risk_manager.open_positions.pop(symbol, None)
            
            # v3.1.0: Adopt untracked positions (positions on exchange but not in our records)
            # This handles orphaned positions after bot restart
            untracked_symbols = exchange_symbols - tracked_symbols
            for pos in exchange_positions:
                symbol = pos['symbol']
                if symbol not in untracked_symbols:
                    continue
                
                side = pos['side']
                size = pos['size']
                entry_price = pos['entry_price']
                
                logger.warning(f"ADOPTING untracked position: {side} {size} {symbol} @ {entry_price}")
                
                # Calculate proper SL/TP from current settings
                sl_pct = settings.DEFAULT_STOP_LOSS_PCT / 100
                tp_pct = settings.DEFAULT_TAKE_PROFIT_PCT / 100
                
                if side == 'SHORT':
                    stop_loss = entry_price * (1 + sl_pct)
                    take_profit = entry_price * (1 - tp_pct)
                else:
                    stop_loss = entry_price * (1 - sl_pct)
                    take_profit = entry_price * (1 + tp_pct)
                
                # Register in risk manager
                leverage = settings.LEVERAGE
                margin_used = (size * entry_price) / leverage
                self.risk_manager.register_position(
                    symbol=symbol,
                    side=side,
                    quantity=size,
                    entry_price=entry_price,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    margin_used=margin_used
                )
                
                # Ensure SL/TP orders exist on exchange
                close_side = 'SELL' if side == 'LONG' else 'BUY'
                open_orders = self.exchange.get_open_orders(symbol)
                has_sl = any(o['type'] in ['STOP_MARKET', 'STOP'] for o in open_orders)
                has_tp = any(o['type'] in ['TAKE_PROFIT_MARKET', 'TAKE_PROFIT'] for o in open_orders)
                
                if not has_sl or not has_tp:
                    # Cancel any partial orders and re-place both
                    if open_orders:
                        self.exchange.cancel_all_orders(symbol)
                    
                    stop_loss = self.exchange.round_price(symbol, stop_loss)
                    take_profit = self.exchange.round_price(symbol, take_profit)
                    
                    try:
                        self.exchange.place_stop_loss(symbol, close_side, size, stop_loss)
                        logger.info(f"  {symbol}: SL placed @ {stop_loss}")
                    except Exception as e:
                        logger.error(f"  {symbol}: SL failed: {e}")
                        if '-2021' in str(e) or 'immediately trigger' in str(e).lower():
                            logger.error(f"  EMERGENCY {symbol}: SL breached — closing position!")
                            try:
                                self.exchange.cancel_all_orders(symbol)
                                self.exchange.place_market_order(symbol, close_side, size, reduce_only=True)
                                self.risk_manager.open_positions.pop(symbol, None)
                            except Exception as ce:
                                logger.error(f"  {symbol}: Emergency close failed: {ce}")
                            continue
                    try:
                        self.exchange.place_take_profit(symbol, close_side, size, take_profit)
                        logger.info(f"  {symbol}: TP placed @ {take_profit}")
                    except Exception as e:
                        logger.error(f"  {symbol}: TP failed: {e}")
                        if '-2021' in str(e) or 'immediately trigger' in str(e).lower():
                            logger.info(f"  TP HIT {symbol}: TP breached — closing position!")
                            try:
                                self.exchange.cancel_all_orders(symbol)
                                self.exchange.place_market_order(symbol, close_side, size, reduce_only=True)
                                self.risk_manager.open_positions.pop(symbol, None)
                            except Exception as ce:
                                logger.error(f"  {symbol}: Emergency close failed: {ce}")
                            continue
                
                logger.info(f"  Adopted {symbol}: SL={stop_loss:.4f} TP={take_profit:.4f}")
            
            return True
            
        except Exception as e:
            logger.error(f"Error syncing positions: {e}")
            return False
    def verify_and_fix_tpsl(self):
        """
        SAFETY: Verify all positions have TP/SL orders.
        - Add missing TP/SL orders
        - Close immediately if price already breached TP/SL
        """
        try:
            positions = self.exchange.get_positions()
            
            for pos in positions:
                symbol = pos['symbol']
                side = pos['side']
                size = pos['size']
                entry_price = pos['entry_price']
                current_price = self.exchange.get_current_price(symbol)
                
                # Get tracked position for TP/SL levels
                tracked = self.risk_manager.get_position(symbol)
                if tracked:
                    stop_loss = tracked.get('stop_loss', 0)
                    take_profit = tracked.get('take_profit', 0)
                else:
                    # Default TP/SL - USE SETTINGS, not hardcoded!
                    sl_pct = settings.DEFAULT_STOP_LOSS_PCT / 100
                    tp_pct = settings.DEFAULT_TAKE_PROFIT_PCT / 100
                    if side == 'SHORT':
                        stop_loss = entry_price * (1 + sl_pct)
                        take_profit = entry_price * (1 - tp_pct)
                    else:
                        stop_loss = entry_price * (1 - sl_pct)
                        take_profit = entry_price * (1 + tp_pct)
                
                if stop_loss <= 0 or take_profit <= 0:
                    sl_pct = settings.DEFAULT_STOP_LOSS_PCT / 100
                    tp_pct = settings.DEFAULT_TAKE_PROFIT_PCT / 100
                    if side == 'SHORT':
                        stop_loss = entry_price * (1 + sl_pct)
                        take_profit = entry_price * (1 - tp_pct)
                    else:
                        stop_loss = entry_price * (1 - sl_pct)
                        take_profit = entry_price * (1 + tp_pct)
                
                # Round to exchange precision (avoids -1111 precision error)
                stop_loss = self.exchange.round_price(symbol, stop_loss)
                take_profit = self.exchange.round_price(symbol, take_profit)
                
                close_side = 'SELL' if side == 'LONG' else 'BUY'
                
                # Check if price breached TP/SL - emergency close!
                if side == 'LONG':
                    if current_price <= stop_loss:
                        logger.error(f"EMERGENCY {symbol}: Price {current_price} <= SL {stop_loss}! Closing!")
                        self.exchange.cancel_all_orders(symbol)
                        self.exchange.place_market_order(symbol, close_side, size, reduce_only=True)
                        self.risk_manager.open_positions.pop(symbol, None)
                        continue
                    if current_price >= take_profit:
                        logger.info(f"TP HIT {symbol}: Price {current_price} >= TP {take_profit}! Closing!")
                        self.exchange.cancel_all_orders(symbol)
                        self.exchange.place_market_order(symbol, close_side, size, reduce_only=True)
                        self.risk_manager.open_positions.pop(symbol, None)
                        continue
                else:
                    if current_price >= stop_loss:
                        logger.error(f"EMERGENCY {symbol}: Price {current_price} >= SL {stop_loss}! Closing!")
                        self.exchange.cancel_all_orders(symbol)
                        self.exchange.place_market_order(symbol, close_side, size, reduce_only=True)
                        self.risk_manager.open_positions.pop(symbol, None)
                        continue
                    if current_price <= take_profit:
                        logger.info(f"TP HIT {symbol}: Price {current_price} <= TP {take_profit}! Closing!")
                        self.exchange.cancel_all_orders(symbol)
                        self.exchange.place_market_order(symbol, close_side, size, reduce_only=True)
                        self.risk_manager.open_positions.pop(symbol, None)
                        continue
                
                # Verify TP/SL orders exist
                open_orders = self.exchange.get_open_orders(symbol)
                has_sl = any(o['type'] in ['STOP_MARKET', 'STOP'] for o in open_orders)
                has_tp = any(o['type'] in ['TAKE_PROFIT_MARKET', 'TAKE_PROFIT'] for o in open_orders)
                
                if not has_sl or not has_tp:
                    logger.warning(f"{symbol}: Missing TP/SL! Adding now...")
                    if open_orders:
                        self.exchange.cancel_all_orders(symbol)
                    order_side = 'SELL' if side == 'LONG' else 'BUY'
                    sl_ok = False
                    tp_ok = False
                    try:
                        self.exchange.place_stop_loss(symbol, order_side, size, stop_loss)
                        logger.info(f"{symbol}: SL added @ {stop_loss}")
                        sl_ok = True
                    except Exception as e:
                        logger.error(f"{symbol}: SL failed: {e}")
                        if '-2021' in str(e) or 'immediately trigger' in str(e).lower():
                            logger.error(f"EMERGENCY {symbol}: SL would immediately trigger — closing position!")
                            try:
                                self.exchange.cancel_all_orders(symbol)
                                self.exchange.place_market_order(symbol, order_side, size, reduce_only=True)
                                self.risk_manager.open_positions.pop(symbol, None)
                            except Exception as ce:
                                logger.error(f"{symbol}: Emergency close failed: {ce}")
                            continue
                    try:
                        self.exchange.place_take_profit(symbol, order_side, size, take_profit)
                        logger.info(f"{symbol}: TP added @ {take_profit}")
                        tp_ok = True
                    except Exception as e:
                        logger.error(f"{symbol}: TP failed: {e}")
                        if '-2021' in str(e) or 'immediately trigger' in str(e).lower():
                            logger.info(f"TP HIT {symbol}: TP would immediately trigger — closing position!")
                            try:
                                self.exchange.cancel_all_orders(symbol)
                                self.exchange.place_market_order(symbol, order_side, size, reduce_only=True)
                                self.risk_manager.open_positions.pop(symbol, None)
                            except Exception as ce:
                                logger.error(f"{symbol}: Emergency close failed: {ce}")
                            continue
                        
        except Exception as e:
            logger.error(f"Error in verify_and_fix_tpsl: {e}")
