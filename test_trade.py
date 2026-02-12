"""Quick test: open and close a tiny trade on Binance Futures"""
import time, sys
from core.exchange import BinanceExchange

print("=" * 60)
print("  BINANCE TRADE TEST - Open & Close")
print("=" * 60)

ex = BinanceExchange()

# 1. Check balance
bal = ex.get_account_balance()
usdt_info = bal.get("USDT", {})
usdt = usdt_info.get("wallet_balance", 0) if isinstance(usdt_info, dict) else 0
print(f"\n[1] Balance: USDT={usdt:.4f}")
if usdt < 1:
    print("ERROR: Not enough balance to test")
    sys.exit(1)

# 2. Use 1000PEPEUSDT (very cheap, small min order)
symbol = "1000PEPEUSDT"
price = ex.get_current_price(symbol)
prec = ex.get_symbol_precision(symbol)
print(f"[2] {symbol} price: {price:.6f}  (qty_prec={prec['qty_precision']}, price_prec={prec['price_precision']})")

# 3. Set leverage and margin type
ex.set_leverage(symbol, 5)
ex.set_margin_type(symbol, "CROSSED")

# 4. Calculate quantity - target ~$6 notional
raw_qty = 6.0 / price
qty = round(raw_qty, prec["qty_precision"])
# Make sure it's at least 1 unit if precision is 0
if qty <= 0:
    qty = max(1, int(raw_qty))
notional = qty * price
print(f"[3] Order qty: {qty} (notional ~${notional:.2f})")

# 5. Open SHORT position (SELL)
print(f"\n[4] Opening SHORT {qty} {symbol}...")
try:
    order = ex.place_market_order(symbol, "SELL", qty)
    print(f"    Order ID: {order['orderId']}")
    print(f"    Status:   {order['status']}")
    print(f"    Avg Price: {order.get('avgPrice', 'N/A')}")
except Exception as e:
    print(f"    FAILED: {e}")
    sys.exit(1)

# 6. Verify position is open
time.sleep(1)
pos = ex.get_position(symbol)
if pos:
    amt = float(pos.get("positionAmt", 0))
    print(f"\n[5] Position confirmed:")
    print(f"    Side:  {'SHORT' if amt < 0 else 'LONG'}")
    print(f"    Size:  {pos.get('positionAmt')}")
    print(f"    Entry: {pos.get('entryPrice')}")
    print(f"    uPnL:  {pos.get('unRealizedProfit')}")
else:
    print("[5] WARNING: Could not read position")

# 7. Wait 3 seconds
print("\n    Waiting 3 seconds...")
time.sleep(3)

# 8. Close position (BUY to close short)
print(f"\n[6] Closing SHORT {qty} {symbol}...")
try:
    close_order = ex.place_market_order(symbol, "BUY", qty, reduce_only=True)
    print(f"    Order ID: {close_order['orderId']}")
    print(f"    Status:   {close_order['status']}")
    print(f"    Avg Price: {close_order.get('avgPrice', 'N/A')}")
except Exception as e:
    print(f"    FAILED: {e}")
    sys.exit(1)

# 9. Verify position is closed
time.sleep(1)
pos2 = ex.get_position(symbol)
pos_amt = float(pos2.get("positionAmt", 0)) if pos2 else 0
if abs(pos_amt) < 0.0001:
    print(f"\n[7] Position CLOSED successfully!")
else:
    print(f"\n[7] WARNING: Position still open: {pos_amt}")

# 10. Final balance
bal2 = ex.get_account_balance()
usdt_info2 = bal2.get("USDT", {})
usdt2 = usdt_info2.get("wallet_balance", 0) if isinstance(usdt_info2, dict) else 0
pnl = usdt2 - usdt
print(f"\n[8] Final balance: USDT={usdt2:.4f}")
print(f"    Trade PnL: {pnl:+.4f} USDT (includes fees)")

print("\n" + "=" * 60)
print("  TEST COMPLETE")
print("=" * 60)
