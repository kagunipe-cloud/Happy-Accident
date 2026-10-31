"""
Scan indicator patterns when price is near a trailing high/low.

Example:
  python -m research.scan_near_extremes --symbol ES
  python -m research.scan_near_extremes --symbol ES --lookback 126 --pct 0.02 --export events.csv
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from research.load_data import LEG_COLS, W_COLS, add_derived_columns, load_merged
from research.price_regimes import add_near_extreme_flags

SUMMARY_COLS = [
    "C_add",
    "C_remove",
    "P_add",
    "P_remove",
    "W_call_add",
    "W_put_add",
    "net_call",
    "net_put",
    "log_P_add_C_add",
    "fwd_ret_5d",
    "fwd_ret_20d",
]


def _mask_for_label(df: pd.DataFrame, label: str) -> pd.Series:
    if label == "all":
        return pd.Series(True, index=df.index)
    if label == "near_high":
        return df["near_roll_high"].fillna(False)
    if label == "near_low":
        return df["near_roll_low"].fillna(False)
    if label == "near_either":
        return df["near_extreme"].fillna(False)
    if label == "mid_range":
        return ~df["near_extreme"].fillna(False)
    raise ValueError(label)


def summarize_slice(df: pd.DataFrame, mask: pd.Series, label: str) -> dict:
    sub = df.loc[mask]
    n = len(sub)
    row: dict[str, object] = {"regime": label, "days": n}
    if n == 0:
        return row
    for col in SUMMARY_COLS:
        if col not in sub.columns:
            continue
        s = pd.to_numeric(sub[col], errors="coerce")
        row[f"mean_{col}"] = float(s.mean())
        row[f"median_{col}"] = float(s.median())
    nz_legs = (sub[LEG_COLS].abs().sum(axis=1) > 0).mean()
    row["pct_any_leg"] = float(nz_legs)
    if "log_P_add_C_add" in sub.columns:
        valid = sub["log_P_add_C_add"].notna()
        row["pct_log_P_add_C_add"] = float(valid.mean())
    return row


def run_scan(
    symbol: str,
    *,
    lookback: int,
    pct: float,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    raw = load_merged(symbol)
    df = add_derived_columns(raw)
    df = add_near_extreme_flags(df, lookback=lookback, pct=pct)

    labels = ["all", "near_high", "near_low", "near_either", "mid_range"]
    summary = pd.DataFrame([summarize_slice(df, _mask_for_label(df, lab), lab) for lab in labels])

    events = df.loc[df["near_extreme"].fillna(False)].copy()
    return df, summary, events


def main() -> None:
    p = argparse.ArgumentParser(description="Scan legs/W near trailing high/low")
    p.add_argument("--symbol", default="ES")
    p.add_argument(
        "--lookback",
        type=int,
        default=63,
        help="Trading days for rolling high/low (~63 ≈ 3 months)",
    )
    p.add_argument("--pct", type=float, default=0.02, help="Within this fraction of extreme (0.02 = 2%%)")
    p.add_argument("--export", type=Path, help="Write near-extreme event rows to CSV")
    args = p.parse_args()

    _, summary, events = run_scan(args.symbol, lookback=args.lookback, pct=args.pct)

    print(f"Symbol: {args.symbol}  lookback={args.lookback}  within={args.pct:.1%}")
    print()
    print(summary.to_string(index=False))
    print()
    print(f"Near-extreme event days: {len(events)}")
    if len(events):
        by_side = events["extreme_side"].value_counts()
        print("By side:", dict(by_side))

    if args.export:
        cols = [
            "date",
            "close",
            "roll_high",
            "roll_low",
            "pct_from_roll_high",
            "pct_from_roll_low",
            "extreme_side",
            *LEG_COLS,
            *W_COLS,
            "net_call",
            "net_put",
            "log_P_add_C_add",
            "fwd_ret_5d",
            "fwd_ret_20d",
        ]
        cols = [c for c in cols if c in events.columns]
        events[cols].to_csv(args.export, index=False)
        print(f"Exported: {args.export}")


if __name__ == "__main__":
    main()
