#!/usr/bin/env python3
"""Heatmap: zone floor % (columns) × break floor % (rows), tick PnL from sweep trades."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import MCI_OUT, leg_pnl_ticks  # noqa: E402

DEFAULT_FLOORS = [5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 90, 100]


def load_grid(sweep_dir: Path, zone_floors: list[int], break_pcts: list[int]) -> pd.DataFrame:
    rows = []
    for bp in break_pcts:
        path = sweep_dir / f"pct_{bp}" / "trades.csv"
        if not path.exists() or path.stat().st_size == 0:
            for zf in zone_floors:
                rows.append({"break_floor_pct": bp, "floor_pct": zf, "closed": 0, "total_pnl_ticks": 0.0})
            continue
        df = pd.read_csv(path)
        closed = df[df.outcome.isin(["win", "loss"])].copy()
        if closed.empty:
            for zf in zone_floors:
                rows.append({"break_floor_pct": bp, "floor_pct": zf, "closed": 0, "total_pnl_ticks": 0.0})
            continue
        closed["pnl"] = closed.apply(
            lambda r: leg_pnl_ticks(r.side, r.entry_px, r.exit_px, r.outcome), axis=1
        )
        g = closed.groupby("floor_pct").agg(closed=("pnl", "size"), total_pnl_ticks=("pnl", "sum"))
        for zf in zone_floors:
            if zf in g.index:
                rows.append(
                    {
                        "break_floor_pct": bp,
                        "floor_pct": zf,
                        "closed": int(g.loc[zf, "closed"]),
                        "total_pnl_ticks": float(g.loc[zf, "total_pnl_ticks"]),
                    }
                )
            else:
                rows.append({"break_floor_pct": bp, "floor_pct": zf, "closed": 0, "total_pnl_ticks": 0.0})
    return pd.DataFrame(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sweep-dir", type=Path, default=MCI_OUT / "break_floor_sweep")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    out = args.out or (args.sweep_dir / "heatmap_full_grid.html")

    zone_floors = DEFAULT_FLOORS
    break_pcts = DEFAULT_FLOORS
    grid = load_grid(args.sweep_dir, zone_floors, break_pcts)
    grid.to_csv(args.sweep_dir / "compare_by_zone_floor_full.csv", index=False)

    pivot = grid.pivot(index="break_floor_pct", columns="floor_pct", values="total_pnl_ticks")
    counts = grid.pivot(index="break_floor_pct", columns="floor_pct", values="closed")

    text = [
        [f"{pivot.iloc[i, j]:.0f}<br>(n={int(counts.iloc[i, j])})" for j in range(pivot.shape[1])]
        for i in range(pivot.shape[0])
    ]

    fig = go.Figure(
        data=go.Heatmap(
            z=pivot.values,
            x=[f"{int(c)}%" for c in pivot.columns],
            y=[f"{int(r)}%" for r in pivot.index],
            text=text,
            texttemplate="%{text}",
            colorscale="RdYlGn",
            zmid=0,
            colorbar_title="Tick PnL",
        )
    )
    fig.update_layout(
        title="Stitched revisit T1 — tick PnL by zone floor % (cols) × break volume % (rows)",
        xaxis_title="Zone business-done floor %",
        yaxis_title="Break volume floor % (session contracts outside zone)",
        height=700,
        width=900,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.write_html(str(out))
    print(f"Wrote {out}")
    print(f"Wrote {args.sweep_dir / 'compare_by_zone_floor_full.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
