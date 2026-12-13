# PG-05C • Sport time, format and opportunity

Registered 2026-12-13 UTC. Development only. Tennis overconfidence and the December 13 short-set final are already known. Exclude that event from forward scoring. No release, level changes, billing changes or recalibration on the test set.

## Tennis

Keep true single-match, pre-start player and opponent identity, same competition, verified surface and rules known at capture, no walkovers, doubles, unverified formats or guessed point counts. Refuse incomplete matches and retain the exclusion. Use the existing ridge-10 tennis-point-matchup-1 service/return logistic fit, before each forecast day, on the latest 180 days of verified observations. Both players need a resolved opponent pairing and prior service counts. Up to 128 players use the original design matrix. Require explicit artifact versions for other solvers. Check ace and fault share against opportunities, separately report missing serve denominators, missing player participation and format coverage. No cross-event leakage. Simulate all supported full-match count markets in the same 4,096 match paths using the first 32 bits of the SHA256 of the event identity for a fixed seed, random initial server unless confirmed, with no incompletes. Standard singles and verified first-to-four, best-of-five, no-ad singles are separate cohorts. Any use of match outcomes, current ranking, realized players, rosters, match length or current surface to reconstruct earlier inputs makes an analysis ineligible for forward use.

## Soccer

Evaluate count per minute and a separate minute distribution using the existing soccer candidate on dated training days only. Restrict to prior observed minutes and lineup status confirmed by the forecast time. Add opposition opportunity and possession separately if the provenance exists. Explicit missing exposure or expected status is an exclusion. Keep outcomes per 90 separate from the match count. Each player-stat sample must be from the same scope, competition, provider and settlement basis with its own order and coverage report. Do not turn absences, missing rows or extra-time gaps into zeroes.

## Measurement

Use the same matched tests as PG-04, loss and Brier score changes, calibration and MAE with event clusters. Keep pushes and voids distinct. Include the full offered denominator. Do not count selection gains from reduced coverage. Compare book and projection where dated and compatible. Actual ROI requires observed entry terms and results. Require the existing validation and independent future confirmation for every sport, model, stat, provider and rule. A lack of sufficient verified inputs is itself a measured outcome.
