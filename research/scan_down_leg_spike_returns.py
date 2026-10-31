"""
Down-bucket legs (C_remove / P_remove): spike on either call or put |leg|.
Price: close within 1% of 30-session rolling max(high) or min(low). Returns from spike-day close (t).

  python -m research.scan_down_leg_spike_returns --symbol ES
"""

from __future__ import annotations

import argparse

import pandas as pd

from research.load_data import load_merged
from research.price_regimes import near_close_roll_high, near_close_roll_low
from research.signals import trailing_spike_mask


def _add_fwd_returns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    c = out["close"]
    out["fwd_ret_5d"] = c.shift(-5) / c - 1.0
    out["fwd_ret_10d"] = c.shift(-10) / c - 1.0
    return out


def _summarize(df: pd.DataFrame, mask: pd.Series, label: str) -> dict:
    sub = df.loc[mask.fillna(False)]
    n = len(sub)
    row: dict = {"slice": label, "n": n}
    for h in (5, 10):
        col = f"fwd_ret_{h}d"
        s = sub[col].dropna()
        row[f"mean_{h}d"] = float(s.mean()) if len(s) else None
        row[f"median_{h}d"] = float(s.median()) if len(s) else None
        row[f"n_{h}d"] = int(len(s))
    return row


def main() -> None:
    p = argparse.ArgumentParser(description="Down-leg spike at 30d high/low, fwd returns")
    p.add_argument("--symbol", default="ES")
    p.add_argument("--lookback", type=int, default=30, help="Rolling high/low window (sessions)")
    p.add_argument("--range-pct", type=float, default=0.01, help="Close band vs roll high/low")
    p.add_argument("--spike-window", type=int, default=252)
    p.add_argument("--spike-quantile", type=float, default=0.99)
    args = p.parse_args()

    raw = load_merged(args.symbol)
    if "close" not in raw.columns:
        raise SystemExit("need underlying close")
    df = _add_fwd_returns(raw)

    qual_high = near_close_roll_high(df, args.lookback, pct=args.range_pct)
    qual_low = near_close_roll_low(df, args.lookback, pct=args.range_pct)

    c_leg = pd.to_numeric(df["C_remove"], errors="coerce").fillna(0.0)
    p_leg = pd.to_numeric(df["P_remove"], errors="coerce").fillna(0.0)
    c_spike = trailing_spike_mask(
        c_leg.abs(), window=args.spike_window, quantile=args.spike_quantile
    )
    p_spike = trailing_spike_mask(
        p_leg.abs(), window=args.spike_window, quantile=args.spike_quantile
    )
    either_spike = (c_spike | p_spike) & ((c_leg != 0) | (p_leg != 0))

    rows = [
        _summarize(
            df,
            either_spike & qual_high,
            f"down-leg spike @ near_{args.lookback}d HIGH",
        ),
        _summarize(
            df,
            either_spike & qual_low,
            f"down-leg spike @ near_{args.lookback}d LOW",
        ),
    ]

    print(
        f"{args.symbol}  spike: |C_remove| or |P_remove| > trailing "
        f"{args.spike_quantile:.0%} of prior {args.spike_window}d"
    )
    print(
        f"HIGH: close within {args.range_pct:.0%} of {args.lookback}d max(high)  "
        f"LOW: close within {args.range_pct:.0%} of {args.lookback}d min(low)"
    )
    print("Returns from spike-day close (t)")
    print()
    print(f"down-leg spike days (either C or P): {int(either_spike.sum())}")
    print(
        f"  at near HIGH: {int((either_spike & qual_high).sum())}  "
        f"at near LOW: {int((either_spike & qual_low).sum())}"
    )
    print(
        f"  days near HIGH (no spike): {int(qual_high.sum())}  "
        f"near LOW: {int(qual_low.sum())}"
    )
    print()
    print(pd.DataFrame(rows).to_string(index=False, float_format=lambda x: f"{x:.4f}"))


if __name__ == "__main__":
    main()
