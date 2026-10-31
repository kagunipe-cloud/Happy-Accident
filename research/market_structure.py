"""Market structure: range → excursion break → leg 1 → untested leg-start zone."""
from __future__ import annotations

from dataclasses import dataclass, replace

from range_channel import (
    TICK,
    ChannelConfig,
    PriceChannel,
    count_tests_in_band,
    detect_consolidation_ranges,
)
from volume_frame import VolumeBar


def _acceptance_confirm_k(
    session: str,
    buckets: list[tuple[int, float]],
    k_excursion: int,
    ch: PriceChannel,
    cfg: StructureConfig,
) -> int | None:
    """Volume k where acceptance gain/loss confirms the true high/low."""
    from price_acceptance import AcceptanceConfig, detect_acceptance_zones

    episodes = detect_acceptance_zones(
        session,
        buckets,
        AcceptanceConfig(channel=cfg.channel),
    )
    tol = ch.tol
    best: int | None = None
    for ep in episodes:
        confirm_k = ep.k_loss if ep.k_loss is not None else ep.k_gain
        if confirm_k is None or confirm_k > k_excursion:
            continue
        if ep.p_accept_hi < ch.p_lo - tol or ep.p_accept_lo > ch.p_hi + tol:
            continue
        if best is None or confirm_k > best:
            best = confirm_k
    return best


def _leg_start_formed_k(
    session: str,
    buckets: list[tuple[int, float]],
    k_excursion: int,
    ch: PriceChannel,
    cfg: StructureConfig,
) -> int:
    """True leg start exists only after acceptance confirms the extremum."""
    confirm = _acceptance_confirm_k(session, buckets, k_excursion, ch, cfg)
    if confirm is None:
        return k_excursion
    return max(confirm, k_excursion)


@dataclass(frozen=True)
class ExcursionBreak:
    session: str
    k: int
    price: float
    direction: int  # +1 up, -1 down
    range: PriceChannel


@dataclass(frozen=True)
class LegOne:
    session: str
    k_break: int
    k_peak: int
    k_end: int
    p_break: float
    p_peak: float
    p_end: float
    break_event: ExcursionBreak


@dataclass(frozen=True)
class StructureEvent:
    """One consolidation → break → leg1 → zone chain."""

    consolidation: PriceChannel
    break_event: ExcursionBreak
    leg1: LegOne
    zone: LegStartZone
    score: float


@dataclass(frozen=True)
class LegStartZone:
    """Portion of leg 1 outside the range; extends forward until first test."""
    origin_session: str
    range: PriceChannel
    p_lo: float
    p_hi: float
    k_origin: int
    k_excursion: int
    k_leg1_end: int
    k_leg_start_formed: int
    k_first_test: int | None = None
    first_test_session: str | None = None
    tested: bool = False

    @property
    def k_extend_end(self) -> int | None:
        return self.k_first_test if self.tested else None


@dataclass
class StructureConfig:
    channel: ChannelConfig | None = None
    reestablish_contracts: int = 20_000
    reestablish_inside_frac: float = 0.55
    reestablish_max_drift_ratio: float = 0.30
    min_outside_ticks: float = 25.0
    min_break_ticks: float = 27.0
    leg1_search_contracts: int = 55_000
    excursion_search_contracts: int = 12_500
    max_break_after_contracts: int = 6_250
    max_break_before_contracts: int = 15_000
    reestablish_buckets: int = 80
    leg1_search_buckets: int = 220
    excursion_search_buckets: int = 50
    max_break_after_balance_buckets: int = 25
    max_break_before_balance_buckets: int = 60

    def __post_init__(self) -> None:
        if self.channel is None:
            self.channel = ChannelConfig()
        vf = self.channel.volume_frame
        self.reestablish_buckets = vf.bars_for_contracts(self.reestablish_contracts)
        self.leg1_search_buckets = vf.bars_for_contracts(self.leg1_search_contracts)
        self.excursion_search_buckets = vf.bars_for_contracts(self.excursion_search_contracts)
        self.max_break_after_balance_buckets = vf.bars_for_contracts(self.max_break_after_contracts)
        self.max_break_before_balance_buckets = vf.bars_for_contracts(self.max_break_before_contracts)


def _operative_bounds(ch: PriceChannel, i: int) -> tuple[float, float]:
    """Operative boundary that must break for the leg out to begin."""
    if ch.shape == "horizontal":
        return ch.p_lo, ch.p_hi
    return ch.bounds_at(i)


