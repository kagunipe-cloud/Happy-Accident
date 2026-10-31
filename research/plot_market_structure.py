#!/usr/bin/env python3
"""Auto-mark range, excursion break, leg 1, and leg-start zone on sessions."""
from __future__ import annotations

import argparse
from pathlib import Path

import plotly.graph_objects as go

from market_structure import analyze_arc, analyze_session, StructureConfig, LegStartZone
from range_channel import ChannelConfig, load_session_bars, load_session_buckets
from volume_frame import VolumeBar, VolumeFrame

ROOT = Path(__file__).resolve().parents[1]
MO = ROOT / "research/defensive_share/mo"
OUT = ROOT / "out/structure"

SHAPE_STYLE = {
    "horizontal": dict(color="#dc2626", width=2, dash="solid"),
    "flag": dict(color="#ea580c", width=2, dash="dash"),
    "wedge": dict(color="#7c3aed", width=2, dash="dash"),
}


def _draw_consolidation(fig: go.Figure, ch, label: str, *, annotate: bool = True) -> None:
    style = SHAPE_STYLE.get(ch.shape, SHAPE_STYLE["horizontal"])
    line = dict(**style)
    k1, k2 = ch.k_lo, ch.k_hi
    if ch.shape == "horizontal" or ch.p_lo_start is None:
        for y in (ch.p_lo, ch.p_hi):
            fig.add_shape(type="line", x0=k1, x1=k2, y0=y, y1=y, line=line)
    else:
        fig.add_shape(
            type="line",
            x0=k1,
            x1=k2,
            y0=ch.p_lo_start,
            y1=ch.p_lo_end,
            line=line,
        )
        fig.add_shape(
            type="line",
            x0=k1,
            x1=k2,
            y0=ch.p_hi_start,
            y1=ch.p_hi_end,
            line=line,
        )
    if annotate:
        fig.add_annotation(
            x=k1,
            y=ch.p_hi,
            text=f"{label} {ch.shape}",
            showarrow=False,
            xanchor="left",
            font=dict(size=9, color=style["color"]),
            ay=-10,
        )


def _zone_x_bounds(
    z: LegStartZone,
    session: str,
    ks: list[int],
    k_max: int,
) -> tuple[int, int]:
    if z.origin_session == session:
        x0 = z.k_origin
        if z.tested and z.first_test_session == session and z.k_first_test is not None:
            x1 = z.k_first_test
        else:
            x1 = z.k_excursion
    else:
        x0 = ks[0]
        if z.tested and z.first_test_session == session and z.k_first_test is not None:
            x1 = z.k_first_test
        else:
            x1 = k_max
    return x0, x1


