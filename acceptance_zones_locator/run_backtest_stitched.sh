#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Zone eligibility: --floors (default 5,10,15). Break confirmation: --break-floor-pct (default 5 in Python).
.venv/bin/python3 acceptance_zones_locator/backtest_revisit_stitched.py --floors 5,10,15 "$@"
