"""Aggregate daily four legs + W from normalized OI and trade rows."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from pipeline.black76 import black76_price

# Rich-edge guards (see DECISIONS #5 — yday σ fair, but not on vanishing 0–2 DTE theos).
_MIN_THEO = 1e-4
_MAX_EDGE = 50.0
# Trades closer than this to expiration are excluded from prem / W (legs still use all ΔOI).
_MIN_DTE_DAYS_FOR_RICH = 3.0
# Option price floor (index points) when computing edge = price/theo - 1.
_MIN_THEO_POINTS_FOR_EDGE = 0.10
_SEC_PER_DAY = 86400.0
_DAYS_PER_YEAR = 365.25


@dataclass
class DailyOutput:
    date: str
    root: str
    C_add: float
    C_remove: float
    P_add: float
    P_remove: float
    W_call_add: float
    W_call_remove: float
    W_put_add: float
    W_put_remove: float


def oi_by_expiry_side(oi_df: pd.DataFrame) -> pd.DataFrame:
    """oi_df columns: expiry, side (call|put), oi_delta."""
    return (
        oi_df.groupby(["expiry", "side"], as_index=False)["oi_delta"]
        .sum()
        .rename(columns={"oi_delta": "oi"})
    )


def compute_prem_by_expiry_side(
    trades: pd.DataFrame,
    *,
    sigma_yday: pd.DataFrame,
    fut_by_ts: pd.Series,
    r: float,
    epsilon: float = 0.0,
) -> pd.DataFrame:
    """
    trades columns: ts, expiry, strike, side, price, size, multiplier
    sigma_yday columns: expiry, strike, side, sigma
    fut_by_ts: Series indexed by ts (UTC) with futures price F
    """
    if trades.empty:
        return pd.DataFrame(columns=["expiry", "side", "prem", "edge_dollars"])

    tdf = trades.copy()
    tdf["ts"] = pd.to_datetime(tdf["ts"], utc=True)
    sig = sigma_yday.copy()
    sig["expiry"] = pd.to_datetime(sig["expiry"], utc=True)

    merged = tdf.merge(sig, on=["expiry", "strike", "side"], how="left")
    merged = merged.dropna(subset=["sigma"])
    if merged.empty:
        return pd.DataFrame(columns=["expiry", "side", "prem", "edge_dollars"])

    f_vals: list[float] = []
    theo_vals: list[float] = []
    dte_days_vals: list[float] = []
    for row in merged.itertuples(index=False):
        ts = row.ts
        idx = fut_by_ts.index[fut_by_ts.index <= ts]
        if len(idx) == 0:
            f_vals.append(float("nan"))
            theo_vals.append(float("nan"))
            dte_days_vals.append(float("nan"))
            continue
        f = float(fut_by_ts.loc[idx[-1]])
        dte_days = max((row.expiry - ts).total_seconds(), 0.0) / _SEC_PER_DAY
        t_years = dte_days / _DAYS_PER_YEAR
        is_call = row.side == "call"
        theo = black76_price(f, row.strike, t_years, row.sigma, is_call=is_call, r=r)
        f_vals.append(f)
        theo_vals.append(theo)
        dte_days_vals.append(dte_days)

    merged["F"] = f_vals
    merged["theo"] = theo_vals
    merged["dte_days"] = dte_days_vals
    merged = merged.dropna(subset=["theo", "dte_days"])
    merged = merged[np.isfinite(merged["theo"]) & np.isfinite(merged["dte_days"])]
    merged = merged[merged["dte_days"] >= _MIN_DTE_DAYS_FOR_RICH]
    merged = merged[merged["theo"] >= _MIN_THEO]
    merged["theo_edge"] = np.maximum(merged["theo"], _MIN_THEO_POINTS_FOR_EDGE)
    merged["edge"] = merged["price"] / merged["theo_edge"] - 1.0
    merged = merged[np.isfinite(merged["edge"]) & (merged["edge"] > epsilon)]
    merged["edge"] = merged["edge"].clip(upper=_MAX_EDGE)
    if merged.empty:
        return pd.DataFrame(columns=["expiry", "side", "prem", "edge_dollars"])

    merged["dollar_vol"] = merged["price"] * merged["size"] * merged["multiplier"]
    merged["edge_dollars"] = merged["edge"] * merged["dollar_vol"]

    rows: list[dict] = []
    for (expiry, side), g in merged.groupby(["expiry", "side"]):
        dv = g["dollar_vol"].sum()
        prem = (g["edge"] * g["dollar_vol"]).sum() / dv if dv else 0.0
        rows.append(
            {
                "expiry": expiry,
                "side": side,
                "prem": prem,
                "edge_dollars": g["edge_dollars"].sum(),
            }
        )
    return pd.DataFrame(rows)


def compute_daily(
    *,
    date: str,
    root: str,
    oi_expiry: pd.DataFrame,
    prem_expiry: pd.DataFrame,
) -> DailyOutput:
    """Combine oi and prem tables keyed by (expiry, side)."""
    merged = oi_expiry.merge(
        prem_expiry,
        on=["expiry", "side"],
        how="outer",
    ).fillna({"oi": 0.0, "prem": 0.0, "edge_dollars": 0.0})

    def leg(side: str, oi_positive: bool) -> tuple[float, float]:
        sub = merged[merged["side"] == side]
        if oi_positive:
            mask = sub["oi"] > 0
        else:
            mask = sub["oi"] < 0
        x = (sub.loc[mask, "oi"] * sub.loc[mask, "prem"]).sum()
        w = sub.loc[mask, "edge_dollars"].sum()
        return float(x), float(w)

    c_add, w_ca = leg("call", True)
    c_rem, w_cr = leg("call", False)
    p_add, w_pa = leg("put", True)
    p_rem, w_pr = leg("put", False)

    return DailyOutput(
        date=date,
        root=root,
        C_add=c_add,
        C_remove=c_rem,
        P_add=p_add,
        P_remove=p_rem,
        W_call_add=w_ca,
        W_call_remove=w_cr,
        W_put_add=w_pa,
        W_put_remove=w_pr,
    )


def _finite_leg(x: float) -> float:
    return float(x) if np.isfinite(x) else 0.0


def daily_to_row(out: DailyOutput) -> dict:
    return {
        "date": out.date,
        "C_add": _finite_leg(out.C_add),
        "C_remove": _finite_leg(out.C_remove),
        "P_add": _finite_leg(out.P_add),
        "P_remove": _finite_leg(out.P_remove),
        "W_call_add": _finite_leg(out.W_call_add),
        "W_call_remove": _finite_leg(out.W_call_remove),
        "W_put_add": _finite_leg(out.W_put_add),
        "W_put_remove": _finite_leg(out.W_put_remove),
    }
