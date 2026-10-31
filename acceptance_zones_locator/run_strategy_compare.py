#!/usr/bin/env python3
"""Compare stitched strategies: Algo1 (T1×2 marks), full size T1–T4, scale-out 4 lots."""
from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import asdict
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

from backtest_revisit import MCI_OUT, TradeResult, leg_pnl_ticks  # noqa: E402
from backtest_revisit_stitched import run_stitched  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402

OUT = MCI_OUT / "strategy_compare"


def pnl_for_row(r: pd.Series) -> float:
    strat = str(r.get("strategy", ""))
    if strat.startswith("scale_out") and pd.notna(r.get("pnl_ticks")):
        return float(r.pnl_ticks)
    return leg_pnl_ticks(r.side, r.entry_px, r.exit_px, r.outcome)


def load_or_run_tier(
    tier: int,
    sessions_root: Path,
    floors: list[int],
    sessions: list[Path],
    out_root: Path,
    rerun: bool,
    break_floor_pct: int = 5,
) -> pd.DataFrame:
    path = out_root / f"tier_{tier}" / "trades.csv"
    if path.exists() and not rerun:
        return pd.read_csv(path)
    out_dir = path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = run_stitched(
        sessions_root, floors, sessions, target_tier=tier, strategy="single", break_floor_pct=break_floor_pct
    )
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(rows[0]).keys()))
        w.writeheader()
        for r in rows:
            w.writerow(asdict(r))
    return pd.read_csv(path)


def load_or_run_scale_out(
    sessions_root: Path,
    floors: list[int],
    sessions: list[Path],
    out_root: Path,
    rerun: bool,
    min_legs: int = 400,
    break_floor_pct: int = 5,
) -> pd.DataFrame:
    path = out_root / "scale_out_4" / "trades.csv"
    if path.exists() and not rerun:
        df = pd.read_csv(path)
        if min_legs <= 0 or len(df) >= min_legs:
            return df
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = run_stitched(
        sessions_root, floors, sessions, strategy="scale_out", break_floor_pct=break_floor_pct
    )
    if not rows:
        return pd.DataFrame()
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(rows[0]).keys()))
        w.writeheader()
        for r in rows:
            w.writerow(asdict(r))
    return pd.read_csv(path)


def summarize_strategy(name: str, df: pd.DataFrame, max_lots_note: str) -> dict:
    df = df.copy()
    closed = df[df.outcome.isin(["win", "loss", "complete", "stopped"])].copy()
    open_n = int((df.outcome == "open").sum())
    if closed.empty:
        return {
            "strategy": name,
            "trades": len(df),
            "closed": 0,
            "open": open_n,
            "total_pnl_ticks": 0.0,
            "avg_pnl_per_closed": 0.0,
            "pnl_per_max_lots": 0.0,
            "max_lots_note": max_lots_note,
        }
    closed["pnl"] = closed.apply(pnl_for_row, axis=1)
    open_pnl = 0.0
    op = df[df.outcome == "open"]
    if len(op):
        open_pnl = float(op.apply(pnl_for_row, axis=1).sum())
    total = float(closed["pnl"].sum()) + open_pnl
    return {
        "strategy": name,
        "trades": len(df),
        "closed": len(closed),
        "open": open_n,
        "total_pnl_ticks": total,
        "avg_pnl_per_closed": total / len(closed),
        "pnl_per_max_lots": total,  # filled per max_lots_note separately
        "max_lots_note": max_lots_note,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--floors", default="5,10,15")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--rerun", action="store_true", help="ignore cached trades.csv")
    ap.add_argument(
        "--min-scale-legs",
        type=int,
        default=400,
        help="re-run scale-out if trades.csv has fewer rows than this",
    )
    ap.add_argument("--tier-study-dir", type=Path, default=MCI_OUT / "target_tier_study")
    ap.add_argument("--break-floor-pct", type=int, default=5)
    args = ap.parse_args()

    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    sessions = list_session_dirs(args.sessions_root)
    if args.limit:
        sessions = sessions[: args.limit]

    break_floor_pct = int(args.break_floor_pct)
    args.out.mkdir(parents=True, exist_ok=True)
    tier_root = args.tier_study_dir if args.tier_study_dir.exists() else args.out

    rows_out = []
    for tier in (1, 2, 3, 4):
        df = load_or_run_tier(
            tier, args.sessions_root, floors, sessions, tier_root, args.rerun, break_floor_pct
        )
        s = summarize_strategy(
            f"tier{tier}_full_2marks",
            df,
            "2 lots max (mark_1 + mark_2, 1 each)",
        )
        s["pnl_per_max_lots"] = s["total_pnl_ticks"] / 2.0
        rows_out.append(s)

    df_so = load_or_run_scale_out(
        args.sessions_root,
        floors,
        sessions,
        args.out,
        args.rerun,
        min_legs=args.min_scale_legs,
        break_floor_pct=break_floor_pct,
    )
    if len(df_so) < args.min_scale_legs:
        print(
            f"\nWARNING: scale_out only has {len(df_so)} rows — need full backtest "
            f"(see acceptance_zones_locator/run_publish_everything.sh)\n",
            flush=True,
        )
    s = summarize_strategy(
        "scale_out_4lots_T1-T4",
        df_so,
        "4 lots at mark_1; 1 off at each target",
    )
    s["pnl_per_max_lots"] = s["total_pnl_ticks"] / 4.0
    rows_out.append(s)

    compare = pd.DataFrame(rows_out)
    compare["rank_total_pnl"] = compare["total_pnl_ticks"].rank(ascending=False, method="min").astype(int)
    compare = compare.sort_values("total_pnl_ticks", ascending=False)
    compare.to_csv(args.out / "compare_strategies.csv", index=False)

    best = compare.iloc[0]
    print("\n--- Strategy compare (tick PnL) ---")
    print(
        compare[
            [
                "strategy",
                "closed",
                "open",
                "total_pnl_ticks",
                "avg_pnl_per_closed",
                "pnl_per_max_lots",
                "max_lots_note",
            ]
        ].to_string(index=False)
    )
    print(f"\nOptimal by total_pnl_ticks: {best.strategy} ({best.total_pnl_ticks:,.0f} ticks)")
    print(f"Wrote {args.out / 'compare_strategies.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
