#!/usr/bin/env python3
"""Backtest scale-out variants: fixed stop, BE after T1, ratchet stops."""
from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import asdict
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import MCI_OUT, TradeResult, leg_pnl_ticks  # noqa: E402
from backtest_revisit_stitched import SCALE_OUT_ALGOS, run_stitched_multi  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402

OUT = MCI_OUT / "scale_out_variants"

VARIANTS = [
    ("scale_out", "scale_out_4", "4 lots, fixed original stop"),
    ("scale_out_be", "scale_out_be_t1", "4 lots, BE after T1"),
    ("scale_out_ratchet", "scale_out_ratchet", "4 lots, ratchet stop to prior target"),
]


def run_variant(
    cli_strategy: str,
    label: str,
    sessions_root: Path,
    floors: list[int],
    sessions: list[Path],
    out_root: Path,
    skip_existing: bool,
    min_legs: int,
    break_floor_pct: int,
    preloaded: dict[str, pd.DataFrame] | None,
) -> dict:
    sub = out_root / label
    trades = sub / "trades.csv"
    sub.mkdir(parents=True, exist_ok=True)
    if preloaded is not None and label in preloaded:
        df = preloaded[label]
    elif trades.exists() and trades.stat().st_size > 0:
        df = pd.read_csv(trades)
        if skip_existing and (min_legs <= 0 or len(df) >= min_legs):
            print(f"skip {label} ({len(df)} legs)", flush=True)
    else:
        df = pd.DataFrame()

    closed = df[df.outcome.isin(["complete", "stopped"])].copy()
    closed["pnl"] = closed.apply(
        lambda r: float(r.pnl_ticks)
        if pd.notna(r.get("pnl_ticks"))
        else leg_pnl_ticks(r.side, r.entry_px, r.exit_px, r.outcome),
        axis=1,
    )
    total = float(closed["pnl"].sum())
    n = len(closed)
    complete = int((df.outcome == "complete").sum())
    return {
        "strategy": label,
        "legs": len(df),
        "closed": n,
        "all_four_targets": complete,
        "total_pnl_ticks": total,
        "avg_pnl_per_trade": total / n if n else 0.0,
        "trades_csv": str(trades),
    }


def _compute_all(
    sessions_root, floors, sessions, out_root: Path, break_floor_pct: int
) -> dict[str, pd.DataFrame]:
    print(f"\n=== scale-out algos (one pass) break_floor_pct={break_floor_pct} ===", flush=True)
    all_rows = run_stitched_multi(
        sessions_root,
        floors,
        [break_floor_pct],
        sessions,
        strategies=list(SCALE_OUT_ALGOS),
    )
    out: dict[str, pd.DataFrame] = {}
    for cli, label, _ in VARIANTS:
        rows = all_rows[(cli, break_floor_pct)]
        trades_path = out_root / label / "trades.csv"
        trades_path.parent.mkdir(parents=True, exist_ok=True)
        if rows:
            with open(trades_path, "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(asdict(rows[0]).keys()))
                w.writeheader()
                for r in rows:
                    w.writerow(asdict(r))
        else:
            trades_path.write_text("")
        out[label] = pd.read_csv(trades_path) if trades_path.stat().st_size else pd.DataFrame()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--floors", default="5,10,15")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--skip-existing", action="store_true")
    ap.add_argument("--min-legs", type=int, default=400)
    ap.add_argument("--break-floor-pct", type=int, default=5)
    args = ap.parse_args()

    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    break_floor_pct = int(args.break_floor_pct)
    sessions = list_session_dirs(args.sessions_root)
    if args.limit:
        sessions = sessions[: args.limit]

    args.out.mkdir(parents=True, exist_ok=True)
    need_run = True
    if args.skip_existing:
        need_run = False
        for _, label, _ in VARIANTS:
            trades = args.out / label / "trades.csv"
            if not trades.exists() or len(pd.read_csv(trades)) < args.min_legs:
                need_run = True
                break
    preloaded = (
        _compute_all(args.sessions_root, floors, sessions, args.out, break_floor_pct) if need_run else None
    )
    rows = [
        run_variant(
            cli,
            label,
            args.sessions_root,
            floors,
            sessions,
            args.out,
            args.skip_existing,
            args.min_legs,
            break_floor_pct,
            preloaded,
        )
        for cli, label, _ in VARIANTS
    ]

    # tier 3 baseline from tier study if present
    t3 = MCI_OUT / "target_tier_study/tier_3/trades.csv"
    if t3.exists():
        df = pd.read_csv(t3)
        c = df[df.outcome.isin(["win", "loss"])].copy()
        c["pnl"] = c.apply(lambda r: leg_pnl_ticks(r.side, r.entry_px, r.exit_px, r.outcome), axis=1)
        rows.append(
            {
                "strategy": "tier3_full_2marks_ref",
                "legs": len(df),
                "closed": len(c),
                "all_four_targets": 0,
                "total_pnl_ticks": float(c.pnl.sum()),
                "avg_pnl_per_trade": float(c.pnl.sum()) / len(c) if len(c) else 0,
                "trades_csv": str(t3),
            }
        )

    compare = pd.DataFrame(rows).sort_values("total_pnl_ticks", ascending=False)
    compare.to_csv(args.out / "compare_scale_out_variants.csv", index=False)
    print("\n--- Scale-out variants ---")
    print(compare.to_string(index=False))
    print(f"\nWrote {args.out / 'compare_scale_out_variants.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
