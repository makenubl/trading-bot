# Live Trading Learnings & Records

**Last Updated:** 2026-02-26

---

## 📊 Account Performance

### Current Status
| Metric | Value |
|--------|-------|
| Starting Capital | ~$3.00 USDT |
| Current Balance | $5.09 USDT |
| Total Profit | +$2.09 (+70%) |
| Total Trades | 100 |
| Win Rate | 42% |

---

## 🤖 Strategy Info

### Active Strategy
- **Name:** Optimized Short Bias Strategy v1.0
- **File:** `strategies/optimized_short_strategy.py`
- **Modified:** 2026-02-25 (yesterday)
- **Command:** `main.py --strategy optimized_short`

### Strategy Features
1. **WebSocket Data:** Uses real-time order flow via `OrderFlowStrategy`
2. **Market Signals:** Uses Binance API for confirmation
3. **Blocked Coins:** 37 losing coins blocked
4. **Direction:** SHORT bias (62% accuracy in backtest)
5. **Regime Detection:** BTC 4h candles determine position size

### Strategy Settings
```python
MIN_CONFIDENCE = 70        # Filter noise
MIN_CONFLUENCES = 1        # 1 confluence = 61.1% accuracy
BTC_REGIME_BEAR_THRESHOLD = -2.0  # 4h candle drop
Regime factors:
  - BEAR: Full position
  - SIDEWAYS: 50% position
  - BULL: No trading
```

---

## 📈 Market Conditions

### Current (2026-02-26)
| Metric | Value |
|--------|-------|
| BTC Price | $68,140 |
| BTC Regime | SIDEWAYS |
| 16h Change | +0.27% |

### Blocked Coins (37 losing coins)
```
JELLYJELLYUSDT, ETHUSDT, ESPUSDT, HBARUSDT, ZORAUSDT,
LINEAUSDT, TONUSDT, ARCUSDT, AVAXUSDT, AXSUSDT,
1000PEPEUSDT, PIPPINUSDT, IMXUSDT, SOLUSDT, WLDUSDT,
VIRTUALUSDT, BERAUSDT, DUSKUSDT, XMRUSDT, IPUSDT,
MYXUSDT, DOGEUSDT, VVVUSDT, MOVEUSDT, QNTUSDT,
TAKEUSDT, MOODENGUSDT, ZAMAUSDT, UNIUSDT, LDOUSDT,
SIRENUSDT, BCHUSDT, SKRUSDT, POWERUSDT, MANAUSDT,
USELESSUSDT, VETUSDT
```

---

## 📋 Trade History

### Recent Closed Trades (Last 15)
| Time (UTC) | Symbol | Side | PnL % | PnL $ |
|------------|--------|------|-------|-------|
| 2026-02-26 | XLMUSDT | SHORT | -30.6% | -$0.10 |
| 2026-02-26 | THETAUSDT | SHORT | -32.8% | -$0.11 |
| 2026-02-26 | XRPUSDT | SHORT | -30.8% | -$0.11 |
| 2026-02-26 | GRTUSDT | SHORT | -9.0% | -$0.34 |
| 2026-02-26 | FILUSDT | SHORT | +19.3% | +$0.06 |
| 2026-02-26 | THETAUSDT | SHORT | -30.6% | -$0.10 |
| 2026-02-26 | SANDUSDT | SHORT | +47.0% | +$0.16 |
| 2026-02-26 | ONDOUSDT | SHORT | +47.0% | +$0.16 |
| 2026-02-26 | XRPUSDT | SHORT | +44.0% | +$0.15 |
| 2026-02-26 | ATOMUSDT | SHORT | +43.3% | +$0.14 |
| 2026-02-26 | EGLDUSDT | SHORT | +44.7% | +$0.16 |
| 2026-02-26 | GRTUSDT | SHORT | +47.1% | +$0.16 |
| 2026-02-26 | XLMUSDT | SHORT | +43.0% | +$0.14 |
| 2026-02-26 | RUNEUSDT | SHORT | +45.1% | +$0.15 |
| 2026-02-26 | ALGOUSDT | SHORT | +44.1% | +$0.15 |

### Open Positions
| Symbol | Side | Qty | Entry | Current |
|--------|------|-----|-------|---------|
| XTZUSDT | SHORT | 12.6 | 0.397 | 0.391 |

---

## 🔑 Key Learnings

### What Works
1. **SHORT bias in sideways/bear markets** - Most trades are winning 40-47%
2. **Order Flow + Market Signals combination** - Filters bad trades
3. **Regime detection** - Reduces losses in bull markets
4. **High leverage (15x)** - Amplifies small gains

### What Doesn't Work
1. **LONG signals** - Only 35.6% win rate
2. **SHORT in SIDEWAYS** - Mixed results (some big wins, some losses)
3. **High confidence doesn't guarantee wins** - Need better filtering

### Performance by Regime
- **BEAR:** Best performance (full SHORT positions)
- **SIDEWAYS:** Mixed, reduce position 50%
- **BULL:** Skip trading

---

## 📁 Data Sources

### Local Files
- `data/risk_state.json` - Trade history & current capital
- `bot.log` - Trading logs

### How to Check
```bash
# Check balance
python3 -c "from binance.client import Client; c = Client('KEY','SECRET'); print([b for b in c.futures_account_balance() if b['asset']=='USDT'][0])"

# Check open positions
python3 -c "from binance.client import Client; c = Client('KEY','SECRET'); [print(p['symbol'], p['positionSide'], p['positionAmt']) for p in c.futures_position_information() if float(p['positionAmt'])!=0]"

# Get trade history
python3 -c "from binance.client import Client; c = Client('KEY','SECRET'); print(c.futures_account_trades(limit=50))"
```

---

## ✅ Checklist for Future Optimization

- [ ] Track win rate by regime (BEAR vs SIDEWAYS vs BULL)
- [ ] Track which coins perform best
- [ ] Add trailing stop for winners
- [ ] Test lower leverage for stability
- [ ] Consider taking profits earlier (30-40% vs 40-47%)

---

*Generated from live trading session on 2026-02-26*
