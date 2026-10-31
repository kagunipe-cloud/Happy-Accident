"""Magnet acceptance: clustered highs/lows → box → loss."""
from __future__ import annotations

from dataclasses import dataclass

from range_channel import TICK, ChannelConfig, PriceChannel, channel_for_balance_window
from volume_frame import VolumeBar, VolumeFrame

SOURCE_LOT_SIZE = 250
MIN_BARS = 4
MIN_TESTS_PER_SIDE = 2
MAGNET_CLUSTER_TICKS = 10.0
MAX_FORM_BARS = 60


@dataclass(frozen=True)
class AcceptanceZone:
    """One acceptance episode: forming → locked (gained) → optionally lost."""

    channel: PriceChannel
    inside_frac: float
    k_form: int
    i_form: int
    k_gain: int
    i_gain: int
    k_loss: int | None = None
    i_loss: int | None = None

    @property
    def session(self) -> str:
        return self.channel.session

    @property
    def status(self) -> str:
        return "lost" if self.k_loss is not None else "active"

    @property
    def k_lo(self) -> int:
        return self.k_form

    @property
    def k_hi(self) -> int:
        return self.k_loss if self.k_loss is not None else self.channel.k_hi

    @property
    def p_lo(self) -> float:
        return self.channel.p_lo

    @property
    def p_hi(self) -> float:
        return self.channel.p_hi

    @property
    def tol(self) -> float:
        return self.channel.tol

    @property
    def p_accept_lo(self) -> float:
        return self.p_lo - self.tol

    @property
    def p_accept_hi(self) -> float:
        return self.p_hi + self.tol

    @property
    def p_mid(self) -> float:
        return (self.p_lo + self.p_hi) / 2

    @property
    def width_ticks(self) -> float:
        return self.channel.width_ticks

    def bounds_at(self, i: int) -> tuple[float, float]:
        return self.channel.bounds_at(i)

    def price_accepted(self, m: float, i: int | None = None) -> bool:
        if i is None:
            return self.p_accept_lo <= m <= self.p_accept_hi
        p_lo, p_hi = self.bounds_at(i)
        tol = self.tol
        return (p_lo - tol) <= m <= (p_hi + tol)


@dataclass
class AcceptanceConfig:
    channel: ChannelConfig | None = None
    min_bars: int = MIN_BARS
    min_tests_per_side: int = MIN_TESTS_PER_SIDE
    magnet_cluster_ticks: float = MAGNET_CLUSTER_TICKS
    max_form_bars: int = MAX_FORM_BARS
    tol_frac: float = 0.10

    def __post_init__(self) -> None:
        if self.channel is None:
            self.channel = ChannelConfig()


def _tol(p_lo: float, p_hi: float, frac: float) -> float:
    return frac * max(TICK, p_hi - p_lo)


def _inside_frac(bars: list[VolumeBar], p_lo: float, p_hi: float) -> float:
    if not bars:
        return 0.0
    return sum(1 for b in bars if p_lo <= b.close <= p_hi) / len(bars)


@dataclass(frozen=True)
class _TouchBand:
    """2+ touch prices within gap_ticks, with bar span of member touches."""

    p_lo: float
    p_hi: float
    i_first: int
    i_last: int
    n_touches: int


def _failed_upper(bar: VolumeBar, p_lo: float, p_hi: float) -> bool:
    """
    Failed push up: reach upper magnet, close back below (not blow-through).
    """
    if bar.high < p_hi - TICK:
        return False
    return bar.close < p_hi


def _failed_lower(bar: VolumeBar, p_lo: float, p_hi: float) -> bool:
    """
    Failed push down: reach lower magnet, close back above (not blow-through).
    """
    if bar.low > p_lo + TICK:
        return False
    return bar.close > p_lo


