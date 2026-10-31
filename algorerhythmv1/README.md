# AlgoRhythmV1

Named execution layer on the **LIVE-V1 parameter slice** (L20 rolling volume, zone floors **15% & 20%**, break volume **5–50%**).

## Rules

| | |
|--|--|
| **Overlap `n`** | Distinct break tiers (5,10,15,20,30,40,50) listing the same physical round trip |
| **Enter** | `n >= 3` (skip 1 and 2; **include 4+**) |
| **Size** | `lots = min(max(n - 2, 1), 4)` |

See `policy.json` and `policy.py`.

## Analysis window

Session tape is **sparse before 2025** (and **2020 / 2023 / 2024 are missing**). Primary charts use **exits in 2025–2026 only** (~87 + ~183 session days). Full sparse history: `equity_over_time_all_years.html`.

## Artifacts

| File | Purpose |
|------|---------|
| `fills_all.csv` | 219 unique fills + overlap, lots (0 if gated out) |
| `fills_traded.csv` | **2025–2026 exits** — sized trades, equity curve |
| `fills_traded_all_years.csv` | All exit years (includes sparse 2018–2022) |
| `daily_pnl_vol.csv` | Daily sized PnL + CL session range / MA20 |
| `session_volatility.csv` | Per-session range & close-to-close \|Δ\| (ticks) |
| `equity_over_time.html` / `.png` | **2025–2026** equity + vol |
| `equity_over_time_all_years.html` | Full tape (reference) |
| `equity_exit_events.csv` | Cumulative PnL by distinct exit timestamp |
| `ZONE_IDENTIFICATION.md` | How `z_all` → floors → break/revisit → trades |
| `summary.json` | Totals, date range, max drawdown |

## Regenerate

```bash
.venv/bin/python3 algorerhythmv1/build_algorerhythmv1.py
```

Volatility overlay is a **tape proxy** (session high−low range), not VIX. Add external series by merging on `exit_date` in `daily_pnl_vol.csv`.

## `rolling_volume_sweep` (L20)

Same book as always: zone floor **n%** for entry **and** stop/T1 stack (5↔5, 15↔15, …). Stitched runs use **cross-session ladder** (`origin` → `trade_session`).

| | Path |
|--|------|
| Trades | `out/mci_clv0/rolling_volume_sweep/trades.parquet` |
| Heatmap | `.../lookback_20/heatmap_full_grid.html` |

Re-run after code changes: `acceptance_zones_locator/run_rolling_volume_sweep.py --lookbacks 20` (default `--out` and `stack-floor-offset 0`). Archive dirs `rolling_volume_sweep_stack5/` etc. were offset experiments only.
