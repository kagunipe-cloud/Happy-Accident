#!/usr/bin/env python3
"""Build LIVE-V1 artifacts from rolling_volume_sweep trades.parquet."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "acceptance_zones_locator"))

from backtest_revisit import MCI_OUT  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402
from zone_ledger import load_ts  # noqa: E402

# Zone acceptance floors (bdf) and break-volume floors (bvf) on rolling baseline.
# Grid has no 0% break run; bvf 5–50 is the live book through 50%.
ZONE_FLOORS = (15, 20)
BREAK_PCT_MIN = 0
BREAK_PCT_MAX = 50
LOOKBACK = 20

UNIQUE_FILL_KEY = (
    "origin_session",
    "lo",
    "hi",
    "place",
    "leg",
    "side",
    "entry_i",
    "exit_i",
)
UNIQUE_WIN_KEY = UNIQUE_FILL_KEY

# Live execution: min distinct break-% cells (5…50 grid) on same physical fill.
MIN_BREAK_OVERLAP = 3

# lots = min(max(n_overlap - 2, 1), max_lots)  → 3→1, 4→2, 5→3, 6→4, 7→4
SIZING_MAX_LOTS = 4
SIZING_OFFSET = 2


def break_overlap_lots(n_overlap: int) -> int:
    if n_overlap < MIN_BREAK_OVERLAP:
        return 0
    return min(max(n_overlap - SIZING_OFFSET, 1), SIZING_MAX_LOTS)


def unique_fills_with_overlap(closed: pd.DataFrame) -> pd.DataFrame:
    g = (
        closed.groupby(list(UNIQUE_FILL_KEY), as_index=False)
        .agg(
            break_overlap=("break_floor_pct", "nunique"),
            pnl_ticks=("pnl", "first"),
            floor_pct=("floor_pct", "first"),
            outcome=("outcome", "first"),
        )
    )
    g["lots"] = g["break_overlap"].map(break_overlap_lots)
    g["sized_pnl_ticks"] = g["lots"] * g["pnl_ticks"]
    return g


def attach_hold_min(closed: pd.DataFrame) -> pd.DataFrame:
    sessions = list_session_dirs(MCI_OUT / "sessions")
    sizes = [(d / "p.bin").stat().st_size // 4 for d in sessions]
    offsets = np.cumsum([0] + sizes[:-1])

    def times_for(gi: np.ndarray) -> np.ndarray:
        seg = np.searchsorted(offsets, gi, side="right") - 1
        ts = np.empty(len(gi), dtype=np.int64)
        for k in np.unique(seg):
            m = seg == k
            arr = load_ts(sessions[k])
            local = np.clip(gi[m] - offsets[k], 0, len(arr) - 1)
            ts[m] = arr[local]
        return ts

    ei = closed.entry_i.to_numpy(dtype=np.int64)
    xi = closed.exit_i.to_numpy(dtype=np.int64)
    te = pd.to_datetime(times_for(ei), utc=True)
    tx = pd.to_datetime(times_for(xi), utc=True)
    out = closed.copy()
    out["hold_min"] = (tx - te).total_seconds() / 60.0
    return out


def pnl_histogram(series: pd.Series, bin_width: int = 5) -> pd.DataFrame:
    lo, hi = int(np.floor(series.min())), int(np.ceil(series.max()))
    edges = np.arange(lo, hi + bin_width, bin_width)
    counts, bins = np.histogram(series, bins=edges)
    rows = []
    for i, c in enumerate(counts):
        rows.append(
            {
                "bin_lo": int(bins[i]),
                "bin_hi": int(bins[i + 1]),
                "bin_label": f"[{int(bins[i])},{int(bins[i + 1])})",
                "count": int(c),
                "pct_of_winners": float(c) / len(series) if len(series) else 0.0,
            }
        )
    return pd.DataFrame(rows)


def write_histogram_html(
    dist: pd.DataFrame, path: Path, title: str, xaxis_title: str = "ticks"
) -> None:
    import plotly.graph_objects as go

    fig = go.Figure(
        data=[
            go.Bar(
                x=dist["bin_label"],
                y=dist["count"],
                text=[f"{p:.1%}" for p in dist["pct_of_winners"]],
                textposition="outside",
            )
        ]
    )
    fig.update_layout(
        title=title,
        xaxis_title=xaxis_title,
        yaxis_title="Count",
        height=500,
        width=1000,
    )
    fig.write_html(str(path))


def load_stitched_prices() -> np.ndarray:
    """Full stitched tape (int32 ticks) in session order."""
    sessions = list_session_dirs(MCI_OUT / "sessions")
    parts = [np.fromfile(d / "p.bin", dtype=np.int32) for d in sessions]
    return np.concatenate(parts) if parts else np.array([], dtype=np.int32)


def max_heat_ticks(p: np.ndarray, side: str, entry_px: float, entry_i: int, exit_i: int) -> float:
    """Worst paper loss from entry (MAE) while trade open, in CL ticks."""
    i0, i1 = int(entry_i), int(exit_i)
    if i1 < i0:
        i0, i1 = i1, i0
    seg = p[i0 : i1 + 1]
    if not len(seg):
        return 0.0
    px = seg.astype(np.float64) / 100.0
    if side == "buy":
        return max(0.0, (entry_px - float(px.min())) * 100.0)
    return max(0.0, (float(px.max()) - entry_px) * 100.0)


def attach_heat(df: pd.DataFrame, p: np.ndarray) -> pd.DataFrame:
    out = df.copy()
    heats = [
        max_heat_ticks(p, row.side, float(row.entry_px), int(row.entry_i), int(row.exit_i))
        for row in out.itertuples(index=False)
    ]
    out["heat_ticks"] = heats
    return out


def main() -> int:
    src = ROOT / "out/mci_clv0/rolling_volume_sweep/trades.parquet"
    t = pd.read_parquet(src)
    book = t[
        (t.lookback == LOOKBACK)
        & (t.floor_pct.isin(ZONE_FLOORS))
        & (t.break_floor_pct >= BREAK_PCT_MIN)
        & (t.break_floor_pct <= BREAK_PCT_MAX)
    ].copy()

    closed = book[book.closed & book.outcome.isin(["win", "loss"])].copy()
    closed = attach_hold_min(closed)
    winners = closed[closed.outcome == "win"].copy()
    winners_unique = winners.drop_duplicates(subset=list(UNIQUE_WIN_KEY))
    losers = closed[closed.outcome == "loss"].copy()

    stitched_p = load_stitched_prices()
    winners_unique = attach_heat(winners_unique, stitched_p)

    def agg_block(df: pd.DataFrame, label: str) -> dict:
        return {
            "label": label,
            "n": len(df),
            "pnl_mean": float(df.pnl.mean()) if len(df) else 0.0,
            "pnl_min": float(df.pnl.min()) if len(df) else 0.0,
            "pnl_max": float(df.pnl.max()) if len(df) else 0.0,
            "hold_min_mean": float(df.hold_min.mean()) if len(df) else 0.0,
            "hold_min_min": float(df.hold_min.min()) if len(df) else 0.0,
            "hold_min_max": float(df.hold_min.max()) if len(df) else 0.0,
        }

    summary = {
        "lookback": LOOKBACK,
        "zone_floors_pct": list(ZONE_FLOORS),
        "break_volume_pcts": sorted(book.break_floor_pct.unique().tolist()),
        "closed_legs": len(closed),
        "wins": len(winners),
        "losses": len(losers),
        "win_rate": len(winners) / len(closed) if len(closed) else 0.0,
        "total_pnl_ticks": float(closed.pnl.sum()),
        "all_closed": agg_block(closed, "all_closed"),
        "winners": agg_block(winners, "winners"),
        "losers": agg_block(losers, "losers"),
        "winner_pnl_percentiles": {
            k: float(winners.pnl.quantile(q))
            for k, q in zip(
                ("p10", "p25", "p50", "p75", "p90", "p95", "p99"),
                (0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99),
            )
        }
        if len(winners)
        else {},
        "winners_unique_physical": len(winners_unique),
        "winner_pnl_percentiles_unique": {
            k: float(winners_unique.pnl.quantile(q))
            for k, q in zip(
                ("p10", "p25", "p50", "p75", "p90", "p95", "p99"),
                (0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99),
            )
        }
        if len(winners_unique)
        else {},
        "winner_heat_ticks_percentiles_unique": {
            k: float(winners_unique.heat_ticks.quantile(q))
            for k, q in zip(
                ("p10", "p25", "p50", "p75", "p90", "p95", "p99"),
                (0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99),
            )
        }
        if len(winners_unique)
        else {},
        "winner_heat_ticks_unique": {
            "n": len(winners_unique),
            "mean": float(winners_unique.heat_ticks.mean()),
            "min": float(winners_unique.heat_ticks.min()),
            "max": float(winners_unique.heat_ticks.max()),
        }
        if len(winners_unique)
        else {},
    }

    fills_unique = unique_fills_with_overlap(closed)
    traded = fills_unique[fills_unique.lots > 0]
    exec_summary = {
        "min_break_overlap": MIN_BREAK_OVERLAP,
        "sizing": {
            "formula": "lots = min(max(break_overlap - 2, 1), max_lots)",
            "max_lots": SIZING_MAX_LOTS,
            "lots_by_overlap": {str(n): break_overlap_lots(n) for n in range(1, 8)},
        },
        "unique_fills_all": len(fills_unique),
        "fills_traded": len(traded),
        "total_lots": int(traded.lots.sum()),
        "pnl_ticks_once_all_unique": float(fills_unique.pnl_ticks.sum()),
        "pnl_ticks_sized_traded": float(traded.sized_pnl_ticks.sum()),
        "pnl_ticks_per_lot": float(traded.sized_pnl_ticks.sum() / traded.lots.sum())
        if traded.lots.sum()
        else 0.0,
        "by_floor_pct": {
            str(int(fp)): {
                "fills_traded": int(sub.shape[0]),
                "lots": int(sub.lots.sum()),
                "pnl_ticks_sized": float(sub.sized_pnl_ticks.sum()),
            }
            for fp, sub in traded.groupby("floor_pct")
        },
        "by_break_overlap": {
            str(int(n)): {
                "fills": int(sub.shape[0]),
                "lots": int(sub.lots.sum()),
                "pnl_once": float(sub.pnl_ticks.sum()),
                "pnl_sized": float(sub.sized_pnl_ticks.sum()),
            }
            for n, sub in traded.groupby("break_overlap")
        },
    }
    summary["execution_policy"] = exec_summary

    config = {
        "volume_basis": "rolling_prior",
        "lookback": LOOKBACK,
        "zone_floor_pct": list(ZONE_FLOORS),
        "break_floor_pct_min": BREAK_PCT_MIN,
        "break_floor_pct_max": BREAK_PCT_MAX,
        "strategy": "single",
        "source_parquet": str(src.relative_to(ROOT)),
        "execution": {
            "min_break_overlap": MIN_BREAK_OVERLAP,
            "sizing_max_lots": SIZING_MAX_LOTS,
            "sizing_offset": SIZING_OFFSET,
            "skip_overlap_1_and_2": True,
        },
    }

    win_pnl_dist = pnl_histogram(winners_unique.pnl, bin_width=5)
    heat_dist = pnl_histogram(winners_unique.heat_ticks, bin_width=5)
    done_bins = [0, 50_000, 100_000, 200_000, 400_000, 800_000, 1_600_000, 10_000_000]
    winners_unique = winners_unique.copy()
    winners_unique["business_done_bin"] = pd.cut(
        winners_unique["business_done"], bins=done_bins, right=False, include_lowest=True
    )
    done_dist = (
        winners_unique.groupby("business_done_bin", observed=True)
        .agg(count=("pnl", "size"), mean_pnl=("pnl", "mean"))
        .reset_index()
    )
    done_dist["pct_of_winners"] = done_dist["count"] / len(winners_unique)

    book.to_parquet(HERE / "trades_live_v1.parquet", index=False)
    fills_unique.to_csv(HERE / "fills_unique_overlap.csv", index=False)
    (HERE / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    (HERE / "summary_stats.json").write_text(json.dumps(summary, indent=2) + "\n")
    win_pnl_dist.to_csv(HERE / "winner_pnl_distribution.csv", index=False)
    heat_dist.to_csv(HERE / "winner_heat_distribution.csv", index=False)
    done_dist.to_csv(HERE / "winner_business_done_distribution.csv", index=False)
    winners_unique.to_csv(HERE / "winners_unique.csv", index=False)
    write_histogram_html(
        win_pnl_dist,
        HERE / "winner_pnl_histogram.html",
        "LIVE-V1 unique winners: final tick PnL",
        xaxis_title="Final PnL (ticks)",
    )
    write_histogram_html(
        heat_dist,
        HERE / "winner_heat_histogram.html",
        "LIVE-V1 unique winners: max paper loss (heat) before win",
        xaxis_title="Max adverse excursion (ticks)",
    )

    print(f"Wrote {HERE}")
    print(f"  closed={len(closed)} lane_pnl={summary['total_pnl_ticks']:,.0f}")
    print(f"  unique winners={len(winners_unique)} median heat={winners_unique.heat_ticks.median():.1f} ticks")
    print(
        f"  execution n>={MIN_BREAK_OVERLAP}: fills={exec_summary['fills_traded']} "
        f"lots={exec_summary['total_lots']} sized_pnl={exec_summary['pnl_ticks_sized_traded']:,.0f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
