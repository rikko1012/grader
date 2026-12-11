# NS-REL-3 — frozen evaluation protocol for the seven hidden new sports (2026-12-11)

Machine-readable source of truth: `gradecore/new_sports_protocol.py` `PROTOCOL_DOC`.
Its canonical-JSON sha256 is **`8d2f978e09d34958758b0b5ee18862e8e78d0d103a0c2ab38e8da2ad9442594d`**
(pinned in `gradecore/tests/test_new_sports_policy_1211.py`). This text explains the dict; where they differ, the dict wins.
Frozen before any forward ns-base-3 forecast is scored. Any change is a new protocol id with a new registration.
Supersedes NS-REL-2 (sha `3a5f8b70f7df7e0a7615cc2b165071f3057bb062d9030dbb3c195573208a52b3`, ns-base-2), replaced before anything was scored; no artifact naming
NS-REL-2 (or NS-REL-1) is accepted.

## Model under evaluation

- `ns-base-3`, ARTIFACT_SHA256 `e0ca1d26d4b51d2a3457fb06603e9016087d891eb5fe7c13cd9520e856c7de63`
  (hashes every behaviour-changing constant, the research.MARKETS stat components and the normalised source of
  `sports/new_sports/forecast.py`). The registering commit must reach main unsquashed, or the model is re-registered.
- Registered by commit `77fc5975edff8b011bac4b118815523754179c78`, committed 2026-12-11T14:02:38Z
  (`git show -s --format=%cI 77fc5975`). Only forecasts made at or after that instant count.
- The one change from ns-base-2: `population_rows` reads the live history store plus its sealed archive segments
  (`sports/new_sports/source_archive.py`, ns-src-archive-1) and ranks over the union with the unchanged SQL. With nothing
  archived it is numerically identical to ns-base-2 (golden: `sports/tests/test_new_sports_forecast_ns3_1211.py`).
- Supersedes `ns-base-2` (`1c9dae34…`, registered by 43fc7949), never scored: its receipts keep their own version and
  are excluded as `other_model`, never relabelled. (ns-base-1 `8f147ea7…` likewise.)
- It is a baseline (exposure x shrunk rate, no matchup / lineup / pace / patch terms). Nothing here claims accuracy.
- Settlement: `ns-settle-1`.

## What is scored

- Forecast receipts written by `forecast.capture` (shadow runner `python -m sports.new_sports.shadow`): version and artifact
  sha equal to the above, availability mode `observed`, evidence `prospective`, runner clock `wall`.
  Supplied-clock (rehearsal) receipts and replay output (`retrospective_timing_unverified`) are never scored.
- Exactly ONE capture per (sport, platform, resolved event, resolved player, stat, scope, line, offered side set): the
  capture with the latest `captured_at` among those written at least 10 minutes (600 s) before the event start, with
  `forecast_at <= captured_at`. Chosen from capture fields only (`select_captures` has no outcome argument).
- Quote freshness is per offer, not per snapshot: `forecast_at - quote_known_at` must be within [0, 1800 s] (exactly
  1800 s is fresh) and `quote.fresh` true. Stale or unknown-age captures are excluded before selection and counted as
  `stale_quote` / `quote_age_unknown`.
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

A cohort passes only through a release-evaluation artifact (`ns-release-eval-1`) that names `NS-REL-3` with the sha256
above, is digest-intact, wall-clock, and names exactly one cohort plus `model_version` and `model_artifact_sha256`.
`gradecore/new_sports_policy.py` loads it from `SCOUT_NEWSPORTS_EVAL_ARTIFACT` and re-derives every rule from the artifact's
own counts and metrics; a pass flag alone is never trusted, and one passing cohort never unlocks another. Malformed
artifacts fail closed to withheld. Member visibility remains a separate owner decision.
