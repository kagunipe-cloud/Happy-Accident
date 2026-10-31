"""CME Globex trade-date session boundaries (not UTC calendar days)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

# ES / CL Globex: trade date rolls at 5:00 PM US/Central (CME equity index convention).
CME_TZ = ZoneInfo("America/Chicago")
SESSION_ROLL_HOUR = 17  # 17:00 CT — trade_date T = (T-1) 17:00 CT → T 17:00 CT


def ts_to_trade_date(ts: pd.Timestamp) -> date:
    """Map an event timestamp to CME trade date."""
    ts = pd.Timestamp(ts).tz_convert(CME_TZ)
    if ts.hour >= SESSION_ROLL_HOUR:
        return (ts + timedelta(days=1)).date()
    return ts.date()


def session_bounds_utc(trade_date: date) -> tuple[pd.Timestamp, pd.Timestamp]:
    """
    Half-open UTC interval [start, end) for CME trade_date.
    Example: trade_date 2024-06-03 = Sun 6/2 5pm CT → Mon 6/3 5pm CT.
    """
    start_local = datetime.combine(
        trade_date - timedelta(days=1), time(SESSION_ROLL_HOUR, 0), tzinfo=CME_TZ
    )
    end_local = datetime.combine(trade_date, time(SESSION_ROLL_HOUR, 0), tzinfo=CME_TZ)
    start = pd.Timestamp(start_local).tz_convert("UTC")
    end = pd.Timestamp(end_local).tz_convert("UTC")
    return start, end


def session_bounds_iso(trade_date: date) -> tuple[str, str]:
    """ISO strings for Databento API."""
    start, end = session_bounds_utc(trade_date)
    return start.isoformat().replace("+00:00", "Z"), end.isoformat().replace("+00:00", "Z")


def stats_ref_date(series: pd.Series) -> pd.Series:
    """Normalize Databento statistics ts_ref to python date (CME trade date)."""
    return pd.to_datetime(series, utc=True).dt.date


def filter_statistics_to_trade_date(df: pd.DataFrame, trade_date: date) -> pd.DataFrame:
    """
    Keep EOD statistics rows for a CME trade date.

    Modern GLBX statistics use ts_ref == trade_date. Historical open-interest (stat_type 9)
    often has NaT ts_ref; those rows are matched by ts_event within the Globex session.
    """
    if df.empty:
        return df
    ref = stats_ref_date(df["ts_ref"])
    by_ref = ref == trade_date
    nat = df["ts_ref"].isna()
    if not nat.any():
        return df.loc[by_ref]
    if not (~nat).any():
        return filter_to_trade_date(df, trade_date, ts_col="ts_event")
    sess = filter_to_trade_date(df.loc[nat], trade_date, ts_col="ts_event")
    keep = by_ref | df.index.isin(sess.index)
    return df.loc[keep]


def filter_to_trade_date(df: pd.DataFrame, trade_date: date, *, ts_col: str = "ts") -> pd.DataFrame:
    """Keep rows whose event time falls in this Globex session."""
    if df.empty:
        return df
    out = df.copy()
    out["_trade_date"] = pd.to_datetime(out[ts_col], utc=True).map(ts_to_trade_date)
    return out.loc[out["_trade_date"] == trade_date].drop(columns=["_trade_date"])
