"""Tests for event-driven tick absorption (fill → replenish)."""

from __future__ import annotations

import pandas as pd

from indicators.absorption_hold import LevelSide
from indicators.tick_absorption import TickAbsorptionConfig, detect_tick_absorption


def test_replenish_after_half_fill_triggers():
    level = 100.0
    trades = pd.DataFrame(
        [
            {"timestamp": "2026-01-02 10:00:00.000", "price": 100.0, "size": 500, "aggressor": "sell"},
        ]
    )
    book = pd.DataFrame(
        [
            {"timestamp": "2026-01-02 09:59:59.500", "price": 100.0, "side": "bid", "size": 1000},
            {"timestamp": "2026-01-02 10:00:00.100", "price": 100.0, "side": "bid", "size": 500},
            {"timestamp": "2026-01-02 10:00:00.200", "price": 100.0, "side": "bid", "size": 800},
            {"timestamp": "2026-01-02 10:00:00.300", "price": 100.0, "side": "bid", "size": 1000},
        ]
    )
    cfg = TickAbsorptionConfig(
        min_filled_at_level=400,
        min_replenish_after_fill=500,
        min_replenish_to_filled_ratio=0.9,
        min_hostile_volume=400,
    )
    alerts = detect_tick_absorption(trades, book, [level], config=cfg, sides={LevelSide.SUPPORT})
    assert len(alerts) == 1
    a = alerts[0]
    assert a.filled_at_level == 500
    assert a.replenish_after_fill >= 450
    assert a.replenish_ratio >= 0.9


def test_no_alert_without_replenish():
    level = 100.0
    trades = pd.DataFrame(
        [{"timestamp": "2026-01-02 11:00:00", "price": 100.0, "size": 600, "aggressor": "sell"}]
    )
    book = pd.DataFrame(
        [
            {"timestamp": "2026-01-02 10:59:59", "price": 100.0, "side": "bid", "size": 1000},
            {"timestamp": "2026-01-02 11:00:01", "price": 100.0, "side": "bid", "size": 400},
        ]
    )
    cfg = TickAbsorptionConfig(
        min_filled_at_level=400,
        min_replenish_after_fill=200,
        min_replenish_to_filled_ratio=0.5,
    )
    alerts = detect_tick_absorption(trades, book, [level], config=cfg, sides={LevelSide.SUPPORT})
    assert alerts == []


def test_resistance_replenish_on_ask():
    level = 100.0
    trades = pd.DataFrame(
        [{"timestamp": "2026-01-02 12:00:00", "price": 100.0, "size": 400, "aggressor": "buy"}]
    )
    book = pd.DataFrame(
        [
            {"timestamp": "2026-01-02 11:59:59", "price": 100.0, "side": "ask", "size": 800},
            {"timestamp": "2026-01-02 12:00:01", "price": 100.0, "side": "ask", "size": 400},
            {"timestamp": "2026-01-02 12:00:02", "price": 100.0, "side": "ask", "size": 700},
        ]
    )
    cfg = TickAbsorptionConfig(
        min_filled_at_level=300,
        min_replenish_after_fill=200,
        min_replenish_to_filled_ratio=0.5,
    )
    alerts = detect_tick_absorption(trades, book, [level], config=cfg, sides={LevelSide.RESISTANCE})
    assert len(alerts) == 1
    assert alerts[0].side is LevelSide.RESISTANCE
    assert alerts[0].replenish_after_fill >= 300
