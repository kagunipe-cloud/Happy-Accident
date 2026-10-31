"""Indicator feature flags (mirrors dashboard logic, no Streamlit)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.load_data import LEG_COLS, W_COLS


def mixed_w_mask(df: pd.DataFrame) -> pd.Series:
    up = (df["W_call_add"] > 0) | (df["W_put_add"] > 0)
    dn = (df["W_call_remove"] > 0) | (df["W_put_remove"] > 0)
    return up & dn


def mixed_leg_mask(df: pd.DataFrame) -> pd.Series:
    return ((df["C_add"] > 0) & (df["C_remove"] < 0)) | ((df["P_add"] > 0) & (df["P_remove"] < 0))


def add_flow_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["mixed_w"] = mixed_w_mask(out)
    out["mixed_leg"] = mixed_leg_mask(out)
    out["w_total"] = out[W_COLS].sum(axis=1)
    out["w_add_side"] = out["W_call_add"] + out["W_put_add"]
    out["w_remove_side"] = out["W_call_remove"] + out["W_put_remove"]
    out["leg_l1"] = out[LEG_COLS].abs().sum(axis=1)
    out["leg_add_l1"] = out["C_add"] + out["P_add"]
    out["leg_remove_l1"] = out["C_remove"].abs() + out["P_remove"].abs()

    out["w_call"] = out["W_call_add"] + out["W_call_remove"]
    out["w_put"] = out["W_put_add"] + out["W_put_remove"]
    out["leg_call_l1"] = out["C_add"] + out["C_remove"].abs()
    out["leg_put_l1"] = out["P_add"] + out["P_remove"].abs()
    out["mixed_w_call"] = (out["W_call_add"] > 0) & (out["W_call_remove"] > 0)
    out["mixed_w_put"] = (out["W_put_add"] > 0) & (out["W_put_remove"] > 0)
    out["mixed_leg_call"] = (out["C_add"] > 0) & (out["C_remove"] < 0)
    out["mixed_leg_put"] = (out["P_add"] > 0) & (out["P_remove"] < 0)
    out["put_add_gt_call"] = out["P_add"] > out["C_add"]
    return out


def trailing_spike_mask(series: pd.Series, *, window: int = 252, quantile: float = 0.99) -> pd.Series:
    """True when series exceeds trailing quantile (prior days only — no same-day leak)."""
    s = pd.to_numeric(series, errors="coerce")
    thresh = s.shift(1).rolling(window, min_periods=60).quantile(quantile)
    return s > thresh
