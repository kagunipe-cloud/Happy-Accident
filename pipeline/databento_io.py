"""Fetch and normalize GLBX.MDP3 data via Databento."""

from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any

import pandas as pd

from pipeline.black76 import implied_vol
from pipeline.config import DATASET, PRICE_SCALE, PRODUCTS, ProductConfig
from pipeline.env import load_project_env
from pipeline.expiry_filter import strip_expiring_oi_delta
from pipeline.session import (
    filter_statistics_to_trade_date,
    filter_to_trade_date,
    session_bounds_iso,
    session_bounds_utc,
)

load_project_env()

try:
    import databento as db
except ImportError:  # pragma: no cover
    db = None  # type: ignore

STAT_OPEN_INTEREST = 9
STAT_SETTLEMENT = 3  # settlement price on GLBX statistics schema


def _client() -> Any:
    if db is None:
        raise RuntimeError("Install databento: pip install databento")
    key = os.environ.get("DATABENTO_API_KEY")
    if not key:
        raise RuntimeError("Set DATABENTO_API_KEY in the environment")
    return db.Historical(key)


def _parse_date(d: str | date) -> date:
    if isinstance(d, date):
        return d
    return date.fromisoformat(d)


def _definitions(client: Any, trade_date: date) -> pd.DataFrame:
    start, end = session_bounds_iso(trade_date)
    df = client.timeseries.get_range(
        dataset=DATASET,
        schema="definition",
        symbols="ALL_SYMBOLS",
        start=start,
        end=end,
    ).to_df()
    return df


def _filter_options(def_df: pd.DataFrame, cfg: ProductConfig) -> pd.DataFrame:
    df = def_df.copy()
    if "group" in df.columns:
        df = df[df["group"] == cfg.opt_group]
    if "instrument_class" in df.columns:
        df = df[df["instrument_class"].isin(["C", "P", "K", "J"])]
    return df


def _side_from_row(row: pd.Series) -> str:
    ic = str(row.get("instrument_class", "")).upper()
    if ic in {"C", "CALL"}:
        return "call"
    if ic in {"P", "PUT"}:
        return "put"
    # CME codes: often C/P in raw_symbol; fallback on put/call flag if present
    if row.get("put_call") == "C":
        return "call"
    if row.get("put_call") == "P":
        return "put"
    return "call" if " C" in str(row.get("raw_symbol", "")) else "put"


def _instrument_table(def_df: pd.DataFrame, cfg: ProductConfig) -> pd.DataFrame:
    opts = _filter_options(def_df, cfg)
    if opts.empty:
        return pd.DataFrame(columns=["instrument_id", "expiry", "strike", "side", "multiplier"])

    rows = []
    for _, r in opts.iterrows():
        expiry = pd.to_datetime(r.get("expiration"), utc=True)
        strike = float(r.get("strike_price", 0)) * PRICE_SCALE if r.get("strike_price") else float("nan")
        if pd.isna(strike):
            continue
        rows.append(
            {
                "instrument_id": int(r["instrument_id"]),
                "expiry": expiry,
                "strike": strike,
                "side": _side_from_row(r),
                "multiplier": cfg.option_multiplier,
            }
        )
    return pd.DataFrame(rows)


def _statistics_for_trade_date(
    client: Any,
    trade_date: date,
    inst: pd.DataFrame,
    stat_type: int,
) -> pd.DataFrame:
    if inst.empty:
        return pd.DataFrame(columns=["instrument_id"])
    start, end = session_bounds_utc(trade_date)
    # EOD statistics may publish shortly after session roll.
    end_fetch = end + pd.Timedelta(hours=12)
    stats = client.timeseries.get_range(
        dataset=DATASET,
        schema="statistics",
        symbols="ALL_SYMBOLS",
        start=start.isoformat().replace("+00:00", "Z"),
        end=end_fetch.isoformat().replace("+00:00", "Z"),
    ).to_df()
    stats = stats[stats["stat_type"] == stat_type]
    stats = stats[stats["instrument_id"].isin(inst["instrument_id"])]
    if stats.empty:
        return pd.DataFrame(columns=["instrument_id"])
    if "ts_ref" in stats.columns:
        stats = filter_statistics_to_trade_date(stats, trade_date)
    if stats.empty:
        return pd.DataFrame(columns=["instrument_id"])
    return stats.sort_values("ts_event").groupby("instrument_id", as_index=False).last()


