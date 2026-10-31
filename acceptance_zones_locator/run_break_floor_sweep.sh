#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
LOG="${LOG:-out/mci_clv0/break_floor_sweep/sweep.log}"
mkdir -p "$(dirname "$LOG")"
# One stitched tape pass for all break %% values (zone geometry shared). Resume with same command.
exec caffeinate -i .venv/bin/python3 acceptance_zones_locator/run_break_floor_sweep.py \
  --skip-existing \
  --min-legs 800 \
  "$@" 2>&1 | tee -a "$LOG"
