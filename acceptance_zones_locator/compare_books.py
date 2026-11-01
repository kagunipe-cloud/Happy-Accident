#!/usr/bin/env python3
"""Unique trades vs AlgoRhythm (filter at 1 lot, filter + sizing) for one or more zone_book parquets.

Each physical trade (zone, leg, side, entry print, exit print) counts once. Carry rule and break
grid come from algorerhythmv2/policy.py; exits from 2025 on.

  compare_books.py edges=path/a.parquet hvn=path/b.parquet
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "algorerhythmv2"))
from policy import break_overlap_lots, max_carry  # noqa: E402

BREAK_GRID = [5, 10, 15, 20, 30, 40, 50]
KEY = ["origin_session", "lo", "hi", "leg", "side", "entry_i", "exit_i"]
FLOOR_GROUPS = {
    "15/20%": [15, 20],
    "30%+": [30, 40, 50, 60, 70, 80, 90, 100],
    "all": list(range(101)),
}


def unique_trades(t: pd.DataFrame, floors: list[int], lookback: int = 20, since_year: int = 2025) -> pd.DataFrame:
    t = t[t.closed & t.outcome.isin(["win", "loss"]) & (t.lookback == lookback)]
    t = t[(t.carry_age <= t.floor_pct.map(max_carry)) & t.break_floor_pct.isin(BREAK_GRID) & t.floor_pct.isin(floors)]
    g = t.groupby(KEY, as_index=False).agg(
        n=("break_floor_pct", "nunique"),
        pnl=("pnl_ticks", "first"),
        outcome=("outcome", "first"),
        exit_time=("exit_time", "first"),
        entry_px=("entry_px", "first"),
        stop_px=("stop_px", "first"),
        target_px=("target_px", "first"),
    )
    g["lots"] = g.n.map(break_overlap_lots)
    g["rr"] = (g.target_px - g.entry_px).abs() / (g.entry_px - g.stop_px).abs()
    return g[g.exit_time.dt.year >= since_year].sort_values("exit_time").reset_index(drop=True)


def line(d: pd.DataFrame, sized: bool) -> dict:
    usd = d.pnl * (d.lots if sized else 1) * 10
    eq = usd.cumsum()
    dd = float((eq - eq.cummax()).min()) if len(d) else 0.0
    return {
        "trades": len(d),
        "win%": round(100 * (d.outcome == "win").mean()) if len(d) else 0,
        "med RR": round(d.rr.median(), 2) if len(d) else 0,
        "P&L $": int(usd.sum()),
        "max DD $": int(dd),
        "P&L/DD": round(usd.sum() / -dd, 1) if dd < 0 else None,
    }


def compare(books: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for group, floors in FLOOR_GROUPS.items():
        for name, t in books.items():
            g = unique_trades(t, floors)
            algo = g[g.lots > 0]
            for label, d, sized in (("unique 1 lot", g, False), ("algo 1 lot", algo, False), ("algo sized", algo, True)):
                rows.append({"zones": group, "variant": name, "book": label, **line(d, sized)})
    return pd.DataFrame(rows)


def main() -> int:
    books = {}
    for arg in sys.argv[1:]:
        name, path = arg.split("=", 1)
        books[name] = pd.read_parquet(path)
    pd.set_option("display.width", 250)
    print(compare(books).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
