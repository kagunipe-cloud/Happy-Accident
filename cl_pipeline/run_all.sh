#!/bin/bash
# Replay every complete CME trade date in a Databento batch zip.
#
#   ./run_all.sh <batch.zip> <output_dir>
#
# A CME trade date runs 22:00 UTC on D-1 to 21:00 UTC on D, so it straddles two
# day files; both are streamed straight out of the zip and deleted after. Only
# dates whose preceding day is also present are run. Re-running is safe — any
# date already written is skipped, so a Ctrl-C costs you at most one session.
set -u
ZIP=${1:?usage: run_all.sh <batch.zip> <output_dir>}
OUT=${2:?usage: run_all.sh <batch.zip> <output_dir>}
HERE=$(cd "$(dirname "$0")" && pwd)
PY=${PYTHON:-python3}
if [ -x "$HERE/../.venv/bin/python" ]; then PY="$HERE/../.venv/bin/python"; fi
mkdir -p "$OUT"
export SCRATCH=${SCRATCH:-/tmp/clscratch}
mkdir -p "$SCRATCH"

DATES=$("$PY" - "$ZIP" <<'EOF'
import glob, os, re, datetime, sys
src = sys.argv[1]
if os.path.isdir(src):
    days = sorted(
        re.search(r"(\d{8})", os.path.basename(p)).group(1)
        for p in glob.glob(os.path.join(src, "glbx-mdp3-*.mbo.dbn.zst"))
    )
else:
    import subprocess
    out = subprocess.run(["unzip", "-l", src], capture_output=True, text=True).stdout
    days = sorted(set(re.findall(r"glbx-mdp3-(\d{8})\.mbo\.dbn\.zst", out)))
for d in days:
    D = datetime.date(int(d[:4]), int(d[4:6]), int(d[6:]))
    if (D - datetime.timedelta(days=1)).strftime("%Y%m%d") in days:
        print(D.isoformat())
EOF
)

n=0; total=$(echo "$DATES" | wc -w | tr -d ' ')
for D in $DATES; do
  n=$((n+1))
  if [ -s "$OUT/$D.csv" ]; then echo "[$n/$total] $D cached"; continue; fi
  printf '[%s/%s] ' "$n" "$total"
  "$PY" "$HERE/replay.py" "$ZIP" "$D" "$OUT/$D.csv" || echo "$D FAILED"
done
rm -f "$SCRATCH"/*.zst 2>/dev/null

"$PY" - "$OUT" <<'EOF'
import csv, glob, os, sys
d = sys.argv[1]
rows = []; thin = []
for f in sorted(glob.glob(os.path.join(d, '2*.csv'))):
    rr = list(csv.DictReader(open(f)))
    if not rr: continue
    vol = int(rr[-1]['bucket_start_contracts']) + 250
    # sessions under 100k contracts are an expiring contract or a truncated
    # pull; they cannot support a 10,000-lot hold and should not be pooled
    (thin if vol < 100_000 else rows).extend([(os.path.basename(f)[:10], vol)] if vol < 100_000 else rr)
if rows:
    with open(os.path.join(d, 'MONTH.csv'), 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    s = sorted({r['session'] for r in rows})
    print('\nMONTH.csv: %d sessions, %s buckets' % (len(s), format(len(rows), ',')))
if thin:
    print('excluded as thin: ' + ', '.join('%s (%dk)' % (a, b // 1000) for a, b in thin))
EOF
