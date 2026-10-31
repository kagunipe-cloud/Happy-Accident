#!/usr/bin/env python3
"""Run stitched L20 funnel: classify every legs_for_revisit call."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "acceptance_zones_locator"))

from backtest_revisit import MCI_OUT, REVISIT_FUNNEL  # noqa: E402
import backtest_revisit as br  # noqa: E402
import backtest_revisit_stitched as brs  # noqa: E402
from backtest_revisit_stitched import run_stitched_rolling_ladder  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402

FLOORS = [15, 20]
BREAK_PCTS = [5, 10, 15, 20, 30, 40, 50]
LOOKBACK = 20


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--stack-floor-offset",
        type=int,
        default=0,
        help="entry n%% → stack max(5, n-offset); use 5 for 15/10 and 20/15 split",
    )
    ap.add_argument("-o", "--out", type=Path, default=None)
    args = ap.parse_args()

    brs.STACK_FLOOR_OFFSET = int(args.stack_floor_offset)
    br.REVISIT_FUNNEL = Counter()
    sessions = list_session_dirs(MCI_OUT / "sessions")
    run_stitched_rolling_ladder(
        MCI_OUT / "sessions",
        FLOORS,
        BREAK_PCTS,
        [LOOKBACK],
        sessions=sessions,
    )
    funnel = dict(br.REVISIT_FUNNEL)
    total = sum(funnel.values())
    out = {
        "lookback": LOOKBACK,
        "floors": FLOORS,
        "break_pcts": BREAK_PCTS,
        "stack_floor_offset": brs.STACK_FLOOR_OFFSET,
        "sessions": len(sessions),
        "revisit_attempts": total,
        "counts": funnel,
        "rates": {k: round(v / total, 4) for k, v in funnel.items()} if total else {},
    }
    path = args.out or (Path(__file__).resolve().parent / "revisit_funnel.json")
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    br.REVISIT_FUNNEL = None
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
