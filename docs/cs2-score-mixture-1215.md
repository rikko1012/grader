# CS2 score mixture, private forward registration

Registered 2026-12-15 at 05:54:12 UTC. Version family **cs2-score-mixture-1**.
This is a new prospective trial in PG-04. The 05:41 input review, earlier
boards, N0 transition, and any retrospective feasibility replay are excluded
from forward scoring. No fits, model selection on results, changes to member
forecasts, eligibility, recommendations or stakes.

## Question

Does the distribution of a close series, a one-sided series and repeated
overtime improve the live two-map forecast after accounting for the strength
already present in CM-2? An unguided league duration mixture, multiplying by
expected duration, and direct use of a series probability as a map probability
are different hypotheses. Do not consume any other candidate's predictions.

## One arm and a frozen control

Use an exact, concurrently captured live CM-2 control on a standard,
two-sided PP or UD offer for kills or headshots on Maps 1–2 in a confirmed
HLTV best of three. Preserve the original price, line, event, player, team,
opponent, start, publication version, model and table fingerprints. Require
the live forecast's complete-model kill mean, Elo pair, spread and fitted
feature replay. Use only the observed individual HS share from that forecast.
Keep AWP, rifle and unknown fields as separate diagnostics. Do not infer a
new role from prose, weight the answer by the prop line, or substitute the
market for the control.

Use a timely, two-outcome **series winner** quote specifically selected for
the same competitors and schedule. Validate original source, query direction,
odds provenance, price normalization and the clock when selected and checked.
Accept Thunderpick only on an exact HLTV match and current event-level Match
Winner with verifiable fixture or event URL identity. Accept Polymarket only
on an exact team and opponent outcome pair, best-of-three title, two-sided
series moneyline and market/event identities. Use source freshness limits
of 1,800 seconds for Thunderpick and 300 seconds for Polymarket. Require
board freshness within 1,800 seconds and all evidence observed by issuance,
strictly before the earlier start. Never round a timestamp forward or infer
that a source updated at the time of retrieval. Abstain on unsupported, stale,
missing, contradictory or ambiguous evidence. Do not borrow map prices.

## Fixed arithmetic

Invert q²(3 − 2q) for map win probability under equal, independent maps. Invert
the exact MR12 race with repeated MR3 overtime for constant round-win chance.
For each regulation or overtime score sum its probability over legal terminal
paths. Truncate only when remaining probability is below 1e-12 per map.
Convolve two maps, including both maps of a sweep, excluding a decider.
Compute exposure X as rounds won times the frozen rr-1 won-round coefficient
plus rounds lost times its lost-round coefficient. Repeat with the team's
CM-2 Elo map probability as reference. Identical objective and arithmetic,
with no stake or role multipliers.

Let K and V denote CM-2's unrounded kill mean and variance. Set r = K/E[X_ref].
For each terminal score use mean rX and conditional variance
(V − r² Var[X_ref]) X/E[X_ref]. This gives the original first two moments at
the reference probability before integer discretization. Abstain when the
residual variance is nonpositive. Discretize by normal half-point intervals
with endpoint tails at zero and five kills per round. For HS condition on each
integer kill total using the existing beta-binomial concentration and measured
individual share, never exceeding kills. Keep raw over, under, push, mean and
conditional over among decisions. Apply the original kill probability cap for
like-for-like decided comparisons. All constants and code are versioned.

## Evaluation

Use PG-04 collection and outcome-linkage rules. Freeze one paired pregame
observation per native offer and original scheduled event, with no
post-start reconstruction. Report offers, abstention reasons, events, player
counts, completed and unresolved matches, pushes and voids. Compare
conditional over probabilities on decided lines using paired log loss and
Brier, plus calibration by direction and probability, push mass and mean
absolute error, with uncertainty clustered by match. Report kills and HS
separately, then by role, price source and favourite or underdog. Keep each
control and candidate version separate. A smoke test or a small retrospective
sample cannot establish improvement. No automatic promotion.
