#!/usr/bin/env python3
"""Same split as loctest.py, high-low gap in each month's own per-trade tick sd."""
from __future__ import annotations

import glob

from engine import Config, load_all_months, run, split_stats
from paths import MO_DIR, VISIT_PATHS


def main() -> int:
    print("same split, expressed in units of each month's own per-trade sd\n")
    print("%-10s%-9s%8s%9s%12s%11s" % ("month", "entry", "n", "sd", "high-low", "in sd units"))
    cfg_base = Config()
    mo_files = sorted(glob.glob(str(MO_DIR / "*.csv")))
    months, vclose = load_all_months(mo_files, cfg_base)
    for month in months:
        for entry, mn in (("zero", "ret-to-0"), ("trav", "traverse")):
            cfg = Config(entry=entry)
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
