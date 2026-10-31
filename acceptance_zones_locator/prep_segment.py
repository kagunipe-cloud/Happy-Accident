#!/usr/bin/env python3
"""trades.csv -> p.bin + cum.bin (any segment; no answer-key hash gate)."""
from __future__ import annotations

import argparse
import pathlib

import numpy as np
import pandas as pd

TICK = 0.01
COLS = ("price", "size")


def prep_trades(trades_path: pathlib.Path, out_dir: pathlib.Path) -> dict:
    d = pd.read_csv(trades_path, usecols=list(COLS))
    ok = d["price"].notna() & d["size"].notna() & (d["size"] > 0)
    d = d.loc[ok]
    if d.empty:
        raise ValueError(f"no valid prints in {trades_path}")
    p = np.round(d["price"].to_numpy(dtype=float) / TICK).astype(np.int32)
    s = d["size"].to_numpy(dtype=np.int64)
    out_dir.mkdir(parents=True, exist_ok=True)
    p.tofile(out_dir / "p.bin")
    np.cumsum(s).astype(np.int64).tofile(out_dir / "cum.bin")
    return {
        "prints": int(len(p)),
        "contracts": int(s.sum()),
        "p_min": float(p.min() / 100),
        "p_max": float(p.max() / 100),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("trades_csv", type=pathlib.Path)
    ap.add_argument("--out-dir", type=pathlib.Path, default=pathlib.Path("."))
    args = ap.parse_args()
    meta = prep_trades(args.trades_csv.resolve(), args.out_dir.resolve())
    print(
        f"{meta['prints']:,} prints  {meta['contracts']:,} contracts  "
        f"{meta['p_min']:.2f}-{meta['p_max']:.2f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
