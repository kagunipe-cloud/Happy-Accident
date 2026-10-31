#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec caffeinate -dims .venv/bin/python3 acceptance_zones_locator/zone_ledger.py "$@"
