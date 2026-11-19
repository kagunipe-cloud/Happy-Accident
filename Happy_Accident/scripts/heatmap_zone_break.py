#!/usr/bin/env python3
"""Heatmap: expectancy / PF by zone floor × break floor (Happy Accident copy)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

USD_PER_PRICE_TICK = 10.0


def _risk_usd(g: pd.DataFrame) -> pd.Series:
    """Initial heat = |entry − stop| in $ (CL $10/tick)."""
    lots = g["lots"].astype(float) if "lots" in g.columns else 1.0
    ticks = (g["entry_px"].astype(float) - g["stop_px"].astype(float)).abs() * 100.0
    return ticks * USD_PER_PRICE_TICK * lots


def grid_cells(t: pd.DataFrame, flip: bool) -> tuple[list[int], list[int], list[dict]]:
    usd = t.pnl_ticks.astype(float) * USD_PER_PRICE_TICK
    if "lots" in t.columns:
        usd = usd * t.lots.astype(float)
    if flip:
        usd = -usd
    t = t.assign(_usd=usd)
    zones = [int(x) for x in sorted(t["floor_pct"].unique())]
    breaks = [int(x) for x in sorted(t["break_floor_pct"].unique())]
    cells: list[dict] = []
    for z in zones:
        for b in breaks:
            g = t[(t["floor_pct"] == z) & (t["break_floor_pct"] == b)]
            if len(g) == 0:
                cells.append(
                    {
                        "zone": z,
                        "break": b,
                        "n": 0,
                        "e": None,
                        "pf": None,
                        "win": None,
                        "biggest_winner_usd": None,
                        "median_winner_usd": None,
                        "biggest_loser_usd": None,
                        "median_loser_usd": None,
                        "biggest_heat_usd": None,
                        "median_heat_usd": None,
                    }
                )
                continue
            u = g["_usd"]
            wins = u[u > 0]
            losses = u[u < 0]
            gw, gl = float(wins.sum()), float(losses.sum())
            pf = gw / abs(gl) if gl < 0 else None
            heat = _risk_usd(g)
            cells.append(
                {
                    "zone": z,
                    "break": b,
                    "n": int(len(g)),
                    "e": round(float(u.mean()), 1),
                    "pf": round(pf, 2) if pf is not None else None,
                    "win": round(100 * float((u > 0).mean()), 1),
                    "biggest_winner_usd": round(float(wins.max()), 0) if len(wins) else None,
                    "median_winner_usd": round(float(wins.median()), 0) if len(wins) else None,
                    "biggest_loser_usd": round(float(-losses.min()), 0) if len(losses) else None,
                    "median_loser_usd": round(float(-losses.median()), 0) if len(losses) else None,
                    "biggest_heat_usd": round(float(heat.max()), 0),
                    "median_heat_usd": round(float(heat.median()), 0),
                }
            )
    return zones, breaks, cells


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("parquet", type=Path)
    ap.add_argument("--flip-pnl", action="store_true")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--lookback", type=int, default=20)
    args = ap.parse_args()
    path = args.parquet.resolve()
    if not path.exists():
        raise SystemExit(f"Missing {path}")

    t = pd.read_parquet(path)
    t = t[t["outcome"].isin(["win", "loss"]) & (t["lookback"] == args.lookback)].copy()
    zones, breaks, cells = grid_cells(t, args.flip_pnl)

    out = args.out
    if out is None:
        stem = "heatmap_zone_x_break_flipped" if args.flip_pnl else "heatmap_zone_x_break"
        out = path.parent / f"{stem}.json"

    payload = {
        "parquet": str(path),
        "flip_pnl": args.flip_pnl,
        "filter": f"closed win/loss lookback={args.lookback}",
        "zones": zones,
        "breaks": breaks,
        "cells": cells,
    }
    out.write_text(json.dumps(payload, indent=2) + "\n")

    with_data = [c for c in cells if c["n"]]
    pos_e = sum(1 for c in with_data if c["e"] is not None and c["e"] > 0)
    neg_e = sum(1 for c in with_data if c["e"] is not None and c["e"] < 0)
    print(json.dumps({"out": str(out), "cells": len(with_data), "e_positive": pos_e, "e_negative": neg_e}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())