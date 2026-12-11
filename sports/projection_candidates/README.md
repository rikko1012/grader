# Soccer and tennis projection replacements — candidate stage

These modules implement missing mechanisms identified in the grading audit. They
are not imported by member boards, grade policy, Auto-build or settlement. Passing
their mechanism tests does not establish predictive improvement.

## Soccer

`soccer.fit` learns separate minutes and per-minute count models from one exact
market/period population. Pregame feature columns are explicit and fully observed;
missing lineup/role/opponent data cannot silently become zero. Fit features may
include prior minutes, confirmed starting status, possession and opponent allowance,
but only with their pregame availability evidence. Actual match minutes are a
training target/exposure, never supplied as a future forecast feature.

The prediction samples the learned playing-time residual distribution and count
dispersion. The artifact is hashed; changing it invalidates prediction. It remains
conditional on participation, so DNP rules are not inferred from a low minute estimate.

Still required: build the dated feature dataset, select hyperparameters on earlier
games, score untouched real offers, and validate publication/settlement rules.

## Tennis

`tennis.simulate` models individual points and the resulting service opportunities,
breaks, games, sets, aces and double faults jointly. Each player's service-point
win chance must already reflect the opponent's return quality. Best-of format,
tiebreak game threshold and final-set target are mandatory. An unknown first
server is a mixture. Long unfinished simulations fail instead of truncating scores.

Still required: collect verified service/return point denominators, fit the matchup
rates with surface/format context, and test real offered lines. The existing
theScore research percentages are not verified service-point counts and must not
be substituted. Retirement settlement and participation modeling are separate.

## Promotion

Use the shared `gradecore` evidence and grading contracts. Neither module issues
letters or stakes. Register the final frozen artifacts and test window before
scoring, report projection errors separately from probability/payout results,
and preserve coverage and original forecast receipts. No automatic promotion is
authorized by successful data collection or a passing unit test.
