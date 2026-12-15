# Tennis BO3 market reconciliation v1

Registered design on December 15, 2026 at 06:57 UTC for a separate private forecast comparison. The seven observed mismatches are diagnostic examples only. They informed the design. No outcomes were read. No grades, stakes, model settings, history or release decisions change.

## Scope

Use one complete, scheduled, independently matched two-player singles fixture on the current board. Require exact agreement on book, source event, canonical fixture, tournament, tour, full-match period, best of three, player pair, start time, observation and native issue time. Require both quoted sides, balanced prices and exact current revisions. Limit the trial to standard-format ATP Challenger and WTA 125 singles on the verified Underdog SoloGame path. Include two Sets Won lines, one per participant at 0.5 or 1.5, and one Sets Played 2.5 line. Exclude multiple or missing legs, ambiguous or withdrawn links, changed schedules, retired fixtures, incomplete player samples, stale inputs, promotions and first-set lines. The original model forecasts must exist at the common observation and remain unchanged at capture. Run only after registration, with pregame seals. A single incomplete receipt group is ineligible for comparison.

## Estimator

Reconstruct each player's probability vector for winning zero, one or two sets. For a 0.5 line, the over probability gives mass on one or two, and subtracting it from the mean gives mass on two. For a 1.5 line, the over probability directly gives mass on two. In either case determine the remaining components from the mean and unit total. Reject incompatible or nonfinite inputs. The match total assigns its over probability to three sets and the remainder to two. Check the supplied total mean against this distribution.

Find the probability vector on match scores 2-0, 2-1, 0-2 and 1-2 that minimizes the sum of the three squared Euclidean distances between the corresponding categorical marginals and the three native distributions. This is the Brier projection with one contribution per market. Solve exactly up to floating-point precision by enumerating the fifteen nonempty subsets of scores and retaining the best feasible equality-constrained solution. The marginal map has full column rank. The minimizer is unique. No historical fit, book odds, caps or arbitrary blending determine the projected probabilities.

## Evaluation and limits

This method checks whether the existing per-player information can be reconciled. It does not model serves or opponent effects and cannot establish accuracy gains by construction. The native score and consistency gap remain visible. Compare a complete sealed trio against its own baseline only, grouping by fixture, with valid completed official scores for both players and the same match total. Exclude missing, contradictory, corrected-to-pending, retired, walkover, void or incomplete sets. Use the latest verified native settlement under the existing rules. No settlement inference or backdating. The simulator is a separate hypothesis. This comparison grants no authority to promote or alter release gates.
