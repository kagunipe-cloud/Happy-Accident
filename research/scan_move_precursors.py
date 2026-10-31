"""
Precursor patterns before large moves: mixed W, leg spikes, W spikes.

Labels rally / sell-off from forward window max gain / max drawdown (default ±5%%).

  python -m research.scan_move_precursors --symbol ES
  python -m research.scan_move_precursors --symbol ES --precursor-days 10 --min-spike-days 3
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

import numpy as np
import pandas as pd

from research.load_data import add_derived_columns, load_merged
from research.price_regimes import add_near_extreme_flags
from research.signals import add_flow_features, trailing_spike_mask

SPIKE_FIELDS = (
    "w_spike",
    "leg_spike",
    "w_put_spike",
    "w_call_spike",
    "p_add_spike",
    "c_add_spike",
)


def forward_window_extremes(close: pd.Series, horizon: int) -> pd.DataFrame:
    """Per day t: max/min of close over (t+1 .. t+horizon) vs close[t]."""
    n = len(close)
    fwd_max = np.full(n, np.nan)
    fwd_min = np.full(n, np.nan)
    fwd_close = np.full(n, np.nan)
    c = close.astype(float)
    for i in range(n):
        j = min(i + horizon + 1, n)
        if i + 1 >= j:
            continue
        w = c.iloc[i + 1:j]
        fwd_max[i] = float(w.max() / c.iloc[i] - 1.0)
        fwd_min[i] = float(w.min() / c.iloc[i] - 1.0)
        fwd_close[i] = float(c.iloc[j - 1] / c.iloc[i] - 1.0)
    return pd.DataFrame(
        {"fwd_max": fwd_max, "fwd_min": fwd_min, "fwd_close_h": fwd_close},
        index=close.index,
    )


@dataclass(frozen=True)
class PrecursorStats:
    label: str
    n: int
    pct_mixed_w_any: float
    pct_mixed_leg_any: float
    pct_w_spike_any: float
    pct_leg_spike_any: float
    mean_w_total_max: float
    mean_leg_l1_max: float
    mean_mixed_w_days: float
    mean_spike_days: float


def _precursor_slice(df: pd.DataFrame, anchor_i: int, precursor_days: int) -> pd.DataFrame:
    return df.iloc[anchor_i - precursor_days : anchor_i]


def _indices_passing_spike_gate(
    df: pd.DataFrame,
    indices: np.ndarray,
    *,
    spike_gate_days: int,
    min_spike_days: int,
    max_spike_days: int | None,
    spike_col: str,
) -> np.ndarray:
    if spike_col not in df.columns:
        raise ValueError(f"unknown spike column: {spike_col}")
    passed: list[int] = []
    for i in indices:
        if i < spike_gate_days:
            continue
        sl = _precursor_slice(df, i, spike_gate_days)
        n_spike = int(sl[spike_col].sum())
        if n_spike < min_spike_days:
            continue
        if max_spike_days is not None and n_spike > max_spike_days:
            continue
        passed.append(int(i))
    return np.asarray(passed, dtype=int)


def _precursor_window_stats(
    df: pd.DataFrame,
    indices: np.ndarray,
    precursor_days: int,
    *,
    min_spike_days: int,
    spike_col: str,
    apply_spike_gate: bool,
) -> PrecursorStats:
    rows: list[dict] = []
    for i in indices:
        if i < precursor_days:
            continue
        sl = _precursor_slice(df, i, precursor_days)
        spike_days = int(sl[spike_col].sum())
        if apply_spike_gate and spike_days < min_spike_days:
            continue
        if sl.empty:
            continue
        rows.append(
            {
                "mixed_w_any": bool(sl["mixed_w"].any()),
                "mixed_leg_any": bool(sl["mixed_leg"].any()),
                "w_spike_any": bool(sl["w_spike"].any()),
                "leg_spike_any": bool(sl["leg_spike"].any()),
                "w_total_max": float(sl["w_total"].max()),
                "leg_l1_max": float(sl["leg_l1"].max()),
                "mixed_w_days": float(sl["mixed_w"].sum()),
                "spike_days": spike_days,
            }
        )
    if not rows:
        return PrecursorStats("?", 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    tab = pd.DataFrame(rows)
    return PrecursorStats(
        label="",
        n=len(tab),
        pct_mixed_w_any=float(tab["mixed_w_any"].mean()),
        pct_mixed_leg_any=float(tab["mixed_leg_any"].mean()),
        pct_w_spike_any=float(tab["w_spike_any"].mean()),
        pct_leg_spike_any=float(tab["leg_spike_any"].mean()),
        mean_w_total_max=float(tab["w_total_max"].mean()),
        mean_leg_l1_max=float(tab["leg_l1_max"].mean()),
        mean_mixed_w_days=float(tab["mixed_w_days"].mean()),
        mean_spike_days=float(tab["spike_days"].mean()),
    )


def _summary_row(label: str, st: PrecursorStats) -> dict:
    return {
        "cohort": label,
        "events": st.n,
        "pct_prec_mixed_w": st.pct_mixed_w_any,
        "pct_prec_mixed_leg": st.pct_mixed_leg_any,
        "pct_prec_w_spike": st.pct_w_spike_any,
        "pct_prec_leg_spike": st.pct_leg_spike_any,
        "mean_max_w_total": st.mean_w_total_max,
        "mean_max_leg_l1": st.mean_leg_l1_max,
        "mean_mixed_w_days_in_window": st.mean_mixed_w_days,
        "mean_spike_days_in_window": st.mean_spike_days,
    }


def _same_day_row(label: str, sub: pd.DataFrame) -> dict:
    return {
        "cohort": label,
        "events": len(sub),
        "pct_prec_mixed_w": float(sub["mixed_w"].mean()),
        "pct_prec_mixed_leg": float(sub["mixed_leg"].mean()),
        "pct_prec_w_spike": float(sub["w_spike"].mean()),
        "pct_prec_leg_spike": float(sub["leg_spike"].mean()),
        "mean_max_w_total": float(sub["w_total"].mean()),
        "mean_max_leg_l1": float(sub["leg_l1"].mean()),
        "mean_mixed_w_days_in_window": float(sub["mixed_w"].mean()),
    }


def _side_precursor_stats(
    df: pd.DataFrame,
    indices: np.ndarray,
    precursor_days: int,
    *,
    min_spike_days: int,
    spike_col: str,
    apply_spike_gate: bool,
) -> dict:
    rows: list[dict] = []
    for i in indices:
        if i < precursor_days:
            continue
        sl = _precursor_slice(df, i, precursor_days)
        spike_days = int(sl[spike_col].sum())
        if apply_spike_gate and spike_days < min_spike_days:
            continue
        if sl.empty:
            continue
        log_sl = sl["log_P_add_C_add"].dropna()
        rows.append(
            {
                "spike_days": spike_days,
                "w_put_spike": bool(sl["w_put_spike"].any()),
                "w_call_spike": bool(sl["w_call_spike"].any()),
                "p_add_spike": bool(sl["p_add_spike"].any()),
                "c_add_spike": bool(sl["c_add_spike"].any()),
                "put_add_gt_call": bool(sl["put_add_gt_call"].any()),
                "mixed_w_put": bool(sl["mixed_w_put"].any()),
                "mixed_w_call": bool(sl["mixed_w_call"].any()),
                "w_put_max": float(sl["w_put"].max()),
                "w_call_max": float(sl["w_call"].max()),
                "P_add_max": float(sl["P_add"].max()),
                "C_add_max": float(sl["C_add"].max()),
                "mean_log_P_C": float(log_sl.mean()) if len(log_sl) else np.nan,
            }
        )
    if not rows:
        return {"events": 0}
    tab = pd.DataFrame(rows)
    return {
        "events": len(tab),
        "pct_prec_w_put_spike": float(tab["w_put_spike"].mean()),
        "pct_prec_w_call_spike": float(tab["w_call_spike"].mean()),
        "pct_prec_P_add_spike": float(tab["p_add_spike"].mean()),
        "pct_prec_C_add_spike": float(tab["c_add_spike"].mean()),
        "pct_prec_P_add_gt_C": float(tab["put_add_gt_call"].mean()),
        "pct_prec_mixed_w_put": float(tab["mixed_w_put"].mean()),
        "pct_prec_mixed_w_call": float(tab["mixed_w_call"].mean()),
        "mean_max_w_put": float(tab["w_put_max"].mean()),
        "mean_max_w_call": float(tab["w_call_max"].mean()),
        "mean_max_P_add": float(tab["P_add_max"].mean()),
        "mean_max_C_add": float(tab["C_add_max"].mean()),
        "mean_prec_log_P_C": float(tab["mean_log_P_C"].mean()),
        "mean_spike_days": float(tab["spike_days"].mean()),
    }


def _side_row(label: str, stats: dict) -> dict:
    return {"cohort": label, **stats}


def build_feature_table(
    symbol: str,
    horizon: int,
    *,
    range_lookback: int = 63,
    range_pct: float = 0.02,
) -> pd.DataFrame:
    raw = load_merged(symbol)
    if "close" not in raw.columns:
        raise ValueError("underlying close required")
    df = add_flow_features(raw)
    df = add_derived_columns(df)
    df = add_near_extreme_flags(df, lookback=range_lookback, pct=range_pct)
    ext = forward_window_extremes(df["close"], horizon)
    df = df.join(ext)
    df["w_spike"] = trailing_spike_mask(df["w_total"])
    df["leg_spike"] = trailing_spike_mask(df["leg_l1"])
    df["w_put_spike"] = trailing_spike_mask(df["w_put"])
    df["w_call_spike"] = trailing_spike_mask(df["w_call"])
    df["leg_put_spike"] = trailing_spike_mask(df["leg_put_l1"])
    df["leg_call_spike"] = trailing_spike_mask(df["leg_call_l1"])
    df["p_add_spike"] = trailing_spike_mask(df["P_add"])
    df["c_add_spike"] = trailing_spike_mask(df["C_add"])
    return df


def _spike_gate_label(
    *,
    spike_gate_days: int,
    spike_col: str,
    min_spike_days: int,
    max_spike_days: int | None,
) -> str:
    if max_spike_days is not None:
        return f"<={max_spike_days}d/{spike_gate_days}d {spike_col}"
    return f">={min_spike_days}d/{spike_gate_days}d {spike_col}"


def run_scan(
    symbol: str,
    *,
    horizon: int,
    move: float,
    precursor_days: int,
    spike_gate_days: int,
    min_spike_days: int,
    max_spike_days: int | None,
    spike_col: str,
    range_lookback: int,
    range_pct: float,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    df = build_feature_table(
        symbol,
        horizon,
        range_lookback=range_lookback,
        range_pct=range_pct,
    )
    valid = df["fwd_max"].notna()
    near_h = df["near_roll_high"].fillna(False)
    near_l = df["near_roll_low"].fillna(False)

    rally_tied_ix = np.where(valid & (df["fwd_max"] >= move) & near_l)[0]
    sell_tied_ix = np.where(valid & (df["fwd_min"] <= -move) & near_h)[0]

    def pass_spike(ix: np.ndarray) -> np.ndarray:
        return _indices_passing_spike_gate(
            df,
            ix,
            spike_gate_days=spike_gate_days,
            min_spike_days=min_spike_days,
            max_spike_days=max_spike_days,
            spike_col=spike_col,
        )

    rally_event_ix = pass_spike(rally_tied_ix)
    selloff_event_ix = pass_spike(sell_tied_ix)

    stat_kw = {
        "min_spike_days": 0,
        "spike_col": spike_col,
        "apply_spike_gate": False,
    }

    def st(ix: np.ndarray) -> PrecursorStats:
        return _precursor_window_stats(df, ix, precursor_days, **stat_kw)

    def side(ix: np.ndarray) -> dict:
        return _side_precursor_stats(df, ix, precursor_days, **stat_kw)

    spike_label = _spike_gate_label(
        spike_gate_days=spike_gate_days,
        spike_col=spike_col,
        min_spike_days=min_spike_days,
        max_spike_days=max_spike_days,
    )
    primary = [
        (
            f"rally>={move:.0%} + near_{range_lookback}d_low + {spike_label}",
            rally_event_ix,
            len(rally_tied_ix),
        ),
        (
            f"selloff<=-{move:.0%} + near_{range_lookback}d_high + {spike_label}",
            selloff_event_ix,
            len(sell_tied_ix),
        ),
    ]

    primary_flow = pd.DataFrame(
        [_summary_row(label, st(ix)) for label, ix, _ in primary]
    )
    primary_side = pd.DataFrame(
        [_side_row(label, side(ix)) for label, ix, _ in primary]
    )

    funnel = pd.DataFrame(
        [
            {
                "funnel": f"near_{range_lookback}d_low at t",
                "count": int((valid & near_l).sum()),
            },
            {
                "funnel": f"  + fwd rally >={move:.0%} ({horizon}d path)",
                "count": len(rally_tied_ix),
            },
            {
                "funnel": f"  + {spike_label} before t",
                "count": len(rally_event_ix),
            },
            {
                "funnel": f"near_{range_lookback}d_high at t",
                "count": int((valid & near_h).sum()),
            },
            {
                "funnel": f"  + fwd selloff <=-{move:.0%} ({horizon}d path)",
                "count": len(sell_tied_ix),
            },
            {
                "funnel": f"  + {spike_label} before t",
                "count": len(selloff_event_ix),
            },
        ]
    )

    v = valid
    cond = pd.DataFrame(
        [
            {
                "condition": f"near_{range_lookback}d_high at t",
                "days": int((v & near_h).sum()),
                "pct_fwd_selloff": float(
                    (v & near_h & (df["fwd_min"] <= -move)).sum() / max((v & near_h).sum(), 1)
                ),
                "pct_fwd_rally": float(
                    (v & near_h & (df["fwd_max"] >= move)).sum() / max((v & near_h).sum(), 1)
                ),
            },
            {
                "condition": f"near_{range_lookback}d_low at t",
                "days": int((v & near_l).sum()),
                "pct_fwd_selloff": float(
                    (v & near_l & (df["fwd_min"] <= -move)).sum() / max((v & near_l).sum(), 1)
                ),
                "pct_fwd_rally": float(
                    (v & near_l & (df["fwd_max"] >= move)).sum() / max((v & near_l).sum(), 1)
                ),
            },
        ]
    )

    return df, primary_flow, primary_side, funnel, cond


def main() -> None:
    p = argparse.ArgumentParser(description="Precursor scan before ±move forward window")
    p.add_argument("--symbol", default="ES")
    p.add_argument("--horizon", type=int, default=20, help="Forward trading days for max/min path")
    p.add_argument("--move", type=float, default=0.05, help="Min rally / selloff (0.05 = 5%%)")
    p.add_argument(
        "--precursor-days",
        type=int,
        default=10,
        help="Sessions before anchor t (t-N .. t-1) for spike count and flow stats",
    )
    p.add_argument(
        "--spike-gate-days",
        type=int,
        default=None,
        help="Sessions (t-N..t-1) for spike-day count gate (defaults to --precursor-days)",
    )
    p.add_argument(
        "--min-spike-days",
        type=int,
        default=3,
        help="Require at least this many spike days in spike gate window",
    )
    p.add_argument(
        "--max-spike-days",
        type=int,
        default=None,
        help="Require at most this many spike days (e.g. 1 = quiet tape)",
    )
    p.add_argument(
        "--spike-on",
        default="w_spike",
        choices=SPIKE_FIELDS,
        help="Column used for spike-day gate",
    )
    p.add_argument(
        "--lookback",
        type=int,
        default=None,
        help="Deprecated alias for --precursor-days",
    )
    p.add_argument(
        "--range-lookback",
        type=int,
        default=63,
        help="Trailing days for near high/low (default ~3 months)",
    )
    p.add_argument(
        "--range-pct",
        type=float,
        default=0.02,
        help="Within this fraction of trailing high/low (0.02 = 2%%)",
    )
    args = p.parse_args()
    precursor_days = args.lookback if args.lookback is not None else args.precursor_days
    spike_gate_days = args.spike_gate_days if args.spike_gate_days is not None else precursor_days

    df, primary_flow, primary_side, funnel, cond = run_scan(
        args.symbol,
        horizon=args.horizon,
        move=args.move,
        precursor_days=precursor_days,
        spike_gate_days=spike_gate_days,
        min_spike_days=args.min_spike_days,
        max_spike_days=args.max_spike_days,
        spike_col=args.spike_on,
        range_lookback=args.range_lookback,
        range_pct=args.range_pct,
    )

    gate_txt = _spike_gate_label(
        spike_gate_days=spike_gate_days,
        spike_col=args.spike_on,
        min_spike_days=args.min_spike_days,
        max_spike_days=args.max_spike_days,
    )
    print(
        f"{args.symbol}  horizon={args.horizon}d  move=±{args.move:.0%}  "
        f"flow window t-{precursor_days}..t-1  spike gate: {gate_txt}  "
        f"range={args.range_lookback}d ±{args.range_pct:.0%}"
    )
    print()
    spike_req = f"AND {gate_txt} before t."
    print(
        "PRIMARY EVENTS (all required at anchor day t):\n"
        f"  Rally: fwd max path >= {args.move:.0%} ({args.horizon}d) AND near {args.range_lookback}d LOW "
        f"{spike_req}\n"
        f"  Selloff: fwd min path <= -{args.move:.0%} ({args.horizon}d) AND near {args.range_lookback}d HIGH "
        f"{spike_req}\n"
        "Spike = that day's value above trailing spike quantile (default 99th pct, 252d, prior days only)."
    )
    print()
    with pd.option_context("display.max_columns", None, "display.width", 120):
        print("--- Funnel ---")
        print(funnel.to_string(index=False))
    print()
    with pd.option_context("display.max_columns", None, "display.width", 200):
        print("--- Flow in precursor window (per event) ---")
        print(primary_flow.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
    print()
    with pd.option_context("display.max_columns", None, "display.width", 220):
        print("--- Put vs call in precursor window ---")
        print(primary_side.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
    print()
    print("--- Context: forward ±move if near high/low at t (no spike gate) ---")
    with pd.option_context("display.max_columns", None, "display.width", 120):
        print(cond.to_string(index=False, float_format=lambda x: f"{x:.4f}"))


if __name__ == "__main__":
    main()
