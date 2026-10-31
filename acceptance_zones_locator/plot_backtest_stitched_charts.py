#!/usr/bin/env python3
"""Plot stitched backtest legs — one HTML per ISO week, one pane = that full week."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import plotly.graph_objects as go

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from stitch_chain import IncrementalTape, list_session_dirs  # noqa: E402

TRADES = ROOT / "out/mci_clv0/backtest_revisit_stitched/trades.csv"
OUT = ROOT / "out/mci_clv0/backtest_revisit_stitched/charts"
PAD = 600


def week_key(dt) -> str:
    iso = dt.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def append_tape_through(tape: IncrementalTape, sessions: list[Path], through: str) -> None:
    if tape.segments and tape.segments[-1][0] >= through:
        return
    start = 0
    if tape.segments:
        start = next(i for i, s in enumerate(sessions) if s.name == tape.segments[-1][0]) + 1
    for sdir in sessions[start:]:
        tape.append(sdir)
        if sdir.name >= through:
            break


def week_index_bounds(tape: IncrementalTape, week_df, p_len: int) -> tuple[int, int]:
    dates = sorted(week_df["trade_session"].dt.strftime("%Y-%m-%d").unique())
    seg = {name: (s0, s1) for name, s0, s1 in tape.segments}
    i0 = min(seg[d][0] for d in dates if d in seg)
    i1 = max(seg[d][1] for d in dates if d in seg) - 1
    leg_i0 = int(min(week_df.revisit_i.min(), week_df.entry_i.min()))
    leg_i1 = int(week_df.exit_i.max())
    i0 = max(0, min(i0, leg_i0) - PAD)
    i1 = min(p_len - 1, max(i1, leg_i1) + PAD)
    return i0, i1


def add_week_pane(fig: go.Figure, legs, p: np.ndarray, i0: int, i1: int) -> None:
    xs = np.arange(i0, i1 + 1)
    ys = p[i0 : i1 + 1] / 100.0
    fig.add_trace(
        go.Scatter(x=xs, y=ys, mode="lines", line=dict(color="#94a3b8", width=1), name="tape", showlegend=False)
    )

    zones_done: set[tuple] = set()
    levels_done: set[tuple] = set()
    revisits_done: set[int] = set()
    legend_revisit = False
    legend_fill = False

    for leg in legs.itertuples():
        zkey = (leg.place, leg.lo, leg.hi)
        if zkey not in zones_done:
            fig.add_hrect(
                y0=leg.lo,
                y1=leg.hi,
                fillcolor="#fbcfe8",
                opacity=0.18,
                line_width=0,
                annotation_text=f"P{leg.place}",
                annotation_position="top left",
                annotation=dict(font=dict(size=8)),
            )
            zones_done.add(zkey)

        lkey = (leg.place, leg.stop_px, leg.target_px)
        if lkey not in levels_done:
            fig.add_hline(y=leg.stop_px, line_dash="dash", line_color="#f87171", line_width=1, opacity=0.6)
            fig.add_hline(y=leg.target_px, line_dash="dash", line_color="#4ade80", line_width=1, opacity=0.6)
            if str(getattr(leg, "strategy", "")).startswith("scale_out"):
                for attr, color in (
                    ("target_2_px", "#22c55e"),
                    ("target_3_px", "#16a34a"),
                    ("target_4_px", "#15803d"),
                ):
                    v = getattr(leg, attr, 0) or 0
                    if v > 0:
                        fig.add_hline(y=v, line_dash="dot", line_color=color, line_width=1, opacity=0.5)
            levels_done.add(lkey)

        if int(leg.revisit_i) not in revisits_done:
            if i0 <= int(leg.revisit_i) <= i1:
                rev_y = p[int(leg.revisit_i)] / 100.0
                fig.add_trace(
                    go.Scatter(
                        x=[leg.revisit_i],
                        y=[rev_y],
                        mode="markers",
                        marker=dict(symbol="diamond", size=10, color="#7c3aed", line=dict(width=1, color="#fff")),
                        name="◆ revisit",
                        legendgroup="revisit",
                        showlegend=not legend_revisit,
                    )
                )
                legend_revisit = True
            revisits_done.add(int(leg.revisit_i))

        pnl = float(getattr(leg, "pnl_ticks", 0) or 0)
        if leg.outcome in ("complete",):
            outcome_color = "#16a34a"
        elif leg.outcome in ("stopped",):
            outcome_color = "#16a34a" if pnl >= 0 else "#dc2626"
        else:
            outcome_color = {"win": "#16a34a", "loss": "#dc2626", "open": "#64748b"}.get(
                leg.outcome, "#64748b"
            )
        fig.add_trace(
            go.Scatter(
                x=[leg.entry_i],
                y=[leg.entry_px],
                mode="markers",
                marker=dict(symbol="circle", size=8, color="#2563eb", line=dict(width=1.5, color="#fff")),
                name="● fill",
                legendgroup="fill",
                showlegend=not legend_fill,
            )
        )
        legend_fill = True

        origin = getattr(leg, "origin_session", leg.session)
        stitched = bool(getattr(leg, "stitched", False))
        fig.add_trace(
            go.Scatter(
                x=[leg.entry_i, leg.exit_i],
                y=[leg.entry_px, leg.exit_px],
                mode="lines+markers",
                line=dict(color=outcome_color, width=2),
                marker=dict(size=6, symbol="square"),
                name=f"{leg.outcome}",
                legendgroup=leg.outcome,
                showlegend=False,
                hovertemplate=(
                    f"{leg.trade_session} {'stitched' if stitched else 'same-day'}<br>"
                    f"origin {origin} P{leg.place} L{leg.leg} {leg.side} {leg.outcome}<extra></extra>"
                ),
            )
        )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trades", type=Path, default=TRADES)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--floor", type=int, default=0, help="only plot this floor pct (0 = all)")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    import pandas as pd

    df = pd.read_csv(args.trades)
    if args.floor > 0:
        df = df[df.floor_pct == args.floor]
    df["trade_session"] = pd.to_datetime(df["trade_session"])
    df["week"] = df["trade_session"].apply(week_key)

    all_sessions = list_session_dirs(ROOT / "out/mci_clv0/sessions")
    max_day = df["trade_session"].max().strftime("%Y-%m-%d")
    tape = IncrementalTape()
    append_tape_through(tape, all_sessions, max_day)
    p = tape.p
    print(f"Tape: {len(p):,} prints through {max_day}")

    for wk, week_df in sorted(df.groupby("week")):
        week_end = week_df["trade_session"].max().strftime("%Y-%m-%d")
        append_tape_through(tape, all_sessions, week_end)
        p = tape.p
        legs = week_df.sort_values(["trade_session", "place", "leg"])
        i0, i1 = week_index_bounds(tape, legs, len(p))
        st = int(legs["stitched"].sum()) if "stitched" in legs.columns else 0
        days = ", ".join(sorted({ts.strftime("%a %m-%d") for ts in legs["trade_session"].unique()}))

        fig = go.Figure()
        add_week_pane(fig, legs, p, i0, i1)
        fig.update_layout(
            title=f"{wk}  ·  {len(legs)} legs ({st} stitched)  ·  {days}",
            xaxis_title="print index (stitched tape)",
            yaxis_title="price",
            height=720,
            template="plotly_white",
        )
        out_path = args.out / f"{wk}.html"
        fig.write_html(str(out_path), include_plotlyjs="cdn", auto_open=False)
        print(f"Wrote {out_path.name}  i=[{i0},{i1}]")

    index_lines = [
        "<html><head><meta charset='utf-8'><title>Stitched charts</title></head>",
        "<body><h1>Stitched backtest — one pane per week</h1><ul>",
    ]
    for f in sorted(args.out.glob("20*.html")):
        index_lines.append(f'<li><a href="{f.name}">{f.stem}</a></li>')
    index_lines.append("</ul></body></html>")
    (args.out / "index.html").write_text("\n".join(index_lines), encoding="utf-8")
    print(f"\nOpen file://{args.out / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
