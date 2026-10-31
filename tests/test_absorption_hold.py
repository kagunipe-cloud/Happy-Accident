"""Tests for defended hold under net-selling tape."""

from __future__ import annotations

import pandas as pd

from indicators.absorption_hold import AbsorptionHoldConfig, HoldKind, LevelSide, detect_absorption_holds


def _bars(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return df.set_index("timestamp")


def test_reclaim_hold_triggers_under_net_selling():
    level = 100.0
    bars = _bars(
        [
            {"timestamp": "2026-01-02 09:30:00", "open": 100.5, "high": 100.75, "low": 100.25, "close": 100.5, "volume": 500, "delta": -50},
            {"timestamp": "2026-01-02 09:31:00", "open": 100.5, "high": 100.5, "low": 99.5, "close": 99.75, "volume": 800, "delta": -400},
            {"timestamp": "2026-01-02 09:32:00", "open": 99.75, "high": 100.1, "low": 99.8, "close": 100.0, "volume": 900, "delta": -600},
            {"timestamp": "2026-01-02 09:33:00", "open": 100.0, "high": 100.2, "low": 99.9, "close": 100.05, "volume": 850, "delta": -550},
            {"timestamp": "2026-01-02 09:34:00", "open": 100.05, "high": 100.15, "low": 99.95, "close": 100.0, "volume": 900, "delta": -500},
        ]
    )
    cfg = AbsorptionHoldConfig(
        tick_size=0.25,
        hold_band_ticks=4,
        breach_confirm_ticks=1,
        min_hold_volume=2_000,
        min_hostile_market_vol=500,
        min_absorption_market_vol=0,
        min_defense_score=0,
        min_heat=0,
        min_defense_slack_ticks=1,
        counterfactual_ticks_per_1k_hostile=2.0,
    )
    events = detect_absorption_holds(bars, [level], config=cfg, sides={LevelSide.SUPPORT})
    assert len(events) == 1
    ev = events[0]
    assert ev.hold_kind is HoldKind.RECLAIM
    assert ev.side is LevelSide.SUPPORT
    assert ev.defended_level == level
    assert ev.hostile_market_vol >= cfg.min_hostile_market_vol
    assert ev.absorption_market_vol > 0
    assert ev.hold_volume >= cfg.min_hold_volume


def test_cascade_hold_at_next_level():
    upper = 100.0
    lower = 99.0
    bars = _bars(
        [
            {"timestamp": "2026-01-02 10:00:00", "open": 100.2, "high": 100.3, "low": 100.0, "close": 100.1, "volume": 400, "delta": -100},
            {"timestamp": "2026-01-02 10:01:00", "open": 100.1, "high": 100.1, "low": 99.4, "close": 99.5, "volume": 1200, "delta": -800},
            {"timestamp": "2026-01-02 10:02:00", "open": 99.5, "high": 99.6, "low": 98.7, "close": 98.9, "volume": 1500, "delta": -900},
            {"timestamp": "2026-01-02 10:03:00", "open": 98.9, "high": 99.2, "low": 98.85, "close": 99.05, "volume": 1100, "delta": -700},
            {"timestamp": "2026-01-02 10:04:00", "open": 99.05, "high": 99.15, "low": 98.95, "close": 99.0, "volume": 1200, "delta": -650},
        ]
    )
    cfg = AbsorptionHoldConfig(
        min_hold_volume=2_000,
        min_hostile_market_vol=500,
        min_absorption_market_vol=0,
        min_defense_score=0,
        min_heat=0,
        min_defense_slack_ticks=1,
        counterfactual_ticks_per_1k_hostile=2.0,
    )
    events = detect_absorption_holds(bars, [upper, lower], config=cfg, sides={LevelSide.SUPPORT})
    cascade = [e for e in events if e.hold_kind is HoldKind.CASCADE and e.breached_level == upper]
    assert len(cascade) == 1
    assert cascade[0].defended_level == lower


def test_no_trigger_when_level_fails():
    level = 100.0
    bars = _bars(
        [
            {"timestamp": "2026-01-02 11:00:00", "open": 100.2, "high": 100.3, "low": 100.0, "close": 100.1, "volume": 500, "delta": -100},
            {"timestamp": "2026-01-02 11:01:00", "open": 100.0, "high": 100.0, "low": 99.0, "close": 99.1, "volume": 2000, "delta": -1500},
            {"timestamp": "2026-01-02 11:02:00", "open": 99.0, "high": 99.1, "low": 98.0, "close": 98.2, "volume": 2500, "delta": -2000},
        ]
    )
    cfg = AbsorptionHoldConfig(min_hold_volume=500, min_hostile_market_vol=200, min_defense_score=0, min_heat=0, min_defense_slack_ticks=5)
    events = detect_absorption_holds(bars, [level], config=cfg, sides={LevelSide.SUPPORT})
    assert events == []


def test_resistance_reclaim_under_net_buying():
    level = 100.0
    bars = _bars(
        [
            {"timestamp": "2026-01-02 13:00:00", "open": 99.5, "high": 99.75, "low": 99.25, "close": 99.5, "volume": 500, "delta": 50},
            {"timestamp": "2026-01-02 13:01:00", "open": 99.5, "high": 100.5, "low": 99.5, "close": 100.25, "volume": 800, "delta": 400},
            {"timestamp": "2026-01-02 13:02:00", "open": 100.25, "high": 100.2, "low": 99.8, "close": 100.0, "volume": 900, "delta": 600},
            {"timestamp": "2026-01-02 13:03:00", "open": 100.0, "high": 100.1, "low": 99.9, "close": 99.95, "volume": 850, "delta": 550},
            {"timestamp": "2026-01-02 13:04:00", "open": 99.95, "high": 100.05, "low": 99.85, "close": 100.0, "volume": 900, "delta": 500},
        ]
    )
    cfg = AbsorptionHoldConfig(
        min_hold_volume=2_000,
        min_hostile_market_vol=500,
        min_absorption_market_vol=0,
        min_defense_score=0,
        min_heat=0,
        min_defense_slack_ticks=1,
        counterfactual_ticks_per_1k_hostile=2.0,
    )
    events = detect_absorption_holds(bars, [level], config=cfg, sides={LevelSide.RESISTANCE})
    assert len(events) == 1
    ev = events[0]
    assert ev.side is LevelSide.RESISTANCE
    assert ev.hold_kind is HoldKind.RECLAIM
    assert ev.hostile_market_vol >= cfg.min_hostile_market_vol
    assert ev.absorption_market_vol > 0


def test_resistance_cascade_at_next_higher_level():
    lower = 100.0
    upper = 101.0
    bars = _bars(
        [
            {"timestamp": "2026-01-02 14:00:00", "open": 99.8, "high": 100.0, "low": 99.7, "close": 99.9, "volume": 400, "delta": 100},
            {"timestamp": "2026-01-02 14:01:00", "open": 99.9, "high": 100.6, "low": 99.9, "close": 100.5, "volume": 1200, "delta": 800},
            {"timestamp": "2026-01-02 14:02:00", "open": 100.5, "high": 101.4, "low": 100.5, "close": 101.1, "volume": 1500, "delta": 900},
            {"timestamp": "2026-01-02 14:03:00", "open": 101.1, "high": 101.15, "low": 100.85, "close": 100.95, "volume": 1100, "delta": 700},
            {"timestamp": "2026-01-02 14:04:00", "open": 100.95, "high": 101.05, "low": 100.85, "close": 101.0, "volume": 1200, "delta": 650},
        ]
    )
    cfg = AbsorptionHoldConfig(
        min_hold_volume=2_000,
        min_hostile_market_vol=500,
        min_absorption_market_vol=0,
        min_defense_score=0,
        min_heat=0,
        min_defense_slack_ticks=1,
        counterfactual_ticks_per_1k_hostile=2.0,
    )
    events = detect_absorption_holds(
        bars, [upper, lower], config=cfg, sides={LevelSide.RESISTANCE}
    )
    cascade = [
        e
        for e in events
        if e.hold_kind is HoldKind.CASCADE
        and e.breached_level == lower
        and e.side is LevelSide.RESISTANCE
    ]
    assert len(cascade) == 1
    assert cascade[0].defended_level == upper


def test_no_trigger_without_opposite_side_absorption():
    level = 100.0
    bars = _bars(
        [
            {"timestamp": "2026-01-02 12:00:00", "open": 100.2, "high": 100.3, "low": 100.0, "close": 100.1, "volume": 500, "delta": -100},
            {"timestamp": "2026-01-02 12:01:00", "open": 100.0, "high": 100.0, "low": 99.5, "close": 99.6, "volume": 800, "delta": -800},
            {"timestamp": "2026-01-02 12:02:00", "open": 99.6, "high": 99.7, "low": 99.4, "close": 99.45, "volume": 900, "delta": -900},
            {"timestamp": "2026-01-02 12:03:00", "open": 99.45, "high": 99.5, "low": 99.35, "close": 99.4, "volume": 900, "delta": -900},
        ]
    )
    cfg = AbsorptionHoldConfig(
        min_hold_volume=2_000,
        min_hostile_market_vol=500,
        min_absorption_market_vol=50,
        min_defense_score=0,
        min_heat=0,
        min_defense_slack_ticks=0,
    )
    events = detect_absorption_holds(bars, [level], config=cfg, sides={LevelSide.SUPPORT})
    assert events == []


def test_replenish_depth_improves_defense_score():
    level = 100.0
    bars = _bars(
        [
            {"timestamp": "2026-01-02 15:00:00", "open": 100.5, "high": 100.5, "low": 99.5, "close": 99.75, "volume": 800, "delta": -400, "bid_replenish": 0},
            {"timestamp": "2026-01-02 15:01:00", "open": 99.75, "high": 100.1, "low": 99.8, "close": 100.0, "volume": 900, "delta": -600, "bid_replenish": 400},
            {"timestamp": "2026-01-02 15:02:00", "open": 100.0, "high": 100.2, "low": 99.9, "close": 100.05, "volume": 850, "delta": -550, "bid_replenish": 350},
            {"timestamp": "2026-01-02 15:03:00", "open": 100.05, "high": 100.15, "low": 99.95, "close": 100.0, "volume": 900, "delta": -500, "bid_replenish": 300},
        ]
    )
    cfg = AbsorptionHoldConfig(
        min_hold_volume=2_000,
        min_hostile_market_vol=500,
        min_absorption_market_vol=100,
        min_replenish_depth=500,
        min_defense_score=800,
        min_heat=0,
        min_defense_slack_ticks=1,
        counterfactual_ticks_per_1k_hostile=2.0,
    )
    events = detect_absorption_holds(bars, [level], config=cfg, sides={LevelSide.SUPPORT})
    assert len(events) == 1
    ev = events[0]
    assert ev.replenish_depth >= cfg.min_replenish_depth
    assert ev.defense_score >= cfg.min_defense_score
    assert ev.absorption_market_vol >= cfg.min_absorption_market_vol
