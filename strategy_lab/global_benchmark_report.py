#!/usr/bin/env python3
"""Benchmark the current strategy against passive/systematic baselines."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import strategy_lab.profitable_strategy_hunt_targeted as t

PROFILE_PATH = Path("strategy_lab/recommended_strategy_money_v3.json")
REPORT_PATH = Path("strategy_lab/recommended_strategy_money_v3_test_report.json")
MONEY_SUMMARY_PATH = Path("strategy_lab/money_northstar_summary.json")

OUT_JSON = Path("strategy_lab/global_benchmark_report.json")
OUT_BASKET_CSV = Path("strategy_lab/global_benchmark_basket_details.csv")
OUT_SINGLE_CSV = Path("strategy_lab/global_benchmark_single_asset_details.csv")

OOS_START = pd.Timestamp("2025-12-01", tz="UTC")
OOS_END = pd.Timestamp("2026-02-08 00:00", tz="UTC")

BASE_FEE = 0.0004
BASE_SLIP = 0.0003
STRESS_FEE = 0.0006
STRESS_SLIP = 0.0005


def r6(x: float) -> float:
    return round(float(x), 6)


def load_px(path: Path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    if "open_time" in df.columns:
        df["open_time"] = pd.to_datetime(df["open_time"], utc=True, errors="coerce")
        df = df.set_index("open_time")
    elif "timestamp" in df.columns:
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
        df = df.set_index("timestamp")
    elif isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index, utc=True, errors="coerce")
    else:
        raise ValueError(f"Unsupported time index in {path}")
    keep = [c for c in ["open", "high", "low", "close", "volume"] if c in df.columns]
    df = df[keep].dropna().sort_index()
    return df


def slice_oos(df: pd.DataFrame) -> pd.DataFrame:
    d = df[(df.index >= OOS_START) & (df.index <= OOS_END)]
    if len(d) < 3:
        raise ValueError("Not enough rows in OOS slice")
    return d


def max_dd_from_close(close: pd.Series) -> float:
    eq = close / close.iloc[0]
    peak = eq.cummax()
    dd = (peak - eq) / peak
    return float(dd.max() * 100.0)


def ann_vol_sharpe(close: pd.Series) -> Dict[str, float]:
    r = close.pct_change().dropna()
    if len(r) < 2:
        return {"ann_vol": 0.0, "ann_sharpe": 0.0}
    scale = np.sqrt(365 * 24 * 4)  # 15m bars
    vol = float(r.std() * scale * 100.0)
    sharpe = float((r.mean() / r.std()) * scale) if r.std() > 0 else 0.0
    return {"ann_vol": vol, "ann_sharpe": sharpe}


def buy_hold_metrics(close: pd.Series, round_trip_cost: float) -> Dict[str, float]:
    gross = float((close.iloc[-1] / close.iloc[0] - 1.0) * 100.0)
    net = gross - (2.0 * round_trip_cost * 100.0)
    dd = max_dd_from_close(close)
    vs = ann_vol_sharpe(close)
    return {
        "ret_gross": gross,
        "ret_net": net,
        "dd": dd,
        "ret_over_dd": (net / dd) if dd > 0 else 0.0,
        "ann_vol": vs["ann_vol"],
        "ann_sharpe": vs["ann_sharpe"],
    }


def load_backtest_symbol(sym: str) -> pd.DataFrame:
    files = sorted(Path("backtest_cache").glob(f"{sym}_15m_*.parquet"))
    if not files:
        raise FileNotFoundError(f"Missing cache for {sym}")
    return load_px(files[0])


def basket_buy_hold(symbols: List[str], round_trip_cost: float) -> Dict:
    rows = []
    curves = []
    for sym in symbols:
        try:
            df = load_backtest_symbol(sym)
            d = slice_oos(df)
        except Exception:
            continue
        m = buy_hold_metrics(d["close"], round_trip_cost)
        rows.append(
            {
                "symbol": sym,
                "ret_gross": r6(m["ret_gross"]),
                "ret_net": r6(m["ret_net"]),
                "dd": r6(m["dd"]),
                "ret_over_dd": r6(m["ret_over_dd"]),
                "ann_vol": r6(m["ann_vol"]),
                "ann_sharpe": r6(m["ann_sharpe"]),
            }
        )
        curves.append((d["close"] / d["close"].iloc[0]).rename(sym))

    if not rows:
        return {"symbols_used": [], "agg": {}, "rows": []}

    detail = pd.DataFrame(rows).sort_values("ret_net", ascending=False)

    curve_df = pd.concat(curves, axis=1, join="inner")
    eq = curve_df.mean(axis=1)
    dd_eq = max_dd_from_close(eq)
    ann = ann_vol_sharpe(eq)
    basket_ret_gross = float((eq.iloc[-1] / eq.iloc[0] - 1.0) * 100.0)
    basket_ret_net = basket_ret_gross - (2.0 * round_trip_cost * 100.0)

    agg = {
        "symbols": int(len(detail)),
        "ret_net_avg_symbol": r6(detail["ret_net"].mean()),
        "ret_net_median_symbol": r6(detail["ret_net"].median()),
        "dd_avg_symbol": r6(detail["dd"].mean()),
        "dd_median_symbol": r6(detail["dd"].median()),
        "ret_over_dd_avg_symbol": r6(detail["ret_over_dd"].mean()),
        "eq_weight_curve_ret_net": r6(basket_ret_net),
        "eq_weight_curve_dd": r6(dd_eq),
        "eq_weight_curve_ret_over_dd": r6(basket_ret_net / dd_eq if dd_eq > 0 else 0.0),
        "eq_weight_curve_ann_vol": r6(ann["ann_vol"]),
        "eq_weight_curve_ann_sharpe": r6(ann["ann_sharpe"]),
    }
    return {"symbols_used": detail["symbol"].tolist(), "agg": agg, "rows": rows}


def single_asset_buy_hold(name: str, path: Path, round_trip_cost: float) -> Dict:
    df = load_px(path)
    d = slice_oos(df)
    m = buy_hold_metrics(d["close"], round_trip_cost)
    return {
        "name": name,
        "ret_net": r6(m["ret_net"]),
        "ret_gross": r6(m["ret_gross"]),
        "dd": r6(m["dd"]),
        "ret_over_dd": r6(m["ret_over_dd"]),
        "ann_vol": r6(m["ann_vol"]),
        "ann_sharpe": r6(m["ann_sharpe"]),
    }


def btc_ema200_trend(round_trip_cost: float) -> Dict:
    df = load_px(Path("data/cache/BTCUSDT_15m.parquet"))
    d = slice_oos(df).copy()
    d["ema200"] = d["close"].ewm(span=200, adjust=False).mean()
    d["pos"] = (d["close"] > d["ema200"]).astype(float)
    d["r"] = d["close"].pct_change().fillna(0.0)
    d["turn"] = d["pos"].diff().abs().fillna(0.0)
    d["cost"] = d["turn"] * round_trip_cost
    d["net_r"] = d["pos"].shift(1).fillna(0.0) * d["r"] - d["cost"]
    eq = (1.0 + d["net_r"]).cumprod()

    ret = float((eq.iloc[-1] - 1.0) * 100.0)
    dd = max_dd_from_close(eq)
    ann = ann_vol_sharpe(eq)

    return {
        "name": "BTC_ema200_trend",
        "ret_net": r6(ret),
        "dd": r6(dd),
        "ret_over_dd": r6(ret / dd if dd > 0 else 0.0),
        "ann_vol": r6(ann["ann_vol"]),
        "ann_sharpe": r6(ann["ann_sharpe"]),
        "trades_est": int(d["turn"].sum()),
    }


def strategy_eval(profile: Dict, report: Dict) -> Dict:
    cfg = {
        "kind": profile["signals"]["kind"],
        "hours": profile["execution"]["hour_filter"],
        "max_day": profile["risk"]["max_trades_per_symbol_per_day"],
        "ret": profile["signals"]["ret_12_threshold"],
        "vol": profile["signals"]["volume_z_threshold"],
        "sl": profile["risk"]["sl_atr_multiplier"],
        "tp": profile["risk"]["tp_atr_multiplier"],
    }
    all_data = t.load_data()
    symbols = [s for s in profile["universe"] if s in all_data]
    data = {s: all_data[s] for s in symbols}

    t.FEE, t.SLIP = BASE_FEE, BASE_SLIP
    oos_base = t.eval_cfg(data, cfg, OOS_START, OOS_END)
    t.FEE, t.SLIP = STRESS_FEE, STRESS_SLIP
    oos_stress = t.eval_cfg(data, cfg, OOS_START, OOS_END)

    # Keep both stored report metrics and live recompute for transparency.
    return {
        "symbols_used": symbols,
        "from_report": {
            "oos_base": report["oos_base"],
            "oos_stress": report["oos_stress"],
        },
        "recomputed": {
            "oos_base": {k: r6(v) if isinstance(v, float) else v for k, v in oos_base.items()},
            "oos_stress": {k: r6(v) if isinstance(v, float) else v for k, v in oos_stress.items()},
        },
    }


def main() -> None:
    profile = json.loads(PROFILE_PATH.read_text())
    report = json.loads(REPORT_PATH.read_text())
    money_summary = json.loads(MONEY_SUMMARY_PATH.read_text())

    strategy = strategy_eval(profile, report)

    strat_universe = profile["universe"]
    major_symbols = money_summary.get("major_symbols", [])

    basket_v3_base = basket_buy_hold(strat_universe, BASE_FEE + BASE_SLIP)
    basket_v3_stress = basket_buy_hold(strat_universe, STRESS_FEE + STRESS_SLIP)
    basket_major_base = basket_buy_hold(major_symbols, BASE_FEE + BASE_SLIP)
    basket_major_stress = basket_buy_hold(major_symbols, STRESS_FEE + STRESS_SLIP)

    singles = [
        single_asset_buy_hold("BTC_buy_hold", Path("data/cache/BTCUSDT_15m.parquet"), BASE_FEE + BASE_SLIP),
        single_asset_buy_hold("BTC_buy_hold_stress", Path("data/cache/BTCUSDT_15m.parquet"), STRESS_FEE + STRESS_SLIP),
        btc_ema200_trend(BASE_FEE + BASE_SLIP),
        btc_ema200_trend(STRESS_FEE + STRESS_SLIP),
    ]
    singles[2]["name"] = "BTC_ema200_trend_base"
    singles[3]["name"] = "BTC_ema200_trend_stress"

    # Strategy headline from official test report (base/stress).
    strat_base_ret = float(report["oos_base"]["ret"])
    strat_stress_ret = float(report["oos_stress"]["ret"])
    strat_base_dd = float(report["oos_base"]["dd"])
    strat_stress_dd = float(report["oos_stress"]["dd"])

    benchmark_rows = [
        {
            "name": "strategy_v3_base",
            "ret_net": r6(strat_base_ret),
            "dd": r6(strat_base_dd),
            "ret_over_dd": r6(strat_base_ret / strat_base_dd if strat_base_dd > 0 else 0.0),
        },
        {
            "name": "strategy_v3_stress",
            "ret_net": r6(strat_stress_ret),
            "dd": r6(strat_stress_dd),
            "ret_over_dd": r6(strat_stress_ret / strat_stress_dd if strat_stress_dd > 0 else 0.0),
        },
        {
            "name": "v3_universe_buy_hold_base",
            "ret_net": r6(basket_v3_base["agg"].get("ret_net_avg_symbol", 0.0)),
            "dd": r6(basket_v3_base["agg"].get("dd_avg_symbol", 0.0)),
            "ret_over_dd": r6(basket_v3_base["agg"].get("ret_over_dd_avg_symbol", 0.0)),
        },
        {
            "name": "v3_universe_buy_hold_stress",
            "ret_net": r6(basket_v3_stress["agg"].get("ret_net_avg_symbol", 0.0)),
            "dd": r6(basket_v3_stress["agg"].get("dd_avg_symbol", 0.0)),
            "ret_over_dd": r6(basket_v3_stress["agg"].get("ret_over_dd_avg_symbol", 0.0)),
        },
        {
            "name": "major13_buy_hold_base",
            "ret_net": r6(basket_major_base["agg"].get("ret_net_avg_symbol", 0.0)),
            "dd": r6(basket_major_base["agg"].get("dd_avg_symbol", 0.0)),
            "ret_over_dd": r6(basket_major_base["agg"].get("ret_over_dd_avg_symbol", 0.0)),
        },
        {
            "name": "major13_buy_hold_stress",
            "ret_net": r6(basket_major_stress["agg"].get("ret_net_avg_symbol", 0.0)),
            "dd": r6(basket_major_stress["agg"].get("dd_avg_symbol", 0.0)),
            "ret_over_dd": r6(basket_major_stress["agg"].get("ret_over_dd_avg_symbol", 0.0)),
        },
    ]
    benchmark_rows.extend(
        {"name": x["name"], "ret_net": x["ret_net"], "dd": x["dd"], "ret_over_dd": x["ret_over_dd"]}
        for x in singles
    )

    bench_df = pd.DataFrame(benchmark_rows).sort_values("ret_net", ascending=False)
    single_df = pd.DataFrame(singles)
    basket_detail_df = pd.concat(
        [
            pd.DataFrame(basket_v3_base["rows"]).assign(group="v3_universe_base"),
            pd.DataFrame(basket_v3_stress["rows"]).assign(group="v3_universe_stress"),
            pd.DataFrame(basket_major_base["rows"]).assign(group="major13_base"),
            pd.DataFrame(basket_major_stress["rows"]).assign(group="major13_stress"),
            bench_df.assign(group="headline"),
        ],
        ignore_index=True,
        sort=False,
    )

    basket_detail_df.to_csv(OUT_BASKET_CSV, index=False)
    single_df.to_csv(OUT_SINGLE_CSV, index=False)

    report_out = {
        "oos_window_utc": {"start": str(OOS_START), "end": str(OOS_END)},
        "cost_assumptions": {
            "base": {"fee": BASE_FEE, "slip": BASE_SLIP, "round_trip_total": BASE_FEE + BASE_SLIP},
            "stress": {"fee": STRESS_FEE, "slip": STRESS_SLIP, "round_trip_total": STRESS_FEE + STRESS_SLIP},
        },
        "strategy_v3": strategy,
        "benchmarks": {
            "headline_ranked_by_return": bench_df.to_dict(orient="records"),
            "v3_universe_buy_hold_base": basket_v3_base["agg"],
            "v3_universe_buy_hold_stress": basket_v3_stress["agg"],
            "major13_buy_hold_base": basket_major_base["agg"],
            "major13_buy_hold_stress": basket_major_stress["agg"],
            "single_assets": singles,
        },
        "money_examples": {
            "strategy_v3_base_on_50": r6(50.0 * strat_base_ret / 100.0),
            "strategy_v3_stress_on_50": r6(50.0 * strat_stress_ret / 100.0),
            "best_headline_on_50": r6(50.0 * float(bench_df.iloc[0]["ret_net"]) / 100.0),
        },
        "files": {
            "basket_details": str(OUT_BASKET_CSV),
            "single_details": str(OUT_SINGLE_CSV),
        },
    }
    OUT_JSON.write_text(json.dumps(report_out, indent=2))

    print("=== GLOBAL BENCHMARK REPORT ===")
    print(f"OOS: {OOS_START} -> {OOS_END}")
    print(f"Saved: {OUT_JSON}")
    print(f"Saved: {OUT_BASKET_CSV}")
    print(f"Saved: {OUT_SINGLE_CSV}")
    print("\nTop headline benchmarks by net return (%):")
    print(bench_df.to_string(index=False))


if __name__ == "__main__":
    main()
