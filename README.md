# Conviction OI Indicator

Daily **four legs** + **edge-dollar W** weights. **Phase 0:** CME via Databento; **Phase 1:** OPRA. Spec: [DECISIONS.md](./DECISIONS.md).

## Dashboard (v0)

```bash
cd /Users/pbearlives442/Projects/conviction-oi-indicator
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
streamlit run dashboard/app.py
```

Drop pipeline output under `data/{SYMBOL}/`:

- **`daily.csv`** — indicator: `date, C_add, C_remove, P_add, P_remove, W_call_add, W_call_remove, W_put_add, W_put_remove`
- **`underlying.csv`** — UL daily bars: `date, open, high, low, close, volume`

Sample: `data/SPY/daily.csv` + `data/SPY/underlying.csv` (mock). Real CME output: `data/ES/`, `data/CL/`.

## Research scans

Near trailing high/low (default: within **2%** of **63**-day range, ~3 months):

```bash
python -m research.scan_near_extremes --symbol ES
python -m research.scan_near_extremes --symbol ES --lookback 126 --pct 0.02 --export /tmp/es_near_extreme.csv
```

Tags each day with `near_roll_high` / `near_roll_low`, compares mean legs, W, `log(P_add/C_add)`, and forward 5d/20d returns vs mid-range days. See `research/price_regimes.py` and `research/scan_near_extremes.py`.

**Before paying for full chain data** — precursor scan vs ±5% forward path moves:

```bash
python -m research.scan_move_precursors --symbol ES --horizon 20 --move 0.05 --lookback 5
```

Compares mixed W / mixed leg / spike rates in the 5 sessions before rally vs selloff anchors (see `research/scan_move_precursors.py`). Primary events: rally from near low or selloff from near high, each with ≥3 W-spike days in the prior 10 sessions (defaults).

## Pipeline — CME (Phase 0)

Set your API key once (gitignored — never commit):

```bash
cp .env.example .env
# Edit .env — paste real key from Portal → API keys (replace db-your-key-here)
```

All pipeline commands load `.env` automatically. Placeholder stays in `.env.example`; real key only in `.env`.

### Option A — compute indicator directly (no raw file download)

Streams from Databento day-by-day, writes dashboard CSVs:

```bash
python -m pipeline.run_daily --root ES --date 2024-06-03
python -m pipeline.run_daily --root ES --start 2024-06-01 --end 2024-06-07
```

### Option B — batch order raw files via script

Quote cost, submit jobs, wait, download DBN files to `data/raw/databento/`:

```bash
# Quote (~$42 trades if you matched portal settings)
python -m pipeline.order_batch --root ES --start 2024-06-01 --end 2024-06-30 --quote

# Full ES options chain (24 CME asset roots) — options only, ~$500 full history vs ~$22k ALL_SYMBOLS
python -m pipeline.order_batch --root ES --full --coverage options --with-futures --quote
python -m pipeline.order_batch --root ES --full --coverage options --with-futures --submit --download

**Do not use `--coverage parent` (ES.OPT only)** — incomplete rolls/volume. **`--coverage full`** pulls the entire GLBX tape including ES.FUT. Default **`--coverage options`** uses Databento [parent symbology](https://databento.com/docs/standards-and-conventions/symbology) (`E1A.OPT`, `EW3.OPT`, …). Ingest still keeps only ES listed options (C/P).

# After download completes — verify schemas/fields before a long indicator ingest:
python -m pipeline.validate_batch --root ES

# Optional: daily futures bars only (cheap — do NOT batch ES.FUT trades at full history)
python -m pipeline.order_batch --root ES --full --submit --download --with-futures

# ES.FUT trades = optional intraday F; full history can be ~$1,900. Quote + explicit opt-in:
python -m pipeline.order_batch --root ES --full --with-fut-trades --quote
# python -m pipeline.order_batch --root ES --full --submit --download --with-fut-trades --accept-fut-trades-cost
```

`--coverage options` (default) = 24× `[asset].OPT` parents — **ES options only**, full expiry ladder. `--coverage full` = `ALL_SYMBOLS` (includes ES.FUT). `--coverage parent` = `ES.OPT` only (deprecated).

Batch files are archived raw data; **Option A** is the path to populated `data/ES/daily.csv` today.
