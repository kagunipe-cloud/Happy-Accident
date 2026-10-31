"""Rich-edge guards in compute_prem_by_expiry_side."""

from __future__ import annotations

import pandas as pd

from pipeline.compute import compute_prem_by_expiry_side


def test_short_dte_excluded_from_rich_edge() -> None:
    """1-DTE OTM prints must not dominate prem/W via tiny theo."""
    expiry = pd.Timestamp("2014-12-19 14:30:00", tz="UTC")
    ts = pd.Timestamp("2014-12-18 15:00:00", tz="UTC")
    trades = pd.DataFrame(
        {
            "ts": [ts],
            "expiry": [expiry],
            "strike": [2015.0],
            "side": ["put"],
            "price": [1.70],
            "size": [1000],
            "multiplier": [50.0],
        }
    )
    sigma_yday = pd.DataFrame(
        {
            "expiry": [expiry],
            "strike": [2015.0],
            "side": ["put"],
            "sigma": [0.15],
        }
    )
    fut_by_ts = pd.Series(
        [2059.0, 2059.0],
        index=pd.DatetimeIndex(
            [pd.Timestamp("2014-12-18 00:00:00", tz="UTC"), ts],
            tz="UTC",
        ),
    )
    out = compute_prem_by_expiry_side(trades, sigma_yday=sigma_yday, fut_by_ts=fut_by_ts, r=0.05)
    assert out.empty


def test_normal_dte_rich_trade_counts() -> None:
    expiry = pd.Timestamp("2015-03-20 13:30:00", tz="UTC")
    ts = pd.Timestamp("2015-02-01 15:00:00", tz="UTC")
    trades = pd.DataFrame(
        {
            "ts": [ts],
            "expiry": [expiry],
            "strike": [2000.0],
            "side": ["put"],
            "price": [45.0],
            "size": [10],
            "multiplier": [50.0],
        }
    )
    sigma_yday = pd.DataFrame(
        {
            "expiry": [expiry],
            "strike": [2000.0],
            "side": ["put"],
            "sigma": [0.18],
        }
    )
    fut_by_ts = pd.Series(
        [2050.0, 2050.0],
        index=pd.DatetimeIndex(
            [pd.Timestamp("2015-02-01 00:00:00", tz="UTC"), ts],
            tz="UTC",
        ),
    )
    out = compute_prem_by_expiry_side(trades, sigma_yday=sigma_yday, fut_by_ts=fut_by_ts, r=0.05)
    assert len(out) == 1
    assert out.iloc[0]["edge_dollars"] > 0
