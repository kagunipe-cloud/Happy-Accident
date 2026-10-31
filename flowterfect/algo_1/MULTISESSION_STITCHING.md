# Multi-session stitching (planned)

## Problem

Today `backtest_revisit.py` is **one calendar session per run**:

- Tape, hourly bars, and `z_all.csv` stop at `len(p)` for that day.
- A zone that gets its first 1h close-outside **on Monday** but its first valid **revisit on Tuesday** is **not** a trade in the current backtest.

That matches the user scenario: zone built Monday, still untested at Monday close, tested Tuesday → **should** count once stitching exists.

## Target behavior

1. **Ordered session chain** (calendar days with data, same instrument).
2. **Carry forward** zones that are still **untested** at session end:
   - Have had first 1h close outside `[lo, hi]` (excursion recorded), **or** carry earlier if we also want “no excursion yet” (TBD).
   - No valid paired revisit yet (`buy`+down or `sell`+up).
3. **Continue** on the next session’s tape with:
   - Concatenated print index (session boundary markers).
   - **Hourly bars from UTC timestamps** across the gap (overnight / weekend gap = no prints, hours still advance).
4. **Stack / stop / target**: neighbors from the **origin session’s** place stack at revisit time, or re-resolve on combined stack (TBD — prefer origin stack for v1).
5. **Entries**: still origin zone `mark_1` / `mark_2`; fills only **after** revisit on the stitched timeline.
6. **Open legs**: filled but no stop/target by session close → continue on stitched tape (up to 5 sessions), same as pending revisit carry.
7. **Attribution**: `origin_session`, `trade_session` (session where revisit/fill occurs), `stitched=true`.

## Non-goals (v1)

- Re-building zones from volume on Tuesday that overlap Monday’s band (new `z_all` rows) — those stay separate unless merged by existing place logic.
- Globex vs RTH session ID changes beyond consecutive `sessions/` folders.

## Phase 0 audit (floor 10%, 366 sessions)

Places after `pick_places` and floor filter:

| Bucket | Count |
|--------|------:|
| Same-day valid paired revisit | 956 |
| No 1h excursion before session end | 1,837 |
| Excursion but **no** revisit by session close | **4,591** ← stitching candidates |

Single-day backtest only sees the first row; most excursion setups never revisit the same day.

## Implementation phases

| Phase | Deliverable |
|-------|-------------|
| **0** | Audit: count places with excursion same-day but no revisit by close (see one-off script in chat). |
| **1** | `stitch_chain.py`: load N consecutive sessions → `p`, `session_i0[]`, combined hourly from `trades.csv` timestamps. |
| **2** | `PendingZone` queue at each boundary; continue `first_valid_revisit` on tail. |
| **3** | `backtest_revisit_stitched.py`: same rules as fixed single-day sim + reporting columns. |
| **4** | Charts: show ◆ on correct day/subplot, optional vertical “session open” lines. |

## Files to touch

- New: `stitch_chain.py`, `backtest_revisit_stitched.py`
- Extend: `export_backtest_report.py`, `plot_backtest_trades.py`
- Rules source of truth: `backtest_revisit.py` (import shared helpers, don’t fork logic)
