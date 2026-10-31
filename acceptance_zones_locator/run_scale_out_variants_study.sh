#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec caffeinate -i .venv/bin/python3 acceptance_zones_locator/run_scale_out_variants_study.py --floors 5,10,15 "$@"
