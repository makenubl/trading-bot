"""Fix min_notional values in pairs.py to match Binance requirements."""
import re

with open('config/pairs.py', 'r') as f:
    content = f.read()

# Count before
count = content.count('"min_notional": 5')
print(f'Found {count} occurrences of "min_notional": 5')

# Replace all min_notional: 5 with 20
content = content.replace('"min_notional": 5', '"min_notional": 20')

# BTCUSDT needs 100 — find and fix the BTCUSDT block
# Find the BTCUSDT config block and set min_notional to 100
content = content.replace(
    '"BTCUSDT": {\n        "enabled": True,\n        "leverage": 15,\n        "risk_per_trade": 1.5,\n        "min_notional": 20,',
    '"BTCUSDT": {\n        "enabled": True,\n        "leverage": 15,\n        "risk_per_trade": 1.5,\n        "min_notional": 100,'
)

# Also fix the default config in get_pair_config
content = content.replace(
    '"min_notional": 5,\n        "price_precision": 2,\n        "qty_precision": 3,\n    }\n    return PAIR_CONFIG',
    '"min_notional": 20,\n        "price_precision": 2,\n        "qty_precision": 3,\n    }\n    return PAIR_CONFIG'
)

with open('config/pairs.py', 'w') as f:
    f.write(content)

# Verify
count_after = content.count('"min_notional": 20')
count_100 = content.count('"min_notional": 100')
count_5 = content.count('"min_notional": 5')
print(f'After: {count_after} x $20, {count_100} x $100, {count_5} x $5 remaining')
