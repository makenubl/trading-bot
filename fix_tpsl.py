#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.exchange import BinanceExchange

def main():
    print("=" * 50)
    print("ADDING TP/SL TO UNPROTECTED POSITIONS")
    print("=" * 50)
    
    exchange = BinanceExchange()
    positions = exchange.get_positions()
    print(f"\nFound {len(positions)} open positions")
    
    for pos in positions:
        symbol, side, size, entry = pos['symbol'], pos['side'], pos['size'], pos['entry_price']
        print(f"\n{symbol} {side} | Size: {size} | Entry: {entry}")
        
        orders = exchange.get_open_orders(symbol)
        has_sl = any(o['type'] in ['STOP_MARKET', 'STOP'] for o in orders)
        has_tp = any(o['type'] in ['TAKE_PROFIT_MARKET', 'TAKE_PROFIT'] for o in orders)
        
        if has_sl and has_tp:
            print("  Already has TP/SL")
            continue
        
        if orders:
            print(f"  Canceling {len(orders)} orders")
            exchange.cancel_all_orders(symbol)
        
        prec = 4 if 'XRP' in symbol else 2
        if side == 'SHORT':
            sl = round(entry * 1.025, prec)
            tp = round(entry * 0.96, prec)
            order_side = 'BUY'
        else:
            sl = round(entry * 0.975, prec)
            tp = round(entry * 1.04, prec)
            order_side = 'SELL'
        
        print(f"  SL: {sl} | TP: {tp}")
        try:
            exchange.place_stop_loss(symbol, order_side, size, sl)
            print(f"  SL placed @ {sl}")
        except Exception as e:
            print(f"  SL failed: {e}")
        try:
            exchange.place_take_profit(symbol, order_side, size, tp)
            print(f"  TP placed @ {tp}")
        except Exception as e:
            print(f"  TP failed: {e}")
    
    print("\nDONE!")

if __name__ == "__main__":
    main()
