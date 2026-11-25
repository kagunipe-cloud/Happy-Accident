# Frozen artifacts — Happy Accident

**Happy Accident is frozen as a product** (logic + ship book + parity checks).  
Naming: [NAMING.md](NAMING.md).

## Ship Happy Accident (canonical full book)

| Artifact | Path | Role |
|----------|------|------|
| **Trade book** | `Happy_Accident/results/mirrored_from_nov13/edges.parquet` | **165,568** closed legs — green heatmap / ship expectancy |
| Stats | `Happy_Accident/results/mirrored_from_nov13/mirror_stats.json` | Row count + checksums from flip |
| Recreate from red | `Happy_Accident/scripts/mirror_base_book.py` | `mirror_df` on archived red parquet (no zone-book replay) |
| Verify | `Happy_Accident/scripts/verify_frozen_mirror.py` | Flip matches archived red |

**Red reference only** (jig): `out/mci_clv0/through_hvn/brt_L20/edges.parquet` (same leg keys, pre-mirror).

Formation for any **new** full replay: `--formation-engine append` + **`STRUCTURAL_CUT=1`** for warm-up/Ninja (see `NAMING.md`). Ship parity vs no-cut: `results/formation_cut_parity/2019summer_parity.json`.

## Frozen **Happy Accident code** (canonical green — what you asked for)

| Path | Frozen |
|------|--------|
| **`Happy_Accident/frozen_code/`** | **Ship source snapshot:** `mirror_leg`, runner, FSM, `zone_book`, sim, NT `.cs`, `SPEC.md` — see `MANIFEST.json` |
| | Verify: `Happy_Accident/scripts/verify_frozen_happy_accident_code.py` |
| | Refresh: `Happy_Accident/scripts/freeze_happy_accident_code.py` |

**Red jig code only:** `Happy_Accident/frozen_red_play/` (not the product).

Live tree and `frozen_code/` should match until you intentionally re-freeze after a ship change.

**Formation cut (ship ops):** `acceptance_zones_locator/structural_formation.py`, `mci_append.c` (`--print-floor`), env `STRUCTURAL_CUT` / `STRUCTURAL_SESSION_LOOKBACK` (default 120). In `frozen_code/` after freeze.

**Experimental archive:** `Happy_Accident/experimental_formation_cut/` — prior work copy; logic lives in live tree + `frozen_code/`.

## Parity evidence (frozen reports)

| Report | Path |
|--------|------|
| 30-session append mirror | `Happy_Accident/results/mirror_rewrite_30/mirror_report.json` |
| 30-session (copy) | `Happy_Accident/frozen_red_play/mirror_rewrite_30_report.json` |
| Ship confirmation | `Happy_Accident/SHIP.md` (2026-11-18) |

## Exploratory snapshot (not ship)

`Happy_Accident/frozen_green_forward/` — **fast** formation forward (Jun–Nov 2026).  
Labeled experimental in README there; **not** a substitute for append Happy Accident forward.

## Git vs disk (don’t lose the book)

| Tracked in git (typical) | On disk — **back up** |
|--------------------------|------------------------|
| **`frozen_code/`** (ship sources + `MANIFEST.json`), `SHIP.md`, `FROZEN.md`, `NAMING.md`, `mirror_stats.json` | **`results/mirrored_from_nov13/edges.parquet`** (~6 MB) |
| | `out/mci_clv0/through_hvn/brt_L20/edges.parquet` (red reference, larger) |
| | `frozen_green_forward/*.parquet` |

Parquet books are **not** always committed. To avoid loss:

1. Keep a copy of `Happy_Accident/results/mirrored_from_nov13/` (Time Machine, remote, or commit the parquet).
2. Or retain red reference + re-run `mirror_base_book.py` (bit-identical Happy Accident if red file unchanged).

```bash
.venv/bin/python3 Happy_Accident/scripts/mirror_base_book.py
.venv/bin/python3 Happy_Accident/scripts/verify_frozen_mirror.py
```