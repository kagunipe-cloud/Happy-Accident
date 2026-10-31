"""Horizontal price channels: >=3 tests per side, 10% tolerance bands."""
from __future__ import annotations

import csv
import statistics as st
from dataclasses import dataclass
from pathlib import Path

from volume_frame import VolumeBar, VolumeFrame, mids_to_source_bars, resample_bars, resample_buckets

TICK = 0.01

# MO csv is built at 250-contract resolution; consolidation rules below are
# expressed in *contracts* so they stay stable when the volume-frame changes.
SOURCE_LOT_SIZE = 250
MIN_BALANCE_CONTRACTS = 7_500  # e.g. 30 bars @ 250-lot chart
SUSTAINED_OUTSIDE_CONTRACTS = 500  # e.g. 2 bars @ 250-lot chart


@dataclass(frozen=True)
class PriceChannel:
    session: str
    k_lo: int
    k_hi: int
    p_lo: float
    p_hi: float
    lower_tests: int
    upper_tests: int
    shape: str = "horizontal"  # horizontal | flag | wedge
    p_lo_start: float | None = None
    p_hi_start: float | None = None
    p_lo_end: float | None = None
    p_hi_end: float | None = None
    i_lo_idx: int = 0
    i_hi_idx: int = 0

    @property
    def width_ticks(self) -> float:
        return (self.p_hi - self.p_lo) / TICK

    @property
    def tol(self) -> float:
        return 0.10 * (self.p_hi - self.p_lo)

    def bounds_at(self, i: int) -> tuple[float, float]:
        """Lower/upper boundary at bucket index i (interpolated for flag/wedge)."""
        if self.shape == "horizontal" or self.p_lo_start is None:
            return self.p_lo, self.p_hi
        span = max(1, self.i_hi_idx - self.i_lo_idx)
        t = max(0.0, min(1.0, (i - self.i_lo_idx) / span))
        p_lo = self.p_lo_start + t * (self.p_lo_end - self.p_lo_start)
        p_hi = self.p_hi_start + t * (self.p_hi_end - self.p_hi_start)
        return p_lo, p_hi


@dataclass
class ChannelConfig:
    min_tests: int = 2
    tol_frac: float = 0.10
    min_width_ticks: float = 0.0
    max_width_ticks: float = 1e9
    extrema_order: int = 5
    cluster_ticks: float = 8.0
    merge_price_ticks: float = 6.0
    volume_frame: VolumeFrame | None = None
    min_balance_contracts: int = MIN_BALANCE_CONTRACTS
    sustained_outside_contracts: int = SUSTAINED_OUTSIDE_CONTRACTS
    min_inside_frac: float = 0.75
    max_drift_ratio: float | None = None  # None = allow flags/wedges (no drift gate)
    lo_quantile: float = 0.12
    hi_quantile: float = 0.88
    outside_run_bars: int | None = None  # default: derived from sustained_outside_contracts

    def __post_init__(self) -> None:
        if self.volume_frame is None:
            self.volume_frame = VolumeFrame(lot_size=SOURCE_LOT_SIZE, source_lot_size=SOURCE_LOT_SIZE)

    @property
    def min_balance_buckets(self) -> int:
        return self.volume_frame.bars_for_contracts(self.min_balance_contracts)

    @property
    def sustained_outside_bars(self) -> int:
        if self.outside_run_bars is not None:
            return self.outside_run_bars
        return self.volume_frame.bars_for_contracts(self.sustained_outside_contracts)


def load_session_bars(
    mo_path: Path | str,
    session: str,
    frame: VolumeFrame | None = None,
) -> list[VolumeBar]:
    """Load session OHLC candles at the requested volume-frame."""
    vf = frame or VolumeFrame(lot_size=SOURCE_LOT_SIZE, source_lot_size=SOURCE_LOT_SIZE)
    rows: list[tuple[int, float]] = []
    with open(mo_path, encoding="utf-8") as f:
        rd = csv.DictReader(f)
        for r in rd:
            if r["session"] != session:
                continue
            rows.append((int(r["bucket_start_contracts"]), float(r["mid"])))
    return resample_bars(mids_to_source_bars(rows), vf)


def load_session_buckets(
    mo_path: Path | str,
    session: str,
    frame: VolumeFrame | None = None,
) -> list[tuple[int, float]]:
    """Load session mids; optionally re-aggregate to a larger volume-frame."""
    bars = load_session_bars(mo_path, session, frame)
    return [(b.k, b.close) for b in bars]


def local_extrema(mids: list[float], order: int) -> tuple[list[int], list[int]]:
    peaks: list[int] = []
    troughs: list[int] = []
    for i in range(order, len(mids) - order):
        w = mids[i - order : i + order + 1]
        m = mids[i]
        if m == max(w):
            peaks.append(i)
        if m == min(w):
            troughs.append(i)
    return peaks, troughs


