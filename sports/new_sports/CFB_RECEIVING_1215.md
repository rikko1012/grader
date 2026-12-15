# CFB receiving study

The registered study in `gradecore/cfb_receiving_1215.json` takes effect at 2026-12-15 05:31 UTC. Its first code version is `cfb-receiving-1@4d8957e844b0b143e176`, with a suffix for two-sided, over-only or under-only offers. The comparison is against the exact same pregame history-p1 point. Every version, market, period, platform and observed side group is evaluated separately. It cannot issue a price, letter, stake or entry.

## Workload and limits

A receiver's catches are corroborated by all recorded passers' completions for the same team and game. The trial uses the same period's receptions in the numerator, and checks full-game passing totals for yards or touchdowns where relevant. Full-time volume is never divided by the number of periods. The study requires three matching games and at least three recorded player catches across them. Laterals with receiving yardage but no recorded catch, incomplete passer lines, team conflicts and unverified splits are excluded. A missing target count is never filled in.

The worker may run only after existing publications and trials, with 1.6 seconds left in the job. The feature phase has a budget of 0.8 seconds, with at most 48 prior game reads and 96 new comparisons per pass. A partial calculation is deferred. The existing private writer separately bounds its transaction and checks quote expiration, registration, start and final commit clocks. Only a fresh current quote can be used when work resumes. There are no provider requests. Set `SCOUT_CFB_RECEIVING=0` to disable new observations. The existing trial and settlement switches remain effective.

## Owner review

Use the existing admin workload evidence route with `sport=cfb&basis=receiving`. Its read-only response is capped at 48 receipts per page. Continue with its opaque cursor through the last page, save one page per line, then use `python -m scripts.opportunity_report pages.jsonl`. Earlier protocols, mixed groups, incomplete exports and altered receipts cannot be treated as this study. The journal is in `new_sports/cfb/cfb-receiving-1215/opportunity-1214.db`. No change to the served board is required.

Only a subsequent independent official pregame observation validates timing. The study keeps unanswered, corrected, rescheduled and unverified results separate. A first abstention stays recorded. Paired absolute error counts an abstention at its control, and reports separate matched coverage. Automatic release remains disabled.

## Offline input checks

Of 1,333 listings on the saved December 14 board, 452 concerned receptions, receiving yards or receiving touchdowns. There was one missing control and 22 without an independent earlier event/player team mapping in the supplied comparison extract. Of the other 429, 413 had usable team-share inputs and 400 produced a different numerical value. Fifteen lacked sufficient period catches and one lacked sufficient verified team history. The read-only full-board diagnostic used the preserved database with 134,375 source records and 9,587 split records. Its 217 unique historical event/team reads and 4,300 cache hits took 1.022 seconds on one CPU. This diagnostic is independent of the bounded per-pass producer.

Those values test source coverage before registration. They produced no research receipts. Future pregame captures and verified results are needed to measure error.
