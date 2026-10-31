#!/usr/bin/env python3
"""Interactive zoom/pan structure viewer (Plotly HTML)."""
from __future__ import annotations

import argparse
from pathlib import Path

import plotly.graph_objects as go

from structure import StructureConfig, detect_structure, load_session_buckets, summarize

ROOT = Path(__file__).resolve().parents[1]
MO = ROOT / "research/defensive_share/mo"
OUT = ROOT / "out/structure"


def structural_ranges(starts, legs):
    seen = set()
    out = []
    for ls in starts:
        r = ls.range
        key = (round(r.p_lo, 4), round(r.p_hi, 4), r.k_lo)
        if key not in seen:
            seen.add(key)
            out.append(r)
    for leg in legs:
        r = leg.close_range
        key = (round(r.p_lo, 4), round(r.p_hi, 4), r.k_lo)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def build_figure(session: str, buckets, cfg: StructureConfig) -> go.Figure:
    ranges, starts, legs = detect_structure(session, buckets, cfg)
    plot_ranges = structural_ranges(starts, legs)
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

    for i, r in enumerate(plot_ranges):
        fig.add_shape(
            type="rect",
            x0=r.k_lo,
            x1=r.k_hi,
            y0=r.p_lo,
            y1=r.p_hi,
            fillcolor="#2563eb",
            opacity=0.12,
            line=dict(color="#2563eb", width=1),
            layer="below",
        )
        fig.add_annotation(
            x=r.k_lo,
            y=r.p_hi,
            text=f"R{i+1}",
            showarrow=False,
            yanchor="bottom",
            font=dict(size=10, color="#1d4ed8"),
        )

    for i, leg in enumerate(legs):
        color = "#16a34a" if leg.direction > 0 else "#dc2626"
        fig.add_vrect(
            x0=leg.k_open,
            x1=leg.k_close,
            fillcolor=color,
            opacity=0.15,
            line_width=0,
            layer="below",
        )
        fig.add_trace(
            go.Scatter(
                x=[leg.k_open, leg.k_close],
                y=[leg.p_open, leg.p_close],
                mode="markers+text",
                marker=dict(size=9, color=color, line=dict(width=1, color="white")),
                text=[f"L{i+1}", ""],
                textposition="top center",
                name=f"Leg {i+1}",
                hovertemplate=(
                    f"L{i+1} {'UP' if leg.direction>0 else 'DN'}<br>"
                    f"k=%{{x:,}} mid=%{{y:.4f}}<br>"
                    f"move={leg.ticks:+.0f}t<extra></extra>"
                ),
                showlegend=False,
            )
        )

    for j, ls in enumerate(starts):
        color = "#16a34a" if ls.direction > 0 else "#dc2626"
        sym = "triangle-up" if ls.direction > 0 else "triangle-down"
        fig.add_trace(
            go.Scatter(
                x=[ls.k],
                y=[ls.price],
                mode="markers",
                marker=dict(size=14, color=color, symbol=sym, line=dict(width=1, color="#111")),
                name=f"Start {j+1}",
                hovertemplate=(
                    f"START {'UP' if ls.direction>0 else 'DN'}<br>"
                    f"k=%{{x:,}} mid=%{{y:.4f}}<br>"
                    f"from {ls.range.p_lo:.2f}-{ls.range.p_hi:.2f}<extra></extra>"
                ),
                showlegend=False,
            )
        )

    ypad = max(0.05, (max(mids) - min(mids)) * 0.02)
    fig.update_layout(
        title=dict(
            text=(
                f"{session} · ranges={len(ranges)} legs={len(legs)} · "
                "scroll=zoom · drag=pan · double-click=reset"
            ),
            x=0.01,
            xanchor="left",
        ),
        xaxis=dict(title="Session volume (contracts)", rangeslider=dict(visible=True)),
        yaxis=dict(title="Mid ($)", range=[min(mids) - ypad, max(mids) + ypad]),
        hovermode="x unified",
        template="plotly_white",
        height=700,
        margin=dict(l=60, r=20, t=60, b=60),
        dragmode="zoom",
    )
    return fig


def build_combined_viewer(sessions_data: dict[str, go.Figure], out_path: Path) -> None:
    """Single HTML with session tabs via plotly dropdown."""
    session_names = list(sessions_data.keys())
    if not session_names:
        raise SystemExit("no sessions")

    # use first fig as base, add updatemenus to swap traces/shapes
    # simpler: write one html per session + index with iframes OR one file with all figures hidden

    parts = []
    for i, (sess, fig) in enumerate(sessions_data.items()):
        div_id = f"plot_{sess.replace('-', '_')}"
        fragment = fig.to_html(full_html=False, include_plotlyjs=False, div_id=div_id)
        display = "block" if i == 0 else "none"
        parts.append(f'<div id="wrap_{div_id}" class="panel" style="display:{display}">{fragment}</div>')

    html = f"""<!doctype html>
<html><head>
<meta charset=utf-8>
<title>CL structure viewer</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 0; padding: 16px 20px; background: #f8fafc; }}
  h1 {{ margin: 0 0 8px; font-size: 1.25rem; }}
  .hint {{ color: #475569; margin-bottom: 12px; font-size: 0.9rem; }}
  select {{ font-size: 1rem; padding: 6px 10px; margin-bottom: 12px; }}
  .panel {{ background: white; border: 1px solid #cbd5e1; border-radius: 8px; padding: 8px; }}
</style>
</head><body>
<h1>CL structure — interactive</h1>
<p class="hint">Box-zoom or scroll to zoom · drag to pan · rangeslider below chart · double-click resets axes.</p>
<label for="sess">Session </label>
<select id="sess" onchange="showSession(this.value)">
{"".join(f'<option value="{s}">{s}</option>' for s in session_names)}
</select>
{"".join(parts)}
<script>
function showSession(s) {{
  document.querySelectorAll('.panel').forEach(el => el.style.display = 'none');
  const id = 'wrap_plot_' + s.replace(/-/g, '_');
  const el = document.getElementById(id);
  if (el) {{ el.style.display = 'block'; window.dispatchEvent(new Event('resize')); }}
}}
</script>
</body></html>"""
    out_path.write_text(html, encoding="utf-8")


def main() -> int:
    p = argparse.ArgumentParser(description="Interactive CL structure viewer")
    p.add_argument(
        "--sessions",
        nargs="+",
        default=["2022-03-02", "2022-03-07", "2026-08-06", "2026-08-25", "2026-08-26"],
    )
    p.add_argument("--min-range-ticks", type=float, default=12.0)
    p.add_argument("--break-ticks", type=float, default=4.0)
    p.add_argument("--min-range-buckets", type=int, default=18)
    args = p.parse_args()

    cfg = StructureConfig(
        min_range_ticks=args.min_range_ticks,
        break_ticks=args.break_ticks,
        min_range_buckets=args.min_range_buckets,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    figures: dict[str, go.Figure] = {}

    for session in args.sessions:
        mo_path = MO / f"{session[:7]}.csv"
        if not mo_path.exists():
            print(f"skip {session}")
            continue
        buckets = load_session_buckets(mo_path, session)
        print(summarize(session, buckets, cfg))
        print()
        fig = build_figure(session, buckets, cfg)
        figures[session] = fig
        solo = OUT / f"{session}_interactive.html"
        fig.write_html(str(solo), include_plotlyjs="cdn", config={"scrollZoom": True, "displayModeBar": True})
        print(f"  -> {solo}")

    combined = OUT / "viewer.html"
    build_combined_viewer(figures, combined)
    print(f"\nOpen: {combined}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
