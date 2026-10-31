"""Volume-frame chart bars: re-aggregate MO buckets to a chosen lot size."""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class VolumeBar:
    """One candle on a volume-frame chart (x = cumulative session contracts)."""

    k: int
    open: float
    high: float
    low: float
    close: float

    @property
    def mid(self) -> float:
        return self.close


@dataclass(frozen=True)
class VolumeFrame:
    """One bar = this many session contracts (not clock time, not ticks)."""

    lot_size: int = 250
    source_lot_size: int = 250

    def __post_init__(self) -> None:
        if self.lot_size <= 0 or self.source_lot_size <= 0:
            raise ValueError("lot sizes must be positive")
        if self.lot_size % self.source_lot_size != 0:
            raise ValueError(
                f"target lot_size {self.lot_size} must be a multiple of "
                f"source lot_size {self.source_lot_size}"
            )

    @property
    def merge_factor(self) -> int:
        return self.lot_size // self.source_lot_size

    def bars_for_contracts(self, contracts: int) -> int:
        """Convert a contract threshold to whole bars on this frame."""
        return max(1, math.ceil(contracts / self.lot_size))

    def scale_bars(self, bars_at_source: int) -> int:
        """Scale a bar-count rule from source frame to this frame."""
        contracts = bars_at_source * self.source_lot_size
        return self.bars_for_contracts(contracts)


def mids_to_source_bars(rows: list[tuple[int, float]]) -> list[VolumeBar]:
    """Build OHLC from source-lot mids (open = prior close)."""
    if not rows:
        return []
    bars: list[VolumeBar] = []
    prev_close = rows[0][1]
    for k, close in rows:
        o = prev_close
        h = max(o, close)
        l = min(o, close)
        bars.append(VolumeBar(k, o, h, l, close))
        prev_close = close
    return bars


def resample_bars(bars: list[VolumeBar], frame: VolumeFrame) -> list[VolumeBar]:
    """Merge source-lot bars into a coarser volume-frame."""
    if frame.merge_factor == 1:
        return list(bars)

    out: list[VolumeBar] = []
    n = frame.merge_factor
    for i in range(0, len(bars), n):
        chunk = bars[i : i + n]
        if not chunk:
            continue
        o = chunk[0].open
        c = chunk[-1].close
        h = max(b.high for b in chunk)
        l = min(b.low for b in chunk)
        out.append(VolumeBar(chunk[-1].k, o, h, l, c))
    return out


def resample_buckets(
    buckets: list[tuple[int, float]],
    frame: VolumeFrame,
) -> list[tuple[int, float]]:
    """Mid series for structure math (k, close)."""
    bars = resample_bars(mids_to_source_bars(buckets), frame)
    return [(b.k, b.close) for b in bars]
