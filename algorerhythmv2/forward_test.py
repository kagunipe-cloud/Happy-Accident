#!/usr/bin/env python3
"""Forward test AlgoRhythmV2: rerun the zone_book engine on every session, then score only
trades entered after the freeze date with the frozen policy.

Also checks drift: closed trades entered and exited on or before the freeze date must match the
frozen backtest snapshot exactly, otherwise the engine or the session data changed.

  .venv/bin/python3 algorerhythmv2/forward_test.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "acceptance_zones_locator"))

from backtest_revisit import MCI_OUT  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402
from trade_export import trades_frame  # noqa: E402
from zone_book import ZoneBook  # noqa: E402

from policy import LOOKBACK, ZONE_FLOORS, filter_live_book, unique_fills_with_overlap  # noqa: E402

POLICY = json.loads((HERE / "policy.json").read_text())
FREEZE = POLICY["frozen"]["last_backtest_session"]
BREAK_GRID = POLICY["break_grid_pct"]
MATCH_KEY = ["floor_pct", "break_floor_pct", "origin_session", "lo", "hi", "leg", "entry_i"]
MATCH_VAL = ["outcome", "exit_i", "entry_px", "exit_px", "stop_px", "target_px"]


def run_engine(sessions: list[Path]) -> pd.DataFrame:
    res = ZoneBook(sessions, list(ZONE_FLOORS), BREAK_GRID, [LOOKBACK], stop_target="edges", neighbors="sorted").run()
    return trades_frame(res, sessions, {k: {"lookback": k[0]} for k in res})


def drift_check(now: pd.DataFrame) -> int:
    snap = pd.read_parquet(HERE / "backtest_trades.parquet")
    snap = snap[
        (snap.lookback == LOOKBACK)
        & snap.floor_pct.isin(ZONE_FLOORS)
        & snap.break_floor_pct.isin(BREAK_GRID)
    ]

    def frozen_part(d: pd.DataFrame) -> pd.DataFrame:
        d = d[d.closed & (d.entry_session <= FREEZE) & (d.exit_session <= FREEZE)]
        return d.set_index(MATCH_KEY)[MATCH_VAL].sort_index()

    a, b = frozen_part(snap), frozen_part(now)
    if a.equals(b):
        print(f"drift check OK: {len(a)} pre-freeze closed legs identical to the frozen backtest")
        return 0
    only_a = len(a.index.difference(b.index))
    only_b = len(b.index.difference(a.index))
    print(f"DRIFT: frozen={len(a)} now={len(b)} only_frozen={only_a} only_now={only_b}")
    return 1


def main() -> int:
    sessions = list_session_dirs(MCI_OUT / "sessions")
    new = [s.name for s in sessions if s.name > FREEZE]
    print(f"freeze={FREEZE}  sessions after freeze: {len(new)}" + (f" ({new[0]} .. {new[-1]})" if new else ""))
    now = run_engine(sessions)
    drift = drift_check(now)

    fwd = filter_live_book(now[now.entry_session > FREEZE])
    closed = fwd[fwd.closed & fwd.outcome.isin(["win", "loss"])]
    fills = unique_fills_with_overlap(closed) if len(closed) else pd.DataFrame()
    traded = fills[fills.lots > 0] if len(fills) else fills
    still_open = fwd[~fwd.closed]

    out = HERE / "forward"
    out.mkdir(exist_ok=True)
    if len(traded):
        traded.sort_values("trade_session").to_csv(out / "forward_fills_traded.csv", index=False)
    summary = {
        "freeze": FREEZE,
        "sessions_after_freeze": len(new),
        "drift_ok": drift == 0,
        "fills_traded": int(len(traded)),
        "winners": int((traded.outcome == "win").sum()) if len(traded) else 0,
        "sized_pnl_ticks": float(traded.sized_pnl_ticks.sum()) if len(traded) else 0.0,
        "open_legs": int(len(still_open)),
    }
    (out / "forward_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return drift


if __name__ == "__main__":
    raise SystemExit(main())
