#!/usr/bin/env python3
"""Pick random consecutive session stretches; run through_hvn + inv; exact tick parity vs base book."""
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

from inv_parity_lib import parity_report, session_name_by_index  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402
from backtest_revisit import MCI_OUT  # noqa: E402

DEFAULT_BASE = ROOT / "out/mci_clv0/through_hvn/brt_L20/edges.parquet"
RUNNER = ROOT / "acceptance_zones_locator/run_through_hvn.py"
PY = ROOT / ".venv/bin/python3"


def ordered_session_names(dirs: list[Path]) -> list[str]:
    return [session_name_by_index(dirs)[i] for i in range(len(dirs))]


def pick_stretches(
    names: list[str],
    base: pd.DataFrame,
    *,
    n: int,
    stretch_len: int,
    min_legs: int,
    min_start: int,
    max_prefix: int,
    seed: int,
) -> list[dict]:
    rng = random.Random(seed)
    eligible: list[dict] = []
    for start in range(min_start, len(names) - stretch_len + 1):
        if start + stretch_len > max_prefix:
            continue
        window = names[start : start + stretch_len]
        n_legs = int(base[base["entry_session"].isin(window)].shape[0])
        if n_legs < min_legs:
            continue
        eligible.append(
            {
                "start_index": start,
                "length": stretch_len,
                "entry_sessions": window,
                "max_sessions_prefix": start + stretch_len,
                "base_closed_legs": n_legs,
                "first_session": window[0],
                "last_session": window[-1],
            }
        )
    if len(eligible) < n:
        raise SystemExit(
            f"only {len(eligible)} stretches with >={min_legs} base legs "
            f"(wanted {n}, len={stretch_len})"
        )
    rng.shuffle(eligible)
    return sorted(eligible[:n], key=lambda x: x["start_index"])


def run_book(revisit: str, max_sessions: int, out: Path, roll_adjust: bool) -> float:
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
    ]
    if roll_adjust:
        cmd.append("--roll-adjust")
    print(" ".join(cmd), flush=True)
    t0 = time.time()
    subprocess.run(cmd, check=True, cwd=ROOT)
    return round(time.time() - t0, 1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", type=Path, default=DEFAULT_BASE)
    ap.add_argument("--out-root", type=Path, default=HA / "results/stretch_parity")
    ap.add_argument("--stretches", type=int, default=2, help="how many random windows to check")
    ap.add_argument(
        "--stretch-len",
        type=int,
        default=12,
        help="consecutive entry-session days in each window",
    )
    ap.add_argument(
        "--min-legs",
        type=int,
        default=25,
        help="min closed base-book legs in window (sanity that window trades)",
    )
    ap.add_argument("--min-start", type=int, default=12, help="skip very early chain (needs warmup)")
    ap.add_argument(
        "--max-prefix",
        type=int,
        default=40,
        help="cap chain depth: run sessions[0:start+len] with start+len <= this",
    )
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--show", type=int, default=8)
    ap.add_argument("--run", action="store_true", help="run engine(s); else parquet must exist")
    ap.add_argument(
        "--run-base",
        action="store_true",
        default=True,
        help="re-run through_hvn on same prefix (default; fair mirror check)",
    )
    ap.add_argument("--no-run-base", action="store_false", dest="run_base")
    args = ap.parse_args()
    args.out_root.mkdir(parents=True, exist_ok=True)

    dirs = list_session_dirs(MCI_OUT / "sessions")
    names = ordered_session_names(dirs)

    base = pd.read_parquet(args.base)
    base = base[base["outcome"].isin(["win", "loss"])].copy()
    if "roll_adjust" in base.columns:
        base = base[base["roll_adjust"] == True]  # noqa: E712

    stretches = pick_stretches(
        names,
        base,
        n=args.stretches,
        stretch_len=args.stretch_len,
        min_legs=args.min_legs,
        min_start=args.min_start,
        max_prefix=args.max_prefix,
        seed=args.seed,
    )

    manifest: dict = {"seed": args.seed, "stretches": [], "base_parquet": str(args.base)}
    all_ok = True

    for i, st in enumerate(stretches):
        tag = f"stretch_{i:02d}_{st['first_session']}_{st['last_session']}"
        out_dir = args.out_root / tag
        entry_set = list(st["entry_sessions"])
        row: dict = {**st, "tag": tag, "out_dir": str(out_dir)}

        inv_path = out_dir / "edges_inv.parquet"
        base_path = out_dir / "edges_base.parquet"
        max_pre = int(st["max_sessions_prefix"])

        if args.run:
            row["inv_seconds"] = run_book("through_hvn_inv", max_pre, out_dir / "_inv_run", roll_adjust=True)
            inv_run = out_dir / "_inv_run" / "edges.parquet"
            if inv_run.exists():
                pd.read_parquet(inv_run).to_parquet(inv_path, index=False)
            if args.run_base:
                row["base_seconds"] = run_book("through_hvn", max_pre, out_dir / "_base_run", roll_adjust=True)
                br = out_dir / "_base_run" / "edges.parquet"
                if br.exists():
                    pd.read_parquet(br).to_parquet(base_path, index=False)

        if args.run_base and base_path.exists():
            base_cmp = pd.read_parquet(base_path)
            base_cmp = base_cmp[base_cmp["outcome"].isin(["win", "loss"])]
        else:
            base_cmp = base[base["entry_session"].isin(entry_set)].copy()

        if not inv_path.exists():
            row["parity"] = {"matched": 0, "note": f"missing {inv_path}"}
            manifest["stretches"].append(row)
            all_ok = False
            continue

        inv = pd.read_parquet(inv_path)
        report = parity_report(
            base_cmp,
            inv,
            entry_sessions=entry_set,
            tol_ticks=0.0,
            show=args.show,
            seed=args.seed + i,
        )
        row["parity"] = report
        manifest["stretches"].append(row)

        ok = (
            report.get("matched", 0) > 0
            and report.get("mismatch_legs", 1) == 0
            and report.get("pct_opposite_side", 0) == 100.0
        )
        if not ok:
            all_ok = False

    manifest_path = args.out_root / "stretch_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())