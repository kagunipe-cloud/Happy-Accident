# Naming — Happy Accident vs red

## Product (what we trade)

| Say this | Means |
|----------|--------|
| **Happy Accident** | Opposite side + swapped stop/target at the through-HVN retest. Live: `ninjatrader/ThroughHvnInv.cs`. |
| **Happy Accident book** | Green trade ledger (`edges.parquet`): full expectancy / heatmap / ship stats. |
| **Canonical replay** | `run_through_hvn.py` with `--revisit through_hvn_inv` and **`--formation-engine append`**. |
| **Warm-up / forward formation** | Same + **`STRUCTURAL_CUT=1`** (default in `run_forward_green.sh`). Same legs as cut=0; drops irrelevant open formation only. |

CLI flag `through_hvn_inv` and folder names may still say `inv` / `green`; treat them as **Happy Accident** in docs and discussion.

## Implementation (how batch got there)

| Say this | Means |
|----------|--------|
| **through_hvn** / **red** | Original through-HVN play. Used for discovery parity and the archived red reference book. |
| **Mirror at export** | Runner executes `through_hvn`, then `scripts/mirror_leg.mirror_df` → Happy Accident rows. Same legs, inverted side/brackets/PnL. |
| **`frozen_code/`** | Frozen **Happy Accident** ship **source** (canonical green). This is the product code snapshot. |
| **frozen_red_play/** | Frozen **red** runner + FSM snapshot (Nov 13 era). Jig only — not the traded product. |

Batch Happy Accident is **not** “run red and hope.” Export mirror is equivalent to deciding Happy Accident side/brackets on the tape (see `mirror_check.py`, `SHIP.md`).

## Experiments (not canonical ship)

| Label | Meaning |
|-------|---------|
| `formation-engine fast` | Rolling 2-session formation; **do not** compare to full-book Happy Accident. |
| `frozen_green_forward/` | Snapshot of one **fast** forward run (2026-11-21). Exploratory OOS, not ship parity. |

Canonical forward must use **`append`** + **`STRUCTURAL_CUT=1`** for Ninja-scale warm-up (see `scripts/run_happy_accident_forward.sh`, `scripts/run_forward_green.sh`). Set `STRUCTURAL_CUT=0` only to match legacy append byte-for-byte.

Parity evidence: `Happy_Accident/results/formation_cut_parity/2019summer_parity.json` (`pass_strict: true`).