"""Compute one daily row from Databento GLBX.MDP3 and append to data/{ROOT}/."""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from pipeline.compute import compute_daily, compute_prem_by_expiry_side, daily_to_row
from pipeline.config import PRODUCTS
from pipeline.databento_io import fetch_and_prepare
from pipeline.env import load_project_env

load_project_env()

ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"

DAILY_COLS = [
    "date",
    "C_add",
    "C_remove",
    "P_add",
    "P_remove",
    "W_call_add",
    "W_call_remove",
    "W_put_add",
    "W_put_remove",
]
UNDERLYING_COLS = ["date", "open", "high", "low", "close", "volume"]


def _upsert_csv(path: Path, row: dict, *, date_col: str = "date", columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        df = pd.read_csv(path)
        df = df[df[date_col] != row[date_col]]
        df = pd.concat([df, pd.DataFrame([row])], ignore_index=True)
    else:
        df = pd.DataFrame([row], columns=columns)
    df = df.sort_values(date_col).reset_index(drop=True)
    df.to_csv(path, index=False)


def run_one(root: str, day: str | date, *, epsilon: float = 0.0) -> dict:
    cfg = PRODUCTS[root.upper()]
    d = day.isoformat() if isinstance(day, date) else day

    trades, sigma, fut_t, oi_expiry, ohlc, d_prev = fetch_and_prepare(root, day)
    prem_expiry = compute_prem_by_expiry_side(
        trades,
        sigma_yday=sigma,
        fut_by_ts=fut_t,
        r=cfg.r,
        epsilon=epsilon,
    )
    out = compute_daily(date=d, root=root.upper(), oi_expiry=oi_expiry, prem_expiry=prem_expiry)
    row = daily_to_row(out)

    sym_dir = DATA_DIR / root.upper()
    _upsert_csv(sym_dir / "daily.csv", row, columns=DAILY_COLS)

    if ohlc:
        ul_row = {"date": d, **ohlc}
        _upsert_csv(sym_dir / "underlying.csv", ul_row, columns=UNDERLYING_COLS)

    print(f"{root.upper()} {d}: OK (σ_ref session {d_prev.isoformat()}, trades={len(trades)})")
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Conviction OI daily pipeline (CME / Databento)")
    parser.add_argument("--root", required=True, choices=sorted(PRODUCTS.keys()), help="Product root (ES, CL)")
    parser.add_argument("--date", help="CME trade date YYYY-MM-DD (Globex session, 5pm CT roll)")
    parser.add_argument("--start", help="Backfill start trade date YYYY-MM-DD (inclusive)")
    parser.add_argument("--end", help="Backfill end trade date YYYY-MM-DD (inclusive)")
    parser.add_argument("--epsilon", type=float, default=0.0, help="Min edge for rich-only prem")
    args = parser.parse_args(argv)

    if args.date:
        run_one(args.root, args.date, epsilon=args.epsilon)
        return 0

    if not args.start or not args.end:
        parser.error("Provide --date or both --start and --end")

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if end < start:
        parser.error("--end must be on or after --start")

    cur = start
    errors = 0
    while cur <= end:
        try:
            run_one(args.root, cur.isoformat(), epsilon=args.epsilon)
        except Exception as exc:  # noqa: BLE001 — CLI should continue backfill
            print(f"{args.root.upper()} {cur.isoformat()}: SKIP ({exc})", file=sys.stderr)
            errors += 1
        cur += timedelta(days=1)

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
