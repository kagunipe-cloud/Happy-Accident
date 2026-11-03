#!/usr/bin/env python3
"""Build the breakout-retest v1 book from the frozen snapshot: trades, equity, drawdown, concurrency."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from policy import POLICY, book_trades  # noqa: E402

SNAPSHOT = HERE / "backtest_trades.parquet"
USD_PER_TICK = 10.0
ORIGINAL_BACKTEST_END = "2026-09-16"


def stats(d: pd.DataFrame, sessions: list[str]) -> dict:
    if d.empty:
        return {"trades": 0}
    usd = d.pnl_ticks * USD_PER_TICK
    eq = usd.cumsum()
    daily = usd.groupby(d.exit_session).sum().reindex(sessions, fill_value=0.0)
    roll30 = daily.rolling(30).sum().dropna()
    return {
        "trades": int(len(d)),
        "win_rate": round(float((d.outcome == "win").mean()), 3),
        "pnl_usd_1lot": round(float(usd.sum()), 2),
        "avg_win_usd": round(float(usd[d.outcome == "win"].mean()), 2) if (d.outcome == "win").any() else 0.0,
        "avg_loss_usd": round(float(usd[d.outcome == "loss"].mean()), 2) if (d.outcome == "loss").any() else 0.0,
        "max_drawdown_usd": round(float((eq - eq.cummax()).min()), 2),
        "worst_30_session_usd": round(float(roll30.min()), 2) if len(roll30) else None,
        "first_exit": str(d.exit_time.min()),
        "last_exit": str(d.exit_time.max()),
    }


def max_concurrent(d: pd.DataFrame) -> int:
    ev = pd.concat([
        pd.DataFrame({"t": d.entry_time, "x": 1}),
        pd.DataFrame({"t": d.exit_time, "x": -1}),
    ]).sort_values(["t", "x"])
    return int(ev.x.cumsum().max()) if len(ev) else 0


def chart(d: pd.DataFrame, path: Path, title: str) -> None:
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    usd = d.pnl_ticks * USD_PER_TICK
    eq = usd.cumsum()
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.06, row_heights=[0.65, 0.35],
                        subplot_titles=("Cumulative P&L ($, 1 lot per trade)", "Drawdown from prior peak ($)"))
    fig.add_trace(go.Scatter(x=d.exit_time, y=eq, name="equity", line=dict(color="#2ca02c", width=2)), row=1, col=1)
    fig.add_trace(go.Scatter(x=d.exit_time, y=eq - eq.cummax(), name="drawdown", fill="tozeroy",
                             line=dict(color="#d62728", width=1)), row=2, col=1)
    fig.add_vline(x=pd.Timestamp(ORIGINAL_BACKTEST_END, tz="UTC").value / 1e6, line=dict(color="#888", dash="dash"))
    fig.update_layout(title=title, width=1200, height=750, showlegend=False)
    fig.write_html(path.with_suffix(".html"))
    fig.write_image(path.with_suffix(".png"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, default=SNAPSHOT)
    args = ap.parse_args()

    book = book_trades(pd.read_parquet(args.source))
    sessions = sorted(p.name for p in (ROOT / "out/mci_clv0/sessions").iterdir() if (p / "meta.json").exists())
    recent = book[book.entry_session >= "2025-09-01"]
    s_recent = [s for s in sessions if s >= "2025-09-01"]

    summary = {
        "name": POLICY["name"],
        "frozen_on": POLICY["frozen"]["frozen_on"],
        "last_seen_session": POLICY["frozen"]["last_seen_session"],
        "all_years": stats(book, sessions),
        "2025_09_onward": stats(recent, s_recent),
        "original_backtest_to_2026_09_16": stats(recent[recent.entry_session <= ORIGINAL_BACKTEST_END], s_recent),
        "seen_window_2026_09_17_to_10_30": stats(recent[recent.entry_session > ORIGINAL_BACKTEST_END], s_recent),
        "max_concurrent_positions": max_concurrent(recent),
    }
    monthly = recent.groupby(recent.entry_session.str[:7]).agg(
        trades=("pnl_ticks", "size"),
        win_rate=("outcome", lambda x: round((x == "win").mean(), 3)),
        pnl_usd=("pnl_ticks", lambda x: round(x.sum() * USD_PER_TICK, 2)),
    )
    book.to_csv(HERE / "trades_taken_all_years.csv", index=False)
    recent.to_csv(HERE / "trades_taken.csv", index=False)
    monthly.to_csv(HERE / "monthly.csv")
    (HERE / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    chart(recent, HERE / "equity_drawdown", "Breakout-retest v1 — L20, 30%+ zones, carry 7–20 (dashed: original backtest end)")
    print(json.dumps(summary, indent=2))
    print(monthly.to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
