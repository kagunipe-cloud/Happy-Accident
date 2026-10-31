# Conviction OI Indicator — Design Decisions

Daily indicator **R**: call-side vs put-side **(unusual net ΔOI) × (premium-rich flow vs BS fair)**, summed across expiries.

---

## Locked

### #1 — Data source
**OPRA transaction tape** (trades + quotes) + **underlying** at trade time + **EOD OI** chain file.

- Delayed OPRA is fine for daily EOD aggregation.
- Delta at trade time **not required for v1**.

### #2 — Premium edge (`prem`)
**Trade / BS − 1** (not trade/mid — whole BBO can float above/below model).

### #2b — BS reference vol (`σ_ref`) for v1
**Yesterday only — same listed line.**

- `σ_ref` = IV at **prior close** for the **exact same** `(K, expiry, C/P)` as the trade.
- **No prior line** (new listing day 0, first print on a new strike/expiry): **skip** that trade in `prem` (not in denominator).
- **Do not** use contemporaneous mid IV (collapses toward trade/mid).
- **Do not** use long-horizon historical σ inside `prem` (see Regime filter below).

**Deferred to v2** (revisit after v1 backtest):

- DTE ladder mapping (e.g. yday 1DTE → today 0DTE)
- Surface interpolation when line missing
- Index/sector vol fallback × name vol ratio
- Overnight vol-β adjustment vs market

### #3 — OI leg (`oi`): full accounting (locked)

**Every strike, summed — no averaging, no filters.**

Per expiry `e`, side `s ∈ {call, put}`:

```
oi_{e,s} = Σ_strikes ΔOI_i
ΔOI_i    = OI_{i,t} - OI_{i,t-1}
```

- **All strikes** on that expiry and side (ΔOI = 0 adds nothing).
- **Do not** divide by strike count — we want **total** OI change on that expiry.
- More strikes listed = more menu, not more weight unless OI actually changed there.
- Rolls across expiries cancel in **Σ_e oi_{e,s}** (relocation, not net new risk).

**Rejected for full accounting:** per-strike averages, movers-only qualification, z-score of ΔOI for v1.

### #4 — Expiry unit (locked)

**Each listed expiry** is its own bucket for `oi`, `prem`, and `x = oi × prem`. Then sum all expiries into **C** / **P**.

- `prem` comes from OPRA trades tagged to that expiry — natural unit.
- `oi` is total ΔOI on that expiry’s strikes — natural unit.
- **DTE buckets** (0–7d, 8–30d, …) would be a compression choice for reporting, not needed for v1 build.

**Remember for v2 / analytics:** Track whether signal **shifts toward nearer vs farther expiries** (DTE-weighted sums of `x` or `oi`) — tenor migration may be its own read (front-loading fear, calendar selling, etc.).

### #5 — `prem`: rich trades only (locked)

**One print = one observation** (buyer and seller share one price — no double-count).

**Include** only trades where **paid above yesterday’s BS fair**:

```
edge_k = P_k / BS(σ_{t-1}) - 1
Include trade k only if edge_k > ε     # ε = small tick tolerance, e.g. 0
```

```
prem_{e,s} = Σ_{k: edge_k > ε} edge_k × $vol_k  /  Σ_{k: edge_k > ε} $vol_k
```

**Exclude from `prem`:**

- **Below BS** (cheap) — routine two-way / vol supply; not “paid up”
- **At BS** (~0 edge) — no urgency