def _count_failed_tests(
    bars: list[VolumeBar],
    p_lo: float,
    p_hi: float,
    i_first: int,
    i_last: int,
) -> tuple[int, int]:
    """Distinct failed tests — one count per push toward each magnet."""
    upper = 0
    lower = 0
    in_upper = False
    in_lower = False
    for t in range(i_first, i_last + 1):
        b = bars[t]
        fu = _failed_upper(b, p_lo, p_hi)
        fl = _failed_lower(b, p_lo, p_hi)
        if fu and not in_upper:
            upper += 1
            in_upper = True
        elif not fu:
            in_upper = False
        if fl and not in_lower:
            lower += 1
            in_lower = True
        elif not fl:
            in_lower = False
    return upper, lower


def _cluster_touch_bands(
    bars: list[VolumeBar],
    *,
    use_high: bool,
    gap_ticks: float,
) -> list[_TouchBand]:
    """
    Max-diameter clusters: 2+ highs (or lows) whose span is <= gap_ticks.
    """
    gap = gap_ticks * TICK
    pts = [
        (i, b.high if use_high else b.low)
        for i, b in enumerate(bars)
    ]
    if len(pts) < 2:
        return []
    pts.sort(key=lambda x: x[1])
    merged: dict[tuple[float, float], set[int]] = {}
    band_prices: dict[tuple[float, float], tuple[float, float]] = {}
    i = 0
    for j in range(len(pts)):
        while pts[j][1] - pts[i][1] > gap:
            i += 1
        if j - i + 1 < 2:
            continue
        group = pts[i : j + 1]
        p_lo = min(p for _, p in group)
        p_hi = max(p for _, p in group)
        key = (p_lo, p_hi)
        idxs = {idx for idx, _ in group}
        band_prices[key] = (p_lo, p_hi)
        if key not in merged:
            merged[key] = set(idxs)
            continue
        merged[key].update(idxs)
    out: list[_TouchBand] = []
    for key, idxs in merged.items():
        p_lo, p_hi = band_prices[key]
        out.append(
            _TouchBand(
                p_lo,
                p_hi,
                min(idxs),
                max(idxs),
                len(idxs),
            )
        )
    return out


def _upper_band_valid(bars: list[VolumeBar], band: _TouchBand) -> bool:
    """Reject upper cluster when any close between its touches prints above it."""
    for t in range(band.i_first, band.i_last + 1):
        if bars[t].close > band.p_hi:
            return False
    return True


def _lower_band_valid(bars: list[VolumeBar], band: _TouchBand) -> bool:
    """Reject lower cluster when any close between its touches prints below it."""
    for t in range(band.i_first, band.i_last + 1):
        if bars[t].close < band.p_lo:
            return False
    return True


@dataclass(frozen=True)
class _MagnetBox:
    """Local upper+lower magnet pair boxed over their shared touch span."""

    p_lo: float
    p_hi: float
    i_first: int
    i_last: int


def _bands_overlap(a: _TouchBand, b: _TouchBand) -> bool:
    return a.i_first <= b.i_last and b.i_first <= a.i_last


def _pair_magnet_box(
    bars: list[VolumeBar],
    lower: _TouchBand,
    upper: _TouchBand,
    *,
    min_tests: int = MIN_TESTS_PER_SIDE,
) -> _MagnetBox | None:
    """Upper/lower in the same area: overlap in time, box without crossing closes."""
    if upper.n_touches < min_tests or lower.n_touches < min_tests:
        return None
    if upper.p_lo <= lower.p_hi:
        return None
    if not _bands_overlap(upper, lower):
        return None
    p_lo, p_hi = lower.p_lo, upper.p_hi
    i_first = min(lower.i_first, upper.i_first)
    i_last = max(lower.i_last, upper.i_last)
    failed_up, failed_lo = _count_failed_tests(bars, p_lo, p_hi, i_first, i_last)
    if failed_up < min_tests or failed_lo < min_tests:
        return None
    for t in range(i_first, i_last + 1):
        close = bars[t].close
        if close < p_lo or close > p_hi:
            return None
    return _MagnetBox(p_lo, p_hi, i_first, i_last)


