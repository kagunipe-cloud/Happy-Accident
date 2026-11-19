#!/usr/bin/env python3
"""Untested-zone revisit backtest with business-done floor sweep.

Rules:
  - Zone untested until break-side volume >= break_floor_pct% of session contracts trades
    strictly above hi or below lo, then a valid paired revisit (separate from zone done floor).
  - Excursion down (volume below): long only — buy on revisit from above (prior > hi).
  - Excursion up (volume above): short only — sell on revisit from below (prior < lo).
  - Entries at 1st & 2nd business-done nodes in the zone (limit fill after revisit).
  - Long: stop loss below entry, target above (untested stack neighbors on loss/profit side).
  - Short: stop loss above entry, target below.
  - Win/loss = target vs stop touch with correct long/short geometry (skip if not placeable).
  - Floor sweep: zone done >= 10%..100% of session contracts.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
from collections import Counter
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from export_session import export_from_mbo, export_from_trades_csv, mbo_source  # noqa: E402
from prep_segment import prep_trades, TICK  # noqa: E402

MONTHS = ROOT / "data/raw/cl/months"
MCI_OUT = ROOT / "out/mci_clv0"
OVERLAP = 0.90

# Optional: Counter[str] incremented once per legs_for_revisit call (classify_revisit_legs label).
REVISIT_FUNNEL: Counter | None = None


@dataclass
class TradeResult:
    session: str
    floor_pct: int
    place: int
    lo: float
    hi: float
    business_done: int
    mark_1: float
    mark_2: float
    leg: int
    side: str
    excursion: str
    entry_px: float
    stop_px: float
    target_px: float
    stop_zone_lo: float
    stop_zone_hi: float
    target_zone_lo: float
    target_zone_hi: float
    outcome: str
    exit_px: float
    revisit_i: int
    entry_i: int
    exit_i: int
    origin_session: str = ""
    trade_session: str = ""
    stitched: bool = False
    target_tier: int = 1
    target_2_px: float = 0.0
    target_3_px: float = 0.0
    target_4_px: float = 0.0
    lots: int = 1
    pnl_ticks: float = 0.0
    strategy: str = "single"
    targets_hit: int = 0
    break_floor_pct: int = 0
    break_session: str = ""
    carry_age: int = -1


def ensure_trades(session_dir: Path, meta: dict) -> Path:
    trades = session_dir / "trades.csv"
    if trades.exists():
        return trades
    session = meta["session"]
    d = datetime.date.fromisoformat(session)
    if meta["kind"] == "mbo":
        month = MONTHS / meta["source"]
        export_from_mbo(mbo_source(month), d, trades)
    else:
        export_from_trades_csv(Path(meta["source"]), d, trades)
    return trades


def ensure_tape_bins(session_dir: Path, trades: Path) -> None:
    p_path = session_dir / "p.bin"
    c_path = session_dir / "cum.bin"
    if (
        p_path.exists()
        and c_path.exists()
        and p_path.stat().st_mtime >= trades.stat().st_mtime
        and c_path.stat().st_mtime >= trades.stat().st_mtime
    ):
        return
    prep_trades(trades, session_dir)


def load_tape(session_dir: Path, meta: dict) -> tuple[np.ndarray, np.ndarray, Path]:
    trades = ensure_trades(session_dir, meta)
    ensure_tape_bins(session_dir, trades)
    p = np.fromfile(session_dir / "p.bin", dtype=np.int32)
    cum = np.fromfile(session_dir / "cum.bin", dtype=np.int64)
    sz = np.empty_like(cum)
    sz[0] = cum[0]
    sz[1:] = np.diff(cum)
    return p, sz, trades


def load_hourly(session_dir: Path, trades_path: Path) -> pd.DataFrame:
    cache = session_dir / "hourly_1h.npz"
    if cache.exists() and cache.stat().st_mtime >= trades_path.stat().st_mtime:
        d = np.load(cache)
        return pd.DataFrame({"last_i": d["last_i"], "close": d["close"]})
    hourly = hour_closes(trades_path)
    np.savez(cache, last_i=hourly["last_i"].to_numpy(), close=hourly["close"].to_numpy())
    return hourly


def hour_closes(trades_path: Path) -> pd.DataFrame:
    df = pd.read_csv(trades_path, usecols=["ts_event", "price"])
    df["ts"] = pd.to_datetime(df["ts_event"], utc=True, format="mixed")
    df["i"] = np.arange(len(df), dtype=np.int64)
    df["pt"] = np.round(df["price"].to_numpy(dtype=float) / TICK).astype(np.int32)
    hourly = (
        df.set_index("ts")
        .resample("1h")
        .agg(last_i=("i", "last"), close=("pt", "last"))
        .dropna(subset=["last_i"])
    )
    hourly["last_i"] = hourly["last_i"].astype(int)
    hourly["close"] = hourly["close"].astype(int)
    return hourly


def break_volume_floor(session_contracts: int, break_floor_pct: int) -> int:
    """Min contracts outside [lo,hi] to confirm break (break_floor_pct of session, not zone done)."""
    return max(1, int(session_contracts * break_floor_pct / 100))


_CHUNK0 = 1 << 14
_CHUNK_MAX = 1 << 20


def _chunks(i0: int, i1: int):
    """Growing windows so early hits stay cheap on long stitched tapes."""
    step = _CHUNK0
    while i0 < i1:
        j = min(i1, i0 + step)
        yield i0, j
        i0 = j
        step = min(step * 2, _CHUNK_MAX)


def _prev_prices(p: np.ndarray, c0: int, c1: int) -> np.ndarray:
    if c0 > 0:
        return p[c0 - 1 : c1 - 1]
    return p[np.arange(c0, c1) - 1]


def first_paired_revisit(
    p: np.ndarray, lo: int, hi: int, excursion: str, start_i: int, end_i: int
) -> int | None:
    """First i in [start_i, end_i) inside [lo, hi] entered from the excursion side."""
    for c0, c1 in _chunks(max(0, start_i), min(end_i, len(p))):
        cur = p[c0:c1]
        prev = _prev_prices(p, c0, c1)
        hit = (cur >= lo) & (cur <= hi)
        hit &= (prev > hi) if excursion == "down" else (prev < lo)
        k = int(np.argmax(hit))
        if hit[k]:
            return c0 + k
    return None


def _first_outside(p: np.ndarray, start_i: int, le: int, ge: int) -> int | None:
    """First i >= start_i with p[i] <= le or p[i] >= ge."""
    for c0, c1 in _chunks(max(0, start_i), len(p)):
        seg = p[c0:c1]
        hit = (seg <= le) | (seg >= ge)
        k = int(np.argmax(hit))
        if hit[k]:
            return c0 + k
    return None


def _first_fill(p: np.ndarray, start_i: int, side: str, entry_tick: int) -> int | None:
    for c0, c1 in _chunks(max(0, start_i), len(p)):
        seg = p[c0:c1]
        hit = seg <= entry_tick if side == "buy" else seg >= entry_tick
        k = int(np.argmax(hit))
        if hit[k]:
            return c0 + k
    return None


def first_volume_excursion(
    p: np.ndarray,
    sz: np.ndarray,
    lo: int,
    hi: int,
    start_i: int,
    break_floor: int,
    end_i: int | None = None,
) -> tuple[str, int] | None:
    """First side to accumulate break_floor contracts strictly outside [lo, hi]."""
    break_floor = max(1, int(break_floor))
    return first_volume_excursions_multi(
        p, sz, lo, hi, start_i, [break_floor], end_i=end_i
    ).get(break_floor)


def first_volume_excursions_multi(
    p: np.ndarray,
    sz: np.ndarray,
    lo: int,
    hi: int,
    start_i: int,
    break_floors: list[int],
    end_i: int | None = None,
) -> dict[int, tuple[str, int]]:
    """Break volume threshold -> (excursion, exc_end_index) from outside-band volume prefix sums.

    The side whose cumulative volume reaches the threshold first wins (up on a tie index).
    end_i bounds the scan; hits at or after end_i are not reported.
    """
    thresholds = sorted({max(1, int(b)) for b in break_floors})
    end = len(p) if end_i is None else min(int(end_i), len(p))
    if not thresholds or start_i >= end:
        return {}
    th = np.asarray(thresholds, dtype=np.int64)
    open_ix = np.arange(len(th))
    base_up = 0
    base_dn = 0
    out: dict[int, tuple[str, int]] = {}
    for c0, c1 in _chunks(start_i, end):
        seg_p = p[c0:c1]
        seg_sz = sz[c0:c1]
        cum_up = np.cumsum(np.where(seg_p > hi, seg_sz, 0)) + base_up
        cum_dn = np.cumsum(np.where(seg_p < lo, seg_sz, 0)) + base_dn
        m = len(seg_p)
        t = th[open_ix]
        up_k = np.searchsorted(cum_up, t, side="left")
        dn_k = np.searchsorted(cum_dn, t, side="left")
        done = (up_k < m) | (dn_k < m)
        for j in np.flatnonzero(done):
            uk, dk = int(up_k[j]), int(dn_k[j])
            b = thresholds[int(open_ix[j])]
            if uk < m and (dk >= m or uk <= dk):
                out[b] = ("up", c0 + uk)
            else:
                out[b] = ("down", c0 + dk)
        open_ix = open_ix[~done]
        if not len(open_ix):
            break
        base_up = int(cum_up[-1])
        base_dn = int(cum_dn[-1])
    return out


def first_valid_revisits_from_excursions(
    p: np.ndarray,
    lo: int,
    hi: int,
    form_end: int,
    before_i: int,
    excursions: dict[int, tuple[str, int]],
) -> dict[int, tuple[int, str, str] | None]:
    """Paired revisit per break threshold, given precomputed excursions."""
    hits: dict[int, tuple[int, str, str] | None] = {b: None for b in excursions}
    pending = {
        b: ex for b, ex in excursions.items() if ex[1] < before_i
    }
    if not pending:
        return hits
    min_exc = min(ex[1] for ex in pending.values())
    i0 = max(form_end, min_exc + 1)
    if i0 >= before_i:
        return hits
    idx = np.arange(i0, before_i)
    cur = p[i0:before_i]
    prev = p[idx - 1]
    in_band = (cur >= lo) & (cur <= hi)
    buy_i = idx[in_band & (prev > hi)]
    sell_i = idx[in_band & (prev < lo)]
    for b, (excursion, exc_end) in pending.items():
        arr = buy_i if excursion == "down" else sell_i
        k = int(np.searchsorted(arr, exc_end + 1, side="left"))
        if k < len(arr):
            side = "buy" if excursion == "down" else "sell"
            hits[b] = (int(arr[k]), side, excursion)
    return hits


def first_valid_revisits_multi(
    p: np.ndarray,
    sz: np.ndarray,
    lo: int,
    hi: int,
    form_end: int,
    before_i: int,
    break_floors: list[int],
) -> dict[int, tuple[int, str, str] | None]:
    excs = first_volume_excursions_multi(p, sz, lo, hi, form_end, break_floors)
    return first_valid_revisits_from_excursions(p, lo, hi, form_end, before_i, excs)


def first_hour_excursion(hourly: pd.DataFrame, lo: int, hi: int, start_i: int) -> tuple[str, int] | None:
    for row in hourly.itertuples():
        if row.last_i < start_i:
            continue
        if row.close > hi:
            return "up", int(row.last_i)
        if row.close < lo:
            return "down", int(row.last_i)
    return None


def had_revisit_before(p: np.ndarray, lo: int, hi: int, after_i: int, before_i: int) -> bool:
    for c0, c1 in _chunks(max(0, after_i + 1), min(before_i, len(p))):
        cur = p[c0:c1]
        prev = _prev_prices(p, c0, c1)
        if ((cur >= lo) & (cur <= hi) & ((prev > hi) | (prev < lo))).any():
            return True
    return False


def zone_still_untested_at(
    p: np.ndarray,
    sz: np.ndarray,
    lo: int,
    hi: int,
    form_end: int,
    before_i: int,
    break_floor: int,
) -> bool:
    """Untested = no valid test yet (break volume outside, then paired revisit inside)."""
    return (
        first_valid_revisit_before(p, sz, lo, hi, form_end, before_i, break_floor) is None
    )


def first_valid_revisit_before(
    p: np.ndarray,
    sz: np.ndarray,
    lo: int,
    hi: int,
    form_end: int,
    before_i: int,
    break_floor: int,
) -> tuple[int, str, str] | None:
    exc = first_volume_excursion(p, sz, lo, hi, form_end, break_floor, end_i=before_i)
    if exc is None:
        return None
    excursion, exc_end = exc
    if exc_end >= before_i:
        return None
    i = first_paired_revisit(p, lo, hi, excursion, exc_end + 1, before_i)
    if i is None:
        return None
    return i, ("buy" if excursion == "down" else "sell"), excursion


def first_valid_revisit(
    p: np.ndarray,
    sz: np.ndarray,
    lo: int,
    hi: int,
    form_end: int,
    break_floor: int,
) -> tuple[int, str, str] | None:
    return first_valid_revisit_before(p, sz, lo, hi, form_end, len(p), break_floor)


def paired_revisit_after(
    p: np.ndarray,
    hourly: pd.DataFrame,
    lo: int,
    hi: int,
    excursion: str,
    start_i: int,
    before_i: int,
) -> tuple[int, str, str] | None:
    """First paired revisit in [start_i, before_i). start_i is usually exc_end+1 (global)."""
    if start_i >= before_i:
        return None
    i = first_paired_revisit(p, lo, hi, excursion, start_i, before_i)
    if i is None:
        return None
    return i, ("buy" if excursion == "down" else "sell"), excursion


def session_at_index(segments: list[tuple[str, int, int]], i: int) -> str:
    for name, i0, i1 in segments:
        if i0 <= i < i1:
            return name
    return segments[-1][0] if segments else ""


def profit_target_ticks(
    p: np.ndarray,
    sz: np.ndarray,
    ordered: pd.DataFrame,
    idx: int,
    excursion: str,
    before_i: int,
    tier: int,
    break_floor: int,
    *,
    form_end_i: int | None = None,
) -> tuple[int, pd.Series] | None:
    direction = "up" if excursion == "down" else "down"
    row = nth_untested_in_stack(
        p,
        sz,
        ordered,
        idx,
        direction,
        before_i,
        tier,
        break_floor,
        form_end_i=form_end_i,
    )
    if row is None:
        return None
    if excursion == "down":
        return int(row.lo) + 1, row
    return int(row.hi) - 1, row


def resolve_stop_and_targets(
    p: np.ndarray,
    sz: np.ndarray,
    ordered: pd.DataFrame,
    idx: int,
    excursion: str,
    before_i: int,
    break_floor: int,
    *,
    form_end_i: int | None = None,
    n_targets: int = 4,
) -> tuple[int, pd.Series, list[int], list[pd.Series]] | None:
    if excursion == "down":
        stop_row = stack_neighbor(
            p, sz, ordered, idx, "down", before_i, break_floor, form_end_i=form_end_i
        )
    else:
        stop_row = stack_neighbor(
            p, sz, ordered, idx, "up", before_i, break_floor, form_end_i=form_end_i
        )
    if stop_row is None:
        return None
    stop_tick = (int(stop_row.lo) - 1) if excursion == "down" else (int(stop_row.hi) + 1)
    ticks: list[int] = []
    tgt_rows: list[pd.Series] = []
    for tier in range(1, n_targets + 1):
        hit = profit_target_ticks(
            p,
            sz,
            ordered,
            idx,
            excursion,
            before_i,
            tier,
            break_floor,
            form_end_i=form_end_i,
        )
        if hit is None:
            return None
        ticks.append(hit[0])
        tgt_rows.append(hit[1])
    return stop_tick, stop_row, ticks, tgt_rows


def _scale_pnl_ticks(side: str, entry_px: float, exit_px: float, qty: int) -> float:
    if side == "buy":
        return (exit_px - entry_px) * 100.0 * qty
    return (entry_px - exit_px) * 100.0 * qty


def _stop_hit(side: str, px: float, stop_px: float) -> bool:
    return px <= stop_px if side == "buy" else px >= stop_px


def _target_hit(side: str, px: float, target_px: float) -> bool:
    return px >= target_px if side == "buy" else px <= target_px


def _scale_out_valid(side: str, entry_px: float, stop_px: float, target_pxs: list[float]) -> bool:
    if not target_pxs:
        return False
    t1 = target_pxs[0]
    if side == "buy":
        return stop_px < entry_px - TICK / 2 and t1 > entry_px + TICK / 2
    return stop_px > entry_px + TICK / 2 and t1 < entry_px - TICK / 2


def _active_stop(
    entry_px: float,
    initial_stop_px: float,
    target_pxs: list[float],
    targets_hit: int,
    scale_mode: str,
) -> float:
    """Stop for remaining lots after targets_hit targets have been peeled."""
    if scale_mode == "fixed" or targets_hit == 0:
        return initial_stop_px
    if scale_mode == "be_after_t1":
        return entry_px
    # ratchet: after T1 -> entry; after T2 -> T1; after T3 -> T2
    if targets_hit == 1:
        return entry_px
    return target_pxs[targets_hit - 2]


def _scale_out_manage(
    p: np.ndarray,
    *,
    side: str,
    entry_px: float,
    initial_stop_px: float,
    target_pxs: list[float],
    entry_i: int,
    start_i: int,
    lots: int,
    targets_hit: int,
    pnl_so_far: float,
    scale_mode: str = "fixed",
) -> tuple[str, float, int, int, int, float]:
    """Manage filled scale-out from start_i. Returns outcome, pnl_ticks, entry_i, exit_i, targets_hit, exit_px."""
    next_t = targets_hit
    pnl = pnl_so_far
    n = len(p)
    cur = max(start_i, entry_i)
    last_px = p[n - 1] / 100.0 if cur < n else entry_px

    while cur < n:
        remaining = lots - next_t
        active_stop = _active_stop(entry_px, initial_stop_px, target_pxs, next_t, scale_mode)
        tgt = target_pxs[next_t] if next_t < len(target_pxs) else None
        i = _first_scale_event(p, cur, side, active_stop, tgt)
        if i is None:
            break
        px = p[i] / 100.0
        if _stop_hit(side, px, active_stop):
            pnl += _scale_pnl_ticks(side, entry_px, active_stop, remaining)
            return "stopped", pnl, entry_i, i, next_t, active_stop
        pnl += _scale_pnl_ticks(side, entry_px, tgt, 1)
        next_t += 1
        if lots - next_t == 0:
            return "complete", pnl, entry_i, i, next_t, target_pxs[-1]
        cur = i + 1
    return "open", pnl, entry_i, n - 1, next_t, last_px


def _first_scale_event(
    p: np.ndarray, start_i: int, side: str, stop_px: float, target_px: float | None
) -> int | None:
    """First print hitting the active stop or the next target (float compare, same as per-print loop)."""
    for c0, c1 in _chunks(start_i, len(p)):
        px = p[c0:c1] / 100.0
        if side == "buy":
            hit = px <= stop_px
            if target_px is not None:
                hit |= px >= target_px
        else:
            hit = px >= stop_px
            if target_px is not None:
                hit |= px <= target_px
        k = int(np.argmax(hit))
        if hit[k]:
            return c0 + k
    return None


def simulate_scale_out(
    p: np.ndarray,
    *,
    side: str,
    entry_tick: int,
    stop_tick: int,
    target_ticks: list[int],
    from_i: int,
    lots: int = 4,
    scale_mode: str = "fixed",
) -> tuple[str, float, int, int, int, float]:
    entry_px = entry_tick / 100.0
    stop_px = stop_tick / 100.0
    target_pxs = [t / 100.0 for t in target_ticks]
    if not _scale_out_valid(side, entry_px, stop_px, target_pxs):
        return "skip", 0.0, from_i, from_i, 0, entry_px

    entry_i = _first_fill(p, from_i, side, entry_tick)
    if entry_i is None:
        return "no_fill", 0.0, from_i, len(p) - 1, 0, entry_px

    return _scale_out_manage(
        p,
        side=side,
        entry_px=entry_px,
        initial_stop_px=stop_px,
        target_pxs=target_pxs,
        entry_i=entry_i,
        start_i=entry_i,
        lots=lots,
        targets_hit=0,
        pnl_so_far=0.0,
        scale_mode=scale_mode,
    )


def simulate_scale_out_after_fill(
    p: np.ndarray,
    *,
    side: str,
    entry_px: float,
    initial_stop_px: float,
    target_pxs: list[float],
    entry_i: int,
    start_i: int,
    lots: int,
    targets_hit: int,
    pnl_so_far: float,
    scale_mode: str = "fixed",
) -> tuple[str, float, int, int, int, float]:
    return _scale_out_manage(
        p,
        side=side,
        entry_px=entry_px,
        initial_stop_px=initial_stop_px,
        target_pxs=target_pxs,
        entry_i=entry_i,
        start_i=start_i,
        lots=lots,
        targets_hit=targets_hit,
        pnl_so_far=pnl_so_far,
        scale_mode=scale_mode,
    )


SCALE_STRATEGY_MODES: dict[str, str] = {
    "scale_out_4": "fixed",
    "scale_out_be_t1": "be_after_t1",
    "scale_out_ratchet": "ratchet",
}


def scale_mode_for_strategy(strategy: str) -> str:
    return SCALE_STRATEGY_MODES.get(strategy, "fixed")


def is_scale_out_strategy(strategy: str) -> bool:
    return strategy in SCALE_STRATEGY_MODES


def legs_for_revisit_scale_out(
    p: np.ndarray,
    sz: np.ndarray,
    hourly: pd.DataFrame,
    *,
    ordered: pd.DataFrame,
    row,
    place_i: int,
    marks: list[int],
    floor_pct: int,
    rev: int,
    side: str,
    excursion: str,
    label_session: str,
    origin_session: str,
    trade_session: str,
    stitched: bool,
    form_end_offset: int = 0,
    lots: int = 4,
    entry_mark_index: int = 0,
    strategy: str = "scale_out_4",
    break_floor: int = 1,
    break_floor_pct: int = 0,
) -> list[TradeResult]:
    """Four lots at one entry; scale 1 lot off at targets 1–4."""
    scale_mode = scale_mode_for_strategy(strategy)
    lo, hi = int(row.lo), int(row.hi)
    idx = row.Index
    form_end_i = int(row.b) + form_end_offset
    resolved = resolve_stop_and_targets(
        p,
        sz,
        ordered,
        idx,
        excursion,
        rev,
        break_floor,
        form_end_i=form_end_i,
        n_targets=4,
    )
    if resolved is None:
        return []
    stop_tick, stop_row, target_ticks, tgt_rows = resolved
    mk = marks[entry_mark_index]
    outcome, pnl, entry_i, exit_i, targets_hit, exit_px = simulate_scale_out(
        p,
        side=side,
        entry_tick=mk,
        stop_tick=stop_tick,
        target_ticks=target_ticks,
        from_i=rev,
        lots=lots,
        scale_mode=scale_mode,
    )
    if outcome in ("skip", "no_fill"):
        return []

    t1, t2, t3, t4 = (t / 100.0 for t in target_ticks)
    return [
        TradeResult(
            session=label_session,
            floor_pct=floor_pct,
            place=place_i,
            lo=lo / 100.0,
            hi=hi / 100.0,
            business_done=int(row.done),
            mark_1=marks[0] / 100.0,
            mark_2=marks[1] / 100.0,
            leg=1,
            side=side,
            excursion=excursion,
            entry_px=mk / 100.0,
            stop_px=stop_tick / 100.0,
            target_px=t1,
            stop_zone_lo=int(stop_row.lo) / 100.0,
            stop_zone_hi=int(stop_row.hi) / 100.0,
            target_zone_lo=int(tgt_rows[0].lo) / 100.0,
            target_zone_hi=int(tgt_rows[0].hi) / 100.0,
            outcome=outcome,
            exit_px=exit_px,
            revisit_i=rev,
            entry_i=entry_i,
            exit_i=exit_i,
            origin_session=origin_session,
            trade_session=trade_session,
            stitched=stitched,
            target_tier=0,
            target_2_px=t2,
            target_3_px=t3,
            target_4_px=t4,
            lots=lots,
            pnl_ticks=pnl,
            strategy=strategy,
            targets_hit=targets_hit,
            break_floor_pct=break_floor_pct,
        )
    ]


def stack_floor_for_entry(entry_floor_pct: int, offset: int = 5) -> int:
    """Stop/target stack uses a lower zone floor (e.g. entry 15% → stack 10%)."""
    return max(5, int(entry_floor_pct) - int(offset))


def row_form_end_i(row, form_end_i_override: int | None = None) -> int:
    """Print index where zone formation ended (global on stitched tape when annotated)."""
    if isinstance(row, pd.Series):
        if "form_end_global" in row.index and pd.notna(row["form_end_global"]):
            return int(row["form_end_global"])
        b = int(row["b"])
    else:
        feg = getattr(row, "form_end_global", None)
        if feg is not None:
            return int(feg)
        b = int(row.b)
    if form_end_i_override is not None:
        return form_end_i_override
    return b


def stack_walk_form_end_override(stack_ord: pd.DataFrame, form_end_i: int | None) -> int | None:
    """Per-neighbor form ends when stack rows carry form_end_global (stitched multi-session)."""
    if isinstance(stack_ord, pd.DataFrame) and "form_end_global" in stack_ord.columns:
        return None
    return form_end_i


def band_stack_index(
    ordered: pd.DataFrame, lo: int, hi: int, origin_session: str | None = None
) -> int | None:
    m = (ordered["lo"].astype(int) == int(lo)) & (ordered["hi"].astype(int) == int(hi))
    if origin_session and "session" in ordered.columns:
        mo = m & (ordered["session"] == origin_session)
        if mo.any():
            return int(ordered.index[mo][0])
    if not m.any():
        return None
    return int(ordered.index[m][0])


def classify_revisit_legs(
    p: np.ndarray,
    sz: np.ndarray,
    ordered: pd.DataFrame,
    row,
    marks: list[int],
    rev: int,
    side: str,
    excursion: str,
    break_floor: int,
    *,
    form_end_offset: int = 0,
    ordered_stack: pd.DataFrame | None = None,
    origin_session: str | None = None,
) -> str:
    """Why a valid revisit did or did not produce trade leg(s). One label per revisit attempt."""
    if len(marks) < 2:
        return "few_marks"
    lo, hi = int(row.lo), int(row.hi)
    stack_ord = ordered_stack if ordered_stack is not None else ordered
    stack_idx = band_stack_index(stack_ord, lo, hi, origin_session)
    if stack_idx is None:
        return "missing_stack_band"
    form_end_i = int(row.b) + form_end_offset
    fe = stack_walk_form_end_override(stack_ord, form_end_i)
    if excursion == "down":
        stop_row = stack_neighbor(
            p, sz, stack_ord, stack_idx, "down", rev, break_floor, form_end_i=fe
        )
        tgt_row = nth_untested_in_stack(
            p, sz, stack_ord, stack_idx, "up", rev, 1, break_floor, form_end_i=fe
        )
        if stop_row is None:
            return "missing_stop"
        if tgt_row is None:
            return "missing_target"
        stop_tick = int(stop_row.lo) - 1
        target_tick = int(tgt_row.lo) + 1
    else:
        stop_row = stack_neighbor(
            p, sz, stack_ord, stack_idx, "up", rev, break_floor, form_end_i=fe
        )
        tgt_row = nth_untested_in_stack(
            p, sz, stack_ord, stack_idx, "down", rev, 1, break_floor, form_end_i=fe
        )
        if stop_row is None:
            return "missing_stop"
        if tgt_row is None:
            return "missing_target"
        stop_tick = int(stop_row.hi) + 1
        target_tick = int(tgt_row.hi) - 1

    outcomes: list[str] = []
    for mk in marks[:2]:
        outcome, _, _, _ = simulate_leg(
            p,
            side=side,
            entry_tick=mk,
            stop_tick=stop_tick,
            target_tick=target_tick,
            from_i=rev,
        )
        outcomes.append(outcome)
    if not outcomes:
        return "no_legs"
    if all(o == "skip" for o in outcomes):
        return "bad_geometry"
    if all(o == "no_fill" for o in outcomes):
        return "no_fill"
    if any(o in ("win", "loss", "open") for o in outcomes):
        return "trade"
    return "other"


def legs_for_revisit(
    p: np.ndarray,
    sz: np.ndarray,
    hourly: pd.DataFrame,
    *,
    ordered: pd.DataFrame,
    row,
    place_i: int,
    marks: list[int],
    floor_pct: int,
    rev: int,
    side: str,
    excursion: str,
    label_session: str,
    origin_session: str,
    trade_session: str,
    stitched: bool,
    form_end_offset: int = 0,
    target_tier: int = 1,
    break_floor: int = 1,
    break_floor_pct: int = 0,
    ordered_stack: pd.DataFrame | None = None,
) -> list[TradeResult]:
    lo, hi = int(row.lo), int(row.hi)
    stack_ord = ordered_stack if ordered_stack is not None else ordered
    osess = origin_session if stitched else None
    stack_idx = band_stack_index(stack_ord, lo, hi, osess)
    if stack_idx is None:
        return []
    if REVISIT_FUNNEL is not None:
        REVISIT_FUNNEL[
            classify_revisit_legs(
                p,
                sz,
                ordered,
                row,
                marks,
                rev,
                side,
                excursion,
                break_floor,
                form_end_offset=form_end_offset,
                ordered_stack=ordered_stack,
                origin_session=osess,
            )
        ] += 1
    form_end_i = int(row.b) + form_end_offset
    fe = stack_walk_form_end_override(stack_ord, form_end_i)
    if excursion == "down":
        stop_row = stack_neighbor(
            p, sz, stack_ord, stack_idx, "down", rev, break_floor, form_end_i=fe
        )
        tgt_row = nth_untested_in_stack(
            p,
            sz,
            stack_ord,
            stack_idx,
            "up",
            rev,
            target_tier,
            break_floor,
            form_end_i=fe,
        )
        if stop_row is None or tgt_row is None:
            return []
    else:
        stop_row = stack_neighbor(
            p, sz, stack_ord, stack_idx, "up", rev, break_floor, form_end_i=fe
        )
        tgt_row = nth_untested_in_stack(
            p,
            sz,
            stack_ord,
            stack_idx,
            "down",
            rev,
            target_tier,
            break_floor,
            form_end_i=fe,
        )
        if stop_row is None or tgt_row is None:
            return []

    return legs_from_stop_target(
        p,
        stop_row=stop_row,
        tgt_row=tgt_row,
        lo=lo,
        hi=hi,
        business_done=int(row.done),
        place_i=place_i,
        marks=marks,
        floor_pct=floor_pct,
        rev=rev,
        side=side,
        excursion=excursion,
        label_session=label_session,
        origin_session=origin_session,
        trade_session=trade_session,
        stitched=stitched,
        target_tier=target_tier,
        break_floor_pct=break_floor_pct,
    )


def legs_from_stop_target(
    p: np.ndarray,
    *,
    stop_row,
    tgt_row,
    lo: int,
    hi: int,
    business_done: int,
    place_i: int,
    marks: list[int],
    floor_pct: int,
    rev: int,
    side: str,
    excursion: str,
    label_session: str,
    origin_session: str,
    trade_session: str,
    stitched: bool,
    target_tier: int = 1,
    break_floor_pct: int = 0,
    break_session: str = "",
    carry_age: int = -1,
    stop_tick: int | None = None,
    target_tick: int | None = None,
    only_leg: int | None = None,
    through_fill: bool = False,
) -> list[TradeResult]:
    """Single-strategy legs at the top two marks, given the stop and target zones.

    Default placement: stop one tick past the stop zone's far edge, target one tick past the
    target zone's near edge. stop_tick / target_tick override the placement.
    """
    if side == "buy":
        default_stop, default_target = int(stop_row.lo) - 1, int(tgt_row.lo) + 1
    else:
        default_stop, default_target = int(stop_row.hi) + 1, int(tgt_row.hi) - 1
    stop_tick = default_stop if stop_tick is None else int(stop_tick)
    target_tick = default_target if target_tick is None else int(target_tick)

    out: list[TradeResult] = []
    for leg, mk in enumerate(marks[:2], start=1):
        if only_leg is not None and leg != only_leg:
            continue
        if through_fill:
            outcome, exit_px, entry_i, exit_i = simulate_leg_through_at_revisit(
                p,
                side=side,
                rev=rev,
                stop_tick=stop_tick,
                target_tick=target_tick,
            )
        else:
            outcome, exit_px, entry_i, exit_i = simulate_leg(
                p,
                side=side,
                entry_tick=mk,
                stop_tick=stop_tick,
                target_tick=target_tick,
                from_i=rev,
            )
        if outcome in ("skip", "no_fill"):
            continue
        entry_px = int(p[entry_i]) / 100.0 if through_fill else mk / 100.0
        pnl = realized_pnl_ticks("single", side, entry_px, exit_px, outcome)
        out.append(
            TradeResult(
                session=label_session,
                floor_pct=floor_pct,
                place=place_i,
                lo=lo / 100.0,
                hi=hi / 100.0,
                business_done=business_done,
                mark_1=marks[0] / 100.0,
                mark_2=marks[1] / 100.0,
                leg=leg,
                side=side,
                excursion=excursion,
                entry_px=entry_px,
                stop_px=stop_tick / 100.0,
                target_px=target_tick / 100.0,
                stop_zone_lo=int(stop_row.lo) / 100.0,
                stop_zone_hi=int(stop_row.hi) / 100.0,
                target_zone_lo=int(tgt_row.lo) / 100.0,
                target_zone_hi=int(tgt_row.hi) / 100.0,
                outcome=outcome,
                exit_px=exit_px,
                revisit_i=rev,
                entry_i=entry_i,
                exit_i=exit_i,
                origin_session=origin_session,
                trade_session=trade_session,
                stitched=stitched,
                target_tier=target_tier,
                break_floor_pct=break_floor_pct,
                pnl_ticks=pnl,
                break_session=break_session,
                carry_age=carry_age,
            )
        )
    return out


def adjacent_places(places: pd.DataFrame, lo: int, hi: int) -> tuple[pd.Series | None, pd.Series | None]:
    """Next place above/below in price-sorted stack (allows overlap)."""
    ordered = places.sort_values(["lo", "hi"]).reset_index(drop=True)
    hit = None
    for i, row in ordered.iterrows():
        if int(row.lo) == lo and int(row.hi) == hi:
            hit = i
            break
    if hit is None:
        # fallback: closest by overlap with this box
        mid = (lo + hi) / 2
        ordered = ordered.assign(mid=(ordered.lo + ordered.hi) / 2).sort_values("mid")
        for i, row in ordered.iterrows():
            if int(row.lo) == lo and int(row.hi) == hi:
                hit = i
                break
        ordered = places.sort_values(["lo", "hi"]).reset_index(drop=True)
    if hit is None:
        return None, None
    up = ordered.iloc[hit + 1] if hit + 1 < len(ordered) else None
    dn = ordered.iloc[hit - 1] if hit > 0 else None
    return up, dn


def first_untested_in_stack(
    p: np.ndarray,
    sz: np.ndarray,
    ordered: pd.DataFrame,
    idx: int,
    direction: str,
    before_i: int,
    break_floor: int,
    *,
    form_end_i: int | None = None,
) -> pd.Series | None:
    """Walk up/down the price stack; skip tested places; return first still-untested."""
    indices = range(idx + 1, len(ordered)) if direction == "up" else range(idx - 1, -1, -1)
    for j in indices:
        row = ordered.iloc[j]
        form_end = row_form_end_i(row, form_end_i)
        if zone_still_untested_at(
            p, sz, int(row.lo), int(row.hi), form_end, before_i, break_floor
        ):
            return row
    return None


# alias
stack_neighbor = first_untested_in_stack


def nth_untested_in_stack(
    p: np.ndarray,
    sz: np.ndarray,
    ordered: pd.DataFrame,
    idx: int,
    direction: str,
    before_i: int,
    tier: int,
    break_floor: int,
    *,
    form_end_i: int | None = None,
) -> pd.Series | None:
    """Nth still-untested zone in stack direction (tier 1 = nearest profit-side neighbor)."""
    if tier < 1:
        return None
    indices = range(idx + 1, len(ordered)) if direction == "up" else range(idx - 1, -1, -1)
    found = 0
    for j in indices:
        row = ordered.iloc[j]
        form_end = row_form_end_i(row, form_end_i)
        if zone_still_untested_at(
            p, sz, int(row.lo), int(row.hi), form_end, before_i, break_floor
        ):
            found += 1
            if found == tier:
                return row
    return None


def top_marks(p: np.ndarray, sz: np.ndarray, a: int, b: int, n: int = 2) -> list[int]:
    w = np.bincount(p[a:b] - p[a:b].min(), weights=sz[a:b])
    idx = np.where(w > 0)[0]
    if len(idx) == 0:
        return []
    order = idx[np.argsort(-w[idx])]
    base = int(p[a:b].min())
    return [int(base + j) for j in order[:n]]


def assign_places(z: pd.DataFrame) -> pd.Series:
    n = len(z)
    first = z["a"].to_numpy()
    last = z["b"].to_numpy() - 1
    par = list(range(n))

    def find(x: int) -> int:
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    if n > 1:
        f = first.astype(np.int64)
        l_ = last.astype(np.int64)
        inter = np.maximum(0, np.minimum.outer(l_, l_) - np.maximum.outer(f, f))
        union = np.maximum.outer(l_, l_) - np.minimum.outer(f, f)
        with np.errstate(divide="ignore", invalid="ignore"):
            linked = (union != 0) & (inter / np.where(union == 0, 1, union) >= OVERLAP)
        ii, jj = np.nonzero(np.triu(linked, k=1))
        for i, j in zip(ii.tolist(), jj.tolist()):
            par[find(i)] = find(j)
    return pd.Series([find(i) for i in range(n)], index=z.index)


def pick_places(z: pd.DataFrame) -> pd.DataFrame:
    z = z.copy()
    z["place_id"] = assign_places(z)
    idx = z.groupby("place_id")["done"].idxmax()
    return z.loc[idx].reset_index(drop=True)


def simulate_leg_through_at_revisit(
    p: np.ndarray,
    *,
    side: str,
    rev: int,
    stop_tick: int,
    target_tick: int,
) -> tuple[str, float, int, int]:
    """Fill at the through-retest print (revisit index); no limit look-ahead from rev."""
    entry_tick = int(p[rev])
    entry_px = entry_tick / 100.0
    stop_px = stop_tick / 100.0
    target_px = target_tick / 100.0
    if side == "buy":
        if not (stop_px < entry_px - TICK / 2 and target_px > entry_px + TICK / 2):
            return "skip", entry_px, rev, rev
    elif not (stop_px > entry_px + TICK / 2 and target_px < entry_px - TICK / 2):
        return "skip", entry_px, rev, rev
    return simulate_leg_after_fill(
        p,
        side=side,
        entry_tick=entry_tick,
        stop_tick=stop_tick,
        target_tick=target_tick,
        entry_i=rev,
        start_i=rev,
    )


def simulate_leg(
    p: np.ndarray,
    *,
    side: str,
    entry_tick: int,
    stop_tick: int,
    target_tick: int,
    from_i: int,
) -> tuple[str, float, int, int]:
    entry_px = entry_tick / 100.0
    stop_px = stop_tick / 100.0
    target_px = target_tick / 100.0

    if side == "buy":
        if not (stop_px < entry_px - TICK / 2 and target_px > entry_px + TICK / 2):
            return "skip", entry_px, from_i, from_i
    elif not (stop_px > entry_px + TICK / 2 and target_px < entry_px - TICK / 2):
        return "skip", entry_px, from_i, from_i

    entry_i = _first_fill(p, from_i, side, entry_tick)
    if entry_i is None:
        return "no_fill", entry_px, from_i, len(p) - 1
    return simulate_leg_after_fill(
        p,
        side=side,
        entry_tick=entry_tick,
        stop_tick=stop_tick,
        target_tick=target_tick,
        entry_i=entry_i,
        start_i=entry_i,
    )


def simulate_leg_after_fill(
    p: np.ndarray,
    *,
    side: str,
    entry_tick: int,
    stop_tick: int,
    target_tick: int,
    entry_i: int,
    start_i: int,
) -> tuple[str, float, int, int]:
    """Continue an already-filled leg from start_i through end of tape."""
    entry_px = entry_tick / 100.0
    stop_px = stop_tick / 100.0
    target_px = target_tick / 100.0

    i0 = max(start_i, entry_i)
    if side == "buy":
        i = _first_outside(p, i0, stop_tick, target_tick)
        if i is None:
            return "open", entry_px, entry_i, len(p) - 1
        if p[i] <= stop_tick:
            return "loss", stop_px, entry_i, i
        return "win", target_px, entry_i, i
    i = _first_outside(p, i0, target_tick, stop_tick)
    if i is None:
        return "open", entry_px, entry_i, len(p) - 1
    if p[i] >= stop_tick:
        return "loss", stop_px, entry_i, i
    return "win", target_px, entry_i, i


def backtest_session(session_dir: Path, floors: list[int], break_floor_pct: int = 5) -> list[TradeResult]:
    meta = json.loads((session_dir / "meta.json").read_text())
    session = meta["session"]
    total = int(meta["contracts"])
    break_vol = break_volume_floor(total, break_floor_pct)
    p, sz, trades_path = load_tape(session_dir, meta)
    hourly = load_hourly(session_dir, trades_path)
    z_all = pd.read_csv(session_dir / "z_all.csv")
    results: list[TradeResult] = []

    for floor_pct in floors:
        floor = int(total * floor_pct / 100)
        z = z_all[z_all["done"] >= floor].copy()
        if z.empty:
            continue
        places = pick_places(z)
        ordered = places.sort_values(["lo", "hi"], kind="mergesort").reset_index(drop=True)

        for place_i, row in enumerate(ordered.itertuples(), start=1):
            lo, hi = int(row.lo), int(row.hi)
            a, b = int(row.a), int(row.b)
            marks = top_marks(p, sz, a, b, 2)
            if len(marks) < 2:
                continue

            hit = first_valid_revisit(p, sz, lo, hi, b, break_vol)
            if hit is None:
                continue
            rev, side, excursion = hit
            if side == "buy" and excursion != "down":
                continue
            if side == "sell" and excursion != "up":
                continue

            results.extend(
                legs_for_revisit(
                    p,
                    sz,
                    hourly,
                    ordered=ordered,
                    row=row,
                    place_i=place_i,
                    marks=marks,
                    floor_pct=floor_pct,
                    rev=rev,
                    side=side,
                    excursion=excursion,
                    label_session=session,
                    origin_session=session,
                    trade_session=session,
                    stitched=False,
                    break_floor=break_vol,
                    break_floor_pct=break_floor_pct,
                )
            )

    return results


def _backtest_session_worker(session_dir_str: str, floors: list[int], break_floor_pct: int) -> list[dict]:
    rows = backtest_session(Path(session_dir_str), floors, break_floor_pct)
    return [asdict(r) for r in rows]


def leg_pnl_ticks(side: str, entry_px: float, exit_px: float, outcome: str) -> float:
    if outcome not in ("win", "loss"):
        return 0.0
    if side == "buy":
        return (exit_px - entry_px) * 100.0
    return (entry_px - exit_px) * 100.0


def realized_pnl_ticks(
    strategy: str,
    side: str,
    entry_px: float,
    exit_px: float,
    outcome: str,
    stored_pnl_ticks: float = 0.0,
) -> float:
    """Per-leg tick P&L: single-leg from prices; scale-out from simulator totals when closed."""
    if is_scale_out_strategy(strategy) and outcome in ("complete", "stopped"):
        return float(stored_pnl_ticks)
    return leg_pnl_ticks(side, entry_px, exit_px, outcome)


def summarize(rows: list[TradeResult]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(asdict(r) for r in rows)
    closed = df[df.outcome.isin(["win", "loss"])].copy()
    if closed.empty:
        return pd.DataFrame()

    closed["pnl_ticks"] = closed.apply(
        lambda r: leg_pnl_ticks(r.side, r.entry_px, r.exit_px, r.outcome), axis=1
    )
    summary = (
        closed.groupby("floor_pct")
        .agg(
            trades=("outcome", "size"),
            wins=("outcome", lambda s: (s == "win").sum()),
            pnl_ticks=("pnl_ticks", "sum"),
        )
        .reset_index()
    )
    summary["win_rate"] = summary["wins"] / summary["trades"]
    summary["avg_r"] = summary["win_rate"] * 2 - 1
    summary["open"] = (
        df[df.outcome == "open"].groupby("floor_pct").size().reindex(summary["floor_pct"], fill_value=0).to_numpy()
    )
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=MCI_OUT / "backtest_revisit")
    ap.add_argument("--limit", type=int, default=0, help="max sessions (0 = all)")
    ap.add_argument("--session", default="", help="single session YYYY-MM-DD")
    ap.add_argument("--jobs", type=int, default=1, help="parallel session workers")
    ap.add_argument(
        "--warm-cache",
        action="store_true",
        help="only build trades.csv + p.bin + hourly_1h.npz per session, then exit",
    )
    ap.add_argument(
        "--floors",
        default="10,20,30,40,50,60,70,80,90,100",
        help="min %% of session contracts for zone business-done (comma sep)",
    )
    ap.add_argument(
        "--break-floor-pct",
        type=int,
        default=5,
        help="min %% of session contracts traded outside zone to confirm break (untested test)",
    )
    args = ap.parse_args()
    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    break_floor_pct = int(args.break_floor_pct)
    args.out.mkdir(parents=True, exist_ok=True)

    sessions = sorted(
        p for p in args.sessions_root.iterdir()
        if p.is_dir() and (p / "meta.json").exists() and (p / "z_all.csv").exists()
    )
    if args.session:
        sessions = [p for p in sessions if p.name == args.session]
    if args.limit:
        sessions = sessions[: args.limit]

    print(f"Backtest {len(sessions)} sessions, floors={floors}, break_floor_pct={break_floor_pct}, jobs={args.jobs}")

    if args.warm_cache:
        if args.jobs <= 1:
            it = enumerate(sessions, 1)
            for i, sdir in it:
                print(f"[{i}/{len(sessions)}] warm {sdir.name} ...", flush=True)
                meta = json.loads((sdir / "meta.json").read_text())
                trades = ensure_trades(sdir, meta)
                ensure_tape_bins(sdir, trades)
                load_hourly(sdir, trades)
        else:
            def _warm(path_str: str) -> str:
                sdir = Path(path_str)
                meta = json.loads((sdir / "meta.json").read_text())
                trades = ensure_trades(sdir, meta)
                ensure_tape_bins(sdir, trades)
                load_hourly(sdir, trades)
                return sdir.name

            done = 0
            with ProcessPoolExecutor(max_workers=args.jobs) as pool:
                futs = [pool.submit(_warm, str(s)) for s in sessions]
                for fut in as_completed(futs):
                    done += 1
                    print(f"[{done}/{len(sessions)}] warm {fut.result()} ...", flush=True)
        print("cache warm complete")
        return 0

    all_rows: list[TradeResult] = []
    if args.jobs <= 1:
        for i, sdir in enumerate(sessions, 1):
            print(f"[{i}/{len(sessions)}] {sdir.name} ...", flush=True)
            try:
                all_rows.extend(backtest_session(sdir, floors, break_floor_pct))
            except Exception as exc:
                print(f"  skip: {exc}", flush=True)
    else:
        done = 0
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            futs = {
                pool.submit(_backtest_session_worker, str(sdir), floors, break_floor_pct): sdir for sdir in sessions
            }
            for fut in as_completed(futs):
                done += 1
                sdir = futs[fut]
                print(f"[{done}/{len(sessions)}] {sdir.name} ...", flush=True)
                try:
                    for d in fut.result():
                        all_rows.append(TradeResult(**d))
                except Exception as exc:
                    print(f"  skip: {exc}", flush=True)

    if not all_rows:
        print("no trades")
        return 1

    trades_path = args.out / "trades.csv"
    with open(trades_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(all_rows[0]).keys()))
        w.writeheader()
        for r in all_rows:
            w.writerow(asdict(r))

    summary = summarize(all_rows)
    summary_path = args.out / "summary_by_floor.csv"
    summary.to_csv(summary_path, index=False)
    report_dir = args.out / "report"
    subprocess.run(
        [
            sys.executable,
            str(HERE / "export_backtest_report.py"),
            "--trades",
            str(trades_path),
            "--out",
            str(report_dir),
        ],
        check=False,
    )
    print(f"\nWrote {trades_path} ({len(all_rows)} legs)")
    print(summary.to_string(index=False))
    print(f"\nSummary -> {summary_path}")
    print(f"Full report -> {report_dir}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
