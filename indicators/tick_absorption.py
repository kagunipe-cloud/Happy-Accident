"""
Event-driven defended-level detection from trades + book updates (no bars).

Replenishment model (support at bid level L):
  1. Hostile market sell fills against resting bids at L → ``filled_at_level``.
  2. Declared bid depth at L drops (trough after fill).
  3. Limit orders reappear at L → ``replenish_after_fill`` (depth restored above trough).

Resistance mirrors on the ask side with hostile lifts and ask replenishment.

Expected trade columns: ``timestamp``, ``price``, ``size``, ``aggressor``
  (``buy`` / ``sell``, or ``B`` / ``S``, or +1 / −1 for buy/sell aggression).

Expected book columns: ``timestamp``, ``price``, ``side`` (``bid`` / ``ask``), ``size``
  (total declared size at that price level after the update).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Literal

import numpy as np
import pandas as pd

from indicators.absorption_hold import LevelSide


class TickEventKind(str, Enum):
    TRADE = "trade"
    BOOK = "book"


@dataclass(frozen=True)
class TickAbsorptionConfig:
    tick_size: float = 0.25
    level_tolerance_ticks: float = 0.5
    max_episode_seconds: float = 300.0
    min_filled_at_level: float = 100.0
    min_replenish_after_fill: float = 50.0
    min_replenish_to_filled_ratio: float = 0.25
    min_lift_volume: float = 0.0
    min_hostile_volume: float = 100.0
    min_fill_events: int = 1
    cooldown_seconds: float = 60.0


@dataclass
class LevelEpisode:
    side: LevelSide
    level: float
    start_time: pd.Timestamp
    last_time: pd.Timestamp
    filled_at_level: float = 0.0
    lift_at_level: float = 0.0
    hostile_at_level: float = 0.0
    replenish_after_fill: float = 0.0
    fill_events: int = 0
    trough_depth: float = field(default=float("inf"))
    last_depth: float = 0.0
    peak_depth: float = 0.0

    @property
    def replenish_ratio(self) -> float:
        if self.filled_at_level <= 0:
            return 0.0
        return self.replenish_after_fill / self.filled_at_level

    @property
    def defense_score(self) -> float:
        return self.lift_at_level + self.replenish_after_fill


@dataclass
class TickAbsorptionAlert:
    trigger_time: pd.Timestamp
    side: LevelSide
    level: float
    filled_at_level: float
    replenish_after_fill: float
    replenish_ratio: float
    lift_at_level: float
    hostile_at_level: float
    defense_score: float
    fill_events: int
    trough_depth: float
    peak_depth_after_fill: float
    episode_start: pd.Timestamp
    message: str = field(default="", compare=False)


def _price_at_level(price: float, level: float, *, tick_size: float, tol_ticks: float) -> bool:
    return abs(price - level) <= tol_ticks * tick_size


def _normalize_aggressor(value: Any) -> Literal["buy", "sell"] | None:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    if isinstance(value, (int, np.integer)):
        return "buy" if int(value) > 0 else "sell"
    if isinstance(value, (float, np.floating)):
        return "buy" if float(value) > 0 else "sell"
    s = str(value).strip().lower()
    if s in {"buy", "b", "bid", "lift", "aggressor_buy"}:
        return "buy"
    if s in {"sell", "s", "ask", "hit", "aggressor_sell"}:
        return "sell"
    return None


def _normalize_book_side(value: Any) -> Literal["bid", "ask"] | None:
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in {"bid", "b", "buy"}:
        return "bid"
    if s in {"ask", "a", "sell", "offer"}:
        return "ask"
    return None


def _prepare_trades(trades: pd.DataFrame) -> pd.DataFrame:
    required = {"timestamp", "price", "size"}
    missing = required - set(trades.columns)
    if missing:
        raise ValueError(f"trades missing columns: {sorted(missing)}")
    if "aggressor" not in trades.columns and "side" in trades.columns:
        trades = trades.rename(columns={"side": "aggressor"})
    if "aggressor" not in trades.columns:
        raise ValueError("trades need 'aggressor' (buy/sell) or 'side'")

    out = trades.copy()
    out["timestamp"] = pd.to_datetime(out["timestamp"])
    out["price"] = pd.to_numeric(out["price"], errors="coerce")
    out["size"] = pd.to_numeric(out["size"], errors="coerce").fillna(0.0).clip(lower=0.0)
    out["aggressor"] = out["aggressor"].map(_normalize_aggressor)
    out = out.dropna(subset=["timestamp", "price", "aggressor"])
    out["kind"] = TickEventKind.TRADE.value
    return out.sort_values("timestamp").reset_index(drop=True)


def _prepare_book(book: pd.DataFrame) -> pd.DataFrame:
    required = {"timestamp", "price", "side", "size"}
    missing = required - set(book.columns)
    if missing:
        raise ValueError(f"book missing columns: {sorted(missing)}")
    out = book.copy()
    out["timestamp"] = pd.to_datetime(out["timestamp"])
    out["price"] = pd.to_numeric(out["price"], errors="coerce")
    out["size"] = pd.to_numeric(out["size"], errors="coerce").fillna(0.0).clip(lower=0.0)
    out["side"] = out["side"].map(_normalize_book_side)
    out = out.dropna(subset=["timestamp", "price", "side"])
    out["kind"] = TickEventKind.BOOK.value
    return out.sort_values("timestamp").reset_index(drop=True)


def merge_event_stream(trades: pd.DataFrame, book: pd.DataFrame) -> pd.DataFrame:
    """Single chronological stream tagged with event kind."""
    t = _prepare_trades(trades)
    b = _prepare_book(book)
    cols = ["timestamp", "kind", "price", "size", "aggressor", "side"]
    t = t.reindex(columns=cols)
    b = b.reindex(columns=cols)
    return pd.concat([t, b], ignore_index=True).sort_values("timestamp").reset_index(drop=True)


@dataclass
class _LevelTracker:
    side: LevelSide
    level: float
    config: TickAbsorptionConfig
    depth: float = 0.0
    episode: LevelEpisode | None = None
    cooldown_until: pd.Timestamp | None = None

    def defending_book_side(self) -> Literal["bid", "ask"]:
        return "bid" if self.side is LevelSide.SUPPORT else "ask"

    def _in_cooldown(self, ts: pd.Timestamp) -> bool:
        return self.cooldown_until is not None and ts <= self.cooldown_until

    def _start_episode(self, ts: pd.Timestamp) -> None:
        self.episode = LevelEpisode(
            side=self.side,
            level=self.level,
            start_time=ts,
            last_time=ts,
            last_depth=self.depth,
            peak_depth=self.depth,
            trough_depth=self.depth if self.depth > 0 else float("inf"),
        )

    def _close_episode(self) -> LevelEpisode | None:
        ep = self.episode
        self.episode = None
        return ep

    def _episode_expired(self, ts: pd.Timestamp) -> bool:
        if self.episode is None:
            return False
        delta = (ts - self.episode.last_time).total_seconds()
        return delta > self.config.max_episode_seconds

    def try_alert(self, ts: pd.Timestamp) -> TickAbsorptionAlert | None:
        if self.episode is None:
            return None
        ep = self.episode
        cfg = self.config
        ratio_ok = ep.replenish_ratio >= cfg.min_replenish_to_filled_ratio
        if (
            ep.filled_at_level >= cfg.min_filled_at_level
            and ep.replenish_after_fill >= cfg.min_replenish_after_fill
            and ratio_ok
            and ep.hostile_at_level >= cfg.min_hostile_volume
            and ep.lift_at_level >= cfg.min_lift_volume
            and ep.fill_events >= cfg.min_fill_events
        ):
            alert = TickAbsorptionAlert(
                trigger_time=ts,
                side=self.side,
                level=self.level,
                filled_at_level=ep.filled_at_level,
                replenish_after_fill=ep.replenish_after_fill,
                replenish_ratio=ep.replenish_ratio,
                lift_at_level=ep.lift_at_level,
                hostile_at_level=ep.hostile_at_level,
                defense_score=ep.defense_score,
                fill_events=ep.fill_events,
                trough_depth=ep.trough_depth if ep.trough_depth != float("inf") else 0.0,
                peak_depth_after_fill=ep.peak_depth,
                episode_start=ep.start_time,
                message=(
                    f"{self.side.value} @ {self.level:.2f}: "
                    f"filled={ep.filled_at_level:.0f}, "
                    f"replenish={ep.replenish_after_fill:.0f} "
                    f"({ep.replenish_ratio:.0%} of filled), "
                    f"lift={ep.lift_at_level:.0f}"
                ),
            )
            self.cooldown_until = ts + pd.Timedelta(seconds=cfg.cooldown_seconds)
            self._close_episode()
            return alert
        return None

    def on_book(self, ts: pd.Timestamp, price: float, book_side: str, size: float) -> TickAbsorptionAlert | None:
        if not _price_at_level(
            price, self.level, tick_size=self.config.tick_size, tol_ticks=self.config.level_tolerance_ticks
        ):
            return None
        if book_side != self.defending_book_side():
            return None

        self.depth = size
        if self.episode is None:
            return None

        self.episode.last_time = ts
        self.episode.last_depth = size

        if self.episode.fill_events == 0:
            self.episode.trough_depth = size
            self.episode.peak_depth = size
            return None

        if size < self.episode.trough_depth:
            self.episode.trough_depth = size
        elif size > self.episode.trough_depth:
            self.episode.replenish_after_fill += size - self.episode.trough_depth
            self.episode.trough_depth = size
        if size > self.episode.peak_depth:
            self.episode.peak_depth = size
        return self.try_alert(ts)

    def on_trade(self, ts: pd.Timestamp, price: float, size: float, aggressor: str) -> TickAbsorptionAlert | None:
        if self._in_cooldown(ts):
            return None
        if not _price_at_level(
            price, self.level, tick_size=self.config.tick_size, tol_ticks=self.config.level_tolerance_ticks
        ):
            if self.episode is not None and self._episode_expired(ts):
                self._close_episode()
            return None

        if self.side is LevelSide.SUPPORT:
            hostile = aggressor == "sell"
            lift = aggressor == "buy"
        else:
            hostile = aggressor == "buy"
            lift = aggressor == "sell"

        if hostile and self.episode is None:
            self._start_episode(ts)
        if self.episode is None:
            return None

        if self._episode_expired(ts):
            self._close_episode()
            if hostile:
                self._start_episode(ts)
            else:
                return None

        self.episode.last_time = ts

        if hostile:
            self.episode.hostile_at_level += size
            self.episode.filled_at_level += size
            self.episode.fill_events += 1
            if self.depth > 0:
                self.episode.trough_depth = min(
                    self.episode.trough_depth,
                    max(0.0, self.depth - size),
                )
            else:
                self.episode.trough_depth = min(self.episode.trough_depth, 0.0)
        elif lift:
            self.episode.lift_at_level += size
        return self.try_alert(ts)


def detect_tick_absorption(
    trades: pd.DataFrame,
    book: pd.DataFrame,
    levels: Iterable[float],
    *,
    sides: frozenset[LevelSide] | set[LevelSide] | None = None,
    config: TickAbsorptionConfig | None = None,
) -> list[TickAbsorptionAlert]:
    """
    Process merged trade + book events and emit alerts when fills at a level are
    followed by meaningful limit replenishment (orders reappear after being hit).
    """
    cfg = config or TickAbsorptionConfig()
    scan_sides = frozenset(sides or {LevelSide.SUPPORT, LevelSide.RESISTANCE})
    stream = merge_event_stream(trades, book)

    trackers: list[_LevelTracker] = []
    for level in sorted({float(x) for x in levels}):
        if LevelSide.SUPPORT in scan_sides:
            trackers.append(_LevelTracker(side=LevelSide.SUPPORT, level=level, config=cfg))
        if LevelSide.RESISTANCE in scan_sides:
            trackers.append(_LevelTracker(side=LevelSide.RESISTANCE, level=level, config=cfg))

    alerts: list[TickAbsorptionAlert] = []

    for row in stream.itertuples(index=False):
        ts = row.timestamp
        if row.kind == TickEventKind.BOOK.value:
            for tr in trackers:
                hit = tr.on_book(ts, float(row.price), str(row.side), float(row.size))
                if hit is not None:
                    alerts.append(hit)
        else:
            agg = str(row.aggressor)
            for tr in trackers:
                hit = tr.on_trade(ts, float(row.price), float(row.size), agg)
                if hit is not None:
                    alerts.append(hit)

    return alerts


def alerts_to_frame(alerts: list[TickAbsorptionAlert]) -> pd.DataFrame:
    cols = [
        "trigger_time",
        "side",
        "level",
        "filled_at_level",
        "replenish_after_fill",
        "replenish_ratio",
        "lift_at_level",
        "hostile_at_level",
        "defense_score",
        "fill_events",
        "trough_depth",
        "peak_depth_after_fill",
        "episode_start",
        "message",
    ]
    if not alerts:
        return pd.DataFrame(columns=cols)
    rows = []
    for a in alerts:
        row = {k: getattr(a, k) for k in cols}
        row["side"] = a.side.value
        rows.append(row)
    return pd.DataFrame(rows)
