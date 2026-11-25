#!/usr/bin/env python3
"""Exact Happy Accident book from archived through_hvn: same legs, opposite side, swapped brackets.

Use this when the archived base parquet is the source of truth (e.g. Nov 13 brt_L20 run).
Does not re-run the zone book; every row is the same play with:
  side flipped, stop/target prices swapped, pnl_ticks negated, win/loss flipped.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]

from mirror_leg import mirror_df  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--base",
        type=Path,
        default=ROOT / "out/mci_clv0/through_hvn/brt_L20/edges.parquet",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=ROOT / "Happy_Accident/results/mirrored_from_nov13",
    )
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    base = pd.read_parquet(args.base)
    inv = mirror_df(base)
    out_path = args.out / "edges.parquet"
    inv.to_parquet(out_path, index=False)

    closed = base[base["outcome"].isin(["win", "loss"])]
    cinv = inv[inv["outcome"].isin(["win", "loss"])]
    sum_base = float(closed["pnl_ticks"].sum()) if len(closed) else 0.0
    sum_inv = float(cinv["pnl_ticks"].sum()) if len(cinv) else 0.0
    stats = {
        "base_rows": int(len(base)),
        "inv_rows": int(len(inv)),
        "base_closed_pnl_ticks_sum": sum_base,
        "inv_closed_pnl_ticks_sum": sum_inv,
        "sum_is_negation": sum_base + sum_inv == 0.0,
        "out": str(out_path),
    }
    (args.out / "mirror_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())