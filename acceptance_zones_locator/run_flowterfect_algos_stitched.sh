#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
LOG="${LOG:-out/mci_clv0/flowterfect_algos/run.log}"
mkdir -p "$(dirname "$LOG")"
exec caffeinate -dims .venv/bin/python3 acceptance_zones_locator/run_flowterfect_algos_stitched.py \
  --floors "${FLOORS:-5,10,15,20,30,40,50,60,70,80,90,100}" \
  --break-floor-pct "${BREAK_PCT:-40}" \
  --volume-basis "${VOLUME_BASIS:-rolling_prior}" \
  --rolling-lookback "${LOOKBACK:-20}" \
  "$@" 2>&1 | tee -a "$LOG"
