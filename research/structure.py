"""Price-action structure: range, leg start, leg (excursion → next balance).

Leg definition (locked intent):
  - Range: established balance (two-sided trade in bounded hi/lo).
  - Leg start: break out of an established range one direction.
  - Leg: from that excursion until the *next* range establishes (may never revisit old range).
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

TICK = 0.01


@dataclass(frozen=True)
class Range:
    session: str
    k_lo: int
    k_hi: int
    p_lo: float
    p_hi: float
    n_buckets: int

    @property
    def width_ticks(self) -> float:
        return (self.p_hi - self.p_lo) / TICK


@dataclass(frozen=True)
class LegStart:
    session: str
    k: int
    price: float
    direction: int  # +1 up break, -1 down break
    range: Range


@dataclass(frozen=True)
class Leg:
    session: str
    k_open: int
    k_close: int
    p_open: float
    p_close: float
    direction: int
    p_extreme: float
    ticks: float
    start: LegStart
    close_range: Range


@dataclass
class StructureConfig:
    min_range_buckets: int = 18
    min_range_ticks: float = 12.0
    max_range_ticks: float = 55.0
    max_drift_ticks: float = 18.0
    max_drift_ratio: float = 0.35
    break_ticks: float = 4.0
    min_leg_buckets: int = 12
    touch_upper_q: float = 0.70
    touch_lower_q: float = 0.30


def load_session_buckets(mo_path: Path | str, session: str) -> list[tuple[int, float]]:
    rows: list[tuple[int, float]] = []
    with open(mo_path, encoding="utf-8") as f:
        rd = csv.DictReader(f)
        for r in rd:
            if r["session"] != session:
                continue
            rows.append((int(r["bucket_start_contracts"]), float(r["mid"])))
    return rows


def _established(
    window: list[tuple[int, float]],
    cfg: StructureConfig,
) -> Range | None:
    if len(window) < cfg.min_range_buckets:
        return None
    ps = [p for _, p in window]
    lo, hi = min(ps), max(ps)
    width_ticks = (hi - lo) / TICK
    if width_ticks < cfg.min_range_ticks or width_ticks > cfg.max_range_ticks:
        return None
    drift_ticks = abs(ps[-1] - ps[0]) / TICK
    if drift_ticks > cfg.max_drift_ticks or drift_ticks > cfg.max_drift_ratio * width_ticks:
        return None
    span = hi - lo
    upper = lo + span * cfg.touch_upper_q
    lower = lo + span * cfg.touch_lower_q
    if not (any(p >= upper for p in ps) and any(p <= lower for p in ps)):
        return None
    midline = (hi + lo) / 2
    crosses = sum(1 for a, b in zip(ps, ps[1:]) if (a - midline) * (b - midline) < 0)
    if crosses < 1:
        return None
    ks = [k for k, _ in window]
    return Range("", min(ks), max(ks), lo, hi, len(window))


def detect_structure(
    session: str,
    buckets: list[tuple[int, float]],
    cfg: StructureConfig | None = None,
) -> tuple[list[Range], list[LegStart], list[Leg]]:
    """Return ranges, leg starts, and completed legs for one session."""
    cfg = cfg or StructureConfig()
    ranges: list[Range] = []
    starts: list[LegStart] = []
    legs: list[Leg] = []

    if len(buckets) < cfg.min_range_buckets + 2:
        return ranges, starts, legs

    mode = "seek"
    active: Range | None = None
    leg_start: LegStart | None = None
    leg_open_k = 0
    leg_dir = 0
    leg_extreme = 0.0
    post_break: list[tuple[int, float]] = []

    break_eps = cfg.break_ticks * TICK

    for i in range(cfg.min_range_buckets - 1, len(buckets)):
        k, mid = buckets[i]
        window = buckets[i - cfg.min_range_buckets + 1 : i + 1]

        if mode == "seek":
            est = _established(window, cfg)
            if est:
                active = Range(session, est.k_lo, est.k_hi, est.p_lo, est.p_hi, est.n_buckets)
                ranges.append(active)
                mode = "range"

        elif mode == "range":
            assert active is not None
            if mid > active.p_hi + break_eps:
                ls = LegStart(session, k, mid, +1, active)
                starts.append(ls)
                leg_start = ls
                leg_open_k = k
                leg_dir = +1
                leg_extreme = mid
                post_break = [(k, mid)]
                mode = "leg"
            elif mid < active.p_lo - break_eps:
                ls = LegStart(session, k, mid, -1, active)
                starts.append(ls)
                leg_start = ls
                leg_open_k = k
                leg_dir = -1
                leg_extreme = mid
                post_break = [(k, mid)]
                mode = "leg"

        elif mode == "leg":
            assert leg_start is not None
            post_break.append((k, mid))
            if leg_dir > 0:
                leg_extreme = max(leg_extreme, mid)
            else:
                leg_extreme = min(leg_extreme, mid)

            if len(post_break) < cfg.min_leg_buckets:
                continue

            for wlen in range(cfg.min_range_buckets, len(post_break) + 1):
                sub = post_break[-wlen:]
                nest = _established(sub, cfg)
                if nest is None:
                    continue
                nest = Range(session, nest.k_lo, nest.k_hi, nest.p_lo, nest.p_hi, nest.n_buckets)
                if nest.k_lo <= leg_open_k:
                    continue
                legs.append(
                    Leg(
                        session=session,
                        k_open=leg_open_k,
                        k_close=nest.k_hi,
                        p_open=leg_start.price,
                        p_close=mid,
                        direction=leg_dir,
                        p_extreme=leg_extreme,
                        ticks=(mid - leg_start.price) / TICK * leg_dir,
                        start=leg_start,
                        close_range=nest,
                    )
                )
                ranges.append(nest)
                active = nest
                leg_start = None
                post_break = []
                mode = "range"
                break

    return ranges, starts, legs


def summarize(session: str, buckets: list[tuple[int, float]], cfg: StructureConfig | None = None) -> str:
    ranges, starts, legs = detect_structure(session, buckets, cfg)
    lines = [f"=== {session}  buckets={len(buckets)} ==="]
    lines.append(f"ranges={len(ranges)}  leg_starts={len(starts)}  legs={len(legs)}")
    for i, r in enumerate(ranges[:8]):
        lines.append(
            f"  R{i+1}  k={r.k_lo:,}-{r.k_hi:,}  "
            f"{r.p_lo:.2f}-{r.p_hi:.2f}  ({r.width_ticks:.0f} ticks, n={r.n_buckets})"
        )
    if len(ranges) > 8:
        lines.append(f"  ... +{len(ranges)-8} ranges")
    for i, ls in enumerate(starts[:8]):
        lines.append(
            f"  START{i+1}  k={ls.k:,}  {ls.price:.2f}  dir={'UP' if ls.direction>0 else 'DN'}  "
            f"from {ls.range.p_lo:.2f}-{ls.range.p_hi:.2f}"
        )
    for i, leg in enumerate(legs[:8]):
        lines.append(
            f"  LEG{i+1}  k={leg.k_open:,}-{leg.k_close:,}  "
            f"{'UP' if leg.direction>0 else 'DN'}  ext={leg.p_extreme:.2f}  "
            f"move={leg.ticks:+.0f} ticks  close_rng={leg.close_range.p_lo:.2f}-{leg.close_range.p_hi:.2f}"
        )
    return "\n".join(lines)