def _magnet_box(
    bars: list[VolumeBar],
    *,
    cluster_ticks: float = MAGNET_CLUSTER_TICKS,
    min_tests: int = MIN_TESTS_PER_SIDE,
) -> _MagnetBox | None:
    """
    Cluster highs and lows separately, then pair bands that overlap in time.
    Magnets = lower cluster floor → upper cluster ceiling. Lock requires
    2+ failed pushes up and 2+ failed pushes down at those magnets (reach
    and close back, not blow-through), with no close outside the box.
    """
    if len(bars) < MIN_BARS:
        return None
    upper_bands = _cluster_touch_bands(
        bars, use_high=True, gap_ticks=cluster_ticks,
    )
    lower_bands = _cluster_touch_bands(
        bars, use_high=False, gap_ticks=cluster_ticks,
    )
    valid_uppers = [b for b in upper_bands if _upper_band_valid(bars, b)]
    valid_lowers = [b for b in lower_bands if _lower_band_valid(bars, b)]
    if not valid_uppers or not valid_lowers:
        return None

    best: tuple[_MagnetBox, float] | None = None
    for lower in valid_lowers:
        for upper in valid_uppers:
            box = _pair_magnet_box(
                bars, lower, upper, min_tests=min_tests,
            )
            if box is None:
                continue
            width = box.p_hi - box.p_lo
            if best is None or width > best[1]:
                best = (box, width)
    if best is None:
        return None
    return best[0]


def _magnet_bounds(
    bars: list[VolumeBar],
    *,
    cluster_ticks: float = MAGNET_CLUSTER_TICKS,
) -> tuple[float, float] | None:
    box = _magnet_box(bars, cluster_ticks=cluster_ticks)
    if box is None:
        return None
    return box.p_lo, box.p_hi


def _find_zone_from_start(
    bars: list[VolumeBar],
    start_i: int,
    cfg: AcceptanceConfig,
) -> tuple[int, int, int, float, float] | None:
    """
    Grow a window from start_i while a local upper/lower box still fits.
    Lock at the widest box before the cluster pairing breaks.
    """
    n = len(bars)
    min_end = start_i + cfg.min_bars - 1
    max_end = min(n - 1, start_i + cfg.max_form_bars - 1)
    if min_end > max_end:
        return None

    best: tuple[int, int, int, float, float, float] | None = None
    for end_i in range(min_end, max_end + 1):
        box = _magnet_box(
            bars[start_i : end_i + 1],
            cluster_ticks=cfg.magnet_cluster_ticks,
            min_tests=cfg.min_tests_per_side,
        )
        if box is None:
            continue
        abs_form = start_i + box.i_first
        abs_gain = start_i + box.i_last
        width = box.p_hi - box.p_lo
        if best is None or width > best[5]:
            best = (end_i, abs_form, abs_gain, box.p_lo, box.p_hi, width)
    if best is None:
        return None
    end_i, abs_form, abs_gain, p_lo, p_hi, _ = best
    return end_i, abs_form, abs_gain, p_lo, p_hi


def _close_inside(
    bar: VolumeBar,
    p_lo: float,
    p_hi: float,
    tol_frac: float,
) -> bool:
    tol = _tol(p_lo, p_hi, tol_frac)
    return (p_lo - tol) <= bar.close <= (p_hi + tol)


def _make_zone(
    session: str,
    buckets: list[tuple[int, float]],
    bars: list[VolumeBar],
    start_i: int,
    end_i: int,
    form_i: int,
    gain_i: int,
    p_lo: float,
    p_hi: float,
    ch_cfg: ChannelConfig,
    *,
    loss_i: int | None,
) -> AcceptanceZone:
    ch = channel_for_balance_window(
        session, buckets, start_i, end_i, p_lo, p_hi, ch_cfg,
    )
    seg_bars = bars[start_i : end_i + 1]
    return AcceptanceZone(
        channel=ch,
        inside_frac=_inside_frac(seg_bars, p_lo, p_hi),
        k_form=buckets[form_i][0],
        i_form=form_i,
        k_gain=buckets[gain_i][0],
        i_gain=gain_i,
        k_loss=buckets[loss_i][0] if loss_i is not None else None,
        i_loss=loss_i,
    )


