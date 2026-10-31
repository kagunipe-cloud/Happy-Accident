#!/usr/bin/env python3
"""Chart CL session structure: ranges, leg starts, legs."""
from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.patches as mpatches

from structure import StructureConfig, detect_structure, load_session_buckets, summarize

ROOT = Path(__file__).resolve().parents[1]
MO = ROOT / "research/defensive_share/mo"
OUT = ROOT / "out/structure"


def plot_session(
    session: str,
    mo_path: Path,
    out_path: Path,
    cfg: StructureConfig,
) -> None:
    buckets = load_session_buckets(mo_path, session)
    if not buckets:
        raise SystemExit(f"no buckets for {session} in {mo_path}")

    ranges, starts, legs = detect_structure(session, buckets, cfg)
    ks = [k for k, _ in buckets]
    mids = [p for _, p in buckets]

    # chart only structural ranges (leg start parent + leg close), not every scan hit
    struct_keys = set()
    plot_ranges: list = []
    for ls in starts:
        r = ls.range
        key = (round(r.p_lo, 4), round(r.p_hi, 4), r.k_lo)
        if key not in struct_keys:
            struct_keys.add(key)
            plot_ranges.append(r)
    for leg in legs:
        r = leg.close_range
        key = (round(r.p_lo, 4), round(r.p_hi, 4), r.k_lo)
        if key not in struct_keys:
            struct_keys.add(key)
            plot_ranges.append(r)

    fig, ax = plt.subplots(figsize=(14, 6))
    ax.plot(ks, mids, color="#1e293b", linewidth=0.9, label="Mid (250-lot buckets)")

    # ranges — blue band (structural only)
    for i, r in enumerate(plot_ranges):
        ax.axhspan(r.p_lo, r.p_hi, xmin=0, xmax=1, alpha=0.08, color="#2563eb", zorder=0)
        ax.hlines([r.p_lo, r.p_hi], r.k_lo, r.k_hi, colors="#2563eb", linewidth=1.2, alpha=0.7)
        ax.text(
            r.k_lo,
            r.p_hi,
            f"R{i+1}",
            fontsize=8,
            color="#1d4ed8",
            va="bottom",
        )

    # legs — green/red span
    for i, leg in enumerate(legs):
        color = "#16a34a" if leg.direction > 0 else "#dc2626"
        ax.axvspan(leg.k_open, leg.k_close, alpha=0.12, color=color, zorder=1)
        ax.scatter(
            [leg.k_open, leg.k_close],
            [leg.p_open, leg.p_close],
            c=color,
            s=40,
            zorder=5,
            edgecolors="white",
            linewidths=0.5,
        )
        ax.annotate(
            f"L{i+1} {leg.ticks:+.0f}t",
            (leg.k_open, leg.p_open),
            textcoords="offset points",
            xytext=(4, 8 if leg.direction > 0 else -12),
            fontsize=8,
            color=color,
        )

    # leg starts — triangles
    for ls in starts:
        marker = "^" if ls.direction > 0 else "v"
        color = "#16a34a" if ls.direction > 0 else "#dc2626"
        ax.scatter(
            [ls.k],
            [ls.price],
            marker=marker,
            s=120,
            c=color,
            zorder=6,
            edgecolors="black",
            linewidths=0.6,
        )

    ax.set_title(
        f"CL structure · {session}\n"
        f"ranges={len(ranges)} ({len(plot_ranges)} on chart)  leg_starts={len(starts)}  legs={len(legs)}  "
        f"(min_rng={cfg.min_range_ticks:.0f}t, break={cfg.break_ticks:.0f}t)",
        fontsize=11,
    )
    ax.set_xlabel("Session volume (contracts traded, 250-lot buckets)")
    ax.set_ylabel("Mid price ($)")
    ax.grid(True, alpha=0.25)

    legend = [
        mpatches.Patch(color="#2563eb", alpha=0.3, label="Established range"),
        mpatches.Patch(color="#16a34a", alpha=0.3, label="Up leg"),
        mpatches.Patch(color="#dc2626", alpha=0.3, label="Down leg"),
        plt.Line2D([0], [0], marker="^", color="w", markerfacecolor="#16a34a", markersize=8, label="Leg start up"),
        plt.Line2D([0], [0], marker="v", color="w", markerfacecolor="#dc2626", markersize=8, label="Leg start down"),
    ]
    ax.legend(handles=legend, loc="upper left", fontsize=8)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def main() -> int:
    p = argparse.ArgumentParser(description="Plot CL price-action structure")
    p.add_argument(
        "--sessions",
        nargs="+",
        default=["2022-03-02", "2022-03-07", "2026-08-06", "2026-08-25", "2026-08-26"],
    )
    p.add_argument("--mo", type=Path, default=None, help="MONTH.csv path (default from session month)")
    p.add_argument("--min-range-ticks", type=float, default=10.0)
    p.add_argument("--break-ticks", type=float, default=3.0)
    p.add_argument("--min-range-buckets", type=int, default=14)
    args = p.parse_args()

    cfg = StructureConfig(
        min_range_ticks=args.min_range_ticks,
        break_ticks=args.break_ticks,
        min_range_buckets=args.min_range_buckets,
    )

    print(f"Writing charts -> {OUT}/")
    for session in args.sessions:
        month = session[:7]
        mo_path = args.mo or MO / f"{month}.csv"
        if not mo_path.exists():
            print(f"skip {session}: missing {mo_path}")
            continue
        buckets = load_session_buckets(mo_path, session)
        print(summarize(session, buckets, cfg))
        print()
        out_path = OUT / f"{session}.png"
        plot_session(session, mo_path, out_path, cfg)
        print(f"  -> {out_path}")

    index = OUT / "index.html"
    sessions_done = [s for s in args.sessions if (OUT / f"{s}.png").exists()]
    html = [
        "<!doctype html><html><head><meta charset=utf-8>",
        "<title>CL structure charts</title>",
        "<style>body{font-family:system-ui;max-width:960px;margin:24px auto;padding:0 16px}",
        "img{max-width:100%;border:1px solid #ccc;margin:24px 0}",
        "h2{margin-top:48px}</style></head><body>",
        "<h1>CL price-action structure</h1>",
        "<p><b><a href='viewer.html'>Interactive viewer (zoom/pan)</a></b> — use this to inspect legs.</p>",
        "<p>Static PNGs below. Blue band = established range. Shaded column = leg. Triangle = leg start.</p>",
    ]
    for s in sessions_done:
        html.append(f"<h2>{s}</h2><img src='{s}.png' alt='{s}'>")
    html.append("</body></html>")
    index.write_text("\n".join(html), encoding="utf-8")
    print(f"\nOpen: {index}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
