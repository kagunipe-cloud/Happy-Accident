#!/bin/bash
# Local-only: replay Aug 2026 all-outrights batch + visit stream (no Databento calls).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MBO="$ROOT/data/raw/cl/months/2026-08_all-outrights_et/batch/mbo/GLBX-20260902-WU3R35RCK3"
OUT="$ROOT/out/cl_2026_08"
VISITS="$ROOT/out/visits_2026_08.csv"

mkdir -p "$OUT"
echo "replay -> $OUT"
"$ROOT/cl_pipeline/run_all.sh" "$MBO" "$OUT"
echo "visits -> $VISITS"
rm -f "$VISITS"
"$ROOT/cl_pipeline/run_visits.sh" "$MBO" "$VISITS" --slim
echo "setup mo/"
"$ROOT/.venv/bin/python" "$ROOT/research/defensive_share/setup_mo.py"
echo "done"
