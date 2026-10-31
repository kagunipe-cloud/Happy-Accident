"""
Compare OPEX ΔOI adjustment methods; report smoothness on leg remove / spikes.

Single batch pass builds raw + all methods. Example:

  python -m research.compare_opex_adjust --symbol ES --start 2020-01-01 --end 2024-12-31
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline.batch_indicator import build_daily_rows_multi, load_futures_close_series
from pipeline.batch_jobs import job_id as _batch_job_id
from pipeline.opex_adjust import OPEX_ADJUST_METHODS, is_opex_friday
from research.signals import trailing_spike_mask

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "databento"
MANIFEST = RAW / "jobs.json"


def _leg_remove_l1(df: pd.DataFrame) -> pd.Series:
    c = pd.to_numeric(df["C_remove"], errors="coerce").fillna(0.0)
    p = pd.to_numeric(df["P_remove"], errors="coerce").fillna(0.0)
    return c.abs() + p.abs()


def _spike_either_count(df: pd.DataFrame) -> int:
    c = pd.to_numeric(df["C_remove"], errors="coerce").fillna(0.0)
    p = pd.to_numeric(df["P_remove"], errors="coerce").fillna(0.0)
    cs = trailing_spike_mask(c.abs())
    ps = trailing_spike_mask(p.abs())
    either = (cs | ps) & ((c != 0) | (p != 0))
    return int(either.sum())


def smoothness_row(label: str, df: pd.DataFrame) -> dict:
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    leg = _leg_remove_l1(df)
    opex = df["date"].dt.date.map(is_opex_friday)
    sub = leg.loc[opex]
    med = float(sub.median()) if len(sub) else 0.0
    mx = float(sub.max()) if len(sub) else 0.0
    return {
        "method": label,
        "opex_fri_days": int(opex.sum()),
        "leg_remove_std_opex": float(sub.std()) if len(sub) > 1 else 0.0,
        "leg_remove_median_opex": med,
        "leg_remove_max_opex": mx,
        "max_over_median_opex": mx / med if med > 0 else np.nan,
        "leg_remove_std_all": float(leg.std()),
        "spike99_either": _spike_either_count(df),
        "spike99_on_opex_fri": _spike_either_count(df.loc[opex]),
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Compare OPEX ΔOI adjustment smoothness")
    p.add_argument("--symbol", default="ES")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    args = p.parse_args()
    start = date.fromisoformat(args.start[:10])
    end = date.fromisoformat(args.end[:10])

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    stat_jid = _batch_job_id(manifest, "statistics")
    trade_jid = _batch_job_id(manifest, "trades")
    def_jid = _batch_job_id(manifest, "definition")
    if not all((stat_jid, trade_jid, def_jid)):
        raise SystemExit("jobs.json needs definition, statistics, trades")

    stat_root = RAW / "statistics" / stat_jid
    trade_root = RAW / "trades" / trade_jid
    def_root = RAW / "definition" / def_jid
    closes = load_futures_close_series(ROOT / "data", args.symbol)

    print("Single-pass multi-method build...", flush=True)
    all_daily = build_daily_rows_multi(
        args.symbol,
        def_root=def_root,
        stat_root=stat_root,
        trade_root=trade_root,
        start=start,
        end=end,
        underlying_closes=closes,
        opex_methods=tuple(OPEX_ADJUST_METHODS),
    )

    rows = [smoothness_row(label, daily) for label, daily in all_daily.items()]
    out = pd.DataFrame(rows)
    out["smooth_score"] = (
        out["leg_remove_std_opex"] / 1e6
        + out["max_over_median_opex"].fillna(0)
        + out["spike99_on_opex_fri"]
    )
    out = out.sort_values("smooth_score")

    print()
    print(f"Range {start} .. {end}  (lower smooth_score ≈ smoother OPEX Fridays)")
    print()
    print(out.to_string(index=False, float_format=lambda x: f"{x:.4f}"))


if __name__ == "__main__":
    main()
