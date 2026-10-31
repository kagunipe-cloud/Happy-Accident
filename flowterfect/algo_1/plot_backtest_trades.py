#!/usr/bin/env python3
"""Plot backtest legs: entry→exit lines on tape, one HTML per month."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import load_tape  # noqa: E402

TRADES = ROOT / "out/mci_clv0/backtest_revisit/trades.csv"
OUT = ROOT / "out/mci_clv0/backtest_revisit/charts"
PAD = 400


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trades", type=Path, default=TRADES)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--floor", type=int, default=0, help="only plot this floor pct (0 = all legs)")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    import pandas as pd

    df = pd.read_csv(args.trades)
    if args.floor > 0:
        df = df[df.floor_pct == args.floor]
    df["session"] = pd.to_datetime(df["session"])
    df["ym"] = df["session"].dt.strftime("%Y-%m")

    sessions_root = ROOT / "out/mci_clv0/sessions"

    for ym, month_df in sorted(df.groupby("ym")):
        sessions = sorted(month_df.session.dt.date.unique())
        n = len(sessions)
        fig = make_subplots(
            rows=n,
            cols=1,
            shared_xaxes=False,
            vertical_spacing=0.04,
            subplot_titles=[str(s) for s in sessions],
        )

        legend_revisit = False
        legend_fill = False

        for r, sess in enumerate(sessions, start=1):
            sdir = sessions_root / str(sess)
            meta = json.loads((sdir / "meta.json").read_text())
            p, _, _ = load_tape(sdir, meta)
            legs = month_df[month_df.session.dt.date == sess].sort_values(["place", "leg"])

            i0 = max(0, int(min(legs.revisit_i.min(), legs.entry_i.min())) - PAD)
            i1 = min(len(p) - 1, int(legs.exit_i.max()) + PAD)
            xs = np.arange(i0, i1 + 1)
            ys = p[i0 : i1 + 1] / 100.0

            fig.add_trace(
                go.Scatter(x=xs, y=ys, mode="lines", line=dict(color="#94a3b8", width=1), showlegend=False),
                row=r,
                col=1,
            )

            zones_done: set[tuple] = set()
            levels_done: set[tuple] = set()
            revisits_done: set[int] = set()

            for row in legs.itertuples():
                zkey = (row.place, row.lo, row.hi)
                if zkey not in zones_done:
                    fig.add_hrect(
                        y0=row.lo,
                        y1=row.hi,
                        fillcolor="#fbcfe8",
                        opacity=0.22,
                        line_width=0,
                        row=r,
                        col=1,
                        annotation_text=f"P{row.place}",
                        annotation_position="top left",
                        annotation=dict(font=dict(size=9)),
                    )
                    zones_done.add(zkey)

                lkey = (row.place, row.stop_px, row.target_px)
                if lkey not in levels_done:
                    fig.add_hline(
                        y=row.stop_px,
                        line_dash="dash",
                        line_color="#f87171",
                        line_width=1,
                        opacity=0.75,
                        row=r,
                        col=1,
                        annotation_text=f"stop {row.stop_px:.2f}",
                        annotation_position="right",
                    )
                    fig.add_hline(
                        y=row.target_px,
                        line_dash="dash",
                        line_color="#4ade80",
                        line_width=1,
                        opacity=0.75,
                        row=r,
                        col=1,
                        annotation_text=f"target {row.target_px:.2f}",
                        annotation_position="left",
                    )
                    levels_done.add(lkey)

                if row.revisit_i not in revisits_done:
                    rev_y = p[int(row.revisit_i)] / 100.0
                    fig.add_trace(
                        go.Scatter(
                            x=[row.revisit_i],
                            y=[rev_y],
                            mode="markers",
                            marker=dict(symbol="diamond", size=11, color="#7c3aed", line=dict(width=1, color="#fff")),
                            name="revisit (side set here)",
                            legendgroup="revisit",
                            showlegend=not legend_revisit,
                            hovertemplate=(
                                f"revisit<br>{row.side} from "
                                f"{'above' if row.side == 'buy' else 'below'}<br>"
                                f"i=%{{x}} price=%{{y:.2f}}<extra></extra>"
                            ),
                        ),
                        row=r,
                        col=1,
                    )
                    legend_revisit = True
                    revisits_done.add(int(row.revisit_i))

                outcome_color = {"win": "#16a34a", "loss": "#dc2626", "open": "#64748b"}.get(
                    row.outcome, "#64748b"
                )
                fig.add_trace(
                    go.Scatter(
                        x=[row.entry_i],
                        y=[row.entry_px],
                        mode="markers",
                        marker=dict(symbol="circle", size=9, color="#2563eb", line=dict(width=1.5, color="#fff")),
                        name="fill @ business mark",
                        legendgroup="fill",
                        showlegend=not legend_fill,
                        hovertemplate=(
                            f"fill leg {row.leg}<br>{row.side} @ %{{y:.2f}}<br>"
                            f"i=%{{x}}<extra></extra>"
                        ),
                    ),
                    row=r,
                    col=1,
                )
                legend_fill = True

                fig.add_trace(
                    go.Scatter(
                        x=[row.entry_i, row.exit_i],
                        y=[row.entry_px, row.exit_px],
                        mode="lines+markers",
                        line=dict(color=outcome_color, width=2.5),
                        marker=dict(size=7, symbol="square"),
                        name=f"{row.outcome} {row.side}",
                        legendgroup=row.outcome,
                        showlegend=(r == 1),
                        hovertemplate=(
                            f"P{row.place} L{row.leg} {row.side} {row.outcome}<br>"
                            f"entry %{{y:.2f}} → exit<br>i=%{{x}}<extra></extra>"
                        ),
                    ),
                    row=r,
                    col=1,
                )

            fig.update_yaxes(title_text="price", row=r, col=1)

        fig.update_layout(
            title=(
                f"Backtest legs {ym}  ·  "
                f"◆ revisit (buy/sell)  ● fill  — — stop/target  "
                f"green/red leg = win/loss  floor={args.floor or 'all'}"
            ),
            height=max(350, 280 * n),
            template="plotly_white",
        )
        out_path = args.out / f"{ym}.html"
        fig.write_html(str(out_path), include_plotlyjs="cdn", auto_open=False)
        print(f"Wrote {out_path}  ({n} sessions, {len(month_df)} legs)")

    print(f"\nOpen charts: {args.out}/YYYY-MM.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
