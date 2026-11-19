# Happy Accident — frozen ship (confirmed 2026-11-18)

## Verified

| Check | Result |
|-------|--------|
| `mirror_rewrite_30/mirror_report.json` | **51/51**, `mismatch_legs: 0`, `pct_pnl_mirror: 100` |
| Red/green leg count | **58 = 58** (30-session, `formation-engine append`) |
| Frozen parquet flip | `verify_frozen_mirror.py` on Nov 13 **165,568** rows |

## Canonical red book (frozen)

`out/mci_clv0/through_hvn/brt_L20/edges.parquet`

## Green from archived red (no replay)

```bash
.venv/bin/python3 Happy_Accident/scripts/mirror_base_book.py
# → Happy_Accident/results/mirrored_from_nov13/edges.parquet
```

## Green from replay (same play as red on this run)

```bash
.venv/bin/python3 acceptance_zones_locator/run_through_hvn.py \
  --revisit through_hvn_inv --neighbors price --roll-adjust --formation-engine append \
  --out <dir>
```

Internally runs **`through_hvn`** then `mirror_leg.mirror_df` at export.

## Smoke test

```bash
.venv/bin/python3 Happy_Accident/scripts/mirror_check.py --max-sessions 30 --out Happy_Accident/results/mirror_check
mkdir -p <out>   # before tee if you log manually
```

## NinjaTrader

See `Happy_Accident/ninjatrader/README.md` — copy `ThroughHvnInv.cs` + `ThroughHvnBrackets.cs`.