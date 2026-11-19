"""Flip a through_hvn trades frame: opposite side, swapped brackets, negated PnL."""
from __future__ import annotations

import pandas as pd


def flip_side(side: str) -> str:
    return "buy" if side == "sell" else "sell"


def flip_outcome(oc: str) -> str:
    if oc == "win":
        return "loss"
    if oc == "loss":
        return "win"
    return oc


def mirror_df(base: pd.DataFrame) -> pd.DataFrame:
    inv = base.copy()
    if inv.empty or "side" not in inv.columns:
        if "revisit" in inv.columns or len(inv) == 0:
            inv = inv.assign(revisit="through_hvn_inv") if len(inv) else inv
            if len(inv) == 0:
                inv["revisit"] = pd.Series(dtype=str)
        return inv
    inv["revisit"] = "through_hvn_inv"
    inv["side"] = inv["side"].map(flip_side)

    for a, b in (
        ("stop_px", "target_px"),
        ("stop_zone_lo", "target_zone_lo"),
        ("stop_zone_hi", "target_zone_hi"),
    ):
        if a in inv.columns and b in inv.columns:
            inv[a], inv[b] = base[b].copy(), base[a].copy()

    if "outcome" in inv.columns:
        inv["outcome"] = inv["outcome"].map(flip_outcome)
    if "pnl_ticks" in inv.columns:
        inv["pnl_ticks"] = -inv["pnl_ticks"].astype(float)
    if "pnl" in inv.columns:
        inv["pnl"] = -inv["pnl"].astype(float)
    return inv