# Happy Accident — frozen ship (confirmed 2026-11-18)

**Happy Accident** = the traded program (opposite side, swapped brackets).  
**through_hvn / red** = batch jig for mirror parity — see [NAMING.md](NAMING.md).  
What's frozen and where it lives: [FROZEN.md](FROZEN.md).  
**Ship code snapshot:** [frozen_code/](frozen_code/) — verify with `scripts/verify_frozen_happy_accident_code.py`.

## Verified

| Check | Result |
|-------|--------|
| `mirror_rewrite_30/mirror_report.json` | **51/51**, `mismatch_legs: 0`, `pct_pnl_mirror: 100` |
| Red/green leg count | **58 = 58** (30-session, `formation-engine append`) |
| Frozen parquet flip | `verify_frozen_mirror.py` on Nov 13 **165,568** rows |

## Canonical Happy Accident (full book — what we trade)

```bash
.venv/bin/python3 Happy_Accident/scripts/mirror_base_book.py
# → Happy_Accident/results/mirrored_from_nov13/edges.parquet  (165,568 legs, heatmap flip)
```

Red full book is **reference only** for mirror parity (`out/mci_clv0/through_hvn/brt_L20/edges.parquet`).

## Canonical forward (append — real code path)

```bash
caffeinate -ims scripts/run_happy_accident_forward.sh
# or: scripts/run_forward_green.sh  (same; export name through_hvn_inv)
```

Do **not** treat `formation-engine fast` forward as ship Happy Accident.

## Exploratory forward snapshot (frozen 2026-11-21 — **not** ship)

`Happy_Accident/frozen_green_forward/` — **fast** formation replay; entries **> 2026-10-30**.

See `forward_summary.json`. **Not** comparable to canonical Happy Accident without **append** forward.

## Happy Accident from replay (CLI: `through_hvn_inv`)

```bash
.venv/bin/python3 acceptance_zones_locator/run_through_hvn.py \
  --revisit through_hvn_inv --neighbors price --roll-adjust --formation-engine append \
  --out <dir>
```

Internally runs **`through_hvn`** then `mirror_leg.mirror_df` at export.

## Forward test (Databento → replay → report)

```bash
# Full pipeline (quote with --quote only)
scripts/forward_databento_through_hvn.sh --detach

# After parquet lands
.venv/bin/python3 scripts/forward_through_hvn_report.py \
  --parquet out/mci_clv0/through_hvn_fwd_<tag>/brt_L20/edges.parquet \
  --freeze 2026-10-30
```

Writes `forward_report.json` and `brt_L20_inv/edges.parquet` (export mirror).

## Smoke test

```bash
.venv/bin/python3 Happy_Accident/scripts/mirror_check.py --max-sessions 30 --out Happy_Accident/results/mirror_check
mkdir -p <out>   # before tee if you log manually
```

## NinjaTrader

See `Happy_Accident/ninjatrader/README.md` — copy `ThroughHvnInv.cs` + `ThroughHvnBrackets.cs`.