#!/usr/bin/env bash
# Happy Accident — reproduce flip heatmap and/or through_hvn_inv book.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python3"
HA="$ROOT/Happy_Accident"
SLICE_SESSIONS="${SLICE_SESSIONS:-30}"

BASE_PARQUET="$ROOT/out/mci_clv0/through_hvn/brt_L20/edges.parquet"
HEATMAP="$HA/scripts/heatmap_zone_break.py"
RUN="$ROOT/acceptance_zones_locator/run_through_hvn.py"

cmd="${1:-slice}"

flip_only() {
  mkdir -p "$HA/results/full_book_spreadsheet_flip"
  cp -f "$BASE_PARQUET" "$HA/results/full_book_spreadsheet_flip/edges_through_hvn.parquet" 2>/dev/null || true
  "$PY" "$HEATMAP" "$BASE_PARQUET" --flip-pnl \
    --out "$HA/results/full_book_spreadsheet_flip/heatmap_zone_x_break_flipped.json"
  cp -f "$ROOT/out/mci_clv0/through_hvn/brt_L20/heatmap_zone_x_break.json" \
    "$HA/results/full_book_spreadsheet_flip/heatmap_zone_x_break_original.json" 2>/dev/null || true
  echo "flip-only done -> $HA/results/full_book_spreadsheet_flip/"
}

run_slice() {
  OUT="$HA/results/slice_${SLICE_SESSIONS}"
  mkdir -p "$OUT"
  "$PY" -u "$RUN" --revisit through_hvn_inv --neighbors price --roll-adjust --max-sessions "$SLICE_SESSIONS" --out "$OUT"
  "$PY" "$HEATMAP" "$OUT/edges.parquet" --out "$OUT/heatmap_zone_x_break.json"
  if [[ -f "$BASE_PARQUET" ]]; then
    "$PY" "$HA/scripts/verify_inv_parity.py" \
      --base "$BASE_PARQUET" --inv "$OUT/edges.parquet" --max-sessions "$SLICE_SESSIONS" || true
  fi
  echo "slice done -> $OUT/"
}

run_full() {
  OUT="$HA/results/full_book_through_hvn_inv"
  mkdir -p "$OUT"
  caffeinate -i "$PY" -u "$RUN" --revisit through_hvn_inv --neighbors price --roll-adjust --out "$OUT"
  "$PY" "$HEATMAP" "$OUT/edges.parquet" --out "$OUT/heatmap_zone_x_break.json"
}

parity_stretch() {
  STRETCH="$HA/scripts/stretch_parity.py"
  STRETCHES="${STRETCHES:-2}"
  STRETCH_LEN="${STRETCH_LEN:-12}"
  MAX_PREFIX="${MAX_PREFIX:-40}"
  SEED="${SEED:-7}"
  "$PY" -u "$STRETCH" --run --stretches "$STRETCHES" --stretch-len "$STRETCH_LEN" --max-prefix "$MAX_PREFIX" --seed "$SEED" \
    --out-root "$HA/results/stretch_parity"
  echo "parity-stretch done -> $HA/results/stretch_parity/"
}

parity_sample() {
  SAMPLE="$HA/scripts/sample_inv_parity.py"
  PICK="${PICK:-8}"
  MAX_PREFIX="${MAX_PREFIX:-18}"
  SEED="${SEED:-42}"
  "$PY" -u "$SAMPLE" --run --pick "$PICK" --max-prefix "$MAX_PREFIX" --seed "$SEED" \
    --out "$HA/results/parity_sample"
  echo "parity-sample done -> $HA/results/parity_sample/"
}

case "$cmd" in
  flip-only) flip_only ;;
  slice) flip_only; run_slice ;;
  full) run_full ;;
  parity-sample) parity_sample ;;
  parity-stretch) parity_stretch ;;
  *)
    echo "usage: $0 {flip-only|slice|full|parity-sample|parity-stretch}"
    exit 1
    ;;
esac