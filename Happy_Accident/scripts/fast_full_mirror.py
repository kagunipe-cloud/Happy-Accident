#!/usr/bin/env python3
"""Re-sim inv from archived base parquet — NOT valid unless entry_i still matches a rebuilt tape.

Indices in `out/.../edges.parquet` are tied to the zone_book run that produced them. Rebuilding
the chain today (formation engine, roll-adjust, session gaps) usually shifts print content at
the same index; ~92% of rows then fail geometry or PnL mirror even when through_hvn_inv is correct.

Use mirror_check / verify_inv_parity on inv+base books from the same replay, or a full
run_through_hvn.py --revisit through_hvn_inv book vs a base book from that commit.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
LOC = ROOT / "acceptance_zones_locator"
sys.path.insert(0, str(LOC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backtest_revisit import MCI_OUT, realized_pnl_ticks, simulate_leg_through_at_revisit  # noqa: E402
from paper_excursion_report import roll_adjusted_prices  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402


def tick_px(px: float) -> int:
    return int(round(float(px) * 100))


def inv_side(side: str) -> str:
    return "buy" if side == "sell" else "sell"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--base",
        type=Path,
        default=ROOT / "out/mci_clv0/through_hvn/brt_L20/edges.parquet",
    )
    ap.add_argument("--lookback", type=int, default=20)
    ap.add_argument("--max-legs", type=int, default=0, help="0 = all closed legs")
    ap.add_argument("--out", type=Path, default=ROOT / "Happy_Accident/results/full_book_mirror.json")
    ap.add_argument("--show", type=int, default=5)
    args = ap.parse_args()

    df = pd.read_parquet(args.base)
    if "lookback" in df.columns and args.lookback:
        df = df[df["lookback"] == args.lookback]
    closed = df[df["outcome"].isin(["win", "loss"])].copy()
    if args.max_legs:
        closed = closed.head(args.max_legs)

    sessions = list_session_dirs(MCI_OUT / "sessions")
    print(f"build roll-adjusted chain sessions={len(sessions)} closed_legs={len(closed)}", flush=True)
    t_chain = time.time()
    p = roll_adjusted_prices(sessions)
    print(f"  chain prints={len(p)} sec={time.time()-t_chain:.1f}", flush=True)
    n = len(p)

    t0 = time.time()
    bad = 0
    skip = 0
    ok = 0
    mismatches: list[dict] = []

    for i, row in enumerate(closed.itertuples(index=False)):
        rev = int(row.entry_i)
        if rev < 0 or rev >= n:
            skip += 1
            continue
        side_i = inv_side(str(row.side))
        stop_i = tick_px(row.target_px)
        tgt_i = tick_px(row.stop_px)
        outcome, exit_px, _, _ = simulate_leg_through_at_revisit(
            p, side=side_i, rev=rev, stop_tick=stop_i, target_tick=tgt_i
        )
        if outcome in ("skip", "no_fill"):
            skip += 1
            if len(mismatches) < args.show:
                mismatches.append(
                    {
                        "why": "inv_skip",
                        "entry_session": getattr(row, "entry_session", ""),
                        "entry_i": rev,
                        "side_base": row.side,
                    }
                )
            continue
        entry_px = int(p[rev]) / 100.0
        pnl_i = realized_pnl_ticks("single", side_i, entry_px, exit_px, outcome)
        sum_ticks = float(row.pnl_ticks) + float(pnl_i)
        if sum_ticks == 0.0:
            ok += 1
        else:
            bad += 1
            if len(mismatches) < args.show:
                mismatches.append(
                    {
                        "entry_session": getattr(row, "entry_session", ""),
                        "entry_i": rev,
                        "side_base": row.side,
                        "pnl_base": float(row.pnl_ticks),
                        "pnl_inv": float(pnl_i),
                        "sum_ticks": sum_ticks,
                        "outcome_base": row.outcome,
                        "outcome_inv": outcome,
                    }
                )
        if (i + 1) % 20000 == 0:
            print(f"  legs {i+1}/{len(closed)} ok={ok} bad={bad} skip={skip} sec={time.time()-t0:.1f}", flush=True)

    placed = ok + bad
    report = {
        "base_parquet": str(args.base),
        "closed_legs": int(len(closed)),
        "chain_prints": n,
        "inv_placed": placed,
        "inv_skip": skip,
        "pnl_mirror_ok": ok,
        "pnl_mirror_bad": bad,
        "pct_pnl_mirror": round(100 * ok / max(placed, 1), 4),
        "seconds": round(time.time() - t0, 1),
        "sample_mismatches": mismatches,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0 if bad == 0 and placed > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())