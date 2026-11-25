#!/usr/bin/env python3
"""Same prefix replay: through_hvn vs through_hvn_inv, exact tick mirror on matched keys."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
HA = HERE.parent
ROOT = HA.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "acceptance_zones_locator"))

from inv_parity_lib import parity_report  # noqa: E402

RUNNER = ROOT / "acceptance_zones_locator/run_through_hvn.py"
PY = ROOT / ".venv/bin/python3"


def run_book(revisit: str, max_sessions: int, out: Path, formation_engine: str = "append") -> float:
    out.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(PY),
        "-u",
        str(RUNNER),
        "--revisit",
        revisit,
        "--neighbors",
        "price",
        "--max-sessions",
        str(max_sessions),
        "--out",
        str(out),
        "--roll-adjust",
        "--formation-engine",
        formation_engine,
    ]
    t0 = time.time()
    subprocess.run(cmd, check=True, cwd=ROOT)
    return round(time.time() - t0, 1)


def test_mirrored_edges_pass_when_base_passes() -> None:
    """Inv mirrored ticks bracket entry whenever base edges would on the same zones."""
    from backtest_revisit import simulate_leg_through_at_revisit
    from zone_book import ZoneBook

    cases = [
        (6792, True, 6785, 6790, 6800, 6810),  # base long
        (6792, False, 6800, 6810, 6785, 6790),  # base short
    ]
    for entry, base_long, slo, shi, tlo, thi in cases:
        bs, bt = ZoneBook._through_hvn_edge_ticks(base_long, slo, shi, tlo, thi)
        side_b = "buy" if base_long else "sell"
        ob, _, _, _ = simulate_leg_through_at_revisit(
            np.array([entry, entry + 1, entry], dtype=np.int32),
            side=side_b,
            rev=0,
            stop_tick=bs,
            target_tick=bt,
        )
        if ob == "skip":
            continue
        is_, it_ = bt, bs
        side_i = "sell" if base_long else "buy"
        oi, _, _, _ = simulate_leg_through_at_revisit(
            np.array([entry, entry - 1, entry + 1], dtype=np.int32),
            side=side_i,
            rev=0,
            stop_tick=is_,
            target_tick=it_,
        )
        if oi == "skip":
            raise AssertionError(f"inv skip while base placed: entry={entry} base_long={base_long}")


def test_through_fill_same_entry_bar() -> None:
    """Through fill: opposite sides share revisit index and entry print."""
    from backtest_revisit import simulate_leg_through_at_revisit

    p = np.array(
        [6790, 6790, 6790, 6789, 6788, 6785, 6788, 6792, 6805, 6810, 6800, 6795],
        dtype=np.int32,
    )
    rev = 5
    entry = int(p[rev])
    stop_b, tgt_b = entry - 5, entry + 10
    stop_s, tgt_s = entry + 5, entry - 10
    _, _, ib, _ = simulate_leg_through_at_revisit(p, side="buy", rev=rev, stop_tick=stop_b, target_tick=tgt_b)
    _, _, is_, _ = simulate_leg_through_at_revisit(p, side="sell", rev=rev, stop_tick=stop_s, target_tick=tgt_s)
    if ib != rev or is_ != rev:
        raise AssertionError(f"entry_i must be revisit: buy={ib} sell={is_} rev={rev}")
    if int(p[ib]) != entry:
        raise AssertionError("entry price must be tape at revisit")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-sessions", type=int, default=30)
    ap.add_argument("--out", type=Path, default=HA / "results/mirror_check")
    ap.add_argument("--show", type=int, default=10)
    ap.add_argument("--unit-only", action="store_true")
    ap.add_argument(
        "--skip-base",
        action="store_true",
        help="Reuse existing through_hvn/edges.parquet; only re-run through_hvn_inv + parity",
    )
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    # Ensure log path exists when shell uses: ... | tee args.out/run.log

    test_through_fill_same_entry_bar()
    test_mirrored_edges_pass_when_base_passes()
    if args.unit_only:
        print(json.dumps({"through_fill_same_entry_bar": "ok", "mirrored_edges": "ok"}))
        return 0

    base_dir = args.out / "through_hvn"
    inv_dir = args.out / "through_hvn_inv"
    report: dict = {"max_sessions": args.max_sessions, "through_fill_same_entry_bar": "ok"}

    if args.skip_base and (base_dir / "edges.parquet").exists():
        report["base_seconds"] = None
        report["base_reused"] = True
    else:
        report["base_seconds"] = run_book("through_hvn", args.max_sessions, base_dir)
        report["base_reused"] = False
    report["inv_seconds"] = run_book("through_hvn_inv", args.max_sessions, inv_dir)

    base = pd.read_parquet(base_dir / "edges.parquet")
    inv = pd.read_parquet(inv_dir / "edges.parquet")
    parity = parity_report(base, inv, tol_ticks=0.0, show=args.show, seed=0)
    report["parity"] = parity

    (args.out / "mirror_report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))

    ok = (
        parity.get("matched", 0) > 0
        and parity.get("mismatch_legs", 1) == 0
        and parity.get("pct_opposite_side") == 100.0
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())