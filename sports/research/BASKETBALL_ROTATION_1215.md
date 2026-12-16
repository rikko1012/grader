# NBA and men's CBB expected totals, December 15

## College roster verification, December 16

The CBB Underdog parser preserves an independently checkable uniform number outside the price revision. If the book omits Jr., the ESPN roster must give the same full name with Jr., the same position and a unique matching number. Check both team labels, both team codes, home and away slots, exact start, active roster and provider IDs. This uses the regular lineup and roster reads. It never assigns a player from a surname alone. Keep 0 distinct from 00. A namesake or duplicate fixture still prevents the derived match.

The member lookup rechecks the number and opponent against the receipt. Missing or changed evidence withholds that join while an unchanged price keeps its revision. Existing exact matches and approved spelling pairs retain their own checks. Set SPORTS_CBB_ROSTER_NUMBERS=0 to stop deriving and serving these joins. Old roster files gain the extra evidence during their next scheduled refresh. No change to grades or settlement.

## What changes

NBA full-game points, rebounds, assists and made threes use the current nmr-1 minutes and rates calculation. It starts from recent minutes and per-minute rates, incorporates rest and redistributes the opportunity of confirmed absences. The lineup version uses verified pregame starters when available. A recent rotation and a confirmed lineup are separate cases on the card. A missing report never counts as a healthy team.

The forward job reuses the player-game calculation in memory and atomically replaces one bounded file in the model directory. The snapshot must match the stored forecast ID, source revision, both input lists, event and scheduled start, player, full-game stat, exact line, base version, original mean and confirmation clock. The result expires after 30 minutes or at tipoff, whichever comes first. During longer gaps between scheduled jobs, the existing background board build may recalculate the point using a newer report no more than 30 minutes old. It rereads final box scores and availability, checks event teams and starters, and requires exact reproduction of the sealed output, including role and minutes. The only subsequent adjustment allowed between runs is the verified starter update described below. No renewal is allowed if the original link is over 90 minutes old. The check uses read-only connections, a three-second budget and a memory guard. Set SPORTS_NBA_ROTATION_RECHECK=0 to disable the extra check independently. Scope is the two-sided native PrizePicks and Underdog forecasts. The existing same-line and line-read paths can use their own linked forecast's mean. A copied quote never becomes a native quote.

The calibrated probability, conditional push handling and price checks remain in place. The existing NBA rule requires the mean and probability to agree on direction. The new mean can change which rows have a direction. The prior model's explicit holds and Lean restrictions stay binding. The point model supplies no independent letter or stake. The historical forecast, PMF and model inputs are left intact.

CBB full-game points, points + rebounds, points + assists and points + rebounds + assists use the workload point model. It weights starts and bench appearances separately and accounts for games with five fouls when the player's sample supports it. It reads dated, exact revisions in the forecast's history as of the original forecast time. Missing roles, stale or inferred identities and missing revisions keep the default estimate. It runs after line allocation in the background under the snapshot byte and time budgets. The estimate cannot issue a letter, stake or slip, create an unavailable side or overwrite the native forecast used for settlement.

For CBB the card and board flag opposing estimates when the selected side is offered. The badge reads "Models differ". It explains the playing-time projection and the side favored by the probability model. The side, price, chance, hold and eligibility do not change. A one-sided offer never gains its missing side.

The first CBB build after the December 15 restart at 21:40 UTC updated 170 of 321 eligible offers in four seconds. The next full pass caught up, but the first pass still matters. Group reads by player and original forecast time. On a pinned active database, request the games named by those receipts first. Match the latest available correction for each game and period, then check the exact revision. Filtering by revision before that ranking would allow a replaced record through. For players with more than 500 stored rows, segmented stores or incomplete references, use the standard reader. If any required revision is missing in the first 40 results, repeat the original 500-record lookup at that exact time.

Reuse calculations only when event, player, market, clock, prior and complete input references agree. Discard both caches at the end of the build. Small slates retain the four-second allowance. Starting with 24 distinct player and time pairs, the worker can borrow up to eight extra seconds from the same college build, reserving seven seconds for matchup research before borrowing. No change to the scheduler, service limits or any other sport. Track rotation_history_reads, rotation_games_read, rotation_ms and rotation_limited. A slow or missing input leaves the original total and the offer in place.

For opposing CBB projections, use one decimal when it preserves the side, two when needed and “just above” or “just below” for differences smaller than the second decimal can show. The calculation and stored total use their original precision.

## Evidence and limitations

The December 15 comparison frozen at 18:33 UTC scored the direction of each expected total at an identical real line. Offers can be correlated within games. The selection of markets used these outcomes, so these figures are descriptive. They do not establish a future win rate or return. MAE includes pushes and ties.

