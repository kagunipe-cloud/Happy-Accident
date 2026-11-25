#!/bin/bash
# Green forward with fast formation (~2–3h). Same warm-up as append run.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${ROOT}/.venv/bin/python"
WARM_FROM="${WARM_FROM:-2026-06-15}"
THROUGH="${THROUGH:-2026-11-18}"
FREEZE="${FREEZE:-2026-10-30}"
RUN="${ROOT}/out/mci_clv0/through_hvn_fwd_green_2026-11-21"
OUT="${RUN}/green_fast_brt_L20"
mkdir -p "${OUT}"

echo "GREEN fast  sessions [${WARM_FROM}, ${THROUGH}]  forward > ${FREEZE}"
PYTHONUNBUFFERED=1 "${PY}" "${ROOT}/acceptance_zones_locator/run_through_hvn.py" \
  --revisit through_hvn_inv --roll-adjust --formation-engine fast \
  --from-session "${WARM_FROM}" --through-session "${THROUGH}" \
  --out "${OUT}" 2>&1 | tee "${RUN}/green_fast_run.log"