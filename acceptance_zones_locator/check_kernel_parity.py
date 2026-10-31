#!/usr/bin/env python3
"""Compare vectorized break/revisit/pending kernels against the original per-print loops."""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import (  # noqa: E402
    MCI_OUT,
    break_volume_floor,
    first_valid_revisits_from_excursions,
    first_volume_excursions_multi,
    load_tape,
)
from pending_index import find_pending_revisits  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402


def ref_excursions(p, sz, lo, hi, start_i, break_floors):
    thresholds = sorted({max(1, int(b)) for b in break_floors})
    if not thresholds:
        return {}
    up_i = {b: None for b in thresholds}
    dn_i = {b: None for b in thresholds}
    active = set(thresholds)
    cum_up = 0
    cum_dn = 0
    for i in range(start_i, len(p)):
        px = int(p[i])
        vol = int(sz[i])
        if px > hi:
            cum_up += vol
        elif px < lo:
            cum_dn += vol
        else:
            continue
        for b in list(active):
            if up_i[b] is None and cum_up >= b:
                up_i[b] = i
            if dn_i[b] is None and cum_dn >= b:
                dn_i[b] = i
            if up_i[b] is not None and dn_i[b] is not None:
                active.discard(b)
        if not active:
            break
    out = {}
    for b in thresholds:
        ui, di = up_i[b], dn_i[b]
        if ui is None and di is None:
            continue
        if ui is not None and (di is None or ui <= di):
            out[b] = ("up", ui)
        else:
            out[b] = ("down", di)
    return out


def ref_revisits(p, lo, hi, form_end, before_i, excursions):
    hits = {b: None for b in excursions}
    pending = {b: ex for b, ex in excursions.items() if ex[1] < before_i}
    if not pending:
        return hits
    min_exc = min(ex[1] for ex in pending.values())
    for i in range(max(form_end, min_exc + 1), before_i):
        if not pending:
            break
        if not (lo <= p[i] <= hi):
            continue
        prev = int(p[i - 1])
        for b, (excursion, exc_end) in list(pending.items()):
            if i <= exc_end:
                continue
            if excursion == "down" and prev > hi:
                hits[b] = (i, "buy", excursion)
                del pending[b]
            elif excursion == "up" and prev < lo:
                hits[b] = (i, "sell", excursion)
                del pending[b]
    return hits


def ref_pending(p, active, session_start, end):
    found = {}
    for pz in active:
        k = pz.key()
        if k in found:
            continue
        i0 = max(int(pz.scan_from), session_start)
        for i in range(i0, end):
            if not (pz.lo <= int(p[i]) <= pz.hi):
                continue
            prev = int(p[i - 1])
            if pz.excursion == "down" and prev > pz.hi:
                found[k] = i
                break
            if pz.excursion == "up" and prev < pz.lo:
                found[k] = i
                break
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", type=int, default=6)
    ap.add_argument("--keys-per-session", type=int, default=150)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    dirs = list_session_dirs(MCI_OUT / "sessions")
    picks = rng.sample(dirs, min(args.sessions, len(dirs)))
    pcts = [5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    t_ref = t_new = 0.0
    checked = 0

    for sdir in picks:
        meta = json.loads((sdir / "meta.json").read_text())
        p, sz, _ = load_tape(sdir, meta)
        if (sz < 0).any():
            print(f"FAIL {sdir.name}: negative print size", flush=True)
            return 1
        z_all = pd.read_csv(sdir / "z_all.csv")
        keys = z_all[["lo", "hi", "b"]].drop_duplicates().itertuples(index=False)
        keys = [(int(k.lo), int(k.hi), int(k.b)) for k in keys]
        keys = rng.sample(keys, min(args.keys_per_session, len(keys)))
        base = int(meta["contracts"])
        vols = sorted({break_volume_floor(int(base * f), pct) for f in (0.6, 0.8, 1.0, 1.3) for pct in pcts})
        n = len(p)

        for lo, hi, b in keys:
            t0 = time.perf_counter()
            e_ref = ref_excursions(p, sz, lo, hi, b, vols)
            h_ref = ref_revisits(p, lo, hi, b, n, e_ref)
            t1 = time.perf_counter()
            e_new = first_volume_excursions_multi(p, sz, lo, hi, b, vols)
            h_new = first_valid_revisits_from_excursions(p, lo, hi, b, n, e_new)
            t2 = time.perf_counter()
            t_ref += t1 - t0
            t_new += t2 - t1
            if e_ref != e_new or h_ref != h_new:
                print(f"FAIL {sdir.name} key={(lo, hi, b)}", flush=True)
                return 1
            checked += 1

        active = []
        for j, (lo, hi, b) in enumerate(keys):
            exc = ref_excursions(p, sz, lo, hi, b, [vols[len(vols) // 2]])
            if not exc:
                continue
            excursion, exc_end = next(iter(exc.values()))
            active.append(
                SimpleNamespace(
                    lo=lo,
                    hi=hi,
                    excursion=excursion,
                    exc_end=exc_end,
                    scan_from=exc_end + 1,
                    origin_session=sdir.name,
                    key=(lambda jj=j: ("t", jj)),
                )
            )
        f_ref = ref_pending(p, active, 0, n)
        f_new = find_pending_revisits(p, active, lambda s: 0, 0, n)
        if f_ref != f_new:
            print(f"FAIL pending {sdir.name}: ref={len(f_ref)} new={len(f_new)}", flush=True)
            return 1
        print(f"  ok {sdir.name} prints={n} keys={len(keys)} pending={len(active)}", flush=True)

    print(
        f"parity OK: {checked} band checks | old loops {t_ref:.1f}s vs vectorized {t_new:.2f}s "
        f"({t_ref / max(t_new, 1e-9):.0f}x)",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
