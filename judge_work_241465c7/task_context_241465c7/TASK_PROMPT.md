I'm out before the open, can you take the daily monitor to the 6/6 close and have it ready for the PM and Risk Committee morning send? Work in Meridian_Portfolio_Monitor_20250606_WIP.xlsx and rebuild it off today's drops:

- portfolio_holdings_20250606.csv: the book (shares, side, entry, stop, ADV)

- market_data_20250606.csv: the 6/6 closing marks and the day's volumes

- month_end_marks_20250530.csv: the May-end marks (MTD return base)

- risk_analytics_20250606.csv: the risk run (beta, VaR, factor/correlation, and the desk's MTD P&L and YTD return)

- macro_levels_20250606.csv: rates / FX / commodity levels

- news_feed_20250604_20250606.csv: the last 48 hours of headlines

- Policy is risk_parameters_v4.2.xlsx, same as the Risk Thresholds tab in the book.

Rebuild the Alert and Exception Log from scratch off the new positions: fire each trigger only on the population the policy scopes it to, and code the news/event items to their status using the taxonomy. Mark current valuations off the day's closes; use the May-end marks only as the MTD base. The desk-level MTD P&L and YTD return come off the risk run, pull them in, don't recompute them from positions. Run the days-to-exit read at 25% participation and report it separately for the long and short books on the Risk Metrics page (don't pool the two).

Then reconcile the Dashboard so the action-required count ties to whatever you actually fired. The exception report is the set of Open rows in the Alert and Exception Log, so the Dashboard count and that Open set must agree. Give the Daily Monitoring page a refresh too so it's ready as the morning read.

Keep it all formula-driven off the imports, no hardcoded figures. I'll give it a once-over before it goes out.