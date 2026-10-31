#!/usr/bin/env python3
"""Sweep visit-hold K (large -> small), fixed divergence/localization."""
from __future__ import annotations

import argparse
import glob
import os

import loctest
from paths import MO_DIR, VISIT_PATHS

DEFAULT_K = (
    5000,
    4000,
    3000,
    2500,
    2000,
    1500,
    1200,
    1000,
    800,
    600,
    400,
    300,
    200,
    150,
    100,
    75,
    50,
)


def load_months(mo_files):
    all_sess = set()
    months = []
    for f in mo_files:
        lab = os.path.basename(f)[:-4]
        by = loctest.load_bkt(f)
        all_sess.update(by)
        vis = loctest.load_vis(VISIT_PATHS, set(by))
        months.append((lab, by, loctest.grids(by, vis), loctest.prep(by)))
    vclose = loctest.visit_closes(VISIT_PATHS, all_sess)
    return months, vclose


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--k",
        type=int,
        nargs="+",
        default=list(DEFAULT_K),
        help="visit hold values, large to small (default: preset grid)",
    )
    ap.add_argument(
        "--entry",
        choices=("zero", "trav", "both"),
        default="zero",
        help="entry mode (default: ret-to-0 only)",
    )
    args = ap.parse_args()
    ks = sorted(set(args.k), reverse=True)
    modes = [("zero", "ret-to-0")]
    if args.entry == "trav":
        modes = [("trav", "traverse")]
    elif args.entry == "both":
        modes = [("zero", "ret-to-0"), ("trav", "traverse")]

    for p in VISIT_PATHS:
        if not p.exists():
            raise SystemExit(f"missing visits: {p}")
    mo_files = sorted(glob.glob(str(MO_DIR / "*.csv")))
    if not mo_files:
        raise SystemExit("no mo/*.csv — run setup_mo.py first")

    months, vclose = load_months(mo_files)
    labels = [lab for lab, *_ in months]

    for mode, mn in modes:
        print(
            f"visit-hold sweep, {mn}, absorption_norm p90, "
            f"same divergence/localization\n"
        )
        hdr = "%6s" % "K"
        for lab in labels:
            hdr += "%11s" % lab
        hdr += "%8s" % "n(032)"
        print(hdr)
        print("-" * len(hdr))

        for k in ks:
            row = "%6d" % k
            n_march = None
            for lab, _, G, D in months:
                t = loctest.run(D, G, mode, hold="visits", min_hold=k, vclose=vclose)
                stats = loctest.split_stats(t)
                if stats is None:
                    row += "%11s" % f"n={len(t)}"
                else:
                    row += "%11.2f" % stats["gap"]
                if lab == "2022-03" and stats:
                    n_march = stats["n"]
            if n_march is not None:
                row += "%8d" % n_march
            print(row)

        print()
        row_sd = "%6s" % "K"
        for lab in labels:
            row_sd += "%11s" % (lab + "/sd")
        print(row_sd)
        print("-" * len(row_sd))
        for k in ks:
            row = "%6d" % k
            for lab, _, G, D in months:
                t = loctest.run(D, G, mode, hold="visits", min_hold=k, vclose=vclose)
                stats = loctest.split_stats(t)
                if stats is None:
                    row += "%11s" % "—"
                else:
                    row += "%11.3f" % stats["gap_sd"]
            print(row)
        print()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
