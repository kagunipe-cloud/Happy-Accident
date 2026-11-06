"""Fast stitched formation: per-day z_all + rolling 2-session mci for cross-day closes.

Avoids mci_append O(cumulative_prints × day_length) carry state. Cost ~O((2L)^2) per session in C.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from mci_runner import run_mci

ROLLING_SESSIONS = 2


def _z_from_session_csv(
    sdir: Path, s0: int, s1: int, roll_shift: np.ndarray | None = None
) -> pd.DataFrame:
    z = pd.read_csv(sdir / "z_all.csv")
    if z.empty:
        return pd.DataFrame(columns=["a", "b", "lo", "hi", "done"])
    a = z["a"].to_numpy(dtype=np.int64) + s0
    b = z["b"].to_numpy(dtype=np.int64) + s0
    ok = b < s1
    z = z.loc[ok].copy()
    z["a"] = a[ok]
    z["b"] = b[ok]
    if roll_shift is not None:
        sh = roll_shift[z["a"].to_numpy(dtype=np.int64)]
        z["lo"] = z["lo"].to_numpy(dtype=np.int64) + sh
        z["hi"] = z["hi"].to_numpy(dtype=np.int64) + sh
    return z


def formation_zones_for_session(
    si: int,
    sdir: Path,
    p: np.ndarray,
    sz: np.ndarray,
    segments: list[tuple[str, int, int]],
    *,
    work: Path,
    rolling_sessions: int = ROLLING_SESSIONS,
    roll_shift: np.ndarray | None = None,
) -> pd.DataFrame:
    """Zones newly relevant for register_session on day si (global print indices)."""
    _name, s0, s1 = segments[si]
    z_day = _z_from_session_csv(sdir, s0, s1, roll_shift=roll_shift)
    if si == 0 or rolling_sessions < 2:
        return z_day

    w_si = max(0, si - rolling_sessions + 1)
    w0 = segments[w_si][1]
    p_win = np.asarray(p[w0:s1], dtype=np.int32)
    sz_win = np.asarray(sz[w0:s1], dtype=np.int64)
    b_lo = s0 - w0
    b_hi = s1 - w0
    work = work / f"roll_{si}"
    z_roll = run_mci(
        p_win,
        sz_win,
        work=work,
        b_min=b_lo,
        b_max=b_hi,
        carry_eof=True,
    )
    if z_roll.empty:
        return z_day

    z_roll = z_roll.copy()
    z_roll["a"] = z_roll["a"].to_numpy(dtype=np.int64) + w0
    z_roll["b"] = z_roll["b"].to_numpy(dtype=np.int64) + w0
    cross = z_roll[(z_roll["a"] < s0) & (z_roll["b"] >= s0) & (z_roll["b"] < s1)]
    if cross.empty:
        return z_day
    cross = cross[["a", "b", "lo", "hi", "done"]]
    return pd.concat([z_day, cross], ignore_index=True).drop_duplicates(
        subset=["a", "b", "lo", "hi"], keep="first"
    )
