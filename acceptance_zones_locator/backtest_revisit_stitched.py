#!/usr/bin/env python3
"""Same-day + multi-session stitched revisit backtest."""
from __future__ import annotations

import argparse
from typing import Callable
import csv
import json
import os
import time
from datetime import datetime, timezone
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from backtest_revisit import (  # noqa: E402
    MCI_OUT,
    TradeResult,
    band_stack_index,
    break_volume_floor,
    stack_floor_for_entry,
    first_valid_revisit,
    first_valid_revisits_from_excursions,
    first_volume_excursion,
    first_volume_excursions_multi,
    is_scale_out_strategy,
    legs_for_revisit,
    legs_for_revisit_scale_out,
    pick_places,
    realized_pnl_ticks,
    scale_mode_for_strategy,
    session_at_index,
    simulate_leg_after_fill,
    simulate_scale_out_after_fill,
    summarize,
    top_marks,
)
from pending_index import find_pending_revisits  # noqa: E402
from stitch_chain import IncrementalTape, list_session_dirs  # noqa: E402

MAX_CARRY_SESSIONS = 5
# Sessions an unresolved filled leg is held before it is closed out as "open".
MAX_HOLD_SESSIONS = 5
ORDERED_CACHE: dict[tuple[str, int], pd.DataFrame] = {}

# CLI --strategy value -> TradeResult.strategy field
STITCHED_SCALE_STRATEGIES: dict[str, str] = {
    "scale_out": "scale_out_4",
    "scale_out_be": "scale_out_be_t1",
    "scale_out_ratchet": "scale_out_ratchet",
}

# Algo 1 + three scale-out variants — shared break/revisit, different leg sim
FLOWTERFECT_ALGOS: tuple[str, ...] = (
    "single",
    "scale_out",
    "scale_out_be",
    "scale_out_ratchet",
)
SCALE_OUT_ALGOS: tuple[str, ...] = ("scale_out", "scale_out_be", "scale_out_ratchet")

# Entry zone floor vs stop/target stack floor (0 = same floor; 5 → entry 15% uses 10% stack).
STACK_FLOOR_OFFSET: int = 0

# Ladder for stitched stops/targets: origin..trade_session (set CROSS_SESSION_STACK=0 for legacy).
USE_CROSS_SESSION_STACK: bool = os.environ.get("CROSS_SESSION_STACK", "1") != "0"

# Entry candidates from combined origin..today book on stitched tape (set MULTI_SESSION_ENTRY_BOOK=0 for legacy).
USE_MULTI_SESSION_ENTRY_BOOK: bool = os.environ.get("MULTI_SESSION_ENTRY_BOOK", "1") != "0"

# Active-band registry: register new places daily; skip tested / carry-dead (set EFFICIENT_ENTRY_REGISTRY=0 for full rewalk).
USE_EFFICIENT_ENTRY_REGISTRY: bool = os.environ.get("EFFICIENT_ENTRY_REGISTRY", "1") != "0"

# Optional JSON heartbeat for long sweeps (see watch_sweep_progress.py).
SWEEP_PROGRESS_FILE: Path | None = None
_sweep_progress_started_at: float | None = None


def set_sweep_progress_file(path: Path | None) -> None:
    global SWEEP_PROGRESS_FILE, _sweep_progress_started_at
    SWEEP_PROGRESS_FILE = path
    _sweep_progress_started_at = time.time() if path else None


