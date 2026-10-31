# 6/6 Monitor – notes for review

**Result:** 22 Open exceptions (8 CRITICAL / 14 WARNING) and 7 Monitor-only items. Dashboard E5 = COUNTIF(Alert Log "Open"). An independent scan (Dashboard H41:I45) also counts 22, and the tie-out cell shows TIES.

## Judgment calls to confirm
- **What counts as Open:** any item coded CRITICAL or WARNING. Warning-band items on concentration and exposure are "Monitor", per Sec.4 (monitored, not escalated, until the hard cap is hit). These are UNH 7.2%, AAPL 7.1%, META 6.1%, COIN short 13.0%, Technology sector net 19.96% (0.04pp of headroom), long exposure 102%, and short exposure 64.5%. If you only want CRITICAL items as Open, the count becomes 8.
- **Hard caps are strict (>):** this applies to single-name, top-5 and sector net.
- **News coding:**
  - UNH CMS rates: CRITICAL.
  - META EU DSA review: WARNING. The policy says regulatory items are not INFO.
  - MRNA adcom (4 business days) and AAPL WWDC (1 business day): CRITICAL.
  - Social media and alt-data items: INFO. Volume doesn't back them up.
- **LLY Ph3 readout:** the date isn't confirmed ("within two weeks" of 6/5). I put it on the calendar at 6/19, which is 8 business days out, so it's a WARNING. Re-tier it once it's dated.
- **Business-day counts:** these skip Juneteenth. NKE on 6/25 is 12 business days out, so it doesn't fire.

## Not fired
- **Short interest / buy-in / short squeeze:** none of the drops has SI or borrow data.
- **Correlation breakdown:** every tech name is above 0.6 against its peer basket. UNH's low correlation to tech is not a peer breakdown.

## Mechanics
- **Imports:** the raw CSVs are pasted into the Imp_* tabs. Position Detail pulls from them by ticker, and short shares are stored as absolute values.
- **Valuation:** positions are marked off the 6/6 closes. The May-30 marks are used only for MTD.
- **Desk figures:** MTD P&L (5.87) and YTD (7.43%) come straight from the risk run.
- **Days to exit at 25% ADV, split by book:** the long book's worst is 0.15d (GS). The short book's worst is 6.9d (BYND, a WARNING).
- **Typed-in values:** the only ones are the policy constants (checked against v4.2), NAV $847.3M (matches the holdings-implied NAV), the 25% participation rate, the holidays and the calendar dates.
- **Adding alerts:** new breaches don't add rows to the log by themselves. If one shows up, the tie-out flips to BREAK.
- **"What we did" (Daily Monitoring):** shows only the log status. The desk needs to fill in the actual actions.
