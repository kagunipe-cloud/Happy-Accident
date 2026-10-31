"""Step 5 — diff a fresh build against the stored answer key, column by column.

reference/ZONES_at_30pct.csv is the answer key as it was first produced. This script
rebuilds nothing; it compares whatever build_reference.py just wrote against that file and
reports every column separately, so a partial break is visible as a partial break.

Rows are matched on (first_print, last_print), not on row position — that way a reordering
shows up as a row-set difference rather than silently shifting every column.

Exit status is 1 if anything differs.
"""
import pathlib
import sys

import numpy as np
import pandas as pd

HERE = pathlib.Path(__file__).resolve().parent
new = pd.read_csv(HERE / "ZONES_at_30pct.csv")
ref = pd.read_csv(HERE / "reference" / "ZONES_at_30pct.csv")

print(f"built {len(new)} rows    key {len(ref)} rows")

# Row order is part of the deliverable, so check it on the file as written — before the
# re-sort below, which would otherwise mask any ordering difference.
order_ok = new.equals(new.sort_values(["place", "business_done", "first_print", "last_print"],
                                      ascending=[True, False, True, True])
                         .reset_index(drop=True))

# Compared at tie-group granularity. The stored key's row order among rows tied on business
# done inside a place is arbitrary — the original build pinned no tiebreak — so a sequence
# difference there is not a defect. What must hold is that the tie groups appear in the same
# order and contain the same zones.
def groups(df):
    return [(k, frozenset(zip(g.first_print, g.last_print)))
            for k, g in df.groupby(["place", "business_done"], sort=False)]


same_order = groups(new) == groups(ref)
tied = sum(1 for _, s in groups(new) if len(s) > 1)

kn = set(zip(new.first_print, new.last_print))
kr = set(zip(ref.first_print, ref.last_print))
if kn != kr:
    print(f"ZONE SET DIFFERS — {len(kr - kn)} key zones missing, {len(kn - kr)} extra")
    sys.exit(1)
print("zone set: identical\n")

new = new.sort_values(["first_print", "last_print"]).reset_index(drop=True)
ref = ref.sort_values(["first_print", "last_print"]).reset_index(drop=True)

bad = 0
for c in ref.columns:
    x, y = new[c].to_numpy(), ref[c].to_numpy()
    if x.dtype.kind == "f" or y.dtype.kind == "f":
        diff = ~(np.isclose(x.astype(float), y.astype(float), atol=1e-9, equal_nan=True))
    else:
        diff = x != y
    m = int(diff.sum())
    bad += m
    print(f"  {c:<18} {'MATCH' if m == 0 else f'{m} MISMATCHES'}")
    if m:
        for i in np.where(diff)[0][:3]:
            print(f"      row {i}: built {x[i]!r}  key {y[i]!r}")

print(f"\n  {'sort convention':<18} {'OK' if order_ok else 'DIFFERS'}"
      "     (place asc, business done desc, then first/last print)")
print(f"  {'row order vs key':<18} {'OK' if same_order else 'DIFFERS'}"
      f"     (tie-group granularity; {tied} groups tied on business done)")

ok = bad == 0 and order_ok and same_order
print(f"\n{'ALL 16 COLUMNS IDENTICAL' if bad == 0 else f'{bad} cell mismatches'}")
sys.exit(0 if ok else 1)