def build_figure(
    session: str,
    result: dict,
    bars: list[VolumeBar],
    lot_size: int,
    carry_zone=None,
) -> go.Figure:
    ks = [b.k for b in bars]
    k_max = ks[-1]
    closes = [b.close for b in bars]

    fig = go.Figure()
    fig.add_trace(
        go.Candlestick(
            x=ks,
            open=[b.open for b in bars],
            high=[b.high for b in bars],
            low=[b.low for b in bars],
            close=closes,
            name="Price",
            increasing_line_color="#16a34a",
            increasing_fillcolor="#16a34a",
            decreasing_line_color="#dc2626",
            decreasing_fillcolor="#dc2626",
        )
    )

    brk = result["break"]
    leg1 = result["leg1"]
    zone = result["zone"] or carry_zone
    channels = result.get("channels") or []
    events = result.get("events") or []
    event_keys = {(e.consolidation.k_lo, e.consolidation.k_hi) for e in events}

    for i, ch in enumerate(channels, start=1):
        if (ch.k_lo, ch.k_hi) not in event_keys:
            continue
        _draw_consolidation(fig, ch, f"C{i}", annotate=True)

    event_colors = ["#dc2626", "#b45309", "#9333ea", "#0369a1", "#0f766e"]
    for ei, ev in enumerate(events):
        color = event_colors[ei % len(event_colors)]
        is_primary = brk and ev.break_event.k == brk.k
        lw = 2.5 if is_primary else 1.5
        op = 0.22 if is_primary else 0.10
        leg1e = ev.leg1
        brke = leg1e.break_event
        tag = f"E{ei + 1}" + ("*" if is_primary else "")
        fig.add_trace(
            go.Scatter(
                x=[leg1e.k_peak],
                y=[leg1e.p_peak],
                mode="markers+text",
                name=f"{tag} leg start",
                marker=dict(size=12 if is_primary else 10, color=color, symbol="star"),
                text=[tag],
                textposition="top center" if brke.direction > 0 else "bottom center",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=[leg1e.k_end],
                y=[leg1e.p_end],
                mode="markers+text",
                name=f"{tag} leg-down peak",
                marker=dict(size=10 if is_primary else 8, color="#16a34a", symbol="star"),
                text=[f"{tag}↓"],
                textposition="bottom center" if brke.direction > 0 else "top center",
            )
        )
        z = ev.zone
        if is_primary and zone and zone.origin_session != session:
            pass
        else:
            x0, x1 = _zone_x_bounds(z, session, ks, k_max)
            fig.add_shape(
                type="rect",
                x0=x0,
                x1=x1,
                y0=z.p_lo,
                y1=z.p_hi,
                fillcolor=color,
                opacity=op,
                line=dict(color=color, width=lw),
                layer="below",
            )

    if zone and not any(ev.zone is zone for ev in events):
        x0, x1 = _zone_x_bounds(zone, session, ks, k_max)
        fig.add_shape(
            type="rect",
            x0=x0,
            x1=x1,
            y0=zone.p_lo,
            y1=zone.p_hi,
            fillcolor="#16a34a",
            opacity=0.18,
            line=dict(color="#16a34a", width=1.5),
            layer="below",
        )
        if zone.tested and zone.first_test_session == session and zone.k_first_test is not None:
            fig.add_annotation(
                x=zone.k_first_test,
                y=zone.p_hi,
                text="1st test",
                showarrow=True,
                arrowhead=2,
                ax=30,
                ay=-30,
                font=dict(size=10),
            )

    if result["test_hit"] and not (zone and zone.origin_session == session):
        k, p = result["test_hit"]
        fig.add_trace(
            go.Scatter(
                x=[k],
                y=[p],
                mode="markers",
                name="Zone test",
                marker=dict(size=10, color="#64748b"),
            )
        )

    ypad = max(0.08, (max(closes) - min(closes)) * 0.08)
    parts = [session, f"{lot_size:,}-lot", f"{len(channels)} consol", f"{len(events)} events"]
    if brk:
        parts.append(f"rng {brk.range.p_lo:.2f}-{brk.range.p_hi:.2f}")
    if zone:
        parts.append(f"zone {zone.p_lo:.2f}-{zone.p_hi:.2f}")
    fig.update_layout(
        title=" · ".join(parts),
        xaxis=dict(title="Session volume (contracts)", rangeslider=dict(visible=True)),
        yaxis=dict(title="Price ($)", range=[min(closes) - ypad, max(closes) + ypad]),
        template="plotly_white",
        height=720,
        hovermode="x unified",
        dragmode="zoom",
    )
    return fig


