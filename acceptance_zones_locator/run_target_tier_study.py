#!/usr/bin/env python3
"""Compare stitched backtest PnL for target tiers 1–4 (same stops, farther targets)."""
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

from backtest_revisit import MCI_OUT, TradeResult, leg_pnl_ticks, summarize  # noqa: E402
from backtest_revisit_stitched import run_stitched  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402

DEFAULT_OUT = MCI_OUT / "target_tier_study"


def summarize_tier_file(tier: int, path: Path, df: pd.DataFrame) -> pd.DataFrame:
    closed = df[df.outcome.isin(["win", "loss"])].copy()
    closed["pnl_ticks"] = closed.apply(
        lambda r: leg_pnl_ticks(r.side, r.entry_px, r.exit_px, r.outcome), axis=1
    )
    rows = [TradeResult(**{k: v for k, v in r.items() if k in TradeResult.__dataclass_fields__}) for r in df.to_dict("records")]
    summary = summarize(rows)
    summary.to_csv(path.parent / "summary_by_floor.csv", index=False)

    total_pnl = float(closed["pnl_ticks"].sum())
    n_closed = len(closed)
    wins = int((closed.outcome == "win").sum())
    row = {
        "target_tier": tier,
        "legs": len(df),
        "closed": n_closed,
        "wins": wins,
        "win_rate": wins / n_closed if n_closed else 0.0,
        "total_pnl_ticks": total_pnl,
        "avg_pnl_ticks_per_leg": total_pnl / n_closed if n_closed else 0.0,
        "open": int((df.outcome == "open").sum()),
        "trades_csv": str(path),
    }
    print(
        f"  tier {tier}: closed={n_closed} WR={row['win_rate']:.1%} "
        f"total_pnl_ticks={total_pnl:,.0f} open={row['open']}",
        flush=True,
    )
    return pd.DataFrame([row])


def run_tier(
    tier: int,
    sessions_root: Path,
    floors: list[int],
    sessions: list[Path],
    out_root: Path,
    *,
    skip_existing: bool = False,
    min_legs: int = 0,
    break_floor_pct: int = 5,
) -> pd.DataFrame:
    out_dir = out_root / f"tier_{tier}"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "trades.csv"
    if skip_existing and path.exists():
        df = pd.read_csv(path)
        if min_legs <= 0 or len(df) >= min_legs:
            print(f"\n=== Target tier {tier} (skip, using {path}) ===", flush=True)
            return summarize_tier_file(tier, path, df)

    print(f"\n=== Target tier {tier} ===", flush=True)
    rows = run_stitched(
        sessions_root, floors, sessions, target_tier=tier, break_floor_pct=break_floor_pct
    )
    if not rows:
        print(f"  tier {tier}: no trades")
        return pd.DataFrame(
            [
                {
                    "target_tier": tier,
                    "legs": 0,
                    "closed": 0,
                    "wins": 0,
                    "win_rate": 0.0,
                    "total_pnl_ticks": 0.0,
                    "avg_pnl_ticks_per_leg": 0.0,
                    "open": 0,
                    "trades_csv": str(path),
                }
            ]
        )
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(rows[0]).keys()))
        w.writeheader()
        for r in rows:
            w.writerow(asdict(r))

    df = pd.DataFrame(asdict(r) for r in rows)
    return summarize_tier_file(tier, path, df)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--floors", default="5,10,15")
    ap.add_argument("--tiers", default="1,2,3,4", help="comma-separated target tiers")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--break-floor-pct", type=int, default=5)
    ap.add_argument(
        "--skip-existing",
        action="store_true",
        help="reuse tier_N/trades.csv if present (for resume)",
    )
    ap.add_argument(
        "--min-legs",
        type=int,
        default=1000,
        help="with --skip-existing, only skip if trades.csv has at least this many rows (0=any file)",
    )
    args = ap.parse_args()

    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    tiers = [int(x) for x in args.tiers.split(",") if x.strip()]
    sessions = list_session_dirs(args.sessions_root)
    if args.limit:
        sessions = sessions[: args.limit]

    break_floor_pct = int(args.break_floor_pct)
    args.out.mkdir(parents=True, exist_ok=True)
    frames = [
        run_tier(
            t,
            args.sessions_root,
            floors,
            sessions,
            args.out,
            skip_existing=args.skip_existing,
            min_legs=args.min_legs,
            break_floor_pct=break_floor_pct,
        )
        for t in tiers
    ]
    compare = pd.concat(frames, ignore_index=True).sort_values("target_tier")
    compare.to_csv(args.out / "compare_tiers.csv", index=False)

    best = compare.loc[compare["total_pnl_ticks"].idxmax()]
    print("\n--- Compare (by total tick PnL, all floors) ---")
    print(compare.to_string(index=False))
    print(f"\nBest tier by total_pnl_ticks: {int(best.target_tier)} ({best.total_pnl_ticks:,.0f} ticks)")
    print(f"Wrote {args.out / 'compare_tiers.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
