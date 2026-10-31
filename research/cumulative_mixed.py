"""Rolling cumulative flow on mixed-W (and signed non-mixed) days."""

from __future__ import annotations

import pandas as pd

from research.signals import add_flow_features


def add_cumulative_mixed_features(df: pd.DataFrame, *, window: int = 10) -> pd.DataFrame:
    """
    Mixed-W day: rich edge-$ in both ΔOI-up and ΔOI-down W buckets same session.

    Per day contributions (then rolling sum over ``window`` sessions, inclusive of today
    for EOD view — use shift(1) on rolls if you want prior-only for signals):

    - ``mixed_w_w_total``: W total on mixed-W days, 0 otherwise → rolling sum
    - ``mixed_w_put_minus_call``: (W_put − W_call) on mixed-W days only
    - ``signed_mixed_w_total``: +W total on mixed-W days, −W total on non-mixed days
    - ``signed_put_minus_call``: ±(W_put − W_call) with same sign rule
    """
    out = add_flow_features(df)
    mixed = out["mixed_w"].astype(bool)

    out["mixed_w_w_total"] = out["w_total"].where(mixed, 0.0)
    out["mixed_w_put_minus_call"] = (out["w_put"] - out["w_call"]).where(mixed, 0.0)
    out["mixed_w_add_minus_remove"] = (out["w_add_side"] - out["w_remove_side"]).where(mixed, 0.0)

    out["signed_mixed_w_total"] = out["w_total"].where(mixed, -out["w_total"])
    out["signed_put_minus_call"] = (out["w_put"] - out["w_call"]).where(
        mixed, -(out["w_put"] - out["w_call"])
    )

    roll_cols = [
        "mixed_w_w_total",
        "mixed_w_put_minus_call",
        "mixed_w_add_minus_remove",
        "signed_mixed_w_total",
        "signed_put_minus_call",
        "mixed_w",  # count of mixed-W days in window
    ]
    for col in roll_cols:
        if col == "mixed_w":
            out[f"roll_{window}d_mixed_w_days"] = (
                out["mixed_w"].astype(float).rolling(window, min_periods=1).sum()
            )
        else:
            out[f"roll_{window}d_{col}"] = out[col].rolling(window, min_periods=1).sum()

    return out


def precursor_roll_at(df: pd.DataFrame, anchor_i: int, col: str) -> float:
    """Value of rolling cumulative column on last precursor day (t-1)."""
    if anchor_i < 1:
        return float("nan")
    return float(df[col].iloc[anchor_i - 1])
