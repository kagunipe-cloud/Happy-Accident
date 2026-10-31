#!/usr/bin/env python3
"""Full stitched backtest: every zone floor in one run per break_floor_pct value."""
from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import asdict
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import MCI_OUT, TradeResult, realized_pnl_ticks, summarize  # noqa: E402
from backtest_revisit_stitched import run_stitched_multi_break  # noqa: E402
from trade_export import trades_frame, write_trades_parquet  # noqa: E402
from stitch_chain import list_session_dirs  # noqa: E402

OUT = MCI_OUT / "break_floor_sweep"

# Same ladder as backtest_revisit_stitched.py --floors default
DEFAULT_FLOORS = "5,10,15,20,30,40,50,60,70,80,90,100"
DEFAULT_BREAK_PCTS = DEFAULT_FLOORS


def summarize_run_df(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"legs": 0, "closed": 0, "total_pnl_ticks": 0.0, "avg_pnl": 0.0}
    closed = df[df.outcome.isin(["win", "loss", "complete", "stopped"])].copy()
    if closed.empty:
        return {"legs": len(df), "closed": 0, "total_pnl_ticks": 0.0, "avg_pnl": 0.0}
    closed["pnl"] = closed.apply(
        lambda r: realized_pnl_ticks(
            str(r.get("strategy", "single")),
            r.side,
            r.entry_px,
            r.exit_px,
            r.outcome,
            float(r.pnl_ticks) if pd.notna(r.get("pnl_ticks")) else 0.0,
        ),
        axis=1,
    )
    total = float(closed["pnl"].sum())
    return {
        "legs": len(df),
        "closed": len(closed),
        "total_pnl_ticks": total,
        "avg_pnl": total / len(closed),
    }


def summarize_run(rows: list[TradeResult]) -> dict:
    if not rows:
        return {"legs": 0, "closed": 0, "total_pnl_ticks": 0.0, "avg_pnl": 0.0}
    df = pd.DataFrame([asdict(r) for r in rows])
    closed = df[df.outcome.isin(["win", "loss", "complete", "stopped"])].copy()
    if closed.empty:
        return {"legs": len(df), "closed": 0, "total_pnl_ticks": 0.0, "avg_pnl": 0.0}
    closed["pnl"] = closed.apply(
        lambda r: realized_pnl_ticks(
            str(r.get("strategy", "single")),
            r.side,
            r.entry_px,
            r.exit_px,
            r.outcome,
            float(r.pnl_ticks) if pd.notna(r.get("pnl_ticks")) else 0.0,
        ),
        axis=1,
    )
    total = float(closed["pnl"].sum())
    return {
        "legs": len(df),
        "closed": len(closed),
        "total_pnl_ticks": total,
        "avg_pnl": total / len(closed),
    }


def write_trades(rows: list[TradeResult], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("")
        return
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(rows[0]).keys()))
        w.writeheader()
        for r in rows:
            w.writerow(asdict(r))


def main() -> int:
    ap = argparse.ArgumentParser(
        description="One full stitched pass per break_floor_pct; each run includes all zone floors."
    )
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--floors", default=DEFAULT_FLOORS, help="zone done%% thresholds (comma-separated)")
    ap.add_argument(
        "--break-pcts",
        default=DEFAULT_BREAK_PCTS,
        help="break_floor_pct values to sweep (comma-separated)",
    )
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--strategy", default="single", choices=["single", "scale_out"])
    ap.add_argument("--target-tier", type=int, default=1)
    ap.add_argument("--skip-existing", action="store_true")
    ap.add_argument(
        "--min-legs",
        type=int,
        default=800,
        help="with --skip-existing, skip run when trades.csv has at least this many rows",
    )
    args = ap.parse_args()

    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    pcts = [int(x) for x in args.break_pcts.split(",") if x.strip()]
    sessions = list_session_dirs(args.sessions_root)
    if args.limit:
        sessions = sessions[: args.limit]

    args.out.mkdir(parents=True, exist_ok=True)
    out_rows: list[dict] = []
    by_zone_floor: list[dict] = []

    need_pcts: list[int] = []
    for pct in pcts:
        sub = args.out / f"pct_{pct}"
        trades = sub / "trades.csv"
        if args.skip_existing and trades.exists() and trades.stat().st_size > 0:
            df = pd.read_csv(trades)
            if args.min_legs <= 0 or len(df) >= args.min_legs:
                print(f"skip break_floor_pct={pct} ({len(df)} legs)", flush=True)
                continue
        need_pcts.append(pct)

    all_rows: dict[int, list[TradeResult]] = {}
    if need_pcts:
        print(
            f"\n=== multi-break pass: {len(sessions)} sessions, "
            f"{len(floors)} zone floors, break_pcts={need_pcts} ===",
            flush=True,
        )
        all_rows = run_stitched_multi_break(
            args.sessions_root,
            floors,
            need_pcts,
            sessions,
            target_tier=args.target_tier,
            strategy=args.strategy,
        )
        write_trades_parquet(
            trades_frame(
                all_rows,
                sessions,
                {pct: {"volume_basis": "session_final", "lookback": 0} for pct in all_rows},
            ),
            args.out / "trades.parquet",
        )
        for pct, rows in all_rows.items():
            sub = args.out / f"pct_{pct}"
            trades = sub / "trades.csv"
            write_trades(rows, trades)
            if rows:
                summarize(rows).to_csv(sub / "summary_by_floor.csv", index=False)

    for pct in pcts:
        sub = args.out / f"pct_{pct}"
        trades = sub / "trades.csv"
        if pct in all_rows:
            s = summarize_run(all_rows[pct])
            floor_sum = summarize(all_rows[pct]) if all_rows[pct] else pd.DataFrame()
        elif trades.exists() and trades.stat().st_size > 0:
            df = pd.read_csv(trades)
            s = summarize_run_df(df)
            sum_path = sub / "summary_by_floor.csv"
            floor_sum = pd.read_csv(sum_path) if sum_path.exists() else pd.DataFrame()
        else:
            s = summarize_run([])
            floor_sum = pd.DataFrame()
        out_rows.append(
            {
                "break_floor_pct": pct,
                "zone_floors": args.floors,
                "strategy": args.strategy,
                "target_tier": args.target_tier,
                **s,
                "trades_csv": str(trades),
            }
        )
        if not floor_sum.empty:
            for _, r in floor_sum.iterrows():
                by_zone_floor.append(
                    {
                        "break_floor_pct": pct,
                        "floor_pct": r["floor_pct"],
                        "closed": int(r["trades"]),
                        "wins": int(r["wins"]),
                        "win_rate": float(r["win_rate"]),
                        "total_pnl_ticks": float(r["pnl_ticks"]),
                        "avg_pnl_ticks": float(r["pnl_ticks"]) / int(r["trades"])
                        if int(r["trades"])
                        else 0.0,
                    }
                )

    pd.DataFrame(out_rows).to_csv(args.out / "compare_break_floor.csv", index=False)
    if by_zone_floor:
        grid = pd.DataFrame(by_zone_floor)
        grid.to_csv(args.out / "compare_by_zone_floor.csv", index=False)
        pivot = grid.pivot_table(
            index="break_floor_pct",
            columns="floor_pct",
            values="total_pnl_ticks",
            aggfunc="first",
        )
        pivot.to_csv(args.out / "pnl_ticks_grid.csv")

    print(f"\nWrote {args.out / 'compare_break_floor.csv'}", flush=True)
    if by_zone_floor:
        print(f"Wrote {args.out / 'compare_by_zone_floor.csv'} and pnl_ticks_grid.csv", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