def cluster_levels(
    prices: list[float],
    cluster_ticks: float,
    min_count: int = 1,
) -> list[float]:
    if not prices:
        return []
    tol = cluster_ticks * TICK
    sorted_p = sorted(prices)
    clusters: list[list[float]] = [[sorted_p[0]]]
    for p in sorted_p[1:]:
        if p - clusters[-1][-1] <= tol:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    return [st.median(c) for c in clusters if len(c) >= min_count]


def count_tests_in_band(idxs: list[int], mids: list[float], band_lo: float, band_hi: float) -> int:
    """Discrete entries into [band_lo, band_hi]."""
    tests = 0
    inside = False
    for i in idxs:
        m = mids[i]
        now = band_lo <= m <= band_hi
        if now and not inside:
            tests += 1
        inside = now
    return tests


def touch_span(
    buckets: list[tuple[int, float]],
    mids: list[float],
    lower_band: tuple[float, float],
    upper_band: tuple[float, float],
) -> tuple[int, int] | None:
    """Volume span from first to last touch of either test band."""
    touched: list[int] = []
    for i, m in enumerate(mids):
        in_lo = lower_band[0] <= m <= lower_band[1]
        in_hi = upper_band[0] <= m <= upper_band[1]
        if in_lo or in_hi:
            touched.append(i)
    if not touched:
        return None
    return buckets[touched[0]][0], buckets[touched[-1]][0]


def _segment_quantile_bounds(
    mids: list[float],
    i0: int,
    i1: int,
    cfg: ChannelConfig,
) -> tuple[float, float]:
    seg = mids[i0 : i1 + 1]
    if not seg:
        return 0.0, 0.0
    ps = sorted(seg)
    p_lo = ps[int(cfg.lo_quantile * (len(ps) - 1))]
    p_hi = ps[int(cfg.hi_quantile * (len(ps) - 1))]
    return p_lo, p_hi


