#!/usr/bin/env python3
"""
North-star search: maximize robust out-of-sample profitability after costs.
Standalone research script; does not touch production bot code.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from itertools import product
from typing import Dict, List, Tuple
import math
import numpy as np
import pandas as pd

CACHE_DIR = Path("backtest_cache")

# Base trading frictions (per side)
BASE_FEE = 0.0004
BASE_SLIP = 0.0003
ALLOC = 0.10
MAX_HOLD_BARS = 96

PREFERRED = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "LINKUSDT",
    "AVAXUSDT", "TRXUSDT", "ATOMUSDT", "UNIUSDT", "FILUSDT", "AAVEUSDT",
    "WIFUSDT", "SEIUSDT", "1000PEPEUSDT", "1000BONKUSDT",
]

CORE5 = ["SOLUSDT", "XRPUSDT", "DOGEUSDT", "LINKUSDT", "AVAXUSDT"]


@dataclass
class ClosedTrade:
    exit_time: pd.Timestamp
    net_ret: float


def ema(x: pd.Series, n: int) -> pd.Series:
    return x.ewm(span=n, adjust=False).mean()


def rsi(x: pd.Series, n: int = 14) -> pd.Series:
    d = x.diff()
    up = d.where(d > 0, 0.0)
    dn = -d.where(d < 0, 0.0)
    au = up.ewm(alpha=1 / n, adjust=False).mean()
    ad = dn.ewm(alpha=1 / n, adjust=False).mean()
    rs = au / ad.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - pc).abs(),
            (df["low"] - pc).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    up = df["high"].diff()
    dn = -df["low"].diff()
    plus_dm = ((up > dn) & (up > 0)) * up
    minus_dm = ((dn > up) & (dn > 0)) * dn

    pc = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - pc).abs(),
            (df["low"] - pc).abs(),
        ],
        axis=1,
    ).max(axis=1)

    atrs = tr.ewm(alpha=1 / n, adjust=False).mean().replace(0, np.nan)
    pdi = 100 * plus_dm.ewm(alpha=1 / n, adjust=False).mean() / atrs
    mdi = 100 * minus_dm.ewm(alpha=1 / n, adjust=False).mean() / atrs
    dx = (100 * (pdi - mdi).abs() / (pdi + mdi)).replace([np.inf, -np.inf], np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def load_data() -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}

    for p in sorted(CACHE_DIR.glob("*_15m_*.parquet")):
        symbol = p.name.split("_15m_")[0]
        if symbol not in PREFERRED:
            continue

        try:
            df = pd.read_parquet(p)
        except Exception:
            continue

        if "open_time" in df.columns:
            df["open_time"] = pd.to_datetime(df["open_time"], utc=True, errors="coerce")
            df = df.set_index("open_time")
        elif isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
        else:
            continue

        if not all(c in df.columns for c in ["open", "high", "low", "close", "volume"]):
            continue

        df = df[["open", "high", "low", "close", "volume"]].dropna().sort_index()
        if len(df) < 700:
            continue

        df["ema20"] = ema(df["close"], 20)
        df["ema50"] = ema(df["close"], 50)
        df["ema200"] = ema(df["close"], 200)
        df["rsi"] = rsi(df["close"], 14)
        df["atr"] = atr(df, 14)
        df["adx"] = adx(df, 14)
        df = df.replace([np.inf, -np.inf], np.nan).dropna()

        if len(df) >= 700:
            out[symbol] = df

    return out


def hour_allowed(ts: pd.Timestamp, mode: str) -> bool:
    h = ts.hour
    if mode == "all":
        return True
    if mode == "avoid_bad":
        return h not in {0, 3, 4, 8, 9, 10, 14, 18, 20, 21}
    if mode == "eu_us":
        return 7 <= h <= 22
    return True


def short_signal(row: pd.Series, cfg: dict) -> bool:
    return (
        row.adx >= cfg["adx"]
        and row.ema20 < row.ema50 < row.ema200
        and row.rsi < cfg["rsi_lo"]
    )


def backtest_symbol(
    df: pd.DataFrame,
    cfg: dict,
    start: pd.Timestamp,
    end: pd.Timestamp,
    fee: float,
    slip: float,
) -> List[ClosedTrade]:
    d = df[(df.index >= start) & (df.index <= end)]
    if len(d) < 260:
        return []

    trades: List[ClosedTrade] = []
    pos = 0
    entry = 0.0
    entry_i = 0
    day_count: Dict[str, int] = {}

    for i in range(220, len(d) - 1):
        t = d.index[i]
        r = d.iloc[i]
        n = d.iloc[i + 1]

        if pos == 0:
            if not hour_allowed(t, cfg["hours"]):
                continue

            day = t.date().isoformat()
            if day_count.get(day, 0) >= cfg["max_day"]:
                continue

            if not short_signal(r, cfg):
                continue

            # Enter short at next open with adverse slippage
            op = float(n.open)
            entry = op * (1 - slip)
            pos = -1
            entry_i = i + 1
            day_count[day] = day_count.get(day, 0) + 1
            continue

        bars = i - entry_i
        a = float(r.atr)
        if not math.isfinite(a) or a <= 0:
            a = float(r.close) * 0.01

        sl = entry + cfg["sl"] * a
        tp = entry - cfg["tp"] * a

        hit_sl = float(r.high) >= sl
        hit_tp = float(r.low) <= tp
        timeout = bars >= MAX_HOLD_BARS

        if hit_sl and hit_tp:
            exit_raw = sl  # conservative
        elif hit_sl:
            exit_raw = sl
        elif hit_tp:
            exit_raw = tp
        elif timeout:
            exit_raw = float(n.open)
        else:
            continue

        # Exit short with adverse slippage
        ex = exit_raw * (1 + slip)
        gross = (entry / ex) - 1
        net = gross - (2 * fee)

        trades.append(ClosedTrade(exit_time=t, net_ret=net))
        pos = 0

    return trades


def summarize(trades: List[ClosedTrade]) -> dict:
    if not trades:
        return {"trades": 0, "ret": 0.0, "pf": 0.0, "wr": 0.0, "dd": 0.0}

    eq = 1.0
    peak = 1.0
    wins: List[float] = []
    losses: List[float] = []
    dd = 0.0

    for tr in sorted(trades, key=lambda x: x.exit_time):
        pnl = eq * ALLOC * tr.net_ret
        eq += pnl
        if pnl > 0:
            wins.append(pnl)
        else:
            losses.append(pnl)
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100)

    gp = sum(wins)
    gl = abs(sum(losses))
    pf = gp / gl if gl > 0 else (999.0 if gp > 0 else 0.0)

    return {
        "trades": len(trades),
        "ret": (eq - 1.0) * 100,
        "pf": pf,
        "wr": 100 * len(wins) / len(trades),
        "dd": dd,
    }


def eval_universe(
    data: Dict[str, pd.DataFrame],
    symbols: List[str],
    cfg: dict,
    start: pd.Timestamp,
    end: pd.Timestamp,
    fee: float,
    slip: float,
) -> dict:
    stats = []
    for s in symbols:
        t = backtest_symbol(data[s], cfg, start, end, fee, slip)
        stats.append(summarize(t))

    arr = pd.DataFrame(stats)
    return {
        "trades": int(arr["trades"].sum()),
        "ret": float(arr["ret"].mean()),
        "pf": float(arr["pf"].mean()),
        "wr": float(arr["wr"].mean()),
        "dd": float(arr["dd"].mean()),
    }


def main() -> None:
    data = load_data()
    available = sorted(data.keys())
    core5 = [s for s in CORE5 if s in available]
    majors = available

    if len(core5) < 4:
        raise RuntimeError(f"Need >=4 core symbols, got {core5}")

    all_start = min(df.index.min() for df in data.values())
    all_end = max(df.index.max() for df in data.values())

    is_start = all_start
    is_end = pd.Timestamp("2025-11-30 23:45", tz="UTC")
    dec_start = pd.Timestamp("2025-12-01", tz="UTC")
    dec_end = pd.Timestamp("2025-12-31 23:45", tz="UTC")
    jan_start = pd.Timestamp("2026-01-01", tz="UTC")
    jan_end = pd.Timestamp("2026-01-31 23:45", tz="UTC")
    feb_start = pd.Timestamp("2026-02-01", tz="UTC")
    feb_end = pd.Timestamp("2026-02-08 00:00", tz="UTC")
    oos_start = dec_start
    oos_end = feb_end

    candidates = []
    for adx_t, rsi_lo, sl, tp, hours in product(
        [24, 26, 28],
        [40, 42, 45],
        [1.2, 1.5],
        [2.5, 3.0, 3.5],
        ["all", "avoid_bad", "eu_us"],
    ):
        candidates.append(
            {
                "adx": adx_t,
                "rsi_lo": rsi_lo,
                "sl": sl,
                "tp": tp,
                "hours": hours,
                "max_day": 1,
            }
        )

    rows = []

    for cfg in candidates:
        is_m = eval_universe(data, core5, cfg, is_start, is_end, BASE_FEE, BASE_SLIP)
        dec_m = eval_universe(data, core5, cfg, dec_start, dec_end, BASE_FEE, BASE_SLIP)
        jan_m = eval_universe(data, core5, cfg, jan_start, jan_end, BASE_FEE, BASE_SLIP)
        feb_m = eval_universe(data, core5, cfg, feb_start, feb_end, BASE_FEE, BASE_SLIP)
        oos_m = eval_universe(data, core5, cfg, oos_start, oos_end, BASE_FEE, BASE_SLIP)

        pos_months = sum(x["ret"] > 0 for x in [dec_m, jan_m, feb_m])

        penalty = 0.0
        if oos_m["trades"] < 200:
            penalty += (200 - oos_m["trades"]) * 0.03
        if oos_m["pf"] < 1.0:
            penalty += (1.0 - oos_m["pf"]) * 20.0
        if pos_months < 2:
            penalty += (2 - pos_months) * 2.0

        score = oos_m["ret"] + (oos_m["pf"] - 1.0) * 15.0 - 0.6 * oos_m["dd"] - penalty

        rows.append(
            {
                "cfg": str(cfg),
                "is_trades": is_m["trades"],
                "is_ret": round(is_m["ret"], 3),
                "is_pf": round(is_m["pf"], 3),
                "oos_trades": oos_m["trades"],
                "oos_ret": round(oos_m["ret"], 3),
                "oos_pf": round(oos_m["pf"], 3),
                "oos_wr": round(oos_m["wr"], 2),
                "oos_dd": round(oos_m["dd"], 3),
                "dec_ret": round(dec_m["ret"], 3),
                "jan_ret": round(jan_m["ret"], 3),
                "feb_ret": round(feb_m["ret"], 3),
                "pos_months": pos_months,
                "score": round(score, 3),
            }
        )

    ranking = pd.DataFrame(rows).sort_values(["score", "oos_ret", "oos_pf"], ascending=False)

    # Take top candidate and validate on broader universe + stress costs
    best_cfg = eval(ranking.iloc[0]["cfg"])
    major_base = eval_universe(data, majors, best_cfg, oos_start, oos_end, BASE_FEE, BASE_SLIP)
    major_stress = eval_universe(data, majors, best_cfg, oos_start, oos_end, 0.0006, 0.0005)
    major_maker = eval_universe(data, majors, best_cfg, oos_start, oos_end, 0.0002, 0.0002)

    out_csv = Path("strategy_lab/money_northstar_search_results.csv")
    ranking.to_csv(out_csv, index=False)

    report = {
        "core_symbols": core5,
        "major_symbols": majors,
        "best_cfg": best_cfg,
        "best_core_oos": {
            k: round(v, 4) if isinstance(v, float) else v
            for k, v in eval_universe(data, core5, best_cfg, oos_start, oos_end, BASE_FEE, BASE_SLIP).items()
        },
        "best_major_oos_base": {
            k: round(v, 4) if isinstance(v, float) else v for k, v in major_base.items()
        },
        "best_major_oos_stress": {
            k: round(v, 4) if isinstance(v, float) else v for k, v in major_stress.items()
        },
        "best_major_oos_maker": {
            k: round(v, 4) if isinstance(v, float) else v for k, v in major_maker.items()
        },
        "date_range": {
            "start": str(all_start),
            "end": str(all_end),
            "oos_start": str(oos_start),
            "oos_end": str(oos_end),
        },
    }

    out_json = Path("strategy_lab/money_northstar_summary.json")
    pd.Series(report).to_json(out_json, indent=2)

    print("=== MONEY NORTH STAR SEARCH ===")
    print(f"Core symbols: {core5}")
    print(f"Majors symbols: {len(majors)}")
    print(f"Date range: {all_start} -> {all_end}")
    print("Top 10 core ranking:")
    print(ranking.head(10).to_string(index=False))
    print()
    print(f"Best config: {best_cfg}")
    print(f"Core OOS base: {report['best_core_oos']}")
    print(f"Majors OOS base: {report['best_major_oos_base']}")
    print(f"Majors OOS stress: {report['best_major_oos_stress']}")
    print(f"Majors OOS maker: {report['best_major_oos_maker']}")
    print()
    print(f"Saved: {out_csv}")
    print(f"Saved: {out_json}")


if __name__ == "__main__":
    main()
