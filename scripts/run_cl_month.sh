#!/bin/bash
# Replay + visit stream for one CL.v.0 batch month.
#   ./scripts/run_cl_month.sh 2022-08
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MONTH="${1:?usage: run_cl_month.sh YYYY-MM}"
SLUG="${MONTH}_CLv0_continuous"
BATCH="$ROOT/data/raw/cl/months/${SLUG}/batch"
ZIP="$ROOT/data/raw/cl/months/${SLUG}.zip"
OUT="$ROOT/out/cl_${MONTH//-/_}"
VISITS="$ROOT/out/visits_${MONTH//-/_}.csv"

if [[ ! -d "$BATCH/mbo" ]]; then
  echo "missing batch download: $BATCH/mbo" >&2
  exit 1
fi

# Flat zip of mbo day files (replay.py streams via unzip -p)
if [[ ! -f "$ZIP" ]]; then
  echo "packing $ZIP ..."
  MBO_DIR="$(find "$BATCH/mbo" -mindepth 1 -maxdepth 1 -type d | head -1)"
  (cd "$MBO_DIR" && zip -r "$ZIP" glbx-mdp3-*.mbo.dbn.zst)
fi

mkdir -p "$OUT"
echo "replay -> $OUT"
"$ROOT/cl_pipeline/run_all.sh" "$ZIP" "$OUT"

echo "visits -> $VISITS"
rm -f "$VISITS"
"$ROOT/cl_pipeline/run_visits.sh" "$ZIP" "$VISITS" --slim

echo "done: $OUT/MONTH.csv  $VISITS"
