#!/usr/bin/env python3
"""flowcount — accumulation and absorption counters from CME MBO.

Standard library only. Reads DBN v3 directly, so it does not need the databento
package; if you have it, running both and comparing is a good check on me.

    python3 flowcount.py --verify FILE [FILE ...]     check against known values
    python3 flowcount.py -o out.csv FILE [FILE ...]   emit the feature table

Pass files in CHRONOLOGICAL order. State carries across them deliberately: the
book must not reset at a file seam or events whose orders were resting before
the boundary are silently lost.

DEFINITIONS (pinned)
  accumulation  a fill larger than the order's displayed remainder.
                hidden = filled - shown, measured before applying the fill.
                No parameters.
  absorption    per level visit: volume traded at that price minus the depth
                displayed when the first trade of the visit hit it. A visit ends
                when the touch leaves that price; each touch is its own visit.
                Counted when traded > shown (whether the level broke or held),
                and when traded < shown ONLY if the level broke. No window.
  sign          bid positive, ask negative, for both.
  clock         cumulative contracts traded, not wall time.
"""
import argparse
import csv
import os
import struct
import subprocess
import sys
import tempfile

HDR = struct.Struct('<BBHIQ')
BODY = struct.Struct('<QqIBBccQiI')
BUCKET = 250


def _stream(path):
    """Yield decompressed bytes without materialising the whole file.

    A CL all-outrights day is ~700MB compressed and several GB expanded, so
    reading it whole is not an option.
    """
    if path.endswith('.zst'):
        try:
            import zstandard
            with open(path, 'rb') as f:
                rd = zstandard.ZstdDecompressor().stream_reader(f)
                while True:
                    b = rd.read(1 << 22)
                    if not b:
                        return
                    yield b
        except ImportError:
            p = subprocess.Popen(['zstd', '-d', '-c', path],
                                 stdout=subprocess.PIPE)
            while True:
                b = p.stdout.read(1 << 22)
                if not b:
                    p.wait()
                    return
                yield b
    else:
        with open(path, 'rb') as f:
            while True:
                b = f.read(1 << 22)
                if not b:
                    return
                yield b


def records(path):
    """Stream MboMsg tuples. Records are a fixed 56 bytes, so the only state
    needed is a carry buffer for records split across chunk boundaries."""
    buf = b''
    off = None
    for chunk in _stream(path):
        buf += chunk
        if off is None:
            if len(buf) < 8:
                continue
            if buf[:3] != b'DBN':
                raise SystemExit(f'{path}: not DBN')
            off = 8 + struct.unpack_from('<I', buf, 4)[0]
            if len(buf) < off:
                continue
            buf = buf[off:]
            off = 0
        n = len(buf) // 56
        for i in range(n):
            o = i * 56
            ln, rtype, _pub, inst, ts = HDR.unpack_from(buf, o)
            if ln != 14 or rtype != 0xA0:
                continue
            oid, price, size, _fl, _ch, action, side, _tr, _d, _s = \
                BODY.unpack_from(buf, o + 16)
            yield (ts, inst, action.decode(), side.decode(), oid,
                   None if abs(price) >= 10**17 else price, size)
        buf = buf[n * 56:]


def scan_instruments(paths):
    """Volume and record count per instrument. No book, so it is cheap."""
    vol, rec = {}, {}
    for p in paths:
        for ts, inst, a, s, oid, px, sz in records(p):
            rec[inst] = rec.get(inst, 0) + 1
            if a == 'T' and px is not None:
                vol[inst] = vol.get(inst, 0) + sz
        print(f'  scanned {os.path.basename(p)}', file=sys.stderr)
    return vol, rec


