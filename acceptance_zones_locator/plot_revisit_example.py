#!/usr/bin/env python3
"""Static Plotly chart: one revisit backtest example (zone, nodes, stop/target)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from prep_segment import prep_trades, TICK  # noqa: E402

MCI = ROOT / "out/mci_clv0"


def load_prices(session_dir: Path) -> np.ndarray:
    prep_trades(session_dir / "trades.csv", session_dir)
    return np.fromfile(session_dir / "p.bin", dtype=np.int32) / 100.0


def pick_example(trades: pd.DataFrame, side: str) -> pd.Series:
    closed = trades[(trades.side == side) & (trades.floor_pct == 30) & (trades.outcome == "win")]
    if closed.empty:
        closed = trades[(trades.side == side) & (trades.outcome.isin(["win", "loss"]))]
    return closed.iloc[0]


def chart_trade(session_dir: Path, row: pd.Series, *, title_suffix: str = "") -> go.Figure:
    p = load_prices(session_dir)
    z = pd.read_csv(session_dir / "z_all.csv")
    zr = z[(z.lo == row.lo * 100) & (z.hi == row.hi * 100)]
    if zr.empty:
        zr = z[(np.isclose(z.lo / 100, row.lo)) & (np.isclose(z.hi / 100, row.hi))]
    zone = zr.iloc[0]
    a, b = int(zone.a), int(zone.b)
    lo, hi = row.lo, row.hi
    rev = int(row.revisit_i)
    entry_i = int(row.entry_i)
    exit_i = int(row.exit_i)

    x0 = max(0, min(a, rev) - 800)
    x1 = min(len(p), exit_i + 1200)
    xs = np.arange(x0, x1)
    ys = p[x0:x1]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=xs,
            y=ys,
            mode="lines",
            name="CL.v.0 prints",
            line=dict(color="#64748b", width=1),
        )
    )

    # Zone formation window
    fig.add_shape(
        type="rect",
        x0=a,
        x1=b,
        y0=lo,
        y1=hi,
        fillcolor="#fbcfe8",
        opacity=0.35,
        line=dict(color="#db2777", width=1),
        layer="below",
    )
    fig.add_hline(y=lo, line=dict(color="#db2777", width=1, dash="dot"))
    fig.add_hline(y=hi, line=dict(color="#db2777", width=1, dash="dot"))
    fig.add_annotation(x=a, y=hi, text="zone forms", showarrow=False, xanchor="left", font=dict(size=10))

    fig.add_vline(x=b, line=dict(color="#94a3b8", width=1, dash="dash"))
    fig.add_annotation(x=b, y=ys.max(), text="zone end → watch for exit + revisit", showarrow=False, font=dict(size=9))

    fig.add_vline(x=rev, line=dict(color="#2563eb", width=2))
    fig.add_annotation(
        x=rev,
        y=lo,
        text=f"revisit ({row.side})",
        showarrow=True,
        ay=-40,
        font=dict(size=11, color="#1d4ed8"),
    )

    fig.add_hline(y=row.stop_px, line=dict(color="#dc2626", width=1.5, dash="dash"))
    fig.add_hline(y=row.target_px, line=dict(color="#16a34a", width=1.5, dash="dash"))
    fig.add_hline(y=row.entry_px, line=dict(color="#7c3aed", width=1, dash="dot"))

    fig.add_trace(
        go.Scatter(
            x=[entry_i],
            y=[row.entry_px],
            mode="markers+text",
            name="entry",
            marker=dict(size=12, color="#7c3aed", symbol="circle"),
            text=[f"node L{int(row.leg)}"],
            textposition="top center",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=[exit_i],
            y=[row.exit_px],
            mode="markers",
            name=f"exit ({row.outcome})",
            marker=dict(size=12, color="#16a34a" if row.outcome == "win" else "#dc2626", symbol="x"),
        )
    )

    side_note = (
        "Buy: prior print above box → limit buy at node; stop lo−1; target 1R up"
        if row.side == "buy"
        else "Sell: prior print below box → limit sell at node; stop hi+1; target 1R down"
    )
    fig.update_layout(
        title=(
            f"{row.session}  place #{int(row.place)}  floor {int(row.floor_pct)}%  "
            f"{row.side.upper()}  {row.outcome.upper()}{title_suffix}"
        ),
        xaxis_title="print index (tape order)",
        yaxis_title="price",
        template="plotly_white",
        height=520,
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
        annotations=[
            dict(
                x=0,
                y=1.08,
                xref="paper",
                yref="paper",
                showarrow=False,
                text=side_note,
                font=dict(size=11),
            )
        ],
    )
    return fig


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trades", type=Path, default=MCI / "backtest_revisit/trades.csv")
    ap.add_argument("--sessions-root", type=Path, default=MCI / "sessions")
    ap.add_argument("--out", type=Path, default=MCI / "backtest_revisit/revisit_example.html")
    args = ap.parse_args()

    trades = pd.read_csv(args.trades)
    buy = pick_example(trades, "buy")
    sell = pick_example(trades, "sell")

    fig = make_subplots(
        rows=2,
        cols=1,
        subplot_titles=(
            f"BUY from above — {buy.session}  [{buy.lo:.2f}–{buy.hi:.2f}]",
            f"SELL from below — {sell.session}  [{sell.lo:.2f}–{sell.hi:.2f}]",
        ),
        vertical_spacing=0.12,
    )

    for r, row in ((1, buy), (2, sell)):
        sub = chart_trade(args.sessions_root / row.session, row)
        for tr in sub.data:
            fig.add_trace(tr, row=r, col=1)
        # copy shapes — plotly subplots need shapes with yref per row
        yref = "y" if r == 1 else "y2"
        xref = "x" if r == 1 else "x2"
        for sh in sub.layout.shapes or []:
            sh_dict = sh.to_plotly_json()
            sh_dict["xref"] = xref
            sh_dict["yref"] = yref
            fig.add_shape(**sh_dict)
        for ann in sub.layout.annotations or []:
            if ann.text and "Buy:" in str(ann.text):
                continue
            ad = ann.to_plotly_json()
            ad["xref"] = xref if ad.get("xref", "x") in ("x", "paper") else xref
            ad["yref"] = yref if ad.get("yref", "y") in ("y", "paper") else yref
            if ad.get("xref") == "x":
                ad["xref"] = xref
            if ad.get("yref") == "y":
                ad["yref"] = yref
            fig.add_annotation(**ad)

    fig.update_layout(
        height=980,
        template="plotly_white",
        title_text="Untested-zone revisit backtest — what we’re measuring",
        showlegend=False,
    )
    fig.update_xaxes(title_text="print index")
    fig.update_yaxes(title_text="price")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    fig.write_html(str(args.out), include_plotlyjs="cdn", auto_open=False)
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
