"""Magnet acceptance → true high/low → operative tleg vs usurped POI."""
from __future__ import annotations

from dataclasses import dataclass, replace

from price_acceptance import AcceptanceConfig, AcceptanceZone, detect_acceptance_zones, _tol
from range_channel import TICK
from volume_frame import VolumeBar

PEAK_TAIL_CONTRACTS = 2_500


@dataclass(frozen=True)
class TrueExtremum:
    session: str
    direction: int
    episode: AcceptanceZone
    k_confirm: int
    i_confirm: int
    k_extremum: int
    i_extremum: int
    p_extremum: float
    is_operative: bool = True


@dataclass(frozen=True)
class ZoneBand:
    """Horizontal magnet band from loss forward until tested."""

    origin_session: str
    episode: AcceptanceZone
    direction: int
    p_lo: float
    p_hi: float
    k_formed: int
    k_extremum: int
    p_extremum: float
    role: str  # "tleg" | "poi"
    k_first_test: int | None = None
    first_test_session: str | None = None
    tested: bool = False

    @property
    def tradeable(self) -> bool:
        return self.role == "tleg" and not self.tested


@dataclass(frozen=True)
class AcceptanceLegStart:
    origin_session: str
    direction: int
    extremum: TrueExtremum
    p_lo: float
    p_hi: float
    k_leg_start_formed: int
    k_first_test: int | None = None
    first_test_session: str | None = None
    tested: bool = False

    @property
    def tradeable(self) -> bool:
        return not self.tested

    @property
    def k_extremum(self) -> int:
        return self.extremum.k_extremum

    @property
    def p_extremum(self) -> float:
        return self.extremum.p_extremum


@dataclass
class AcceptanceStructureConfig:
    acceptance: AcceptanceConfig | None = None
    peak_tail_contracts: int = PEAK_TAIL_CONTRACTS
    usurp_mid_ticks: float = 2.0

    def __post_init__(self) -> None:
        if self.acceptance is None:
            self.acceptance = AcceptanceConfig()

    @property
    def peak_tail_bars(self) -> int:
        vf = self.acceptance.channel.volume_frame
        return vf.bars_for_contracts(self.peak_tail_contracts)


def _peak_tail_bars(cfg: AcceptanceStructureConfig) -> int:
    return cfg.peak_tail_bars


def _impulse_direction(
    bars: list[VolumeBar],
    i_gain: int,
    i_loss: int | None,
    *,
    p_lo: float,
    p_hi: float,
    p_mid: float,
    tol_frac: float = 0.10,
) -> int:
    """Up impulse (+1) breaks up out of magnets; down impulse (-1) breaks down."""
    if i_loss is None:
        seg = range(i_gain, len(bars))
        up = max(bars[j].high for j in seg) - bars[i_gain].close
        down = bars[i_gain].close - min(bars[j].low for j in seg)
        return +1 if up >= down else -1

    tol = _tol(p_lo, p_hi, tol_frac)
    window = bars[max(i_gain, i_loss - 3) : i_loss + 1]
    seg = bars[i_gain : i_loss + 1]
    avg_close = sum(b.close for b in window) / len(window)
    peak = max(b.high for b in seg)
    trough = min(b.low for b in seg)
    width = max(TICK, p_hi - p_lo)

    if avg_close < p_lo - tol * 0.25:
        if peak >= p_hi - tol or peak >= p_mid + width * 0.12:
            return +1
        return -1
    if avg_close > p_hi + tol * 0.25:
        if trough <= p_mid - width * 0.15:
            return -1
        return +1
    if bars[i_loss].close < p_mid:
        return +1
    return -1


def _extremum_in_window(
    bars: list[VolumeBar],
    direction: int,
    i_gain: int,
    i_end: int,
) -> tuple[int, float]:
    seg = range(i_gain, i_end + 1)
    if direction > 0:
        i_ext = max(seg, key=lambda j: bars[j].high)
        return i_ext, bars[i_ext].high
    i_ext = min(seg, key=lambda j: bars[j].low)
    return i_ext, bars[i_ext].low


