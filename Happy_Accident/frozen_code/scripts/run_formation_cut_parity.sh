#!/usr/bin/env bash
# Baseline vs STRUCTURAL_CUT on the same session slice (Happy Accident / append).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="${ROOT}/.venv/bin/python3"
RUN="${ROOT}/acceptance_zones_locator/run_through_hvn.py"
# Warm from book start so pending/edges exist; compare closed legs through THRU.
FROM="${FROM_SESSION:-2018-04-02}"
THRU="${THROUGH_SESSION:-2019-11-15}"
TAG="${TAG:-2019summer}"
BASE="${ROOT}/out/experiments/formation_cut/${TAG}/baseline"
CAND="${ROOT}/out/experiments/formation_cut/${TAG}/candidate"

mkdir -p "$BASE" "$CAND"
echo "Slice ${FROM} .. ${THRU} (each leg uses OUT/_stitch_mci_work)"

if [[ "${SKIP_BASELINE:-0}" != "1" ]]; then
  cc -O2 -o "${ROOT}/acceptance_zones_locator/mci_append" "${ROOT}/acceptance_zones_locator/mci_append.c"
  ( export STRUCTURAL_CUT=0
    "$PY" -u "$RUN" --revisit through_hvn_inv --formation-engine append --roll-adjust \
      --neighbors price --from-session "$FROM" --through-session "$THRU" --out "$BASE"
  )
else
  echo "SKIP_BASELINE=1 (reusing $BASE/edges.parquet)"
fi

( export STRUCTURAL_CUT=1 STRUCTURAL_SESSION_LOOKBACK="${STRUCTURAL_SESSION_LOOKBACK:-120}"
  "$PY" -u "$RUN" --revisit through_hvn_inv --formation-engine append --roll-adjust \
    --neighbors price --from-session "$FROM" --through-session "$THRU" --out "$CAND"
)

"$PY" "${ROOT}/Happy_Accident/scripts/compare_formation_slice.py" \
  "$BASE/edges.parquet" "$CAND/edges.parquet"