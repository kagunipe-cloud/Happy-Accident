#!/usr/bin/env python3
"""Plot the next ~83 touch after a session volume cutoff (e.g. 0-200k window)."""
from __future__ import annotations

import argparse
from pathlib import Path

import plotly.graph_objects as go

from range_channel import TICK, detect_channels, load_session_buckets

ROOT = Path(__file__).resolve().parents[1]
MO = ROOT / "research/defensive_share/mo"
OUT = ROOT / "out/structure"


def band_events(buckets, band_lo: float, band_hi: float) -> list[tuple[int, int, float]]:
    events: list[tuple[int, int, float]] = []
    inside = False
    for i, (k, m) in enumerate(buckets):
        now = band_lo <= m <= band_hi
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


def build_figure(
    session: str,
    buckets,
    band_lo: float,
    band_hi: float,
    channels,
    after_volume: int,
    forward: int,
) -> go.Figure:
    ks = [k for k, _ in buckets]
    mids = [p for _, p in buckets]
    events = band_events(buckets, band_lo, band_hi)
    in_window = [e for e in events if e[1] <= after_volume]
    after = [e for e in events if e[1] > after_volume]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=ks,
            y=mids,
            mode="lines",
            name="Mid",
            line=dict(color="#1e293b", width=1.5),
        )
    )

    for c in channels:
        fig.add_hrect(y0=c.p_lo, y1=c.p_hi, fillcolor="#2563eb", opacity=0.10, line_width=0)

    fig.add_vrect(
        x0=0,
        x1=after_volume,
        fillcolor="#94a3b8",
        opacity=0.12,
        line_width=0,
        annotation_text=f"0–{after_volume // 1000}k window",
        annotation_position="top left",
    )
    fig.add_hrect(y0=band_lo, y1=band_hi, fillcolor="#16a34a", opacity=0.18, line_width=0)

    for n, (_, k, m) in enumerate(in_window, 1):
        fig.add_trace(
            go.Scatter(
                x=[k],
                y=[m],
                mode="markers+text",
                name="Touches in window",
                marker=dict(size=9, color="#64748b", symbol="circle"),
                text=[str(n)],
                textposition="top center",
                showlegend=n == 1,
            )
        )

    title_extra = ""
    if after:
        nxt_i, nxt_k, nxt_m = after[0]
        end_i = min(len(buckets) - 1, nxt_i + forward)
        fig.add_trace(
            go.Scatter(
                x=[nxt_k],
                y=[nxt_m],
                mode="markers+text",
                name="Next touch after window",
                marker=dict(size=14, color="#ea580c", symbol="star"),
                text=["NEXT"],
                textposition="top center",
            )
        )
        fig.add_vline(x=nxt_k, line_dash="dash", line_color="#ea580c", opacity=0.5)
        fig.add_annotation(
            x=nxt_k,
            y=nxt_m,
            ax=80,
            ay=-40,
            text=(
                f"1st touch after {after_volume:,}<br>"
                f"mid={nxt_m:.2f}<br>"
                f"+{forward}b: {(mids[end_i]-nxt_m)/TICK:+.0f}t"
            ),
            showarrow=True,
            arrowhead=2,
            bgcolor="rgba(255,255,255,0.9)",
        )
        title_extra = f" · next @ vol {nxt_k:,}"
    else:
        last_k, last_m = buckets[-1][0], buckets[-1][1]
        fig.add_annotation(
            x=after_volume + (last_k - after_volume) * 0.35,
            y=(band_lo + band_hi) / 2,
            text=(
                f"No touch of {band_lo:.2f}–{band_hi:.2f}<br>"
                f"after vol {after_volume:,}<br>"
                f"(session ends {last_m:.2f})"
            ),
            showarrow=False,
            bgcolor="rgba(255,255,255,0.92)",
            bordercolor="#ea580c",
            font=dict(color="#9a3412"),
        )

    ypad = max(0.10, (max(mids) - min(mids)) * 0.10)
    fig.update_layout(
        title=f"{session} · ~83 after 0–{after_volume // 1000}k window{title_extra}",
        xaxis_title="Session volume (contracts)",
        yaxis_title="Mid ($)",
        yaxis=dict(range=[min(mids) - ypad, max(mids) + ypad]),
        xaxis=dict(rangeslider=dict(visible=True)),
        template="plotly_white",
        height=720,
        hovermode="x unified",
        dragmode="zoom",
    )
    return fig


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--session", default="2026-08-25")
    p.add_argument("--target-price", type=float, default=83.0)
    p.add_argument("--after-volume", type=int, default=200_000)
    p.add_argument("--forward", type=int, default=40)
    args = p.parse_args()

    mo = MO / f"{args.session[:7]}.csv"
    buckets = load_session_buckets(mo, args.session)
    channels = detect_channels(args.session, buckets)
    band_lo, band_hi = level_band(args.target_price, buckets, args.session)
    events = band_events(buckets, band_lo, band_hi)
    in_window = [e for e in events if e[1] <= args.after_volume]
    after = [e for e in events if e[1] > args.after_volume]

    fig = build_figure(
        args.session,
        buckets,
        band_lo,
        band_hi,
        channels,
        args.after_volume,
        args.forward,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{args.session}_after_{args.after_volume // 1000}k_{args.target_price:.0f}.html"
    fig.write_html(str(out), include_plotlyjs="cdn", config={"scrollZoom": True})

    print(f"Session: {args.session}  band: {band_lo:.2f}–{band_hi:.2f}")
    print(f"Touches inside 0–{args.after_volume:,}: {len(in_window)}")
    for n, (_, k, m) in enumerate(in_window, 1):
        print(f"  #{n} vol={k:,} mid={m:.2f}")
    print(f"Touches after {args.after_volume:,}: {len(after)}")
    if after:
        _, k, m = after[0]
        end = min(len(buckets) - 1, after[0][0] + args.forward)
        print(f"Next: vol={k:,} mid={m:.2f}  +{args.forward}b={(buckets[end][1]-m)/TICK:+.0f}t")
    else:
        print(f"No revisit — session ends vol={buckets[-1][0]:,} mid={buckets[-1][1]:.2f}")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
