# Structural formation cut — experimental (preserve ship)

**Ship reference (do not edit):** `Happy_Accident/frozen_code/`  
**Work copy:** this folder — implement here first, then port to `acceptance_zones_locator/` when parity passes.

## Goal

Speed append formation without losing legs the ship book would have produced:

1. Maintain **relevant highs/lows** on the stitched tape through session *t*.
2. When structure is **broken** (same family as break/outside tolerance), mark earlier tape **irrelevant for still-forming work**.
3. **`P`** = earliest print index still needed for **new / completing formation**.
4. Drop **open formation stretches** (code: `state.bin` rows) that cannot close using only tape `≥ P`.
5. Run `mci_append` (or replacement) on **`[P, today]`** only; **pending formed** zone book logic unchanged.

## Parity test (411-session book)

Pick a **fixed slice** (agree once, then freeze in script):

- Example: sessions `2019-06-01` .. `2019-12-31` (~130 sessions), `append`, `through_hvn_inv`, `roll_adjust`, neighbors `price`.
- **Baseline:** current engine, no cut (`STRUCTURAL_CUT=0`).
- **Candidate:** structural cut on (`STRUCTURAL_CUT=1`).

**Pass:** on closed legs in slice, same keys as `Happy_Accident/scripts/inv_parity_lib.py` `leg_key`:

- inner join count = baseline closed count (or documented allowlist for known junk drops)
- opposite side / mirror rules unchanged
- `pnl_ticks` identical on matched keys (0 sum pairwise)

**Also report:** wall time, `carries` / open formation count, max zone width — expect speedup, not PnL change.

## Commands (after implementation)

```bash
# Baseline slice
STRUCTURAL_CUT=0 .venv/bin/python3 acceptance_zones_locator/run_through_hvn.py \
  --revisit through_hvn_inv --formation-engine append --roll-adjust \
  --from-session 2019-06-01 --through-session 2019-12-31 \
  --out out/experiments/formation_cut/baseline

# Candidate
STRUCTURAL_CUT=1 .venv/bin/python3 acceptance_zones_locator/run_through_hvn.py \
  ... --out out/experiments/formation_cut/candidate

.venv/bin/python3 Happy_Accident/scripts/compare_formation_slice.py \
  out/experiments/formation_cut/baseline/edges.parquet \
  out/experiments/formation_cut/candidate/edges.parquet
```

## Status

- [x] Spec v1: `P` = session start print `STRUCTURAL_SESSION_LOOKBACK` (default 120); active envelope = min/max `p` on `[P, today_s1)`.
- [x] Live: `acceptance_zones_locator/structural_formation.py`, `mci_append.c` `--print-floor`, `STRUCTURAL_CUT` in runner.
- [x] Work copy synced under `experimental_formation_cut/acceptance_zones_locator/`.
- [x] Parity: `Happy_Accident/scripts/run_formation_cut_parity.sh` (default slice `2018-04-02` .. `2019-11-15`).
- [x] Slice parity **pass** (`results/formation_cut_parity/2019summer_parity.json`, `pass_strict: true`).
- [ ] Full-book spot check (optional)