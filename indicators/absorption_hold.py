"""
Detect defended key-level holds under hostile tape (support and resistance).

Economics (encoded in metrics, not as trading rules):
  - Ambient flow is one-sided through the hold window (sells at support, buys at resistance).
  - Without absorption, price walks through the level.
  - Holding requires opposite-side market volume (lifts at support, hits at resistance)
    and/or declared depth being re-established on the defending side (limit replenishment).
  - Heat = adverse-weighted opposite-side market volume — mechanical cost, not a declared toll.
  - Replenishment = net limit size restacked on the defending side while hostile flow hits.

Input bars: OHLCV plus optional ``delta`` (buy − sell) or ``buy_volume`` / ``sell_volume``.
Optional depth columns (any one style):
  - ``bid_replenish`` / ``ask_replenish`` — net contracts restacked per bar (DOM stack/pull)
  - ``bid_depth`` / ``ask_depth`` — declared depth near level; positive bar deltas count as replenish
  - ``bid_depth_add`` / ``ask_depth_add`` — explicit add size per bar
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Literal

import numpy as np
import pandas as pd


class HoldKind(str, Enum):
    RECLAIM = "reclaim"
    CASCADE = "cascade"


class LevelSide(str, Enum):
    SUPPORT = "support"
    RESISTANCE = "resistance"


@dataclass(frozen=True)
class AbsorptionHoldConfig:
    tick_size: float = 0.25
    hold_band_ticks: int = 4
    breach_confirm_ticks: int = 1
    min_hold_volume: float = 2_000.0
    min_hostile_market_vol: float = 500.0
    min_absorption_market_vol: float = 250.0
    min_replenish_depth: float = 0.0
    replenish_weight: float = 1.0
    min_defense_score: float = 250.0
    min_heat: float = 250.0
    min_absorption_ratio: float = 0.0
    min_defense_slack_ticks: float = 2.0
    counterfactual_ticks_per_1k_hostile: float = 1.0
    max_hold_bars: int = 120
    cooldown_bars: int = 30

    @property
    def counterfactual_ticks_per_1k_sell(self) -> float:
        """Backward-compatible alias."""
        return self.counterfactual_ticks_per_1k_hostile


@dataclass
class AbsorptionHoldEvent:
    trigger_time: pd.Timestamp
    side: LevelSide
    defended_level: float
    breached_level: float
    hold_kind: HoldKind
    hold_volume: float
    hostile_market_vol: float
    absorption_market_vol: float
    replenish_depth: float
    defense_score: float
    net_hostile: float
    heat: float
    defense_slack_ticks: float
    counterfactual_extreme: float
    actual_extreme: float
    breach_time: pd.Timestamp
    message: str = field(default="", compare=False)

    @property
    def net_sell(self) -> float:
        """Support-only alias: positive when sell-side dominated."""
        return self.net_hostile if self.side is LevelSide.SUPPORT else -self.net_hostile

    @property
    def counterfactual_low(self) -> float:
        return self.counterfactual_extreme if self.side is LevelSide.SUPPORT else float("nan")

    @property
    def actual_low(self) -> float:
        return self.actual_extreme if self.side is LevelSide.SUPPORT else float("nan")


def bar_delta_proxy(df: pd.DataFrame) -> pd.Series:
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    vol = df["volume"].astype(float)
    span = (high - low).replace(0, np.nan)
    clv = (2.0 * (close - low) / span - 1.0).fillna(0.0).clip(-1.0, 1.0)
    return clv * vol


def _resolve_delta(df: pd.DataFrame) -> pd.Series:
    if "delta" in df.columns:
        return pd.to_numeric(df["delta"], errors="coerce").fillna(0.0)
    return bar_delta_proxy(df)


def split_market_volume(volume: float, delta: float) -> tuple[float, float]:
    v = max(0.0, float(volume))
    d = float(np.clip(float(delta), -v, v))
    return (v + d) / 2.0, (v - d) / 2.0


def _resolve_side_volumes(frame: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    if {"buy_volume", "sell_volume"}.issubset(frame.columns):
        buy = pd.to_numeric(frame["buy_volume"], errors="coerce").fillna(0.0).clip(lower=0.0)
        sell = pd.to_numeric(frame["sell_volume"], errors="coerce").fillna(0.0).clip(lower=0.0)
        return buy, sell
    delta = _resolve_delta(frame)
    vol = pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0).clip(lower=0.0)
    d = delta.clip(lower=-vol, upper=vol)
    return (vol + d) / 2.0, (vol - d) / 2.0


def _resolve_replenishment(frame: pd.DataFrame) -> tuple[pd.Series, pd.Series, bool]:
    """
    Per-bar restack size on bid and ask (declared depth replenishment).

    Prefer explicit ``*_replenish`` or ``*_depth_add`` columns; otherwise positive
    changes in ``*_depth`` levels.
    """
    n = len(frame)
    zero = pd.Series(0.0, index=frame.index)

    if "bid_replenish" in frame.columns or "ask_replenish" in frame.columns:
        bid = (
            pd.to_numeric(frame["bid_replenish"], errors="coerce").fillna(0.0).clip(lower=0.0)
            if "bid_replenish" in frame.columns
            else zero
        )
        ask = (
            pd.to_numeric(frame["ask_replenish"], errors="coerce").fillna(0.0).clip(lower=0.0)
            if "ask_replenish" in frame.columns
            else zero
        )
        return bid, ask, True

    if {"bid_depth_add", "ask_depth_add"}.issubset(frame.columns):
        bid = pd.to_numeric(frame["bid_depth_add"], errors="coerce").fillna(0.0).clip(lower=0.0)
        ask = pd.to_numeric(frame["ask_depth_add"], errors="coerce").fillna(0.0).clip(lower=0.0)
        return bid, ask, True

    has_depth = "bid_depth" in frame.columns or "ask_depth" in frame.columns
    if not has_depth:
        return zero, zero, False

    bid = zero.copy()
    ask = zero.copy()
    if "bid_depth" in frame.columns:
        levels = pd.to_numeric(frame["bid_depth"], errors="coerce").ffill().fillna(0.0)
        bid = levels.diff().clip(lower=0.0).fillna(0.0)
    if "ask_depth" in frame.columns:
        levels = pd.to_numeric(frame["ask_depth"], errors="coerce").ffill().fillna(0.0)
        ask = levels.diff().clip(lower=0.0).fillna(0.0)
    return bid, ask, True


def _hostile_bar(side: LevelSide, mkt_buy: float, mkt_sell: float) -> bool:
    if side is LevelSide.SUPPORT:
        return mkt_sell > mkt_buy
    return mkt_buy > mkt_sell


def _accumulate_replenishment(
    *,
    side: LevelSide,
    bid_replenish: float,
    ask_replenish: float,
    hostile_bar: bool,
    replenish_depth: float,
) -> float:
    if not hostile_bar:
        return replenish_depth
    add = bid_replenish if side is LevelSide.SUPPORT else ask_replenish
    return replenish_depth + max(0.0, add)


def _defense_score(absorption_vol: float, replenish_depth: float, *, weight: float) -> float:
    return absorption_vol + replenish_depth * weight


def _defense_ok(
    *,
    absorption_vol: float,
    replenish_depth: float,
    has_depth: bool,
    config: AbsorptionHoldConfig,
) -> bool:
    min_absorption = config.min_absorption_market_vol or config.min_heat
    score = _defense_score(absorption_vol, replenish_depth, weight=config.replenish_weight)
    lifts_ok = absorption_vol >= min_absorption
    score_ok = score >= config.min_defense_score
    if not has_depth or config.min_replenish_depth <= 0:
        return lifts_ok and score_ok
    replenish_ok = replenish_depth >= config.min_replenish_depth
    return lifts_ok and replenish_ok and score_ok


def _hold_band(config: AbsorptionHoldConfig) -> float:
    return config.hold_band_ticks * config.tick_size


def _implied_move_ticks(net_hostile: float, *, config: AbsorptionHoldConfig) -> float:
    if net_hostile <= 0:
        return 0.0
    return (net_hostile / 1000.0) * config.counterfactual_ticks_per_1k_hostile


def _accumulate_hostile_absorption(
    *,
    side: LevelSide,
    mkt_buy: float,
    mkt_sell: float,
    close: float,
    defended: float,
    tick_size: float,
    hostile_vol: float,
    absorption_vol: float,
    net_hostile: float,
    heat: float,
) -> tuple[float, float, float, float]:
    if side is LevelSide.SUPPORT:
        if mkt_sell <= mkt_buy:
            return hostile_vol, absorption_vol, net_hostile, heat
        hostile_vol += mkt_sell
        absorption_vol += mkt_buy
        net_hostile += mkt_sell - mkt_buy
        adverse = max(0.0, (close - defended) / tick_size)
        heat += mkt_buy * (1.0 + adverse)
        return hostile_vol, absorption_vol, net_hostile, heat

    if mkt_buy <= mkt_sell:
        return hostile_vol, absorption_vol, net_hostile, heat
    hostile_vol += mkt_buy
    absorption_vol += mkt_sell
    net_hostile += mkt_buy - mkt_sell
    adverse = max(0.0, (defended - close) / tick_size)
    heat += mkt_sell * (1.0 + adverse)
    return hostile_vol, absorption_vol, net_hostile, heat


def _defense_slack_ticks(
    *,
    side: LevelSide,
    hold_start: float,
    window_extreme: float,
    net_hostile: float,
    config: AbsorptionHoldConfig,
) -> float:
    implied = _implied_move_ticks(net_hostile, config=config) * config.tick_size
    if side is LevelSide.SUPPORT:
        actual = max(0.0, hold_start - window_extreme)
        return (implied - actual) / config.tick_size
    actual = max(0.0, window_extreme - hold_start)
    return (implied - actual) / config.tick_size


def _counterfactual_extreme(
    *,
    side: LevelSide,
    hold_start: float,
    net_hostile: float,
    config: AbsorptionHoldConfig,
) -> float:
    implied = _implied_move_ticks(net_hostile, config=config) * config.tick_size
    if side is LevelSide.SUPPORT:
        return hold_start - implied
    return hold_start + implied


def _scan_level(
    frame: pd.DataFrame,
    buy_vol: pd.Series,
    sell_vol: pd.Series,
    bid_replenish: pd.Series,
    ask_replenish: pd.Series,
    has_depth: bool,
    *,
    level: float,
    adjacent_level: float | None,
    side: LevelSide,
    config: AbsorptionHoldConfig,
    cooldown_key: tuple[LevelSide, float],
    cooldown_until: dict[tuple[LevelSide, float], int],
) -> list[AbsorptionHoldEvent]:
    cfg = config
    band = _hold_band(cfg)
    breach_margin = cfg.breach_confirm_ticks * cfg.tick_size
    events: list[AbsorptionHoldEvent] = []

    state: Literal["idle", "breached", "holding"] = "idle"
    breach_time: pd.Timestamp | None = None
    hold_kind = HoldKind.RECLAIM
    defended = level
    hold_vol = 0.0
    hostile_vol = 0.0
    absorption_vol = 0.0
    replenish_depth = 0.0
    net_hostile = 0.0
    heat = 0.0
    hold_bars = 0
    window_extreme = np.inf if side is LevelSide.SUPPORT else -np.inf
    hold_start = level

    for i, (ts, row) in enumerate(frame.iterrows()):
        if i <= cooldown_until.get(cooldown_key, -1):
            state = "idle"
            continue

        low = float(row["low"])
        high = float(row["high"])
        close = float(row["close"])
        vol = float(row["volume"])
        mkt_buy = float(buy_vol.iloc[i])
        mkt_sell = float(sell_vol.iloc[i])
        bid_rep = float(bid_replenish.iloc[i])
        ask_rep = float(ask_replenish.iloc[i])
        hostile_bar = _hostile_bar(side, mkt_buy, mkt_sell)

        if state == "idle":
            breached = (
                low < level - breach_margin
                if side is LevelSide.SUPPORT
                else high > level + breach_margin
            )
            if breached:
                state = "breached"
                breach_time = ts
                hold_kind = HoldKind.RECLAIM
                defended = level
                hold_vol = hostile_vol = absorption_vol = replenish_depth = net_hostile = heat = 0.0
                hold_bars = 0
                window_extreme = low if side is LevelSide.SUPPORT else high
                hold_start = level
            continue

        if state == "breached":
            if side is LevelSide.SUPPORT:
                cascaded = (
                    adjacent_level is not None
                    and low < adjacent_level - breach_margin
                    and close < level - band
                )
                if cascaded:
                    hold_kind = HoldKind.CASCADE
                    defended = adjacent_level
                    hold_start = close
                    window_extreme = min(window_extreme, low)
                else:
                    hold_start = close
            else:
                cascaded = (
                    adjacent_level is not None
                    and high > adjacent_level + breach_margin
                    and close > level + band
                )
                if cascaded:
                    hold_kind = HoldKind.CASCADE
                    defended = adjacent_level
                    hold_start = close
                    window_extreme = max(window_extreme, high)
                else:
                    hold_start = close
            state = "holding"

        if state != "holding" or breach_time is None:
            continue

        hold_bars += 1
        if side is LevelSide.SUPPORT:
            window_extreme = min(window_extreme, low)
        else:
            window_extreme = max(window_extreme, high)

        floor = defended - band
        ceiling = defended + band
        if side is LevelSide.SUPPORT:
            in_zone = low >= floor - cfg.tick_size and close <= ceiling + band
        else:
            in_zone = high <= ceiling + cfg.tick_size and close >= floor - band

        if not in_zone or hold_bars > cfg.max_hold_bars:
            state = "idle"
            continue

        hold_vol += vol
        hostile_vol, absorption_vol, net_hostile, heat = _accumulate_hostile_absorption(
            side=side,
            mkt_buy=mkt_buy,
            mkt_sell=mkt_sell,
            close=close,
            defended=defended,
            tick_size=cfg.tick_size,
            hostile_vol=hostile_vol,
            absorption_vol=absorption_vol,
            net_hostile=net_hostile,
            heat=heat,
        )
        replenish_depth = _accumulate_replenishment(
            side=side,
            bid_replenish=bid_rep,
            ask_replenish=ask_rep,
            hostile_bar=hostile_bar,
            replenish_depth=replenish_depth,
        )
        defense_score = _defense_score(
            absorption_vol, replenish_depth, weight=cfg.replenish_weight
        )

        cf = _counterfactual_extreme(
            side=side, hold_start=hold_start, net_hostile=net_hostile, config=cfg
        )
        slack = _defense_slack_ticks(
            side=side,
            hold_start=hold_start,
            window_extreme=window_extreme,
            net_hostile=net_hostile,
            config=cfg,
        )

        ratio_ok = (
            cfg.min_absorption_ratio <= 0
            or hostile_vol <= 0
            or (absorption_vol / hostile_vol) >= cfg.min_absorption_ratio
        )
        defense_ok = _defense_ok(
            absorption_vol=absorption_vol,
            replenish_depth=replenish_depth,
            has_depth=has_depth,
            config=cfg,
        )
        if (
            hostile_vol >= cfg.min_hostile_market_vol
            and defense_ok
            and hold_vol >= cfg.min_hold_volume
            and heat >= cfg.min_heat
            and ratio_ok
            and slack >= cfg.min_defense_slack_ticks
        ):
            events.append(
                AbsorptionHoldEvent(
                    trigger_time=ts,
                    side=side,
                    defended_level=defended,
                    breached_level=level,
                    hold_kind=hold_kind,
                    hold_volume=hold_vol,
                    hostile_market_vol=hostile_vol,
                    absorption_market_vol=absorption_vol,
                    replenish_depth=replenish_depth,
                    defense_score=defense_score,
                    net_hostile=net_hostile,
                    heat=heat,
                    defense_slack_ticks=slack,
                    counterfactual_extreme=cf,
                    actual_extreme=window_extreme,
                    breach_time=breach_time,
                    message=(
                        f"{side.value} {hold_kind.value} at {defended:.2f} "
                        f"after breach of {level:.2f}: vol={hold_vol:.0f}, "
                        f"hostile={hostile_vol:.0f}, lift={absorption_vol:.0f}, "
                        f"replenish={replenish_depth:.0f}, score={defense_score:.0f}, "
                        f"heat={heat:.1f}, slack={slack:.1f}t"
                    ),
                )
            )
            cooldown_until[cooldown_key] = i + cfg.cooldown_bars
            state = "idle"

    return events


def detect_absorption_holds(
    bars: pd.DataFrame,
    levels: list[float] | pd.Series,
    *,
    config: AbsorptionHoldConfig | None = None,
    sides: frozenset[LevelSide] | set[LevelSide] | None = None,
) -> list[AbsorptionHoldEvent]:
    """
    Scan for defended holds after key-level breaches.

    ``levels`` sorted high → low. Support scans breach below; resistance scans breach above.
    Adjacent cascade level is the next lower (support) or next higher (resistance) entry.
    """
    cfg = config or AbsorptionHoldConfig()
    scan_sides = frozenset(sides or {LevelSide.SUPPORT, LevelSide.RESISTANCE})
    if bars.empty:
        return []

    required = {"open", "high", "low", "close", "volume"}
    missing = required - set(bars.columns)
    if missing:
        raise ValueError(f"bars missing columns: {sorted(missing)}")

    frame = bars.sort_index()
    buy_vol, sell_vol = _resolve_side_volumes(frame)
    bid_replenish, ask_replenish, has_depth = _resolve_replenishment(frame)
    level_list = sorted({float(x) for x in levels}, reverse=True)
    if not level_list:
        return []

    cooldown_until: dict[tuple[LevelSide, float], int] = {}
    events: list[AbsorptionHoldEvent] = []

    for idx, level in enumerate(level_list):
        lower = level_list[idx + 1] if idx + 1 < len(level_list) else None
        higher = level_list[idx - 1] if idx > 0 else None

        if LevelSide.SUPPORT in scan_sides:
            events.extend(
                _scan_level(
                    frame,
                    buy_vol,
                    sell_vol,
                    bid_replenish,
                    ask_replenish,
                    has_depth,
                    level=level,
                    adjacent_level=lower,
                    side=LevelSide.SUPPORT,
                    config=cfg,
                    cooldown_key=(LevelSide.SUPPORT, level),
                    cooldown_until=cooldown_until,
                )
            )
        if LevelSide.RESISTANCE in scan_sides:
            events.extend(
                _scan_level(
                    frame,
                    buy_vol,
                    sell_vol,
                    bid_replenish,
                    ask_replenish,
                    has_depth,
                    level=level,
                    adjacent_level=higher,
                    side=LevelSide.RESISTANCE,
                    config=cfg,
                    cooldown_key=(LevelSide.RESISTANCE, level),
                    cooldown_until=cooldown_until,
                )
            )

    events.sort(key=lambda e: e.trigger_time)
    return events


def events_to_frame(events: list[AbsorptionHoldEvent]) -> pd.DataFrame:
    cols = [
        "trigger_time",
        "side",
        "defended_level",
        "breached_level",
        "hold_kind",
        "hold_volume",
        "hostile_market_vol",
        "absorption_market_vol",
        "replenish_depth",
        "defense_score",
        "net_hostile",
        "heat",
        "defense_slack_ticks",
        "counterfactual_extreme",
        "actual_extreme",
        "breach_time",
        "message",
    ]
    if not events:
        return pd.DataFrame(columns=cols)
    rows = []
    for e in events:
        row = {k: getattr(e, k) for k in cols}
        row["side"] = e.side.value
        row["hold_kind"] = e.hold_kind.value
        rows.append(row)
    return pd.DataFrame(rows)
