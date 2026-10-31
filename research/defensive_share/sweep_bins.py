#!/usr/bin/env python3
"""Stage 3: defense binning at working point W=1200, K=2000, Z=15."""
from __future__ import annotations

import argparse
import glob
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from engine import Config, evaluate_config, load_all_months, save_results
from paths import MO_DIR, SWEEPS_DIR, VISIT_PATHS

WORK_W = 1200
WORK_K = 2000
WORK_Z = 15

DEFAULT_DEFENSE = (
    "median",
    "tercile",
    "quartile",
    "extreme20",
    "fixed55",
    "fixed60",
)


def print_summary(df: pd.DataFrame) -> None:
    print("\nall months — gap (ticks) by defense mode\n")
    pivot = df.pivot_table(index="month", columns="defense", values="gap", aggfunc="first")
    col_order = [d for d in DEFAULT_DEFENSE if d in pivot.columns]
    print(pivot[col_order].to_string(float_format=lambda x: f"{x:8.2f}"))

    print("\nmarch_spread by defense mode\n")
    spread = df.groupby("defense")["march_spread"].first().reindex(col_order)
    for d, v in spread.items():
        print(f"  {d:12s}  {v:8.2f}")

    march = df[df["month"] == "2022-03"].set_index("defense").reindex(col_order)
    print("\n2022-03 detail\n")
    print(
        march[["n", "gap", "gap_sd", "mean_pnl", "march_spread"]].to_string(
            float_format=lambda x: f"{x:8.2f}"
        )
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--w", type=int, default=WORK_W)
    ap.add_argument("--k", type=int, default=WORK_K)
    ap.add_argument("--z", type=int, default=WORK_Z)
    ap.add_argument("--defense", nargs="+", default=list(DEFAULT_DEFENSE))
    ap.add_argument("-o", type=str, default="")
    args = ap.parse_args()

    for p in VISIT_PATHS:
        if not p.exists():
            raise SystemExit(f"missing visits: {p}")
    mo_files = sorted(glob.glob(str(MO_DIR / "*.csv")))
    if not mo_files:
        raise SystemExit("no mo/*.csv — run setup_mo.py first")

    base = Config(w_visits=args.w, hold_k=args.k, z=args.z, entry="zero")
    months, vclose = load_all_months(mo_files, base)

    modes = list(dict.fromkeys(args.defense))
    rows = []
    total = len(modes) * len(months)
    done = 0
    print(
        f"sweep defense: W={args.w} K={args.k} Z={args.z}  "
        f"{len(modes)} modes × {len(months)} months = {total} runs"
    )

    for defense in modes:
        cfg = Config(
            w_visits=args.w,
            hold_k=args.k,
            z=args.z,
            entry="zero",
            defense=defense,
        )
        rows.extend(evaluate_config(cfg, months, vclose))
        done += len(months)
        print(f"  {defense:12s}  ({done}/{total})", flush=True)

    df = pd.DataFrame(rows)
    out = (
        Path(args.o)
        if args.o
        else SWEEPS_DIR / f"bins_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.parquet"
    )
    save_results(rows, out)
    print(f"\nwrote {out}  ({len(df)} rows)")
    print_summary(df)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
