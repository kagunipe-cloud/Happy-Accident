#!/usr/bin/env python3
"""Sample golden legs from archived red book + expected Happy Accident (mirror) for live tests.

Each record: zone geometry, neighbor bands, red/green sides & prices, bracket ticks (NT-aligned).

  .venv/bin/python3 Happy_Accident/scripts/export_golden_legs.py
  .venv/bin/python3 Happy_Accident/scripts/export_golden_legs.py --n 50 --verify-green
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
HA = ROOT / "Happy_Accident"
sys.path.insert(0, str(HA / "scripts"))

from inv_parity_lib import leg_key  # noqa: E402
from mirror_leg import mirror_df  # noqa: E402

DEFAULT_RED = HA / "results/archived_red_nov13/edges.parquet"
DEFAULT_GREEN = HA / "results/mirrored_from_nov13/edges.parquet"


def px_to_tick(px: float) -> int:
    return int(round(float(px) * 100.0))


def edge_ticks(long: bool, stop_lo: int, stop_hi: int, tgt_lo: int, tgt_hi: int) -> tuple[int, int]:
    """Matches Happy_Accident/ninjatrader/ThroughHvnBrackets.cs EdgeTicks."""
    if long:
        return stop_lo - 1, tgt_lo + 1
    return stop_hi + 1, tgt_hi - 1


def mirrored_edge_ticks(
    base_long: bool, stop_lo: int, stop_hi: int, tgt_lo: int, tgt_hi: int
) -> tuple[int, int]:
    bs, bt = edge_ticks(base_long, stop_lo, stop_hi, tgt_lo, tgt_hi)
    return bt, bs


def through_hvn_base_long(excursion: str) -> bool:
    return str(excursion).lower() != "down"


def trade_long(excursion: str, invert: bool = True) -> bool:
    base = through_hvn_base_long(excursion)
    return (not base) if invert else base


def row_brackets(row: pd.Series) -> dict:
    """Red neighbor zones from archived leg; ticks for base (red) and HA trade side."""
    exc = str(row.get("excursion", ""))
    base_long = through_hvn_base_long(exc)
    ha_long = trade_long(exc, invert=True)
    slo = px_to_tick(row["stop_zone_lo"])
    shi = px_to_tick(row["stop_zone_hi"])
    tlo = px_to_tick(row["target_zone_lo"])
    thi = px_to_tick(row["target_zone_hi"])
    red_stop, red_tgt = edge_ticks(base_long, slo, shi, tlo, thi)
    ha_stop, ha_tgt = mirrored_edge_ticks(base_long, slo, shi, tlo, thi)
    return {
        "break_was_down": exc.lower() == "down",
        "base_long": base_long,
        "trade_long_ha": ha_long,
        "stop_zone_lo": float(row["stop_zone_lo"]),
        "stop_zone_hi": float(row["stop_zone_hi"]),
        "target_zone_lo": float(row["target_zone_lo"]),
        "target_zone_hi": float(row["target_zone_hi"]),
        "red_stop_tick": red_stop,
        "red_target_tick": red_tgt,
        "ha_stop_tick": ha_stop,
        "ha_target_tick": ha_tgt,
        "red_stop_px": round(red_stop * 0.01, 4),
        "red_target_px": round(red_tgt * 0.01, 4),
        "ha_stop_px": round(ha_stop * 0.01, 4),
        "ha_target_px": round(ha_tgt * 0.01, 4),
    }


def leg_record(row: pd.Series, green_row: pd.Series | None) -> dict:
    key = leg_key(pd.DataFrame([row])).iloc[0]
    red = {
        "leg_key": key,
        "entry_session": str(row["entry_session"]),
        "entry_i": int(row["entry_i"]),
        "floor_pct": int(row["floor_pct"]),
        "break_floor_pct": int(row["break_floor_pct"]),
        "lo": float(row["lo"]),
        "hi": float(row["hi"]),
        "side": str(row["side"]),
        "entry_px": float(row["entry_px"]),
        "stop_px": float(row["stop_px"]),
        "target_px": float(row["target_px"]),
        "outcome": str(row["outcome"]),
        "pnl_ticks": float(row["pnl_ticks"]),
        "excursion": str(row.get("excursion", "")),
        "mark_1": float(row["mark_1"]) if pd.notna(row.get("mark_1")) else None,
    }
    mir = mirror_df(pd.DataFrame([row])).iloc[0]
    expected_green = {
        "side": str(mir["side"]),
        "entry_px": float(mir["entry_px"]),
        "stop_px": float(mir["stop_px"]),
        "target_px": float(mir["target_px"]),
        "outcome": str(mir["outcome"]),
        "pnl_ticks": float(mir["pnl_ticks"]),
    }
    rec = {
        "red": red,
        "expected_green": expected_green,
        "brackets": row_brackets(row),
    }
    if green_row is not None:
        rec["ship_green"] = {
            "side": str(green_row["side"]),
            "stop_px": float(green_row["stop_px"]),
            "target_px": float(green_row["target_px"]),
            "outcome": str(green_row["outcome"]),
            "pnl_ticks": float(green_row["pnl_ticks"]),
        }
        eg, sg = rec["expected_green"], rec["ship_green"]
        rec["matches_ship"] = (
            eg["side"] == sg["side"]
            and abs(eg["pnl_ticks"] - sg["pnl_ticks"]) < 1e-6
            and abs(eg["stop_px"] - sg["stop_px"]) < 1e-9
            and abs(eg["target_px"] - sg["target_px"]) < 1e-9
        )
    return rec


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--red", type=Path, default=DEFAULT_RED)
    ap.add_argument("--green", type=Path, default=DEFAULT_GREEN)
    ap.add_argument("--n", type=int, default=40, help="sample size")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--verify-green", action="store_true", help="join ship green on leg_key")
    ap.add_argument(
        "--out",
        type=Path,
        default=HA / "results/golden_legs/golden_legs.json",
    )
    args = ap.parse_args()

    if not args.red.is_file():
        raise SystemExit(f"missing red parquet: {args.red}")

    red = pd.read_parquet(args.red)
    closed = red[(red["lookback"] == 20) & (red["outcome"].isin(["win", "loss"]))].copy()
    if closed.empty:
        raise SystemExit("no closed L20 legs in red book")

    n = min(args.n, len(closed))
    sample = closed.sample(n=n, random_state=args.seed).sort_values(["entry_session", "entry_i"])

    green_by_key: dict[str, pd.Series] = {}
    if args.verify_green:
        if not args.green.is_file():
            raise SystemExit(f"--verify-green but missing: {args.green}")
        g = pd.read_parquet(args.green)
        g = g[(g["lookback"] == 20) & (g["outcome"].isin(["win", "loss"]))]
        g = g.assign(_k=leg_key(g))
        for _, row in g.iterrows():
            green_by_key[str(row["_k"])] = row

    legs = []
    for _, row in sample.iterrows():
        k = leg_key(pd.DataFrame([row])).iloc[0]
        gr = green_by_key.get(str(k)) if args.verify_green else None
        legs.append(leg_record(row, gr))

    payload = {
        "source_red": str(args.red.resolve()),
        "source_green": str(args.green.resolve()) if args.verify_green else None,
        "n": n,
        "seed": args.seed,
        "verify_green": args.verify_green,
        "matches_ship": sum(1 for x in legs if x.get("matches_ship")) if args.verify_green else None,
        "legs": legs,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"Wrote {args.out} ({n} legs)", flush=True)
    if args.verify_green:
        print(f"matches_ship: {payload['matches_ship']}/{n}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())