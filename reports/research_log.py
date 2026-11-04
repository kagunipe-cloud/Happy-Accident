"""Fixed history for the zone research report: versions, runs, data fixes, Databento spend."""

VERSIONS = [
    ("AlgoRhythm V1", "Old engine: per-day zones, origin-day ladder", "L20 · 15/20% zones · n≥3 overlap · sized",
     "123 sized trades · +7,472 ticks (2025–26: +6,734)", "Historical"),
    ("AlgoRhythm V2", "zone_book engine, frozen 2026-10-31", "V1 policy + carry rule (<30% zones ≤ 6 sessions)",
     "553 sized · 76% · +24,453 ticks. Forward Sep 17–Oct 30: 78 · 44% · −12,722 ticks",
     "Superseded: raw prices across rolls; data since rebuilt"),
    ("Breakout-retest v1", "zone_book: first revisit, roll-adjusted, CME hours; frozen 2026-11-03",
     "L20 · 30%+ zones · carry 7–20 · 1 lot per trade", "See status above", "Active"),
]

TIMELINE = [
    ("Multi-session entry book (full daily rescan)", "Too slow; trades double-counted; a cache bug dropped most non-L5 entries", "Replaced"),
    ("zone_book engine", "Live book of untested zones; matches a brute-force reference trade-for-trade; full sweep < 10 min", "Kept"),
    ("Carry age × zone floor", "Small zones go bad after ~6 sessions; 30%+ zones hold", "Kept"),
    ("AlgoRhythm on floor groups", "30%+ zones far better than 15/20%; filter alone loses on 15/20%", "Finding"),
    ("Drawdown anatomy", "Clustered; losers mostly with the 10-day trend; wider stops; sizing loaded the losers", "Finding"),
    ("Minimum reward:risk", "Helps small zones; hurts 30%+", "Finding"),
    ("Stop/target placement variants", "Conservative edges won on 30%+; only 6.6% of setups placed", "Kept edges"),
    ("Why setups were skipped", "76% dropped: code picked a band behind entry while a zone in profit existed", "Fixed"),
    ("Revisit definition", "Code traded ‘lost, gained, retested’; added ‘first revisit’ (breakout-retest)", "Both modes kept"),
    ("Breakout-retest by carry age", "Same-session retests weak; 7–20 sessions after the break strong", "Became v1"),
    ("Forward window on raw prices", "Losses traced to two large down rolls", "Diagnosed"),
    ("Data fixes + clean rerun", "Roll-adjusted breakout-retest turned positive in the forward window", "Done"),
    ("Freeze breakout-retest v1", "219 trades, 106 entries, 14 event days", "Frozen"),
]

DATA_FIXES = [
    ("Winter sessions missing their last hour (3–4pm CT)", "Fixed UTC window ignored DST", "136 sessions rebuilt (median +1.3% volume)", "Fixed"),
    ("2026-09-16 missing last 3 hours", "Original pull ended 18:00 UTC", "Filled", "Fixed"),
    ("Raw prices across contract rolls", "Largest jumps: −4.17 (May 18), −3.99 (Sep 21), −2.80 (Oct 19), +2.58 (Apr 20)", "Shift prices and zones at each switch", "Fixed"),
    ("Empty Sep 17–30 session folders", "Builder preferred the older pull", "Newer pull wins", "Fixed"),
    ("Look-ahead in the ladder", "Bands forming after the revisit counted as levels", "Bands count once formed", "Fixed"),
    ("Roll size from the switch print", "Close to the true spread, not exact", "Exact spreads need a small paid pull", "Open"),
    ("Stacked zones at one price", "Many overlapping zones trigger together", "Merge into levels", "Open"),
]

SPEND = [
    ("2026-11-01", "Forward data Sep 17 – Oct 30", 4.39),
    ("2026-11-01", "Verification re-pulls (Sep 15, Aug 20)", 0.29),
    ("2026-11-03", "Sep 16 missing hours", 0.02),
]
