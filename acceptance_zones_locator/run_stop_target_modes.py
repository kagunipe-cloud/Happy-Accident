#!/usr/bin/env python3
"""Run the L20 zone book once per stop/target placement mode; one trades parquet per mode."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import MCI_OUT  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402
from trade_export import trades_frame  # noqa: E402
from zone_book import NEIGHBOR_MODES, REVISIT_MODES, STOP_TARGET_MODES, ZoneBook  # noqa: E402

FLOORS = [5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 90, 100]
BREAK_GRID = [5, 10, 15, 20, 30, 40, 50]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default=",".join(STOP_TARGET_MODES))
    ap.add_argument("--neighbors", choices=NEIGHBOR_MODES, default="price")
    ap.add_argument("--revisit", choices=REVISIT_MODES, default="reclaim")
    ap.add_argument("--roll-adjust", action="store_true", help="shift prices and zones at contract switches")
    ap.add_argument("--lookback", type=int, default=20)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    sub = args.neighbors if args.revisit == "reclaim" else f"{args.revisit}_{args.neighbors}"
    args.out = args.out or (MCI_OUT / "stop_target_modes" / sub)
    sessions = list_session_dirs(MCI_OUT / "sessions")
    args.out.mkdir(parents=True, exist_ok=True)
    stats = {}
    for mode in args.modes.split(","):
        t0 = time.time()
        book = ZoneBook(
            sessions, FLOORS, BREAK_GRID, [args.lookback],
            stop_target=mode, neighbors=args.neighbors, revisit=args.revisit, roll_adjust=args.roll_adjust,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            res = book.run()
        cols = {"lookback": None, "stop_target": mode, "neighbors": args.neighbors, "revisit": args.revisit,
                "roll_adjust": args.roll_adjust}
        if args.roll_adjust:
            (args.out / "roll_events.json").write_text(json.dumps(book.roll_events, indent=2) + "\n")
        df = trades_frame(res, sessions, {k: {**cols, "lookback": k[0]} for k in res})
        df.to_parquet(args.out / f"{mode}.parquet", index=False)
        stats[mode] = {
            "legs": len(df),
            "legs_attempted": book.legs_attempted,
            "legs_placed": book.legs_placed,
            "placed_pct": round(100 * book.legs_placed / max(book.legs_attempted, 1), 1),
            "seconds": round(time.time() - t0, 1),
        }
        print(mode, stats[mode], flush=True)
    (args.out / "run_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