def _statistics_oi(client: Any, trade_date: date, inst: pd.DataFrame) -> pd.DataFrame:
    stats = _statistics_for_trade_date(client, trade_date, inst, STAT_OPEN_INTEREST)
    if stats.empty:
        return pd.DataFrame(columns=["instrument_id", "oi"])
    return stats.rename(columns={"quantity": "oi"})[["instrument_id", "oi"]]


def _statistics_settlement(client: Any, trade_date: date, inst: pd.DataFrame) -> pd.DataFrame:
    stats = _statistics_for_trade_date(client, trade_date, inst, STAT_SETTLEMENT)
    if stats.empty:
        return pd.DataFrame(columns=["instrument_id", "settle"])
    stats["settle"] = stats["price"].astype(float) * PRICE_SCALE
    return stats[["instrument_id", "settle"]]


def _oi_by_contract(inst: pd.DataFrame, oi: pd.DataFrame) -> pd.DataFrame:
    m = inst.merge(oi, on="instrument_id", how="left")
    m["oi"] = m["oi"].fillna(0)
    return m.groupby(["expiry", "strike", "side"], as_index=False)["oi"].sum()


def _oi_delta(
    inst_t: pd.DataFrame,
    oi_t: pd.DataFrame,
    inst_prev: pd.DataFrame,
    oi_tm1: pd.DataFrame,
) -> pd.DataFrame:
    """Match contracts on (expiry, strike, side); instrument_id is not stable across days."""
    cur = _oi_by_contract(inst_t, oi_t)
    prev = _oi_by_contract(inst_prev, oi_tm1).rename(columns={"oi": "oi_prev"})
    m = cur.merge(prev, on=["expiry", "strike", "side"], how="outer").fillna(0)
    m["oi_delta"] = m["oi"] - m["oi_prev"]
    return m[["expiry", "strike", "side", "oi_delta"]]


def _prior_session(
    client: Any,
    trade_date: date,
    cfg: ProductConfig,
    *,
    max_skip: int = 7,
) -> tuple[date, pd.DataFrame, pd.DataFrame]:
    for offset in range(1, max_skip + 1):
        d_prev = trade_date - timedelta(days=offset)
        def_prev = _definitions(client, d_prev)
        inst_prev = _instrument_table(def_prev, cfg)
        if not inst_prev.empty:
            return d_prev, inst_prev, def_prev
    raise RuntimeError(f"No prior GLBX session within {max_skip} calendar days of {trade_date}")


def _fetch_trades(client: Any, trade_date: date, inst: pd.DataFrame) -> pd.DataFrame:
    if inst.empty:
        return pd.DataFrame(columns=["ts", "expiry", "strike", "side", "price", "size", "multiplier"])
    start, end = session_bounds_iso(trade_date)
    ids = inst["instrument_id"].astype(int).tolist()
    # Batch instrument IDs to avoid huge single requests (v0: cap for dev)
    frames = []
    chunk = 500
    for i in range(0, len(ids), chunk):
        batch_ids = ids[i : i + chunk]
        raw = client.timeseries.get_range(
            dataset=DATASET,
            schema="trades",
            symbols=batch_ids,
            stype_in="instrument_id",
            start=start,
            end=end,
        ).to_df()
        if not raw.empty:
            frames.append(raw)
    if not frames:
        return pd.DataFrame(columns=["ts", "expiry", "strike", "side", "price", "size", "multiplier"])
    trades = pd.concat(frames, ignore_index=True)
    trades = trades.merge(inst, on="instrument_id", how="inner")
    trades["ts"] = pd.to_datetime(trades["ts_event"], utc=True)
    trades["price"] = trades["price"].astype(float) * PRICE_SCALE
    trades["size"] = trades["size"].astype(float)
    trades = filter_to_trade_date(trades, trade_date, ts_col="ts")
    return trades[["ts", "expiry", "strike", "side", "price", "size", "multiplier"]]


