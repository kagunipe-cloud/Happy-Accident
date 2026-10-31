# Flowterfect Algo 1 (frozen)

Snapshot of the **MCI CL.v.0 stitched revisit backtest** as of 2026-10-05.

## Rules (unchanged in this folder)

- Untested zone until 1h close outside `[lo, hi]`, then valid revisit re-enters.
- Excursion down → **buy** only; excursion up → **sell** only.
- Entries at 1st & 2nd business-done nodes after revisit (limit fill).
- **Stop**: nearest untested zone on the loss side (same as live `backtest_revisit.py` at freeze).
- **Target 1**: nearest untested zone on the profit side.
- Multi-session: pending revisit up to 5 sessions; open legs continue on stitched tape.
- Floors used in production run: **5%, 10%, 15%** of session `contracts`.

## Files

Copies of the scripts that produced `out/mci_clv0/backtest_revisit_stitched/` (1262 legs, all floors in one CSV).

`reference_summary_by_floor.csv` — win-rate summary from that run.

## Regenerate from this snapshot (paths relative to repo root)

```bash
cd flowterfect/algo_1
../../.venv/bin/python3 backtest_revisit_stitched.py \
  --floors 5,10,15 \
  --out ../../out/mci_clv0/backtest_revisit_stitched_algo1_replay
```

Point `--sessions-root` at `../../out/mci_clv0/sessions` if needed.

## Charts

Use repo-root `acceptance_zones_locator/plot_backtest_stitched_charts.py` against the trades CSV from this algo.