def _classify_consolidation_shape(
    mids: list[float],
    start_i: int,
    end_i: int,
    p_lo: float,
    p_hi: float,
    cfg: ChannelConfig,
) -> tuple[str, float, float, float, float]:
    """Label horizontal balance vs parallel flag vs converging wedge."""
    head = min(end_i - start_i + 1, max(cfg.min_balance_buckets // 2, 8))
    p_lo_s, p_hi_s = _segment_quantile_bounds(mids, start_i, min(end_i, start_i + head - 1), cfg)
    p_lo_e, p_hi_e = _segment_quantile_bounds(mids, max(start_i, end_i - head + 1), end_i, cfg)
    w_s = max(TICK, p_hi_s - p_lo_s)
    w_e = max(TICK, p_hi_e - p_lo_e)
    span = max(1, end_i - start_i)
    lower_slope = abs(p_lo_e - p_lo_s) / span / TICK
    upper_slope = abs(p_hi_e - p_hi_s) / span / TICK

    if w_e / w_s < 0.72:
        shape = "wedge"
    elif abs(upper_slope - lower_slope) <= 0.04 and max(lower_slope, upper_slope) >= 0.03:
        shape = "flag"
    else:
        shape = "horizontal"
        p_lo_s, p_hi_s, p_lo_e, p_hi_e = p_lo, p_hi, p_lo, p_hi
    return shape, p_lo_s, p_hi_s, p_lo_e, p_hi_e


def _candidate_balance_bounds(
    mids: list[float],
    cfg: ChannelConfig,
) -> tuple[float, float] | None:
    if len(mids) < cfg.min_balance_buckets:
        return None
    ps = sorted(mids)
    p_lo = ps[int(cfg.lo_quantile * (len(ps) - 1))]
    p_hi = ps[int(cfg.hi_quantile * (len(ps) - 1))]
    if p_hi <= p_lo:
        return None
    inside = sum(1 for m in mids if p_lo <= m <= p_hi) / len(mids)
    if inside < cfg.min_inside_frac:
        return None
    width_ticks = (p_hi - p_lo) / TICK
    drift_ticks = abs(mids[-1] - mids[0]) / TICK
    if cfg.max_drift_ratio is not None and width_ticks > 0:
        if drift_ticks > cfg.max_drift_ratio * width_ticks:
            return None
    return p_lo, p_hi


def _tests_for_bounds(
    mids: list[float],
    p_lo: float,
    p_hi: float,
    cfg: ChannelConfig,
) -> tuple[int, int]:
    tol = cfg.tol_frac * (p_hi - p_lo)
    rel = list(range(len(mids)))
    lt = count_tests_in_band(rel, mids, p_lo, p_lo + tol)
    ut = count_tests_in_band(rel, mids, p_hi - tol, p_hi)
    return lt, ut


def price_in_balance(m: float, p_lo: float, p_hi: float, cfg: ChannelConfig) -> bool:
    """Inside channel or its 10% test bands (failed pops still count as balance)."""
    tol = cfg.tol_frac * (p_hi - p_lo)
    return (p_lo - tol) <= m <= (p_hi + tol)


def _balance_continues(
    mids: list[float],
    j: int,
    ch: PriceChannel,
    cfg: ChannelConfig,
    outside_run: int,
) -> tuple[bool, int]:
    """Allow failed pops; end balance after sustained trade outside test bands."""
    p_lo, p_hi = ch.bounds_at(j)
    tol = cfg.tol_frac * (p_hi - p_lo)
    m = mids[j]
    if (p_lo - tol) <= m <= (p_hi + tol):
        return True, 0
    outside_run += 1
    return outside_run < cfg.sustained_outside_bars, outside_run


def channel_for_balance_window(
    session: str,
    buckets: list[tuple[int, float]],
    i_lo: int,
    i_hi: int,
    p_lo: float,
    p_hi: float,
    cfg: ChannelConfig,
) -> PriceChannel:
    mids = [p for _, p in buckets]
    seg = mids[i_lo : i_hi + 1]
    lt, ut = _tests_for_bounds(seg, p_lo, p_hi, cfg)
    shape, p_lo_s, p_hi_s, p_lo_e, p_hi_e = _classify_consolidation_shape(
        mids, i_lo, i_hi, p_lo, p_hi, cfg
    )
    return PriceChannel(
        session,
        buckets[i_lo][0],
        buckets[i_hi][0],
        p_lo,
        p_hi,
        lt,
        ut,
        shape=shape,
        p_lo_start=p_lo_s,
        p_hi_start=p_hi_s,
        p_lo_end=p_lo_e,
        p_hi_end=p_hi_e,
        i_lo_idx=i_lo,
        i_hi_idx=i_hi,
    )


def detect_consolidation_ranges(
    session: str,
    buckets: list[tuple[int, float]],
    cfg: ChannelConfig | None = None,
) -> list[PriceChannel]:
    """Operative balance windows: horizontals freeze once >=3 tests/side, end on break."""
    cfg = cfg or ChannelConfig()
    if len(buckets) < cfg.min_balance_buckets:
        return []

    mids = [p for _, p in buckets]
    n = len(buckets)
    out: list[PriceChannel] = []
    i = 0

    while i <= n - cfg.min_balance_buckets:
        frozen: tuple[float, float] | None = None
        frozen_ch: PriceChannel | None = None
        start_i: int | None = None
        end = i + cfg.min_balance_buckets - 1
        outside_run = 0

        for j in range(i + cfg.min_balance_buckets - 1, n):
            if frozen is None:
                bounds = _candidate_balance_bounds(mids[i : j + 1], cfg)
                if bounds is None:
                    continue
                p_lo, p_hi = bounds
                lt, ut = _tests_for_bounds(mids[i : j + 1], p_lo, p_hi, cfg)
                if lt < cfg.min_tests or ut < cfg.min_tests:
                    continue
                frozen = (p_lo, p_hi)
                start_i = _balance_start_index(mids, i, j, p_lo, p_hi, cfg)
                end = j
                outside_run = 0
                frozen_ch = channel_for_balance_window(
                    session, buckets, start_i, end, p_lo, p_hi, cfg
                )
                continue

            assert frozen_ch is not None
            alive, outside_run = _balance_continues(mids, j, frozen_ch, cfg, outside_run)
            if not alive:
                break
            end = j
            p_lo, p_hi = frozen
            frozen_ch = channel_for_balance_window(
                session, buckets, start_i, end, p_lo, p_hi, cfg
            )

        if frozen is None or start_i is None or frozen_ch is None:
            i += 1
            continue

        out.append(frozen_ch)
        i = end + 1

    return out


def _balance_start_index(
    mids: list[float],
    i: int,
    j: int,
    p_lo: float,
    p_hi: float,
    cfg: ChannelConfig,
) -> int:
    """Earliest index in [i, j] where frozen bounds already have >=3 tests/side."""
    for s in range(i, j + 1):
        if j - s + 1 < cfg.min_balance_buckets:
            continue
        lt, ut = _tests_for_bounds(mids[s : j + 1], p_lo, p_hi, cfg)
        if lt >= cfg.min_tests and ut >= cfg.min_tests:
            return s
    return j


def channel_at_levels(
    session: str,
    buckets: list[tuple[int, float]],
    p_lo: float,
    p_hi: float,
    cfg: ChannelConfig,
) -> PriceChannel | None:
    if p_hi <= p_lo:
        return None
    width_ticks = (p_hi - p_lo) / TICK
    if width_ticks < cfg.min_width_ticks or width_ticks > cfg.max_width_ticks:
        return None

    mids = [p for _, p in buckets]
    rel = list(range(len(mids)))
    tol = cfg.tol_frac * (p_hi - p_lo)
    lower = (p_lo, p_lo + tol)
    upper = (p_hi - tol, p_hi)

    lt = count_tests_in_band(rel, mids, *lower)
    ut = count_tests_in_band(rel, mids, *upper)
    if lt < cfg.min_tests or ut < cfg.min_tests:
        return None

    span = touch_span(buckets, mids, lower, upper)
    if span is None:
        return None
    k_lo, k_hi = span
    return PriceChannel(session, k_lo, k_hi, p_lo, p_hi, lt, ut)


def _same_channel(a: PriceChannel, b: PriceChannel, cfg: ChannelConfig) -> bool:
    return (
        abs(a.p_lo - b.p_lo) / TICK <= cfg.merge_price_ticks
        and abs(a.p_hi - b.p_hi) / TICK <= cfg.merge_price_ticks
    )


def _better_channel(a: PriceChannel, b: PriceChannel) -> PriceChannel:
    """Prefer more balanced / stronger test counts."""
    sa = min(a.lower_tests, a.upper_tests)
    sb = min(b.lower_tests, b.upper_tests)
    if sa != sb:
        return a if sa > sb else b
    if a.lower_tests + a.upper_tests != b.lower_tests + b.upper_tests:
        return a if a.lower_tests + a.upper_tests > b.lower_tests + b.upper_tests else b
    return a if a.width_ticks <= b.width_ticks else b


def dedupe_channels(channels: list[PriceChannel], cfg: ChannelConfig) -> list[PriceChannel]:
    """Collapse near-duplicate levels and drop price-nested subsets."""
    by_price: list[PriceChannel] = []
    for c in sorted(channels, key=lambda x: (-min(x.lower_tests, x.upper_tests), x.width_ticks)):
        merged = False
        for i, p in enumerate(by_price):
            if _same_channel(c, p, cfg):
                by_price[i] = _better_channel(c, p)
                merged = True
                break
        if not merged:
            by_price.append(c)

    tol = cfg.merge_price_ticks * TICK
    picked: list[PriceChannel] = []
    for c in sorted(by_price, key=lambda x: (-min(x.lower_tests, x.upper_tests), -x.width_ticks)):
        nested = False
        for p in picked:
            if p.p_lo <= c.p_lo + tol and p.p_hi >= c.p_hi - tol:
                if p.p_lo < c.p_lo - tol or p.p_hi > c.p_hi + tol:
                    if min(p.lower_tests, p.upper_tests) >= min(c.lower_tests, c.upper_tests):
                        nested = True
                        break
        if not nested:
            picked.append(c)
    picked.sort(key=lambda c: (c.p_lo, c.p_hi))
    return picked


def detect_channels(
    session: str,
    buckets: list[tuple[int, float]],
    cfg: ChannelConfig | None = None,
) -> list[PriceChannel]:
    cfg = cfg or ChannelConfig()
    if len(buckets) < cfg.extrema_order * 4:
        return []

    mids = [p for _, p in buckets]
    peaks, troughs = local_extrema(mids, cfg.extrema_order)
    if not peaks or not troughs:
        return []

    supports = cluster_levels(
        [mids[i] for i in troughs],
        cfg.cluster_ticks,
        min_count=cfg.min_tests,
    )
    resistances = cluster_levels(
        [mids[i] for i in peaks],
        cfg.cluster_ticks,
        min_count=cfg.min_tests,
    )

    raw: list[PriceChannel] = []
    for p_lo in supports:
        for p_hi in resistances:
            ch = channel_at_levels(session, buckets, p_lo, p_hi, cfg)
            if ch:
                raw.append(ch)

    return dedupe_channels(raw, cfg)


def summarize(
    session: str,
    buckets: list[tuple[int, float]],
    cfg: ChannelConfig | None = None,
    *,
    consolidation: bool = False,
) -> str:
    cfg = cfg or ChannelConfig()
    chs = detect_consolidation_ranges(session, buckets, cfg) if consolidation else detect_channels(session, buckets, cfg)
    label = "consolidations" if consolidation else "channels"
    lines = [f"=== {session}  {label}={len(chs)}  buckets={len(buckets)} ==="]
    for i, c in enumerate(chs):
        lines.append(
            f"  C{i+1}  k={c.k_lo:,}-{c.k_hi:,}  "
            f"{c.p_lo:.2f}-{c.p_hi:.2f}  ({c.width_ticks:.0f}t)  "
            f"tests lo={c.lower_tests} hi={c.upper_tests}  tol±={c.tol:.3f}"
        )
    return "\n".join(lines)
