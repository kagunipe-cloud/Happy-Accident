# Happy Accident

**Product name:** *Happy Accident* — the program we trade (opposite side, swapped stop/target at the through-HVN retest).

**Code names:** CLI `--revisit through_hvn_inv`; batch uses red engine + `mirror_leg.mirror_df` at export.  
Red `through_hvn` is the parity jig, not the product — [NAMING.md](NAMING.md).  
Frozen **ship code:** [frozen_code/](frozen_code/) (canonical green — run `scripts/verify_frozen_happy_accident_code.py`).  
Ship book and backups: [FROZEN.md](FROZEN.md).

**Hypothesis:** `through_hvn` systematic sign error — trade the **inverted side** at the same
through-both-ways → formation-HVN retest trigger.

**Full book flip of the archived red cells run (same 165,568 legs):**

```bash
.venv/bin/python3 Happy_Accident/scripts/mirror_base_book.py
# → Happy_Accident/results/mirrored_from_nov13/edges.parquet
```

Opposite `side`, swapped `stop_px`/`target_px`, `pnl_ticks = −pnl_ticks`, win↔loss.

## What’s in here

| Path | Purpose |
|------|---------|
| `SPEC.md` | Entry FSM + inverted side rules (Python = NinjaTrader) |
| `reproduce.sh` | Book slice, heatmap, parity check |
| `scripts/heatmap_zone_break.py` | Zone floor × break % E / PF grid |
| `scripts/verify_inv_parity.py` | `through_hvn_inv` PnL ≈ −`through_hvn` on same legs |
| `scripts/sample_inv_parity.py` | Random entry sessions + short prefix inv run vs full base book |
| `scripts/mirror_check.py` | Same-prefix base + inv, exact tick mirror (`--unit-only` = fast sim test) |
| `ninjatrader/ThroughHvnInv.cs` | NT8 forward test — mirror side + edges, through-fill |
| `ninjatrader/ThroughHvnBrackets.cs` | Edge tick math (share with NT compile) |
| `ninjatrader/README.md` | Wiring + checklist before live |
| `results/` | Artifacts from runs (see below) |

## Prerequisites

- Repo root venv: `.venv/bin/python3`
- MCI sessions: `out/mci_clv0/sessions/`
- **Reference (already run):** `out/mci_clv0/through_hvn/brt_L20/edges.parquet`

## View heatmap (interactive)

Open in a browser:

`Happy_Accident/view_heatmap.html`

- Toolbar switches **E, PF, big/med winner, big/med loser, big/med heat**
- Click a cell for full detail (`n`, all six stats)
- **Heat** = initial stop risk `|entry − stop|` in $ (CL $10/tick)

Data: `results/full_book_spreadsheet_flip/heatmap_zone_x_break_flipped.json`

## Reproduce spreadsheet flip (no engine)

```bash
./Happy_Accident/reproduce.sh flip-only
```

Writes `results/full_book_spreadsheet_flip/heatmap_zone_x_break_flipped.json`.

## Run official `through_hvn_inv` (engine)

Random sample parity (uses full `through_hvn` book as base; runs inv on a short prefix only):

```bash
./Happy_Accident/reproduce.sh parity-sample
# knobs: PICK=8 MAX_PREFIX=18 SEED=42
```

Short slice (default 30 sessions):

```bash
./Happy_Accident/reproduce.sh slice
```

Full book (many hours):

```bash
./Happy_Accident/reproduce.sh full
```

## Engine code (repo)

- FSM: `acceptance_zones_locator/through_hvn.py`
- Book: `acceptance_zones_locator/zone_book.py` (`revisit=through_hvn_inv` flips `is_long`)
- Runner: `acceptance_zones_locator/run_through_hvn.py --revisit through_hvn_inv`

## NinjaTrader

Copy `ninjatrader/ThroughHvnInv.cs` into  
`Documents/NinjaTrader 8/bin/Custom/Strategies/`, compile in NT8.

Wire zone `lo/hi`, formation HVN, and ladder stop/target to match your live MCI feed or manual zones.

## Notes

- Heatmap cell **`e`** is **$/closed leg** (expectancy), not total $ (`e × n` = bucket total).
- Formation HVN = `geo_marks` at zone register (not post-formation window).
- HVN window A/B: optional; ship inverted side first.