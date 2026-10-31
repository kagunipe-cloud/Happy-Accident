#!/usr/bin/env python3
"""Same-day + multi-session stitched revisit backtest."""
from __future__ import annotations

import argparse
import csv
import json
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
    first_hour_excursion,
    first_valid_revisit,
    legs_for_revisit,
    pick_places,
    session_at_index,
    simulate_leg_after_fill,
    summarize,
    top_marks,
)
from stitch_chain import IncrementalTape, list_session_dirs  # noqa: E402

MAX_CARRY_SESSIONS = 5
ORDERED_CACHE: dict[tuple[str, int], pd.DataFrame] = {}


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
    scan_from: int = -1
    carry_sessions: int = 0

    def key(self) -> tuple:
        return (self.origin_session, self.floor_pct, self.lo, self.hi)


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
            }
        )
        return closed, False

    ol.last_i = exit_i
    ol.hold_session = trade_session
    ol.carry_sessions += 1
    if ol.carry_sessions > MAX_CARRY_SESSIONS:
        t2 = TradeResult(**{**asdict(t), "exit_i": exit_i, "trade_session": trade_session, "stitched": stitched or t.stitched})
        return t2, False
    return None, True


def ordered_for_origin(origin_dir: Path, floor_pct: int) -> pd.DataFrame:
    key = (str(origin_dir), floor_pct)
    if key not in ORDERED_CACHE:
        meta = json.loads((origin_dir / "meta.json").read_text())
        total = int(meta["contracts"])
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
) -> tuple[list[TradeResult], list[PendingZone]]:
    """Same-day trades + new pending zones; one z_all read, no extra tape load."""
    meta = json.loads((session_dir / "meta.json").read_text())
    session = meta["session"]
    total = int(meta["contracts"])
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
            exc = first_hour_excursion(hourly, lo, hi, b)
            if exc is None:
                continue
            excursion, exc_end = exc
            hit = first_valid_revisit(p, hourly, lo, hi, b)
            if hit is not None:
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
                    )
                )
    return results, pending


def legs_from_pending_hit(pz: PendingZone, rev: int, tape: IncrementalTape) -> list[TradeResult]:
    chain = tape.chain()
    ooff = tape.offset(pz.origin_session)
    side = "buy" if pz.excursion == "down" else "sell"
    ordered = ordered_for_origin(Path(pz.origin_dir), pz.floor_pct)
    row = SimpleNamespace(
        lo=pz.lo,
        hi=pz.hi,
        done=pz.business_done,
        b=pz.row_b,
        Index=pz.stack_idx,
    )
    trade_session = session_at_index(chain.segments, rev)
    return legs_for_revisit(
        chain.p,
        chain.sz,
        chain.hourly,
        ordered=ordered,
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


def resolve_pending_batch(
    pending: dict[tuple, PendingZone],
    session_name: str,
    tape: IncrementalTape,
    results: list[TradeResult],
    open_q: dict[tuple, OpenLeg],
    sessions_root: Path,
) -> dict[tuple, PendingZone]:
    """One pass over new prints for all active pending zones."""
    chain = tape.chain()
    end = len(chain.p)
    still: dict[tuple, PendingZone] = {}
    active = [pz for pz in pending.values() if session_name > pz.origin_session]
    found: dict[tuple, int] = {}

    for pz in active:
        ooff = tape.offset(pz.origin_session)
        if pz.scan_from < 0:
            pz.scan_from = ooff + pz.exc_end + 1

    if active:
        start = min(pz.scan_from for pz in active if pz.scan_from < end) if any(
            pz.scan_from < end for pz in active
        ) else end
        p = chain.p
        for i in range(start, end):
            for pz in active:
                k = pz.key()
                if k in found or i < pz.scan_from:
                    continue
                lo, hi = pz.lo, pz.hi
                if not (lo <= p[i] <= hi):
                    continue
                prev = p[i - 1]
                if pz.excursion == "down" and prev > hi:
                    found[k] = i
                elif pz.excursion == "up" and prev < lo:
                    found[k] = i

    for pz in pending.values():
        if session_name <= pz.origin_session:
            still[pz.key()] = pz
            continue
        k = pz.key()
        if k in found:
            ingest_legs(legs_from_pending_hit(pz, found[k], tape), results, open_q, sessions_root, tape)
            continue
        pz.scan_from = end
        pz.carry_sessions += 1
        if pz.carry_sessions <= MAX_CARRY_SESSIONS:
            still[pz.key()] = pz
    return still


def run_stitched(sessions_root: Path, floors: list[int], sessions: list[Path] | None = None) -> list[TradeResult]:
    if sessions is None:
        sessions = list_session_dirs(sessions_root)
    pending: dict[tuple, PendingZone] = {}
    open_q: dict[tuple, OpenLeg] = {}
    results: list[TradeResult] = []
    tape = IncrementalTape()

    for i, sdir in enumerate(sessions, 1):
        tape.append(sdir)
        if i == 1 or i % 10 == 0 or i == len(sessions):
            closed = sum(1 for r in results if r.outcome in ("win", "loss"))
            print(
                f"  [{i}/{len(sessions)}] {sdir.name} "
                f"closed={closed} pending={len(pending)} carry_open={len(open_q)} "
                f"(legs_in_csv_so_far={len(results)})",
                flush=True,
            )

        still_open: dict[tuple, OpenLeg] = {}
        for ol in open_q.values():
            if sdir.name <= ol.hold_session:
                still_open[ol.key()] = ol
                continue
            closed, still = continue_open_leg(ol, tape)
            if closed is not None:
                results.append(closed)
            if still:
                still_open[ol.key()] = ol
        open_q = still_open

        pending = resolve_pending_batch(
            pending, sdir.name, tape, results, open_q, sessions_root
        )

        p, sz, hourly = tape.session_slice()
        day_results, new_pending = process_session_day(tape.last_dir(), p, sz, hourly, floors)
        ingest_legs(day_results, results, open_q, sessions_root, tape)
        for pz in new_pending:
            pending.setdefault(pz.key(), pz)

    for ol in open_q.values():
        results.append(ol.trade)

    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-root", type=Path, default=MCI_OUT / "sessions")
    ap.add_argument("--out", type=Path, default=MCI_OUT / "backtest_revisit_stitched")
    ap.add_argument("--floors", default="5,10,15,20,30,40,50,60,70,80,90,100")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    floors = [int(x) for x in args.floors.split(",") if x.strip()]
    args.out.mkdir(parents=True, exist_ok=True)

    sessions = list_session_dirs(args.sessions_root)
    if args.limit:
        sessions = sessions[: args.limit]

    print(f"Stitched backtest {len(sessions)} sessions, floors={floors}", flush=True)
    rows = run_stitched(args.sessions_root, floors, sessions)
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
