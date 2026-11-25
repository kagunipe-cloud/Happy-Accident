#!/bin/bash
# through_hvn forward: ~2mo warm-up (Sep–Oct) then Nov entries; no 2018 replay.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${ROOT}/.venv/bin/python"
WARM_FROM="${WARM_FROM:-2026-09-01}"
THROUGH="${THROUGH:-2026-11-18}"
FREEZE="${FREEZE:-2026-10-30}"
OUT="${OUT:-${ROOT}/out/mci_clv0/through_hvn_fwd_2026-11-18/warm_sep_brt_L20}"
LOG="${OUT}/run.log"
mkdir -p "${OUT}"

echo "warm-up from ${WARM_FROM} through ${THROUGH}  (score forward: entry_session > ${FREEZE})"
PYTHONUNBUFFERED=1 "${PY}" "${ROOT}/acceptance_zones_locator/run_through_hvn.py" \
  --roll-adjust --formation-engine fast \
  --from-session "${WARM_FROM}" --through-session "${THROUGH}" \
  --out "${OUT}" 2>&1 | tee "${LOG}"

"${PY}" "${ROOT}/scripts/forward_through_hvn_report.py" \
  --parquet "${OUT}/edges.parquet" \
  --freeze "${FREEZE}" \
  --out-dir "${OUT}"