class Book:
    """L3 book. On a full fill the order is removed AND its id retired, because
    CME sends a separate cancel afterwards; without the retire that cancel is
    miscounted as referring to a pre-window order."""

    def __init__(self):
        self.lv = {'B': {}, 'A': {}}
        self.by = {}
        self.retired = set()
        self.unknown_cancel = 0

    def _drop(self, oid):
        s, px = self.by.pop(oid)
        q = self.lv[s].get(px)
        if q is not None:
            q.pop(oid, None)
            if not q:
                del self.lv[s][px]

    def apply(self, a, s, oid, px, sz):
        if a == 'R':
            self.__init__()
        elif a in 'TN' or s not in 'BA':
            return
        elif a == 'A':
            if px is not None:
                self.lv[s].setdefault(px, {})[oid] = sz
                self.by[oid] = (s, px)
        elif a == 'C':
            if oid in self.by:
                self._drop(oid)
            elif oid in self.retired:
                self.retired.discard(oid)
            else:
                self.unknown_cancel += 1
        elif a == 'M':
            if oid in self.by:
                self._drop(oid)
            if px is not None:
                self.lv[s].setdefault(px, {})[oid] = sz
                self.by[oid] = (s, px)
        elif a == 'F':
            if oid not in self.by:
                return
            s0, p0 = self.by[oid]
            rem = self.lv[s0][p0][oid] - sz
            if rem <= 0:
                self._drop(oid)
                self.retired.add(oid)
            else:
                self.lv[s0][p0][oid] = rem

    def depth(self, s, px):
        return sum(self.lv[s].get(px, {}).values())

    def touch(self):
        return (max(self.lv['B']) if self.lv['B'] else None,
                min(self.lv['A']) if self.lv['A'] else None)


