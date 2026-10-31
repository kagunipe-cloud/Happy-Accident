#!/usr/bin/env python3
"""One stitched pass: Algo 1 (single T1) + 3 scale-out variants at one break_floor_pct."""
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
from backtest_revisit_stitched import (  # noqa: E402
    FLOWTERFECT_ALGOS,
    SCALE_OUT_ALGOS,
    STITCHED_SCALE_STRATEGIES,
    run_stitched_multi,
)
from stitch_chain import list_session_dirs  # noqa: E402

OUT = MCI_OUT / "flowterfect_algos"


def pnl_summary(rows: list[TradeResult]) -> dict:
    if not rows:
        return {"legs": 0, "closed": 0, "total_pnl_ticks": 0.0}
    df = pd.DataFrame([asdict(r) for r in rows])
    closed = df[df.outcome.isin(["win", "loss", "complete", "stopped"])].copy()
    if closed.empty:
        return {"legs": len(df), "closed": 0, "total_pnl_ticks": 0.0}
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
    return {
        "legs": len(df),
        "closed": len(closed),
        "total_pnl_ticks": float(closed["pnl"].sum()),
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
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--floors", default="5,10,15")
    ap.add_argument("--break-floor-pct", type=int, default=30)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument(
        "--algos",
        default=",".join(FLOWTERFECT_ALGOS),
        help="comma-separated CLI strategies (default: all four)",
    )
    ap.add_argument(
        "--volume-basis",
        default="session_final",
        choices=("session_final", "rolling_prior"),
        help="break volume denominator (rolling_volume_sweep uses rolling_prior)",
    )
    ap.add_argument("--rolling-lookback", type=int, default=20)
    args = ap.parse_args()

    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    strategies = [x.strip() for x in args.algos.split(",") if x.strip()]
    sessions = list_session_dirs(args.sessions_root)
    if args.limit:
        sessions = sessions[: args.limit]

    bp = int(args.break_floor_pct)
    print(
        f"Stitched multi-algo: break_floor_pct={bp}, strategies={strategies}, "
        f"{len(sessions)} sessions",
        flush=True,
    )
    all_rows = run_stitched_multi(
        args.sessions_root,
        floors,
        [bp],
        sessions,
        strategies=strategies,
        volume_basis=args.volume_basis,
        rolling_lookback=args.rolling_lookback,
    )

    args.out.mkdir(parents=True, exist_ok=True)
    compare = []
    for strat in strategies:
        rows = all_rows[(strat, bp)]
        label = STITCHED_SCALE_STRATEGIES.get(strat, f"algo1_tier1")
        sub = args.out / label
        trades = sub / "trades.csv"
        write_trades(rows, trades)
        if rows and strat == "single":
            summarize(rows).to_csv(sub / "summary_by_floor.csv", index=False)
        s = pnl_summary(rows)
        compare.append({"strategy": label, "cli": strat, "break_floor_pct": bp, **s, "trades_csv": str(trades)})

    pd.DataFrame(compare).to_csv(args.out / "compare_algos.csv", index=False)
    print(f"\nWrote {args.out / 'compare_algos.csv'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
