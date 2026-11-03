# AlgoRhythmV2

AlgoRhythmV1's policy (L20 rolling volume, zone floors 15/20%, break grid 5–50%, break-overlap
gate n ≥ 3, lots = min(max(n − 2, 1), 4)) on the **zone_book** engine, plus a per-floor carry rule:
zones below 30% may be entered up to 6 sessions after their break; 30%+ zones never expire.

Frozen 2026-10-31 on sessions through 2026-09-16. Parameters: `policy.json`.

**Data changed after this freeze (2026-11-02/03):** winter sessions were rebuilt on real CME hours
and 2026-09-16 was completed, so `forward_test.py` will now report drift against this snapshot.
The pre-fix sessions are kept in `out/mci_clv0/sessions_backup_pre_cme_hours/` and
`out/mci_clv0/sessions_backup_pre_0916_fill/`. V2 also runs on unadjusted prices across contract
rolls. Superseded for forward testing by `breakout_retest_v1/`.

## Engine (`acceptance_zones_locator/zone_book.py`)

- One live book of untested bands per (lookback, zone floor). It supplies both entries and the
  stop/target ladder (every still-untested band from any earlier session; a band counts once formed).
- Break and revisit are tracked incrementally on each new session's prints.
- Every trade records `carry_age` (sessions from break to revisit) and `break_session`, so carry
  rules are filters on the output, not reruns.
- No band, pending break or open position crosses a calendar hole in the data (> 5 days).
- Verified trade-for-trade against a from-scratch reference (`ReferenceZoneBook`).

## Files

| File | What |
|------|------|
| `backtest_trades.parquet` | Frozen full sweep (all lookbacks × floors × breaks) the backtest was built from |
| `backtest_heatmaps/` | L20 PNGs plus interactive heatmaps for every lookback |
| `fills_traded.csv`, `equity_over_time.*`, `summary.json` | 2025–26 sized book |
| `fills_traded_all_years.csv`, `equity_over_time_all_years.*` | All tape years |
| `forward/` | Forward test output |

## Commands

```bash
# Rebuild the backtest book from the frozen snapshot
.venv/bin/python3 algorerhythmv2/build_algorerhythmv2.py

# Forward test: after new sessions land in out/mci_clv0/sessions
.venv/bin/python3 algorerhythmv2/forward_test.py
```

`forward_test.py` reruns the engine on every session, checks that pre-freeze trades still match
the snapshot exactly (drift check), then scores only trades entered after the freeze date.
