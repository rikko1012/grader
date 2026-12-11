# NS-REL-1 — frozen evaluation protocol for the seven hidden new sports (2026-12-11)

Machine-readable source of truth: `gradecore/new_sports_protocol.py` `PROTOCOL_DOC`.
Its canonical-JSON sha256 is **`37e09cd624192514c111fb2217a3e25e028dcc8350c0a983605ce7d9f7c86692`**
(pinned in `gradecore/tests/test_new_sports_policy_1211.py`). This text explains the dict; where they differ, the dict wins.
Frozen before any forward ns-base-1 forecast is scored. Any change is a new protocol id with a new registration.

## Model under evaluation

- `ns-base-1`, ARTIFACT_SHA256 `8f147ea7d17e6074139915681bc37c71be2fa2c45065405c20ded60a39d63681`
  (hashes every behaviour-changing constant, the research.MARKETS stat components and the normalised source of
  `sports/new_sports/forecast.py`). The registering commit must reach main unsquashed, or the model is re-registered.
- Registered by commit `589d903892c2fd04f0b808384a2516d1ab66f061`, committed 2026-12-11T11:47:01Z
  (`git show -s --format=%cI 589d9038`). Only forecasts made at or after that instant count.
- It is a baseline (exposure x shrunk rate, no matchup / lineup / pace / patch terms). Nothing here claims accuracy.
- Settlement: `ns-settle-1`.

## What is scored

- Forecast receipts written by `forecast.capture` (shadow runner `python -m sports.new_sports.shadow`): version and artifact
  sha equal to the above, availability mode `observed`, evidence `prospective`, runner clock `wall`.
  Supplied-clock (rehearsal) receipts and replay output (`retrospective_timing_unverified`) are never scored.
- Exactly ONE capture per (sport, platform, resolved event, resolved player, stat, scope, line, offered side set): the
  capture with the latest `captured_at` among those written at least 10 minutes (600 s) before the event start, with
  `forecast_at <= captured_at`. Chosen from capture fields only (`select_captures` has no outcome argument).
- Forecast status `ok` is scored; any other status is counted as `forecast_refused:<status>`.

## Cohorts

sport x platform x payout variant x stat x scope. Never pooled; each is evaluated and authorised alone.

## Exclusions (each reported with its count)

`void`, `pending`, `rule_unverified` (pending with that reason), `settlement_conflict` (offered sides disagree),
`forecast_refused:<status>`, `baseline_insufficient_history`.

## Primary metrics

- Distribution (`gradecore.distribution_study`): 3-outcome Brier (over / under / push) and log-loss, model vs a
  market-free baseline.
- Baseline `empirical-at-line-1` (not 50/50): the receipt's own rate inputs (the player's last <= 20 usable rows of the exact
  stat known before the forecast; esports = per-series sums over the scoped maps, complete series only). Probabilities are
  add-one over the outcomes possible at the line (push only on a whole line). Fewer than 5 values: excluded and counted.
- Projection (`gradecore.projection_study`): MAE and bias vs the baseline mean. Reported only.
- Intervals: `projection_study.interval`, event-clustered bootstrap, 2000 reps, seed 7, 95%.

## Pass rules (per cohort, all required)

1. At least 300 settled (win / loss / push) selected `ok` offers.
2. At least 60 distinct events among them.
3. Paired per-offer Brier difference (model - baseline): event-clustered 95% CI upper bound below 0.
4. Calibration in the stated >= 57% region (decided chance q = p_side / (p_over + p_under), every offered side of each
   non-push decided offer). Bins [0.57, 0.62), [0.62, 0.67), [0.67, 0.72), [0.72, 1.0]. Requires region n >= 100 (never
   passes vacuously), |pooled observed - pooled mean q| <= 5 points, and for each bin with n >= 30 both
   |observed - mean q| <= 5 points and a 95% event-clustered CI of (observed - mean q) that overlaps [-5, +5] points.
   Bins under 30 are reported, not judged. Pooled and every bin reported with CIs.
5. Over and Under each reported separately. There is NO side-balance requirement.

## Gate wiring

A cohort passes only through a release-evaluation artifact (`ns-release-eval-1`) that names `NS-REL-1` with the sha256
above, is digest-intact, wall-clock, and names exactly one cohort plus `model_version` and `model_artifact_sha256`.
`gradecore/new_sports_policy.py` loads it from `SCOUT_NEWSPORTS_EVAL_ARTIFACT` and re-derives every rule from the artifact's
own counts and metrics; a pass flag alone is never trusted, and one passing cohort never unlocks another. Malformed
artifacts fail closed to withheld. Member visibility remains a separate owner decision.
