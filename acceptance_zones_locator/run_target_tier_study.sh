#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Full MCI stitched run × target tiers 1–4 (stops unchanged). ~4× single backtest time.
exec .venv/bin/python3 acceptance_zones_locator/run_target_tier_study.py --floors 5,10,15 "$@"
