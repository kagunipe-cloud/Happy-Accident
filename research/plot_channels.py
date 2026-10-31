#!/usr/bin/env python3
"""Interactive viewer for horizontal price-channel ranges."""
from __future__ import annotations

import argparse
from pathlib import Path

import plotly.graph_objects as go

from range_channel import ChannelConfig, detect_channels, load_session_buckets, summarize

ROOT = Path(__file__).resolve().parents[1]
MO = ROOT / "research/defensive_share/mo"
OUT = ROOT / "out/structure"


def build_figure(session: str, buckets, channels, cfg: ChannelConfig) -> go.Figure:
    ks = [k for k, _ in buckets]
    mids = [p for _, p in buckets]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=ks,
            y=mids,
            mode="lines",
            name="Mid",
            line=dict(color="#1e293b", width=1.5),
            hovertemplate="vol=%{x:,}<br>mid=%{y:.4f}<extra></extra>",
        )
    )

    for i, c in enumerate(channels):
        fig.add_shape(
            type="rect",
            x0=c.k_lo,
            x1=c.k_hi,
            y0=c.p_lo,
            y1=c.p_hi,
            fillcolor="#2563eb",
            opacity=0.15,
            line=dict(color="#2563eb", width=1.5),
            layer="below",
        )
        # upper test band (top 10% of channel)
        fig.add_hrect(
            y0=c.p_hi - c.tol,
            y1=c.p_hi,
            line_width=0,
            fillcolor="#16a34a",
            opacity=0.12,
            layer="below",
        )
        fig.add_hrect(
            y0=c.p_lo,
            y1=c.p_lo + c.tol,
            line_width=0,
            fillcolor="#dc2626",
            opacity=0.12,
            layer="below",
        )
        fig.add_annotation(
            x=c.k_lo,
            y=c.p_hi,
            text=f"C{i+1} ↑{c.upper_tests} ↓{c.lower_tests}",
            showarrow=False,
            xanchor="left",
            yanchor="bottom",
            font=dict(size=10, color="#1e3a8a"),
            bgcolor="rgba(255,255,255,0.7)",
        )

    ypad = max(0.05, (max(mids) - min(mids)) * 0.08)
    fig.update_layout(
        title=(
            f"{session} · {len(channels)} channels "
            f"(≥{cfg.min_tests} tests/side, tol={cfg.tol_frac:.0%} of height) · scroll/box zoom"
        ),
        xaxis=dict(title="Session volume (contracts)", rangeslider=dict(visible=True)),
        yaxis=dict(title="Mid ($)", range=[min(mids) - ypad, max(mids) + ypad]),
        hovermode="x unified",
        template="plotly_white",
        height=720,
        margin=dict(l=60, r=20, t=50, b=60),
        dragmode="zoom",
    )
    return fig


def write_combined_viewer(figures: dict[str, go.Figure], out_path: Path) -> None:
    names = list(figures.keys())
    parts = []
    for i, sess in enumerate(names):
        div_id = f"plot_{sess.replace('-', '_')}"
        frag = figures[sess].to_html(full_html=False, include_plotlyjs=False, div_id=div_id)
        disp = "block" if i == 0 else "none"
        parts.append(f'<div id="wrap_{div_id}" class="panel" style="display:{disp}">{frag}</div>')

    html = f"""<!doctype html>
<html><head><meta charset=utf-8><title>CL price channels</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
body {{ font-family: system-ui; margin: 16px 20px; background: #f8fafc; }}
h1 {{ font-size: 1.2rem; margin: 0 0 6px; }}
p {{ color: #475569; margin: 0 0 12px; }}
select {{ font-size: 1rem; padding: 6px 10px; margin-bottom: 12px; }}
.panel {{ background: #fff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 8px; }}
</style></head><body>
<h1>CL horizontal channels</h1>
<p>Blue box = horizontal price channel. Green/red tint = upper/lower 10% test bands. Label = test counts. Box width = first→last band touch (not a balance window).</p>
<select id="sess" onchange="showSession(this.value)">
{"".join(f'<option value="{s}">{s}</option>' for s in names)}
</select>
{"".join(parts)}
<script>
function showSession(s) {{
  document.querySelectorAll('.panel').forEach(el => el.style.display='none');
  const el = document.getElementById('wrap_plot_'+s.replace(/-/g,'_'));
  if (el) {{ el.style.display='block'; window.dispatchEvent(new Event('resize')); }}
}}
</script></body></html>"""
    out_path.write_text(html, encoding="utf-8")


def main() -> int:
    p = argparse.ArgumentParser(description="Plot horizontal price channels")
    p.add_argument(
        "--sessions",
        nargs="+",
        default=["2026-08-25", "2026-08-26", "2026-08-06", "2022-03-07", "2022-03-02"],
    )
    p.add_argument("--min-tests", type=int, default=3)
    p.add_argument("--min-width-ticks", type=float, default=8.0)
    p.add_argument("--max-width-ticks", type=float, default=80.0)
    p.add_argument("--cluster-ticks", type=float, default=8.0)
    p.add_argument("--extrema-order", type=int, default=5)
    args = p.parse_args()

    cfg = ChannelConfig(
        min_tests=args.min_tests,
        min_width_ticks=args.min_width_ticks,
        max_width_ticks=args.max_width_ticks,
        cluster_ticks=args.cluster_ticks,
        extrema_order=args.extrema_order,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    figures: dict[str, go.Figure] = {}

    for session in args.sessions:
        mo = MO / f"{session[:7]}.csv"
        if not mo.exists():
            print(f"skip {session}")
            continue
        buckets = load_session_buckets(mo, session)
        channels = detect_channels(session, buckets, cfg)
        print(summarize(session, buckets, cfg))
        print()
        fig = build_figure(session, buckets, channels, cfg)
        figures[session] = fig
        solo = OUT / f"{session}_channels.html"
        fig.write_html(str(solo), include_plotlyjs="cdn", config={"scrollZoom": True})
        print(f"  -> {solo}")

    viewer = OUT / "channels.html"
    write_combined_viewer(figures, viewer)
    print(f"\nOpen: {viewer}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
