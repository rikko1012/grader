# CFB passing workload form, December 17

The worker can augment an ungraded full-game passing yards or passing plus rushing yards result with a separately identified `cfb-usage-form-1` point. It uses prior recorded pass attempts, completions, efficiency, changes in workload and team continuity. The combined market also uses rush attempts and rush yards from those exact games. It has no target-game snaps, lineup, future role, forecast side, odds or betting line as model inputs. The ESPN record does not supply official starter or target counts for this sample. These are conditional research estimates based on recorded appearances.

The unmodified `history-p1` remains in the worker log. Existing comparison jobs use the same baseline as before. The second point is private until the web service verifies the exact player, event, quote, edition, period, prior and receipt. The member payload preserves that prior in `point_estimate.reference`. Either field can be reviewed alongside `model`, `version`, `as_of` and `input_digest`. Neither produces a pick, a probability, a grade, units or slip eligibility. The existing moved-quote check still runs first.

## Evidence

The feature builder and numerical fit were frozen before measuring Nov 1 through Dec 11. The training target range began Aug 1 and ended before Nov 1 UTC. Both sets reconstruct completed games from Dec 12, noon UTC, using the latest correction available by that freeze. Each prediction uses the exact same three to twenty prior full-game results as P1, with at least a 24-hour gap. Older history was collected retrospectively. These are event-order development results and do not establish performance on offers members saw.

Each event carries equal weight in the primary mean absolute error (MAE). The change interval resamples complete events 4,000 times with replacement. Negative change is favorable. A candidate abstention retains the P1 error. Intervals are per market, without a multiple-testing correction.

| Stat | Player games | Events | P1 MAE | Usage MAE | Change interval, 95% | Decision |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Passing + rushing yards | 578 | 284 | 75.93 | 72.52 | −5.79 to −1.05 | Eligible for form only |
| Passing yards | 640 | 284 | 69.07 | 67.36 | −3.76 to +0.38 | Eligible for form only, small uncertain gain |
| Rushing yards | 2,585 | 284 | 23.17 | 23.13 | −0.32 to +0.23 | Keep P1 |
| Receptions | 3,434 | 284 | 1.27 | 1.33 | +0.04 to +0.07 | Keep P1 |
| Receiving yards | 3,434 | 284 | 20.73 | 21.17 | +0.21 to +0.68 | Keep P1 |
| Rushing + receiving yards | 894 | 279 | 36.43 | 37.25 | −0.07 to +1.77 | Keep P1 |

The predeclared form test required at least 100 complete held-out observations across 60 events, at least 1% event-weighted MAE reduction, no increase in unweighted MAE or RMSE, and at most a 2% MAE increase on prior high-volume players. It does not alter any release gate for member grades. The two selected markets had zero abstentions. On QBs averaging at least 20 attempts in the prior three matching games, passing yards MAE fell from 67.05 to 65.64 in 451 rows, and passing plus rushing yards from 71.24 to 69.33 in 438. Unweighted RMSE changed from 89.06 to 87.06 and from 95.89 to 92.05 respectively. As an additional diagnostic, the existing box-exposure-1 formula reconstructed using the last prior team tag scored 68.56 and 75.76 event-weighted MAE respectively.

Only four games in the entire source began after the source freeze. For these four, no revision received after noon Dec 12 was used as an input. Passing yards event-weighted MAE worsened from 101.43 to 102.18 in ten rows, and passing plus rushing from 97.69 to 99.52 in eight rows. The new fit was built Dec 17. These four games test input availability retrospectively and cannot establish live accuracy. No ROI, side win rate or sportsbook edge was measured.

The Dec 17 board at 15:22 UTC had 37 passing and 15 combined full-game form offers. All 44 with source player IDs reproduced the exact prior and the locked challenger numerically, including source revision and time checks. Eight had provider-only IDs in the exported member view, so no identity was guessed. This board preceded the fit. The worker requires a fresh post-fit build and independent player and match proof. No historical receipts were created. Half and quarter props are unchanged because this database has only full-game boxes.

## Operation and rollback

The optional pass runs after ordinary research logs have had priority. It retains references to at most 512 existing personal boxes, considers at most 96 rows, spends up to 0.2 seconds within the original deadline and checks available bytes. It creates no new database, model worker or network dependency. Insufficient time or failed evidence leaves P1 intact.

Set `SCOUT_CFB_USAGE_FORM=0` on the web service to show the original form. Set it on the sports worker to stop issuing the extra receipt. Each market also has its own switch, `SCOUT_CFB_USAGE_PASS_YDS` and `SCOUT_CFB_USAGE_PASS_RUSH_YDS`. All three default to 1. Existing identity restrictions and `SCOUT_CFB_PRICE_FORM` remain in force.

The frozen two-market weights include the broader fit hash, source and training hashes, dates and protocol. The GitHub history snapshot is `0276502350ef8ba72da65da679d6e3b795affba053431aa8e5c13a11e958dc06`. The selected fit SHA-256 is `02045dfe6470a7de9bec527b924174f9fe3febf9bad9637debbe3aefe4b1f312`. Keep the feature file and JSON together. Source or weight drift rejects the optional fit, preserving original form.