def _extremum_k(
    episode: AcceptanceZone,
    bars: list[VolumeBar],
    cfg: AcceptanceStructureConfig,
) -> tuple[int, float]:
    if episode.k_loss is None or episode.i_loss is None:
        return episode.k_gain, bars[episode.i_gain].close
    direction = _impulse_direction(
        bars, episode.i_gain, episode.i_loss,
        p_lo=episode.p_lo, p_hi=episode.p_hi, p_mid=episode.p_mid,
    )
    tail = cfg.peak_tail_bars
    i_end = min(len(bars) - 1, episode.i_loss + tail)
    i_ext, p_ext = _extremum_in_window(bars, direction, episode.i_gain, i_end)
    return bars[i_ext].k, p_ext


def _classify_episodes(
    episodes: list[AcceptanceZone],
    bars: list[VolumeBar],
    cfg: AcceptanceStructureConfig,
) -> dict[int, str]:
    """Episode id → 'tleg' | 'poi' via usurpation and later-extremum demotion only."""
    lost = [e for e in episodes if e.k_loss is not None]
    roles: dict[int, str] = {}
    sep = cfg.usurp_mid_ticks * 0.01
    extrema = {id(e): _extremum_k(e, bars, cfg) for e in lost}

    for ep in lost:
        direction = _impulse_direction(
            bars, ep.i_gain, ep.i_loss,
            p_lo=ep.p_lo, p_hi=ep.p_hi, p_mid=ep.p_mid,
        )
        ep_peak_k, _ = extrema[id(ep)]
        if direction > 0:
            usurped = any(
                other.k_loss is not None
                and other is not ep
                and other.k_gain > ep.k_loss
                and other.k_gain <= ep_peak_k
                and other.p_mid > ep.p_mid + sep
                for other in lost
            )
            roles[id(ep)] = "poi" if usurped else "tleg"
        elif direction < 0:
            ep_trough_k, _ = extrema[id(ep)]
            usurped = any(
                other.k_loss is not None
                and other is not ep
                and other.k_gain > ep.k_loss
                and other.k_gain <= ep_trough_k
                and other.p_mid < ep.p_mid - sep
                for other in lost
            )
            roles[id(ep)] = "poi" if usurped else "tleg"
        else:
            roles[id(ep)] = "tleg"

    for ep in lost:
        if roles.get(id(ep)) != "tleg":
            continue
        direction = _impulse_direction(
            bars, ep.i_gain, ep.i_loss,
            p_lo=ep.p_lo, p_hi=ep.p_hi, p_mid=ep.p_mid,
        )
        _, ep_p = extrema[id(ep)]
        for other in lost:
            if roles.get(id(other)) != "tleg" or other is ep:
                continue
            _, other_p = extrema[id(other)]
            if other.k_loss > ep.k_loss:
                if direction > 0 and other_p > ep_p + sep:
                    roles[id(ep)] = "poi"
                elif direction < 0 and other_p < ep_p - sep:
                    roles[id(ep)] = "poi"

    return roles


def true_extremum_from_episode(
    session: str,
    episode: AcceptanceZone,
    bars: list[VolumeBar],
    cfg: AcceptanceStructureConfig | None = None,
    *,
    role: str = "tleg",
) -> TrueExtremum | None:
    if episode.k_loss is None or episode.i_loss is None:
        return None
    cfg = cfg or AcceptanceStructureConfig()
    direction = _impulse_direction(
        bars, episode.i_gain, episode.i_loss,
        p_lo=episode.p_lo, p_hi=episode.p_hi, p_mid=episode.p_mid,
    )
    tail = _peak_tail_bars(cfg)
    i_end = min(len(bars) - 1, episode.i_loss + tail)
    i_ext, p_ext = _extremum_in_window(bars, direction, episode.i_gain, i_end)
    return TrueExtremum(
        session=session,
        direction=direction,
        episode=episode,
        k_confirm=episode.k_loss,
        i_confirm=episode.i_loss,
        k_extremum=bars[i_ext].k,
        i_extremum=i_ext,
        p_extremum=p_ext,
        is_operative=(role == "tleg"),
    )


