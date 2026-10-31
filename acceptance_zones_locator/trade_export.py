"""One trades table per sweep: config columns, print timestamps, and realized P&L."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from backtest_revisit import TradeResult, realized_pnl_ticks
from zone_ledger import load_ts

CLOSED_OUTCOMES = ("win", "loss", "complete", "stopped")


def _global_index(sessions: list[Path]) -> tuple[np.ndarray, list[Path]]:
    sizes = [(d / "p.bin").stat().st_size // 4 for d in sessions]
    return np.cumsum([0] + sizes[:-1]), sessions


def _times_for(gi: np.ndarray, offsets: np.ndarray, sessions: list[Path]) -> tuple[np.ndarray, np.ndarray]:
    """Global stitched print index -> (session name, UTC timestamp)."""
    seg = np.searchsorted(offsets, gi, side="right") - 1
    names = np.array([s.name for s in sessions], dtype=object)[seg]
    ts = np.full(len(gi), np.iinfo(np.int64).min, dtype=np.int64)
    for k in np.unique(seg):
        m = seg == k
        arr = load_ts(sessions[k])
        ts[m] = arr[np.clip(gi[m] - offsets[k], 0, len(arr) - 1)]
    return names, ts


def trades_frame(
    results: dict[object, list[TradeResult]],
    sessions: list[Path],
    config_cols: dict[object, dict],
) -> pd.DataFrame:
    """results keyed by config; config_cols maps each key to columns added to its rows."""
    parts = []
    for key, rows in results.items():
        if not rows:
            continue
        df = pd.DataFrame([asdict(r) for r in rows])
        for col, val in config_cols[key].items():
            df[col] = val
        parts.append(df)
    if not parts:
        return pd.DataFrame()
    df = pd.concat(parts, ignore_index=True)

    df["closed"] = df["outcome"].isin(CLOSED_OUTCOMES)
    strat = df["strategy"].fillna("single").astype(str)
    df["pnl_ticks"] = [
        realized_pnl_ticks(st, si, en, ex, oc, float(pt) if pd.notna(pt) else 0.0)
        for st, si, en, ex, oc, pt in zip(
            strat, df["side"], df["entry_px"], df["exit_px"], df["outcome"], df["pnl_ticks"]
        )
    ]
    df["pnl"] = np.round(df["pnl_ticks"], 6)
    df.loc[~df["closed"], "pnl"] = np.nan
    df.loc[~df["closed"], "pnl_ticks"] = np.nan

    offsets, sess = _global_index(sessions)
    for col in ("revisit", "entry", "exit"):
        names, ts = _times_for(df[f"{col}_i"].to_numpy(dtype=np.int64), offsets, sess)
        df[f"{col}_session"] = names
        df[f"{col}_time"] = pd.to_datetime(ts, utc=True)
    return df


def write_trades_parquet(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    print(f"Wrote {path} ({len(df)} legs)", flush=True)
