#!/usr/bin/env python3
"""End-to-end parity: rolling ladder with original per-print loops vs vectorized kernels."""
from __future__ import annotations

import argparse
import sys
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import backtest_revisit as br  # noqa: E402
import backtest_revisit_stitched as brs  # noqa: E402
from check_kernel_parity import ref_excursions, ref_revisits  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402


def ref_first_volume_excursion(p, sz, lo, hi, start_i, break_floor, end_i=None):
    break_floor = max(1, int(break_floor))
    cum_up = cum_dn = 0
    up_i = dn_i = None
    for i in range(start_i, len(p)):
        px = int(p[i])
        vol = int(sz[i])
        if px > hi:
            cum_up += vol
            if up_i is None and cum_up >= break_floor:
                up_i = i
        elif px < lo:
            cum_dn += vol
            if dn_i is None and cum_dn >= break_floor:
                dn_i = i
        if up_i is not None and dn_i is not None:
            break
    if up_i is None and dn_i is None:
        return None
    if up_i is not None and (dn_i is None or up_i <= dn_i):
        return "up", up_i
    return "down", dn_i


def ref_first_valid_revisit_before(p, sz, lo, hi, form_end, before_i, break_floor):
    exc = ref_first_volume_excursion(p, sz, lo, hi, form_end, break_floor)
    if exc is None:
        return None
    excursion, exc_end = exc
    if exc_end >= before_i:
        return None
    for i in range(exc_end + 1, before_i):
        if not (lo <= p[i] <= hi):
            continue
        prev = p[i - 1]
        if excursion == "down" and prev > hi:
            return i, "buy", excursion
        if excursion == "up" and prev < lo:
            return i, "sell", excursion
    return None


def ref_simulate_leg(p, *, side, entry_tick, stop_tick, target_tick, from_i):
    entry_px = entry_tick / 100.0
    stop_px = stop_tick / 100.0
    target_px = target_tick / 100.0
    tick = br.TICK
    if side == "buy":
        if not (stop_px < entry_px - tick / 2 and target_px > entry_px + tick / 2):
            return "skip", entry_px, from_i, from_i
    elif not (stop_px > entry_px + tick / 2 and target_px < entry_px - tick / 2):
        return "skip", entry_px, from_i, from_i
    filled = False
    entry_i = from_i
    for i in range(from_i, len(p)):
        if not filled:
            if side == "buy":
                if p[i] <= entry_tick:
                    filled, entry_i = True, i
                else:
                    continue
            elif p[i] >= entry_tick:
                filled, entry_i = True, i
            else:
                continue
        px = p[i] / 100.0
        if side == "buy":
            if px <= stop_px:
                return "loss", stop_px, entry_i, i
            if px >= target_px:
                return "win", target_px, entry_i, i
        else:
            if px >= stop_px:
                return "loss", stop_px, entry_i, i
            if px <= target_px:
                return "win", target_px, entry_i, i
    if not filled:
        return "no_fill", entry_px, from_i, len(p) - 1
    return "open", entry_px, entry_i, len(p) - 1


def ref_simulate_leg_after_fill(p, *, side, entry_tick, stop_tick, target_tick, entry_i, start_i):
    entry_px = entry_tick / 100.0
    stop_px = stop_tick / 100.0
    target_px = target_tick / 100.0
    for i in range(max(start_i, entry_i), len(p)):
        px = p[i] / 100.0
        if side == "buy":
            if px <= stop_px:
                return "loss", stop_px, entry_i, i
            if px >= target_px:
                return "win", target_px, entry_i, i
        else:
            if px >= stop_px:
                return "loss", stop_px, entry_i, i
            if px <= target_px:
                return "win", target_px, entry_i, i
    return "open", entry_px, entry_i, len(p) - 1


def ref_scale_out_manage(
    p, *, side, entry_px, initial_stop_px, target_pxs, entry_i, start_i, lots, targets_hit,
    pnl_so_far, scale_mode="fixed",
):
    next_t = targets_hit
    pnl = pnl_so_far
    last_px = entry_px
    for i in range(max(start_i, entry_i), len(p)):
        px = p[i] / 100.0
        last_px = px
        remaining = lots - next_t
        active_stop = br._active_stop(entry_px, initial_stop_px, target_pxs, next_t, scale_mode)
        if br._stop_hit(side, px, active_stop):
            pnl += br._scale_pnl_ticks(side, entry_px, active_stop, remaining)
            return "stopped", pnl, entry_i, i, next_t, active_stop
        if next_t < len(target_pxs) and br._target_hit(side, px, target_pxs[next_t]):
            pnl += br._scale_pnl_ticks(side, entry_px, target_pxs[next_t], 1)
            next_t += 1
            if lots - next_t == 0:
                return "complete", pnl, entry_i, i, next_t, target_pxs[-1]
    return "open", pnl, entry_i, len(p) - 1, next_t, last_px


