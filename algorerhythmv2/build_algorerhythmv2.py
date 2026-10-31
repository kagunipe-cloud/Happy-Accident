#!/usr/bin/env python3
"""Build AlgoRhythmV2 fills, equity curve, and overlay charts from the frozen trades snapshot."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "acceptance_zones_locator"))

from backtest_revisit import MCI_OUT  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402
from zone_ledger import load_ts  # noqa: E402

from policy import (  # noqa: E402
    CARRY_FLOOR_CUT,
    CONSISTENT_EXIT_YEARS,
    LOOKBACK,
    MIN_BREAK_OVERLAP,
    SMALL_ZONE_MAX_CARRY,
    ZONE_FLOORS,
    filter_live_book,
    unique_fills_with_overlap,
)

SNAPSHOT = HERE / "backtest_trades.parquet"


def index_to_exit_time(exit_i: np.ndarray) -> pd.Series:
    sessions = list_session_dirs(MCI_OUT / "sessions")
    sizes = [(d / "p.bin").stat().st_size // 4 for d in sessions]
    offsets = np.cumsum([0] + sizes[:-1])
    seg = np.searchsorted(offsets, exit_i, side="right") - 1
    ts = np.empty(len(exit_i), dtype=np.int64)
    for k in np.unique(seg):
        m = seg == k
        arr = load_ts(sessions[k])
        local = np.clip(exit_i[m] - offsets[k], 0, len(arr) - 1)
        ts[m] = arr[local]
    return pd.to_datetime(ts, utc=True)


def session_volatility_table() -> pd.DataFrame:
    """Per-session CL range (ticks) and close-to-close |Δ| vs prior session."""
    sessions = list_session_dirs(MCI_OUT / "sessions")
    rows = []
    prev_close = None
    for d in sessions:
        day = d.name
        p = np.fromfile(d / "p.bin", dtype=np.int32)
        if len(p) < 2:
            continue
        hi, lo = int(p.max()), int(p.min())
        close = int(p[-1])
        rows.append(
            {
                "session": day,
                "session_date": pd.Timestamp(day).normalize(),
                "range_ticks": hi - lo,
                "abs_cc_ticks": abs(close - prev_close) if prev_close is not None else np.nan,
            }
        )
        prev_close = close
    return pd.DataFrame(rows)


def build_equity_curve(fills: pd.DataFrame) -> pd.DataFrame:
    traded = fills[fills.lots > 0].copy()
    traded["exit_time"] = index_to_exit_time(traded.exit_i.to_numpy(dtype=np.int64))
    traded["exit_date"] = pd.to_datetime(traded["exit_time"].dt.date)
    traded = traded.sort_values("exit_time").reset_index(drop=True)
    traded["cum_sized_pnl_ticks"] = traded.sized_pnl_ticks.cumsum()
    traded["trade_num"] = np.arange(1, len(traded) + 1)
    return traded


def filter_exit_years(traded: pd.DataFrame, years: tuple[int, ...]) -> pd.DataFrame:
    sub = traded[traded.exit_time.dt.year.isin(years)].copy()
    sub = sub.sort_values("exit_time").reset_index(drop=True)
    sub["cum_sized_pnl_ticks"] = sub.sized_pnl_ticks.cumsum()
    sub["trade_num"] = np.arange(1, len(sub) + 1)
    return sub


def summarize_traded(traded: pd.DataFrame) -> dict:
    if traded.empty:
        return {"fills_traded": 0, "total_lots": 0, "sized_pnl_ticks": 0.0}
    wins = traded.outcome == "win"
    return {
        "fills_traded": len(traded),
        "winners": int(wins.sum()),
        "losers": int((~wins).sum()),
        "win_rate": float(wins.mean()),
        "total_lots": int(traded.lots.sum()),
        "sized_pnl_ticks": float(traded.sized_pnl_ticks.sum()),
        "first_exit": str(traded.exit_time.min()),
        "last_exit": str(traded.exit_time.max()),
        "max_drawdown_ticks": float(
            (traded.cum_sized_pnl_ticks - traded.cum_sized_pnl_ticks.cummax()).min()
        ),
    }


def daily_aggregates(traded: pd.DataFrame, vol: pd.DataFrame) -> pd.DataFrame:
    daily_pnl = (
        traded.groupby("exit_date", as_index=False)
        .agg(
            sized_pnl_ticks=("sized_pnl_ticks", "sum"),
            fills=("sized_pnl_ticks", "size"),
            lots=("lots", "sum"),
        )
    )
    daily_pnl["cum_sized_pnl_ticks"] = daily_pnl.sized_pnl_ticks.cumsum()
    vol_d = vol.rename(columns={"session_date": "exit_date"})
    out = daily_pnl.merge(
        vol_d[["exit_date", "range_ticks", "abs_cc_ticks"]],
        on="exit_date",
        how="left",
    )
    out["range_ticks_ma20"] = out["range_ticks"].rolling(20, min_periods=5).mean()
    return out


def equity_by_exit_event(traded: pd.DataFrame) -> pd.DataFrame:
    """One row per distinct exit timestamp (sum sized PnL when several fills share exit_i/time)."""
    ev = (
        traded.groupby("exit_time", as_index=False)
        .agg(
            sized_pnl_ticks=("sized_pnl_ticks", "sum"),
            fills=("sized_pnl_ticks", "size"),
        )
        .sort_values("exit_time")
    )
    ev["cum_sized_pnl_ticks"] = ev.sized_pnl_ticks.cumsum()
    return ev


def write_equity_html(
    traded: pd.DataFrame,
    events: pd.DataFrame,
    daily: pd.DataFrame,
    path: Path,
    *,
    title_suffix: str = "",
) -> None:
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    fig = make_subplots(
        rows=4,
        cols=1,
        shared_xaxes=False,
        vertical_spacing=0.05,
        row_heights=[0.35, 0.2, 0.22, 0.23],
        subplot_titles=(
            "Cumulative sized PnL — calendar (one point per exit timestamp)",
            f"Cumulative sized PnL — by trade # ({len(traded)} exits)",
            "Daily sized PnL",
            "CL session range (ticks) vs 20-session MA",
        ),
    )
    fig.add_trace(
        go.Scatter(
            x=events.exit_time,
            y=events.cum_sized_pnl_ticks,
            mode="lines+markers",
            name="Equity (time)",
            line=dict(color="#2ca02c", width=2),
            marker=dict(size=5),
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=traded.trade_num,
            y=traded.cum_sized_pnl_ticks,
            mode="lines+markers",
            name="Equity (trade #)",
            line=dict(color="#9467bd", width=2),
            marker=dict(size=4),
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Bar(x=daily.exit_date, y=daily.sized_pnl_ticks, name="Daily PnL", marker_color="#1f77b4"),
        row=3,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=daily.exit_date,
            y=daily.range_ticks,
            mode="lines",
            name="Session range",
            line=dict(color="#888", width=1),
            opacity=0.6,
        ),
        row=4,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=daily.exit_date,
            y=daily.range_ticks_ma20,
            mode="lines",
            name="Range MA20",
            line=dict(color="#d62728", width=2),
        ),
        row=4,
        col=1,
    )
    fig.update_layout(
        title=f"AlgoRhythmV2 — equity & CL session volatility proxy{title_suffix}",
        height=1100,
        width=1100,
        showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
    )
    fig.update_yaxes(title_text="ticks", row=1, col=1)
    fig.update_yaxes(title_text="ticks", row=2, col=1)
    fig.update_yaxes(title_text="ticks", row=3, col=1)
    fig.update_yaxes(title_text="range", row=4, col=1)
    fig.update_xaxes(title_text="exit time", row=1, col=1)
    fig.update_xaxes(title_text="trade #", row=2, col=1)
    fig.write_html(str(path))
    png = path.with_suffix(".png")
    try:
        fig.write_image(str(png), width=1100, height=1100, scale=2)
    except Exception as e:
        print(f"Warning: could not write {png.name}: {e}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, default=SNAPSHOT, help="zone_book trades.parquet")
    args = ap.parse_args()
    t = pd.read_parquet(args.source)
    book = filter_live_book(t)
    closed = book[book.closed & book.outcome.isin(["win", "loss"])].copy()
    fills = unique_fills_with_overlap(closed)
    traded_all = build_equity_curve(fills)
    traded = filter_exit_years(traded_all, CONSISTENT_EXIT_YEARS)
    events = equity_by_exit_event(traded)
    vol = session_volatility_table()
    vol_cons = vol[pd.to_datetime(vol.session).dt.year.isin(CONSISTENT_EXIT_YEARS)]
    daily = daily_aggregates(traded, vol_cons)

    summary = {
        "name": "algorerhythmv2",
        "source": str(args.source.resolve().relative_to(ROOT)) if args.source.resolve().is_relative_to(ROOT) else str(args.source),
        "lookback": LOOKBACK,
        "zone_floor_pct": list(ZONE_FLOORS),
        "carry_rule": f"floors < {CARRY_FLOOR_CUT}%: carry_age <= {SMALL_ZONE_MAX_CARRY}; floors >= {CARRY_FLOOR_CUT}%: unlimited",
        "min_break_overlap": MIN_BREAK_OVERLAP,
        "consistent_exit_years": list(CONSISTENT_EXIT_YEARS),
        "consistent_sample": summarize_traded(traded),
        "all_years_sample": summarize_traded(traded_all),
    }

    fills.to_csv(HERE / "fills_all.csv", index=False)
    traded_all.to_csv(HERE / "fills_traded_all_years.csv", index=False)
    traded.to_csv(HERE / "fills_traded.csv", index=False)
    events.to_csv(HERE / "equity_exit_events.csv", index=False)
    daily.to_csv(HERE / "daily_pnl_vol.csv", index=False)
    vol.to_csv(HERE / "session_volatility.csv", index=False)
    (HERE / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    years_label = f" ({CONSISTENT_EXIT_YEARS[0]}–{CONSISTENT_EXIT_YEARS[-1]} exits only)"
    write_equity_html(
        traded,
        events,
        daily,
        HERE / "equity_over_time.html",
        title_suffix=years_label,
    )
    write_equity_html(
        traded_all,
        equity_by_exit_event(traded_all),
        daily_aggregates(traded_all, vol),
        HERE / "equity_over_time_all_years.html",
        title_suffix=" (all tape years)",
    )

    print(f"Wrote {HERE}")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
