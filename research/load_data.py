"""Load merged indicator + underlying for research (no Streamlit)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"

LEG_COLS = ["C_add", "C_remove", "P_add", "P_remove"]
W_COLS = ["W_call_add", "W_call_remove", "W_put_add", "W_put_remove"]


def _sanitize_indicator(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in LEG_COLS + W_COLS:
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce").replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return out


def load_merged(symbol: str) -> pd.DataFrame:
    sym_dir = DATA_DIR / symbol
    daily_path = sym_dir / "daily.csv"
    ul_path = sym_dir / "underlying.csv"
    if not daily_path.exists():
        raise FileNotFoundError(daily_path)
    ind = pd.read_csv(daily_path)
    ind["date"] = pd.to_datetime(ind["date"])
    ind = _sanitize_indicator(ind.sort_values("date").reset_index(drop=True))
    if not ul_path.exists():
        return ind
    ul = pd.read_csv(ul_path)
    ul["date"] = pd.to_datetime(ul["date"])
    ul = ul.sort_values("date").reset_index(drop=True)
    return ind.merge(ul, on="date", how="left")


def ratio_log(num: float, den: float, eps: float = 1.0) -> float | None:
    if num <= 0 or den <= 0:
        return None
    return math.log((num + eps) / (den + eps))


def add_derived_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["net_call"] = out["C_add"] + out["C_remove"]
    out["net_put"] = out["P_add"] + out["P_remove"]
    out["log_P_add_C_add"] = [
        ratio_log(p, c) if ratio_log(p, c) is not None else np.nan
        for p, c in zip(out["P_add"], out["C_add"], strict=True)
    ]
    out["log_P_remove_C_remove"] = [
        ratio_log(abs(p), abs(c)) if p < 0 and c < 0 else np.nan
        for p, c in zip(out["P_remove"], out["C_remove"], strict=True)
    ]
    if "close" in out.columns:
        out["fwd_ret_5d"] = out["close"].shift(-5) / out["close"] - 1.0
        out["fwd_ret_20d"] = out["close"].shift(-20) / out["close"] - 1.0
    return out