def _fetch_futures_prices(client: Any, trade_date: date, cfg: ProductConfig) -> pd.Series:
    start, end = session_bounds_iso(trade_date)
    raw = client.timeseries.get_range(
        dataset=DATASET,
        schema="trades",
        symbols=cfg.fut_parent,
        stype_in="parent",
        start=start,
        end=end,
    ).to_df()
    if raw.empty:
        return pd.Series(dtype=float)
    s = raw.copy()
    s["ts"] = pd.to_datetime(s["ts_event"], utc=True)
    s["price"] = s["price"].astype(float) * PRICE_SCALE
    s = s.sort_values("ts")
    s = filter_to_trade_date(s, trade_date, ts_col="ts")
    return s.set_index("ts")["price"]


def _fetch_underlying_ohlc(client: Any, trade_date: date, cfg: ProductConfig) -> dict[str, float]:
    """Session OHLC from Globex-window futures trades (not UTC ohlcv-1d)."""
    fut = _fetch_futures_prices(client, trade_date, cfg)
    if fut.empty:
        return {}
    return {
        "open": float(fut.iloc[0]),
        "high": float(fut.max()),
        "low": float(fut.min()),
        "close": float(fut.iloc[-1]),
        "volume": 0.0,
    }


def _sigma_yday(
    inst_prev: pd.DataFrame,
    settle_prev: pd.DataFrame,
    fut_prev: pd.Series,
    trade_date_prev: date,
    r: float,
) -> pd.DataFrame:
    m = inst_prev.merge(settle_prev, on="instrument_id", how="inner")
    if m.empty or fut_prev.empty:
        return pd.DataFrame(columns=["expiry", "strike", "side", "sigma"])

    f_ref = float(fut_prev.iloc[-1])
    _, session_end = session_bounds_utc(trade_date_prev)

    sigmas = []
    for row in m.itertuples(index=False):
        t_years = max((row.expiry - session_end).total_seconds(), 0.0) / (365.25 * 24 * 3600)
        is_call = row.side == "call"
        sig = implied_vol(row.settle, f_ref, row.strike, t_years, is_call=is_call, r=r)
        if sig is not None:
            sigmas.append(
                {"expiry": row.expiry, "strike": row.strike, "side": row.side, "sigma": sig}
            )
    return pd.DataFrame(sigmas)


def fetch_and_prepare(
    root: str,
    day: str | date,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.Series, pd.DataFrame, dict[str, float], date]:
    """
    Returns (trades, sigma_yday, fut_series_today, oi_expiry_side, underlying_ohlc, prior_trade_date).

    `day` is CME trade date (Globex 5pm CT roll), not UTC calendar date.
    """
    cfg = PRODUCTS[root.upper()]
    trade_date = _parse_date(day)
    client = _client()

    def_df = _definitions(client, trade_date)
    inst = _instrument_table(def_df, cfg)
    if inst.empty:
        raise RuntimeError(f"No {cfg.opt_group} option definitions for trade date {trade_date}")

    d_prev, inst_prev, _ = _prior_session(client, trade_date, cfg)

    oi_t = _statistics_oi(client, trade_date, inst)
    oi_tm1 = _statistics_oi(client, d_prev, inst_prev)

    oi_delta = _oi_delta(inst, oi_t, inst_prev, oi_tm1)
    oi_delta = strip_expiring_oi_delta(oi_delta, trade_date)
    oi_expiry = oi_delta.groupby(["expiry", "side"], as_index=False)["oi_delta"].sum().rename(
        columns={"oi_delta": "oi"}
    )

    settle_prev = _statistics_settlement(client, d_prev, inst_prev)
    fut_t = _fetch_futures_prices(client, trade_date, cfg)
    fut_prev = _fetch_futures_prices(client, d_prev, cfg)
    sigma = _sigma_yday(inst_prev, settle_prev, fut_prev, d_prev, cfg.r)

    trades = _fetch_trades(client, trade_date, inst)
    ohlc = _fetch_underlying_ohlc(client, trade_date, cfg)

    return trades, sigma, fut_t, oi_expiry, ohlc, d_prev
