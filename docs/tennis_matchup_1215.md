# Tennis matchup trials, December 15

## Why Cazaux received 94.56%

The December 13 PrizePicks games-won offer was issued at 2026-12-12 22:55:31 UTC. Its scheduled start was 2026-12-13 14:00:00 UTC. All six available Challenger results for Arthur Cazaux were 12 games won. The existing full-match model gave those six results the weight of six matches and added one match spread uniformly over 0 through 20 games.

* Under 12.5 had probability (6 + 13/21) / 7 = 139/147, or 94.56%.
* Every bit of the 5.44% over probability came from the prior. The mean was (72 + 10) / 7 = 11.714.
* The player-only fit used neither Monday's results nor serve and return performance. The scheduled event identified both players. The model did not measure how likely Monday was to extend a set or a match.

The incident report records 18 games. The saved pregame export used here had no review for the offer. It is excluded from all outcome summaries. No retrospective probability is assigned to either challenger. At the original cutoff the saved archives contained the following inputs.

| Player | Completed first sets | Reconciled point matches | Service points won | Return points won |
| --- | ---: | ---: | ---: | ---: |
| Arthur Cazaux | 6 | 6 | 201/273 | 164/321 |
| Monday | 9 | 8 | 432/658 | 197/613 |

The court calendar was collected after the original lock. It cannot establish a court for that pregame decision.

## Existing evidence

On 37,167 exported observations, take the first pregame record per event, player, stat, period and book. Then require an internally reviewed decision, known after the scheduled start, with a recoverable finite-score histogram and a consistent non-push actual. This pools earlier model versions and both platforms for diagnosis. Related markets in one match share an outcome, and book settlement is unverified.

| Earlier control | Decisions | Matches | Mean estimated chance | Wins | Observed |
| --- | ---: | ---: | ---: | ---: | ---: |
| All qualifying A+ | 1,075 | 519 | 81.45% | 660 | 61.40% |
| A+ with no historical result on the opposite side | 126 | 93 | 93.32% | 87 | 69.05% |
| A+ full-match games won | 19 | 19 | 79.54% | 9 | 47.37% |

The two subsets overlap. Just two reviewed full-match games-won A+ decisions had this specific lack of opposite-side support. Both won. These counts diagnose overconfidence across markets and cannot validate a games-won rule by themselves. The diagnostic reconstructs historical over, under and push counts from raw masses, including the exact prior mass on each side. A zero opposite count is a reason to check supporting evidence before featuring a forecast. A verified identity by itself does not establish a validated matchup estimate.

The previous same-court trial frequently skipped offers for missing surfaces. The saved s425 worker report showed 105 new such skips. The separate all-court trial does produce forecasts. Report s454 showed 332 eligible quotes, 105 previously processed, 14 new forecasts and 213 queued. Reports are snapshots and may describe the same worker pass.

The four saved canonical extracts had the following valid player-match inputs at the Cazaux cutoff. These are record counts before matching a target or applying the per-player 40-result window. They do not measure live offer coverage.

| Competition | First sets | Complete point records | Players with first sets | Players with point records |
| --- | ---: | ---: | ---: | ---: |
| ATP Challenger | 6,922 | 6,206 | 1,150 | 1,122 |
| WTA 125 | 1,744 | 1,548 | 431 | 410 |
| ATP | 1,672 | 0 | 293 | 0 |
| WTA | 3,730 | 0 | 621 | 0 |

Reproduce those control and input summaries with `python -m sports.research.tennis_matchup_1215 CAPTURE_DIRECTORY`. The reader expects `exp-pairs-tennis/*.json.gz`, `why-tennis-2026-12-13.gz` and the four `PG05C-tennis-*.jsonl.gz` extracts. It never calls a challenger or retrieves data.

## Registered experiment

[The protocol](../gradecore/tennis_matchup_1215.json) was recorded at 2026-12-15 05:01:00 UTC before generating candidate outputs. Separate versions preserve both alternatives and the older trials. The only writer is the private post-publication worker. Native forecasts, grades, stakes and receipts remain unchanged.

* **Set scores.** For all four competitions, reverse the opponent's observed first-set scores and combine them with the player's. Use a half-count on each of 14 legal ordered scores. Integrate over uncertainty by enumerating all 1,470 legal completed match paths, updating the score counts along each path. Using a common score distribution across sets is an assumption to test.
* **Service points.** Challenger and WTA 125 only. Match service and return counts by event, player and source. Reconcile total points won. Draw weights for entire past matches to preserve their serve and return dependence, then draw both matchup service rates. Each of 8,192 paths uses advantage-game hold probabilities, a random first server, service order through set boundaries and a seven-point win-by-two tiebreak. A direct meeting enters the sample once. Estimates remain conditional on completion and do not account for retirement risk.

Both alternatives require evidence on both players. Use the same surface when both players have verified matching history. Otherwise report the reason and use all available surfaces within the tour. The bundled 2026 evidence has 290 venue-week rows with source hashes, collection times and exact tournament IDs for checked aliases. It includes the [Challenger results calendar](https://www.protennislive.com/posting/ramr/finals_challengers.pdf), the [December calendar](https://www.workbenchsteve.com/protennis/calendar/december/) and individual WTA tournament pages such as [Limoges](https://www.wtatennis.com/tournaments/1072/limoges-125/2026). The December calendar is a secondary source. No facts are inferred outside a listed week. Conflicting sources, ambiguous matches and facts known too late cannot establish a court.

The worker requires fresh two-sided regular quotes observed after registration, verified ordinary best-of-three singles and the original baseline at that revision. It rechecks names, both participant IDs, event, competition, period, current schedule and baseline schedule. Model inputs stop at the native issue time. A later quote refresh cannot import later history. Separate first observations, including abstentions, are sealed before the earlier start or the five-minute quote expiry. The current native review can resolve both arms. Set two, fantasy scores, doubles, majors and alternate match formats are outside this experiment.

Set `SCOUT_TENNIS_MATCHUP=0` to stop both new comparisons. The broader private-trial flags also apply. Monitor `tennis_matchup` for eligible quotes per arm, repeats, queue size, missing inputs, changed fixtures and errors. Counts of prepared rows can exceed the number sealed if a quote expires. No automatic promotion is permitted. Assess live evidence separately by arm, platform, version, market and period, with event-clustered uncertainty and timing checks.

A synthetic benchmark with 340 two-sided quotes across 34 events and 5,474 canonical records sealed 680 distinct comparisons in five passes, each under 0.6 seconds on the test machine. It exercises local scheduling and deduplication only. Future live coverage, settlement quality and forecast accuracy remain unmeasured.
