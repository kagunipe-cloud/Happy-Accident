"""Step 1 — the exact segment the scan runs on, as flat binary.

Reads the shipped trades.csv (the same file the worker receives) and writes:
    p.bin    int32, price in ticks, one per print, in tape order
    cum.bin  int64, cumulative contracts

The sha256 gate is the segment pin. It hashes the price and size arrays together, so it
catches a changed file, a re-sort, a dropped print, and a silently different instrument.
If it fails, this is not the segment the answer key was built on and nothing downstream
is comparable.

No sort is applied. trades.csv is already in tape order and the hash is taken over that
order — re-sorting could reorder prints that share a timestamp and break the sequence.
"""
import hashlib
import pathlib

import numpy as np
import pandas as pd

TICK = 0.01
SEGMENT = "fa230910156826a2d6e7f11d024be2c1"

HERE = pathlib.Path(__file__).resolve().parent
d = pd.read_csv(HERE / "trades.csv")

p = np.round(d["price"] / TICK).astype(np.int32).to_numpy()
s = d["size"].to_numpy().astype(np.int64)

h = hashlib.sha256()
h.update(p.astype(np.int64).tobytes())
h.update(s.tobytes())
got = h.hexdigest()[:32]
assert got == SEGMENT, f"segment changed: got {got}, expected {SEGMENT}"

p.tofile(HERE / "p.bin")
np.cumsum(s).astype(np.int64).tofile(HERE / "cum.bin")

print(f"{len(p)} prints  {int(s.sum())} contracts  "
      f"{p.min()/100:.2f}-{p.max()/100:.2f}  segment hash OK")
