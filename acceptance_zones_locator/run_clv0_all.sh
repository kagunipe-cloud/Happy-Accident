#!/bin/bash
# Run mci acceptance scan on all local CL.v.0 data.
set -euo pipefail

# Re-exec under caffeinate so the whole run (python + tee) keeps the Mac awake.
# -d display  -i idle  -m disk  -s system (AC power)
if [[ "${CAFFEINATE_WRAPPED:-}" != "1" ]]; then
  export CAFFEINATE_WRAPPED=1
  exec caffeinate -dims "$0" "$@"
fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${ROOT}/.venv/bin/python"
LOG="${ROOT}/out/mci_clv0/batch.log"
LOCK="${ROOT}/out/mci_clv0/.batch.lock"
mkdir -p "$(dirname "$LOG")"

if ! mkdir "$LOCK" 2>/dev/null; then
  echo "Batch already running (lock $LOCK). Check: tail -f $LOG" >&2
  exit 1
fi
trap 'rmdir "$LOCK"' EXIT

echo "Logging to $LOG (caffeinate -dims pid $$, wrapped pid $PPID)" | tee -a "$LOG"
"$PY" "$ROOT/acceptance_zones_locator/run_clv0_all.py" "$@" 2>&1 | tee -a "$LOG"