def _inside_operative(m: float, i: int, ch: PriceChannel) -> bool:
    p_lo, p_hi = _operative_bounds(ch, i)
    return p_lo <= m <= p_hi


def _outside_operative_up(m: float, i: int, ch: PriceChannel, min_ticks: float = 0.0) -> bool:
    _, p_hi = _operative_bounds(ch, i)
    return (m - p_hi) / TICK >= min_ticks


def _outside_operative_down(m: float, i: int, ch: PriceChannel, min_ticks: float = 0.0) -> bool:
    p_lo, _ = _operative_bounds(ch, i)
    return (p_lo - m) / TICK >= min_ticks


def _valid_excursion_price(m: float, i: int, ch: PriceChannel, direction: int) -> bool:
    """Horizontal: must clear flat range. Wedge/flag: sloped break suffices (may sit inside horizontals)."""
    if direction > 0:
        return _outside_operative_up(m, i, ch)
    return _outside_operative_down(m, i, ch)


def range_re_established(
    buckets: list[tuple[int, float]],
    i_start: int,
    i_end: int,
    ch: PriceChannel,
    cfg: StructureConfig,
) -> bool:
    """Balance resumes after a candidate break (range still established)."""
    if i_end <= i_start:
        return False
    seg = buckets[i_start : i_end + 1]
    above_excursion = 0.0
    below_excursion = 0.0
    inside_n = 0
    mids_seg: list[float] = []
    for off, (_, m) in enumerate(seg):
        i = i_start + off
        p_lo, p_hi = _operative_bounds(ch, i)
        mids_seg.append(m)
        if p_lo <= m <= p_hi:
            inside_n += 1
        if m > p_hi:
            above_excursion = max(above_excursion, (m - p_hi) / TICK)
        if m < p_lo:
            below_excursion = max(below_excursion, (p_lo - m) / TICK)
    if above_excursion >= cfg.min_outside_ticks or below_excursion >= cfg.min_outside_ticks:
        return False
    inside = inside_n / len(seg)
    if inside >= 0.80:
        return True
    width_ticks = (ch.p_hi - ch.p_lo) / TICK
    drift_ticks = abs(mids_seg[-1] - mids_seg[0]) / TICK
    if inside >= cfg.reestablish_inside_frac and drift_ticks <= cfg.reestablish_max_drift_ratio * width_ticks:
        return True
    if inside >= 0.50:
        rel = list(range(len(mids_seg)))
        tol = cfg.channel.tol_frac * (ch.p_hi - ch.p_lo)
        lt = count_tests_in_band(rel, mids_seg, ch.p_lo, ch.p_lo + tol)
        ut = count_tests_in_band(rel, mids_seg, ch.p_hi - tol, ch.p_hi)
        if lt >= cfg.channel.min_tests and ut >= cfg.channel.min_tests:
            return True
    return False


def _peak_outside_ticks(
    buckets: list[tuple[int, float]],
    i_break: int,
    ch: PriceChannel,
    cfg: StructureConfig,
) -> float:
    end = min(len(buckets) - 1, i_break + cfg.reestablish_buckets)
    outside: list[float] = []
    for i in range(i_break, end + 1):
        _, p_hi = _operative_bounds(ch, i)
        m = buckets[i][1]
        if m > p_hi:
            outside.append(m)
    if not outside:
        return 0.0
    _, p_hi0 = _operative_bounds(ch, i_break)
    return (max(outside) - p_hi0) / TICK


def find_excursion_break(
    session: str,
    buckets: list[tuple[int, float]],
    ch: PriceChannel,
    cfg: StructureConfig | None = None,
) -> ExcursionBreak | None:
    """First break after which the range is no longer re-established."""
    cfg = cfg or StructureConfig()
    i_lo = next((i for i, (k, _) in enumerate(buckets) if k >= ch.k_lo), len(buckets))
    inside_seen = False
    for direction in (+1, -1):
        inside_seen = False
        for i, (k, m) in enumerate(buckets):
            if i < i_lo:
                continue
            if _inside_operative(m, i, ch):
                inside_seen = True
            if not inside_seen:
                continue
            if direction > 0:
                if not _outside_operative_up(m, i, ch, cfg.min_break_ticks):
                    continue
            else:
                if not _outside_operative_down(m, i, ch, cfg.min_break_ticks):
                    continue
            end = min(len(buckets) - 1, i + cfg.reestablish_buckets)
            if range_re_established(buckets, i, end, ch, cfg):
                continue
            if direction > 0:
                if _peak_outside_ticks(buckets, i, ch, cfg) < cfg.min_outside_ticks:
                    continue
            else:
                if _trough_outside_ticks(buckets, i, ch, cfg) < cfg.min_outside_ticks:
                    continue
            return ExcursionBreak(session, k, m, direction, ch)
    return None


