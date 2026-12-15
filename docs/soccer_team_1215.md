
# Pregame soccer passes and saves

The private comparison asks whether opponent possession and shot volume improve the existing player and minutes forecasts. The protocol is in [soccer_team_1215.json](../gradecore/soccer_team_1215.json). It was recorded on 15 December 2026 at 05:20:20 UTC before computing challenger predictions.

## What the archived forecasts show

On 13 December, PrizePicks offer 18088401 was an A+ Under 62.5 passes in the Australian A-League. The forecast used five player appearances, projected 56.7 and assigned 72.09% to the under. The player made 79 passes. The history had no direct measure of the ball his side would have in that matchup. The archived evidence cannot establish which missing feature would have corrected that individual forecast.

Choose the earliest pregame forecast per event, player, stat, book and period before looking at its grade or result. Exclude explicitly marked alternate payouts, non-regulation rules, pushes and unreviewed results. The older records lack an explicit settlement scope and sometimes lack variant metadata. Including those legacy records, the A+ results were as follows.

| Market | Events | Wins / decisions | Mean predicted chance | Observed win rate | Mean absolute error |
|---|---:|---:|---:|---:|---:|
| Passes attempted | 81 | 63 / 112 | 79.21% | 56.25% | 13.62 passes |
| Saves | 43 | 20 / 44 | 78.57% | 45.45% | 2.29 saves |

Restricting to records with explicit regulation settlement leaves only 10 wins from 19 pass decisions and 1 from 4 saves. These are descriptive results from the published model. Offers in the same match share an outcome environment. Neither sample measures the new comparison.

## Pregame input availability

Across 37 saved board snapshots on 13–14 December, take the first fresh standard or balanced quote per native offer and exact published revision. The available fixtures were English, Italian, Spanish, French and German league games. One-sided rows are included in coverage only. The earlier Australian example is outside this snapshot cohort.

| Evidence | Passes attempted | Saves |
|---|---:|---:|
| Offers | 118 | 89 |
| Both sides offered | 118 | 38 |
| Scheduled match with both club IDs | 118 | 89 |
| Prior opponent name on a game | 107 | 89 |
| Minutes displayed | 106 | 87 |
| Matching stat and minutes at original issue | 106 | 73 |
| Matching stat and minutes by saved snapshot | 106 | 81 |
| Previous game between these two clubs among supported pairs | 0 | 0 |
| Shots on target form displayed for at least one club | 105 | 85 |
| Fresh exchange market displayed | 89 | 69 |
| Possession available in forecast or research | 0 | 0 |
| Saved pregame starter status for the player | 0 | 0 |
| Published forecast with context used | 0 | 0 |

Pair counts use the existing trials' three-game and 90-minute support rule on the dated canonical histories. Each row had to be known and observed by the designated time. These are possible inputs. The old minutes worker was registered later. Its rematch adjustment requires both clubs to have met, so it could add no opponent information on this set. A market or team form label on a board does not prove the underlying fixture, complete odds or identity records are available. The Australian example and these board snapshots cannot be scored retrospectively as this trial.

## What changes privately

The existing confirmed-final reader now keeps regulation club totals and played IDs separately in a size-limited database. A saved Tottenham–Hull report for ESPN 401879205 yielded 20.4% and 79.6% possession, 170 and 682 passes, five and six shots on target, and 16 players used per club. That report is a parser check. No part of it can enter a prediction for that match. Corrections keep their actual receipt time. This reuses existing requests.

For passes, each side contributes a possession fraction and a pass rate at that fraction. The model combines own play with the opponent's historical allowance, then applies the player's minute-adjusted share. For saves it averages the keeper's club's shots on target faced and the opposing team's shots on target generated. It estimates the player's save share only on complete 90-minute appearances. Existing football-data fixtures can supply a shot count when the exact league, final score, teams, kickoff and dated player association still agree. Passes require the new team totals to accumulate.

The comparison verifies both club IDs, the player's dated club assignment and the scheduled canonical fixture at the pregame cutoff. An explicit pregame eleven on both teams can change the player's minute distribution. Full three-way exchange prices with valid IDs, clocks and spreads are saved for separate analysis. No price multiplier is assumed. Each receipt marks whether a newer input arrived after the control forecast. The worker records abstentions for missing evidence and freezes the first comparison per offer. Single-sided forecasts stay in their existing point-only journal.

For an isolated rollback set SCOUT_SOCCER_TEAM_TRIAL=0. The private comparison uses the existing opportunity and settled feedback switches. It also respects the linked-minutes switch for saves. Disabling the confirmed-final reread stops new team captures. The worker reports input coverage under team_pressure. No change to live grades, player prices, stakes or settlement is authorized by this trial.

## Reproduction and evaluation

Run the following from the repository root with the directory containing the original archived boards, PG05C soccer histories and earliest review extract.

    python -m sports.research.soccer_team_1215 <evidence-directory>
    python -m pytest -q sports/tests/test_soccer_team_1215.py

In deterministic fixtures, changing only the opponent history moved expected passes from 50 to 40 and saves from 3 to 4.2. Those checks establish sensitivity. Future pregame receipts and independently graded outcomes are required to measure accuracy. Compare against both controls at the same offer revision, report coverage and abstentions, separate later inputs, and group uncertainty by fixture. Do not promote this trial based on historical replay.
