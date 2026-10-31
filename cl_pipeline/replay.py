#!/usr/bin/env python3
"""Replay one CME trade date from a continuous-symbol batch zip.

Continuous pulls resolve to a different instrument_id after each roll, so the
contract is detected rather than declared. A session that spans two contracts
(the roll falling inside it) is flagged and should be dropped.

    python3 session_run2.py <zip> <YYYY-MM-DD> <out.csv>
"""
import collections, csv, datetime, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from batch_io import mbo_path
from flowcount import Runner
from session_inst import describe_inst, detect_session_inst
SCRATCH=os.environ.get('SCRATCH', '/tmp/clscratch')
os.makedirs(SCRATCH, exist_ok=True); NS=1_000_000_000

def fetch(source, day):
    return mbo_path(source, day)

def ns_of(d,hh):
    return int(datetime.datetime(d.year,d.month,d.day,hh,tzinfo=datetime.timezone.utc).timestamp())*NS

def main():
    source, D, outp = sys.argv[1], datetime.date.fromisoformat(sys.argv[2]), sys.argv[3]
    prev=D-datetime.timedelta(days=1)
    t0,t1=ns_of(prev,22),ns_of(D,21)
    fp=fetch(source,prev.strftime('%Y%m%d')); fd=fetch(source,D.strftime('%Y%m%d'))
    if fd is None: print(f'{D}: no file',file=sys.stderr); return 1
    inst, share = detect_session_inst(source, D, outright_only=True)
    sym = describe_inst(inst, source)
    r=Runner(keep={inst}, t0=t0, t1=t1)
    for f in (x for x in (fp,fd) if x): r.feed(f)
    ks=sorted(r.rows)
    with open(outp,'w',newline='') as fh:
        w=csv.writer(fh)
        w.writerow(['session','instrument','bucket_start_contracts','mid',
                    'accumulation','absorption','absorption_norm','implied'])
        for k in (ks[:-1] if len(ks)>1 else ks):
            row=r.rows[k]
            w.writerow([D.isoformat(),inst,k*r.bucket,f'{row[0]:.4f}',row[1],row[2],
                        f'{row[4]:.6f}',row[5]])
    flag='' if share>0.98 else f'  MIXED share={share:.2f} {sym}'
    print(f'{D}  {sym} ({inst})  vol {r.vol:>9,}  buckets {len(ks)-1:>5}  '
          f'acc {r.acc:>+7}  abs {r.absn:>+7}{flag}')
    for f in (fp, fd):
        if f and f.startswith(SCRATCH) and os.path.exists(f):
            os.remove(f)
    return 0

if __name__=='__main__': sys.exit(main())
