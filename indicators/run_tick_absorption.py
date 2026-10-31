#!/usr/bin/env python3
"""Run tick-level absorption detection from trades + book CSVs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from indicators.absorption_hold import LevelSide
from indicators.tick_absorption import TickAbsorptionConfig, alerts_to_frame, detect_tick_absorption


def main() -> None:
    parser = argparse.ArgumentParser(description="Detect fill→replenish defense at key levels.")
    parser.add_argument("trades_csv", type=Path, help="Trades: timestamp, price, size, aggressor")
    parser.add_argument("book_csv", type=Path, help="Book: timestamp, price, side, size")
    parser.add_argument("--levels", required=True, help="Comma-separated prices, e.g. 5820.25,5810")
    parser.add_argument("--sides", default="support", choices=("both", "support", "resistance"))
    parser.add_argument("--min-filled", type=float, default=100)
    parser.add_argument("--min-replenish", type=float, default=50)
    parser.add_argument("--min-ratio", type=float, default=0.25, help="Replenish / filled")
    parser.add_argument("--tick-size", type=float, default=0.25)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    trades = pd.read_csv(args.trades_csv)
    book = pd.read_csv(args.book_csv)
    levels = [float(x.strip()) for x in args.levels.split(",") if x.strip()]
    side_map = {
        "both": frozenset({LevelSide.SUPPORT, LevelSide.RESISTANCE}),
        "support": frozenset({LevelSide.SUPPORT}),
        "resistance": frozenset({LevelSide.RESISTANCE}),
    }
    cfg = TickAbsorptionConfig(
        tick_size=args.tick_size,
        min_filled_at_level=args.min_filled,
        min_replenish_after_fill=args.min_replenish,
        min_replenish_to_filled_ratio=args.min_ratio,
    )
    alerts = detect_tick_absorption(
        trades, book, levels, config=cfg, sides=side_map[args.sides]
    )
    out = alerts_to_frame(alerts)
    if args.json:
        print(json.dumps(out.to_dict(orient="records"), default=str, indent=2))
    elif out.empty:
        print("No alerts.")
    else:
        print(out.to_string(index=False))


if __name__ == "__main__":
    main()
