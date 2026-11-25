"""MCI acceptance zones on a stitched print tape (multi-session formation).

Matches mci.c: at close [a,b), lo/hi are final; rl/ru are recomputed over a..b-1.
Open stretches at session end are carried (no b==n force-close).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MIN_BAND = 4


@dataclass
class OpenStretch:
    a: int
    lo: int
    hi: int
    done: int


@dataclass
class ClosedZone:
    a: int
    b: int
    lo: int
    hi: int
    done: int
    cl: int
    cu: int


@dataclass
class AppendResult:
    zones: list[ClosedZone]
    open_carries: list[OpenStretch]


def _left_outside(p: np.ndarray, a: int, lo: int, hi: int) -> bool:
    if a == 0:
        return True
    pa = int(p[a - 1])
    return pa < lo or pa > hi


def _reject_counts(p: np.ndarray, a: int, b: int, lo: int, hi: int) -> tuple[int, int]:
    B = hi - lo
    if B < MIN_BAND:
        return 0, 0
    l1l = l2l = cl = 0
    l1u = l2u = cu = 0
    for i in range(a, b):
        px = int(p[i])
        dl = px - lo
        dh = B - dl
        L = 1 if 10 * dl <= B else (2 if 4 * dl >= B else 0)
        if L and L != l1l:
            if l2l == 2 and l1l == 1 and L == 2:
                cl += 1
            l2l, l1l = l1l, L
        L = 1 if 10 * dh <= B else (2 if 4 * dh >= B else 0)
        if L and L != l1u:
            if l2u == 2 and l1u == 1 and L == 2:
                cu += 1
            l2u, l1u = l1u, L
    return cl, cu


def _try_emit(p: np.ndarray, a: int, b: int, lo: int, hi: int, done: int) -> ClosedZone | None:
    if not _left_outside(p, a, lo, hi):
        return None
    cl, cu = _reject_counts(p, a, b, lo, hi)
    if cl < 2 or cu < 2:
        return None
    return ClosedZone(a=a, b=b, lo=lo, hi=hi, done=done, cl=cl, cu=cu)


def _walk_stretch(
    p: np.ndarray,
    sz: np.ndarray,
    a: int,
    lo: int,
    hi: int,
    done: int,
    b_lo: int,
    s1: int,
) -> tuple[list[ClosedZone], OpenStretch | None]:
    closed: list[ClosedZone] = []
    for b in range(max(a + 1, b_lo), s1 + 1):
        outside = b < s1 and (int(p[b]) < lo or int(p[b]) > hi)
        if outside:
            cz = _try_emit(p, a, b, lo, hi, done)
            if cz:
                closed.append(cz)
        if b < s1:
            px = int(p[b])
            size = int(sz[b])
            if px < lo:
                lo = px
            elif px > hi:
                hi = px
            done += size
    return closed, OpenStretch(a=a, lo=lo, hi=hi, done=done)


def process_session_append(
    p: np.ndarray,
    sz: np.ndarray,
    s0: int,
    s1: int,
    open_carries: list[OpenStretch],
) -> AppendResult:
    p = np.asarray(p, dtype=np.int64)
    sz = np.asarray(sz, dtype=np.int64)
    closed: list[ClosedZone] = []
    still: list[OpenStretch] = []

    for st in open_carries:
        part, carry = _walk_stretch(p, sz, st.a, st.lo, st.hi, st.done, s0, s1)
        closed.extend(part)
        if carry is not None:
            still.append(carry)

    for a in range(s0, s1):
        lo = hi = int(p[a])
        done = int(sz[a])
        part, carry = _walk_stretch(p, sz, a, lo, hi, done, a + 1, s1)
        closed.extend(part)
        if carry is not None:
            still.append(carry)

    return AppendResult(zones=closed, open_carries=still)


def flush_carries(p: np.ndarray, carries: list[OpenStretch], b: int) -> list[ClosedZone]:
    return []
