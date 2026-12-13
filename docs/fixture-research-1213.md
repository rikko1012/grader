# Fixture status and research continuity on December 13, 2026

## Two failures with different symptoms

The shared PrizePicks stream on December 13 at 17:34:27 UTC had 1,264 NBA and 2,482 NFL pregame standard projections (including combined players). The supplementary reader rejected **all 1,264 NBA** rows and **2,311 NFL** rows. Those games had the provider status "created". The main offer store has an independent full-game path. These are gross parser counts. Subtracting them from the member board count would double count offers already present.

A second fault affected research continuity. With only one book available the worker could overwrite a complete history file with that book's subset. A restored line then appeared without its supporting history until another successful refresh. A missed time budget could also make the same research start over every minute. At 17:33 UTC we observed the NBA research file cross 2,400 seconds. The service kept the lines and correctly withheld that expired file. The incident confirms expiry, but the old worker did not report enough detail to prove which interruption led to it.

## Repair

* For the new fixture state require a known, matching metadata league and external game ID, explicit non-live game and offer, pregame standard quote, no game or offer end, matching player league including period, and the existing side, promotion, duration, team, kickoff and duplicate checks. An NBA projection can use the exact tip clock 600 seconds after the start of its referenced game. That occurred on 298 rows. In this case the earlier fixture starts the lock. An arbitrary nearest-time match cannot qualify. NFL still requires identical times.
* A book can still disappear. Its prices, sides and listings never persist in the research helper. A maximum 2 MB per league stores recent requests for stat history without prices, athlete IDs from the book or offer IDs. A missing request retains its own original clock and expires after at most 40 minutes or at kickoff. The next worker checks those requests against the actual results again. Changed role, team, opponent, stat, start or period requires a different binding. Current requests always have priority. Oversize work does not erase the previous successful file or reset its age.
* During a bounded research pass the worker may save completed per-game aggregates. Reuse requires matching league and event ID, number of plays, columns, full compressed play bytes, boxes, starter set and calculation source fingerprints. No raw play pages or odds go into the summary. Rechecking finality, source dates and player identity is mandatory every run. The memo holds up to 1,800 entries or 6 MB per league. A changed play, even with unchanged fetch time, invalidates a hit. A corrupt summary is disposable. It can never become a forecast, settlement or partially published research file.
* The private operations response includes period_research. Inspect inputs, read counts, time, completed game reuse, file size and failure class next to the actual inventory. A successful base snapshot alone does not prove that research finished. The worker's existing 11 second research allowance and the quote and research expiry limits stand.

## Evidence

The repaired parser matched all 3,746 standard pregame examples in that capture. A local replay with the saved Underdog listing and the preserved game archive produced 977 PrizePicks NBA and 2,314 PrizePicks NFL lines with support from player history. The single-player path deliberately rejects team combos. The NBA and NFL files were 990,770 and 2,945,308 bytes of research. A repeat computation reused 375 NBA and 478 NFL games. Every result matched the original uncached calculation, including after an interrupted NBA run.

In a separate feed interruption replay, the original worker's PrizePicks-only pass lost all 4,621 verified Underdog-only NFL history keys. With the repair all 4,621 were available when the matching listings came back. A withdrawn quote was never returned. This is an offline test, not a live availability count.

## Release and rollback

Check the regular/cross-game fixtures, exact periods, moved prices, stale sibling, corrupted files, timeout, independent full box and late correction tests on current main. Compare the live provider and member boards by offer ID, side, scope and price. Confirm no duplicates or new recommendations on listing-only rows. Inspect period_research across refreshes. Each of SPORTS_PP_CREATED_1213, SPORTS_RESEARCH_KEYS_1213 and SPORTS_PERIOD_SUMMARIES_1213 can be set to 0 separately. The core grader, receipts and source databases are unchanged.
