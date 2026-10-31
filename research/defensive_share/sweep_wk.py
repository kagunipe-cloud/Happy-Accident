#!/usr/bin/env python3
"""Stage 1: sweep W_visits × K (visit hold), write parquet + console heatmap."""
from __future__ import annotations

import argparse
import glob
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from engine import Config, evaluate_config, load_all_months, save_results
from paths import MO_DIR, SWEEPS_DIR, VISIT_PATHS

DEFAULT_W = (4000, 2000, 1200, 900, 600, 400, 200)
DEFAULT_K = (5000, 3000, 1500, 800, 400, 200, 100, 50)


def print_heatmap(df: pd.DataFrame, metric: str = "gap") -> None:
    pivot = df.pivot_table(index="hold_k", columns="w_visits", values=metric, aggfunc="first")
    pivot = pivot.sort_index(ascending=False).sort_index(axis=1, ascending=False)
    print(f"\n2022-03 {metric} (ticks) — rows=K, cols=W_visits\n")
    print(pivot.to_string(float_format=lambda x: f"{x:8.2f}"))

    spread = df.groupby(["hold_k", "w_visits"])["march_spread"].first().unstack("w_visits")
    spread = spread.sort_index(ascending=False).sort_index(axis=1, ascending=False)
    print(f"\nmarch_gap − median(other months) — rows=K, cols=W_visits\n")
    print(spread.to_string(float_format=lambda x: f"{x:8.2f}"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--w", type=int, nargs="+", default=list(DEFAULT_W))
    ap.add_argument("--k", type=int, nargs="+", default=list(DEFAULT_K))
    ap.add_argument(
        "-o",
        type=str,
        default="",
        help="parquet path (default: out/sweeps/defensive_share/wk_<timestamp>.parquet)",
    )
    args = ap.parse_args()

    for p in VISIT_PATHS:
        if not p.exists():
            raise SystemExit(f"missing visits: {p}")
    mo_files = sorted(glob.glob(str(MO_DIR / "*.csv")))
    if not mo_files:
        raise SystemExit("no mo/*.csv — run setup_mo.py first")

    base = Config(w_visits=900, w_lots=None, hold_k=500, hold_lots=None, entry="zero")
    months, vclose = load_all_months(mo_files, base)

    rows = []
    ws = sorted(set(args.w), reverse=True)
    ks = sorted(set(args.k), reverse=True)
    total = len(ws) * len(ks) * len(months)
    done = 0
    print(f"sweep W_visits × K: {len(ws)} W × {len(ks)} K × {len(months)} months = {total} runs")

    for w in ws:
        for k in ks:
            cfg = Config(
                w_visits=w,
                w_lots=None,
                hold_k=k,
                hold_lots=None,
                entry="zero",
            )
            rows.extend(evaluate_config(cfg, months, vclose))
            done += len(months)
            print(f"  W={w:5d} K={k:5d}  ({done}/{total})", flush=True)

    df = pd.DataFrame(rows)
    out = Path(args.o) if args.o else SWEEPS_DIR / f"wk_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.parquet"
    save_results(rows, out)
    print(f"\nwrote {out}  ({len(df)} rows)")

    march = df[df["month"] == "2022-03"].copy()
    print_heatmap(march, "gap")
    print("\n2022-03 gap_sd — rows=K, cols=W_visits\n")
    pivot = march.pivot_table(index="hold_k", columns="w_visits", values="gap_sd", aggfunc="first")
    pivot = pivot.sort_index(ascending=False).sort_index(axis=1, ascending=False)
    print(pivot.to_string(float_format=lambda x: f"{x:8.3f}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
