#!/bin/bash
# Revisit backtest on all completed mci sessions.
set -euo pipefail

if [[ "${CAFFEINATE_WRAPPED:-}" != "1" ]]; then
  export CAFFEINATE_WRAPPED=1
  exec caffeinate -dims "$0" "$@"
fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${ROOT}/.venv/bin/python"
LOG="${ROOT}/out/mci_clv0/backtest_revisit/backtest.log"
JOBS="${JOBS:-4}"
mkdir -p "$(dirname "$LOG")"

echo "Logging to $LOG (jobs=${JOBS}, caffeinate -dims pid $$)" | tee "$LOG"
"$PY" "$ROOT/acceptance_zones_locator/backtest_revisit.py" --jobs "$JOBS" "$@" 2>&1 | tee -a "$LOG"
