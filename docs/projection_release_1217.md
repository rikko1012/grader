# Projection release · December 17

## What changes for members

- NHL shots on goal, goals and assists and CBB assists, rebounds, rebounds + assists and threes can show a workload projection on a verified full-game offer. The source, player, team, event, period, sides, time of issue and history must agree. The original forecast and pregame prices remain on record. Previously released points and combination estimates keep their own paths.
- CFB passing and passing + rushing have a separate form estimate on eligible QB offers. The worker preserves the original history estimate. None of these point estimates confers a letter, probability or automatic eligibility.
- The CS2 lineup check looks at the actual five-player lineup and the four teammates of the player in question. All existing chance limits stay in place. A hold cannot disappear because a member compares a second line. The shared payout check rejects single-direction PrizePicks offers as evidence of a standard two-pick price.
- The soccer adapter combines verified fixture and player identities. The position fix requires the FIFA midfielder code, the same position identifier on the player and the appearance, and matching team IDs. This creates a new input revision and does not alter an archived forecast.
- When a capture queue finishes successfully and a later sport was completely missed owing to the deadline, the private capture worker can rotate the missed sport earlier. Memory, priority and timeout settings are unchanged.

## Measurement and clocks

The last available data were used to choose the release markets. These are development checks. NHL direction counts improved from 340 to 360 on 609 offers in 16 games and CBB from 54 to 60 on 116 in 13 games. The one-per-player-game-stat comparisons are 286 to 301 out of 491 and 41 to 46 out of 94. CBB absolute error is still higher than using the posted line. CFB game-weighted passing error fell from 69.07 to 67.36 yards on the larger archive and increased from 101.43 to 102.18 in the four newer games. Do not turn these numbers into a profitability claim.

The NBA and NFL private worker adds offer-response-1 at the first valid quote. Its paired forecasts use either the observed line and terms alone, or those inputs and the unblended model. No assumed goblin or demon value. Missing multipliers have their own state. Both probabilities exclude push mass. The signed parent row preserves the original push estimate. Only exact offer and raw model identities with both sides, valid source clocks and immutable prior data can qualify.

Each sport, stat and artifact has its own frozen coefficients. Training limits total weight to one per player game and excludes games with conflicting outcomes. The fit uses ridge penalty 100 for the scaled residual and 40 for logistic regression, with at least 100 unique player games and 15 events per fit. The first valid forecast must follow registration in the pinned artifact. The model uses no payout assumptions, no results from future fixtures and no member-grade override. The frozen challenger stays fixed. Regular rolling models keep updating separately.

Private NBA and NFL final stats now get a bounded second read. A later verified component can create a new observation. A recheck holds at most 768 receipts and runs within the normal settlement budget. A read uses the source timestamp and when the correction was actually seen. Multi-page exports fix the upper bound on page one. Training reads only corrections recorded strictly before the UTC cutoff. Earlier forecasts, original results, old grades and tracked receipts remain intact.

Dota reads known first-game start evidence after the final map on a fresh export. Only complete, compatible sources with a matching original receipt can enter the private result set. Unknown start times, incomplete slots, substitutions, inconsistent totals and conflicting clocks continue to be excluded. No later result is assigned an earlier availability date.

## Verification and rollback

Check a newly built board and an actual matching card. Inspect the original offer ID, displayed total, eligibility, unit hold and study version. Confirm a valid quote before lock and confirm a sealed comparison after a final box. Treat slates without an eligible offer separately from a failed worker. Look at correction, offer response, workload and postgame counters. Count pushes and voids separately. Compare only like versions on the same offers, report distinct events and one per player game, and use actual offered payouts for any return calculation.

Set SCOUT_MEMBER_WORKLOAD or SCOUT_MEMBER_WORKLOAD_<SPORT>_<STAT> to 0 to restore original estimates. SCOUT_CFB_USAGE_FORM=0 removes the new QB estimate. SOCCER_UD_MIDFIELD_1217=0 restores the original position intake. SCOUT_NS_RESCUE_ROTATION=0 restores the prior rotation. SCOUT_TRIAL_RESULT_RECHECK=0 pauses future observation writes. SCOUT_OFFER_RESPONSE_NBA=0 or SCOUT_OFFER_RESPONSE_NFL=0 disables the respective private forecasts. These changes do not erase evidence. A full rollback can redeploy the previous verified build c5289b8e. Do not drop or rewrite result tables.
