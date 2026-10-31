"""
Cumulative mixed-W (add on mixed days, subtract on non-mixed) vs rallies/selloffs.

  python -m research.scan_cumulative_mixed_w --symbol ES
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from research.cumulative_mixed import add_cumulative_mixed_features, precursor_roll_at
from research.load_data import load_merged
from research.price_regimes import add_near_extreme_flags
from research.scan_move_precursors import forward_window_extremes


def main() -> None:
    p = argparse.ArgumentParser(description="Cumulative mixed-W vs near-extreme moves")
    p.add_argument("--symbol", default="ES")
    p.add_argument("--horizon", type=int, default=20)
    p.add_argument("--move", type=float, default=0.05)
    p.add_argument("--window", type=int, default=10, help="Rolling sum window (sessions)")
    p.add_argument("--range-lookback", type=int, default=63)
    p.add_argument("--range-pct", type=float, default=0.02)
    p.add_argument(
        "--min-mixed-w-days",
        type=int,
        default=3,
        help="Require at least this many mixed-W days in rolling window at t-1",
    )
    p.add_argument(
        "--max-spike-days",
        type=int,
        default=None,
        help="At most this many w_spike days in window ending t-1 (quiet tape)",
    )
    args = p.parse_args()

    raw = load_merged(args.symbol)
    df = add_cumulative_mixed_features(raw, window=args.window)
    df = add_near_extreme_flags(df, lookback=args.range_lookback, pct=args.range_pct)
    ext = forward_window_extremes(df["close"], args.horizon)
    df = df.join(ext)

    w = args.window
    roll_mixed_days = f"roll_{w}d_mixed_w_days"
    cols = {
        "mixed_W_$ only": f"roll_{w}d_mixed_w_w_total",
        "mixed put−call $": f"roll_{w}d_mixed_w_put_minus_call",
        "signed W ±": f"roll_{w}d_signed_mixed_w_total",
        "signed put−call ±": f"roll_{w}d_signed_put_minus_call",
    }

    valid = df["fwd_max"].notna()
    near_l = df["near_roll_low"].fillna(False)
    near_h = df["near_roll_high"].fillna(False)
    rally = df["fwd_max"] >= args.move
    sell = df["fwd_min"] <= -args.move

    def cohort_mask(near: pd.Series, outcome: pd.Series) -> pd.Series:
        return valid & near & outcome

    def at_precursor(i: int) -> bool:
        if i < 1:
            return False
        if args.max_spike_days is not None:
            if i < args.window:
                return False
            n_spike = int(df["w_spike"].iloc[i - args.window : i].sum())
            return n_spike <= args.max_spike_days
        return float(df[roll_mixed_days].iloc[i - 1]) >= args.min_mixed_w_days

    def summarize(label: str, mask: pd.Series) -> dict:
        ix = np.where(mask)[0]
        n = len(ix)
        if n == 0:
            return {"cohort": label, "n": 0}
        row: dict = {"cohort": label, "n": n}
        for name, col in cols.items():
            vals = [precursor_roll_at(df, i, col) for i in ix]
            row[f"mean_{name}"] = float(np.nanmean(vals))
        row["mean_mixed_w_days_prec"] = float(
            np.nanmean([precursor_roll_at(df, i, roll_mixed_days) for i in ix])
        )
        return row

    from research.signals import trailing_spike_mask

    df["w_spike"] = trailing_spike_mask(df["w_total"])

    rows = [
        summarize("near LOW → rally", cohort_mask(near_l, rally)),
        summarize("near LOW, no rally", valid & near_l & ~rally),
        summarize("near HIGH → selloff", cohort_mask(near_h, sell)),
        summarize("near HIGH, no selloff", valid & near_h & ~sell),
    ]

    # Gate: >= min mixed-W days in roll at t-1
    low_ix = np.where(valid & near_l)[0]
    high_ix = np.where(valid & near_h)[0]
    low_gated = [i for i in low_ix if at_precursor(i)]
    high_gated = [i for i in high_ix if at_precursor(i)]

    def rates(indices: list[int], outcome: pd.Series) -> tuple[int, float]:
        if not indices:
            return 0, 0.0
        hits = sum(1 for i in indices if outcome.iloc[i])
        return hits, hits / len(indices)

    r_low, p_rally_low = rates(low_gated, rally)
    r_high, p_sell_high = rates(high_gated, sell)

    gate_desc = (
        f"<= {args.max_spike_days} w_spike in prior {args.window}d at t-1"
        if args.max_spike_days is not None
        else f">= {args.min_mixed_w_days} mixed-W days in roll at t-1"
    )
    print(
        f"{args.symbol}  roll={args.window}d  move=±{args.move:.0%}  "
        f"horizon={args.horizon}d  gate: {gate_desc}"
    )
    print()
    print(
        "Cumulative: on mixed-W days add W (or put−call); "
        "'signed ±' subtracts same on non-mixed-W days. "
        "Roll sums through t-1 (day before anchor)."
    )
    print()
    print(pd.DataFrame(rows).to_string(index=False, float_format=lambda x: f"{x:.2e}" if abs(x) > 1e4 else f"{x:.4f}"))

    print()
    print("--- Conditional rates (near extreme + gate at t-1) ---")
    print(f"near LOW:  n={len(low_gated)}  P(+5% path)={p_rally_low:.1%}  (baseline near low {int((valid&near_l&rally).sum())}/{int((valid&near_l).sum())} = {float((valid&near_l&rally).sum())/max((valid&near_l).sum(),1):.1%})")
    print(f"near HIGH: n={len(high_gated)} P(-5% path)={p_sell_high:.1%}  (baseline near high {int((valid&near_h&sell).sum())}/{int((valid&near_h).sum())} = {float((valid&near_h&sell).sum())/max((valid&near_h).sum(),1):.1%})")

    # Spike comparison: cum signed vs spike gate
    if args.max_spike_days is None and args.min_mixed_w_days > 0:
        low_spike = [
            i
            for i in low_ix
            if i >= args.window
            and int(df["w_spike"].iloc[i - args.window : i].sum()) >= 3
        ]
        _, p_rally_spike = rates(low_spike, rally)
        print()
        print(
            f"Compare near LOW + >=3 w_spike days in prior {args.window}d: "
            f"n={len(low_spike)} P(rally)={p_rally_spike:.1%}"
        )


if __name__ == "__main__":
    main()
