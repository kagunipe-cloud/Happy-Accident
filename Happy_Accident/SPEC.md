# through_hvn_inv (Happy Accident)

Same sequence as `through_hvn`; **entry side inverted** vs `first` / `through_hvn`.

## Archived red book (Nov 13 `brt_L20`)

**Same legs, opposite side, swapped brackets, −PnL:** run  
`Happy_Accident/scripts/mirror_base_book.py`  
→ `Happy_Accident/results/mirrored_from_nov13/edges.parquet` (165,568 rows; tick PnL negates the base book).

`zone_book` `through_hvn_inv` **re-discovers** triggers on today’s engine (formation/fast pipeline). That is **not** the same play count as the archived book unless the engine matches the Nov 13 run bit-for-bit.

For **forward / replay** on tape: `revisit=through_hvn_inv` in `zone_book` (opposite side + tick swap at placement). For **heatmap on the book you already ran:** use `mirror_base_book.py`.

## Break

Outside volume since formation end hits `break_floor_pct` on baseline L20.

## After **down** break (`through_hvn`)

1. Up through: cross `lo`, exit strictly above `hi`
2. Down through: re-enter from above, exit strictly below `lo`
3. **Short** at formation HVN on retest: cross `lo` from below with `cur >= hvn`

## After **down** break (`through_hvn_inv`)

Same path; step 3 → **Long** at HVN (invert vs row above).

## After **up** break

Mirror traversals; `through_hvn` **long** at HVN; `through_hvn_inv` **short**.

## HVN

Heaviest tick by volume on formation window `[glob_a, glob_b)` inside `[lo, hi]` (`geo_marks[0]`).

## Risk

`stop_target=edges`, `neighbors=price` (same as `brt_L20` run).

**Neighbor pick** = same as `through_hvn` (`neighbor_long_for_entry` uses base orientation).
**Side** = inverted (`is_long` flipped).
**Edge placement (inv)** = swap base bracket ticks: **`stop_inv = target_base`**,
**`target_inv = stop_base`** (same neighbor zone rows as `through_hvn`).

## Fill at retest

Entry fills at the **through-retest print** (`revisit_i`, tape price at that print). Not a
separate limit search from HVN.

## Code check (not spreadsheet)

Same prefix replay: matched legs (same key, opposite side) → **`pnl_ticks` sum exactly 0**.

`Happy_Accident/scripts/mirror_check.py` runs base + inv on one prefix and asserts that.