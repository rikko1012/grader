# PG-05C lineup observation

## What changed on December 13

A scheduled match's base ESPN summary can be rechecked six hours after a successful read. That works for background metadata but can miss starting elevens. Match 401884706 was scheduled for 14:30 UTC. At 13:53:40 UTC its ESPN summary listed 11 starters and 9 substitutes for each side. The unmodified six-league history copy yielded only 55 players from two matches with a listed status observed at least 30 minutes before kickoff and a subsequently recorded 1 to 90 minutes of playing time. This is an availability count. A player with few observed matches has no inferred lineup history.

## Collection contract

* Keep every existing score, roster, settlement, graded source and research phase first. Use the same worker, absolute deadline, source holds, isolated storage budget and signed-off provider. At most two extra single-attempt requests with a four-second timeout each, in an eleven-second window. Skip with fewer than five seconds left. The main and research phases have separate request caps. Report lineup requests, attempts answered, lineups complete and records submitted separately.
* Check offered matches first. Also observe scheduled matches from the six competitions with verified minutes during history backfill. Check between 65 minutes and 45 seconds to kickoff. A match with an ordinary summary read in the last ten minutes waits. At most three dedicated attempts per match in the journal, separated by ten minutes, and at most one successful final check inside 15 minutes to start. Respect source holds and stop the phase on provider errors. No request on a member page.
* Require an exact competition, ESPN fixture and game, both teams, unchanged kickoff and pre-match state. Require two complete, non-overlapping unique elevens. A source-listed substitute is not an inferred nonparticipant. A missing starter flag is unknown. The timestamp is the response observation, never the time the lineup may have been announced.
* Persist only role and starter facts in the existing context stream. No raw pages, no roster replacements or touches to the final-result timers. Only the time and state journal expires. Context rows retain the same provenance. The extra evidence is research-only. No change to eligibility, stakes, letters, projections, calibration or rules. The PG-05C protocol still requires availability and matched comparisons before a candidate could be considered.
* Disable with SCOUT_SOCCER_LINEUPS_1213=0. The master research and worker shutdown controls also apply. The existing context records remain readable after rollback. In the sports status report look under the soccer history job's sources.lineups. A zero due count differs from a rate limit, storage refusal, invalid lineup, or exhausted time budget.

## Checks

The targeted tests reproduce the missed six-hour window with a fixed clock. One runs the actual history job against an isolated database with the main scoreboard queue exhausted. The saved match catalog, player list and summary timers are compared before and after. Replaying the December 13 German fixture produced 22 explicit starters, 18 substitutes and 40 roles. It is a collection check only. It cannot establish a prediction gain.
