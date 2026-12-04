# Alpha — archived red book + live Happy Accident

## What we preserve (source of truth)

| Artifact | Path | Role |
|----------|------|------|
| **Red play (165,568 legs)** | `results/archived_red_nov13/edges.parquet` | Canonical **through_hvn** ledger (Nov 13, 2026) |
| Run meta | `results/archived_red_nov13/run_stats.json`, `sweep_progress.json` | 398 sessions, through **2026-10-30** |
| **Green ship** | `results/mirrored_from_nov13/edges.parquet` | `mirror_df(red)` — same keys, inverted |
| Mirror proof | `results/mirrored_from_nov13/mirror_stats.json` | Tick-sum negation |

Live copy on disk (same bytes as archive):

`out/mci_clv0/through_hvn/brt_L20/edges.parquet`

**Do not** treat new `run_through_hvn.py` replays as ship until they match archived red leg count and keys.

## Product definition (path B — live-first)

One pipeline on the tape; Happy Accident is a **thin layer at fill**:

1. Formation → break → **`through_hvn` FSM** → retest at HVN print.
2. **Neighbor pick** (red orientation): `stop_zone_*`, `target_zone_*` on the ladder (`neighbors=price`, `stop_target=edges`).
3. **Red brackets:** `EdgeTicks(baseLong, stopLo, stopHi, tgtLo, tgtHi)` → stop/target prices.
4. **Happy Accident at order time:**
   - `tradeLong = invert(baseLong)` (`ThroughHvnBrackets.TradeLong`).
   - `MirroredEdgeTicks`: compute red edge ticks, then `stopTick = baseTarget`, `targetTick = baseStop`.
   - Enter on retest; attach stop + target (NT: `ThroughHvnInv.cs`, `ThroughHvnBrackets.cs`).

Batch export (`--revisit through_hvn_inv`) runs red once and applies `mirror_df` on the dataframe — **bookkeeping**, not a second sim. Live must use step 4 on the **same** neighbor rows red would use.

Spec: `SPEC.md`, `frozen_red_play/MIRROR_DELTA.md`.

## What we are not doing (for now)

- Chasing full-book replay parity (path A) while live is blocked.
- Scoring `happy_accident_forward_*` replays as ship.

## Golden legs (live / bracket tests)

Sample rows from archived red + expected green (mirror) for NT, broker, and unit tests:

```bash
.venv/bin/python3 Happy_Accident/scripts/export_golden_legs.py \
  --n 40 --out Happy_Accident/results/golden_legs/golden_legs.json
```

Optional: verify each sample against green ship parquet on the same `leg_key`.

## Backup red in git

`out/` is gitignored. Archive lives under `Happy_Accident/results/archived_red_nov13/` (allowlisted in `.gitignore`).

```bash
git add Happy_Accident/results/archived_red_nov13/edges.parquet \
        Happy_Accident/results/archived_red_nov13/run_stats.json \
        Happy_Accident/ALPHA.md \
        Happy_Accident/results/golden_legs/golden_legs.json \
        Happy_Accident/scripts/export_golden_legs.py
git commit -m "Archive Nov 13 red book and golden-leg fixtures for live HA path."
```

Refresh archive from `out/mci_clv0/through_hvn/brt_L20/` if you ever re-verify a matching replay.

## Verify mirror (no replay)

```bash
.venv/bin/python3 Happy_Accident/scripts/verify_frozen_mirror.py
# uses out/.../through_hvn red if present; else point --base at archived_red_nov13
```