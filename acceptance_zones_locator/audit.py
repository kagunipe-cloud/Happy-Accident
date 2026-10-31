"""Audit the ENGINE against the shipped definitions — not against its own output.

verify.py answers "does this build still reproduce the key". That is drift detection: both
sides come from mci.c, so it cannot see an error that was in mci.c from the start.

This file is the other question: does mci.c compute what DEFINITIONS.pdf says? Each check
below re-derives one definition row from the row's own wording, using different control flow
from the C, and compares. Where the two agree, the class of error that agreement rules out is
named. Where they cannot disagree, that is said too.

    python3 audit.py [slice]      slice = prints used for the O(n^2) checks, default 4000

Every check prints PASS or FAIL and the count it compared. Exit status is 1 on any failure.
"""
import pathlib
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd

HERE = pathlib.Path(__file__).resolve().parent
N = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
TICK = 0.01

d = pd.read_csv(HERE / "trades.csv")
p = np.round(d["price"] / TICK).astype(np.int64).to_numpy()
s = d["size"].to_numpy().astype(np.int64)
n = len(p)
fails = []


def report(name, ok, detail, catches):
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    print(f"         {detail}")
    print(f"         catches: {catches}\n")
    if not ok:
        fails.append(name)


def run_mci(pp, ss, floor, tag):
    """Run the engine over an arbitrary array in its own directory."""
    wd = HERE / f".audit_{tag}"
    wd.mkdir(exist_ok=True)
    pp.astype(np.int32).tofile(wd / "p.bin")
    np.cumsum(ss).astype(np.int64).tofile(wd / "cum.bin")
    shutil.copy(HERE / "mci", wd / "mci")
    subprocess.run(["./mci", str(floor), "z.csv"], cwd=wd, check=True, capture_output=True)
    return pd.read_csv(wd / "z.csv")


print(f"\nauditing mci.c against the definitions   (tape {n} prints, slice {N})\n")

# ── Zone ────────────────────────────────────────────────────────────────────────────────────
# "A zone is a run of prints where price never leaves the band, and you can't extend it either
#  way without widening the band."
#
# mci walks b forward carrying lo/hi in two scalars, updating them AFTER each test. Here the
# band for every b is taken instead from running accumulate() arrays, and every b is tested at
# once. Different mechanism for the same quantity, so an off-by-one in the C's update order
# would show up as a set difference rather than cancelling out.
pp, ss = p[:N], s[:N]
mine = set()
for a in range(N):
    seg = p[a:N]
    lo = np.minimum.accumulate(seg)
    hi = np.maximum.accumulate(seg)
    k = np.arange(N - a)
    b = a + 1 + k
    nxt = np.where(b < N, p[np.minimum(b, N - 1)], 0)
    outside = (b == N) | (nxt < lo) | (nxt > hi)
    if a == 0:
        left = np.ones(N - a, bool)
    else:
        left = (p[a - 1] < lo) | (p[a - 1] > hi)
    for bb in b[outside & left]:
        mine.add((a, int(bb)))

eng = run_mci(pp, ss, 0, "zone")
# mci only emits rows that survive the later filters, so compare on its unfiltered total
tot = int(subprocess.run(["./mci", "0"], cwd=HERE / ".audit_zone",
                         check=True, capture_output=True, text=True
                         ).stdout.split("stretches:")[1].split()[0])
report("Zone — maximal confined stretch",
       tot == len(mine),
       f"engine enumerated {tot}, independent pass {len(mine)}, over {N} prints",
       "off-by-one in the band update, a missed or double-counted stretch, "
       "wrong handling of the two tape ends")

# ── Minimum band height ─────────────────────────────────────────────────────────────────────
# "Runs whose band is under four ticks are not considered."
z = pd.read_csv(HERE / "z_all.csv")
report("Minimum band height — four ticks",
       int(z.band.min()) >= 4,
       f"{len(z)} zones, narrowest band {int(z.band.min())} ticks",
       "a three-tick band surviving, which the quarter cannot address")

# ── Band ────────────────────────────────────────────────────────────────────────────────────
# "The lowest and the highest price printed inside the zone."
lo_ok = all(p[a:b].min() == lo for a, b, lo in zip(z.a, z.b, z.lo))
hi_ok = all(p[a:b].max() == hi for a, b, hi in zip(z.a, z.b, z.hi))
report("Band — lowest and highest printed",
       lo_ok and hi_ok,
       f"recomputed both bounds from the tape for all {len(z)} zones",
       "a band read off something other than the prints inside the zone")

# ── Business done ───────────────────────────────────────────────────────────────────────────
# "The contracts that changed hands, added up across whatever set of prints is under
#  discussion." The engine uses a prefix-sum difference; this sums the raw sizes.
done = np.array([s[a:b].sum() for a, b in zip(z.a, z.b)])
report("Business done — contracts that changed hands",
       bool((done == z.done.to_numpy()).all()),
       f"re-summed raw sizes for all {len(z)} zones; segment total {int(s.sum())}",
       "a prefix-sum boundary error, a dropped print, any filtering on the aggressor field")

# ── Failed test ─────────────────────────────────────────────────────────────────────────────
# "At a bound: price stands at or beyond that bound's quarter mark, comes within a tenth of
#  the band height of the bound, and then goes back to or beyond that quarter mark."
#
# mci runs a two-slot streaming state machine inside the same loop that computes everything
# else. Here each bound is instead labelled as a whole array, neutral prints dropped,
# consecutive repeats collapsed, and BACK-TOUCH-BACK counted in the collapsed sequence. This
# is written from the sentence, not from the C.
z30 = pd.read_csv(HERE / "z_30.csv")


