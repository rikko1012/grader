# Dota development replay: production fit/serve configuration vs match-end timing (REPLAY-1)

Status: registered 2026-12-03, before any replay fit, projection or score was computed. Evidence class: **development only,
retrospective**. It informs which configuration the next forecast cohort uses. It never authorises member letters, stakes,
slip eligibility or a calibration claim (EVAL_PROTOCOL.md and its amendment A1 decide that, prospectively). The DEV-1 test
window (series started 2026-09-15 to 2026-12-01) has already been scored once (DEV-1); this replay reuses part of it, so it is
not an untouched holdout, and it is labelled as such.

Wording: an interval that includes zero is reported as "no demonstrated incremental value in this tested sample". No accuracy
claim is made beyond what a registered interval shows.

## 1. Data and code (frozen)

- Export `C:/Users/tikic/cs2_scout_ops/logs/dota_grading_1203/export/`, MANIFEST sha256
  `0d55d6d7658e51884f40b9d3682b7c466fd30a00c12fb233a9d1f2908202c77e` (snapshot 2026-12-03T04:39:41Z). No database read.
- Grader origin/main 925ddfda (cohort-1 model_version `dota-lane-2+9338c51d5391`), plus `dota_cohort2.py` on branch
  claude/dota-cohort-1203 (lean examples / fit, shown equal to `training_examples` + `evaluate` to 1e-12 on the test fixture).

## 2. Configurations replayed

**PROD** (the cohort-1 production configuration, `dota_forecast_worker.fit_bundle`): maps = finished series with `ended_at` in
[C - 6 calendar months, C) (the `maps_query` window), built with `build_games(timing=True)` + `attach_lanes`; training
timing = `dota_projection_job.timed_maps` (timing-verified maps at their collector `first_seen_at`, the rest at match end);
`training_examples` + `evaluate` (70/30 chronological series split; train = series before the boundary and available
before it; residuals = holdout series only); serving = `History` on every map read before the forecast; distribution =
`dota_projection_fit.distribution` (paired-map PIT residual bootstrap, role pool, MIN_RESIDUAL_SERIES 10).

The literal stored timing gives a past cutoff almost no history: about 89% of maps were first stored 2026-12-02/03 by the
collector backfill, so at any C before that date they did not exist in the database. The replay therefore uses a
**counterfactual backfill at the cutoff**: a timing-verified map with `ended_at` < C is treated as first stored at C
(one second before the fit). This keeps the production rule's structure exactly (the backfilled maps are absent from every
training example's history and present at serving) and is labelled "production rules, backfill moved to each cutoff
(counterfactual)". Maps without a verified `first_seen_at` (stored live, Oct 20 - Dec 2) stay at match end (reconstructed,
unverified). Training features of PROD are then the same as under the literal stored timing.

**C2** (candidate cohort, `dota_cohort2.fit_bundle`): the same window, examples, split, fit, residual rule and distribution,
with every map at its series `ended_at` (`fallback_timing`) for training as well as serving.

**DEV-1** (reference, not refitted): the DEV-1 units file `dev_results/dev1_units.jsonl.gz` (fixed split, fit through
2026-09-01, 12-month export, expanding residual pool). Its mean E, log score ES and Poisson(B1) log score are paired by unit.

Both PROD and C2 lane features are absent in every replay fit and scored unit (every lane row was fetched 2026-12-02 or
later); the replay does not evaluate lane inputs.

## 3. Cutoffs, refits and scored units (fixed now)

- Cutoffs C: 2026-11-11T00:00Z, 2026-11-18T00:00Z, 2026-11-25T00:00Z. One PROD fit and one C2 fit per cutoff (production
  refits every 6 h; weekly refits are a stated simplification).
- Scored units of cutoff C: DEV-1 units (series, player, stat, scope) whose series started in [C, min(C + 7 days,
  2026-12-01T00:00Z)). Stats kills, assists, deaths, kills_assists; scopes map1, map2, map3, maps12 (DEV-1 definitions).
- Serving features for a unit: the engine's `History.features` at the series start, every map with `ended_at` before it
  (match-end availability, the live serving rule), with the realized lineup and roles of the unit's first scoped map (as
  DEV-1; production serving uses the `series_players` roster, which cannot be reproduced historically: no pre-start lineup
  snapshot exists). Both configurations get the same serving features; only the artifact and residual pool differ.
- A unit is scored only when both PROD and C2 produce a forecast for it (paired). A configuration that cannot fit at a
  cutoff (fewer than 20 eligible series or 50 examples) is reported as "no artifact" and its cutoff's units are reported
  separately for C2 only.

## 4. Metrics and inference

- Per configuration and cell (stat x scope): MAE of the mean, mean log score of the served PMF (floor 1e-12), 80% interval
  coverage, bias.
- Projection difference (the effect on served numbers): mean and mean absolute difference of the mean, PROD - DEV-1 E,
  C2 - DEV-1 E, PROD - C2.
- Paired differences per unit with a series-clustered 95% interval (`gradecore.scorecard.cluster_ci`, groups = series_id,
  B 2,000, seed 7): log score C2 - PROD, absolute error C2 - PROD, log score C2 - DEV-1 ES, log score PROD - DEV-1 ES.
- **Primary cell (one):** Maps 1-2 kills, pooled over the three cutoffs: (a) log score C2 - PROD, (b) absolute error
  C2 - PROD. Every other cell is exploratory.

## 5. Decision rule (registered now)

C2 becomes the configuration of the new forecast cohort unless either:
1. the measured peak resident size of the C2 fit on the 2026-12-03 6-month window exceeds 700 MB (the c2 fit cap), or
2. on the primary cell the 95% interval of log score C2 - PROD lies wholly below 0 (C2 worse).

Reason for this asymmetric rule: C2 removes a documented train/serve availability mismatch (Leakage M2); that is a
correctness argument, not an accuracy claim. If the interval includes 0 the comparison is reported as "no demonstrated
incremental value in this tested sample" and the choice rests on the consistency argument alone. If rule 1 fails, no new
cohort is enabled and the blocker is reported. DEV-1's own configuration (12-month window, 2.6 GB peak, 33-48 minutes) is not
a candidate: it cannot run inside the worker's memory envelope.

## 6. Output

`C:/Users/tikic/cs2_scout_ops/logs/dota_cohort_1203/replay_report.json` and RESULT.md: counts per cutoff (maps, examples,
train/holdout series, residual rows), the funnel, every metric per cell with n units / n series, the intervals, wall time and
peak resident size of each fit, this file's sha256.
