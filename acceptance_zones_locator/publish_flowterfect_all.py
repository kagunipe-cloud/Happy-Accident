#!/usr/bin/env python3
"""Reports + weekly charts + master index for all Flowterfect stitched runs."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

from backtest_revisit import MCI_OUT, leg_pnl_ticks  # noqa: E402

MCI = MCI_OUT
TIER_STUDY = MCI / "target_tier_study"
STITCHED = MCI / "backtest_revisit_stitched"
STRATEGY = MCI / "strategy_compare"
MASTER = MCI / "flowterfect_index.html"
MIN_TIER_LEGS = 1000
MIN_SCALE_LEGS = 400


def pnl_row(r: pd.Series) -> float:
    if str(r.get("strategy", "")).startswith("scale_out") and pd.notna(r.get("pnl_ticks")):
        return float(r.pnl_ticks)
    return leg_pnl_ticks(r.side, r.entry_px, r.exit_px, r.outcome)


def write_tick_summary(trades: Path, out_csv: Path, label: str) -> None:
    df = pd.read_csv(trades)
    closed_mask = df.outcome.isin(["win", "loss", "complete", "stopped"])
    closed = df[closed_mask].copy()
    closed["pnl_ticks"] = closed.apply(pnl_row, axis=1)
    rows = []
    for floor, g in closed.groupby("floor_pct"):
        pnl = float(g.pnl_ticks.sum())
        n = len(g)
        wins = int((g.outcome.isin(["win", "complete"])).sum())
        rows.append(
            {
                "label": label,
                "floor_pct": int(floor),
                "closed": n,
                "wins": wins,
                "win_rate": wins / n if n else 0,
                "total_pnl_ticks": pnl,
                "avg_pnl_ticks": pnl / n if n else 0,
            }
        )
    tot = float(closed.pnl_ticks.sum()) if len(closed) else 0.0
    rows.append(
        {
            "label": label,
            "floor_pct": "ALL",
            "closed": len(closed),
            "wins": int((closed.outcome.isin(["win", "complete"])).sum()),
            "win_rate": (closed.outcome.isin(["win", "complete"])).mean() if len(closed) else 0,
            "total_pnl_ticks": tot,
            "avg_pnl_ticks": tot / len(closed) if len(closed) else 0,
        }
    )
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(out_csv, index=False)


def run_export(trades: Path, out_dir: Path) -> None:
    subprocess.run(
        [
            sys.executable,
            str(HERE / "export_backtest_report.py"),
            "--trades",
            str(trades),
            "--out",
            str(out_dir),
        ],
        check=False,
    )


def run_charts(trades: Path, out_dir: Path, floor: int = 0) -> None:
    cmd = [
        sys.executable,
        str(HERE / "plot_backtest_stitched_charts.py"),
        "--trades",
        str(trades),
        "--out",
        str(out_dir),
    ]
    if floor > 0:
        cmd.extend(["--floor", str(floor)])
    subprocess.run(cmd, check=False)


def ensure_scale_out(floors: str, rerun: bool, break_floor_pct: int) -> Path:
    trades = STRATEGY / "scale_out_4" / "trades.csv"
    if trades.exists() and not rerun:
        if len(pd.read_csv(trades)) >= MIN_SCALE_LEGS:
            return trades
    print("Running full scale-out backtest (4 lots, T1–T4)…", flush=True)
    subprocess.run(
        [
            sys.executable,
            str(HERE / "backtest_revisit_stitched.py"),
            "--floors",
            floors,
            "--strategy",
            "scale_out",
            "--break-floor-pct",
            str(break_floor_pct),
            "--out",
            str(STRATEGY / "scale_out_4"),
        ],
        check=True,
    )
    return STRATEGY / "scale_out_4" / "trades.csv"


def build_master(sections: list[tuple[str, str]]) -> None:
    lines = [
        "<html><head><meta charset='utf-8'><title>Flowterfect — all results</title>",
        "<style>body{font-family:system-ui;max-width:52rem;margin:2rem auto;line-height:1.5}"
        "h2{margin-top:2rem}ul{line-height:1.8}</style></head><body>",
        "<h1>Flowterfect — MCI CL stitched results</h1>",
        "<p>Tick PnL summaries, reports, and weekly charts for each variant.</p>",
    ]
    for title, body_html in sections:
        lines.append(f"<h2>{title}</h2>")
        lines.append(body_html)
    lines.append("</body></html>")
    MASTER.write_text("\n".join(lines), encoding="utf-8")
    print(f"\nMaster index: file://{MASTER}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--floors", default="5,10,15")
    ap.add_argument("--skip-charts", action="store_true")
    ap.add_argument("--skip-reports", action="store_true")
    ap.add_argument("--skip-scale-out", action="store_true")
    ap.add_argument("--rerun-scale-out", action="store_true")
    ap.add_argument("--rerun-compare", action="store_true")
    ap.add_argument("--chart-floor", type=int, default=0, help="0=all floors; 15=only 15%% floor charts")
    ap.add_argument(
        "--break-floor-pct",
        type=int,
        default=5,
        help="volume outside zone to confirm break (independent of --floors)",
    )
    args = ap.parse_args()
    break_floor_pct = int(args.break_floor_pct)

    sections: list[tuple[str, str]] = []

    # --- compare tiers (cached) ---
    compare_tiers = TIER_STUDY / "compare_tiers.csv"
    if compare_tiers.exists():
        sections.append(
            (
                "Target tier study (T1–T4, full size, 2 marks)",
                f'<p><a href="target_tier_study/compare_tiers.csv">compare_tiers.csv</a></p>'
                f'<ul>'
                + "".join(
                    f'<li><a href="target_tier_study/tier_{t}/trades.csv">tier {t} trades</a> · '
                    f'<a href="target_tier_study/tier_{t}/charts/index.html">charts</a> · '
                    f'<a href="target_tier_study/tier_{t}/report/">report</a></li>'
                    for t in (1, 2, 3, 4)
                )
                + "</ul>",
            )
        )

    datasets: list[tuple[str, Path, Path, Path]] = [
        ("algo1_stitched", STITCHED / "trades.csv", STITCHED / "charts", STITCHED / "report"),
    ]
    for t in (1, 2, 3, 4):
        p = TIER_STUDY / f"tier_{t}" / "trades.csv"
        if p.exists() and len(pd.read_csv(p)) >= MIN_TIER_LEGS:
            datasets.append(
                (f"tier_{t}", p, TIER_STUDY / f"tier_{t}" / "charts", TIER_STUDY / f"tier_{t}" / "report")
            )

    if not args.skip_scale_out:
        so = ensure_scale_out(args.floors, args.rerun_scale_out, break_floor_pct)
        if so.exists():
            datasets.append(
                ("scale_out_4", so, STRATEGY / "scale_out_4" / "charts", STRATEGY / "scale_out_4" / "report")
            )

    compare_cmd = [
        sys.executable,
        str(HERE / "run_strategy_compare.py"),
        "--floors",
        args.floors,
        "--break-floor-pct",
        str(break_floor_pct),
        "--tier-study-dir",
        str(TIER_STUDY),
    ]
    if args.rerun_compare:
        compare_cmd.append("--rerun")
    subprocess.run(compare_cmd, check=False)

    if (STRATEGY / "compare_strategies.csv").exists():
        sections.append(
            (
                "Strategy compare (tick PnL)",
                f'<p><a href="strategy_compare/compare_strategies.csv">compare_strategies.csv</a></p>',
            )
        )

    summaries_dir = MCI / "pnl_summaries"
    summaries_dir.mkdir(parents=True, exist_ok=True)
    all_pnl = []
    for label, trades, charts_dir, report_dir in datasets:
        if not trades.exists():
            print(f"skip missing {trades}")
            continue
        print(f"\n=== {label} ===", flush=True)
        summary_path = summaries_dir / f"{label}_pnl_by_floor.csv"
        write_tick_summary(trades, summary_path, label)
        all_pnl.append(pd.read_csv(summary_path))
        if not args.skip_reports:
            run_export(trades, report_dir)
        if not args.skip_charts:
            run_charts(trades, charts_dir, floor=args.chart_floor)

    if all_pnl:
        combo = pd.concat(all_pnl, ignore_index=True)
        combo.to_csv(summaries_dir / "all_strategies_pnl_by_floor.csv", index=False)
        sections.insert(
            0,
            (
                "Tick PnL by floor (all variants)",
                f'<p><a href="pnl_summaries/all_strategies_pnl_by_floor.csv">all_strategies_pnl_by_floor.csv</a></p>',
            ),
        )

    sections.append(
        (
            "Algo 1 stitched (baseline)",
            '<ul>'
            '<li><a href="backtest_revisit_stitched/trades.csv">trades.csv</a></li>'
            '<li><a href="backtest_revisit_stitched/charts/index.html">weekly charts</a></li>'
            '<li><a href="backtest_revisit_stitched/report/">report</a></li>'
            "</ul>",
        )
    )

    build_master(sections)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
