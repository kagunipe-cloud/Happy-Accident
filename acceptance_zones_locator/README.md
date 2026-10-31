# acceptance_zone_locator

Everything needed to go from the file the worker receives to the answer key, plus the
review drawing with the toggle bar. Built to be validated, so the chain starts at
`trades.csv` — the same file that ships inside `inputs.zip`, not a private copy.

```
sh run_all.sh
```

Needs `python3` with `numpy` and `pandas`, and a C compiler (`cc`, from the Xcode command
line tools). The scan takes about ten seconds. The last step diffs what it just built
against the stored answer key and prints a line per column.

A clean run ends with `ALL 16 COLUMNS IDENTICAL`.

---

## CL.v.0 batch (all local data)

From the repo root, after `.venv` is active:

```bash
acceptance_zones_locator/run_clv0_all.sh
```

Or with filters:

```bash
.venv/bin/python acceptance_zones_locator/run_clv0_all.py --from-date 2026-08-01 --to-date 2026-08-31
```

**Sources scanned:** every `*CLv0*` month under `data/raw/cl/months/` — MBO continuous
(2018-04, 2019-11, 2021-02, 2022-03, 2022-08) plus the `2025-09_2026-09_CLv0_trades` zip.
When both exist for a date, trades wins.

**Output:** `out/mci_clv0/index.csv` and per session:

```
out/mci_clv0/sessions/YYYY-MM-DD/
  z_all.csv      every zone (floor 0)
  z_30pct.csv    floor = 30% of session contracts
  meta.json
```

Progress log: `out/mci_clv0/batch.log`. Re-runs skip sessions that already have `meta.json`.

---

## The chain

| | file | in | out |
|---|---|---|---|
| 1 | `prep.py` | `trades.csv` | `p.bin`, `cum.bin` |
| 2 | `mci.c` | — | `mci` |
| 3 | `./mci 0` | `p.bin`, `cum.bin` | `z_all.csv` — every zone, 5,331 |
| 3 | `./mci 99162` | `p.bin`, `cum.bin` | `z_30.csv` — the 186 |
| 4 | `build_reference.py` | `z_30.csv`, `trades.csv` | `ZONES_at_30pct.csv` |
| 5 | `build_review.py` | `z_all.csv`, `p.bin`, `cum.bin` | `zones_review.html` |
| 6 | `verify.py` | built vs `reference/` | the diff |
| 7 | `audit.py` | `mci.c` vs the definitions | 8 checks + spec coverage |

`mci.c` is the engine and is byte-identical to the copy that produced the stored key. It
reads `p.bin` and `cum.bin` from the current directory, which is why `run_all.sh` starts
with a `cd`.

`reference/ZONES_at_30pct.csv` is the answer key as first produced. Nothing in the chain
writes to it.

---

## What the engine does

A stretch of tape `[a,b)` is a zone when it cannot be extended either way without widening
its own range. Taking `lo` and `hi` as the min and max over the stretch, that means both
neighbours sit outside `[lo,hi]`:

```
a == 0  or  p[a-1] outside [lo,hi]          b == n  or  p[b] outside [lo,hi]
```

This is the whole generator. It is direction-free by construction rather than by test:
reverse the tape and `[a,b)` maps to `[n-b,n-a)`, and the condition is symmetric, so the set
maps onto itself exactly. There is no ladder, no rung ratio, no anchoring convention and no
union of passes — so there is no origin to choose and nothing to de-duplicate.

Contracts done are then a **pure filter** over that one fixed set. Every candidate holds a
fixed number, so raising the floor only moves the answer from the smallest zones toward the
largest. It never generates a different set.

Zones nest, and the set is deliberately left that way. One stretch of tape appears many
times as a one-tick comb of near-identical bands. That is not duplication to be cleaned up;
it is the resolution of the method, and `place` is what groups a comb back to the stretch it
describes.

---

## Everything that has to hold to land on exactly this answer

**The segment.** `prep.py` hashes the price and size arrays together and refuses to run
unless it gets `fa230910156826a2d6e7f11d024be2c1`. That catches a changed file, a re-sort, a
dropped print and a different instrument. 177,817 prints, 330,542 contracts, 84.24 to 87.69.

**Tape order, not clock order.** No sort is applied. `trades.csv` is already in tape order
and the hash is taken over that order; re-sorting could reorder prints sharing a timestamp
and break a run.

**Every print counts.** Nothing is dropped on the aggressor field. Those are real
executions, and dropping them would remove prices from the *sequence*, which can split a
zone — a worse failure than a wrong denominator.

**The tick is the unit.** Prices become integers once, in `prep.py`, by `round(price/0.01)`.
Everything downstream is integer, so no comparison depends on a float.

