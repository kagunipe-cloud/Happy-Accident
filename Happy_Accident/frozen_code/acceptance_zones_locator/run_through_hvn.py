#!/usr/bin/env python3
"""Run edges + through_hvn revisit (smoke or full book).

Happy Accident (product): --revisit through_hvn_inv + --formation-engine append
  → export mirror_df; see Happy_Accident/NAMING.md

  .venv/bin/python3 acceptance_zones_locator/run_through_hvn.py --max-sessions 80
  .venv/bin/python3 acceptance_zones_locator/run_through_hvn.py --roll-adjust --out out/mci_clv0/through_hvn/brt_L20
  .venv/bin/python3 acceptance_zones_locator/run_through_hvn.py --from-session 2026-09-01 --through-session 2026-11-18
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "Happy_Accident/scripts"))

from backtest_revisit import MCI_OUT  # noqa: E402
from backtest_revisit_stitched import set_sweep_progress_file  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402
from trade_export import trades_frame  # noqa: E402
from zone_book import REVISIT_MODES, ZoneBook  # noqa: E402

FLOORS = [5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 90, 100]
BREAK_GRID = [5, 10, 15, 20, 30, 40, 50]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lookback", type=int, default=20)
    ap.add_argument("--neighbors", choices=("price", "sorted"), default="price")
    ap.add_argument("--roll-adjust", action="store_true")
    ap.add_argument("--max-sessions", type=int, default=0, help="0 = all sessions")
    ap.add_argument("--from-session", default="", help="first session YYYY-MM-DD (warm-up start)")
    ap.add_argument("--through-session", default="", help="last session YYYY-MM-DD inclusive")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--revisit", choices=REVISIT_MODES, default="through_hvn")
    ap.add_argument(
        "--formation-engine",
        choices=("fast", "append"),
        default="append",
        help="stitched formation (append matches Nov 13 brt_L20 book; fast is experimental)",
    )
    args = ap.parse_args()
    export_revisit = args.revisit
    # Green book = same red engine run, flip rows at export (identical leg set).
    engine_revisit = "through_hvn" if export_revisit == "through_hvn_inv" else export_revisit
    sessions = list_session_dirs(MCI_OUT / "sessions")
    if args.from_session:
        sessions = [s for s in sessions if s.name >= args.from_session]
    if args.through_session:
        sessions = [s for s in sessions if s.name <= args.through_session]
    if args.max_sessions:
        sessions = sessions[: args.max_sessions]
    if not sessions:
        ap.error("no sessions after date filters")
    sub = "through_hvn_inv" if export_revisit == "through_hvn_inv" else "through_hvn"
    args.out = args.out or (MCI_OUT / sub / ("smoke" if args.max_sessions else "brt_L20"))
    args.out.mkdir(parents=True, exist_ok=True)
    # Isolated mci work dir (never share acceptance_zones_locator/_stitch_mci_work across processes).
    import os

    os.environ["STITCH_MCI_WORK"] = str((args.out.resolve() / "_stitch_mci_work"))
    set_sweep_progress_file(args.out / "sweep_progress.json")
    t0 = time.time()
    book = ZoneBook(
        sessions,
        FLOORS,
        BREAK_GRID,
        [args.lookback],
        stop_target="edges",
        neighbors=args.neighbors,
        revisit=engine_revisit,
        roll_adjust=args.roll_adjust,
        stitched_formation_engine=args.formation_engine,
    )
    struct = os.environ.get("STRUCTURAL_CUT", "0")
    print(
        f"{export_revisit} engine={engine_revisit} sessions={len(sessions)} "
        f"neighbors={args.neighbors} roll={args.roll_adjust} formation={args.formation_engine} "
        f"structural_cut={struct}",
        flush=True,
    )
    res = book.run()
    cols = {
        "lookback": args.lookback,
        "stop_target": "edges",
        "neighbors": args.neighbors,
        "revisit": export_revisit,
        "roll_adjust": args.roll_adjust,
    }
    df = trades_frame(res, sessions, {(args.lookback, bp): cols for bp in BREAK_GRID})
    if export_revisit == "through_hvn_inv":
        from mirror_leg import mirror_df  # noqa: E402

        df = mirror_df(df)
    df.to_parquet(args.out / "edges.parquet", index=False)
    stats = {
        "edges": {
            "legs": len(df),
            "legs_attempted": book.legs_attempted,
            "legs_placed": book.legs_placed,
            "placed_pct": round(100 * book.legs_placed / max(book.legs_attempted, 1), 1),
            "seconds": round(time.time() - t0, 1),
            "max_sessions": args.max_sessions or len(sessions),
        }
    }
    (args.out / "run_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(stats, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
