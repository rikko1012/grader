# NBA and men's CBB expected totals, December 15

## What changes

NBA full-game points, rebounds, assists and made threes use the current nmr-1 minutes and rates calculation. It starts from recent minutes and per-minute rates, incorporates rest and redistributes the opportunity of confirmed absences. The lineup version uses verified pregame starters when available. A recent rotation and a confirmed lineup are separate cases on the card. A missing report never counts as a healthy team.

The forward job reuses the player-game calculation in memory and atomically replaces one bounded file in the model directory. The snapshot must match the stored forecast ID, source revision, both input lists, event and scheduled start, player, full-game stat, exact line, base version, original mean and confirmation clock. The result expires after 30 minutes or at tipoff, whichever comes first. During longer gaps between scheduled jobs, the existing background board build may recalculate the point using a newer report no more than 30 minutes old. It rereads final box scores and availability, checks event teams and starters, and accepts only an exact reproduction of the sealed output, including role and minutes. A different point waits for the next regular forecast. No renewal is allowed if the original link is over 90 minutes old. The check uses read-only connections, a three-second budget and a memory guard. Set SPORTS_NBA_ROTATION_RECHECK=0 to disable the extra check independently. Scope is the two-sided native PrizePicks and Underdog forecasts. The existing same-line and line-read paths can use their own linked forecast's mean. A copied quote never becomes a native quote.

The calibrated probability, conditional push handling and price checks remain in place. The existing NBA rule requires the mean and probability to agree on direction. The new mean can change which rows have a direction. The prior model's explicit holds and Lean restrictions stay binding. The point model supplies no independent letter or stake. The historical forecast, PMF and model inputs are left intact.

CBB full-game points, points + rebounds, points + assists and points + rebounds + assists use the workload point model. It weights starts and bench appearances separately and accounts for games with five fouls when the player's sample supports it. It reads dated, exact revisions in the forecast's history as of the original forecast time. Missing roles, stale or inferred identities and missing revisions keep the default estimate. It runs after line allocation in the background under the snapshot byte and time budgets. The estimate cannot issue a letter, stake or slip, create an unavailable side or overwrite the native forecast used for settlement.

For CBB the card and board flag opposing estimates when the selected side is offered. The badge reads "Models differ". It explains the playing-time projection and the side favored by the probability model. The side, price, chance, hold and eligibility do not change. A one-sided offer never gains its missing side.

To keep all eligible CBB offers within the build budget, group history reads by player and original forecast time during a single pass. Check the 40 most recent records first. If any required revision is missing, repeat the original 500-record lookup at that exact time. Reuse calculations only when the event, player, market, clock, prior and complete set of revisions agree. Discard both caches at the end of the build. The order of offers and the original four-second time limit stay in place.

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
