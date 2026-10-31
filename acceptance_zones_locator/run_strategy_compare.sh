#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Tiers 1–4 (2 marks each) + scale-out 4 lots. Reuses target_tier_study/*.csv when present.
exec .venv/bin/python3 acceptance_zones_locator/run_strategy_compare.py --floors 5,10,15 "$@"
