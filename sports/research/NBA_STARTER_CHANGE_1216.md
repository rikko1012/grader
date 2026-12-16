# NBA late lineup corrections

## Scope

Only NBA points, assists, rebounds and made threes from the existing starter overlay are eligible. This corrects a point estimate. It does not train a model, recalculate a probability, infer bench minutes, or modify a historical receipt.

A rehearsal with Portland–Denver event 401910116 used a frozen 2,251-row board and two actual later pregame lineup captures. The earlier raw official five was unavailable. The replay reconstructs that earlier five as a fixture, so this is an integration check and cannot establish exactly when a production collector saw the substitution. In the replay only the two Cissoko projections returned to their native estimates. The points quote still had no side and the rebound hold remained. The already moved 7.5 line is a different quote.

## Data path

1. The existing pregame news job compares complete official fives bound to the same game, scheduled tip and teams. An incoming player needs a newer source time. Missing players on a partial sheet, a missing team, conflicting identifiers and a mere repeat read cannot establish a change.
2. Once the observations commit, the job atomically publishes only the affected identities and observation timestamps under the model directory in nba-starter-changes.json. The cache holds at most 128 entries and 32 KiB. Each notice expires at the scheduled start. No archive read occurs in a member request.
3. A fresh board build checks previously confirmed starters as well as newly confirmed starters. Between builds the explicit NBA primary read includes the compact correction. Its conditional response changes even if the board file stays the same. Both the grader and Classic apply the same correction to direct, shared and linked rows on the next successful board read. A prior confirmation can be superseded, a later reconfirmation survives.
4. Only an exact two-way forecast and original quote can supply the native point. If the source cannot be proven, suppress that point. Preserve existing holds and suppress a conflicting recommendation. The changed read revision causes the card, Stats tab and an old slip to recheck the line.
5. If a platform disappears while a notice arrives, the hub retains the previous board and applies just the relevant corrections. It retains compact changes through tip across temporary publication failures. An outage of the primary itself can delay a new notice. The card labels the time of the starter estimate.

## Checks and rollback

Check active_swaps and swap_errors on the pregame job, the web and sports versions, the next NBA primary read and matching card. Check both a new starter and a removed starter at the same line. Compare original and displayed points on held rows. Confirm other games are unchanged and no new side appears on a held quote. Run the NBA starter, wire, swaps, web, card and Classic tests plus both member load checks.

Revert this release as a unit to restore the preceding behavior. The publisher and readers are optional with mismatched deployment times. No database migration, new credential or manual cache deletion is required. The existing SPORTS_NBA_ROTATION=0 switch suppresses all NBA rotation overlays on new board builds if a wider rollback is needed.
