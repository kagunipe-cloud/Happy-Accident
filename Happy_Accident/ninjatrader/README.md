# NinjaTrader — Happy Accident (`ThroughHvnInv`)

Mirrors **`acceptance_zones_locator/zone_book.py`** `revisit=through_hvn_inv` for forward test.

## Must match Python

| Piece | Rule |
|-------|------|
| FSM | `acceptance_zones_locator/through_hvn.py` (same as `through_hvn`) |
| **Neighbor pick** | Same ladder bands **`through_hvn` would use** (do not re-pick for inv) |
| **Side** | Opposite of `through_hvn` at retest (`InvertSide=true`) |
| **Stop/target** | Red `EdgeTicks` on **base** side, then **swap** ticks (`MirroredEdgeTicks` = Python `mirror_leg`) |
| **Entry fill** | **Through retest print** (signal bar), not a resting limit at HVN |

## Before live

1. Run `Happy_Accident/scripts/mirror_check.py` — expect `mismatch_legs: 0`.
2. Copy `ThroughHvnInv.cs` → `Documents/NinjaTrader 8/bin/Custom/Strategies/`.
3. Set **stop/target neighbor** ticks from your MCI ladder (same zones your `through_hvn` signal uses).
4. Call `SignalDownBreak()` / `SignalUpBreak()` from your break feed when volume break fires.

## Bracket helper

`ThroughHvnBrackets.EdgeTicks(tradeLong, stopLo, stopHi, tgtLo, tgtHi)` — same math as `legs_from_stop_target` in Python.