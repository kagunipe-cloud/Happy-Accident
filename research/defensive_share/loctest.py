#!/usr/bin/env python3
"""Does the defensive-share split survive outside March? (lot-hold baseline)."""
from __future__ import annotations

import glob
import statistics as st

from engine import (
    ANCHOR_MONTH,
    COL_DEFAULT as COL,
    MINHOLD_LOTS_DEFAULT as MINHOLD_LOTS,
    P_DEFAULT as P,
    W_LOTS_DEFAULT as W,
    Z_DEFAULT as Z,
    Config,
    anchor_k_visits,
    boot,
    build_grids as grids,
    load_all_months,
    load_bkt,
    load_vis,
    median_lots_per_visit,
    prep,
    run,
    split_stats,
    visit_closes,
    visits_between,
)
from paths import MO_DIR, VISIT_PATHS

A_RATE, WARM, MINS, MIN_PRIOR, MINHOLD = 2 / 11.0, 10, 50, 3, MINHOLD_LOTS


def print_table(mo_files, hold="lots", min_hold=MINHOLD_LOTS, title=None):
    if hold == "visits":
        base = Config(hold_k=min_hold, hold_lots=None)
    else:
        base = Config(hold_lots=min_hold, hold_k=None)

    if title is None:
        unit = f"{min_hold:,}-visit" if hold == "visits" else f"{min_hold:,}-lot"
        title = f"DEFENSIVE-SHARE SPLIT, median, absorption_norm p90, {unit} hold"
    print(title + "\n")
    print("%-10s%-9s%8s%9s%9s%9s%11s" % ("month", "entry", "n", "all", "high", "low", "high-low"))

    months, vclose = load_all_months(mo_files, base)
    for month in months:
        for entry, mn in (("zero", "ret-to-0"), ("trav", "traverse")):
            cfg = Config(
                hold_k=base.hold_k,
                hold_lots=base.hold_lots,
                entry=entry,
            )
            trades = run(month, cfg, vclose)
            stats = split_stats(trades)
            if stats is None:
                print("%-10s%-9s%8d" % (month.label, mn, len(trades)))
                continue
            med = st.median([x[0] for x in trades])
            hi = [x[1] for x in trades if x[0] >= med]
            lo = [x[1] for x in trades if x[0] < med]
            a, _ = boot([x[1] for x in trades])
            mh, _ = boot(hi)
            ml, _ = boot(lo)
            print(
                "%-10s%-9s%8d%9.2f%9.2f%9.2f%11.2f"
                % (month.label, mn, int(stats["n"]), a, mh, ml, stats["gap"])
            )


def main() -> int:
    for p in VISIT_PATHS:
        if not p.exists():
            raise SystemExit(f"missing visits: {p}  (run cl_pipeline/run_visits.sh first)")
    mo_files = sorted(glob.glob(str(MO_DIR / "*.csv")))
    if not mo_files:
        raise SystemExit(f"no mo/*.csv — run: python3 research/defensive_share/setup_mo.py")

    print_table(mo_files, hold="lots", min_hold=MINHOLD_LOTS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