class Runner:
    """One book PER INSTRUMENT, counters aggregated across them.

    Order ids are only unique within an instrument, so a single shared book
    would collide them. Counters sum in lots, which is already volume-natural:
    a lot of exposure in the back month is a lot of exposure. The reference
    price series tracks whichever instrument is carrying the most volume.

    `keep` restricts to a set of instrument ids -- use it to exclude calendar
    spreads, whose fills are the roll rather than directional exposure.
    """

    HYST = 1.25
    HALFLIFE = 100_000          # contracts

    def __init__(self, bucket=BUCKET, keep=None, t0=None, t1=None):
        # t0/t1 are ns UTC bounds of a SESSION. Records before t0 are applied
        # to the book but contribute nothing to the clock or the counters, so
        # the book is warm at the session open without the prior session's
        # volume leaking into this one. Records at or after t1 are ignored
        # entirely. Both None = no windowing, the original behaviour.
        self.t0 = t0
        self.t1 = t1
        self.bks = {}
        self.curs = {}
        self.ivol = {}
        self.vol = self.acc = self.absn = 0
        self.bucket = bucket
        self.rows = {}
        self.per = {}          # instrument -> [accumulation, absorption]
        self.recent = {}       # instrument -> decayed volume
        self.next_decay = self.HALFLIFE
        self.ref = None
        self.lead_mid = None
        self.keep = set(keep) if keep else None
        self._pend = None      # bucket whose mid is still being settled
        self.never_quoted = 0  # skip events on visits the quote never reached
        self.pend_n = 0        # side-N trade volume awaiting fill attribution
        self.nvol = 0          # side-N volume actually attributed
        # scale-free absorption. (V-D) divided by the displayed book depth on
        # the passive side at the moment the visit opened, so a level absorbing
        # twice what the book was showing counts the same in 2018 and 2022.
        # Visits opening with NO displayed depth are excluded -- 98% of them
        # have no resting order behind them at all (implied liquidity), so they
        # are not passive absorption. They are counted separately instead.
        self.absn_n = 0.0      # depth-normalised absorption
        self.implied = 0       # signed volume traded against no displayed depth
        self.book_levels = 0   # 0 = whole ladder; N = touch plus N-1 behind

    def feed(self, path):
        for ts, inst, a, s, oid, px, sz in records(path):
            if self.keep is not None and inst not in self.keep:
                continue
            if self.t1 is not None and ts >= self.t1:
                break
            if self.t0 is not None and ts < self.t0:
                # warm the book only; no clock, no counters, no visits
                bk = self.bks.get(inst)
                if bk is None:
                    bk = self.bks[inst] = Book()
                    self.curs[inst] = {}
                    self.ivol[inst] = 0
                bk.apply(a, s, oid, px, sz)
                continue
            bk = self.bks.get(inst)
            if bk is None:
                bk = self.bks[inst] = Book()
                self.curs[inst] = {}
                self.ivol[inst] = 0
            cur = self.curs[inst]
            if a == 'F' and oid in bk.by:
                s0, p0 = bk.by[oid]
                shown = bk.lv[s0][p0][oid]
                if sz > shown:
                    d = (sz - shown) * (1 if s0 == 'B' else -1)
                    self.acc += d
                    self.per.setdefault(inst, [0, 0])[0] += d
                # SIDE-N TRADES ARE ATTRIBUTED FROM THE RESTING ORDER.
                # A trade whose aggressor side the feed reports as 'N' still
                # consumed real resting liquidity -- its fills match its trade
                # volume exactly. Dropping it would count the volume on the
                # clock and hide it from absorption. The fill tells us which
                # side rested, which is the only thing absorption needs.
                if self.pend_n > 0:
                    take = min(sz, self.pend_n)
                    self.pend_n -= take
                    self.nvol += take
                    if (s0, p0) not in cur:
                        b0, a0 = bk.touch()
                        onq = (b0 == p0) if s0 == 'B' else (a0 == p0)
                        cur[(s0, p0)] = [bk.depth(s0, p0), 0, onq,
                                         self._book(bk, s0, p0)]
                    cur[(s0, p0)][1] += take
            if a == 'T' and px is not None:
                self.vol += sz
                self.ivol[inst] = self.ivol.get(inst, 0) + sz
                self.recent[inst] = self.recent.get(inst, 0) + sz
                self._decay()
                if s in 'BA':
                    pv = 'A' if s == 'B' else 'B'
                    if (pv, px) not in cur:
                        b0, a0 = bk.touch()
                        onq = (b0 == px) if pv == 'B' else (a0 == px)
                        cur[(pv, px)] = [bk.depth(pv, px), 0, onq,
                                         self._book(bk, pv, px)]
                    cur[(pv, px)][1] += sz
                else:
                    self.pend_n += sz      # side 'N': attribute it from the fills
            bk.apply(a, s, oid, px, sz)
            b, ask = bk.touch()
            # MID IS SAMPLED AFTER THE TRADE'S OWN FILLS.
            # CME sends T then the F records that consume the resting orders,
            # so the touch at the T record is the pre-trade book. Absorption
            # counts what a trade consumed; sampling price before that same
            # trade lands leaves the two series one event apart. Fills arrive
            # in a contiguous run (verified: all 27,935 on 8-25, no
            # interleaving), so refresh until the first non-F.
            if self._pend is not None:
                if a == 'F':
                    if inst == self.ref and b and ask:
                        self.rows[self._pend][0] = (b + ask) / 2e9
                        self.lead_mid = (b + ask) / 2e9
                elif a != 'T':
                    self._pend = None
            for (ks, kp), e in list(cur.items()):
                now = ask if ks == 'A' else b
                if now == kp:
                    e[2] = True          # the quote is on the price
                    continue
                if now is None:
                    continue
                # A VISIT ONLY RESOLVES ONCE THE QUOTE HAS BEEN ON THE PRICE.
                # "ends when the best quote on that side moves off it" cannot be
                # satisfied by a price the quote never reached. Those are
                # fleeting prints on the way to a different quote -- nothing
                # defended the level, so there is no absorption to book. Closing
                # them on the next event instead books the whole print as
                # surplus against a depth of zero.
                if not e[2]:
                    self.never_quoted += 1
                    continue
                broke = (ks == 'A' and now > kp) or (ks == 'B' and now < kp)
                d = e[1] - e[0]
                sign = 1 if ks == 'B' else -1
                if e[0] == 0:
                    # nothing was showing: implied / vacuum fill, not defence
                    self.implied += e[1] * sign
                elif e[1] > 0 and (d > 0 or broke) and e[3] > 0:
                    self.absn_n += (d / e[3]) * sign
                if e[1] > 0 and (d > 0 or broke):
                    v = d * sign
                    self.absn += v
                    self.per.setdefault(inst, [0, 0])[1] += v
                del cur[(ks, kp)]
            if a == 'T':
                # the counters are global, so sample them on EVERY trade.
                # the reference contract only decides which mid to display --
                # gating the row on it means a stale lead stops the counter
                # being written down even though it is updating fine.
                lead = self._lead()
                roll = False
                if inst == lead and b and ask:
                    roll = self.ref is not None and lead != self.ref
                    self.ref = lead
                    self.lead_mid = (b + ask) / 2e9
                if self.lead_mid is None:
                    continue
                # self.vol already includes this trade: the clock counts a
                # trade once it has happened, so a print straddling a boundary
                # lands in the bucket it completes in.
                k = self.vol // self.bucket
                prev = self.rows.get(k)
                self.rows[k] = [self.lead_mid, self.acc, self.absn,
                                (prev[3] if prev else False) or roll,
                                self.absn_n, self.implied]
                self._pend = k

    def _book(self, bk, side, px):
        """Displayed depth on `side`. book_levels=0 means the whole ladder;
        N means the N levels nearest the touch."""
        lv = bk.lv[side]
        if not lv:
            return 0
        if not self.book_levels:
            return sum(sum(q.values()) for q in lv.values())
        ks = sorted(lv, reverse=(side == 'B'))[:self.book_levels]
        return sum(sum(lv[k].values()) for k in ks)

    def _lead(self):
        """Reference contract: most volume RECENTLY, with hysteresis.

        Cumulative volume is wrong and fails badly at expiry. September builds
        the largest running total, expires, stops trading -- and remains the
        cumulative leader, so no rows are recorded until October overtakes a
        dead contract. On the August 2026 month that left a 976,000-contract
        hole, 18% of the data. Hysteresis on a cumulative measure makes it
        worse by lengthening the dead zone.

        `recent` decays by half every HALFLIFE contracts, so a contract that
        stops trading fades out of contention on its own.
        """
        if not self.recent:
            return None
        top = max(self.recent, key=self.recent.get)
        if self.ref is None or self.ref not in self.recent:
            return top
        if self.recent[top] > self.recent[self.ref] * self.HYST:
            return top
        return self.ref

    def _decay(self):
        while self.vol >= self.next_decay:
            for k in self.recent:
                self.recent[k] *= 0.5
            self.next_decay += self.HALFLIFE

    def table(self, horizons=(4, 20, 80)):
        """Forward returns are blank across a contract roll.

        The reference contract changes when a new one overtakes on volume, and
        the two trade at different absolute prices. That step is the calendar
        spread, not a return -- so the price is carried forward but no tick
        change is recorded across it.
        """
        ks = sorted(self.rows)
        # fill any bucket index no trade landed in -- a single large print can
        # carry volume straight past a boundary, leaving the index absent. The
        # counters did not change across it, so carrying forward is exact.
        if ks:
            full, last = [], None
            for k in range(ks[0], ks[-1] + 1):
                if k in self.rows:
                    last = self.rows[k]
                elif last is not None:
                    self.rows[k] = list(last)
                    self.rows[k][3] = False
                full.append(k)
            ks = full
        out = []
        for i, k in enumerate(ks):
            m, a, ab, roll = self.rows[k]
            r = dict(contracts=k * self.bucket, mid=round(m, 4),
                     accumulation=a, absorption=ab, roll=int(roll))
            for h in horizons:
                j = i + h
                spans = any(self.rows[ks[q]][3] for q in range(i + 1, j + 1)) \
                    if j < len(ks) else False
                r[f'fwd{h}'] = ('' if j >= len(ks) or spans
                                else round((self.rows[ks[j]][0] - m) * 100, 1))
            out.append(r)
        return out


