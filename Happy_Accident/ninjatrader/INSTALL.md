# Install on NinjaTrader 8

1. Copy both files into  
   `Documents/NinjaTrader 8/bin/Custom/Strategies/`:
   - `ThroughHvnBrackets.cs`
   - `ThroughHvnInv.cs`

2. NinjaTrader → **New** → **NinjaScript Editor** → right-click **Compile** (or press F5).

3. New chart → **Strategies** → **ThroughHvnInv**.

## Parameters

Set from the same MCI / ladder signal you would use for **through_hvn** (red):

| Param | Source |
|-------|--------|
| Zone lo / hi | Entry acceptance zone ticks |
| Formation HVN | Frozen formation HVN tick |
| Stop / target zone lo/hi | **Same neighbor bands** red `through_hvn` picked (`neighbors=price`) |

**InvertSide** = `true` (default).

## Brackets (must match Python)

Python export mirror: base `EdgeTicks` on **red** orientation, then **swap** stop and target ticks.  
NT: `MirroredEdgeTicks` does the same (`stop = baseTgt`, `target = baseStop`).

Entry = **retest bar** (market on signal), not a resting limit at HVN.

## Break feed

Call `SignalDownBreak()` or `SignalUpBreak()` when your break monitor fires (same as backtest break). Wire from your zone / volume-break indicator.