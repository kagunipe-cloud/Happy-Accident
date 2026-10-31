#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
LOG="${LOG:-out/mci_clv0/rolling_volume_sweep/sweep.log}"
mkdir -p "$(dirname "$LOG")"
exec caffeinate -i .venv/bin/python3 acceptance_zones_locator/run_rolling_volume_sweep.py \
  --skip-existing "$@" 2>&1 | tee -a "$LOG"