def band_from_episode(
    session: str,
    episode: AcceptanceZone,
    bars: list[VolumeBar],
    cfg: AcceptanceStructureConfig,
    role: str,
) -> ZoneBand | None:
    ext = true_extremum_from_episode(session, episode, bars, cfg, role=role)
    if ext is None:
        return None
    return ZoneBand(
        origin_session=session,
        episode=episode,
        direction=ext.direction,
        p_lo=episode.p_accept_lo,
        p_hi=episode.p_accept_hi,
        k_formed=episode.k_loss,
        k_extremum=ext.k_extremum,
        p_extremum=ext.p_extremum,
        role=role,
    )


def leg_start_from_extremum(ext: TrueExtremum) -> AcceptanceLegStart:
    ep = ext.episode
    return AcceptanceLegStart(
        origin_session=ext.session,
        direction=ext.direction,
        extremum=ext,
        p_lo=ep.p_accept_lo,
        p_hi=ep.p_accept_hi,
        k_leg_start_formed=ext.k_confirm,
    )


def detect_structure(
    session: str,
    buckets: list[tuple[int, float]],
    bars: list[VolumeBar],
    cfg: AcceptanceStructureConfig | None = None,
) -> dict:
    cfg = cfg or AcceptanceStructureConfig()
    episodes = detect_acceptance_zones(
        session, buckets, cfg.acceptance, bars=bars,
    )
    roles = _classify_episodes(episodes, bars, cfg)

    extrema: list[TrueExtremum] = []
    bands: list[ZoneBand] = []
    tlegs: list[AcceptanceLegStart] = []

    for ep in episodes:
        if ep.k_loss is None:
            continue
        role = roles.get(id(ep), "tleg")
        ext = true_extremum_from_episode(session, ep, bars, cfg, role=role)
        if ext is None:
            continue
        extrema.append(ext)
        band = band_from_episode(session, ep, bars, cfg, role)
        if band is not None:
            bands.append(band)
        if role == "tleg":
            tlegs.append(leg_start_from_extremum(ext))

    return {
        "episodes": episodes,
        "roles": roles,
        "extrema": extrema,
        "bands": bands,
        "tlegs": tlegs,
    }


def find_first_zone_test(
    buckets: list[tuple[int, float]],
    band: ZoneBand,
    after_k: int = 0,
    *,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
) -> tuple[int, int, float] | None:
    floor_k = max(after_k, band.k_formed)
    mids = [p for _, p in buckets]
    up = highs if highs else mids
    down = lows if lows else mids
    inside = False
    left_outside = False
    for i, (k, m) in enumerate(buckets):
        if k <= floor_k:
            inside = band.p_lo <= m <= band.p_hi
            if band.direction > 0 and m < band.p_lo:
                left_outside = True
            elif band.direction < 0 and m > band.p_hi:
                left_outside = True
            continue

        if band.direction > 0:
            if down[i] < band.p_lo:
                left_outside = True
            touched = up[i] >= band.p_lo and up[i] <= band.p_hi
            now = band.p_lo <= m <= band.p_hi or touched
            if now and not inside and left_outside:
                return i, k, m
        else:
            if up[i] > band.p_hi:
                left_outside = True
            touched = down[i] <= band.p_hi and down[i] >= band.p_lo
            now = band.p_lo <= m <= band.p_hi or touched
            if now and not inside and left_outside:
                return i, k, m
        inside = band.p_lo <= m <= band.p_hi
    return None


def _apply_band_tests(
    session: str,
    buckets: list[tuple[int, float]],
    bands: list[ZoneBand],
    after_k: int,
    bars: list[VolumeBar] | None = None,
) -> tuple[list[ZoneBand], list[tuple[ZoneBand, int, float]]]:
    updated: list[ZoneBand] = []
    hits: list[tuple[ZoneBand, int, float]] = []
    highs = [b.high for b in bars] if bars else None
    lows = [b.low for b in bars] if bars else None
    for band in bands:
        if band.tested:
            updated.append(band)
            continue
        floor = after_k if band.origin_session == session else 0
        hit = find_first_zone_test(buckets, band, floor, highs=highs, lows=lows)
        if hit is None:
            updated.append(band)
            continue
        _, k_test, p_test = hit
        updated.append(
            replace(
                band,
                k_first_test=k_test,
                first_test_session=session,
                tested=True,
            )
        )
        hits.append((band, k_test, p_test))
    return updated, hits


