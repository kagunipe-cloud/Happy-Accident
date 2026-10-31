#!/usr/bin/env python3
"""Split pooled MONTH.csv files into research/defensive_share/mo/<YYYY-MM>.csv."""
from __future__ import annotations

import csv
import collections

from paths import MO_DIR, MONTH_2022_03, MONTH_2022_08, MONTH_2026_08, MONTH_OLDER


def split_months(src, months: list[str]) -> dict[str, list[dict]]:
    want = set(months)
    by: dict[str, list[dict]] = collections.defaultdict(list)
    with open(src, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            tag = row["session"][:7]
            if tag in want:
                by[tag].append(row)
    return by


def main() -> int:
    MO_DIR.mkdir(parents=True, exist_ok=True)
    specs = [
        (MONTH_OLDER, ["2018-04", "2019-11", "2021-02"]),
        (MONTH_2022_03, ["2022-03"]),
        (MONTH_2022_08, ["2022-08"]),
        (MONTH_2026_08, ["2026-08"]),
    ]
    for src, months in specs:
        if not src.exists():
            print(f"skip (missing): {src}")
            continue
        by = split_months(src, months)
        for m in months:
            rows = by.get(m, [])
            if not rows:
                print(f"skip (no rows): {m} in {src}")
                continue
            out = MO_DIR / f"{m}.csv"
            with open(out, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
            print(f"wrote {out}  ({len(rows):,} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