def ref_assign_places(z: pd.DataFrame) -> pd.Series:
    n = len(z)
    first = z["a"].to_numpy()
    last = z["b"].to_numpy() - 1
    par = list(range(n))

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for i in range(n):
        for j in range(i + 1, n):
            inter = max(0, min(last[i], last[j]) - max(first[i], first[j]))
            union = max(last[i], last[j]) - min(first[i], first[j])
            if union and inter / union >= br.OVERLAP:
                par[find(i)] = find(j)
    return pd.Series([find(i) for i in range(n)], index=z.index)


def ref_find_pending(p, active, offset_fn, session_start, end):
    found = {}
    if not active or end <= session_start:
        return found
    for pz in active:
        k = pz.key()
        if k in found:
            continue
        if pz.scan_from < 0:
            pz.scan_from = offset_fn(pz.origin_session) + pz.exc_end + 1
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


def ref_multi(p, sz, lo, hi, start_i, break_floors, end_i=None):
    return ref_excursions(p, sz, lo, hi, start_i, break_floors)


PATCHES = {
    br: {
        "first_volume_excursion": ref_first_volume_excursion,
        "first_volume_excursions_multi": ref_multi,
        "first_valid_revisits_from_excursions": ref_revisits,
        "first_valid_revisit_before": ref_first_valid_revisit_before,
        "simulate_leg": ref_simulate_leg,
        "simulate_leg_after_fill": ref_simulate_leg_after_fill,
        "_scale_out_manage": ref_scale_out_manage,
        "assign_places": ref_assign_places,
    },
    brs: {
        "first_volume_excursion": ref_first_volume_excursion,
        "first_volume_excursions_multi": ref_multi,
        "first_valid_revisits_from_excursions": ref_revisits,
        "simulate_leg_after_fill": ref_simulate_leg_after_fill,
        "find_pending_revisits": ref_find_pending,
    },
}


def run(sessions, floors, break_pcts, lookbacks, strategies):
    brs.ORDERED_CACHE.clear()
    res = brs.run_stitched_rolling_ladder(
        br.MCI_OUT / "sessions", floors, break_pcts, lookbacks, sessions=sessions, strategies=strategies
    )
    return {k: sorted(tuple(sorted(asdict(t).items())) for t in v) for k, v in res.items()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--sessions", type=int, default=10)
    ap.add_argument("--floors", default="10,30")
    ap.add_argument("--break-pcts", default="10,30")
    ap.add_argument("--lookbacks", default="5,20")
    ap.add_argument("--strategies", default="single,scale_out,scale_out_be,scale_out_ratchet")
    args = ap.parse_args()

    ints = lambda s: [int(x) for x in s.split(",") if x.strip()]  # noqa: E731
    sessions = list_session_dirs(br.MCI_OUT / "sessions")[args.start : args.start + args.sessions]
    strategies = [s for s in args.strategies.split(",") if s]
    grid = (ints(args.floors), ints(args.break_pcts), ints(args.lookbacks), strategies)

    t0 = time.perf_counter()
    new = run(sessions, *grid)
    t_new = time.perf_counter() - t0

    saved = {m: {k: getattr(m, k) for k in fns} for m, fns in PATCHES.items()}
    for m, fns in PATCHES.items():
        for k, fn in fns.items():
            setattr(m, k, fn)
    try:
        t0 = time.perf_counter()
        ref = run(sessions, *grid)
        t_ref = time.perf_counter() - t0
    finally:
        for m, fns in saved.items():
            for k, fn in fns.items():
                setattr(m, k, fn)

    n_legs = sum(len(v) for v in new.values())
    if new != ref:
        for k in ref:
            if new.get(k) != ref[k]:
                print(f"MISMATCH {k}: ref={len(ref[k])} new={len(new.get(k, []))}")
        return 1
    print(f"sweep parity OK: {len(sessions)} sessions, {n_legs} legs identical | "
          f"old {t_ref:.1f}s vs new {t_new:.1f}s ({t_ref / max(t_new, 1e-9):.1f}x)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
