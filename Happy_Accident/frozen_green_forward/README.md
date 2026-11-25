# Frozen exploratory forward — **not** ship Happy Accident

**Product name:** [Happy Accident](../NAMING.md) (`through_hvn_inv`).

**This folder:** snapshot of one **`fast`** formation forward (2026-11-21). Exploratory only.

**Ship book:** `Happy_Accident/results/mirrored_from_nov13/edges.parquet` (165,568 legs, append-aligned) — [FROZEN.md](../FROZEN.md).

**Canonical forward:** `scripts/run_happy_accident_forward.sh` (`append`).

This freeze is **forward only** on new Databento tape with a **Sep 1 warm-up** (57 sessions, `formation-engine fast`).

| Slice | Closed green legs | Win % | PnL ($10/tick) |
|-------|-------------------|-------|----------------|
| Entries ≤ 2026-10-30 (warm-up window) | 622 | 6.3% | −$123,399 |
| **Entries > 2026-10-30 (forward OOS)** | **179** | **0%** | **−$13,840** |

Entry days (forward): 2026-11-02, 03, 04, 05, 09, 10, 12, 13, 16, 18 (Nov 18 partial).

**Source replay (red, then mirror):** `out/mci_clv0/through_hvn_fwd_2026-11-18/warm_sep_brt_L20/`

**Reproduce mirror from red:**

```bash
.venv/bin/python3 -c "
import pandas as pd
from pathlib import Path
import sys
sys.path.insert(0,'Happy_Accident/scripts')
from mirror_leg import mirror_df
r=pd.read_parquet('out/mci_clv0/through_hvn_fwd_2026-11-18/warm_sep_brt_L20/edges.parquet')
mirror_df(r).to_parquet('Happy_Accident/frozen_green_forward/edges.parquet', index=False)
"
```

Frozen **2026-11-21**.

### Completed run 2026-11-21 (`fast` formation — not canonical `append`)

| Slice | Closed legs | Win % | PnL ($10/tick) |
|-------|-------------|-------|----------------|
| Warm-up entries ≤ 2026-10-30 | 3,590 | 36.7% | **+$492,829** |
| **Forward OOS > 2026-10-30** | **213** | **0%** | **−$14,979** |

Parquet: `edges_fast_warm_append_equiv.parquet` · summary: `forward_summary_fast.json`  
Source: `out/mci_clv0/through_hvn_fwd_green_2026-11-21/green_fast_brt_L20/` (113 sessions, Jun 15 → Nov 18, **2.3 h**).