# Best-of-three tennis consistency audit

Fixed December 15, 2026 at 06:51 UTC. This is an offline diagnostic prompted by an observed discrepancy in the December 15 board. It uses no results and tests no predictive improvement. There is no new collector, promotion test, grade, stake or decision threshold.

## Exact control

Use one saved member board and one independently retrieved raw expansion board. Retain only still-pregame singles events at the two lower tour levels with an explicit best-of-three native forecast. Require the canonical event, both canonical players, the same provider fixture and UTC start, full match scope, exact provider revision, native model and forecast ID, label, line, both offered sides and each side's actual multiplier. On these feeds the applicable offers are two balanced Underdog Sets Won lines at 0.5 and one balanced Underdog Sets Played line at 2.5. A complete match going over 2.5 sets requires a third set. An individual over 0.5 wins at least one set. Abstain for a missing, duplicate, stale, ambiguous, unpriced or one-sided member. No joining on names alone.

Keep member and source observation times separate. Recompute the quote revision from the captured raw terms. A later pregame observation of the same revision only corroborates the earlier published offer. Never timestamp it as an earlier observation or use it to fit a forecast. Require an actual common quote snapshot per source. Reject any observation after the declared audit cutoff or after the scheduled lock.

## Sealed simulator comparisons

Use the complete native production workload export, checking every prediction digest, sequence, identity and pregame clock before use. Ignore any attached results. Bind to the exact native FORECAST, including both probabilities, point estimate and made-at, on each leg. Keep set and service arms separate. Require all three simulator forecasts to be sealed pregame with identical fixture, player order, model version, history hash, court and conditions. Require source quote validity intervals to overlap. Report different input cutoffs separately. An unmatched journal entry, an unsupported control or an incomplete arm contributes only a reason. Do not backfill a newly simulated result into a historical comparison.

## Independent identities

For completed matches let A and B denote chances that each player wins at least one set, and D the chance of a third set. The exact condition is A + B = 1 + D. Player mean sets must sum to the total mean of 2 + D. The four possible match score probabilities, in player order, are 1 - B, mean_A - A - (1 - B), 1 - A and mean_B - B - (1 - A) for 2-0, 2-1, 0-2 and 1-2. All must be nonnegative. Report the signed residuals for every checked event. Respect six-decimal storage rounding on simulator means. Use a numerical tolerance of 1e-9 elsewhere.

Independently integrate the first two and, if needed, third set winners under the registered set model. The 14 legal first-set scores each have mass 0.5 before historical counts. Aggregating these scores by winning player gives a two-color urn with 3.5 prior mass per side. Check against its closed-form four match scores without calling the simulator's path enumerator. Validate service draws independently by counting legal completed scores and comparing their empirical marginals. These checks show mathematical compatibility only.
