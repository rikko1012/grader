# Result and teammate data reads

An owner timing capture on Dec 13 at 16:05 UTC reported 611.4 s in Results despite 108 of 108 cached chunks. The sheets rebuild took 436.7 s, including 79.5 s for NBA and 346.4 s for NFL participation. These jobs contend with forecasting and settlement for two large worker slots.

## Change

* Plan the Results keys from the set of distinct settlement event IDs, then test for at least one same-event forecast in the requested league. Retain LIKE and exact event equality, include late rows, repeat settlements, and all versions exactly as before. Use the event index for both steps. Every cache key continues to cover its ordered members. Content hash, signature, disclosure rules, as-shown coverage and reductions are unchanged. The reference path still determines uncached results and is the fallback for older stores.
* For the teammate view, use the existing current-stat/current-league index to choose the latest revision before loading payloads, then decode in physical row order. Restrict NBA to minutes and include every NFL stat, with any played row winning over absences. Require a unique non-partial source-revision key with the exact canonical columns. This satisfies [SQLite's single-MAX rule](https://www.sqlite.org/lang_select.html#bareagg) without a tie. Old or reduced stores use the previous reader.
* No new database object, file, record changes, extra collector, availability toggle or member grade change. SPORTS_SETTLED_SCAN_1213=0 switches off both query plans.

## Local measurement and release checks

In a local store with 138,000 forecasts, 22,140 settlements and 60,000 revisions of stats, two runs in each mode (old, new, new, old), each opening a new read-only connection with a 2 MiB SQLite cache:

| Work, both leagues | Original seconds | Revised seconds |
| --- | --- | --- |
| Result keys | 0.888 / 0.904 | 0.009 / 0.011 |
| Teammate participation | 0.313 / 0.342 | 0.129 / 0.141 |

All four runs agreed on the exact ordered batches and the 3,207 NBA and 4,895 NFL player-event outcomes. This is a synthetic fixture with returning identities. Actual worker timing must be checked independently on complete post-release cycles. Watch the Results chunks hit/read and phase timings, both sheets without stages, the scheduler queue, and the forecast run. The synthetic times are not a live improvement estimate.
