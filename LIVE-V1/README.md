# LIVE-V1 — rolling revisit book (tradeable volume)

## Scope

Stitched CL backtest, **single** exit (T1, two entry marks), **rolling prior** volume baseline.

| Parameter | Value |
|-----------|--------|
| Volume basis | `rolling_prior` |
| Lookback | **20** sessions (mean prior-day contracts) |
| Zone floors (bdf) | **15%** and **20%** only |
| Break volume (bvf) | **5% through 50%** (grid steps: 5,10,15,20,30,40,50 — no 0% run in sweep) |
| Sessions | 366 (`out/mci_clv0/sessions`) |
| Strategy | `single` |
| Stops / targets | Next untested zone on loss / profit side of stack (see `acceptance_zones_locator/backtest_revisit.py`) |

Heatmap / `trades_live_v1.parquet` lane rows can repeat the **same physical fill** across break-% cells (same entry/exit). **Live PnL uses one round trip per fill**, not lane-sum.

## Execution policy (LIVE-V1)

Count **break overlap** `n`: how many sweep break tiers (5, 10, 15, 20, 30, 40, 50) list the **same** round trip on that zone floor.

| Rule | Value |
|------|--------|
| **Enter** | `n >= 3` only (skip `n = 1` and `n = 2`; include `n = 4+`) |
| **Size** | `lots = min(max(n - 2, 1), 4)` → 3→1, 4→2, 5→3, 6→4, 7→4 contracts |
| Zone floors | Still **15%** or **20%** separately (different zone books) |

Backtest on this slice (L20, break ≤ 50%): **135** fills, **408** lots, **+10,038** sized ticks (~24.6 ticks/lot). See `summary_stats.json` → `execution_policy` and `fills_unique_overlap.csv`.

Named algo package (equity over time + vol overlay): **`../algorerhythmv1/`** → `equity_over_time.html`.

## Source artifacts

- Trades: `out/mci_clv0/rolling_volume_sweep/trades.parquet` (filter `lookback==20`, floors 15/20, break 5–50). **Oct 2026+** book uses cross-session stop/target ladder; re-run full sweep after ladder fixes.
- Heatmap (L20): `out/mci_clv0/rolling_volume_sweep/lookback_20/heatmap_full_grid.html` — other lookbacks under `lookback_{5,10,30,60}/`
- Rectangle grid: `out/mci_clv0/rolling_volume_sweep/lookback_20/compare_by_zone_floor_full.csv`

## Book summary (rectangle)

| Metric | Value |
|--------|------:|
| Closed legs | 844 |
| Wins / losses | 647 / 197 |
| Win rate | 76.7% |
| **Total PnL** | **+11,093 ticks** |

### PnL (ticks)

| | Mean | Min | Max |
|--|-----:|----:|----:|
| All closed | +13.1 | −269 | +283 |
| Winners | +42.7 | +1 | +283 |
| Losers | −83.8 | −269 | −4 |

### Hold time (minutes, entry print → exit print on stitched tape)

| | Mean | Min | Max |
|--|-----:|----:|----:|
| All closed | 417 | 0 | 5,393 (~3.7 d) |
| Winners | 479 | 0 | 5,393 |
| Losers | 215 | 0.01 | 2,949 (~2.0 d) |

### Notable extremes

- **Biggest winner:** +283 t — 2026-08-04, zf15 bv10, buy 77.50→80.33, ~3.7 d  
- **Biggest loser:** −269 t — 2022-03-03, zf15 bv5, buy 110.50→107.81  
- **Smallest winner:** +1 t — 2026-02-06, zf15 bv10  
- **Smallest loser:** −4 t — 2026-09-10, zf15 bv10  

## Files in this folder

- `README.md` — this spec  
- `config.json` — machine-readable filters  
- `trades_live_v1.parquet` — filtered closed/open legs for the book  
- `fills_unique_overlap.csv` — one row per physical fill + `break_overlap`, `lots`, sized PnL  
- `summary_stats.json` — aggregates above  
- `winner_pnl_distribution.csv` — histogram bins of winner tick PnL  
- `winner_pnl_histogram.html` — **unique** physical wins only (deduped across lanes); tick **PnL**, not absorption heat  
- `winner_business_done_distribution.csv` — zone `business_done` on winners  

## Regenerate

```bash
.venv/bin/python3 LIVE-V1/build_live_v1.py
```
