#!/bin/bash
# Happy Accident forward OOS (CLI: through_hvn_inv). Canonical: append formation.
# Product name and frozen artifacts: Happy_Accident/NAMING.md, FROZEN.md
# Preferred entrypoint: scripts/run_happy_accident_forward.sh
set -euo pipefail

if [[ "${CAFFEINATE_WRAPPED:-}" != "1" ]]; then
  export CAFFEINATE_WRAPPED=1
  exec caffeinate -dims "$0" "$@"
fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${ROOT}/.venv/bin/python"
WARM_FROM="${WARM_FROM:-2026-06-15}"
THROUGH="${THROUGH:-2026-11-18}"
FREEZE="${FREEZE:-2026-10-30}"
export STRUCTURAL_CUT="${STRUCTURAL_CUT:-1}"
export STRUCTURAL_SESSION_LOOKBACK="${STRUCTURAL_SESSION_LOOKBACK:-120}"
RUN="${ROOT}/out/mci_clv0/through_hvn_fwd_green_2026-11-21"
OUT="${RUN}/green_append_brt_L20"
mkdir -p "${OUT}"

echo "GREEN through_hvn_inv  append  structural_cut=${STRUCTURAL_CUT}  sessions [${WARM_FROM}, ${THROUGH}]"
echo "Forward slice: entry_session > ${FREEZE}"
echo "Log: ${RUN}/run.log"

if [[ "${DETACH:-}" == "1" ]]; then
  : >"${RUN}/run.log"
  nohup caffeinate -ims env PYTHONUNBUFFERED=1 "${PY}" \
    "${ROOT}/acceptance_zones_locator/run_through_hvn.py" \
    --revisit through_hvn_inv \
    --roll-adjust --formation-engine append \
    --from-session "${WARM_FROM}" --through-session "${THROUGH}" \
    --out "${OUT}" </dev/null >>"${RUN}/run.log" 2>&1 &
  echo $! >"${RUN}/replay.pid"
  echo "Detached pid $(cat "${RUN}/replay.pid") — tail -f ${RUN}/run.log"
  exit 0
fi

PYTHONUNBUFFERED=1 "${PY}" "${ROOT}/acceptance_zones_locator/run_through_hvn.py" \
  --revisit through_hvn_inv \
  --roll-adjust --formation-engine append \
  --from-session "${WARM_FROM}" --through-session "${THROUGH}" \
  --out "${OUT}" 2>&1 | tee "${RUN}/run.log"

"${PY}" -c "
import json, pandas as pd
from pathlib import Path
g=pd.read_parquet('${OUT}/edges.parquet')
c=g[g.closed & g.outcome.isin(['win','loss'])]
f=c[c.entry_session>'${FREEZE}']
w=round(100*(f.outcome=='win').mean(),2) if len(f) else None
rep={
  'product':'through_hvn_inv',
  'frozen_on':'$(date +%Y-%m-%d)',
  'warm_from':'${WARM_FROM}',
  'freeze_lte':'${FREEZE}',
  'forward_oos':{
    'closed_legs':len(f),
    'win_pct':w,
    'pnl_usd':int(f.pnl_ticks.sum()*10) if len(f) else 0,
    'entry_sessions':sorted(f.entry_session.unique().tolist()),
  },
}
p=Path('${RUN}/green_forward_summary.json')
p.write_text(json.dumps(rep,indent=2)+'\n')
print(json.dumps(rep,indent=2))
"