"""Shared helpers: leg identity and through_hvn vs through_hvn_inv parity."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

import numpy as pd

USD = 10.0


def leg_key(df: pd.DataFrame) -> pd.Series:
    """Match legs by zone geometry + entry print index (side is checked separately)."""
    return (
        df["entry_session"].astype(str)
        + "|"
        + df["origin_session"].astype(str)
        + "|"
        + df["floor_pct"].astype(str)
        + "|"
        + df["break_floor_pct"].astype(str)
        + "|"
        + df["lo"].astype(str)
        + "|"
        + df["hi"].astype(str)
        + "|"
        + df["entry_i"].astype(str)
    )


def session_name_by_index(dirs: list[Path]) -> dict[int, str]:
    out: dict[int, str] = {}
    for i, d in enumerate(dirs):
        meta = json.loads((d / "meta.json").read_text())
        out[i] = meta["session"]
    return out


def index_by_session_name(dirs: list[Path]) -> dict[str, int]:
    return {v: k for k, v in session_name_by_index(dirs).items()}


def parity_report(
    base: pd.DataFrame,
    inv: pd.DataFrame,
    *,
    entry_sessions: Iterable[str] | None = None,
    tol_ticks: float = 0.0,
    show: int = 0,
    seed: int = 0,
) -> dict:
    base = base.copy()
    inv = inv.copy()
    if inv.empty or "outcome" not in inv.columns:
        return {
            "matched": 0,
            "note": "inv book empty or missing outcome column",
            "base_closed_in_scope": int(len(base)),
            "inv_closed_in_scope": 0,
        }
    if "outcome" not in base.columns:
        return {"matched": 0, "note": "base book missing outcome column"}
    base = base[base["outcome"].isin(["win", "loss"])]
    inv = inv[inv["outcome"].isin(["win", "loss"])]
    if entry_sessions is not None:
        keep = set(entry_sessions)
        base = base[base["entry_session"].isin(keep)].copy()
        inv = inv[inv["entry_session"].isin(keep)].copy()

    cols = [
        "k",
        "entry_session",
        "floor_pct",
        "break_floor_pct",
        "side",
        "pnl_ticks",
        "stop_px",
        "target_px",
        "entry_px",
        "outcome",
        "lo",
        "hi",
    ]
    b = base.assign(k=leg_key(base))
    i = inv.assign(k=leg_key(inv))
    m = b[cols].merge(i[cols], on="k", suffixes=("_base", "_inv"), how="inner")
    if m.empty:
        return {
            "matched": 0,
            "note": "no overlapping legs on key",
            "base_closed": int(len(b)),
            "inv_closed": int(len(i)),
        }

    m["pnl_sum_ticks"] = m["pnl_ticks_base"].astype(float) + m["pnl_ticks_inv"].astype(float)
    m["diff_usd"] = m["pnl_sum_ticks"] * USD
    if tol_ticks <= 0:
        m["pnl_mirror_ok"] = m["pnl_sum_ticks"] == 0.0
    else:
        tol_usd = tol_ticks * USD
        m["pnl_mirror_ok"] = m["diff_usd"].abs() <= tol_usd
    m["side_flip_ok"] = m["side_base"] != m["side_inv"]

    out = {
        "matched": int(len(m)),
        "base_closed_in_scope": int(len(b)),
        "inv_closed_in_scope": int(len(i)),
        "base_matched_pct": round(100 * len(m) / max(len(b), 1), 2),
        "pct_pnl_mirror": round(100 * m["pnl_mirror_ok"].mean(), 2),
        "pct_opposite_side": round(100 * m["side_flip_ok"].mean(), 2),
        "mean_diff_usd": round(float(m["diff_usd"].mean()), 4),
        "max_abs_diff_usd": round(float(m["diff_usd"].abs().max()), 4),
    }
    bad = m[~m["pnl_mirror_ok"] | ~m["side_flip_ok"]]
    out["mismatch_legs"] = int(len(bad))

    if show > 0:
        sample = m.sample(n=min(show, len(m)), random_state=seed)
        rows = []
        for _, r in sample.iterrows():
            rows.append(
                {
                    "entry_session": r.get("entry_session", r.get("entry_session_base")),
                    "floor_pct": int(r["floor_pct_base"]),
                    "break_floor_pct": int(r["break_floor_pct_base"]),
                    "side_base": r["side_base"],
                    "side_inv": r["side_inv"],
                    "pnl_ticks_base": float(r["pnl_ticks_base"]),
                    "pnl_ticks_inv": float(r["pnl_ticks_inv"]),
                    "sum_ticks": float(r["pnl_sum_ticks"]),
                    "stop_base": float(r["stop_px_base"]),
                    "stop_inv": float(r["stop_px_inv"]),
                    "tgt_base": float(r["target_px_base"]),
                    "tgt_inv": float(r["target_px_inv"]),
                    "mirror_ok": bool(r["pnl_mirror_ok"] and r["side_flip_ok"]),
                }
            )
        out["sample_rows"] = rows

    return out