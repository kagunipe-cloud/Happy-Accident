#!/usr/bin/env python3
"""Per-visit event stream with book state and price structure.

One row per resolved price visit. Replaces the 250-contract bucket as the unit
of analysis: the bucket is an imposition, the visit is a market event. Level
history persists across sessions for the life of the replay, so a price that was
defended weeks ago is still known to have been defended.

    python3 visitstream.py <zip> <YYYY-MM-DD> <inst> <out.csv> [--append]
"""
import collections, csv, datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flowcount
from batch_io import mbo_path
from flowcount import Book
NS=1_000_000_000; TICK=10_000_000
SCRATCH=os.environ.get('SCRATCH','/tmp/clscratch'); os.makedirs(SCRATCH,exist_ok=True)
STATE=os.environ.get('LEVELSTATE','/tmp/clscratch/levelstate.json')

COLS=['session','instrument','seq','clock_open','clock_close','side','price',
      'D','V','raw','broke','signed',
      'n_orders','depth_behind','arrived','spread_open','spread_close',
      'mid_open','mid_close',
      'sess_high','sess_low','dist_high','dist_low','range_pos','new_extreme',
      'lvl_visits_prior','lvl_signed_prior','lvl_broke_prior','lvl_sess_since']

def fetch(source, day):
    return mbo_path(source, day)
def ns_of(d,hh):
    return int(datetime.datetime(d.year,d.month,d.day,hh,tzinfo=datetime.timezone.utc).timestamp())*NS

def main():
    source=sys.argv[1]; D=datetime.date.fromisoformat(sys.argv[2]); inst=int(sys.argv[3]); outp=sys.argv[4]
    append='--append' in sys.argv
    prev=D-datetime.timedelta(days=1)
    t0,t1=ns_of(prev,22),ns_of(D,21)
    lvl=collections.defaultdict(lambda:[0,0,0,-1])   # price -> [visits, signed, brokes, last_sess_idx]
    sess_idx=0
    if append and os.path.exists(STATE):
        raw=json.load(open(STATE)); sess_idx=raw['idx']
        for k,v in raw['lvl'].items(): lvl[int(k)]=v
    files=[f for f in (fetch(source,prev.strftime('%Y%m%d')),fetch(source,D.strftime('%Y%m%d'))) if f]
    bk=Book(); cur={}; vol=0; seq=0; rows=[]
    hi=lo=None
    for f in files:
        b0,a0=bk.touch()
        for ts,i2,a,s,oid,px,sz in flowcount.records(f):
            if i2!=inst: continue
            if ts>=t1: break
            warm = ts<t0
            # the post-apply touch of the previous record IS this record's
            # pre-apply touch; touch() is O(levels) so never call it twice.
            if a=='T' and px is not None and not warm:
                vol+=sz
                if s in 'BA':
                    pv='A' if s=='B' else 'B'
                    if (pv,px) not in cur:
                        onq=(b0==px) if pv=='B' else (a0==px)
                        lvls=bk.lv[pv].get(px,{})
                        cur[(pv,px)]=dict(D=bk.depth(pv,px),V=0,onq=onq,k0=vol,
                            nord=len(lvls),
                            behind=bk.depth(pv,px-TICK if pv=='B' else px+TICK),
                            spr=(a0-b0)/1e9 if (a0 and b0) else None,
                            mid0=(a0+b0)/2e9 if (a0 and b0) else None, arr=0)
                    cur[(pv,px)]['V']+=sz
            if a in 'AM' and px is not None and (s,px) in cur and not warm:
                cur[(s,px)]['arr']+=sz
            # touch() is O(levels); only recompute when the record touches a
            # price at or better than the current best on its side.
            if a in 'TN':
                aff=None
            elif a=='R':
                aff='ALL'
            elif a in 'FCM' and oid in bk.by:
                s2,p2=bk.by[oid]
                aff=(s2,p2) if (s2!=s or p2!=px) else (s,px)
                if a=='M' and px is not None:
                    if (s=='B' and (b0 is None or px>=b0)) or (s=='A' and (a0 is None or px<=a0)):
                        aff='ALL'
            elif px is not None and s in 'BA':
                aff=(s,px)
            else:
                aff=None
            bk.apply(a,s,oid,px,sz)
            if aff is None:
                b,ask=b0,a0
            elif aff=='ALL':
                b,ask=bk.touch()
            else:
                s2,p2=aff
                if (s2=='B' and (b0 is None or p2>=b0)) or (s2=='A' and (a0 is None or p2<=a0)):
                    b,ask=bk.touch()
                else:
                    b,ask=b0,a0
            if warm:
                b0,a0=b,ask
                continue
            moved = (b,ask)!=(b0,a0)
            b0,a0=b,ask
            if b and ask:
                m=(b+ask)/2e9
                hi=m if hi is None else max(hi,m); lo=m if lo is None else min(lo,m)
            if not moved:
                continue
            for (ks,kp),e in list(cur.items()):
                now=ask if ks=='A' else b
                if now==kp: e['onq']=True; continue
                if now is None or not e['onq']: continue
                broke=(ks=='A' and now>kp) or (ks=='B' and now<kp)
                d=e['V']-e['D']; counted = e['V']>0 and (d>0 or broke)
                sg=d*(1 if ks=='B' else -1) if counted else 0
                st=lvl[kp]; seq+=1
                mid=(b+ask)/2e9 if (b and ask) else None
                p=kp/1e9
                rows.append([D.isoformat(),inst,seq,e['k0'],vol,ks,'%.2f'%p,
                    e['D'],e['V'],d,int(broke),sg,
                    e['nord'],e['behind'],e['arr'],
                    '' if e['spr'] is None else '%.2f'%e['spr'],
                    '' if not (b and ask) else '%.2f'%((ask-b)/1e9),
                    '' if e['mid0'] is None else '%.4f'%e['mid0'],
                    '' if mid is None else '%.4f'%mid,
                    '' if hi is None else '%.4f'%hi,'' if lo is None else '%.4f'%lo,
                    '' if hi is None else '%.0f'%((hi-p)*100),
                    '' if lo is None else '%.0f'%((p-lo)*100),
                    '' if (hi is None or hi==lo) else '%.3f'%((p-lo)/(hi-lo)),
                    int(hi is not None and (p>=hi or p<=lo)),
                    st[0],st[1],st[2], -1 if st[3]<0 else sess_idx-st[3]])
                st[0]+=1; st[1]+=sg; st[2]+=int(broke); st[3]=sess_idx
                del cur[(ks,kp)]
    if '--slim' in sys.argv:
        keep=[COLS.index(c) for c in ('session','instrument','clock_open',
              'clock_close','side','price','D','V','raw','broke','signed')]
        rows=[[r[i] for i in keep] for r in rows]
        cols=[COLS[i] for i in keep]
    else:
        cols=COLS
    new = not append or not os.path.exists(outp)
    with open(outp,'a',newline='') as fh:
        w=csv.writer(fh)
        if new: w.writerow(cols)
        w.writerows(rows)
    json.dump({'idx':sess_idx+1,'lvl':{str(k):v for k,v in lvl.items()}},open(STATE,'w'))
    print('%s  inst %d  %s visits  vol %s  levels tracked %s'%(
        D,inst,format(len(rows),','),format(vol,','),format(len(lvl),',')))
    for f in files:
        if f.startswith(SCRATCH) and os.path.exists(f):
            os.remove(f)

if __name__=='__main__': sys.exit(main())
