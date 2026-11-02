#!/usr/bin/env python3
"""Backtest vs forward window, sliced by carry age, for the zone_book setups.

carry_age = sessions from the break to the revisit. Each physical trade counts once per lane
(zone, leg, side, entry print, exit print); P&L at 1 lot, $10/tick.

  forward_carry_report.py --runs out/mci_clv0/forward_2026-10-30 --freeze 2026-09-16
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "algorerhythmv2"))
from policy import break_overlap_lots  # noqa: E402

GRID = [5, 10, 15, 20, 30, 40, 50]
KEY = ["origin_session", "lo", "hi", "leg", "side", "entry_i", "exit_i"]
BINS = [-1, 0, 1, 2, 3, 6, 10, 20, 60, math.inf]
LABELS = ["0", "1", "2", "3", "4-6", "7-10", "11-20", "21-60", "61+"]
MAX_CARRY = [0, 1, 2, 3, 6, 10, 20, 60, math.inf]

SETUPS = [
    # name, run dir, lookback, floors, AlgoRhythm filter
    ("Lost-gained-retested L20 30%+ (AlgoRhythm filter)", "lgr_L20", 20, range(30, 101), True),
    ("Lost-gained-retested L20 15/20% (AlgoRhythm filter)", "lgr_L20", 20, [15, 20], True),
    ("Breakout-retest L20 30%+ (no filter)", "brt_L20", 20, range(30, 101), False),
    ("Breakout-retest L20 all zones (no filter)", "brt_L20", 20, range(0, 101), False),
]


def unique_trades(path: Path, lookback: int, floors, algo_filter: bool) -> pd.DataFrame:
    t = pd.read_parquet(path)
    t = t[t.closed & t.outcome.isin(["win", "loss"]) & t.break_floor_pct.isin(GRID) & (t.lookback == lookback)]
    t = t[t.floor_pct.isin(list(floors))]
    g = t.groupby(KEY, as_index=False).agg(
        n=("break_floor_pct", "nunique"),
        pnl=("pnl_ticks", "first"),
        outcome=("outcome", "first"),
        entry_session=("entry_session", "first"),
        carry_age=("carry_age", "min"),
    )
    if algo_filter:
        g = g[g.n.map(break_overlap_lots) > 0]
    return g


def cell(d: pd.DataFrame) -> str:
    if not len(d):
        return "-"
    return f"{len(d)} · {round(100 * (d.outcome == 'win').mean())}% · ${int(d.pnl.sum() * 10):,}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, default=ROOT / "out/mci_clv0/forward_2026-10-30")
    ap.add_argument("--freeze", default="2026-09-16", help="last backtest session")
    ap.add_argument("--backtest-from", default="2025-09-01")
    args = ap.parse_args()

    out_rows = []
    for name, run, lb, floors, filt in SETUPS:
        g = unique_trades(args.runs / run / "edges.parquet", lb, floors, filt)
        bt = g[(g.entry_session >= args.backtest_from) & (g.entry_session <= args.freeze)]
        fw = g[g.entry_session > args.freeze]
        print(f"\n=== {name} ===   cells: trades · win% · P&L (1 lot)")
        rows = []
        for lab, lo, hi in zip(LABELS, BINS[:-1], BINS[1:]):
            b = bt[(bt.carry_age > lo) & (bt.carry_age <= hi)]
            f = fw[(fw.carry_age > lo) & (fw.carry_age <= hi)]
            rows.append({"carry age": lab, "backtest": cell(b), "forward": cell(f)})
            out_rows.append({"setup": name, "slice": f"age {lab}", "bt_trades": len(b), "bt_pnl": b.pnl.sum() * 10,
                             "fwd_trades": len(f), "fwd_pnl": f.pnl.sum() * 10})
        print(pd.DataFrame(rows).to_string(index=False))
        rows = []
        for m in MAX_CARRY:
            b, f = bt[bt.carry_age <= m], fw[fw.carry_age <= m]
            label = "no cap" if math.isinf(m) else f"carry <= {m}"
            rows.append({"knob": label, "backtest": cell(b), "forward": cell(f)})
        print("  cumulative (max carry):")
        print(pd.DataFrame(rows).to_string(index=False))
    pd.DataFrame(out_rows).to_csv(args.runs / "forward_carry_report.csv", index=False)
    print(f"\nWrote {args.runs / 'forward_carry_report.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
