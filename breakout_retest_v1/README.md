# Breakout-retest v1

A zone breaks on volume; the **first** return into it is the entry, traded with the break
(up break → buy, down break → sell). Only zones at 30%+ of L20 volume, and only when the first
return comes **7–20 sessions** after the break. 1 lot per trade, no AlgoRhythm overlap filter.
Every setting is in `policy.json`.

Frozen 2026-11-03 on sessions through 2026-10-30, on clean data:

- Sessions on real CME hours (17:00–16:00 Chicago); the earlier fixed UTC window dropped the
  last hour of every winter session.
- 2026-09-16 complete (its last 3 hours were missing from the original pull).
- Prices and zones roll-adjusted at each contract switch (shift = jump at the switch print).

## Read before trusting the numbers

- **219 trades, but only 14 entry sessions.** Trades fire in bursts: one move sweeps price back into
  a cluster of old broken zones, all on the same side. Treat it as ~14 events, not 219 independent
  trades. The top 5 sessions are 73% of P&L.
- **The 2026-09-17 → 10-30 window was already seen** before freezing (it is not out of sample for
  this version). It contains 2 events (Sep 21, Sep 22), both longs, next to the Sep 21 roll.
- **Concentration:** at 1 lot per trade one event can mean 38 same-direction positions at once
  (56 at the peak). No per-event cap is in the frozen rules.
- **Roll days:** 2 of the 14 event days are roll days (Aug 20, Sep 21). The roll shift is the
  jump at the switch print, not the exact calendar spread.

## Files

| File | What |
|------|------|
| `policy.json`, `policy.py` | Frozen settings and the trade filter |
| `backtest_trades.parquet` | Engine output (L20, 30%+ floors) the book is built from |
| `trades_taken.csv`, `monthly.csv`, `summary.json` | The book |
| `equity_drawdown.png/.html` | Equity and drawdown |
| `forward/` | Forward test output |

## Commands

```bash
.venv/bin/python3 breakout_retest_v1/build_breakout_retest_v1.py   # rebuild the book from the snapshot
.venv/bin/python3 breakout_retest_v1/forward_test.py               # after new sessions are added
```

`forward_test.py` reruns the engine with the frozen settings on every session, checks every
closed trade up to the freeze against the snapshot (drift check), then scores trades entered after
2026-10-30.
