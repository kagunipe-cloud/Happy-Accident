"""Through-both-ways then HVN retest entry FSM (revisit=through_hvn)."""
from __future__ import annotations

import numpy as np

BROKEN, REVISITED, DEAD = 1, 2, 3
UP, DOWN = 0, 1
PH_A, PH_B, PH_RET = 0, 1, 2


def _inside(p: int, lo: int, hi: int) -> bool:
    return lo <= p <= hi


def freeze_at_break(
    *,
    t: int,
    gid: int,
    geo_lo: list[int],
    geo_hi: list[int],
    geo_marks: list[list[int]],
    exc_end: int,
    t_hvn: np.ndarray,
    t_phase: np.ndarray,
    t_scan_i: np.ndarray,
    t_nbr_lo: np.ndarray,
    t_nbr_hi: np.ndarray,
    t_in_traverse: np.ndarray,
    nbr_lo: int,
    nbr_hi: int,
) -> None:
    """Freeze formation HVN (geo_marks from [glob_a, glob_b)) at break; do not re-profile post-formation."""
    lo, hi = geo_lo[gid], geo_hi[gid]
    marks = geo_marks[gid]
    t_hvn[t] = int(marks[0]) if marks else (lo + hi) // 2
    t_phase[t] = PH_A
    t_scan_i[t] = int(exc_end)
    t_nbr_lo[t] = int(nbr_lo)
    t_nbr_hi[t] = int(nbr_hi)
    t_in_traverse[t] = 0


def _nbr_killed(
    prev: int,
    cur: int,
    lo: int,
    hi: int,
    nbr_lo: int,
    nbr_hi: int,
    *,
    above: bool,
) -> bool:
    if nbr_lo < 0 or _inside(cur, lo, hi):
        return False
    if above:
        if prev <= nbr_hi and cur > nbr_hi and not _inside(prev, lo, hi):
            return True
        if prev < nbr_lo and cur > nbr_hi:
            return True
    else:
        if prev >= nbr_lo and cur < nbr_lo and not _inside(prev, lo, hi):
            return True
        if prev > nbr_hi and cur < nbr_lo:
            return True
    return False


def _broken_active_today(
    brk: np.ndarray,
    t_gid: np.ndarray,
    geo_lo: np.ndarray,
    geo_hi: np.ndarray,
    t_nbr_lo: np.ndarray,
    t_nbr_hi: np.ndarray,
    min_p: int,
    max_p: int,
) -> np.ndarray:
    """Broken tracks whose zone or neighbor band can see this session's print range."""
    if not len(brk):
        return brk
    g = t_gid[brk]
    lo, hi = geo_lo[g], geo_hi[g]
    nlo, nhi = t_nbr_lo[brk], t_nbr_hi[brk]
    active_lo = lo.copy()
    active_hi = hi.copy()
    has_nbr = nlo >= 0
    active_lo = np.where(has_nbr, np.minimum(active_lo, nlo), active_lo)
    active_hi = np.where(has_nbr, np.maximum(active_hi, nhi), active_hi)
    return brk[(active_hi >= min_p) & (active_lo <= max_p)]


def _advance_broken_cursors(
    t_state: np.ndarray,
    t_scan_i: np.ndarray,
    active: np.ndarray,
    i1: int,
) -> None:
    """Tracks skipped for the day still move their scan cursor to end-of-session."""
    idle = np.flatnonzero((t_state == BROKEN) & ~active)
    if len(idle):
        t_scan_i[idle] = np.maximum(t_scan_i[idle], i1 - 1)


