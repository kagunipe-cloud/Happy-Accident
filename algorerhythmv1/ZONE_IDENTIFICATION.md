# How zones are identified (pipeline → AlgoRhythmV1 signal)

AlgoRhythmV1 does **not** invent zones; it trades zones that already passed the acceptance + break + revisit rules. More (better) zones upstream → more candidate revisits → more fills (if overlap gate passes).

## 1. Session tape

Per CL session (`out/mci_clv0/sessions/<date>/`):

- `trades.csv` → `prep_trades` → `p.bin` (price ticks), `cum.bin` / per-print size `sz`
- `meta.json`: session date, contract count (session-final or used with rolling baseline in sweep)

## 2. Zone discovery — **MCI** → `z_all.csv`

`run_clv0_all.py` runs the **MCI** binary on the session tape:

```text
mci 0  z_all.csv    # all acceptance zones for that day
```

Each row is an **acceptance band** on the tape: price range `[lo, hi]`, print indices `[a, b)` where the zone **formed**, and `done` = contracts traded **inside** the band while it was forming (business-done in zone).

This step is **independent** of your 15%/20% floor and break %; those are filters applied later.

## 3. Zone floor filter (bdf)

For each `floor_pct` (e.g. 15, 20):

```text
floor = rolling_baseline_contracts × floor_pct / 100   # L20 sweep
keep rows where done >= floor
```

Stricter floor → **fewer** bands survive. 15% keeps a **superset** of 20% on the same session.

## 4. Stack / “places” — `pick_places`

Bands that **overlap ≥ 90%** on the price axis are merged into one **place**. The row kept is the one with **max `done`** in that cluster.

That yields an ordered stack of non-overlapping acceptance zones for the session (sorted `lo`, `hi`).

## 5. Break + paired revisit (bvf)

For each place `(lo, hi, b)`:

1. **Break:** cumulative volume **outside** `[lo, hi]` must reach `break_floor_pct%` of **session** contracts (rolling baseline in L20 book). First side (up/down) to hit threshold wins.
2. **Revisit:** after break, first **paired** return into the band (buy after down-break from above, sell after up-break from below).

Different break % → different break timing → sometimes **different** trades (not just a filter on one signal).

## 6. Entries, stop, target

- **Entries:** top **two** volume nodes inside the zone (`top_marks` on prints in `[a,b)`).
- **Stop:** first **still-untested** neighbor zone on the **loss** side of the stack at break volume.
- **Target (T1):** first still-untested neighbor on the **profit** side.
- **Simulate** limit fill at mark after revisit; walk tape to stop or target.

**Stitched stop/target stack (v2):** ladder rows come from **every session from `origin_session` through `trade_session`**, each day’s `z_all` filtered at the **stack floor** (`max(5, entry_floor − offset)`), merged and sorted by price. **Untested** is evaluated on the **full stitched tape** through the revisit index, using each row’s own `form_end_global` (not the entry zone’s formation end).

Entry band / break / revisit still use the **origin** session’s 15%/20% place only.

Stitched chain carries **pending** zones across sessions until break/revisit completes (`backtest_revisit_stitched.py`).

**Funnel `bad_geometry`:** stop/target rows were found, but both entry marks failed `simulate_leg`’s strict tick bracket (stop on loss side, target on profit side per mark). Overlapping stack neighbors can cause this; track rates after stack changes.

## 7. AlgoRhythmV1 layer (on top)

| Step | Rule |
|------|------|
| Parameter slice | L20, floors 15% & 20%, break grid 5–50% |
| **Overlap `n`** | Count break tiers that list the **same** round trip |
| **Trade** | `n >= 3` |
| **Size** | `lots = min(max(n - 2, 1), 4)` |

Sparse years (2020, 2023, 2024) mean **few closed trades** that pass `n >= 3`, not necessarily few zones in MCI.

## Levers for more signals (research order)

1. **More zones in MCI** — kernel / acceptance parameters (upstream of `z_all.csv`).
2. **Lower zone floor %** — more rows pass `done >= floor` (watch noise).
3. **Lower break %** — earlier breaks; different revisit paths (not strictly more of the *same* fills).
4. **Relax AlgoRhythm gate** — e.g. `n >= 2` (historically weak) or size without skipping singles.
5. **Rolling baseline** — already L20; other lookbacks change which sessions qualify.
6. **Zone ledger** (`zone_ledger.py`) — precompute all geoms/break races to tune filters without replaying full backtest.

## Key files

| File | Role |
|------|------|
| `acceptance_zones_locator/run_clv0_all.py` | Export tape + run MCI |
| `acceptance_zones_locator/backtest_revisit.py` | Break, revisit, marks, stop/target, `pick_places` |
| `acceptance_zones_locator/backtest_revisit_stitched.py` | Multi-day chain + rolling volume grid |
| `acceptance_zones_locator/zone_ledger.py` | Threshold-free zone/break/revisit facts |
| `out/mci_clv0/sessions/<date>/z_all.csv` | Raw zone list per session |
