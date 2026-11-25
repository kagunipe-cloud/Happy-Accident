# Frozen red play (Nov 13 `brt_L20`) — mirror jig

**Not Happy Accident.** This folder is the frozen **red** (`through_hvn`) play used to build and verify the ship book.

**Happy Accident (product):** `Happy_Accident/results/mirrored_from_nov13/edges.parquet` — see `../FROZEN.md`.

**Canonical red book (do not re-derive for flip):**  
`out/mci_clv0/through_hvn/brt_L20/edges.parquet` — 165,568 legs, `run_stats.json`.

**Snapshot** in this folder: `through_hvn.py`, `run_through_hvn.py` (copied at freeze).  
Live runners live in `acceptance_zones_locator/`; use the CLI below.

## Red play (unchanged)

```bash
.venv/bin/python3 acceptance_zones_locator/run_through_hvn.py \
  --revisit through_hvn \
  --neighbors price \
  --roll-adjust \
  --formation-engine append \
  --out out/mci_clv0/through_hvn/brt_L20
```

## Happy Accident = red play + **only** these deltas

See [MIRROR_DELTA.md](MIRROR_DELTA.md). Same command with `--revisit through_hvn_inv` (Happy Accident export).

Formation, breaks, zones, FSM, neighbor **pick**, through-fill — **identical**.

## Prove mirror on the **frozen red book**

No zone-book replay required:

```bash
.venv/bin/python3 Happy_Accident/scripts/mirror_base_book.py
.venv/bin/python3 Happy_Accident/scripts/verify_frozen_mirror.py
```

## Prove mirror on **engine** (same replay, both modes)

```bash
Happy_Accident/frozen_red_play/run_mirror_pair_check.sh 30
```

Requires `legs_attempted` base = inv and `mirror_check` parity.