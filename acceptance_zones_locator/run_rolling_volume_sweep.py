#!/usr/bin/env python3
"""
Rolling prior-session volume denominator × zone × break ladders.

ONE stitched tape pass for all lookback windows (not one pass per lookback).
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from dataclasses import fields

from backtest_revisit import MCI_OUT, TradeResult, realized_pnl_ticks, summarize  # noqa: E402
import backtest_revisit_stitched as brs  # noqa: E402
from backtest_revisit_stitched import run_stitched_rolling_ladder  # noqa: E402
from zone_book import run_zone_book  # noqa: E402
from trade_export import trades_frame, write_trades_parquet  # noqa: E402
from run_break_floor_sweep import (  # noqa: E402
    DEFAULT_BREAK_PCTS,
    DEFAULT_FLOORS,
    summarize_run,
    write_trades,
)
from stitch_chain import list_session_dirs  # noqa: E402

OUT = MCI_OUT / "rolling_volume_sweep"
DEFAULT_LOOKBACKS = "5,10,20,30,60"


def write_lookback_outputs(
    lookback: int,
    break_pcts: list[int],
    all_results: dict[tuple[int, int], list],
    out_root: Path,
) -> None:
    sub = out_root / f"lookback_{lookback}"
    sub.mkdir(parents=True, exist_ok=True)
    by_zone: list[dict] = []
    summary_rows: list[dict] = []
    for pct in break_pcts:
        rows = all_results.get((lookback, pct), [])
        pct_dir = sub / f"pct_{pct}"
        trades = pct_dir / "trades.csv"
        write_trades(rows, trades)
        if rows:
            summarize(rows).to_csv(pct_dir / "summary_by_floor.csv", index=False)
            for _, r in summarize(rows).iterrows():
                by_zone.append(
                    {
                        "lookback": lookback,
                        "break_floor_pct": pct,
                        "floor_pct": r["floor_pct"],
                        "closed": int(r["trades"]),
                        "wins": int(r["wins"]),
                        "win_rate": float(r["win_rate"]),
                        "total_pnl_ticks": float(r["pnl_ticks"]),
                    }
                )
        summary_rows.append({"lookback": lookback, "break_floor_pct": pct, **summarize_run(rows)})

    pd.DataFrame(summary_rows).to_csv(sub / "compare_break_floor.csv", index=False)
    if by_zone:
        g = pd.DataFrame(by_zone)
        g.to_csv(sub / "compare_by_zone_floor.csv", index=False)
        g.pivot_table(
            index="break_floor_pct", columns="floor_pct", values="total_pnl_ticks", aggfunc="first"
        ).to_csv(sub / "pnl_ticks_grid.csv")

    subprocess.run(
        [
            sys.executable,
            str(HERE / "plot_break_floor_heatmap.py"),
            "--sweep-dir",
            str(sub),
            "--out",
            str(sub / "heatmap_full_grid.html"),
        ],
        check=False,
    )


_TRADE_FIELDS = {f.name for f in fields(TradeResult)}


def _apply_realized_pnl(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.copy()
    strat = df["strategy"].fillna("single").astype(str) if "strategy" in df.columns else pd.Series(["single"] * len(df))
    stored = df["pnl_ticks"].tolist() if "pnl_ticks" in df.columns else [0.0] * len(df)
    df["pnl_ticks"] = [
        realized_pnl_ticks(
            st,
            side,
            entry,
            exit_,
            outcome,
            float(pt) if pd.notna(pt) else 0.0,
        )
        for st, side, entry, exit_, outcome, pt in zip(
            strat, df["side"], df["entry_px"], df["exit_px"], df["outcome"], stored
        )
    ]
    return df


def _rows_from_df(df: pd.DataFrame) -> list[TradeResult]:
    return [TradeResult(**{k: row[k] for k in _TRADE_FIELDS if k in row}) for _, row in df.iterrows()]


def backfill_pnl_on_disk(out_root: Path, sessions_root: Path) -> None:
    """Rewrite trades.csv pnl_ticks and summary/compare CSVs from an existing sweep (no tape replay)."""
    sessions = list_session_dirs(sessions_root)
    parquet_parts: list[pd.DataFrame] = []
    master_rows: list[pd.DataFrame] = []

    for sub in sorted(out_root.glob("lookback_*")):
        lookback = int(sub.name.split("_", 1)[1])
        summary_rows: list[dict] = []
        by_zone: list[dict] = []
        for pct_dir in sorted(sub.glob("pct_*")):
            pct = int(pct_dir.name.split("_", 1)[1])
            trades_path = pct_dir / "trades.csv"
            if not trades_path.exists() or trades_path.stat().st_size == 0:
                summary_rows.append({"lookback": lookback, "break_floor_pct": pct, **summarize_run([])})
                continue
            df = _apply_realized_pnl(pd.read_csv(trades_path))
            df.to_csv(trades_path, index=False)
            rows = _rows_from_df(df)
            if rows:
                summarize(rows).to_csv(pct_dir / "summary_by_floor.csv", index=False)
                for _, r in summarize(rows).iterrows():
                    by_zone.append(
                        {
                            "lookback": lookback,
                            "break_floor_pct": pct,
                            "floor_pct": r["floor_pct"],
                            "closed": int(r["trades"]),
                            "wins": int(r["wins"]),
                            "win_rate": float(r["win_rate"]),
                            "total_pnl_ticks": float(r["pnl_ticks"]),
                        }
                    )
            summary_rows.append({"lookback": lookback, "break_floor_pct": pct, **summarize_run(rows)})
            part = df.copy()
            part["volume_basis"] = "rolling_prior"
            part["lookback"] = lookback
            if "break_floor_pct" not in part.columns:
                part["break_floor_pct"] = pct
            closed = part.outcome.isin(["win", "loss", "complete", "stopped"])
            part["closed"] = closed
            part["pnl"] = part["pnl_ticks"].where(closed, other=pd.NA)
            parquet_parts.append(part)

        pd.DataFrame(summary_rows).to_csv(sub / "compare_break_floor.csv", index=False)
        if by_zone:
            g = pd.DataFrame(by_zone)
            g.to_csv(sub / "compare_by_zone_floor.csv", index=False)
            g.pivot_table(
                index="break_floor_pct", columns="floor_pct", values="total_pnl_ticks", aggfunc="first"
            ).to_csv(sub / "pnl_ticks_grid.csv")
        subprocess.run(
            [
                sys.executable,
                str(HERE / "plot_break_floor_heatmap.py"),
                "--sweep-dir",
                str(sub),
                "--out",
                str(sub / "heatmap_full_grid.html"),
            ],
            check=False,
        )
        master_rows.append(pd.read_csv(sub / "compare_break_floor.csv"))

    if parquet_parts:
        write_trades_parquet(pd.concat(parquet_parts, ignore_index=True), out_root / "trades.parquet")
    if master_rows:
        master = out_root / "compare_all_lookbacks.csv"
        pd.concat(master_rows, ignore_index=True).to_csv(master, index=False)
        print(f"Wrote {master}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--floors", default=DEFAULT_FLOORS)
    ap.add_argument("--break-pcts", default=DEFAULT_BREAK_PCTS)
    ap.add_argument("--lookbacks", default=DEFAULT_LOOKBACKS)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--skip-existing", action="store_true", help="skip if compare_all_lookbacks exists")
    ap.add_argument(
        "--backfill-pnl",
        action="store_true",
        help="recompute pnl_ticks on existing trades.csv and refresh summary/compare/parquet (no backtest)",
    )
    ap.add_argument(
        "--stack-floor-offset",
        type=int,
        default=0,
        help="entry floor n%% → stop/target stack at max(5, n-offset); 5 = 15%% entry / 10%% stack",
    )
    ap.add_argument(
        "--engine",
        choices=("zone_book", "legacy"),
        default="zone_book",
        help="zone_book = live untested-band book (all-history ladder, carry_age on every trade); "
        "legacy = backtest_revisit_stitched.run_stitched_rolling_ladder",
    )
    ap.add_argument(
        "--progress-file",
        type=Path,
        default=None,
        help="JSON heartbeat path (default: <out>/progress.json)",
    )
    args = ap.parse_args()

    if args.backfill_pnl:
        backfill_pnl_on_disk(args.out, args.sessions_root)
        return 0

    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    break_pcts = [int(x) for x in args.break_pcts.split(",") if x.strip()]
    lookbacks = [int(x) for x in args.lookbacks.split(",") if x.strip()]
    sessions = list_session_dirs(args.sessions_root)
    if args.limit:
        sessions = sessions[: args.limit]

    args.out.mkdir(parents=True, exist_ok=True)
    master = args.out / "compare_all_lookbacks.csv"
    if args.skip_existing and master.exists():
        df = pd.read_csv(master)
        if len(df) >= len(lookbacks) * len(break_pcts):
            print(f"skip — {master} complete", flush=True)
            return 0

    brs.STACK_FLOOR_OFFSET = int(args.stack_floor_offset)
    progress_path = args.progress_file or (args.out / "progress.json")
    brs.set_sweep_progress_file(progress_path)
    print(
        f"\n=== ONE PASS: lookbacks={lookbacks} break_pcts={len(break_pcts)} "
        f"floors={len(floors)} sessions={len(sessions)} "
        f"stack_floor_offset={brs.STACK_FLOOR_OFFSET} ===\n",
        flush=True,
    )
    if args.engine == "zone_book":
        if args.stack_floor_offset:
            raise SystemExit("--engine zone_book requires --stack-floor-offset 0")
        all_results = run_zone_book(args.sessions_root, floors, break_pcts, lookbacks, sessions=sessions)
    else:
        all_results = run_stitched_rolling_ladder(
            args.sessions_root, floors, break_pcts, lookbacks, sessions=sessions
        )

    nleg = sum(len(v) for v in all_results.values())
    brs.write_sweep_progress(
        phase="write_parquet",
        session_i=len(sessions),
        session_total=len(sessions),
        legs_total=nleg,
    )

    write_trades_parquet(
        trades_frame(
            all_results,
            sessions,
            {k: {"volume_basis": "rolling_prior", "lookback": k[0]} for k in all_results},
        ),
        args.out / "trades.parquet",
    )
    for lb in lookbacks:
        write_lookback_outputs(lb, break_pcts, all_results, args.out)

    rows = []
    for lb in lookbacks:
        p = args.out / f"lookback_{lb}" / "compare_break_floor.csv"
        if p.exists():
            rows.append(pd.read_csv(p))
    if rows:
        pd.concat(rows, ignore_index=True).to_csv(master, index=False)
        print(f"\nWrote {master}", flush=True)
    brs.write_sweep_progress(
        phase="done",
        session_i=len(sessions),
        session_total=len(sessions),
        legs_total=nleg,
        extra={"out": str(args.out)},
    )
    brs.set_sweep_progress_file(None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
