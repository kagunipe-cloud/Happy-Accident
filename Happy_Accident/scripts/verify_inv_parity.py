#!/usr/bin/env python3
"""Check through_hvn_inv PnL matches -through_hvn on legs with the same entry signature."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from inv_parity_lib import parity_report  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", type=Path, required=True, help="through_hvn parquet")
    ap.add_argument("--inv", type=Path, required=True, help="through_hvn_inv parquet")
    ap.add_argument("--tol-ticks", type=float, default=0.01)
    ap.add_argument("--entry-sessions", type=str, default="", help="comma-separated entry_session filter")
    ap.add_argument("--show", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    b = pd.read_parquet(args.base)
    i = pd.read_parquet(args.inv)
    entry_sessions = [s.strip() for s in args.entry_sessions.split(",") if s.strip()] or None
    out = parity_report(
        b,
        i,
        entry_sessions=entry_sessions,
        tol_ticks=args.tol_ticks,
        show=args.show,
        seed=args.seed,
    )
    print(json.dumps(out, indent=2))
    if not out.get("matched"):
        return 0
    ok = out.get("pct_pnl_mirror", 0) >= 99.0 and out.get("pct_opposite_side", 0) >= 99.0
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())