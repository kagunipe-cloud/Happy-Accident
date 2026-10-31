#!/usr/bin/env python3
"""Magnet acceptance, true highs, operative tleg (blue) vs usurped POI (orange)."""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import plotly.graph_objects as go

from acceptance_structure import (
    AcceptanceLegStart,
    AcceptanceStructureConfig,
    ZoneBand,
    analyze_acceptance_arc,
    analyze_acceptance_session,
)
from price_acceptance import AcceptanceConfig, detect_acceptance_zones
from range_channel import ChannelConfig, load_session_bars, load_session_buckets
from volume_frame import VolumeBar, VolumeFrame

ROOT = Path(__file__).resolve().parents[1]
MO = ROOT / "research/defensive_share/mo"
OUT = ROOT / "out/structure"


def _episode_x_end(z, session_end_k: int) -> int:
    if z.k_loss is not None:
        return z.k_loss
    return min(z.channel.k_hi, session_end_k)


def _draw_episode(
    fig: go.Figure,
    z,
    label: str,
    *,
    session_end_k: int,
) -> None:
    """One acceptance zone: pink fill from form → end."""
    x0 = z.k_form
    x1 = _episode_x_end(z, session_end_k)
    if x1 <= x0:
        return

    fig.add_shape(
        type="rect",
        x0=x0,
        x1=x1,
        y0=z.p_accept_lo,
        y1=z.p_accept_hi,
        fillcolor="#fbcfe8",
        opacity=0.45,
        line=dict(color="#f472b6", width=1),
        layer="below",
    )
    fig.add_annotation(
        x=x0,
        y=z.p_accept_hi,
        text=label,
        showarrow=False,
        xanchor="left",
        yanchor="bottom",
        font=dict(size=10, color="#9d174d"),
    )


def _band_x0(band: ZoneBand, session: str, k_min: int | None) -> int:
    if band.origin_session == session:
        return band.k_formed
    return k_min if k_min is not None else 0


def _band_x_end(band: ZoneBand, chart_k_max: int) -> int:
    if band.tested and band.k_first_test is not None:
        return band.k_first_test
    return chart_k_max


def _draw_band_lines(
    fig: go.Figure,
    band: ZoneBand,
    session: str,
    chart_k_max: int,
    *,
    k_min: int | None = None,
) -> None:
    if band.k_formed is None:
        return
    if band.origin_session != session and not band.tested:
        return
    x0 = _band_x0(band, session, k_min)
    x1 = _band_x_end(band, chart_k_max)
    if x1 <= x0:
        return
    color = "#2563eb" if band.role == "tleg" else "#ea580c"
    for y in (band.p_lo, band.p_hi):
        fig.add_shape(
            type="line",
            x0=x0,
            x1=x1,
            y0=y,
            y1=y,
            line=dict(color=color, width=1.5, dash="dot"),
            layer="below",
        )


def _draw_extrema(fig: go.Figure, bands: list[ZoneBand], session: str) -> None:
    high_x: list[int] = []
    high_y: list[float] = []
    low_x: list[int] = []
    low_y: list[float] = []
    for band in bands:
        if band.origin_session != session:
            continue
        if band.direction > 0:
            high_x.append(band.k_extremum)
            high_y.append(band.p_extremum)
        else:
            low_x.append(band.k_extremum)
            low_y.append(band.p_extremum)
    if high_x:
        fig.add_trace(
            go.Scatter(
                x=high_x,
                y=high_y,
                mode="markers",
                name="Proven high",
                marker=dict(size=10, color="#dc2626", symbol="circle"),
                showlegend=False,
            )
        )
    if low_x:
        fig.add_trace(
            go.Scatter(
                x=low_x,
                y=low_y,
                mode="markers",
                name="Proven low",
                marker=dict(size=10, color="#16a34a", symbol="circle"),
                showlegend=False,
            )
        )


def build_figure(
    session: str,
    bars: list[VolumeBar],
    zones,
    bands: list[ZoneBand],
    lot_size: int,
    *,
    k_min: int | None = None,
    k_max: int | None = None,
    subtitle: str = "",
) -> go.Figure:
    ks = [b.k for b in bars]
    k_max_val = ks[-1]
    chart_k_max = k_max if k_max is not None else k_max_val
    fig = go.Figure()
    fig.add_trace(
        go.Candlestick(
            x=ks,
            open=[b.open for b in bars],
            high=[b.high for b in bars],
            low=[b.low for b in bars],
            close=[b.close for b in bars],
            name="Price",
            increasing_line_color="#16a34a",
            increasing_fillcolor="#16a34a",
            decreasing_line_color="#dc2626",
            decreasing_fillcolor="#dc2626",
            showlegend=False,
        )
    )
    for i, z in enumerate(zones, start=1):
        _draw_episode(fig, z, f"Z{i}", session_end_k=k_max_val)

    session_bands = [
        b for b in bands
        if b.origin_session == session or (b.tested and b.first_test_session == session)
    ]
    for band in session_bands:
        _draw_band_lines(fig, band, session, chart_k_max, k_min=k_min)
    _draw_extrema(fig, bands, session)

    y0 = min(b.low for b in bars)
    y1 = max(b.high for b in bars)
    pad = max(0.08, (y1 - y0) * 0.06)
    title = f"{session} · {lot_size:,}-lot · {len(zones)} zones"
    if subtitle:
        title += f" · {subtitle}"
    fig.update_layout(
        title=title,
        xaxis_title="Session contracts",
        yaxis_title="Price",
        xaxis_rangeslider_visible=False,
        showlegend=False,
        height=720,
        yaxis=dict(range=[y0 - pad, y1 + pad]),
    )
    if k_min is not None or k_max is not None:
        fig.update_xaxes(range=[k_min or ks[0], k_max or ks[-1]])
    return fig


