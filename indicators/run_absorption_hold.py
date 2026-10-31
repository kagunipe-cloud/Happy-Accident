#!/usr/bin/env python3
"""Run absorption-hold detection on a CSV of OHLCV (+ optional delta) bars."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from indicators.absorption_hold import AbsorptionHoldConfig, LevelSide, detect_absorption_holds, events_to_frame


def main() -> None:
    parser = argparse.ArgumentParser(description="Detect defended holds under net-selling tape.")
    parser.add_argument("csv", type=Path, help="Bars CSV with timestamp, OHLCV, optional delta")
    parser.add_argument(
        "--levels",
        required=True,
        help="Comma-separated key levels high→low, e.g. 5820,5810,5800",
    )
    parser.add_argument("--timestamp-col", default="timestamp")
    parser.add_argument("--min-hold-volume", type=float, default=2_000)
    parser.add_argument("--min-hostile", type=float, default=500, help="Min hostile market volume (sells)")
    parser.add_argument("--min-absorption", type=float, default=250, help="Min opposite-side market volume (lifts/hits)")
    parser.add_argument("--min-replenish", type=float, default=0, help="Min defending-side depth replenish (when depth cols present)")
    parser.add_argument("--min-defense-score", type=float, default=250, help="Min lift + weight*replenish score")
    parser.add_argument("--replenish-weight", type=float, default=1.0, help="Replenish contracts weight in defense score")
    parser.add_argument(
        "--sides",
        default="both",
        choices=("both", "support", "resistance"),
        help="Which breach directions to scan",
    )
    parser.add_argument("--tick-size", type=float, default=0.25)
    parser.add_argument("--json", action="store_true", help="Print events as JSON")
    args = parser.parse_args()

    df = pd.read_csv(args.csv)
    if args.timestamp_col not in df.columns:
        raise SystemExit(f"missing timestamp column {args.timestamp_col!r}")
    df[args.timestamp_col] = pd.to_datetime(df[args.timestamp_col])
    bars = df.set_index(args.timestamp_col)

    levels = [float(x.strip()) for x in args.levels.split(",") if x.strip()]
    side_map = {
        "both": frozenset({LevelSide.SUPPORT, LevelSide.RESISTANCE}),
        "support": frozenset({LevelSide.SUPPORT}),
        "resistance": frozenset({LevelSide.RESISTANCE}),
    }
    cfg = AbsorptionHoldConfig(
        tick_size=args.tick_size,
        min_hold_volume=args.min_hold_volume,
        min_hostile_market_vol=args.min_hostile,
        min_absorption_market_vol=args.min_absorption,
        min_replenish_depth=args.min_replenish,
        min_defense_score=args.min_defense_score,
        replenish_weight=args.replenish_weight,
    )
    events = detect_absorption_holds(
        bars, levels, config=cfg, sides=side_map[args.sides]
    )
    out = events_to_frame(events)
    if args.json:
        print(json.dumps(out.to_dict(orient="records"), default=str, indent=2))
    else:
        if out.empty:
            print("No triggers.")
        else:
            print(out.to_string(index=False))


if __name__ == "__main__":
    main()
