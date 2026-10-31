# CL order-flow replay — run it locally

Stdlib Python only. Needs `python3`, `unzip`, and the `zstd` binary
(`brew install zstd`; the `zstandard` module is used instead if you have it).

    ./run_all.sh ~/Downloads/2022-03_CLv0_continuous.zip out_2022_03
    ./run_all.sh ~/Downloads/4-18_11-19_2-21.zip        out_older

Roughly 40 seconds per session here, so a month is 15 minutes and all five
about an hour and a half. Nothing is extracted — each day file is streamed out
of the zip with `unzip -p` and deleted after. Peak disk is one day file.

Re-running is safe. Any date already written is skipped, so an interrupt costs
at most one session.

## Check it before trusting it

    python3 verify.py /path/to/algo-task/Inputs/mbo.csv

Must print `MATCH`. That window is the shipped task slice and its counters are
known exactly: **34,946 contracts, accumulation −237, absorption −163.** If it
doesn't match, something in the environment differs and nothing downstream is
worth reading.

## Output

One CSV per CME trade date, plus a pooled `MONTH.csv`. Sessions under 100k
contracts are excluded from the pooled file — those are an expiring contract or
a truncated pull, and they can't support a 10,000-lot hold.

    session, instrument, bucket_start_contracts, mid,
    accumulation, absorption, absorption_norm, implied

A trade date runs 22:00 UTC on D-1 to 21:00 UTC on D, so it straddles two day
files. The contract is detected from the session's own volume rather than
declared, which handles the roll in a `CL.v.0` continuous pull.

## What the two new columns are

`absorption` is the original count: volume traded at a level minus the depth
displayed when it was first traded. It is **not comparable across regimes**,
because the depth it subtracts collapsed when the micro contract launched —
median touch depth ran 22–32 lots before July 2021 and 1–4 after. The same
formula means "someone absorbed real size" in 2018 and "a trade happened" in
2022.

`absorption_norm` divides each visit's contribution by the **displayed book
depth on the passive side at the moment the visit opened**, so it measures
absorption relative to the liquidity actually standing there. Instantaneous
book state, no smoothing span, no free parameter. Set `Runner.book_levels` to
N to use only the N levels nearest the touch instead of the whole ladder.

`implied` is signed volume from visits that opened with **no displayed depth at
all**. Measured on 2022-03-10: 98.3% of those fills have no matching `F` record
at that price, so there was no resting outright order — the liquidity was
implied from the calendar spread book. That is not passive absorption, so it is
excluded from `absorption_norm` and counted here instead. It is 3.8% of visits
and was carrying **66% of the net signed absorption**.

## Known gotchas

- Background processes and long runs are fine locally; the 175-second cap that
  shaped the batching here is an artifact of the sandbox, not the code.
- `Book.touch()` is O(levels) and is the hot path. `visitstream.py` (not
  included here) avoids recomputing it when the affected price can't move the
  best — worth porting if you extend this.
- Day files carry an `R` reset plus a book snapshot at the head, so each is
  self-contained and files tile by UTC day with no overlap.
