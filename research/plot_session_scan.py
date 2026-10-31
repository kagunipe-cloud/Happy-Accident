#!/usr/bin/env python3
"""Scan sessions for the next ~83 touch after each day's 0-200k volume window."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from range_channel import TICK, detect_channels, load_session_buckets

ROOT = Path(__file__).resolve().parents[1]
MO = ROOT / "research/defensive_share/mo"
OUT = ROOT / "out/structure"


def band_events(buckets, lo: float, hi: float) -> list[tuple[int, int, float]]:
    events: list[tuple[int, int, float]] = []
    inside = False
    for i, (k, m) in enumerate(buckets):
        now = lo <= m <= hi
        if now and not inside:
            events.append((i, k, m))
        inside = now
    return events


def level_band(target: float, buckets, session: str) -> tuple[float, float]:
    channels = detect_channels(session, buckets)
    ref_h = 0.50
    if channels:
        nearest = min(channels, key=lambda c: min(abs(c.p_lo - target), abs(c.p_hi - target)))
        ref_h = nearest.p_hi - nearest.p_lo
    tol = max(0.10 * ref_h, 0.12)
    return target - tol, target + tol


def scan_session(session: str, mo_path: Path, target: float, cutoff: int) -> dict:
    buckets = load_session_buckets(mo_path, session)
    lo, hi = level_band(target, buckets, session)
    events = band_events(buckets, lo, hi)
    pre = [e for e in events if e[1] <= cutoff]
    post = [e for e in events if e[1] > cutoff]
    return {
        "session": session,
        "buckets": buckets,
        "band": (lo, hi),
        "pre": pre,
        "post": post,
        "end_k": buckets[-1][0],
        "end_mid": buckets[-1][1],
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--from-session", default="2026-08-25")
    p.add_argument("--count", type=int, default=4)
    p.add_argument("--target-price", type=float, default=83.0)
    p.add_argument("--after-volume", type=int, default=200_000)
    args = p.parse_args()

    month = args.from_session[:7]
    mo_path = MO / f"{month}.csv"
    all_sessions = sorted({r["session"] for r in csv.DictReader(open(mo_path))})
    start = all_sessions.index(args.from_session)
    sessions = all_sessions[start : start + args.count]

    rows = [scan_session(s, mo_path, args.target_price, args.after_volume) for s in sessions]

    fig = make_subplots(
        rows=len(rows),
        cols=1,
        shared_xaxes=False,
        subplot_titles=[r["session"] for r in rows],
        vertical_spacing=0.06,
    )

    summary_lines = [
        f"~{args.target_price:.0f} band scan from {args.from_session} "
        f"(post-{args.after_volume:,} vol window)"
    ]

    for i, row in enumerate(rows, 1):
        buckets = row["buckets"]
        ks = [k for k, _ in buckets]
        mids = [p for _, p in buckets]
        lo, hi = row["band"]

        fig.add_trace(
            go.Scatter(x=ks, y=mids, mode="lines", line=dict(width=1.2), showlegend=False),
            row=i,
            col=1,
        )
        fig.add_hrect(y0=lo, y1=hi, fillcolor="#16a34a", opacity=0.15, line_width=0, row=i, col=1)
        if row["end_k"] > args.after_volume:
            fig.add_vrect(
                x0=0,
                x1=args.after_volume,
                fillcolor="#94a3b8",
                opacity=0.10,
                line_width=0,
                row=i,
                col=1,
            )

        for _, k, m in row["pre"]:
            fig.add_trace(
                go.Scatter(
                    x=[k],
                    y=[m],
                    mode="markers",
                    marker=dict(size=7, color="#64748b"),
                    showlegend=False,
                ),
                row=i,
                col=1,
            )

        if row["post"]:
            _, k, m = row["post"][0]
            fig.add_trace(
                go.Scatter(
                    x=[k],
                    y=[m],
                    mode="markers",
                    marker=dict(size=11, color="#ea580c", symbol="star"),
                    showlegend=False,
                ),
                row=i,
                col=1,
            )
            end_i = min(len(buckets) - 1, row["post"][0][0] + 40)
            net = (buckets[end_i][1] - m) / TICK
            summary_lines.append(
                f"  {row['session']}: post-{args.after_volume // 1000}k touch vol={k:,} "
                f"mid={m:.2f} (+40b {net:+.0f}t)"
            )
        elif row["end_k"] <= args.after_volume:
            first = row["pre"][0] if row["pre"] else None
            if first:
                summary_lines.append(
                    f"  {row['session']}: session<{args.after_volume // 1000}k — "
                    f"first ~{args.target_price:.0f} vol={first[1]:,} mid={first[2]:.2f}"
                )
            else:
                summary_lines.append(
                    f"  {row['session']}: no ~{args.target_price:.0f} touch "
                    f"(range {min(mids):.2f}-{max(mids):.2f})"
                )
        else:
            summary_lines.append(
                f"  {row['session']}: no post-{args.after_volume // 1000}k touch "
                f"(ends vol={row['end_k']:,} mid={row['end_mid']:.2f})"
            )

        fig.update_yaxes(title_text="$", row=i, col=1)

    fig.update_layout(
        title="<br>".join(summary_lines[:5]),
        height=280 * len(rows),
        template="plotly_white",
    )
    fig.update_xaxes(title_text="Session volume", row=len(rows), col=1)

    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"scan_{args.from_session}_83_after_{args.after_volume // 1000}k.html"
    fig.write_html(str(out), include_plotlyjs="cdn", config={"scrollZoom": True})
    print("\n".join(summary_lines))
    print(f"\nWrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
