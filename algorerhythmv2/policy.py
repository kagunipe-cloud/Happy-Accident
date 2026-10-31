"""AlgoRhythmV2 — AlgoRhythmV1 policy on the zone_book engine, plus a per-floor carry rule."""
from __future__ import annotations

import math

import pandas as pd

# L20 rolling book; zone floors 15/20%; break grid 5–50% (see README).
LOOKBACK = 20
ZONE_FLOORS = (15, 20)
BREAK_PCT_MIN = 0
BREAK_PCT_MAX = 50

# carry_age = sessions from the break to the revisit. Zones below the floor cut may be entered
# up to SMALL_ZONE_MAX_CARRY sessions after their break; zones at or above it never expire.
CARRY_FLOOR_CUT = 30
SMALL_ZONE_MAX_CARRY = 6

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

MIN_BREAK_OVERLAP = 3
SIZING_MAX_LOTS = 4
SIZING_OFFSET = 2

# Session tape has contiguous coverage here (see README); earlier years are sparse/gapped.
CONSISTENT_EXIT_YEARS = (2025, 2026)


def max_carry(floor_pct: int) -> float:
    return math.inf if floor_pct >= CARRY_FLOOR_CUT else SMALL_ZONE_MAX_CARRY


def break_overlap_lots(n_overlap: int) -> int:
    if n_overlap < MIN_BREAK_OVERLAP:
        return 0
    return min(max(n_overlap - SIZING_OFFSET, 1), SIZING_MAX_LOTS)


def unique_fills_with_overlap(closed: pd.DataFrame) -> pd.DataFrame:
    g = closed.groupby(list(UNIQUE_FILL_KEY), as_index=False).agg(
        break_overlap=("break_floor_pct", "nunique"),
        pnl_ticks=("pnl", "first"),
        floor_pct=("floor_pct", "first"),
        outcome=("outcome", "first"),
        trade_session=("trade_session", "first"),
        origin_session=("origin_session", "first"),
        carry_age=("carry_age", "max"),
    )
    g["lots"] = g["break_overlap"].map(break_overlap_lots)
    g["sized_pnl_ticks"] = g["lots"] * g["pnl_ticks"]
    return g


def filter_live_book(t: pd.DataFrame) -> pd.DataFrame:
    book = t[
        (t.lookback == LOOKBACK)
        & (t.floor_pct.isin(ZONE_FLOORS))
        & (t.break_floor_pct >= BREAK_PCT_MIN)
        & (t.break_floor_pct <= BREAK_PCT_MAX)
    ]
    return book[book.carry_age <= book.floor_pct.map(max_carry)].copy()
