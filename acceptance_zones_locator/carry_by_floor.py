#!/usr/bin/env python3
"""P&L by zone floor x carry age from a zone_book trades.parquet, plus per-floor carry schedules.

carry_age = sessions from the break to the revisit (0 = same session). The legacy 5-session
pending carry allowed carry_age <= 6.

  carry_by_floor.py --lookback 20
  carry_by_floor.py --lookback 20 --schedule "5:6,10:6,15:20,20:inf" --schedule "all:6"
"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go

HERE = Path(__file__).resolve().parent
DEFAULT_SWEEP = HERE.parent / "out/mci_clv0/rolling_volume_sweep"

AGE_BINS = [-1, 0, 1, 2, 3, 4, 5, 6, 10, 20, 60, math.inf]
AGE_LABELS = ["0", "1", "2", "3", "4", "5", "6", "7-10", "11-20", "21-60", "61+"]


def load(sweep: Path, lookback: int, break_pcts: list[int] | None) -> pd.DataFrame:
    df = pd.read_parquet(sweep / "trades.parquet")
    if "carry_age" not in df.columns:
        raise SystemExit("trades.parquet has no carry_age column (run with --engine zone_book)")
    df = df[(df["lookback"] == lookback) & df["closed"]].copy()
    if break_pcts:
        df = df[df["break_floor_pct"].isin(break_pcts)]
    df["age_bin"] = pd.cut(df["carry_age"], AGE_BINS, labels=AGE_LABELS)
    df["period"] = (df["trade_session"].str[:4].astype(int) >= 2025).map({True: "2025+", False: "pre-2025"})
    return df


def parse_schedule(text: str, floors: list[int]) -> dict[int, float]:
    out: dict[int, float] = {}
    for part in text.split(","):
        k, v = part.split(":")
        limit = math.inf if v.strip() in ("inf", "∞") else float(v)
        if k.strip() == "all":
            out.update({f: limit for f in floors})
        else:
            out[int(k)] = limit
    # Floors not named inherit the nearest smaller named floor's limit.
    named = sorted(out)
    for f in floors:
        if f not in out:
            below = [n for n in named if n < f]
            out[f] = out[below[-1]] if below else math.inf
    return out


def schedule_pnl(df: pd.DataFrame, sched: dict[int, float]) -> pd.DataFrame:
    keep = df["carry_age"] <= df["floor_pct"].map(sched)
    g = df[keep].groupby("period")["pnl_ticks"].agg(["count", "sum"])
    g.columns = ["legs", "pnl_ticks"]
    return g


def heatmap(pivot_pnl: pd.DataFrame, pivot_n: pd.DataFrame, title: str, out: Path) -> None:
    text = [
        [f"{pivot_pnl.iat[r, c]:,.0f}<br>n={int(pivot_n.iat[r, c])}" for c in range(pivot_pnl.shape[1])]
        for r in range(pivot_pnl.shape[0])
    ]
    fig = go.Figure(
        go.Heatmap(
            z=pivot_pnl.values,
            x=[str(c) for c in pivot_pnl.columns],
            y=list(pivot_pnl.index.astype(str)),
            text=text,
            texttemplate="%{text}",
            colorscale="RdYlGn",
            zmid=0,
            colorbar={"title": "P&L ticks"},
        )
    )
    fig.update_layout(
        title=title,
        xaxis_title="zone floor %",
        yaxis_title="carry age (sessions from break to revisit)",
        height=700,
    )
    fig.write_html(out)
    print(f"Wrote {out}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sweep", type=Path, default=DEFAULT_SWEEP)
    ap.add_argument("--lookback", type=int, default=20)
    ap.add_argument("--break-pcts", default="", help="comma list; default all")
    ap.add_argument("--schedule", action="append", default=[], help='e.g. "5:6,15:20,30:inf" or "all:6"')
    args = ap.parse_args()

    bps = [int(x) for x in args.break_pcts.split(",") if x.strip()] or None
    df = load(args.sweep, args.lookback, bps)
    floors = sorted(df["floor_pct"].unique().tolist())

    pnl = df.pivot_table(index="age_bin", columns="floor_pct", values="pnl_ticks", aggfunc="sum", observed=False)
    n = df.pivot_table(index="age_bin", columns="floor_pct", values="pnl_ticks", aggfunc="count", observed=False)
    pnl, n = pnl.fillna(0.0), n.fillna(0)
    out_dir = args.sweep / f"lookback_{args.lookback}"
    out_dir.mkdir(parents=True, exist_ok=True)
    pnl.to_csv(out_dir / "carry_by_floor_pnl.csv")
    n.to_csv(out_dir / "carry_by_floor_n.csv")
    bp_note = f" break% {args.break_pcts}" if bps else " all break%"
    heatmap(pnl, n, f"L{args.lookback} P&L by zone floor x carry age ({bp_note.strip()})", out_dir / "carry_by_floor.html")

    for text in args.schedule:
        sched = parse_schedule(text, floors)
        print(f"\nschedule {text}")
        print(schedule_pnl(df, sched).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