**No division anywhere in the test.** The quarter and the tenth are applied cross-multiplied
against the band height `B`: `10*(x-lo) <= B` for a touch, `4*(x-lo) >= B` for a return, and
the mirror at the high. A print that is neither is dropped; consecutive repeats collapse; a
failed test is back → touch → back.

**Both bounds, at least twice.** `cl >= 2 && cu >= 2`. Read as *exactly* two instead, the
file silently truncates to 62 of 186 rows and 3 of the 7 places — it does not come back
empty, which is what makes that misreading dangerous.

**Bands under four ticks are out.** Not a taste call: a quarter of a three-tick band is
0.75 of a tick, which is not a distance a price can be at or beyond. It moves if the quarter
moves.

**The floor.** 30% of 330,542 is 99,162.6. The integer floor 99,162 is used, and no zone
does business in the gap between them. The zone set is flat across floors **97,340 to
104,164** inclusive — verified by running the scan at each end and one step past both:

| floor | zones |
|---|---|
| 97,339 | 187 |
| 97,340 | 186 |
| 99,162 | 186 |
| 104,164 | 186 |
| 104,165 | 185 |

So the answer tolerates −1.8% / +5.0% around the 30% mark. That the 30% mark lands inside
that plateau is worth stating as what it is: the plateau is wide enough that it would have.

**Counts at each stage**, which are the fastest way to localise a break:

```
maximal confined stretches            369,012
  band >= 4 ticks                     228,612
  both bounds twice rejected            5,331     <- z_all.csv, the drawing
  and >= 99,162 contracts                 186     <- z_30.csv, the answer
```

186 zones, 7 places, 15 distinct marks.

---

## The one fitted number

`place` is grouped by print-range overlap, intersection over union, at a threshold of
**0.90** in `build_reference.py`.

**That threshold was recovered by search, not derived.** The stored key already carried
`place` labels; nothing on disk wrote them. I swept candidate rules — one-tick comb
adjacency, print containment, band containment, business-done gap cuts, business-done ratio
cuts — and none reproduced the 7-way grouping. Overlap-at-a-threshold did, and the window of
thresholds that reproduces it exactly is **0.879 to 0.939**. That is 6 points out of the 50
tested. Outside it the labels change.

So this is a parameter chosen because it reproduces this output, which is the thing that is
not supposed to happen. It has not been shown to mean anything or to transfer to another
stretch of tape. Treat `place` as provisional until the ranking is designed properly.

Everything else in the chain is either fixed by the definitions or derived from them. This
is the only knob that was turned to fit.

---

## What this package does not do

**`verify.py` is a differ, not a second implementation.** It compares a fresh build against
a stored file. That catches drift: a changed input, a compiler or library difference, an
edit to the engine, a re-run that stops being deterministic. It cannot catch an error that
was in the engine when the key was first built, because both sides of the comparison come
from the same engine.

`audit.py` is the answer to that. It re-derives each definition row from the row's own
wording using different control flow from the C, and names the class of error each
agreement rules out — so it is checkable rather than decorative:

| check | compared | control flow it does not share |
|---|---|---|
| Zone | 9,272 stretches over the slice | accumulate arrays, all `b` at once, vs the C's carried scalars updated after each test |
| Band | 5,331 zones | recomputed from the tape |
| Business done | 5,331 zones | raw size sum vs prefix-sum difference |
| Failed test | 372 bound counts | whole-array labelling, drop neutral, collapse repeats vs a two-slot streaming machine |
| Node / marks | 186 zones | groupby vs bincount and argpartition |
| Direction | 5,331 zones | the tape reversed through the engine |

The Zone and Failed test checks are the two that matter — they are the places where an
error would survive everything else and still produce a plausible file.

What `audit.py` still cannot do is tell you the definitions are the right definitions. Every
check assumes the shipped wording is what you meant.

**Five of the sixteen columns are not backed by any definition row** — `place`,
`share_of_segment`, `first_print`, `last_print`, `top5_spread_ticks`. They are internal
reporting; the worker was never asked for them, so no rubric criterion may require them.
`audit.py` prints the full map. Mark *ordering* is unspecified too: "the top five nodes with
the most business done" fixes the set of five, not which is `mark_1`, so score the set and
never the position.

**Row order among ties was not pinned in the original build.** Seven groups covering
thirteen rows tie on contracts done inside place 7, and the first build left them in scan
order. `build_reference.py` now breaks those ties on first and last print, so the file is
byte-reproducible; the stored key was left alone, and `verify.py` compares row order at
tie-group granularity for that reason. No value differs either way.

**Not included**, because none of it is needed to produce zones, nodes or the drawing: the
builder for the supplied chart, the builder for the definitions sheet, and the definitions
workbook. Say the word and I will add any of them.
