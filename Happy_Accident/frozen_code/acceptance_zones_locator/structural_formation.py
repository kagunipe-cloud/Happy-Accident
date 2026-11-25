"""Formation print floor: drop irrelevant open formation stretches before mci_append.

Enabled when STRUCTURAL_CUT=1. Pending (formed) zone book logic is unchanged.
"""
from __future__ import annotations

import os
import struct
from pathlib import Path

import numpy as np

CARRY_PACKED = 20  # int a, lo, hi + int64 done — on-disk format
CARRY_LEGACY = 24  # older mci_append wrote sizeof(Carry) with padding


def _carry_stride(payload: int, nc: int) -> int:
    if nc <= 0:
        return CARRY_PACKED
    if payload % nc != 0:
        return 0
    stride = payload // nc
    if stride in (CARRY_PACKED, CARRY_LEGACY):
        return stride
    return 0


def structural_cut_enabled() -> bool:
    return os.environ.get("STRUCTURAL_CUT", "0").strip() in ("1", "true", "yes")


def session_lookback() -> int:
    return max(1, int(os.environ.get("STRUCTURAL_SESSION_LOOKBACK", "120")))


def compute_print_floor(
    si: int,
    segments: list[tuple[str, int, int]],
    p: np.ndarray,
) -> tuple[int, int, int]:
    """Return (print_floor, active_lo, active_hi) for session index si."""
    lb = session_lookback()
    lo_si = max(0, si - lb)
    p_start = int(segments[lo_si][1])
    s1 = int(segments[si][2])
    if s1 <= p_start:
        return 0, int(p[0]), int(p[0])
    window = p[p_start:s1]
    active_lo, active_hi = int(window.min()), int(window.max())
    return p_start, active_lo, active_hi


def _carry_disjoint(lo: int, hi: int, active_lo: int, active_hi: int) -> bool:
    """Open stretch cannot interact with prices seen in the active window."""
    return hi < active_lo or lo > active_hi


def filter_formation_state(
    state_path: Path,
    *,
    print_floor: int,
    active_lo: int,
    active_hi: int,
) -> tuple[int, int]:
    """Drop carries before print_floor or wholly outside active range. Returns (before, after)."""
    if not state_path.is_file() or state_path.stat().st_size < 4:
        return 0, 0
    data = state_path.read_bytes()
    (nc,) = struct.unpack_from("<i", data, 0)
    if nc <= 0:
        return 0, 0
    stride = _carry_stride(len(data) - 4, nc)
    if nc > 500_000 or stride <= 0:
        state_path.unlink(missing_ok=True)
        return nc, 0
    kept: list[bytes] = []
    dropped = 0
    off = 4
    for _ in range(nc):
        a, lo, hi, done = struct.unpack_from("<iiiq", data, off)
        off += stride
        if a < print_floor or _carry_disjoint(lo, hi, active_lo, active_hi):
            dropped += 1
            continue
        kept.append(struct.pack("<iiiq", a, lo, hi, done))
    new_count = len(kept)
    tmp = state_path.with_suffix(".bin.tmp")
    with tmp.open("wb") as f:
        f.write(struct.pack("<i", new_count))
        for blob in kept:
            f.write(blob)
    tmp.replace(state_path)
    return nc, new_count


def filter_open_stretches(
    stretches: list,
    *,
    print_floor: int,
    active_lo: int,
    active_hi: int,
) -> list:
    out = []
    for s in stretches:
        a = int(s.a)
        lo, hi = int(s.lo), int(s.hi)
        if a < print_floor or _carry_disjoint(lo, hi, active_lo, active_hi):
            continue
        out.append(s)
    return out