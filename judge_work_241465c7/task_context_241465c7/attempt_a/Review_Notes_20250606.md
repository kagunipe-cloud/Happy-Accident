# Meridian Daily Monitor - 6/6/25 close: review notes

**File:** `Meridian_Portfolio_Monitor_20250606.xlsx`. It has been recalculated and every check tab ties.

## Headline
- **10 Open exceptions (action-required). The Dashboard count ties to the Open rows in the Alert Log. 19 Monitor rows.**
- **Open exceptions:**
  - Hard-cap concentration breaches:
    - MSFT long 9.53% (cap 8%)
    - LLY long 8.47% (cap 8%)
    - TSLA short 17.12% (cap 15%)
    - Top-5 gross 55.4% (cap 50%)
    - Cons Disc sector net -20.42% (cap 20%)
  - AMZN is 3.9% from its 190 stop.
  - Catalysts inside 5 business days: AAPL WWDC 6/9 and MRNA adcom 6/12.
  - UNH: the CMS 2026 Medicare Advantage rate notice is a regulatory event coded CRITICAL.
  - COIN: a thesis challenge on the short (app weekly active users +34% month on month).
- **Monitor rows:**
  - UNH, AAPL, META and COIN in the concentration warning band
  - Drawdowns: AMZN -13.5%, COIN -14.1%, RIVN -12.1%
  - RIVN volume spike at 3.19x ADV
  - BYND at 6.9 days to exit
  - Long exposure 102% and short exposure 64.5% (both past the warning level)
  - Tech sector net +19.96% (0.04 points under the cap)
  - AMZN Prime Day (7 business days) and the LLY readout
  - NKE upgrade, COIN/BTC, OPEC+, WOLF guidance cut, META EU DSA review

## How the book works
- **Import tabs:** the raw drops are pasted unchanged on the `Imp_*` tabs, including the policy file on `Imp_Policy`. Data Import parses these with formulas. The only manual inputs, shown in blue, are:
  - the 25% participation rate
  - the holiday list (6/19, 7/4)
  - the standing calendar dates
  - the news taxonomy coding
- **Alert Engine (new tab):** tests each trigger against only the population the policy scopes it to. The Alert Log then pulls the rows that fired, Open first.
  - Status rule: CRITICAL tier → **Open**; WARNING tier → **Monitor**; INFO → not logged.
- **Valuations:** marked off the 6/6 closes. The 5/30 marks are used only as the MTD base.
- **Desk figures:** MTD P&L (+$5.87M), YTD return (+7.43%), beta and VaR come from the risk run. They are not recomputed from positions.
- **Days to exit:** reported separately for the long book (worst is GS at 0.15 days) and the short book (worst is BYND at 6.9 days), with a bucket table for each.

## Judgment calls to confirm
1. **AMZN stop proximity is Open.** The taxonomy lists stop-loss only under CRITICAL. If you read it as a warning-band item, move it to Monitor and the count becomes 9.
2. **COIN Similarweb item is coded as a thesis challenge (CRITICAL).** The alternative is WARNING, which would also make the count 9.
3. **Top-5 is measured on gross absolute weights** (longs and shorts together), giving 55.4%. On the long book alone it would be 38.5%, which is OK.
4. **LLY readout is WARNING because the date is unconfirmed.** Escalate it if the readout falls within 5 business days.
5. **META EU DSA review is WARNING.** A regulatory action on a held name cannot be INFO, but nothing has been found or fined yet.

## Data flags
- **NAV $847.30M is implied from the OMS weights.** No NAV file was in the drop. Replace it if PMS has an official figure.
- **7 names (NVDA, HD, AMZN, MRNA, LCID, PLUG, WOLF) have a 5/30 mark equal to their 6/5 prev close.** Their MTD return therefore equals the 1-day move. Check with the vendor.
- **Position-level MTD P&L at current holdings is -$1.96M, against the desk's +$5.87M.** This is shown for information only and is not used.
- **The OMS Market Value column is slightly stale (up to $20K).** The book revalues from the 6/6 closes.
- **Not testable:**
  - No short-interest or borrow file, so the short-book monitors could not run.
  - No 5/30 index marks, so index MTD shows n/a.
- **Correlation breakdown:** no breach. UNH is not tested because the risk run's correlation matrix has no healthcare peer basket for it.