def render_session(
    session: str,
    *,
    lot_size: int,
    result: dict | None = None,
    k_min: int | None = None,
    k_max: int | None = None,
    subtitle: str = "",
) -> tuple:
    frame = VolumeFrame(lot_size=lot_size, source_lot_size=250)
    acc_cfg = AcceptanceConfig(channel=ChannelConfig(volume_frame=frame))
    struct_cfg = AcceptanceStructureConfig(acceptance=acc_cfg)
    mo = MO / f"{session[:7]}.csv"
    bars = load_session_bars(mo, session, frame)
    buckets = load_session_buckets(mo, session, frame)
    if result is None:
        result = analyze_acceptance_session(session, buckets, bars, struct_cfg)
    zones = result["episodes"]
    bands = result["bands"]
    fig = build_figure(
        session, bars, zones, bands, lot_size,
        k_min=k_min, k_max=k_max, subtitle=subtitle,
    )
    return fig, zones, acc_cfg, buckets, bars, result


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--volume-frame", type=int, default=2500)
    p.add_argument("--sessions", nargs="+", default=["2026-08-25"])
    p.add_argument("--arc", nargs="+", help="Carry tleg/POI bands across sessions")
    p.add_argument("--tag", default="", help="Output suffix, e.g. 250zoom")
    p.add_argument("--k-min", type=int, default=None)
    p.add_argument("--k-max", type=int, default=None)
    p.add_argument("--subtitle", default="")
    p.add_argument("--summarize", action="store_true")
    p.add_argument("--open", action="store_true")
    p.add_argument("--viewer", action="store_true")
    args = p.parse_args()

    if args.volume_frame % 250 != 0:
        raise SystemExit("--volume-frame must be a multiple of 250")

    OUT.mkdir(parents=True, exist_ok=True)
    frame = VolumeFrame(lot_size=args.volume_frame, source_lot_size=250)
    acc_cfg = AcceptanceConfig(channel=ChannelConfig(volume_frame=frame))
    struct_cfg = AcceptanceStructureConfig(acceptance=acc_cfg)

    arc_results: dict[str, dict] = {}
    if args.arc:
        bar_cache: dict[str, list[VolumeBar]] = {}

        def load_buckets(session: str) -> list[tuple[int, float]]:
            mo = MO / f"{session[:7]}.csv"
            bar_cache[session] = load_session_bars(mo, session, frame)
            return load_session_buckets(mo, session, frame)

        rows = analyze_acceptance_arc(
            args.arc,
            load_buckets,
            lambda s: bar_cache[s],
            struct_cfg,
        )
        for r in rows:
            arc_results[r["session"]] = r
        if args.summarize:
            from acceptance_structure import summarize_acceptance_structure
            print(summarize_acceptance_structure(args.arc, load_buckets, lambda s: bar_cache[s], struct_cfg))

    sessions = list(args.sessions)
    if args.arc:
        for s in args.arc:
            if s not in sessions:
                sessions.append(s)

    first_out: Path | None = None
    for session in sessions:
        mo = MO / f"{session[:7]}.csv"
        if not mo.exists():
            print(f"skip {session}")
            continue
        result = arc_results.get(session)
        fig, zones, cfg, buckets, bars, result = render_session(
            session,
            lot_size=args.volume_frame,
            result=result,
            k_min=args.k_min,
            k_max=args.k_max,
            subtitle=args.subtitle or args.tag,
        )
        suffix = f"_{args.tag}" if args.tag else ""
        out = OUT / f"{session}_acceptance{suffix}.html"
        fig.write_html(str(out), include_plotlyjs=True, config={"scrollZoom": True})
        if first_out is None:
            first_out = out
        print(f"{session}: {len(zones)} magnets → {out}")
        for band in result["bands"]:
            if band.origin_session != session:
                continue
            state = "open" if not band.tested else f"tested@{band.k_first_test:,}"
            print(
                f"  {band.role.upper()} {band.p_lo:.2f}-{band.p_hi:.2f}  "
                f"formed@{band.k_formed:,}  {state}  "
                f"ext {band.p_extremum:.2f}@{band.k_extremum:,}"
            )

    if args.viewer:
        viewer = OUT / "acceptance_index.html"
        viewer.write_text(_viewer_html(), encoding="utf-8")
        print(f"Viewer → {viewer}")
        if args.open:
            first_out = viewer

    if args.open and first_out is not None:
        subprocess.run(["open", "-a", "Safari", str(first_out)], check=False)

    return 0


def _viewer_html() -> str:
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Magnet acceptance viewer</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 24px; background: #0f172a; color: #e2e8f0; }
    p { color: #94a3b8; line-height: 1.5; }
    iframe { width: 100%; height: 76vh; border: 1px solid #334155; border-radius: 8px; background: #fff; }
  </style>
</head>
<body>
  <h1>Magnet acceptance</h1>
  <p>
    Pink = acceptance zones · red dot = proven high · green dot = proven low<br>
    Dotted blue = tleg start (to first test) · dotted orange = POI
  </p>
  <iframe src="2026-08-25_acceptance_250zoom.html"></iframe>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
