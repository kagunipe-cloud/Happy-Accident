#!/bin/bash
# Per-visit event stream: one row per resolved price visit, with book state and
# price structure. Level history accumulates across sessions, so the dates must
# be run in order -- which this does.
#
#   ./run_visits.sh <batch.zip> <out.csv> [--slim]
#
# --slim keeps only the columns the location analysis needs (about 4x smaller).
# Expect roughly 400 MB per month full, 40 seconds per session.
set -u
ZIP=${1:?usage: run_visits.sh <batch.zip> <out.csv> [--slim]}
OUT=${2:?usage: run_visits.sh <batch.zip> <out.csv> [--slim]}
SLIM=${3:-}
HERE=$(cd "$(dirname "$0")" && pwd)
PY=${PYTHON:-python3}
if [ -x "$HERE/../.venv/bin/python" ]; then PY="$HERE/../.venv/bin/python"; fi
export SCRATCH=${SCRATCH:-/tmp/clscratch}; mkdir -p "$SCRATCH"
export LEVELSTATE="$SCRATCH/levelstate_$(basename "$OUT").json"
rm -f "$LEVELSTATE" "$OUT"

"$PY" - "$ZIP" > "$SCRATCH/plan.txt" <<'EOF'
import glob, os, re, datetime, sys
src=sys.argv[1]
if os.path.isdir(src):
    days=sorted(set(re.search(r'(\d{8})', os.path.basename(p)).group(1)
                    for p in glob.glob(os.path.join(src,'glbx-mdp3-*.mbo.dbn.zst'))))
else:
    import subprocess
    out=subprocess.run(['unzip','-l',src],capture_output=True,text=True).stdout
    days=sorted(set(re.findall(r'glbx-mdp3-(\d{8})\.mbo\.dbn\.zst', out)))
for d in days:
    D=datetime.date(int(d[:4]),int(d[4:6]),int(d[6:]))
    if (D-datetime.timedelta(days=1)).strftime('%Y%m%d') in days:
        print(D.isoformat())
EOF

n=0; total=$(wc -l < "$SCRATCH/plan.txt" | tr -d ' ')
while read -r D; do
  n=$((n+1)); printf '[%s/%s] ' "$n" "$total"
  INST=$("$PY" "$HERE/detect_inst.py" "$ZIP" "$D") || { echo "$D: no instrument"; continue; }
  "$PY" "$HERE/visitstream.py" "$ZIP" "$D" "$INST" "$OUT" --append $SLIM || echo "$D FAILED"
done < "$SCRATCH/plan.txt"
rm -f "$SCRATCH"/*.zst 2>/dev/null
echo; wc -l "$OUT"