| Market | Games | Previous correct | New correct | Previous MAE | New MAE |
|---|---:|---:|---:|---:|---:|
| NBA points | 8 | 143/284 | 149/284 | 5.74 | 5.61 |
| NBA rebounds | 8 | 104/197 | 111/197 | 2.14 | 2.11 |
| NBA assists | 8 | 62/128 | 61/128 | 1.61 | 1.56 |
| NBA made threes | 8 | 69/130 | 71/130 | 1.23 | 1.22 |
| CBB points | 2 | 3/10 | 6/10 | 4.99 | 4.30 |
| CBB points + rebounds | 1 | 5/11 | 5/11 | 4.14 | 3.29 |
| CBB points + assists | 1 | 2/4 | 3/4 | 6.08 | 4.75 |
| CBB points + rebounds + assists | 1 | 2/5 | 3/5 | 10.08 | 8.48 |

The NBA comparison covered recent-role forecasts. It does not establish the accuracy of the confirmed-starter branch. The raw probability version got 380/739 against 376/739 and declined on threes. A separate direction check combining the original raw probability and each mean got 302/589 versus 302/575 before live market calibration, holds and pricing. Only three CBB lines had matched raw probabilities. Keep point, probability and member results separate.

## Monitoring and rollback

Check the NBA forward summary's rotation count, then inspect compact forecasts and player views for the same total. For CBB check rotation, rotation_eligible, rotation_limited and rotation_errors in board counts. Compare new outcomes by market, game, exact version and lineup basis. Preserve unavailable offers and reasons in coverage checks.

Set SPORTS_NBA_ROTATION=0 or SPORTS_CBB_ROTATION=0 on the sports service and rebuild the affected snapshot to revert just that sport. Each switch leaves the base model and prospective research records intact. No database migration is involved.

## Late NBA starters

On December 16 at 00:52 UTC, all 39 qualifying San Antonio–Cleveland lines still used recent rotations. A separate read of the [NBA daily lineup](https://stats.nba.com/js/data/leaders/00_daily_lineups_20261215.json) and both team rosters confirmed starters on 35 of those lines. The original forward run was at 00:27 UTC and the board was built at 00:45 UTC. The old code skipped newer starters while a total was fresh and rejected a changed role once the total expired. The external observation proves availability at the time of the check only. It cannot establish what the worker had received earlier.

During the final hour, a board build can now apply a newer confirmed starter observation from the same registered lineup source. A current injury report is required. The calculation before adding the starter must still reproduce the original point exactly. The player must match one of five verified starters on that team. No bench assignment is inferred. The native board keeps the issue time, injury report time, starter observation time and new projection time separately. Repeated reads for identical teammates share only the current read transaction. Disable just the late update with SPORTS_NBA_ROTATION_STARTERS=0.

## College player identity

Underdog's Darren Buchanan on Saint Peter's at Rutgers matches [Darren Buchanan Jr. on the Rutgers roster](https://scarletknights.com/sports/mens-basketball/roster/2026-27) and ESPN guard 5105402 in game 401926136. This binding checks the specific book ID, position, official ID, full team names, opponent, fixture order, start window and roster freshness. A namesake is a conflict. The six observed lines offered only Over. The match adds no side, letter or stake.

## College forecast refresh

At 01:21 UTC on December 16, 90 of the 95 Clemson at South Carolina offers had a joined forecast. The other five had unchanged quotes with expired confirmations. The latest pass had confirmed 26 lines for later games. A one-slot replay reproduced the ordering issue. An unattempted quote for tomorrow could take the last slot before today's game even when the existing estimate would expire before tip.

Within CBB's existing allocation, the last recheck window (one hour) now prioritizes fresh quotes that need a first estimate or whose previously successful forecast will expire before tip. The game starting first goes first. New quotes precede renewals at the same tip. The usual identity, age, confirmation interval and forecast checks still apply. An unsuccessful or expired forecast does not become visible merely by entering the queue. Set SPORTS_CBB_TIP_REFRESH=0 to restore the prior CBB order.

On December 15 at 23:52 UTC, 93 of 598 fresh CBB offers had an expired underlying forecast. The rotation step processed 274 of 274 eligible offers. Earlier in the pipeline, the CBB worker had spent 46.6 seconds loading history and processed only 21 of 518 due offers. Watch warm_s.cbb and capture_by_sport.cbb in the shadow report, then compare forecast_stale, quote_differs and no_forecast on a newly built board. A price update alone must never extend a forecast.

For CBB in observed mode, the worker can recover the original ordered population keys from existing indexes in one read snapshot. It checks event start, observation and import availability before ranking corrections, including records in archives. The 400-day window, 60,000-row limit, full payload lookup, prior fingerprints, model and forecast expiry are unchanged. Missing indexes or an oversized set use the original scan. SPORTS_CBB_INDEX_READ=0 restores that scan independently. No extra database or index is created.
