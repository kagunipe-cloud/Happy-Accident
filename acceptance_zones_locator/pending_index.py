"""Fast pending-zone revisit: per-zone scan windows (no global min rewind)."""
from __future__ import annotations

from typing import Any, Callable

import numpy as np


def find_pending_revisits(
    p: np.ndarray,
    active: list[Any],
    offset_fn: Callable[[str], int],
    session_start: int,
    end: int,
) -> dict[tuple, int]:
    """
    Each pending band scans only from scan_from through end (today's stitched slice).
    Grid cells sharing (lo, hi, excursion, start) are scanned once.
    """
    found: dict[tuple, int] = {}
    if not active or end <= session_start:
        return found

    by_scan: dict[tuple[int, int, bool, int], list[tuple]] = {}
    for pz in active:
        if pz.scan_from < 0:
            ooff = offset_fn(pz.origin_session)
            pz.scan_from = ooff + pz.exc_end + 1
        i0 = max(int(pz.scan_from), session_start)
        if i0 >= end:
            continue
        sk = (int(pz.lo), int(pz.hi), pz.excursion == "down", i0)
        by_scan.setdefault(sk, []).append(pz.key())

    for (lo, hi, is_down, i0), keys in by_scan.items():
        cur = p[i0:end]
        prev = p[i0 - 1 : end - 1] if i0 > 0 else p[np.arange(i0, end) - 1]
        in_band = (cur >= lo) & (cur <= hi)
        hit = in_band & (prev > hi) if is_down else in_band & (prev < lo)
        k = int(np.argmax(hit))
        if hit[k]:
            for key in keys:
                found.setdefault(key, i0 + k)
    return found
