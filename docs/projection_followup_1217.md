# December 17 projection follow-up

## What changes for members

CS2 ranking requires a valid player rating and exactly four valid teammate ratings. An expanded roster, blank slot or invalid rating leaves the hierarchy unknown with a neutral role adjustment. The explicit in-game leader path is unchanged. Board logs can retain both rosters if their match identity agrees. These observations are recorded separately and the logging step cannot change the answer.

Changing the grader source changes its model identifier. Look for new CS2 grades before checking Auto-build availability. Saved picks retain their original version. Reverting the grader change triggers the same cache refresh in reverse.

## What runs alongside the current models

All the following work happens off the member request path. No additional stake, probability, letter or slip recommendation comes from these trials.

* For WNBA and CBB, the rate and opportunity model uses rotation, starter and bench histories, attempts, rebounds, passing production and other observed box-score inputs. NHL uses shot volume, ice time, power-play deployment and a separate starting-goalie path. CFB covers pass attempts, completions and rush attempts. MLB covers hits, hits allowed and pitcher strikeouts, conditional on starting. The fitted weights are fixed by hash. Five prior observations and a full-day lag are required. A future start is a condition, never a statement of a confirmed lineup.
* The VAL and CoD counts trials use their own training populations by game. VAL covers kills and deaths. CoD covers deaths and assists. Do not extend this artifact to CoD kills.
* Soccer uses observed expected goals for goals, expected assists for assists and shot volume for shots on target. The pass comparison requires verified earlier weekly blocks of two-sided standard PrizePicks offers. Its first complete block starts December 18 UTC. The earliest possible fit is December 25 UTC if earlier data qualifies. A missing earlier block is recorded explicitly. A one-sided quote keeps a separate point forecast only.

## Operating checks

Review the new sports worker log for history_trial and counts_trial. The extra steps yield to collecting live data and settling previous offers, and skip when their time or memory budget is exhausted. For soccer, check paired and single-offer observations separately. An empty candidate column can contain a recorded reason. Inspect the model version, quote identity, original timestamp and cutoff before scoring any row.

Set SCOUT_RATE_SHAPE or SCOUT_NS_COUNTS_TRIAL to 0 to pause the respective worker step. Individual switches use SCOUT_RATE_SHAPE_ or SCOUT_NS_COUNTS_ plus the uppercase sport key. SCOUT_SOCCER_PRECISION_1217=0 restores the earlier soccer observers. SCOUT_SOCCER_PRECISION_CHANCES and SCOUT_SOCCER_PRECISION_PASSES select the subgroups. Disabling a trial preserves existing observations and results.

## Reproduction and interpretation

The numeric rate artifact reproduced 72,446 historical estimates across 27 stat and sport pairs. CBB, CFB and NHL use the fixed input snapshot from December 12 at noon UTC. WNBA and MLB are event-ordered historical checks with subsequently available facts. These comparisons check calculation consistency. For future release decisions use paired pregame records on the same offered line, count unique events, report missing and cancelled records, and measure direction, projection error and calibration separately. A return calculation requires the actual entry payout.
