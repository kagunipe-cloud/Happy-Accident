#!/usr/bin/env python3
"""Parity: baseline vs structural-cut replay on the same session slice."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from inv_parity_lib import leg_key  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("baseline", type=Path)
    ap.add_argument("candidate", type=Path)
    args = ap.parse_args()
    base = pd.read_parquet(args.baseline)
    cand = pd.read_parquet(args.candidate)
    base = base[base["outcome"].isin(["win", "loss"])].copy()
    cand = cand[cand["outcome"].isin(["win", "loss"])].copy()
    base["k"] = leg_key(base)
    cand["k"] = leg_key(cand)
    base_k = set(base["k"])
    cand_k = set(cand["k"])
    m = base.merge(
        cand,
        on="k",
        suffixes=("_base", "_cand"),
        how="outer",
        indicator=True,
    )
    both = m[m["_merge"] == "both"]
    pnl_ok = (
        both["pnl_ticks_base"].astype(float) == both["pnl_ticks_cand"].astype(float)
    ).all() if len(both) else True
    out = {
        "only_baseline_keys": len(base_k - cand_k),
        "only_candidate_keys": len(cand_k - base_k),
        "baseline_closed_keys": len(base_k),
        "candidate_closed_keys": len(cand_k),
        "matched_keys": int(len(both)),
        "pnl_identical_on_matched": bool(pnl_ok),
        "pass_strict": base_k == cand_k and pnl_ok and len(base_k) > 0,
    }
    print(json.dumps(out, indent=2))
    return 0 if out["pass_strict"] else 1


if __name__ == "__main__":
    raise SystemExit(main())