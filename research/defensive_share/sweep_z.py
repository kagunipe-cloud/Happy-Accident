#!/usr/bin/env python3
"""Stage 2: sweep Z (tick zone) on W×K ridge from stage 1."""
from __future__ import annotations

import argparse
import glob
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from engine import Config, evaluate_config, load_all_months, save_results
from paths import MO_DIR, SWEEPS_DIR, VISIT_PATHS

DEFAULT_Z = (10, 15, 20, 25, 30, 40, 50)
# (w_visits, hold_k) cells with strong march_spread in stage 1
DEFAULT_RIDGE = (
    (1200, 1500),
    (900, 1500),
    (900, 2000),
    (1200, 2000),
    (600, 1500),
    (200, 1500),
)


def print_z_table(df: pd.DataFrame, w: int, k: int) -> None:
    sub = df[(df["w_visits"] == w) & (df["hold_k"] == k)]
    if sub.empty:
        return
    print(f"\n--- W={w}  K={k} ---")
    cols = ["month", "z", "n", "gap", "gap_sd", "march_spread"]
    march = sub[sub["month"] == "2022-03"].sort_values("z")
    print("2022-03 by Z:")
    print(march[["z", "n", "gap", "gap_sd"]].to_string(index=False, float_format=lambda x: f"{x:8.2f}"))

    spread = sub.groupby("z")["march_spread"].first().sort_index()
    print("\nmarch_spread by Z:")
    for z, v in spread.items():
        print(f"  Z={z:3d}  {v:8.2f}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--z", type=int, nargs="+", default=list(DEFAULT_Z))
    ap.add_argument(
        "--ridge",
        type=int,
        nargs="*",
        default=[],
        help="pairs W K W K ... (default: preset ridge cells)",
    )
    ap.add_argument("-o", type=str, default="", help="output parquet path")
    args = ap.parse_args()

    if args.ridge:
        if len(args.ridge) % 2:
            raise SystemExit("--ridge requires pairs: W K W K ...")
        ridge = [(args.ridge[i], args.ridge[i + 1]) for i in range(0, len(args.ridge), 2)]
    else:
        ridge = list(DEFAULT_RIDGE)

    zs = sorted(set(args.z))
    for p in VISIT_PATHS:
        if not p.exists():
            raise SystemExit(f"missing visits: {p}")
    mo_files = sorted(glob.glob(str(MO_DIR / "*.csv")))
    if not mo_files:
        raise SystemExit("no mo/*.csv — run setup_mo.py first")

    w0, k0 = ridge[0]
    base = Config(w_visits=w0, hold_k=k0, hold_lots=None, entry="zero")
    months, vclose = load_all_months(mo_files, base)

    rows = []
    total = len(zs) * len(ridge) * len(months)
    done = 0
    print(f"sweep Z: {len(zs)} Z × {len(ridge)} ridge cells × {len(months)} months = {total} runs")

    for w, k in ridge:
        for z in zs:
            cfg = Config(w_visits=w, hold_k=k, hold_lots=None, z=z, entry="zero")
            rows.extend(evaluate_config(cfg, months, vclose))
            done += len(months)
            print(f"  W={w:4d} K={k:4d} Z={z:3d}  ({done}/{total})", flush=True)

    df = pd.DataFrame(rows)
    out = Path(args.o) if args.o else SWEEPS_DIR / f"z_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.parquet"
    save_results(rows, out)
    print(f"\nwrote {out}  ({len(df)} rows)")

    for w, k in ridge:
        print_z_table(df, w, k)

    best = (
        df[df["month"] == "2022-03"]
        .dropna(subset=["march_spread"])
        .sort_values("march_spread", ascending=False)
        .head(8)[["w_visits", "hold_k", "z", "gap", "gap_sd", "march_spread", "n"]]
    )
    print("\nTop march_spread (2022-03 rows):")
    print(best.to_string(index=False, float_format=lambda x: f"{x:8.2f}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