def _tlegs_from_bands(bands: list[ZoneBand]) -> list[AcceptanceLegStart]:
    out: list[AcceptanceLegStart] = []
    for band in bands:
        if band.role != "tleg":
            continue
        ext = TrueExtremum(
            session=band.origin_session,
            direction=band.direction,
            episode=band.episode,
            k_confirm=band.k_formed,
            i_confirm=band.episode.i_loss or band.episode.i_gain,
            k_extremum=band.k_extremum,
            i_extremum=0,
            p_extremum=band.p_extremum,
            is_operative=True,
        )
        out.append(
            AcceptanceLegStart(
                origin_session=band.origin_session,
                direction=band.direction,
                extremum=ext,
                p_lo=band.p_lo,
                p_hi=band.p_hi,
                k_leg_start_formed=band.k_formed,
                k_first_test=band.k_first_test,
                first_test_session=band.first_test_session,
                tested=band.tested,
            )
        )
    return out


def analyze_acceptance_session(
    session: str,
    buckets: list[tuple[int, float]],
    bars: list[VolumeBar],
    cfg: AcceptanceStructureConfig | None = None,
    pending_bands: list[ZoneBand] | None = None,
    after_k: int = 0,
) -> dict:
    cfg = cfg or AcceptanceStructureConfig()
    pending_bands = list(pending_bands or [])
    pending_bands, test_hits = _apply_band_tests(
        session, buckets, pending_bands, after_k, bars,
    )

    built = detect_structure(session, buckets, bars, cfg)
    new_bands = built["bands"]
    known = {(b.origin_session, b.k_formed) for b in pending_bands}
    for band in new_bands:
        key = (band.origin_session, band.k_formed)
        if key not in known:
            pending_bands.append(band)
            known.add(key)

    pending_bands, same_hits = _apply_band_tests(
        session, buckets, pending_bands, after_k=0, bars=bars,
    )
    test_hits.extend(same_hits)

    tlegs = _tlegs_from_bands(pending_bands)
    return {
        "session": session,
        "buckets": buckets,
        "bars": bars,
        "episodes": built["episodes"],
        "roles": built["roles"],
        "extrema": built["extrema"],
        "bands": pending_bands,
        "tlegs": tlegs,
        "setups": tlegs,
        "new_bands": new_bands,
        "test_hits": test_hits,
    }


def analyze_acceptance_arc(
    sessions: list[str],
    load_buckets,
    load_bars,
    cfg: AcceptanceStructureConfig | None = None,
) -> list[dict]:
    cfg = cfg or AcceptanceStructureConfig()
    pending: list[ZoneBand] = []
    out: list[dict] = []
    for session in sessions:
        buckets = load_buckets(session)
        bars = load_bars(session)
        r = analyze_acceptance_session(
            session, buckets, bars, cfg, pending, after_k=0,
        )
        pending = r["bands"]
        out.append(r)
    return out


def summarize_acceptance_structure(
    sessions: list[str],
    load_buckets,
    load_bars,
    cfg: AcceptanceStructureConfig | None = None,
) -> str:
    rows = analyze_acceptance_arc(sessions, load_buckets, load_bars, cfg)
    lines: list[str] = []
    for r in rows:
        session = r["session"]
        lines.append(f"=== {session} ===")
        for ext in r["extrema"]:
            if not ext.is_operative:
                continue
            kind = "HIGH" if ext.direction > 0 else "LOW"
            ep = ext.episode
            lines.append(
                f"  {kind} @{ext.p_extremum:.2f} k={ext.k_extremum:,}  "
                f"lost@{ext.k_confirm:,}  magnets {ep.p_lo:.2f}-{ep.p_hi:.2f}"
            )
        for band in r["new_bands"]:
            state = "untested" if not band.tested else f"tested@{band.k_first_test:,}"
            lines.append(
                f"  {band.role.upper()} {band.p_lo:.2f}-{band.p_hi:.2f}  "
                f"formed@{band.k_formed:,}  {state}"
            )
        for old, k_test, p_test in r["test_hits"]:
            lines.append(
                f"  TEST {old.role} k={k_test:,} mid={p_test:.2f}  "
                f"(formed@{old.k_formed:,})"
            )
        lines.append("")
    return "\n".join(lines)
