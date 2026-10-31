"""Price location vs trailing range (e.g. near multi-month high/low)."""

from __future__ import annotations

import pandas as pd


def near_close_roll_high(
    df: pd.DataFrame,
    lookback: int,
    *,
    pct: float = 0.02,
    price_col: str = "close",
    high_col: str = "high",
) -> pd.Series:
    """Close within ``pct`` of trailing ``lookback``-session max of highs (includes current bar)."""
    roll_high = df[high_col].rolling(lookback, min_periods=lookback).max()
    return df[price_col] >= roll_high * (1.0 - pct)


def near_close_roll_low(
    df: pd.DataFrame,
    lookback: int,
    *,
    pct: float = 0.02,
    price_col: str = "close",
    low_col: str = "low",
) -> pd.Series:
    """Close within ``pct`` of trailing ``lookback``-session min of lows (includes current bar)."""
    roll_low = df[low_col].rolling(lookback, min_periods=lookback).min()
    return df[price_col] <= roll_low * (1.0 + pct)


def add_near_extreme_flags(
    df: pd.DataFrame,
    *,
    lookback: int = 63,
    pct: float = 0.02,
    price_col: str = "close",
    high_col: str = "high",
    low_col: str = "low",
) -> pd.DataFrame:
    """
    Tag days where close is within ``pct`` of the trailing ``lookback``-day high or low.

    Uses rolling max of **high** and min of **low** (inclusive of current bar — EOD view).
    """
    out = df.copy()
    if price_col not in out.columns:
        raise ValueError(f"missing {price_col}")
    if high_col not in out.columns or low_col not in out.columns:
        raise ValueError("need high/low for rolling range")

    roll_high = out[high_col].rolling(lookback, min_periods=lookback).max()
    roll_low = out[low_col].rolling(lookback, min_periods=lookback).min()
    close = out[price_col]

    out["roll_high"] = roll_high
    out["roll_low"] = roll_low
    out["pct_from_roll_high"] = (roll_high - close) / roll_high
    out["pct_from_roll_low"] = (close - roll_low) / roll_low

    out["near_roll_high"] = close >= roll_high * (1.0 - pct)
    out["near_roll_low"] = close <= roll_low * (1.0 + pct)
    out["near_extreme"] = out["near_roll_high"] | out["near_roll_low"]
    out["extreme_side"] = pd.Series("neither", index=out.index, dtype="string")
    both = out["near_roll_high"] & out["near_roll_low"]
    out.loc[out["near_roll_high"] & ~both, "extreme_side"] = "high"
    out.loc[out["near_roll_low"] & ~both, "extreme_side"] = "low"
    out.loc[both, "extreme_side"] = "both"

    return out