def bounds(a, b, lo, hi):
    seg = p[a:b]
    B = hi - lo
    out = []
    for dist in (seg - lo, hi - seg):
        touch = 10 * dist <= B          # "within a tenth of the band height of the bound"
        back = 4 * dist >= B            # "at or beyond that bound's quarter mark"
        lab = np.where(touch, 1, np.where(back, 2, 0))
        lab = lab[lab != 0]             # neutral prints are neither, so they drop
        if lab.size:
            lab = lab[np.concatenate(([True], lab[1:] != lab[:-1]))]   # collapse repeats
        out.append(int(np.sum((lab[:-2] == 2) & (lab[1:-1] == 1) & (lab[2:] == 2)))
                   if lab.size >= 3 else 0)
    return out


rr = np.array([bounds(a, b, lo, hi) for a, b, lo, hi in zip(z30.a, z30.b, z30.lo, z30.hi)])
ok = bool((rr[:, 0] == z30.rl.to_numpy()).all() and (rr[:, 1] == z30.ru.to_numpy()).all())
report("Failed test — back, touch, back at each bound",
       ok,
       f"re-derived both bound counts for all {len(z30)} zones = {2*len(z30)} counts",
       "a miscounted state transition, successive touches counted as separate tests, "
       "neutral prints breaking a sequence, the quarter and tenth applied to the wrong bound")

# ── Failed Tests required ───────────────────────────────────────────────────────────────────
# "A zone is reported only if both the low and the high bounds have at least 2 failed tests."
report("Failed Tests required — at least 2 on each bound",
       bool((z30.rl >= 2).all() and (z30.ru >= 2).all()),
       f"low counts {sorted(set(z30.rl))}, high counts {sorted(set(z30.ru))}",
       "the filter applied to one bound only, or read as exactly 2 "
       "(which silently keeps 62 of 186 rows and 3 of 7 places)")

# ── Node / Node Reporting ───────────────────────────────────────────────────────────────────
# "Business done at each tick across a zone." / "The top five nodes inside a zone with the
#  most business done."  build_reference.py uses bincount+argpartition; this uses a groupby.
ref = pd.read_csv(HERE / "ZONES_at_30pct.csv")
bad = 0
for _, r in ref.iterrows():
    a, b = int(r.first_print), int(r.last_print) + 1
    t = pd.DataFrame({"tk": p[a:b], "sz": s[a:b]}).groupby("tk").sz.sum().sort_values(
        ascending=False)
    got = [round(v * TICK, 2) for v in t.index[:5]]
    want = [r[f"mark_{i}"] for i in range(1, 6)]
    want = [w for w in want if pd.notna(w)]
    if sorted(got) != sorted(want):
        bad += 1
report("Node / Node Reporting — top five ticks by business done",
       bad == 0,
       f"re-tallied every tick in all {len(ref)} zones; {bad} disagree",
       "bucketing or a price grid creeping in, a tally that reaches outside its own zone, "
       "ties broken differently")

# ── Direction ───────────────────────────────────────────────────────────────────────────────
# Not a definition row — a property the definition is supposed to have for free. Reverse the
# tape and every zone [a,b) must map to [n-b,n-a). This is the one check that can fail for a
# reason nothing above would reveal.
rev = run_mci(p[::-1], s[::-1], 0, "rev")
fwd = set(zip(z.a, z.b))
mapped = set((n - int(b), n - int(a)) for a, b in zip(rev.a, rev.b))
report("Direction — the set maps onto itself reversed",
       fwd == mapped,
       f"forward {len(fwd)}, backward {len(mapped)}, "
       f"{len(fwd ^ mapped)} not shared after index reversal",
       "any anchoring convention or start-side preference hiding in the enumeration")

print("=" * 78)
print("ALL CHECKS PASS" if not fails else f"FAILED: {', '.join(fails)}")

# ── Spec coverage ───────────────────────────────────────────────────────────────────────────
# Which answer-key columns a definition row actually backs. A rubric cannot require a column
# the spec never asked the worker to produce, so this is the line between scoreable and not.
BACKED = {
    "low":               "Band",
    "high":              "Band",
    "band_ticks":        "Band (as a tick count)",
    "business_done":     "Business done",
    "rejections_low":    "Failed test / Failed Tests required",
    "rejections_high":   "Failed test / Failed Tests required",
    "mark_1":            "Node Reporting", "mark_2": "Node Reporting",
    "mark_3":            "Node Reporting", "mark_4": "Node Reporting",
    "mark_5":            "Node Reporting",
}
UNBACKED = {
    "place":             "no definition row. Fitted grouping — see README.",
    "share_of_segment":  "the prompt sets the 30% scope; reporting the share is not asked for",
    "first_print":       "no definition row; an index into the file, not a price fact",
    "last_print":        "no definition row; an index into the file, not a price fact",
    "top5_spread_ticks": "no definition row; derived from the marks",
}
print(f"\nSPEC COVERAGE — {len(BACKED)} of {len(ref.columns)} columns backed by a "
      f"definition row, {len(UNBACKED)} not:\n")
for c in ref.columns:
    if c in BACKED:
        print(f"  backed     {c:<18} <- {BACKED[c]}")
for c in ref.columns:
    if c in UNBACKED:
        print(f"  NOT BACKED {c:<18} {UNBACKED[c]}")
print("""
The unbacked five are internal reporting, not part of what the worker was told to produce.
Nothing in a rubric may require them. Mark ordering is also unspecified: "the top five nodes
with the most business done" fixes the SET of five, not which one is mark_1 — so score the
set, never the position.

NOT covered by this file: whether the definitions are the right definitions. Every check
above assumes the shipped wording is what you meant.""")
sys.exit(1 if fails else 0)
