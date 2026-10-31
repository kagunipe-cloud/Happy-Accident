#!/usr/bin/env python3
"""Environment check. Replays the shipped task window, whose counters are known
exactly, and refuses to be optimistic about anything else until it matches."""
import csv, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flowcount
from flowcount import Runner

def csv_records(path):
    with open(path, newline='') as f:
        for r in csv.DictReader(f):
            p = r['price']
            yield (0, int(r['instrument_id']), r['action'], r['side'],
                   int(r['order_id']),
                   None if p == '' else int(round(float(p) * 1e9)), int(r['size']))

path = sys.argv[1] if len(sys.argv) > 1 else 'mbo.csv'
if not os.path.exists(path):
    sys.exit('no such file: %s\nusage: python3 verify.py /path/to/Inputs/mbo.csv' % path)
flowcount.records = csv_records
r = Runner()
r.feed(path)
got = (r.vol, r.acc, r.absn)
want = (34946, -237, -163)
print('volume       %9s   expect %9s' % (format(r.vol, ','), format(want[0], ',')))
print('accumulation %+9d   expect %+9d' % (r.acc, want[1]))
print('absorption   %+9d   expect %+9d' % (r.absn, want[2]))
print('normalised   %+9.3f   implied %+d  (new counters, no reference value)'
      % (r.absn_n, r.implied))
print('\n%s' % ('MATCH' if got == want else 'MISMATCH — do not trust downstream output'))
sys.exit(0 if got == want else 1)