KNOWN = {'8-25': (159, -171, 80031), '8-27': (428, -623, 57747)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('files', nargs='+')
    ap.add_argument('-o', '--out')
    ap.add_argument('--bucket', type=int, default=BUCKET)
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--scan', action='store_true',
                    help='report volume per instrument and exit')
    ap.add_argument('--per-instrument', metavar='CSV',
                    help='also write per-instrument accumulation/absorption')
    ap.add_argument('--per-day', metavar='CSV',
                    help='also write per-instrument-per-file deltas')
    ap.add_argument('--keep', help='comma-separated instrument ids to include '
                                   '(exclude calendar spreads)')
    ap.add_argument('--keep-file', help='file of instrument ids to include, '
                                        'whitespace or comma separated')
    args = ap.parse_args()
    if args.scan:
        vol, rec = scan_instruments(args.files)
        tot = sum(vol.values())
        print(f'{"instrument":>12}{"trade lots":>14}{"share":>8}{"records":>14}')
        for i, v in sorted(vol.items(), key=lambda kv: -kv[1]):
            print(f'{i:>12}{v:>14,}{v/tot:>8.1%}{rec.get(i,0):>14,}')
        quiet = sum(1 for i in rec if i not in vol)
        print(f'  {len(rec)} instruments, {quiet} with no trades, '
              f'{sum(rec.values()):,} records total')
        return 0
    keep = None
    if args.keep_file:
        txt = open(args.keep_file).read().replace(',', ' ')
        keep = [int(x) for x in txt.split()]
        print(f'  keeping {len(keep)} instruments', file=sys.stderr)
    elif args.keep:
        keep = [int(x) for x in args.keep.split(',')]
    r = Runner(args.bucket, keep)
    daily, snap = [], {}
    for p in args.files:
        r.feed(p)
        if args.per_day:
            for i in r.per:
                v, a, b = r.ivol.get(i, 0), r.per[i][0], r.per[i][1]
                pv, pa, pb = snap.get(i, (0, 0, 0))
                if (v - pv) or (a - pa) or (b - pb):
                    daily.append([os.path.basename(p), i, v - pv,
                                  a - pa, b - pb])
                snap[i] = (v, a, b)
        print(f'  {os.path.basename(p):<28} vol {r.vol:>12,}  '
              f'acc {r.acc:>+8,}  abs {r.absn:>+8,}', file=sys.stderr)
    uc = sum(b.unknown_cancel for b in r.bks.values())
    print(f'  instruments {len(r.bks)}  unknown cancels {uc:,}', file=sys.stderr)
    for i, v in sorted(r.ivol.items(), key=lambda kv: -kv[1])[:6]:
        print(f'    instrument {i:<10} {v:>12,} lots', file=sys.stderr)
    if args.verify:
        for k, (a, b, v) in KNOWN.items():
            if r.vol == v:
                ok = (r.acc == a and r.absn == b)
                print(f'  {k}: expected acc {a:+} abs {b:+} -> '
                      f'{"MATCH" if ok else f"GOT {r.acc:+} {r.absn:+}"}')
                return 0 if ok else 1
        print('  no known session matches this volume; nothing to verify')
        return 0
    if args.per_day:
        with open(args.per_day, 'w', newline='') as fh:
            wq = csv.writer(fh)
            wq.writerow(['file', 'instrument', 'lots', 'accumulation',
                         'absorption'])
            wq.writerows(daily)
        print(f'  per-day -> {args.per_day} ({len(daily):,} rows)',
              file=sys.stderr)
    if args.per_instrument:
        with open(args.per_instrument, 'w', newline='') as fh:
            wq = csv.writer(fh)
            wq.writerow(['instrument', 'trade_lots', 'accumulation',
                         'absorption'])
            for i in sorted(r.per, key=lambda k: -r.ivol.get(k, 0)):
                wq.writerow([i, r.ivol.get(i, 0), r.per[i][0], r.per[i][1]])
        print(f'  per-instrument -> {args.per_instrument}', file=sys.stderr)
    tab = r.table()
    out = open(args.out, 'w', newline='') if args.out else sys.stdout
    w = csv.DictWriter(out, fieldnames=list(tab[0].keys()))
    w.writeheader()
    w.writerows(tab)
    print(f'  {len(tab):,} rows', file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