def write_sweep_progress(
    *,
    phase: str,
    session_i: int = 0,
    session_total: int = 0,
    session_name: str = "",
    pending: int = 0,
    legs_total: int = 0,
    extra: dict | None = None,
) -> None:
    if SWEEP_PROGRESS_FILE is None:
        return
    now = time.time()
    started = _sweep_progress_started_at or now
    payload = {
        "phase": phase,
        "session_i": session_i,
        "session_total": session_total,
        "session": session_name,
        "pending": pending,
        "legs_total": legs_total,
        "stack_floor_offset": STACK_FLOOR_OFFSET,
        "multi_session_entry_book": USE_MULTI_SESSION_ENTRY_BOOK,
        "efficient_entry_registry": USE_EFFICIENT_ENTRY_REGISTRY,
        "pct_done": round(session_i / session_total, 4) if session_total else 0.0,
        "elapsed_sec": round(now - started, 1),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if extra:
        payload.update(extra)
    SWEEP_PROGRESS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SWEEP_PROGRESS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n")
    tmp.replace(SWEEP_PROGRESS_FILE)


def ordered_at_floor(z_all: pd.DataFrame, total: int, floor_pct: int) -> pd.DataFrame | None:
    floor = int(total * floor_pct / 100)
    z = z_all[z_all["done"] >= floor].copy()
    if z.empty:
        return None
    return pick_places(z).sort_values(["lo", "hi"], kind="mergesort").reset_index(drop=True)


def ordered_stack_for_entry(
    z_all: pd.DataFrame, total: int, entry_floor_pct: int
) -> pd.DataFrame | None:
    if STACK_FLOOR_OFFSET <= 0:
        return None
    stack_pct = stack_floor_for_entry(entry_floor_pct, STACK_FLOOR_OFFSET)
    if stack_pct == entry_floor_pct:
        return None
    return ordered_at_floor(z_all, total, stack_pct)


COMBINED_STACK_CACHE: dict[tuple, pd.DataFrame] = {}


def stack_floor_pct_for_entry(entry_floor_pct: int) -> int:
    if STACK_FLOOR_OFFSET <= 0:
        return int(entry_floor_pct)
    return stack_floor_for_entry(entry_floor_pct, STACK_FLOOR_OFFSET)


def ordered_places_stitched(
    tape: IncrementalTape,
    all_sessions: list[Path],
    origin_session: str,
    through_session: str,
    zone_floor_pct: int,
    rolling_lookback: int = 20,
) -> pd.DataFrame:
    """Places from origin..through_session at zone_floor_pct (each session day's L20 baseline)."""
    lb = rolling_lookback or 20
    key = ("places", origin_session, through_session, int(zone_floor_pct), lb)
    if key in COMBINED_STACK_CACHE:
        return COMBINED_STACK_CACHE[key]

    from session_volume import baselines_for_day, load_contracts_series  # noqa: WPS433

    contracts = load_contracts_series(all_sessions)
    idx_by_name = {p.name: i for i, p in enumerate(all_sessions)}
    dir_by_name = {d.name: d for d in tape._dirs}
    floor_pct = int(zone_floor_pct)

    parts: list[pd.DataFrame] = []
    for sess_name, s0, _s1 in tape.chain().segments:
        if sess_name < origin_session or sess_name > through_session:
            continue
        sdir = dir_by_name.get(sess_name)
        if sdir is None:
            continue
        si = idx_by_name.get(sess_name)
        if si is None:
            continue
        baseline = baselines_for_day(contracts, si, [lb])[lb]
        floor = int(baseline * floor_pct / 100)
        z = pd.read_csv(sdir / "z_all.csv")
        z = z[z["done"] >= floor].copy()
        if z.empty:
            continue
        pl = pick_places(z)
        pl = pl.copy()
        pl["session"] = sess_name
        pl["form_end_global"] = pl["b"].astype(int) + int(s0)
        parts.append(pl)

    if not parts:
        out = pd.DataFrame(columns=["lo", "hi", "done", "a", "b", "session", "form_end_global"])
    else:
        out = pd.concat(parts, ignore_index=True)
        out = out.sort_values(["lo", "hi"], kind="mergesort").reset_index(drop=True)
    COMBINED_STACK_CACHE[key] = out
    return out


def ordered_stack_stitched(
    tape: IncrementalTape,
    all_sessions: list[Path],
    origin_session: str,
    through_session: str,
    entry_floor_pct: int,
    rolling_lookback: int = 20,
) -> pd.DataFrame:
    """Stop/target ladder: places from origin..trade_session at stack floor (each day's L20 baseline)."""
    stack_pct = stack_floor_pct_for_entry(entry_floor_pct)
    return ordered_places_stitched(
        tape,
        all_sessions,
        origin_session,
        through_session,
        stack_pct,
        rolling_lookback,
    )


def annotate_origin_stack(
    stack: pd.DataFrame, origin_session: str, tape_offset: int
) -> pd.DataFrame:
    o = stack.copy()
    o["session"] = origin_session
    o["form_end_global"] = o["b"].astype(int) + int(tape_offset)
    return o


def is_stitched_scale(strategy: str) -> bool:
    return strategy in STITCHED_SCALE_STRATEGIES


@dataclass
class PendingZone:
    origin_session: str
    origin_dir: str
    floor_pct: int
    place: int
    lo: int
    hi: int
    business_done: int
    marks: list[int]
    excursion: str
    exc_end: int
    row_b: int
    stack_idx: int
    break_floor_pct: int = 5
    break_volume: int = 1
    volume_baseline: int = 0
    scan_from: int = -1
    carry_sessions: int = 0

    rolling_lookback: int = 0

    def key(self) -> tuple:
        return (
            self.origin_session,
            self.floor_pct,
            self.lo,
            self.hi,
            self.break_floor_pct,
            self.rolling_lookback,
        )


@dataclass
class LiveEntryBand:
    origin_session: str
    origin_dir: str
    lo: int
    hi: int
    business_done: int
    row_a: int
    row_b: int
    form_end_global: int
    carry_dead_pcts: set[int]
    tested_pcts: set[int]


class EntryBandRegistry:
    """Untested entry candidates: today's new places only; skip tested and carry-dead break tiers."""

    def __init__(self) -> None:
        self._bands: dict[tuple[int, int], dict[tuple[str, int, int], LiveEntryBand]] = {}

    def register_session(
        self,
        session_dir: Path,
        tape: IncrementalTape,
        contracts: list[int],
        session_index: int,
        floors: list[int],
        lookbacks: list[int],
    ) -> None:
        from session_volume import baselines_for_day  # noqa: WPS433

        meta = json.loads((session_dir / "meta.json").read_text())
        sess = meta["session"]
        ooff = tape.offset(sess)
        z_all = pd.read_csv(session_dir / "z_all.csv")
        bl = baselines_for_day(contracts, session_index, lookbacks)
        for lb in lookbacks:
            total = bl[lb]
            for floor_pct in floors:
                floor = int(total * floor_pct / 100)
                z = z_all[z_all["done"] >= floor].copy()
                if z.empty:
                    continue
                places = pick_places(z)
                bucket = self._bands.setdefault((lb, floor_pct), {})
                for row in places.itertuples():
                    lo, hi = int(row.lo), int(row.hi)
                    bk = (sess, lo, hi)
                    if bk in bucket:
                        continue
                    bucket[bk] = LiveEntryBand(
                        origin_session=sess,
                        origin_dir=str(session_dir),
                        lo=lo,
                        hi=hi,
                        business_done=int(row.done),
                        row_a=int(row.a),
                        row_b=int(row.b),
                        form_end_global=int(row.b) + int(ooff),
                        carry_dead_pcts=set(),
                        tested_pcts=set(),
                    )

    def mark_carry_dead(self, pz: PendingZone) -> None:
        band = self._get(pz.rolling_lookback, pz.floor_pct, pz.origin_session, pz.lo, pz.hi)
        if band is not None:
            band.carry_dead_pcts.add(int(pz.break_floor_pct))

    def mark_tested(self, lb: int, floor_pct: int, origin: str, lo: int, hi: int, pct: int) -> None:
        band = self._get(lb, floor_pct, origin, lo, hi)
        if band is not None:
            band.tested_pcts.add(int(pct))

    def _get(self, lb: int, floor_pct: int, origin: str, lo: int, hi: int) -> LiveEntryBand | None:
        return self._bands.get((lb, floor_pct), {}).get((origin, lo, hi))

    def iter_bucket(self, lb: int, floor_pct: int) -> list[LiveEntryBand]:
        return list(self._bands.get((lb, floor_pct), {}).values())


@dataclass
class OpenLeg:
    """Filled leg that hit neither stop nor target before session/chain end."""

    trade: TradeResult
    chain_origin: str
    chain_origin_dir: str
    hold_session: str  # session name where last_i sits (EOD)
    last_i: int
    carry_sessions: int = 0

    def key(self) -> tuple:
        t = self.trade
        return (t.origin_session, t.floor_pct, t.place, t.leg, t.entry_i)


def px_to_tick(px: float) -> int:
    return int(round(px * 100))


def open_leg_key(leg: TradeResult) -> tuple:
    return (leg.origin_session or leg.session, leg.floor_pct, leg.place, leg.leg, leg.entry_i)


def shift_trade_indices(t: TradeResult, delta: int) -> TradeResult:
    if delta == 0:
        return t
    d = asdict(t)
    d["revisit_i"] += delta
    d["entry_i"] += delta
    d["exit_i"] += delta
    return TradeResult(**d)


def normalize_indices(leg: TradeResult, tape: IncrementalTape) -> TradeResult:
    if leg.stitched:
        return leg
    origin = leg.origin_session or leg.session
    return shift_trade_indices(leg, tape.offset(origin))


def ingest_legs(
    legs: list[TradeResult],
    results: list[TradeResult],
    open_q: dict[tuple, OpenLeg],
    sessions_root: Path,
    tape: IncrementalTape,
) -> None:
    for leg in legs:
        leg = normalize_indices(leg, tape)
        if leg.outcome == "open":
            origin = leg.origin_session or leg.session
            open_q[open_leg_key(leg)] = OpenLeg(
                trade=leg,
                chain_origin=origin,
                chain_origin_dir=str(sessions_root / origin),
                hold_session=leg.trade_session or leg.session,
                last_i=leg.exit_i,
            )
        else:
            results.append(leg)


def continue_open_leg(
    ol: OpenLeg,
    tape: IncrementalTape,
) -> tuple[TradeResult | None, bool]:
    """Return (closed trade, still_open). still_open=False when resolved or expired."""
    chain = tape.chain()
    t = ol.trade
    if is_scale_out_strategy(t.strategy):
        target_pxs = [t.target_px, t.target_2_px, t.target_3_px, t.target_4_px]
        outcome, pnl, entry_i, exit_i, targets_hit, exit_px = simulate_scale_out_after_fill(
            chain.p,
            side=t.side,
            entry_px=t.entry_px,
            initial_stop_px=t.stop_px,
            target_pxs=target_pxs,
            entry_i=t.entry_i,
            start_i=ol.last_i + 1,
            lots=t.lots,
            targets_hit=t.targets_hit,
            pnl_so_far=t.pnl_ticks,
            scale_mode=scale_mode_for_strategy(t.strategy),
        )
        trade_session = session_at_index(chain.segments, exit_i)
        stitched = (t.origin_session or t.session) != trade_session or t.stitched
        if outcome in ("complete", "stopped"):
            closed = TradeResult(
                **{
                    **asdict(t),
                    "outcome": outcome,
                    "exit_px": exit_px,
                    "entry_i": entry_i,
                    "exit_i": exit_i,
                    "session": trade_session,
                    "trade_session": trade_session,
                    "stitched": stitched or t.stitched,
                    "pnl_ticks": pnl,
                    "targets_hit": targets_hit,
                }
            )
            return closed, False
        ol.last_i = exit_i
        ol.hold_session = trade_session
        ol.carry_sessions += 1
        ol.trade = TradeResult(
            **{
                **asdict(t),
                "exit_i": exit_i,
                "trade_session": trade_session,
                "stitched": stitched or t.stitched,
                "pnl_ticks": pnl,
                "targets_hit": targets_hit,
                "outcome": "open",
            }
        )
        if ol.carry_sessions > MAX_HOLD_SESSIONS:
            return ol.trade, False
        return None, True

    outcome, exit_px, entry_i, exit_i = simulate_leg_after_fill(
        chain.p,
        side=t.side,
        entry_tick=px_to_tick(t.entry_px),
        stop_tick=px_to_tick(t.stop_px),
        target_tick=px_to_tick(t.target_px),
        entry_i=t.entry_i,
        start_i=ol.last_i + 1,
    )
    trade_session = session_at_index(chain.segments, exit_i)
    stitched = (t.origin_session or t.session) != trade_session or t.stitched

    if outcome in ("win", "loss"):
        pnl = realized_pnl_ticks(t.strategy, t.side, t.entry_px, exit_px, outcome, t.pnl_ticks)
        closed = TradeResult(
            **{
                **asdict(t),
                "outcome": outcome,
                "exit_px": exit_px,
                "entry_i": entry_i,
                "exit_i": exit_i,
                "session": trade_session,
                "trade_session": trade_session,
                "stitched": stitched or t.stitched,
                "pnl_ticks": pnl,
            }
        )
        return closed, False

    ol.last_i = exit_i
    ol.hold_session = trade_session
    ol.carry_sessions += 1
    if ol.carry_sessions > MAX_HOLD_SESSIONS:
        t2 = TradeResult(**{**asdict(t), "exit_i": exit_i, "trade_session": trade_session, "stitched": stitched or t.stitched})
        return t2, False
    return None, True


def ordered_for_origin(
    origin_dir: Path, floor_pct: int, volume_baseline: int | None = None
) -> pd.DataFrame:
    meta = json.loads((origin_dir / "meta.json").read_text())
    total = int(volume_baseline) if volume_baseline else int(meta["contracts"])
    key = (str(origin_dir), floor_pct, total)
    if key not in ORDERED_CACHE:
        floor = int(total * floor_pct / 100)
        z = pd.read_csv(origin_dir / "z_all.csv")
        z = z[z["done"] >= floor]
        ORDERED_CACHE[key] = pick_places(z).sort_values(["lo", "hi"], kind="mergesort").reset_index(drop=True)
    return ORDERED_CACHE[key]


def origin_context(origin_dir: Path, floor_pct: int, lo: int, hi: int):
    ordered = ordered_for_origin(origin_dir, floor_pct)
    for place_i, row in enumerate(ordered.itertuples(), start=1):
        if int(row.lo) == lo and int(row.hi) == hi:
            return ordered, row, place_i
    return None, None, None


def process_session_day(
    session_dir: Path,
    p: np.ndarray,
    sz: np.ndarray,
    hourly: pd.DataFrame,
    floors: list[int],
    target_tier: int = 1,
    strategy: str = "single",
    break_floor_pct: int = 5,
    volume_baseline: int | None = None,
) -> tuple[list[TradeResult], list[PendingZone]]:
    """Same-day trades + new pending zones; one z_all read, no extra tape load."""
    meta = json.loads((session_dir / "meta.json").read_text())
    session = meta["session"]
    total = int(volume_baseline) if volume_baseline else int(meta["contracts"])
    break_vol = break_volume_floor(total, break_floor_pct)
    z_all = pd.read_csv(session_dir / "z_all.csv")
    results: list[TradeResult] = []
    pending: list[PendingZone] = []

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
            exc = first_volume_excursion(p, sz, lo, hi, b, break_vol)
            if exc is None:
                continue
            excursion, exc_end = exc
            hit = first_valid_revisit(p, sz, lo, hi, b, break_vol)
            if hit is not None:
                rev, side, excursion = hit
                if side == "buy" and excursion != "down":
                    continue
                if side == "sell" and excursion != "up":
                    continue
                leg_fn = legs_for_revisit_scale_out if is_stitched_scale(strategy) else legs_for_revisit
                kw = dict(
                    p=p,
                    sz=sz,
                    hourly=hourly,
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
                )
                if is_stitched_scale(strategy):
                    results.extend(
                        leg_fn(
                            **kw,
                            strategy=STITCHED_SCALE_STRATEGIES[strategy],
                            break_floor=break_vol,
                            break_floor_pct=break_floor_pct,
                        )
                    )
                else:
                    results.extend(
                        leg_fn(
                            **kw,
                            target_tier=target_tier,
                            break_floor=break_vol,
                            break_floor_pct=break_floor_pct,
                        )
                    )
            else:
                pending.append(
                    PendingZone(
                        origin_session=session,
                        origin_dir=str(session_dir),
                        floor_pct=floor_pct,
                        place=place_i,
                        lo=lo,
                        hi=hi,
                        business_done=int(row.done),
                        marks=marks,
                        excursion=excursion,
                        exc_end=exc_end,
                        row_b=int(row.b),
                        stack_idx=int(row.Index),
                        break_floor_pct=break_floor_pct,
                        break_volume=break_vol,
                        volume_baseline=total,
                    )
                )
    return results, pending


def _extend_revisit_legs(
    results: list[TradeResult],
    *,
    strategy: str,
    target_tier: int,
    p,
    sz,
    hourly,
    ordered,
    row,
    place_i: int,
    marks,
    floor_pct: int,
    rev: int,
    side: str,
    excursion: str,
    session: str,
    break_vol: int,
    break_floor_pct: int,
    ordered_stack: pd.DataFrame | None = None,
    origin_session: str | None = None,
    trade_session: str | None = None,
    label_session: str | None = None,
    stitched: bool = False,
    form_end_offset: int = 0,
) -> None:
    osess = origin_session or session
    tsess = trade_session or session
    kw = dict(
        p=p,
        sz=sz,
        hourly=hourly,
        ordered=ordered,
        ordered_stack=ordered_stack,
        row=row,
        place_i=place_i,
        marks=marks,
        floor_pct=floor_pct,
        rev=rev,
        side=side,
        excursion=excursion,
        label_session=label_session or tsess,
        origin_session=osess,
        trade_session=tsess,
        stitched=stitched,
        form_end_offset=form_end_offset,
    )
    if is_stitched_scale(strategy):
        results.extend(
            legs_for_revisit_scale_out(
                **kw,
                strategy=STITCHED_SCALE_STRATEGIES[strategy],
                break_floor=break_vol,
                break_floor_pct=break_floor_pct,
            )
        )
    else:
        results.extend(
            legs_for_revisit(
                **kw,
                target_tier=target_tier,
                break_floor=break_vol,
                break_floor_pct=break_floor_pct,
            )
        )


def process_session_day_multi(
    session_dir: Path,
    p: np.ndarray,
    sz: np.ndarray,
    hourly: pd.DataFrame,
    floors: list[int],
    break_pcts: list[int],
    target_tier: int = 1,
    strategies: list[str] | None = None,
    volume_baseline: int | None = None,
) -> dict[int, tuple[dict[str, list[TradeResult]], list[PendingZone]]]:
    """One z_all read; zone (lo,hi,b) shared across floors, break %, and algos."""
    strategies = list(strategies or ["single"])
    meta = json.loads((session_dir / "meta.json").read_text())
    session = meta["session"]
    total = int(volume_baseline) if volume_baseline else int(meta["contracts"])
    vol_by_pct = {pct: break_volume_floor(total, pct) for pct in break_pcts}
    unique_vols = sorted(set(vol_by_pct.values()))
    z_all = pd.read_csv(session_dir / "z_all.csv")
    out: dict[int, tuple[dict[str, list[TradeResult]], list[PendingZone]]] = {
        pct: ({s: [] for s in strategies}, []) for pct in break_pcts
    }
    geom_cache: dict[tuple[int, int, int], tuple[dict[int, tuple[str, int]], dict]] = {}

    for floor_pct in floors:
        floor = int(total * floor_pct / 100)
        z = z_all[z_all["done"] >= floor].copy()
        if z.empty:
            continue
        places = pick_places(z)
        ordered = places.sort_values(["lo", "hi"], kind="mergesort").reset_index(drop=True)
        o_stack = ordered_stack_for_entry(z_all, total, floor_pct)
        for place_i, row in enumerate(ordered.itertuples(), start=1):
            lo, hi = int(row.lo), int(row.hi)
            a, b = int(row.a), int(row.b)
            marks = top_marks(p, sz, a, b, 2)
            if len(marks) < 2:
                continue
            ck = (lo, hi, b)
            if ck not in geom_cache:
                excs = first_volume_excursions_multi(p, sz, lo, hi, b, unique_vols)
                hits = first_valid_revisits_from_excursions(p, lo, hi, b, len(p), excs)
                geom_cache[ck] = (excs, hits)
            excs, hits = geom_cache[ck]

            for pct in break_pcts:
                vol = vol_by_pct[pct]
                exc = excs.get(vol)
                if exc is None:
                    continue
                excursion, exc_end = exc
                by_strat, pending = out[pct]
                hit = hits.get(vol)
                if hit is not None:
                    rev, side, excursion = hit
                    if side == "buy" and excursion != "down":
                        continue
                    if side == "sell" and excursion != "up":
                        continue
                    for strat in strategies:
                        _extend_revisit_legs(
                            by_strat[strat],
                            strategy=strat,
                            target_tier=target_tier,
                            p=p,
                            sz=sz,
                            hourly=hourly,
                            ordered=ordered,
                            ordered_stack=o_stack,
                            row=row,
                            place_i=place_i,
                            marks=marks,
                            floor_pct=floor_pct,
                            rev=rev,
                            side=side,
                            excursion=excursion,
                            session=session,
                            break_vol=vol,
                            break_floor_pct=pct,
                        )
                else:
                    pending.append(
                        PendingZone(
                            origin_session=session,
                            origin_dir=str(session_dir),
                            floor_pct=floor_pct,
                            place=place_i,
                            lo=lo,
                            hi=hi,
                            business_done=int(row.done),
                            marks=marks,
                            excursion=excursion,
                            exc_end=exc_end,
                            row_b=int(row.b),
                            stack_idx=int(row.Index),
                            break_floor_pct=pct,
                            break_volume=vol,
                            volume_baseline=total,
                            rolling_lookback=0,
                        )
                    )
    return out


def process_session_day_rolling_grid(
    session_dir: Path,
    p: np.ndarray,
    sz: np.ndarray,
    hourly: pd.DataFrame,
    floors: list[int],
    break_pcts: list[int],
    baselines: dict[int, int],
    target_tier: int = 1,
    strategies: list[str] | None = None,
) -> dict[tuple[int, int], tuple[dict[str, list[TradeResult]], list[PendingZone]]]:
    """All lookback baselines on one day: shared (lo,hi,b) geometry, separate zone filters."""
    strategies = list(strategies or ["single"])
    lookbacks = sorted(baselines.keys())
    meta = json.loads((session_dir / "meta.json").read_text())
    session = meta["session"]
    z_all = pd.read_csv(session_dir / "z_all.csv")
    out: dict[tuple[int, int], tuple[dict[str, list[TradeResult]], list[PendingZone]]] = {
        (lb, pct): ({s: [] for s in strategies}, []) for lb in lookbacks for pct in break_pcts
    }
    unique_vols = sorted(
        {
            break_volume_floor(baselines[lb], pct)
            for lb in lookbacks
            for pct in break_pcts
        }
    )
    geom_cache: dict[tuple[int, int, int], tuple[dict[int, tuple[str, int]], dict]] = {}

    for lb in lookbacks:
        total = baselines[lb]
        vol_by_pct = {pct: break_volume_floor(total, pct) for pct in break_pcts}
        for floor_pct in floors:
            floor = int(total * floor_pct / 100)
            z = z_all[z_all["done"] >= floor].copy()
            if z.empty:
                continue
            places = pick_places(z)
            ordered = places.sort_values(["lo", "hi"], kind="mergesort").reset_index(drop=True)
            o_stack = ordered_stack_for_entry(z_all, total, floor_pct)
            for place_i, row in enumerate(ordered.itertuples(), start=1):
                lo, hi = int(row.lo), int(row.hi)
                a, b = int(row.a), int(row.b)
                marks = top_marks(p, sz, a, b, 2)
                if len(marks) < 2:
                    continue
                ck = (lo, hi, b)
                if ck not in geom_cache:
                    excs = first_volume_excursions_multi(p, sz, lo, hi, b, unique_vols)
                    hits = first_valid_revisits_from_excursions(p, lo, hi, b, len(p), excs)
                    geom_cache[ck] = (excs, hits)
                excs, hits = geom_cache[ck]

                for pct in break_pcts:
                    vol = vol_by_pct[pct]
                    exc = excs.get(vol)
                    if exc is None:
                        continue
                    excursion, exc_end = exc
                    by_strat, pending = out[(lb, pct)]
                    hit = hits.get(vol)
                    if hit is not None:
                        rev, side, excursion = hit
                        if side == "buy" and excursion != "down":
                            continue
                        if side == "sell" and excursion != "up":
                            continue
                        for strat in strategies:
                            _extend_revisit_legs(
                                by_strat[strat],
                                strategy=strat,
                                target_tier=target_tier,
                                p=p,
                                sz=sz,
                                hourly=hourly,
                                ordered=ordered,
                                ordered_stack=o_stack,
                                row=row,
                                place_i=place_i,
                                marks=marks,
                                floor_pct=floor_pct,
                                rev=rev,
                                side=side,
                                excursion=excursion,
                                session=session,
                                break_vol=vol,
                                break_floor_pct=pct,
                            )
                    else:
                        pending.append(
                            PendingZone(
                                origin_session=session,
                                origin_dir=str(session_dir),
                                floor_pct=floor_pct,
                                place=place_i,
                                lo=lo,
                                hi=hi,
                                business_done=int(row.done),
                                marks=marks,
                                excursion=excursion,
                                exc_end=exc_end,
                                row_b=int(row.b),
                                stack_idx=int(row.Index),
                                break_floor_pct=pct,
                                break_volume=vol,
                                volume_baseline=total,
                                rolling_lookback=lb,
                            )
                        )
    return out


def process_session_day_rolling_grid_multisession(
    tape: IncrementalTape,
    all_sessions: list[Path],
    contracts: pd.Series,
    session_dir: Path,
    floors: list[int],
    break_pcts: list[int],
    lookbacks: list[int],
    pending_keys: set[tuple],
    target_tier: int = 1,
    strategies: list[str] | None = None,
) -> dict[tuple[int, int], tuple[dict[str, list[TradeResult]], list[PendingZone]]]:
    """Combined entry book through today; break/revisit on stitched chain (origin-session baselines)."""
    from session_volume import baselines_for_day  # noqa: WPS433

    strategies = list(strategies or ["single"])
    meta = json.loads((session_dir / "meta.json").read_text())
    trade_session = meta["session"]
    chain = tape.chain()
    p, sz, hourly = chain.p, chain.sz, chain.hourly
    before_i = len(p)
    idx_by_name = {sp.name: i for i, sp in enumerate(all_sessions)}
    dir_by_name = {d.name: d for d in tape._dirs}
    origin_session = all_sessions[0].name
    lookbacks = sorted(int(x) for x in lookbacks)
    baseline_cache: dict[str, dict[int, int]] = {}

    def baselines_for(sess_name: str) -> dict[int, int]:
        if sess_name not in baseline_cache:
            si = idx_by_name[sess_name]
            baseline_cache[sess_name] = baselines_for_day(contracts, si, lookbacks)
        return baseline_cache[sess_name]

    out: dict[tuple[int, int], tuple[dict[str, list[TradeResult]], list[PendingZone]]] = {
        (lb, pct): ({s: [] for s in strategies}, []) for lb in lookbacks for pct in break_pcts
    }

    for lb in lookbacks:
        for floor_pct in floors:
            geom_cache: dict[tuple[int, int, int, int], tuple] = {}
            entry_book = ordered_places_stitched(
                tape, all_sessions, origin_session, trade_session, floor_pct, lb
            )
            if entry_book.empty:
                continue
            if USE_CROSS_SESSION_STACK:
                o_stack = ordered_stack_stitched(
                    tape, all_sessions, origin_session, trade_session, floor_pct, lb
                )
            else:
                o_stack = None

            for _idx, row in entry_book.iterrows():
                origin = str(row["session"])
                lo, hi = int(row["lo"]), int(row["hi"])

                ooff = tape.offset(origin)
                form_end = int(row["form_end_global"])
                a_g, b_g = int(row["a"]) + ooff, int(row["b"]) + ooff
                marks = top_marks(p, sz, a_g, b_g, 2)
                if len(marks) < 2:
                    continue

                origin_dir = dir_by_name.get(origin)
                if origin_dir is None:
                    continue
                ob = baselines_for(origin)
                total = ob[lb]
                vol_by_pct = {pct: break_volume_floor(total, pct) for pct in break_pcts}
                unique_vols = sorted(set(vol_by_pct.values()))

                ck = (lo, hi, form_end, before_i)
                if ck not in geom_cache:
                    excs = first_volume_excursions_multi(p, sz, lo, hi, form_end, unique_vols)
                    hits = first_valid_revisits_from_excursions(p, lo, hi, form_end, before_i, excs)
                    geom_cache[ck] = (excs, hits)
                excs, hits = geom_cache[ck]

                ordered_origin = ordered_for_origin(origin_dir, floor_pct, total)
                row_origin = None
                place_i = None
                for pi, r in enumerate(ordered_origin.itertuples(), start=1):
                    if int(r.lo) == lo and int(r.hi) == hi:
                        place_i = pi
                        row_origin = r
                        break
                if place_i is None or row_origin is None:
                    continue
                stack_idx = band_stack_index(
                    o_stack if o_stack is not None and not o_stack.empty else ordered_origin,
                    lo,
                    hi,
                    origin,
                )
                if stack_idx is None:
                    stack_idx = int(_idx)

                for pct in break_pcts:
                    if (origin, floor_pct, lo, hi, pct, lb) in pending_keys:
                        continue
                    vol = vol_by_pct[pct]
                    exc = excs.get(vol)
                    if exc is None:
                        continue
                    excursion, exc_end_g = exc
                    exc_end_local = int(exc_end_g) - ooff
                    by_strat, pending = out[(lb, pct)]
                    hit = hits.get(vol)
                    if hit is not None:
                        rev, side, excursion = hit
                        if session_at_index(chain.segments, rev) != trade_session:
                            continue
                        if side == "buy" and excursion != "down":
                            continue
                        if side == "sell" and excursion != "up":
                            continue
                        stitched = origin != trade_session
                        for strat in strategies:
                            _extend_revisit_legs(
                                by_strat[strat],
                                strategy=strat,
                                target_tier=target_tier,
                                p=p,
                                sz=sz,
                                hourly=hourly,
                                ordered=ordered_origin,
                                ordered_stack=o_stack,
                                row=row_origin,
                                place_i=place_i,
                                marks=marks,
                                floor_pct=floor_pct,
                                rev=rev,
                                side=side,
                                excursion=excursion,
                                session=trade_session,
                                break_vol=vol,
                                break_floor_pct=pct,
                                origin_session=origin,
                                trade_session=trade_session,
                                stitched=stitched,
                                form_end_offset=ooff,
                            )
                    else:
                        if session_at_index(chain.segments, exc_end_g) != trade_session:
                            continue
                        pending.append(
                            PendingZone(
                                origin_session=origin,
                                origin_dir=str(origin_dir),
                                floor_pct=floor_pct,
                                place=place_i,
                                lo=lo,
                                hi=hi,
                                business_done=int(row["done"]),
                                marks=marks,
                                excursion=excursion,
                                exc_end=exc_end_local,
                                row_b=int(row["b"]),
                                stack_idx=int(stack_idx),
                                break_floor_pct=pct,
                                break_volume=vol,
                                volume_baseline=total,
                                rolling_lookback=lb,
                            )
                        )
    return out


def process_session_day_rolling_grid_efficient(
    tape: IncrementalTape,
    all_sessions: list[Path],
    contracts: list[int],
    session_dir: Path,
    floors: list[int],
    break_pcts: list[int],
    lookbacks: list[int],
    pending_keys: set[tuple],
    entry_registry: EntryBandRegistry,
    target_tier: int = 1,
    strategies: list[str] | None = None,
) -> dict[tuple[int, int], tuple[dict[str, list[TradeResult]], list[PendingZone]]]:
    """Active-band registry on stitched tape — no daily full-history entry book rewalk."""
    from session_volume import baselines_for_day  # noqa: WPS433

    strategies = list(strategies or ["single"])
    meta = json.loads((session_dir / "meta.json").read_text())
    trade_session = meta["session"]
    chain = tape.chain()
    p, sz, hourly = chain.p, chain.sz, chain.hourly
    before_i = len(p)
    idx_by_name = {sp.name: i for i, sp in enumerate(all_sessions)}
    dir_by_name = {d.name: d for d in tape._dirs}
    lookbacks = sorted(int(x) for x in lookbacks)
    baseline_cache: dict[str, dict[int, int]] = {}

    def baselines_for(sess_name: str) -> dict[int, int]:
        if sess_name not in baseline_cache:
            si = idx_by_name[sess_name]
            baseline_cache[sess_name] = baselines_for_day(contracts, si, lookbacks)
        return baseline_cache[sess_name]

    out: dict[tuple[int, int], tuple[dict[str, list[TradeResult]], list[PendingZone]]] = {
        (lb, pct): ({s: [] for s in strategies}, []) for lb in lookbacks for pct in break_pcts
    }

    for lb in lookbacks:
        for floor_pct in floors:
            geom_cache: dict[tuple[int, int, int, int], tuple] = {}
            for band in entry_registry.iter_bucket(lb, floor_pct):
                origin = band.origin_session
                lo, hi = band.lo, band.hi
                ooff = tape.offset(origin)
                form_end = band.form_end_global
                a_g, b_g = band.row_a + ooff, band.row_b + ooff
                marks = top_marks(p, sz, a_g, b_g, 2)
                if len(marks) < 2:
                    continue
                origin_dir = Path(band.origin_dir)
                ob = baselines_for(origin)
                total = ob[lb]
                vol_by_pct = {pct: break_volume_floor(total, pct) for pct in break_pcts}
                unique_vols = sorted(set(vol_by_pct.values()))

                ordered_origin = ordered_for_origin(origin_dir, floor_pct, total)
                row_origin = None
                place_i = None
                for pi, r in enumerate(ordered_origin.itertuples(), start=1):
                    if int(r.lo) == lo and int(r.hi) == hi:
                        place_i = pi
                        row_origin = r
                        break
                if place_i is None or row_origin is None:
                    continue

                ck = (lo, hi, form_end, before_i)
                if ck not in geom_cache:
                    excs = first_volume_excursions_multi(p, sz, lo, hi, form_end, unique_vols)
                    hits = first_valid_revisits_from_excursions(p, lo, hi, form_end, before_i, excs)
                    geom_cache[ck] = (excs, hits)
                excs, hits = geom_cache[ck]

                for pct in break_pcts:
                    pz_key = (origin, floor_pct, lo, hi, pct, lb)
                    if pz_key in pending_keys:
                        continue
                    vol = vol_by_pct[pct]
                    exc = excs.get(vol)
                    if exc is None:
                        continue
                    excursion, exc_end_g = exc
                    exc_end_local = int(exc_end_g) - ooff
                    by_strat, pending = out[(lb, pct)]
                    hit = hits.get(vol)
                    if hit is not None:
                        rev, side, excursion = hit
                        if session_at_index(chain.segments, rev) != trade_session:
                            continue
                        if side == "buy" and excursion != "down":
                            continue
                        if side == "sell" and excursion != "up":
                            continue
                        o_stack = None
                        if USE_CROSS_SESSION_STACK:
                            o_stack = ordered_stack_stitched(
                                tape,
                                all_sessions,
                                origin,
                                trade_session,
                                floor_pct,
                                lb,
                            )
                        stack_idx = band_stack_index(
                            o_stack if o_stack is not None and not o_stack.empty else ordered_origin,
                            lo,
                            hi,
                            origin,
                        )
                        if stack_idx is None:
                            stack_idx = 0
                        stitched = origin != trade_session
                        for strat in strategies:
                            _extend_revisit_legs(
                                by_strat[strat],
                                strategy=strat,
                                target_tier=target_tier,
                                p=p,
                                sz=sz,
                                hourly=hourly,
                                ordered=ordered_origin,
                                ordered_stack=o_stack,
                                row=row_origin,
                                place_i=place_i,
                                marks=marks,
                                floor_pct=floor_pct,
                                rev=rev,
                                side=side,
                                excursion=excursion,
                                session=trade_session,
                                break_vol=vol,
                                break_floor_pct=pct,
                                origin_session=origin,
                                trade_session=trade_session,
                                stitched=stitched,
                                form_end_offset=ooff,
                            )
                    else:
                        if session_at_index(chain.segments, exc_end_g) != trade_session:
                            continue
                        stack_idx = band_stack_index(ordered_origin, lo, hi, origin) or 0
                        pending.append(
                            PendingZone(
                                origin_session=origin,
                                origin_dir=str(origin_dir),
                                floor_pct=floor_pct,
                                place=place_i,
                                lo=lo,
                                hi=hi,
                                business_done=band.business_done,
                                marks=marks,
                                excursion=excursion,
                                exc_end=exc_end_local,
                                row_b=band.row_b,
                                stack_idx=int(stack_idx),
                                break_floor_pct=pct,
                                break_volume=vol,
                                volume_baseline=total,
                                rolling_lookback=lb,
                            )
                        )
    return out


def run_stitched_rolling_ladder(
    sessions_root: Path,
    floors: list[int],
    break_pcts: list[int],
    lookbacks: list[int],
    sessions: list[Path] | None = None,
    target_tier: int = 1,
    strategies: list[str] | None = None,
) -> dict[tuple[int, int], list[TradeResult]]:
    """One tape pass for all rolling lookbacks × break % (single strategy default)."""
    from session_volume import baselines_for_day, load_contracts_series  # noqa: WPS433

    if sessions is None:
        sessions = list_session_dirs(sessions_root)
    lookbacks = sorted(set(int(x) for x in lookbacks))
    break_pcts = sorted(set(int(x) for x in break_pcts))
    strategies = list(strategies or ["single"])
    contracts = load_contracts_series(sessions)

    grid_keys = [(lb, bp) for lb in lookbacks for bp in break_pcts]
    pending: dict[tuple, PendingZone] = {}
    open_q: dict[tuple[int, int], dict[tuple, OpenLeg]] = {k: {} for k in grid_keys}
    results: dict[tuple[int, int], list[TradeResult]] = {k: [] for k in grid_keys}
    tape = IncrementalTape()
    entry_registry = (
        EntryBandRegistry()
        if USE_MULTI_SESSION_ENTRY_BOOK and USE_EFFICIENT_ENTRY_REGISTRY
        else None
    )

    def results_for_algo(strat: str, pz: PendingZone) -> list[TradeResult]:
        return results[(pz.rolling_lookback, pz.break_floor_pct)]

    def open_q_for_algo(strat: str, pz: PendingZone) -> dict[tuple, OpenLeg]:
        return open_q[(pz.rolling_lookback, pz.break_floor_pct)]

    write_sweep_progress(
        phase="sessions",
        session_total=len(sessions),
        extra={"lookbacks": lookbacks, "break_pcts": break_pcts, "floors": floors},
    )

    for i, sdir in enumerate(sessions, 1):
        tape.append(sdir)
        baselines = baselines_for_day(contracts, i - 1, lookbacks)
        nleg = sum(len(v) for v in results.values())
        write_sweep_progress(
            phase="sessions",
            session_i=i,
            session_total=len(sessions),
            session_name=sdir.name,
            pending=len(pending),
            legs_total=nleg,
        )
        if i == 1 or i % 10 == 0 or i == len(sessions):
            print(
                f"  [{i}/{len(sessions)}] {sdir.name} "
                f"baselines={baselines} pending={len(pending)} legs_total={nleg} "
                f"(lookbacks={len(lookbacks)} break_pcts={len(break_pcts)})",
                flush=True,
            )
        else:
            print(
                f"  [{i}/{len(sessions)}] {sdir.name} pending={len(pending)} legs_total={nleg}",
                flush=True,
            )

        for key in open_q:
            still_open: dict[tuple, OpenLeg] = {}
            for ol in open_q[key].values():
                if sdir.name <= ol.hold_session:
                    still_open[ol.key()] = ol
                    continue
                closed, still = continue_open_leg(ol, tape)
                if closed is not None:
                    results[key].append(closed)
                if still:
                    still_open[ol.key()] = ol
            open_q[key] = still_open

        pending = resolve_pending_batch(
            pending,
            sdir.name,
            tape,
            None,
            None,
            sessions_root,
            target_tier=target_tier,
            strategies=strategies,
            results_for_algo=results_for_algo,
            open_q_for_algo=open_q_for_algo,
            entry_registry=entry_registry,
        )

        if entry_registry is not None:
            entry_registry.register_session(
                sdir, tape, contracts, i - 1, floors, lookbacks
            )

        if USE_MULTI_SESSION_ENTRY_BOOK:
            if USE_EFFICIENT_ENTRY_REGISTRY and entry_registry is not None:
                day = process_session_day_rolling_grid_efficient(
                    tape,
                    sessions,
                    contracts,
                    tape.last_dir(),
                    floors,
                    break_pcts,
                    lookbacks,
                    set(pending.keys()),
                    entry_registry,
                    target_tier=target_tier,
                    strategies=strategies,
                )
            else:
                day = process_session_day_rolling_grid_multisession(
                tape,
                sessions,
                contracts,
                tape.last_dir(),
                floors,
                break_pcts,
                lookbacks,
                set(pending.keys()),
                target_tier=target_tier,
                strategies=strategies,
            )
        else:
            p, sz, hourly = tape.session_slice()
            day = process_session_day_rolling_grid(
                tape.last_dir(),
                p,
                sz,
                hourly,
                floors,
                break_pcts,
                baselines,
                target_tier=target_tier,
                strategies=strategies,
            )
        for key, (day_by_strat, new_pending) in day.items():
            for strat, day_results in day_by_strat.items():
                ingest_legs(day_results, results[key], open_q[key], sessions_root, tape)
            for pz in new_pending:
                pending.setdefault(pz.key(), pz)

    for key in open_q:
        for ol in open_q[key].values():
            results[key].append(ol.trade)

    return results


def legs_from_pending_hit(
    pz: PendingZone,
    rev: int,
    tape: IncrementalTape,
    target_tier: int = 1,
    strategy: str = "single",
    sessions_root: Path | None = None,
) -> list[TradeResult]:
    chain = tape.chain()
    ooff = tape.offset(pz.origin_session)
    side = "buy" if pz.excursion == "down" else "sell"
    vb = pz.volume_baseline or None
    origin_dir = Path(pz.origin_dir)
    meta = json.loads((origin_dir / "meta.json").read_text())
    total = int(vb) if vb else int(meta["contracts"])
    ordered = ordered_for_origin(origin_dir, pz.floor_pct, vb)
    trade_session = session_at_index(chain.segments, rev)
    root = sessions_root or origin_dir.parent
    all_sessions = list_session_dirs(root)
    if USE_CROSS_SESSION_STACK:
        o_stack = ordered_stack_stitched(
            tape,
            all_sessions,
            pz.origin_session,
            trade_session,
            pz.floor_pct,
            pz.rolling_lookback or 20,
        )
    else:
        z_all = pd.read_csv(origin_dir / "z_all.csv")
        fallback = ordered_stack_for_entry(z_all, total, pz.floor_pct)
        if fallback is None:
            fallback = ordered_for_origin(
                origin_dir, stack_floor_pct_for_entry(pz.floor_pct), vb
            )
        o_stack = annotate_origin_stack(fallback, pz.origin_session, ooff)
    if o_stack.empty:
        z_all = pd.read_csv(origin_dir / "z_all.csv")
        fallback = ordered_stack_for_entry(z_all, total, pz.floor_pct)
        if fallback is None:
            fallback = ordered_for_origin(origin_dir, stack_floor_pct_for_entry(pz.floor_pct), vb)
        o_stack = annotate_origin_stack(fallback, pz.origin_session, ooff)
    row = SimpleNamespace(
        lo=pz.lo,
        hi=pz.hi,
        done=pz.business_done,
        b=pz.row_b,
        Index=pz.stack_idx,
    )
    common = dict(
        ordered=ordered,
        ordered_stack=o_stack,
        row=row,
        place_i=pz.place,
        marks=pz.marks,
        floor_pct=pz.floor_pct,
        rev=rev,
        side=side,
        excursion=pz.excursion,
        label_session=trade_session,
        origin_session=pz.origin_session,
        trade_session=trade_session,
        stitched=True,
        form_end_offset=ooff,
    )
    if is_stitched_scale(strategy):
        return legs_for_revisit_scale_out(
            chain.p,
            chain.sz,
            chain.hourly,
            **common,
            strategy=STITCHED_SCALE_STRATEGIES[strategy],
            break_floor=pz.break_volume,
            break_floor_pct=pz.break_floor_pct,
        )
    return legs_for_revisit(
        chain.p,
        chain.sz,
        chain.hourly,
        **common,
        target_tier=target_tier,
        break_floor=pz.break_volume,
        break_floor_pct=pz.break_floor_pct,
    )


def resolve_pending_batch(
    pending: dict[tuple, PendingZone],
    session_name: str,
    tape: IncrementalTape,
    results: list[TradeResult] | None,
    open_q: dict[tuple, OpenLeg] | None,
    sessions_root: Path,
    target_tier: int = 1,
    strategy: str = "single",
    strategies: list[str] | None = None,
    results_for: Callable[[PendingZone], list[TradeResult]] | None = None,
    open_q_for: Callable[[PendingZone], dict[tuple, OpenLeg]] | None = None,
    results_for_algo: Callable[[str, PendingZone], list[TradeResult]] | None = None,
    open_q_for_algo: Callable[[str, PendingZone], dict[tuple, OpenLeg]] | None = None,
    entry_registry: EntryBandRegistry | None = None,
) -> dict[tuple, PendingZone]:
    """One pass over new prints for all active pending zones."""
    chain = tape.chain()
    end = len(chain.p)
    still: dict[tuple, PendingZone] = {}
    active = [pz for pz in pending.values() if session_name > pz.origin_session]
    session_start = chain.segments[-1][1] if chain.segments else 0
    found = find_pending_revisits(
        chain.p, active, tape.offset, session_start, end
    )

    for pz in pending.values():
        if session_name <= pz.origin_session:
            still[pz.key()] = pz
            continue
        k = pz.key()
        if k in found:
            if strategies and results_for_algo and open_q_for_algo:
                for strat in strategies:
                    ingest_legs(
                        legs_from_pending_hit(
                            pz,
                            found[k],
                            tape,
                            target_tier=target_tier,
                            strategy=strat,
                            sessions_root=sessions_root,
                        ),
                        results_for_algo(strat, pz),
                        open_q_for_algo(strat, pz),
                        sessions_root,
                        tape,
                    )
            else:
                res = results_for(pz) if results_for else results
                oq = open_q_for(pz) if open_q_for else open_q
                ingest_legs(
                    legs_from_pending_hit(
                        pz,
                        found[k],
                        tape,
                        target_tier=target_tier,
                        strategy=strategy,
                        sessions_root=sessions_root,
                    ),
                    res,
                    oq,
                    sessions_root,
                    tape,
                )
            continue
        pz.scan_from = end
        pz.carry_sessions += 1
        if pz.carry_sessions <= MAX_CARRY_SESSIONS:
            still[pz.key()] = pz
        elif entry_registry is not None:
            entry_registry.mark_carry_dead(pz)
    return still


def run_stitched_multi_break(
    sessions_root: Path,
    floors: list[int],
    break_pcts: list[int],
    sessions: list[Path] | None = None,
    target_tier: int = 1,
    strategy: str = "single",
    strategies: list[str] | None = None,
    volume_basis: str = "session_final",
    rolling_lookback: int = 20,
) -> dict[int, list[TradeResult]]:
    """One session-chain pass; break % values share tape, zone geometry, and revisit detection."""
    multi = run_stitched_multi(
        sessions_root,
        floors,
        break_pcts,
        sessions=sessions,
        target_tier=target_tier,
        strategies=strategies or [strategy],
        volume_basis=volume_basis,
        rolling_lookback=rolling_lookback,
    )
    strat = (strategies or [strategy])[0]
    return {bp: multi[(strat, bp)] for bp in break_pcts}


def run_stitched_multi(
    sessions_root: Path,
    floors: list[int],
    break_pcts: list[int],
    sessions: list[Path] | None = None,
    target_tier: int = 1,
    strategies: list[str] | None = None,
    volume_basis: str = "session_final",
    rolling_lookback: int = 20,
) -> dict[tuple[str, int], list[TradeResult]]:
    """One tape pass: each (algo, break_floor_pct) gets its own legs; setups are shared."""
    if sessions is None:
        sessions = list_session_dirs(sessions_root)
    from session_volume import volume_baseline_for_day  # noqa: WPS433
    break_pcts = sorted(set(int(x) for x in break_pcts))
    strategies = list(strategies or ["single"])
    pending: dict[tuple, PendingZone] = {}
    open_q: dict[tuple[str, int], dict[tuple, OpenLeg]] = {
        (s, bp): {} for s in strategies for bp in break_pcts
    }
    results: dict[tuple[str, int], list[TradeResult]] = {
        (s, bp): [] for s in strategies for bp in break_pcts
    }
    tape = IncrementalTape()

    def results_for_algo(strat: str, pz: PendingZone) -> list[TradeResult]:
        return results[(strat, pz.break_floor_pct)]

    def open_q_for_algo(strat: str, pz: PendingZone) -> dict[tuple, OpenLeg]:
        return open_q[(strat, pz.break_floor_pct)]

    for i, sdir in enumerate(sessions, 1):
        tape.append(sdir)
        baseline = volume_baseline_for_day(
            sessions, i - 1, mode=volume_basis, lookback=rolling_lookback
        )
        if i == 1 or i % 10 == 0 or i == len(sessions):
            nleg = sum(len(v) for v in results.values())
            print(
                f"  [{i}/{len(sessions)}] {sdir.name} "
                f"baseline={baseline} pending={len(pending)} legs_total={nleg} "
                f"(basis={volume_basis} algos={len(strategies)} break_pcts={len(break_pcts)})",
                flush=True,
            )

        for key in open_q:
            still_open: dict[tuple, OpenLeg] = {}
            for ol in open_q[key].values():
                if sdir.name <= ol.hold_session:
                    still_open[ol.key()] = ol
                    continue
                closed, still = continue_open_leg(ol, tape)
                if closed is not None:
                    results[key].append(closed)
                if still:
                    still_open[ol.key()] = ol
            open_q[key] = still_open

        pending = resolve_pending_batch(
            pending,
            sdir.name,
            tape,
            None,
            None,
            sessions_root,
            target_tier=target_tier,
            strategies=strategies,
            results_for_algo=results_for_algo,
            open_q_for_algo=open_q_for_algo,
        )

        p, sz, hourly = tape.session_slice()
        day_by_pct = process_session_day_multi(
            tape.last_dir(),
            p,
            sz,
            hourly,
            floors,
            break_pcts,
            target_tier=target_tier,
            strategies=strategies,
            volume_baseline=baseline,
        )
        for pct, (day_by_strat, new_pending) in day_by_pct.items():
            for strat, day_results in day_by_strat.items():
                ingest_legs(day_results, results[(strat, pct)], open_q[(strat, pct)], sessions_root, tape)
            for pz in new_pending:
                pending.setdefault(pz.key(), pz)

    for key in open_q:
        for ol in open_q[key].values():
            results[key].append(ol.trade)

    return results


def run_stitched(
    sessions_root: Path,
    floors: list[int],
    sessions: list[Path] | None = None,
    target_tier: int = 1,
    strategy: str = "single",
    break_floor_pct: int = 5,
) -> list[TradeResult]:
    return run_stitched_multi_break(
        sessions_root,
        floors,
        [break_floor_pct],
        sessions=sessions,
        target_tier=target_tier,
        strategy=strategy,
    )[break_floor_pct]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=MCI_OUT / "backtest_revisit_stitched")
    ap.add_argument("--floors", default="5,10,15,20,30,40,50,60,70,80,90,100")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument(
        "--target-tier",
        type=int,
        default=1,
        help="profit-side target: 1=nearest untested zone (algo 1), 2-4=next zones",
    )
    ap.add_argument(
        "--strategy",
        choices=("single", "scale_out", "scale_out_be", "scale_out_ratchet"),
        default="single",
        help="single=target tier; scale_out*=4 lots peel T1–T4 (fixed / BE after T1 / ratchet stops)",
    )
    ap.add_argument(
        "--break-floor-pct",
        type=int,
        default=5,
        help="min %% of session contracts outside zone to confirm break (independent of --floors)",
    )
    args = ap.parse_args()
    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    break_floor_pct = int(args.break_floor_pct)
    args.out.mkdir(parents=True, exist_ok=True)

    sessions = list_session_dirs(args.sessions_root)
    if args.limit:
        sessions = sessions[: args.limit]

    print(
        f"Stitched backtest {len(sessions)} sessions, floors={floors}, "
        f"break_floor_pct={break_floor_pct}, target_tier={args.target_tier}, strategy={args.strategy}",
        flush=True,
    )
    rows = run_stitched(
        args.sessions_root,
        floors,
        sessions,
        target_tier=args.target_tier,
        strategy=args.strategy,
        break_floor_pct=break_floor_pct,
    )
    if not rows:
        print("no trades")
        return 1

    path = args.out / "trades.csv"
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(asdict(rows[0]).keys()))
        w.writeheader()
        for r in rows:
            w.writerow(asdict(r))

    summary = summarize(rows)
    summary.to_csv(args.out / "summary_by_floor.csv", index=False)

    df = pd.DataFrame(asdict(r) for r in rows)
    st = df[df.stitched == True]  # noqa: E712
    sd = df[df.stitched == False]  # noqa: E712
    op = df[df.outcome == "open"]
    print(f"\nWrote {path} ({len(rows)} legs)")
    print(f"  same-day: {len(sd)} legs  stitched: {len(st)} legs  still open: {len(op)}")
    if not summary.empty:
        print(summary.to_string(index=False))

    import subprocess

    subprocess.run(
        [
            sys.executable,
            str(HERE / "export_backtest_report.py"),
            "--trades",
            str(path),
            "--out",
            str(args.out / "report"),
        ],
        check=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