def _trough_outside_ticks(
    buckets: list[tuple[int, float]],
    i_break: int,
    ch: PriceChannel,
    cfg: StructureConfig,
) -> float:
    end = min(len(buckets) - 1, i_break + cfg.reestablish_buckets)
    outside: list[float] = []
    for i in range(i_break, end + 1):
        p_lo_i, _ = _operative_bounds(ch, i)
        m = buckets[i][1]
        if m < p_lo_i:
            outside.append(m)
    if not outside:
        return 0.0
    p_lo0, _ = _operative_bounds(ch, i_break)
    return (p_lo0 - min(outside)) / TICK


def _ohlc(
    buckets: list[tuple[int, float]],
    bars: list[VolumeBar] | None,
) -> tuple[list[float], list[float]]:
    mids = [p for _, p in buckets]
    if bars is not None and len(bars) == len(buckets):
        return [b.high for b in bars], [b.low for b in bars]
    return mids, mids


def find_excursion_extreme(
    buckets: list[tuple[int, float]],
    i_break: int,
    direction: int,
    ch: PriceChannel,
    cfg: StructureConfig | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> tuple[int, float] | None:
    """Bar where the permanent leg out begins (impulse extreme before leg 1 reverses)."""
    cfg = cfg or StructureConfig()
    mids = [p for _, p in buckets]
    up = highs if highs else mids
    down = lows if lows else mids
    n = len(buckets)
    end = min(n, i_break + cfg.leg1_search_buckets)

    if direction > 0:
        i_exc, p_exc = i_break, up[i_break]
        for i in range(i_break + 1, end):
            if up[i] > p_exc:
                i_exc, p_exc = i, up[i]
    else:
        i_exc, p_exc = i_break, down[i_break]
        for i in range(i_break + 1, end):
            if down[i] < p_exc:
                i_exc, p_exc = i, down[i]

    if not _valid_excursion_price(p_exc, i_exc, ch, direction):
        return None
    return i_exc, p_exc


def _build_structure_event(
    session: str,
    buckets: list[tuple[int, float]],
    ch: PriceChannel,
    brk: ExcursionBreak,
    cfg: StructureConfig,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> StructureEvent | None:
    i_break = next(i for i, (k, _) in enumerate(buckets) if k == brk.k)
    if i_break <= 0:
        return None
    exc = find_excursion_extreme(
        buckets, i_break, brk.direction, ch, cfg, highs, lows,
    )
    if exc is None:
        return None
    i_excursion, p_excursion = exc
    i_end, p_end = find_leg1_end(buckets, i_break, brk.direction, cfg, highs, lows)
    _, p_bound = _operative_bounds(ch, i_break)
    if brk.direction > 0:
        outside = (p_excursion - p_bound) / TICK
    else:
        p_bound, _ = _operative_bounds(ch, i_break)
        outside = (p_bound - p_excursion) / TICK
    if outside < cfg.min_outside_ticks:
        return None

    k_end = buckets[i_end][0]
    k_excursion = buckets[i_excursion][0]
    k_formed = _leg_start_formed_k(session, buckets, k_excursion, ch, cfg)
    k_balance_end = buckets[i_break - 1][0]
    ch_use = PriceChannel(
        session,
        ch.k_lo,
        k_balance_end,
        ch.p_lo,
        ch.p_hi,
        ch.lower_tests,
        ch.upper_tests,
        shape=ch.shape,
        p_lo_start=ch.p_lo_start,
        p_hi_start=ch.p_hi_start,
        p_lo_end=ch.p_lo_end,
        p_hi_end=ch.p_hi_end,
        i_lo_idx=ch.i_lo_idx,
        i_hi_idx=ch.i_hi_idx,
    )
    brk = ExcursionBreak(session, brk.k, brk.price, brk.direction, ch_use)
    leg1 = LegOne(
        session=session,
        k_break=brk.k,
        k_peak=k_excursion,
        k_end=k_end,
        p_break=brk.price,
        p_peak=p_excursion,
        p_end=p_end,
        break_event=brk,
    )
    zone = leg_start_zone_from_leg1(
        buckets, brk, i_break, i_excursion, k_end, k_formed, ch, highs,
    )
    if zone is None:
        return None
    i_balance_end = next(i for i, (k, _) in enumerate(buckets) if k == ch.k_hi)
    gap = i_break - i_balance_end
    score = outside - 0.25 * abs(gap)
    return StructureEvent(ch_use, brk, leg1, zone, score)


def find_all_structures(
    session: str,
    buckets: list[tuple[int, float]],
    channels: list[PriceChannel],
    cfg: StructureConfig,
    bars: list[VolumeBar] | None = None,
) -> list[StructureEvent]:
    """Every consolidation with a valid up-break → leg1 → zone (not just one winner)."""
    highs, lows = _ohlc(buckets, bars)
    events: list[StructureEvent] = []
    for ch in channels:
        brk = find_excursion_break(session, buckets, ch, cfg)
        if not brk or brk.direction <= 0:
            continue
        i_break = next(i for i, (k, _) in enumerate(buckets) if k == brk.k)
        i_balance_end = next(i for i, (k, _) in enumerate(buckets) if k == ch.k_hi)
        gap = i_break - i_balance_end
        if gap < -cfg.max_break_before_balance_buckets or gap > cfg.max_break_after_balance_buckets:
            continue
        ev = _build_structure_event(
            session, buckets, ch, brk, cfg, highs, lows,
        )
        if ev:
            events.append(ev)
    events.sort(key=lambda e: e.break_event.k)
    return events


def _pick_primary_event(events: list[StructureEvent]) -> StructureEvent | None:
    """Zone-carry anchor: strongest excursion cluster, latest break within it."""
    if not events:
        return None
    groups: dict[int, list[StructureEvent]] = {}
    for e in events:
        key = round(e.leg1.p_end / TICK)
        groups.setdefault(key, []).append(e)
    best = max(
        groups.values(),
        key=lambda g: (max(x.leg1.p_peak for x in g), max(x.break_event.k for x in g)),
    )
    return max(best, key=lambda e: e.break_event.k)


def find_leg1_end(
    buckets: list[tuple[int, float]],
    i_break: int,
    direction: int,
    cfg: StructureConfig | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> tuple[int, float]:
    """Opposite swing extreme after the full post-break impulse."""
    cfg = cfg or StructureConfig()
    mids = [p for _, p in buckets]
    up = highs if highs else mids
    down = lows if lows else mids
    n = len(buckets)

    i_impulse = i_break
    p_impulse = up[i_break] if direction > 0 else down[i_break]
    for i in range(i_break, min(n, i_break + cfg.leg1_search_buckets)):
        if direction > 0 and up[i] > p_impulse:
            i_impulse, p_impulse = i, up[i]
        elif direction < 0 and down[i] < p_impulse:
            i_impulse, p_impulse = i, down[i]

    if direction > 0:
        tail = range(i_impulse, min(n, i_impulse + cfg.leg1_search_buckets))
        i_end = min(tail, key=lambda j: down[j])
    else:
        tail = range(i_impulse, min(n, i_impulse + cfg.leg1_search_buckets))
        i_end = max(tail, key=lambda j: up[j])
    return i_end, mids[i_end]


def leg_start_zone_from_leg1(
    buckets: list[tuple[int, float]],
    brk: ExcursionBreak,
    i_break: int,
    i_excursion: int,
    k_leg1_end: int,
    k_leg_start_formed: int,
    ch: PriceChannel | None = None,
    highs: list[float] | None = None,
) -> LegStartZone | None:
    """Outside-operative prices from range break through the leg-start excursion."""
    ch = ch or brk.range
    mids = [p for _, p in buckets]
    up = highs if highs else mids
    down = mids
    k_excursion = buckets[i_excursion][0]
    if brk.direction > 0:
        outside: list[float] = []
        for i in range(i_break, i_excursion + 1):
            _, bound = _operative_bounds(ch, i)
            if up[i] > bound:
                outside.append(up[i])
        if not outside:
            return None
        _, bound0 = _operative_bounds(ch, i_break)
        return LegStartZone(
            origin_session=brk.session,
            range=ch,
            p_lo=bound0,
            p_hi=max(outside),
            k_origin=brk.k,
            k_excursion=k_excursion,
            k_leg1_end=k_leg1_end,
            k_leg_start_formed=k_leg_start_formed,
        )
    outside = []
    for i in range(i_break, i_excursion + 1):
        bound, _ = _operative_bounds(ch, i)
        if down[i] < bound:
            outside.append(down[i])
    if not outside:
        return None
    bound0, _ = _operative_bounds(ch, i_break)
    return LegStartZone(
        origin_session=brk.session,
        range=ch,
        p_lo=min(outside),
        p_hi=bound0,
        k_origin=brk.k,
        k_excursion=k_excursion,
        k_leg1_end=k_leg1_end,
        k_leg_start_formed=k_leg_start_formed,
    )


def find_first_zone_test(
    buckets: list[tuple[int, float]],
    zone: LegStartZone,
    after_k: int,
) -> tuple[int, int, float] | None:
    """First zone entry after true leg start formed (and after_k)."""
    floor_k = max(after_k, zone.k_leg_start_formed)
    inside = False
    for i, (k, m) in enumerate(buckets):
        if k <= floor_k:
            inside = zone.p_lo <= m <= zone.p_hi
            continue
        now = zone.p_lo <= m <= zone.p_hi
        if now and not inside:
            return i, k, m
        inside = now
    return None


def analyze_session(
    session: str,
    buckets: list[tuple[int, float]],
    cfg: StructureConfig | None = None,
    pending_zone: LegStartZone | None = None,
    after_k: int = 0,
    bars: list[VolumeBar] | None = None,
) -> dict:
    cfg = cfg or StructureConfig()
    channels = detect_consolidation_ranges(session, buckets, cfg.channel)
    zone = pending_zone
    brk = None
    leg1 = None
    test_hit = None

    if zone and not zone.tested:
        hit = find_first_zone_test(buckets, zone, after_k)
        if hit:
            _, k_test, p_test = hit
            zone = replace(
                zone,
                k_first_test=k_test,
                first_test_session=session,
                tested=True,
            )
            test_hit = (k_test, p_test)

    events = find_all_structures(session, buckets, channels, cfg, bars)
    if zone is None:
        primary = _pick_primary_event(events)
        if primary:
            brk = primary.break_event
            leg1 = primary.leg1
            zone = primary.zone

    return {
        "session": session,
        "buckets": buckets,
        "channels": channels,
        "events": events,
        "break": brk,
        "leg1": leg1,
        "zone": zone,
        "test_hit": test_hit,
    }


def analyze_arc(
    sessions: list[str],
    load_buckets,
    cfg: StructureConfig | None = None,
    load_bars=None,
) -> list[dict]:
    cfg = cfg or StructureConfig()
    zone = None
    after_k = 0
    out: list[dict] = []
    for session in sessions:
        buckets = load_buckets(session)
        bars = load_bars(session) if load_bars else None
        r = analyze_session(session, buckets, cfg, zone, after_k, bars)
        zone = r["zone"]
        after_k = 0 if r["test_hit"] else after_k
        out.append(r)
    return out


def summarize_arc(
    sessions: list[str],
    load_buckets,
    cfg: StructureConfig | None = None,
) -> str:
    cfg = cfg or StructureConfig()
    rows = analyze_arc(sessions, load_buckets, cfg)
    lines: list[str] = []

    for r in rows:
        session = r["session"]
        zone = r["zone"]
        lines.append(f"=== {session} ===")
        if r["break"]:
            b = r["break"]
            ch = b.range
            lines.append(
                f"  BREAK k={b.k:,} {b.price:.2f}  range {ch.p_lo:.2f}-{ch.p_hi:.2f}"
            )
        if r["leg1"]:
            l = r["leg1"]
            lines.append(
                f"  LEG1 k={l.k_break:,}-{l.k_end:,}  "
                f"excursion@{l.k_peak:,} {l.p_peak:.2f}  leg-down@{l.k_end:,} {l.p_end:.2f}"
            )
        if zone:
            ext = "∞" if not zone.tested else f"{zone.k_first_test:,}"
            lines.append(
                f"  ZONE {zone.p_lo:.2f}-{zone.p_hi:.2f}  from k={zone.k_origin:,}  "
                f"formed@{zone.k_leg_start_formed:,}  extends→{ext}  tested={zone.tested}"
            )
        if r["test_hit"]:
            k, p = r["test_hit"]
            lines.append(f"  TEST k={k:,} mid={p:.2f}")
        lines.append("")

    return "\n".join(lines)
