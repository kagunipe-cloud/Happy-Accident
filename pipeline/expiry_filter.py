"""Drop ΔOI on option series expiring the current CME trade date (roll / lifecycle)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from pipeline.session import CME_TZ


def expiry_cme_date(expiry: pd.Timestamp) -> date:
    """Calendar date of expiration in US/Central (matches CME listing convention)."""
    ts = pd.Timestamp(expiry)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts.tz_convert(CME_TZ).date()


def expires_on_trade_date(expiry: pd.Timestamp, trade_date: date) -> bool:
    """True if expiration calendar date (CT) equals this CME trade date."""
    return expiry_cme_date(expiry) == trade_date


def strip_expiring_oi_delta(oi_delta: pd.DataFrame, trade_date: date) -> pd.DataFrame:
    """
    Remove contract-level ΔOI for series expiring this trade date before leg aggregation.

    Does not mutate trades / prem — expiring lines get oi=0 in ``compute_daily`` merge.
    """
    if oi_delta.empty or "expiry" not in oi_delta.columns:
        return oi_delta
    exp = pd.to_datetime(oi_delta["expiry"], utc=True)
    keep = ~exp.map(lambda e: expires_on_trade_date(e, trade_date))
    return oi_delta.loc[keep].copy()

