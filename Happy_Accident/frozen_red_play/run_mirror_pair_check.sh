#!/usr/bin/env bash
# Same replay: through_hvn then through_hvn_inv; mirror_check parity.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
N="${1:-30}"
OUT="$ROOT/Happy_Accident/results/frozen_pair_${N}"
PY="$ROOT/.venv/bin/python3"
mkdir -p "$OUT"
export PYTHONUNBUFFERED=1
"$PY" -u "$ROOT/Happy_Accident/scripts/mirror_check.py" --max-sessions "$N" --out "$OUT"