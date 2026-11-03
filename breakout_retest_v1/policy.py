"""Breakout-retest v1: first return into a broken 30%+ zone, 7-20 sessions after the break."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
POLICY = json.loads((HERE / "policy.json").read_text())

LOOKBACK = POLICY["lookback"]
ZONE_FLOOR_MIN = POLICY["zone_floor_pct_min"]
BREAK_GRID = POLICY["break_grid_pct"]
CARRY_MIN, CARRY_MAX = POLICY["carry_age_min"], POLICY["carry_age_max"]
ENGINE = POLICY["engine_settings"]

# One position per physical trade: same zone, leg, side, entry print and exit print.
UNIQUE_TRADE_KEY = ["origin_session", "lo", "hi", "leg", "side", "entry_i", "exit_i"]


def book_trades(t: pd.DataFrame) -> pd.DataFrame:
    """Closed trades the policy takes, one row per physical trade."""
    t = t[t.closed & t.outcome.isin(["win", "loss"]) & (t.lookback == LOOKBACK)]
    t = t[(t.floor_pct >= ZONE_FLOOR_MIN) & t.break_floor_pct.isin(BREAK_GRID)]
    g = t.groupby(UNIQUE_TRADE_KEY, as_index=False).agg(
        pnl_ticks=("pnl_ticks", "first"),
        outcome=("outcome", "first"),
        entry_session=("entry_session", "first"),
        exit_session=("exit_session", "first"),
        entry_time=("entry_time", "first"),
        exit_time=("exit_time", "first"),
        carry_age=("carry_age", "min"),
        floor_pct=("floor_pct", "max"),
        entry_px=("entry_px", "first"),
        stop_px=("stop_px", "first"),
        target_px=("target_px", "first"),
    )
    g = g[(g.carry_age >= CARRY_MIN) & (g.carry_age <= CARRY_MAX)]
    return g.sort_values("exit_time").reset_index(drop=True)
