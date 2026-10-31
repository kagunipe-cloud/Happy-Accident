#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
.venv/bin/python3 acceptance_zones_locator/backtest_revisit_stitched.py --floors 5,10,15 "$@"
