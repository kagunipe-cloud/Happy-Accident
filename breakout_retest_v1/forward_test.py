#!/usr/bin/env python3
"""Forward test breakout-retest v1: rerun the engine with the frozen settings on every session,
check that every closed trade up to the freeze matches the snapshot, then score trades entered
after the freeze.

  .venv/bin/python3 breakout_retest_v1/forward_test.py
"""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "acceptance_zones_locator"))

from backtest_revisit import MCI_OUT  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402
from trade_export import trades_frame  # noqa: E402
from zone_book import ZoneBook  # noqa: E402

from policy import BREAK_GRID, ENGINE, LOOKBACK, POLICY, book_trades  # noqa: E402

FREEZE = POLICY["frozen"]["last_seen_session"]
MATCH_VAL = ["outcome", "exit_session", "entry_px", "exit_px", "stop_px", "target_px"]


def run_engine(sessions: list[Path]) -> pd.DataFrame:
    book = ZoneBook(sessions, POLICY["zone_floors_run"], BREAK_GRID, [LOOKBACK], **ENGINE)
    with contextlib.redirect_stdout(io.StringIO()):
        res = book.run()
    return trades_frame(res, sessions, {k: {"lookback": k[0]} for k in res})


def frozen_part(t: pd.DataFrame) -> pd.DataFrame:
    t = t[t.closed & (t.entry_session <= FREEZE) & (t.exit_session <= FREEZE) & (t.lookback == LOOKBACK)]
    t = t[t.break_floor_pct.isin(BREAK_GRID) & (t.floor_pct >= POLICY["zone_floor_pct_min"])]
    key = ["floor_pct", "break_floor_pct", "origin_session", "lo", "hi", "leg", "entry_i"]
    cols = ["exit_session", "outcome", "exit_px", "stop_px", "target_px", "entry_px"]
    return t.set_index(key)[cols].sort_index()


def main() -> int:
    sessions = list_session_dirs(MCI_OUT / "sessions")
    new = [s.name for s in sessions if s.name > FREEZE]
    print(f"freeze={FREEZE}  sessions after freeze: {len(new)}" + (f" ({new[0]} .. {new[-1]})" if new else ""))
    now = run_engine(sessions)

    a = frozen_part(pd.read_parquet(HERE / "backtest_trades.parquet"))
    b = frozen_part(now)
    drift_ok = a.equals(b)
    print(f"drift check {'OK' if drift_ok else 'FAILED'}: frozen={len(a)} now={len(b)}")

    fwd = book_trades(now)
    fwd = fwd[fwd.entry_session > FREEZE]
    out = HERE / "forward"
    out.mkdir(exist_ok=True)
    fwd.to_csv(out / "forward_trades.csv", index=False)
    usd = fwd.pnl_ticks * 10
    eq = usd.cumsum()
    summary = {
        "freeze": FREEZE,
        "sessions_after_freeze": len(new),
        "drift_ok": drift_ok,
        "trades": int(len(fwd)),
        "win_rate": round(float((fwd.outcome == "win").mean()), 3) if len(fwd) else None,
        "pnl_usd_1lot": round(float(usd.sum()), 2),
        "max_drawdown_usd": round(float((eq - eq.cummax()).min()), 2) if len(fwd) else 0.0,
        "open_legs": int((~now.closed & (now.entry_session > FREEZE)).sum()),
    }
    (out / "forward_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    now.to_parquet(out / "engine_trades.parquet", index=False)
    print(json.dumps(summary, indent=2))
    subprocess.run([sys.executable, str(ROOT / "reports" / "build_report.py")], check=False)
    return 0 if drift_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