**Effect on `x = oi × prem`:** Expiry with ΔOI but **only** cheap/at-BS flow → `prem ≈ 0` → **x ≈ 0**. Net OI change without rich prints does not enter **C**/**P**. Matches thesis: measure **conviction (paid over model) × book change**.

**Rejected for v1:** Signed edge over all trades (cheap flows net against rich); |edge| regardless of sign.

### #6 — Expiry day (locked)

**Do not exclude expiring expiries from `oi` on expiry day.**

On expiry, front-month **ΔOI** is large and negative (series rolls off). Next expiry **ΔOI** is positive if flows rolled forward. **Full accounting requires both legs:**

- Exclude expiry day → only see next week **pop** → fake one-sided “new OI”
- Include expiry day → front **−** / back **+** → net ~0 on pure rolls

Assignment/exercise shows as OI coming off the expiring series — real book change, not noise to strip.

**No roll = signal too:** If expiry day front **oi** collapses and back month **does not** rise, **Σ oi** goes **negative** on that side — net **close / let expire**, not relocation. That’s information we want; excluding expiry day would hide it.

### #7 — Output: four legs (locked)

**Measure all four; ratio/net in backtest.**

Rich-only `prem` ≥ 0; split **oi** by sign before multiplying:

```
C_add    = Σ_e  max(oi_{e,call}, 0) × prem_{e,call}
C_remove = Σ_e  min(oi_{e,call}, 0) × prem_{e,call}    # ≤ 0
P_add    = Σ_e  max(oi_{e,put},  0) × prem_{e,put}
P_remove = Σ_e  min(oi_{e,put},  0) × prem_{e,put}    # ≤ 0
```

**Net (optional, derived):** `C = C_add + C_remove`, `P = P_add + P_remove`.

**v1 publish:** all four legs daily (+ optional net **C**, **P**). **No single headline R locked** — experiment in backtest, e.g.:

- `log(P_add / C_add)` — urgent **new** put vs call risk  
- `log(|P_remove| / |C_remove|)` — urgent **unwind** skew  
- `(C − P) / (C + P + ε)` — net product  
- Day-over-day **Δ** on each leg  

Netting **P** hides that **two things happened** (add + remove), not that the net is wrong.

---

## Regime filter (backtest layer — not in `prem` v1)

> **Historical σ is a separate regime filter for backtests, not the fair in `prem` for v1.**

**Why:** Vol stays elevated or depressed for long stretches. A 20d/60d average σ drifts with the regime, so `trade / BS(σ_hist) − 1` stays inflated (or depressed) for weeks — that measures **“vol is high vs normal”**, not **“today someone paid up on top of where we already were.”**

**v1 `prem`:** yesterday’s surface → daily reset; edge ≈ **incremental urgency / displacement** vs last close.

**Backtest / v2:** compute a parallel **regime tag**, e.g.:

- IV z-score vs 60d (ATM or surface avg)
- VIX level or percentile
- Realized vol vs implied

Split or interact **R** and **ΔR** by regime — test whether **urgency = smart** flips (e.g. put urgency in low-vol grind vs crash).

---

## Pending decisions

| # | Decision | Status |
|---|----------|--------|
| 3 | How to standardize ΔOI (`oi` factor) | **Locked — Σ ΔOI all strikes** |
| 4 | Expiry unit (each listed expiry vs buckets) | **Locked — each listed expiry** |
| 5 | `prem` — negative edges, filters, trade conditions | **Locked — above BS only** |
| 6 | Expiry-day / dead series handling | **Locked — include expiry day** |
| 7 | Output form (`log(C/P)` vs symmetric) | **Locked — 4 legs; ratios TBD in backtest** |
| 8 | Universe & liquidity filters | **Locked — see below** |

---

## #8 — Universe & QC (locked)

**Strategic universe:** None for v1. Compute per symbol when data exists; slice in backtest.

**Required data:**
- EOD OI for **t** and **t−1** (else no **oi**).

**Rich flow (`prem`):** Already **dollar-volume weighted** within each day — large prints count more; no equal weight per trade. Do **not** use a flat minimum $ (e.g. $10k) across all names/days.

**Thin-day flag (optional QC, relative not absolute):** e.g. flag when today’s rich $ volume is below some fraction of that symbol’s own trailing average — tunable in implementation/backtest, not locked as a hard rule in v1.

**Min chain OI:** No v1 gate — if a name is too thin, the four legs will look broken/noisy immediately in research.

**Ratios / headline R:** Deferred — backtest on **C_add, C_remove, P_add, P_remove** after build.

### #8b — Inter-day weighting (locked)

**Intraday `prem` is dollar-weighted; that does not fix equal-weighting days over time.**

When aggregating across days for the **same symbol** (rolling means, backtests, “20d signal”):

- **Do not** treat each calendar day as one equal vote (simple avg of daily legs or daily ratios).
- **Do not** take `mean(daily log(P_add/C_add))` — quiet days and event days count the same (bad math).

**Edge-dollar weights (conviction × volume)** — aligned with rich-only thesis:

Per expiry `e`, side `s`, from the **same rich trades** that feed `prem`:

```
edge_dollars_{e,s} = Σ_{k: edge_k > ε} (P_k/BS(σ_{t-1}) - 1) × $vol_k
```

Split by **oi** sign on that expiry (match four legs — do not use one blended W per side):

```
W_{s,add}    = Σ_e edge_dollars_{e,s}  where oi_{e,s} > 0
W_{s,remove} = Σ_e edge_dollars_{e,s}  where oi_{e,s} < 0
```

Publish daily: **four legs** + **W_call_add**, **W_call_remove**, **W_put_add**, **W_put_remove**.

**Avoid double-counting (be fuckin careful):**

| Rule | Why |
|------|-----|
| **W never goes inside daily legs** | Legs stay `max/min(oi,0) × prem`. W is metadata only. |
| **Never `leg × W` same day** | Same trades; would stack edge & volume twice in one number. |
| **Weight `P_add` with `W_put_add` only** (not total put W) | Same oi>0 expiries; remove-tape doesn’t weight add-leg series. |
| **Prefer sums over weighted means** | `Σ P_add_t` or `Σ P_add_t / Σ W_put_add_t` (scale norm), not `Σ P_add_t × W_t / Σ W_t` unless intentional. |
| **Ratios over windows** | `log(Σ P_add / Σ C_add)` — numerators carry signal; don’t also multiply by W in numerator. |

**W** answers: *“How much over-BS dollar conviction traded on add/remove expiries?”*  
**Legs** answer: *“How much did that coincide with net OI change?”*  
Same tape, **different job** — W weights **time**, not **same-day product**.

---

## Formula (current draft)

Per expiry `e`, side `s ∈ {call, put}`:

```
ΔOI_{e,s} = OI_{e,s,t} - OI_{e,s,t-1}   # all strikes on e, side s
oi_{e,s}  = Σ_strikes ΔOI_i             # full accounting (#3)

prem_{e,s} = VW mean of (P_k/BS(σ_{t-1}) - 1) over trades with edge > ε  (#5)

```
C_add    = Σ_e max(oi_{e,call},0) × prem_{e,call}     # (#7)
C_remove = Σ_e min(oi_{e,call},0) × prem_{e,call}
P_add    = Σ_e max(oi_{e,put}, 0) × prem_{e,put}
P_remove = Σ_e min(oi_{e,put}, 0) × prem_{e,put}
C, P     = C_add + C_remove,  P_add + P_remove       # optional net

# Daily edge-dollar weights (#8b) — inter-day only; never multiply leg × W same day
W_{s,add}    = Σ_e Σ_k (edge_k × $vol_k)  on rich trades where oi_{e,s} > 0
W_{s,remove} = Σ_e Σ_k (edge_k × $vol_k)  on rich trades where oi_{e,s} < 0
```

**Read:** conviction-weighted net OI skew (calls vs puts), decomposed by **add vs remove**. Ratios/netting — backtest. Not institution ID; not always directional smart money.

---

## Phase 0 — CME first (Databento GLBX.MDP3)

**Build order:** CME options-on-futures **before** OPRA/Theta (#1). Same indicator logic; swap spot BS for **Black-76 on futures price F**.

| Item | Choice |
|------|--------|
| Vendor | Databento `GLBX.MDP3` (live CME license + historical $/GB) |
| Underlying F | Front/active **futures** tape (`ES.FUT`, `CL.FUT`, …) |
| Options filter | Definition schema `group` — **EW** (ES), **LO** (CL) |
| OI | `statistics` schema, `stat_type == 9`; ΔOI vs prior **session** (match on expiry/strike/side — `instrument_id` not stable) |
| σ_ref (#2b) | Prior session settlement → invert **Black-76 IV** on same line; skip trade if no prior line |
| prem edge | `price / Black76(F, K, T, σ_yday) − 1`, rich-only (#5) |
| **Session day** | **CME trade date** — Globex **5:00 PM CT roll**, not UTC midnight. OI/trades/stats keyed on `ts_ref` / session window. |
| Test roots | **ES** first, then **CL**; **ZN** after opt_group confirmed |

**Phase 1 (later):** OPRA via Theta Data — same four legs + W, BS on spot, `data/{SYMBOL}/` layout unchanged.

**Pipeline:** `python -m pipeline.run_daily --root ES --date YYYY-MM-DD` (requires `DATABENTO_API_KEY`).
