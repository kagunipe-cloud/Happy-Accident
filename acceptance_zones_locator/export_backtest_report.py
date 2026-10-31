#!/usr/bin/env python3
"""Full breakdown of backtest_revisit trades.csv."""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TRADES = ROOT / "out/mci_clv0/backtest_revisit/trades.csv"
DEFAULT_OUT = ROOT / "out/mci_clv0/backtest_revisit/report"
FLOORS_DEFAULT = [5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 90, 100]


def floor_list(t: pd.DataFrame) -> list[int]:
    in_data = [int(x) for x in sorted(t.floor_pct.unique())]
    return sorted(set(FLOORS_DEFAULT) | set(in_data))


def agg_closed(g: pd.DataFrame) -> pd.Series:
    n = len(g)
    wins = (g.outcome == "win").sum() if n else 0
    return pd.Series(
        {
            "closed": n,
            "wins": int(wins),
            "losses": int(n - wins),
            "win_rate": wins / n if n else np.nan,
            "avg_r": (wins / n * 2 - 1) if n else np.nan,
        }
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trades", type=Path, default=DEFAULT_TRADES)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    t = pd.read_csv(args.trades)
    t["session"] = pd.to_datetime(t["session"])
    closed = t[t.outcome.isin(["win", "loss"])].copy()

    # All floors 10..100 (include empty)
    by_floor = []
    for fp in floor_list(t):
        g = closed[closed.floor_pct == fp]
        row = agg_closed(g)
        row["floor_pct"] = fp
        row["open"] = int((t.floor_pct == fp).sum() - len(g))
        row["legs"] = int((t.floor_pct == fp).sum())
        by_floor.append(row)
    floor_df = pd.DataFrame(by_floor)[
        ["floor_pct", "legs", "closed", "wins", "losses", "win_rate", "avg_r", "open"]
    ]
    floor_df.to_csv(args.out / "summary_by_floor.csv", index=False)

    # Side
    side_rows = []
    for side in ("buy", "sell"):
        g = closed[closed.side == side]
        row = agg_closed(g)
        row["side"] = side
        row["open"] = int(((t.side == side) & (t.outcome == "open")).sum())
        side_rows.append(row)
    pd.DataFrame(side_rows).to_csv(args.out / "summary_by_side.csv", index=False)

    # Side x floor
    sf = (
        closed.groupby(["floor_pct", "side"], as_index=False)
        .apply(lambda g: agg_closed(g), include_groups=False)
        .reset_index()
    )
    if not sf.empty:
        sf.to_csv(args.out / "summary_by_side_floor.csv", index=False)

    # Excursion
    ex = (
        closed.groupby("excursion", as_index=False)
        .apply(lambda g: agg_closed(g), include_groups=False)
    )
    ex.to_csv(args.out / "summary_by_excursion.csv", index=False)

    # Year-month
    t["ym"] = t["session"].dt.to_period("M").astype(str)
    ym = (
        closed.assign(ym=t.loc[closed.index, "ym"])
        .groupby("ym", as_index=False)
        .apply(lambda g: agg_closed(g), include_groups=False)
    )
    ym.to_csv(args.out / "summary_by_month.csv", index=False)

    # Sessions
    sess = (
        t.groupby(t["session"].dt.date.astype(str), as_index=False)
        .agg(legs=("outcome", "size"), closed=("outcome", lambda s: s.isin(["win", "loss"]).sum()))
    )
    sess.to_csv(args.out / "sessions_with_legs.csv", index=False)

    idx = pd.read_csv(ROOT / "out/mci_clv0/index.csv")
    idx["session"] = pd.to_datetime(idx["session"])
    covered = set(t["session"].dt.date.astype(str))
    all_s = idx["session"].dt.date.astype(str)
    pd.DataFrame(
        {
            "total_mci_sessions": len(idx),
            "sessions_with_any_leg": len(covered),
            "sessions_with_zero_legs": int((~all_s.isin(covered)).sum()),
        },
        index=[0],
    ).to_csv(args.out / "coverage.csv", index=False)

    print(f"Wrote report -> {args.out}")
    print(floor_df.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
