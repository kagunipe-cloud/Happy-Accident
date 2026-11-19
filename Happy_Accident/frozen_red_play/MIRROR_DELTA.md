# Mirror delta — green vs red

## Backtest / full book (`run_through_hvn.py`)

`--revisit through_hvn_inv` runs the zone book as **`through_hvn` (red)** then applies
`Happy_Accident/scripts/mirror_leg.mirror_df` at export:

- opposite `side`
- swap `stop_px` / `target_px` (and zone columns)
- negate `pnl_ticks`, flip win/loss

**Same leg count, same keys** as red on that replay. No second discovery pass.

## Live forward (NinjaTrader)

Opposite side + swapped bracket ticks at placement (`ThroughHvnInv` / `MirroredEdgeTicks`).

Legacy `zone_book` `through_hvn_inv` placement branches are **not** used when exporting via the runner rewrite above.