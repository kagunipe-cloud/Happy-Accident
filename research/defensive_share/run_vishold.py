#!/usr/bin/env python3
"""Fixed visit hold (K from 2018 anchor) — same split table + SD normalization."""
from __future__ import annotations

import glob
import statistics as st

import loctest
from engine import ANCHOR_MONTH, MINHOLD_LOTS_DEFAULT, Config, anchor_k_visits, load_all_months, run, split_stats
from paths import MO_DIR, VISIT_PATHS


def main() -> int:
    for p in VISIT_PATHS:
        if not p.exists():
            raise SystemExit(f"missing visits: {p}")
    mo_files = sorted(glob.glob(str(MO_DIR / "*.csv")))
    if not mo_files:
        raise SystemExit("no mo/*.csv — run setup_mo.py first")

    k, lpv = anchor_k_visits(VISIT_PATHS)
    print(
        f"anchor {ANCHOR_MONTH}: median {lpv:.2f} lots/visit "
        f"-> K={k} visits (= {MINHOLD_LOTS_DEFAULT:,} lots)\n"
    )
    loctest.print_table(mo_files, hold="visits", min_hold=k)
    print()
    print("same split, expressed in units of each month's own per-trade sd\n")
    print("%-10s%-9s%8s%9s%12s%11s" % ("month", "entry", "n", "sd", "high-low", "in sd units"))
    base = Config(hold_k=k, hold_lots=None)
    months, vclose = load_all_months(mo_files, base)
    for month in months:
        for entry, mn in (("zero", "ret-to-0"), ("trav", "traverse")):
            cfg = Config(hold_k=k, hold_lots=None, entry=entry)
            trades = run(month, cfg, vclose)
            stats = split_stats(trades)
            if stats is None:
                continue
            print(
                "%-10s%-9s%8d%9.1f%12.2f%11.3f"
                % (month.label, mn, int(stats["n"]), stats["sd"], stats["gap"], stats["gap_sd"])
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