def _advance_one_track(
    t: int,
    *,
    p: np.ndarray,
    gid: int,
    geo_lo: np.ndarray,
    geo_hi: np.ndarray,
    t_state: np.ndarray,
    t_exc: np.ndarray,
    t_rev: np.ndarray,
    t_phase: np.ndarray,
    t_hvn: np.ndarray,
    t_scan_i: np.ndarray,
    t_nbr_lo: np.ndarray,
    t_nbr_hi: np.ndarray,
    t_in_traverse: np.ndarray,
    t_watch_nbr: np.ndarray,
    i0: int,
    i1: int,
) -> None:
    lo, hi = int(geo_lo[gid]), int(geo_hi[gid])
    down = int(t_exc[t]) == DOWN
    phase = int(t_phase[t])
    nbr_lo, nbr_hi = int(t_nbr_lo[t]), int(t_nbr_hi[t])
    in_tr = int(t_in_traverse[t])
    watch = int(t_watch_nbr[t])
    hvn = int(t_hvn[t])
    start = max(int(t_scan_i[t]) + 1, i0)
    if start >= i1:
        return
    for i in range(start, i1):
        prev, cur = int(p[i - 1]), int(p[i])
        if watch and _inside(cur, lo, hi):
            watch = 0
        if watch and _nbr_killed(prev, cur, lo, hi, nbr_lo, nbr_hi, above=down):
            t_state[t] = DEAD
            t_phase[t] = -1
            t_scan_i[t] = i
            break
        if phase == PH_A:
            if down:
                if not in_tr and prev < lo and cur >= lo:
                    in_tr = 1
                elif in_tr and cur > hi:
                    phase, in_tr, watch = PH_B, 0, 1
            else:
                if not in_tr and prev > hi and cur <= hi:
                    in_tr = 1
                elif in_tr and cur < lo:
                    phase, in_tr, watch = PH_B, 0, 1
        elif phase == PH_B:
            if down:
                if not in_tr and prev > hi and cur <= hi:
                    in_tr = 1
                elif in_tr and cur < lo:
                    phase, in_tr, watch = PH_RET, 0, 0
            else:
                if not in_tr and prev < lo and cur >= lo:
                    in_tr = 1
                elif in_tr and cur > hi:
                    phase, in_tr, watch = PH_RET, 0, 0
        elif phase == PH_RET:
            if down:
                if prev < lo and cur >= lo and cur >= hvn:
                    t_rev[t] = i
                    t_state[t] = REVISITED
                    t_scan_i[t] = i
                    break
                if in_tr == 0 and prev < lo and cur >= lo:
                    in_tr = 1
            else:
                if prev > hi and cur <= hi and cur <= hvn:
                    t_rev[t] = i
                    t_state[t] = REVISITED
                    t_scan_i[t] = i
                    break
                if in_tr == 0 and prev > hi and cur <= hi:
                    in_tr = 1
    else:
        t_scan_i[t] = i1 - 1
    t_phase[t] = phase
    t_in_traverse[t] = in_tr
    t_watch_nbr[t] = watch


def advance_tracks(
    *,
    p: np.ndarray,
    t_gid: np.ndarray,
    geo_lo: list[int] | np.ndarray,
    geo_hi: list[int] | np.ndarray,
    t_state: np.ndarray,
    t_exc: np.ndarray,
    t_rev: np.ndarray,
    t_phase: np.ndarray,
    t_hvn: np.ndarray,
    t_scan_i: np.ndarray,
    t_nbr_lo: np.ndarray,
    t_nbr_hi: np.ndarray,
    t_in_traverse: np.ndarray,
    t_watch_nbr: np.ndarray,
    i0: int,
    i1: int,
    min_p: int | None = None,
    max_p: int | None = None,
) -> None:
    """Advance through_hvn FSM on today's prints for all BROKEN tracks.

    When min_p/max_p are set, skip tracks whose zone and neighbor cannot intersect
    this session's print range (same idea as first-revisit broken filtering).
    """
    brk = np.flatnonzero(t_state == BROKEN)
    if not len(brk):
        return
    glo = np.asarray(geo_lo, dtype=np.int64)
    ghi = np.asarray(geo_hi, dtype=np.int64)
    active = np.zeros(len(t_state), dtype=bool)
    if min_p is not None and max_p is not None:
        hot = _broken_active_today(brk, t_gid, glo, ghi, t_nbr_lo, t_nbr_hi, min_p, max_p)
        active[hot] = True
        _advance_broken_cursors(t_state, t_scan_i, active, i1)
        brk = hot
        if not len(brk):
            return
    else:
        active[brk] = True
    for t in brk.tolist():
        _advance_one_track(
            int(t),
            p=p,
            gid=int(t_gid[t]),
            geo_lo=glo,
            geo_hi=ghi,
            t_state=t_state,
            t_exc=t_exc,
            t_rev=t_rev,
            t_phase=t_phase,
            t_hvn=t_hvn,
            t_scan_i=t_scan_i,
            t_nbr_lo=t_nbr_lo,
            t_nbr_hi=t_nbr_hi,
            t_in_traverse=t_in_traverse,
            t_watch_nbr=t_watch_nbr,
            i0=i0,
            i1=i1,
        )
