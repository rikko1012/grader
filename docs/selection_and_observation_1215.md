# Auto-build and forecast evidence, 15 December 2026

## What members can see

A draft that uses the new NBA or NFL record shows the stat, side, stated chance range, settled sample and game count. The percentage beside that record averages the hit rate of each game equally. The displayed leg estimate, eligibility checks, all-hit calculation, stake and payout rules stay in their existing paths. No new letters are released. The EV builder still orders using market chances alone.

A market comparison now excludes the target book's supplier, including relays. With no independent comparison remaining after a sibling was removed, the target stays held. Removing a related book can otherwise change a market-informed chance, ranking or letter on a newly built board. A related quote is also excluded from the older-price display when enabled. Historical receipts remain unchanged.

## Auto-build order

The league reference uses at most the 4,096 most recent matched forecast candidates in 42 days and a six-second proof budget per league within the Results worker. An incomplete proof read gives no matched evidence. The website reserves enough remaining lifetime for both its table and draft caches before accepting the report. Old snapshots and old workers use the existing order.

1. For each game, player and stat choose the first candidate in the bounded set. Verify the immutable native version, as-shown identity, actual platform, regular quote, both offered sides, timestamps, game, team, roster and current settlement. A repeated player-market cannot accumulate votes as its line moves.
2. Compare only full games in the same sport, stat, side, decided-chance band, model artifact, calibration, displayed calibration and push convention. Exclude uncalibrated fallback cohorts from active use. The two regular pick'em platforms share an outcome cohort. This is a comparison of performance against lines, never a pooled return estimate.
3. Use the mean hit fraction per game. Omit pushes from decided results. With G games and the existing prior weight of 150, order by (150 × existing rank chance + G × observed hit fraction × non-push mass) / (150 + G). The same offer can never count as a win for a push. A suggested swap still needs the old minimum probability gain.
4. Save the ordering evidence on new matched receipts. Repeated builds with unchanged evidence and a refreshed read time reuse the same identity. Existing receipts do not gain fields.

## Availability and outcomes

The worker records the time after an input arrives. Run start is still reported separately. A later read of an older result remains available for audit. Current settlement, review and lag calculations use non-delayed revisions. When an official correction returns to an earlier result, the existing review becomes current again. The one-time repair pages over the covering index with a durable cursor. It never deletes the original scores or forecast rows.

Comparable book inputs are signed with their quote-selection method. Older untagged records remain readable as a different cohort. Prices whose source clock is later than the observed timestamp still fail the check. Quote freshness and bookmaker independence remain mandatory.

## Tennis

The private best-of-three trial compares the two players' sets won and total sets from the same market observation. Each trio needs its exact saved native forecasts, both quote timestamps, fresh terms and consistent played results. Missing, void, conflicting or partially corrected groups cannot establish a win. See [the registered comparison](tennis_bo3_reconciliation_1215.md). The opportunity worker writes all three rows together or none. It maintains a single private quote proof capped at 256 KiB. The public projection is unchanged.

## Verification and rollback

Check the live per-league Results clock, matched counts and exclusion reasons after the next full build. Compare preserved grades and stakes across the board and generated drafts. Check EV ranking separately. Confirm the current learning and shadow cursors and the first prospective tennis group when all three lines are offered. A missing sample is inconclusive.

Set `AUTOBUILD_MATCHED_1215=0` on the website for previous batch ordering. Set `SPORTS_AUTO_BUILD_RESULTS=0` on sports to skip computing new summaries. Set `SCOUT_TENNIS_BO3_RECONCILE=0` on sports to stop the private tennis trial. A full rollback uses the previous tested service revision. Preserve Results, scorecards, receipts, original data and the new checkpoints. No cleanup or database downgrade is required.

These are correctness controls and a ranking change. They do not demonstrate higher hit rates or monetary returns. Measure those on new, identical offers with actual payouts.