def write_viewer(figures: dict[str, go.Figure], out_path: Path, lot_size: int) -> None:
    names = list(figures.keys())
    parts = []
    for i, sess in enumerate(names):
        div_id = f"plot_{sess.replace('-', '_')}"
        frag = figures[sess].to_html(full_html=False, include_plotlyjs=False, div_id=div_id)
        disp = "block" if i == 0 else "none"
        parts.append(f'<div id="wrap_{div_id}" class="panel" style="display:{disp}">{frag}</div>')

    html = f"""<!doctype html>
<html><head><meta charset=utf-8><title>Market structure</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
body {{ font-family: system-ui; margin: 16px 20px; background: #f8fafc; }}
p {{ color: #475569; }}
select {{ font-size: 1rem; padding: 6px 10px; margin-bottom: 12px; }}
.panel {{ background: #fff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 8px; }}
</style></head><body>
<h1>Auto-marked structure</h1>
<p>{lot_size:,}-contract candles · C1…Cn = consolidations (red=range, orange=flag, purple=wedge) · E1* = primary break/leg/zone · * = zone carried on arc</p>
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


def make_config(lot_size: int) -> StructureConfig:
    frame = VolumeFrame(lot_size=lot_size, source_lot_size=250)
    return StructureConfig(channel=ChannelConfig(volume_frame=frame))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument(
        "--volume-frame",
        type=int,
        default=2500,
        help="Contracts per candle (multiple of 250; default 2500)",
    )
    p.add_argument(
        "--sessions",
        nargs="+",
        default=["2026-08-25", "2026-08-26", "2026-08-27", "2026-08-28", "2026-08-05", "2021-02-23"],
    )
    p.add_argument("--arc", nargs="+", help="Sessions linked by carrying leg-start zone")
    args = p.parse_args()

    if args.volume_frame % 250 != 0:
        raise SystemExit("--volume-frame must be a multiple of 250")

    cfg = make_config(args.volume_frame)
    figures: dict[str, go.Figure] = {}
    arc_results: dict[str, dict] = {}
    bar_cache: dict[str, list[VolumeBar]] = {}

    def load(session: str, mo_path: Path) -> list[tuple[int, float]]:
        frame = VolumeFrame(lot_size=args.volume_frame, source_lot_size=250)
        bar_cache[session] = load_session_bars(mo_path, session, frame)
        return load_session_buckets(mo_path, session, frame)

    if args.arc:
        mo = MO / f"{args.arc[0][:7]}.csv"
        for s in args.arc:
            load(s, mo)
        arc_rows = analyze_arc(
            args.arc,
            lambda s: [(b.k, b.close) for b in bar_cache[s]],
            cfg,
            load_bars=lambda s: bar_cache[s],
        )
        for r in arc_rows:
            arc_results[r["session"]] = r

    for session in args.sessions:
        mo = MO / f"{session[:7]}.csv"
        if not mo.exists():
            print(f"skip {session}")
            continue
        buckets = load(session, mo)
        bars = bar_cache[session]
        if session in arc_results:
            r = arc_results[session]
        else:
            r = analyze_session(session, buckets, cfg, bars=bars)
            r = {**r, "buckets": buckets}
        carry = None
        if args.arc and session in arc_results:
            idx = args.arc.index(session)
            if idx > 0:
                prev = arc_results[args.arc[idx - 1]]["zone"]
                if prev and prev.origin_session != session:
                    carry = prev
        bars = bar_cache[session]
        fig = build_figure(session, r, bars, args.volume_frame, carry)
        figures[session] = fig
        solo = OUT / f"{session}_structure.html"
        fig.write_html(str(solo), include_plotlyjs="cdn", config={"scrollZoom": True})
        print(f"{session}:", end="")
        print(f" {len(r.get('channels', []))}consol/{len(r.get('events', []))}evt", end="")
        if r["break"]:
            print(f" break@{r['break'].k:,}", end="")
        if r["leg1"]:
            print(f" leg@{r['leg1'].k_peak:,} {r['leg1'].p_peak:.2f}", end="")
            print(f"→{r['leg1'].p_end:.2f}", end="")
        if r["zone"]:
            z = r["zone"]
            print(f" zone {z.p_lo:.2f}-{z.p_hi:.2f}", end="")
        if r["test_hit"]:
            print(f" TEST@{r['test_hit'][0]:,}", end="")
        print()

    viewer = OUT / "structure_marked.html"
    write_viewer(figures, viewer, args.volume_frame)
    print(f"\n{args.volume_frame:,}-lot candles · Open: {viewer}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