def detect_acceptance_zones(
    session: str,
    buckets: list[tuple[int, float]],
    cfg: AcceptanceConfig | None = None,
    *,
    merge: bool = False,
    bars: list[VolumeBar] | None = None,
) -> list[AcceptanceZone]:
    """Magnet ranges: clustered highs/lows → box → loss on close outside band."""
    del merge
    cfg = cfg or AcceptanceConfig()
    ch_cfg = cfg.channel or ChannelConfig()
    if bars is None:
        bars = [VolumeBar(k, c, c, c, c) for k, c in buckets]
    if len(bars) != len(buckets):
        raise ValueError("bars and buckets length mismatch")
    if len(bars) < cfg.min_bars + 1:
        return []

    tol_frac = cfg.tol_frac
    n = len(bars)
    out: list[AcceptanceZone] = []
    start_i = 0

    while start_i <= n - cfg.min_bars:
        hit = _find_zone_from_start(bars, start_i, cfg)
        if hit is None:
            start_i += 1
            continue

        end_i, form_i, gain_i, frozen_lo, frozen_hi = hit

        loss_i: int | None = None
        for j in range(max(end_i, gain_i) + 1, n):
            if not _close_inside(bars[j], frozen_lo, frozen_hi, tol_frac):
                loss_i = j
                break

        zone_end_i = loss_i if loss_i is not None else n - 1

        out.append(
            _make_zone(
                session,
                buckets,
                bars,
                form_i,
                zone_end_i,
                form_i,
                gain_i,
                frozen_lo,
                frozen_hi,
                ch_cfg,
                loss_i=loss_i,
            )
        )
        if loss_i is not None:
            start_i = loss_i + 1
        else:
            start_i = n

    return out


def acceptance_lost_at(
    zone: AcceptanceZone,
    buckets: list[tuple[int, float]],
    i: int,
    cfg: AcceptanceConfig | None = None,
) -> bool:
    if zone.i_loss is None or i < zone.i_gain:
        return False
    cfg = cfg or AcceptanceConfig()
    mids = [p for _, p in buckets]
    return i >= zone.i_loss and not zone.price_accepted(mids[i], i)


def find_acceptance_loss(
    zone: AcceptanceZone,
    buckets: list[tuple[int, float]],
    cfg: AcceptanceConfig | None = None,
) -> tuple[int, int] | None:
    del buckets, cfg
    if zone.i_loss is None or zone.k_loss is None:
        return None
    return zone.i_loss, zone.k_loss


def zones_covering_k(zones: list[AcceptanceZone], k: int) -> list[AcceptanceZone]:
    return [z for z in zones if z.k_gain <= k <= z.k_hi]


def summarize_acceptance(
    session: str,
    buckets: list[tuple[int, float]],
    cfg: AcceptanceConfig | None = None,
    *,
    merge: bool = False,
    bars: list[VolumeBar] | None = None,
) -> str:
    cfg = cfg or AcceptanceConfig()
    if bars is None:
        bars = [VolumeBar(k, c, c, c, c) for k, c in buckets]
    zones = detect_acceptance_zones(session, buckets, cfg, merge=merge, bars=bars)
    lines = [f"=== {session}  acceptance={len(zones)}  buckets={len(buckets)} ==="]
    for i, z in enumerate(zones, start=1):
        if z.k_loss is not None:
            tail = f" form@{z.k_form:,} gain@{z.k_gain:,} lost@{z.k_loss:,}"
        else:
            tail = f" form@{z.k_form:,} gain@{z.k_gain:,} active"
        failed_up, failed_lo = _count_failed_tests(
            bars, z.p_lo, z.p_hi, z.i_form, z.i_gain,
        )
        lines.append(
            f"  Z{i}  magnets {z.p_lo:.2f}-{z.p_hi:.2f}  accept {z.p_accept_lo:.2f}-{z.p_accept_hi:.2f}  "
            f"inside={z.inside_frac:.0%}  failed={failed_up}+{failed_lo}{tail}"
        )
    return "\n".join(lines)
