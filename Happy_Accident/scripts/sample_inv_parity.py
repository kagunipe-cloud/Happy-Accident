#!/usr/bin/env python3
"""Random session sample: run through_hvn_inv on a short prefix, compare to known full through_hvn book."""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
HA = HERE.parent
ROOT = HA.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "acceptance_zones_locator"))

from inv_parity_lib import index_by_session_name, parity_report  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402
from backtest_revisit import MCI_OUT  # noqa: E402

DEFAULT_BASE = ROOT / "out/mci_clv0/through_hvn/brt_L20/edges.parquet"
RUNNER = ROOT / "acceptance_zones_locator/run_through_hvn.py"
PY = ROOT / ".venv/bin/python3"


def pick_entry_sessions(
    base: pd.DataFrame,
    idx_by_name: dict[str, int],
    *,
    n: int,
    seed: int,
    min_legs: int,
    index_lo: int,
    index_hi: int,
) -> tuple[list[str], int]:
    counts = base.groupby("entry_session").size()
    eligible: list[str] = []
    for name, c in counts.items():
        idx = idx_by_name.get(str(name))
        if idx is None:
            continue
        if index_lo <= idx <= index_hi and c >= min_legs:
            eligible.append(str(name))
    if not eligible:
        raise SystemExit(f"no eligible sessions (index {index_lo}..{index_hi}, min_legs={min_legs})")
    rng = random.Random(seed)
    picked = sorted(rng.sample(eligible, min(n, len(eligible))))
    run_end = max(idx_by_name[s] for s in picked) + 1
    return picked, run_end


def run_inv_prefix(out: Path, max_sessions: int, roll_adjust: bool) -> None:
    out.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(PY),
        "-u",
        str(RUNNER),
        "--revisit",
        "through_hvn_inv",
        "--neighbors",
        "price",
        "--max-sessions",
        str(max_sessions),
        "--out",
        str(out),
    ]
    if roll_adjust:
        cmd.append("--roll-adjust")
    print(" ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", type=Path, default=DEFAULT_BASE)
    ap.add_argument("--out", type=Path, default=HA / "results/parity_sample")
    ap.add_argument("--pick", type=int, default=8, help="random entry_session names to spot-check")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--min-legs", type=int, default=15)
    ap.add_argument("--index-lo", type=int, default=5)
    ap.add_argument("--index-hi", type=int, default=40)
    ap.add_argument("--max-prefix", type=int, default=18, help="cap prefix length for inv engine run")
    ap.add_argument("--show", type=int, default=10)
    ap.add_argument("--tol-ticks", type=float, default=0.01)
    ap.add_argument("--roll-adjust", action="store_true", default=True)
    ap.add_argument("--no-roll-adjust", action="store_false", dest="roll_adjust")
    ap.add_argument("--run", action="store_true", help="run through_hvn_inv engine (else use existing parquet)")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    dirs = list_session_dirs(MCI_OUT / "sessions")
    idx_by_name = index_by_session_name(dirs)

    base = pd.read_parquet(args.base)
    base = base[base.outcome.isin(["win", "loss"])].copy()
    if "roll_adjust" in base.columns and args.roll_adjust:
        base = base[base["roll_adjust"] == True]  # noqa: E712

    cap_hi = min(args.index_hi, args.max_prefix - 1)
    if cap_hi < args.index_lo:
        raise SystemExit(f"max-prefix {args.max_prefix} too small for index_lo {args.index_lo}")
    picked, run_end = pick_entry_sessions(
        base,
        idx_by_name,
        n=args.pick,
        seed=args.seed,
        min_legs=args.min_legs,
        index_lo=args.index_lo,
        index_hi=cap_hi,
    )
    run_end = min(run_end, args.max_prefix)
    manifest = {
        "picked_entry_sessions": picked,
        "max_sessions_prefix": run_end,
        "seed": args.seed,
        "roll_adjust": args.roll_adjust,
        "base": str(args.base),
    }

    inv_path = args.out / "edges.parquet"
    if args.run:
        t0 = time.time()
        run_inv_prefix(args.out, run_end, args.roll_adjust)
        manifest["inv_run_seconds"] = round(time.time() - t0, 1)
    elif not inv_path.exists():
        raise SystemExit(f"missing {inv_path}; pass --run or place parquet there")

    inv = pd.read_parquet(inv_path)
    if inv.empty:
        manifest["parity"] = {
            "matched": 0,
            "note": "inv engine produced zero legs; check roll_adjust / session prefix",
        }
        (args.out / "sample_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(json.dumps(manifest, indent=2))
        return 1

    report = parity_report(
        base,
        inv,
        entry_sessions=picked,
        tol_ticks=args.tol_ticks,
        show=args.show,
        seed=args.seed,
    )
    manifest["parity"] = report
    manifest["picked_leg_counts"] = {
        s: int(base[base.entry_session == s].shape[0]) for s in picked
    }

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "sample_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))

    ok = report.get("matched", 0) > 0 and report.get("pct_pnl_mirror", 0) >= 99.0 and report.get("pct_opposite_side", 0) >= 99.0
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())