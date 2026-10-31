#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Full scale-out backtest + strategy compare + reports + weekly charts + master index (~1–2 h).
# Pass --break-floor-pct N (default 5). After changing break %, rerun tier study separately or use --rerun-compare.
exec caffeinate -i .venv/bin/python3 acceptance_zones_locator/publish_flowterfect_all.py --floors 5,10,15 "$@"
