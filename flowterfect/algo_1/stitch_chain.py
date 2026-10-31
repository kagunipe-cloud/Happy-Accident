"""Build multi-session print tape + hourly bars for stitched revisit search."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from backtest_revisit import load_hourly, load_tape  # noqa: E402


@dataclass
class StitchedChain:
    p: np.ndarray
    sz: np.ndarray
    hourly: pd.DataFrame
    segments: list[tuple[str, int, int]]  # session name, start_i, end_i (exclusive)


class IncrementalTape:
    """One growing tape: append each session once, reuse for all pending/open work."""

    def __init__(self) -> None:
        self.p: np.ndarray = np.array([], dtype=np.int32)
        self.sz: np.ndarray = np.array([], dtype=np.int64)
        self.hourly = pd.DataFrame(columns=["last_i", "close"])
        self.segments: list[tuple[str, int, int]] = []
        self._offset: dict[str, int] = {}
        self._dirs: list[Path] = []

    def append(self, session_dir: Path) -> str:
        meta = json.loads((session_dir / "meta.json").read_text())
        session = meta["session"]
        p, sz, trades = load_tape(session_dir, meta)
        h = load_hourly(session_dir, trades)
        off = len(self.p)
        if len(self.p):
            self.p = np.concatenate([self.p, p])
            self.sz = np.concatenate([self.sz, sz])
        else:
            self.p = p
            self.sz = sz
        h = h.copy()
        h["last_i"] = h["last_i"].astype(int) + off
        if self.hourly.empty:
            self.hourly = h
        else:
            self.hourly = pd.concat([self.hourly, h], ignore_index=True).sort_values("last_i")
        self.segments.append((session, off, off + len(p)))
        self._offset[session] = off
        self._dirs.append(session_dir)
        return session

    def session_slice(self) -> tuple[np.ndarray, np.ndarray, pd.DataFrame]:
        """Local p, sz, hourly for the most recently appended session."""
        _, s0, s1 = self.segments[-1]
        p = self.p[s0:s1]
        sz = self.sz[s0:s1]
        h = self.hourly[(self.hourly["last_i"] >= s0) & (self.hourly["last_i"] < s1)].copy()
        h["last_i"] = h["last_i"].astype(int) - s0
        return p, sz, h

    def last_dir(self) -> Path:
        return self._dirs[-1]

    def offset(self, session: str) -> int:
        return self._offset[session]

    def chain(self) -> StitchedChain:
        return StitchedChain(self.p, self.sz, self.hourly, self.segments)


def list_session_dirs(root: Path) -> list[Path]:
    return sorted(
        p for p in root.iterdir() if p.is_dir() and (p / "meta.json").exists() and (p / "z_all.csv").exists()
    )


def chain_from_origin(origin: Path, through: Path, root: Path) -> StitchedChain:
    """Concatenate sessions from origin.name through through.name (inclusive, calendar order)."""
    dirs = [p for p in list_session_dirs(root) if origin.name <= p.name <= through.name]
    if not dirs:
        raise ValueError(f"no sessions between {origin.name} and {through.name}")

    parts_p: list[np.ndarray] = []
    parts_sz: list[np.ndarray] = []
    hour_parts: list[pd.DataFrame] = []
    segments: list[tuple[str, int, int]] = []
    off = 0

    for sdir in dirs:
        meta = json.loads((sdir / "meta.json").read_text())
        p, sz, trades = load_tape(sdir, meta)
        h = load_hourly(sdir, trades)
        n = len(p)
        parts_p.append(p)
        parts_sz.append(sz)
        h = h.copy()
        h["last_i"] = h["last_i"].astype(int) + off
        hour_parts.append(h)
        segments.append((meta["session"], off, off + n))
        off += n

    return StitchedChain(
        p=np.concatenate(parts_p),
        sz=np.concatenate(parts_sz),
        hourly=pd.concat(hour_parts, ignore_index=True).sort_values("last_i"),
        segments=segments,
    )
