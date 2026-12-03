# Dota development test: chronological projection error (DEV-1)

Status: registered 2026-12-03, before any fit, holdout metric or residual was computed on these data. **Not run.**
Evidence class: **development only, retrospective.** It can inform model development. It can never authorize member
letters, stakes, slip eligibility or a calibration claim. Those come only from the prospective protocol (EVAL_PROTOCOL.md).
Result wording: when the interval includes zero, the result is reported as "no demonstrated incremental value in this
tested sample". No "better prediction" claim is made beyond what the registered interval shows.

## 1. Data (frozen)

- Source: the read-only export `C:/Users/tikic/cs2_scout_ops/logs/dota_grading_1203/export/`, one REPEATABLE READ
  snapshot at 2026-12-03T04:39:41Z. `MANIFEST.json` sha256 `0d55d6d7658e51884f40b9d3682b7c466fd30a00c12fb233a9d1f2908202c77e`.
  No live database read is made by the test.
- Engine code: grader `main` 2149d04f837f0d86b9811a03595cf2804dee22c2. sha256 of the concatenation `dota_projection.py`,
  `dota_projection_fit.py`, `dota_projection_team.py`, `dota_projection_data.py`, `dota_projection_candidate.py`:
  `2782384301fd307188fb5a268b6ae496345e38f5b428ef324ed0beb43edf0d8c`. If the code changes before the run, the run
  records the new commit and digest. It may not change any number in this protocol.
- Maps are built from the export with the same grouping as `dota_projection_data.build_games` and `attach_lanes`
  (finished series, complete 10-player scoreboards). The 6-month SQL window and the 50,000-row cap of `load_maps` do not
  apply, because the export already holds the whole window (93,900 player rows over 12 months).

## 2. Availability (decided now, from the measured facts in FACTS.md section A)

- Every historical game row was first stored on 2026-12-02 or 2026-12-03 by the collector's backfill. The 1,050 maps
  with NULL `first_seen_at` (Oct to Dec 2026) have no stored time at all. Using `first_seen_at` honestly would leave no
  usable history before any test series. The test therefore uses **reconstructed availability**, exactly
  `dota_projection_data.fallback_timing` for every map (the `--retrospective` path of `dota_projection_run`): a match
  result becomes available at the series `ended_at`. It is labelled `availability: reconstructed (unverified)` in every
  output.
- Observed lane rows (`game_player_lanes`) keep their real `fetched_at`, which is 2026-12-02 or later for all 4,070 rows,
  as `fallback_timing` does. Lane features are therefore missing for every test series (the engine's missing-indicator
  path). This test does **not** evaluate the lane inputs. That is stated in the report, not hidden.
- Not used, because the engine does not read them: the 10:00 chart columns, `draft`, `odds` and `odds_snapshots`,
  `rankings`, `events.tier`, `game_meta.patch` (carried but never read by `features()`), and the lineup and prematch
  snapshots.
- Roster: `training_examples` builds each example from the ten players who actually played the game, with their
  recorded roles. No historical series has a lineup snapshot taken before its start (0 of 4,279 finished), so a pre-match
  roster cannot be reproduced. This is a known optimistic bias (roster and stand-ins known with certainty) and is reported
  as a limitation.
- Hero: stripped by `pre()`, as in serving. No hero, draft or lane observation of the forecast game enters.

## 3. Time split (fixed now, from series counts per month only)

Finished series with games per month in the export (started_at, UTC): 2025-12 281 (from 12-03), 2026-01 537, 02 352,
03 349, 04 425, 05 347, 06 348, 07 234, 08 230, 09 309, 10 403, 11 380, 12 18 (to 12-02).

- **Fit window:** examples whose series started in [2025-12-03T00:00Z, 2026-09-01T00:00Z) **and** whose
  reconstructed availability (`ended_at`) is before 2026-09-01T00:00Z. A series spanning the boundary is purged.
  The first months mostly serve as feature warm-up through the engine's own 5-map minimum and 183-day window.
- **Residual burn-in:** series started in [2026-09-01T00:00Z, 2026-09-15T00:00Z). They are predicted with the frozen
  model and contribute out-of-sample residuals for the served distribution. They are **not scored**.
- **Scored test window:** series started in [2026-09-15T00:00Z, 2026-12-01T00:00Z).
- **Excluded:** series started on or after 2026-12-01T00:00Z (partial month).
- **One fit, no refit.** `dota_projection_fit.fit(examples, alpha=20.0)` is run once on the fit window. The coefficients
  are frozen for the whole test. Features for a test series use all history available before that series starts,
  including earlier test series whose results were already known (expanding window). The current series is always
  excluded (`exclude_series`).
- No tuning. Alpha, shrinkage constants (`LANE_STRENGTH_K`, `HERO_K`, `TEAM_K`, `SHARE_K`, ...), the feature set and the
  residual rule are the code values. Nothing is changed after seeing any test number.

## 4. Unit, stats and scopes

- Unit: (series, player, stat, scope). Only players eligible under the engine's own rule are included (role 1-5,
  complete scoreboard, at least 5 prior maps). Every baseline is scored on the **same** units (paired).
- Stats: kills, assists, deaths, kills+assists.
- Scopes: Map 1, Map 2, Map 3, and Maps 1-2 (the sum over both maps, scored only when both were played). Map 3 is scored
  only where it was played (conditional, as the engine states). Whether a scoped map is played is scored separately:
  the Brier score of `map_played_probability` for Map 3 in best-of-3 series.
- Fantasy points: not scored. The engine does not support them, and the stored fields cannot rebuild Underdog's scoring.

## 5. Forecasts compared

| Id | Forecast | Mean | Distribution |
|---|---|---|---|
| E | Engine regression (dota-lane-2) | `predict_map` x maps in scope | **E-S** served paired-map PIT residual bootstrap (`bootstrap`, residuals only from out-of-sample series available before the scored series, own series excluded, role pool as coded, MIN_RESIDUAL_SERIES 10). **E-P** Poisson(E mean), as a diagnostic. |
| T | Team-kill layer (dota-teamkill-1) | `roster_layer` means | NB(mean, size) per its own code |
| B1 | Player rolling mean, last 10 eligible maps before the series (same availability) x maps in scope | | Poisson(B1 mean) |
| B2 | Player rolling median of the same window as `training_examples` medians x maps | | none (point only) |
| B3 | Role mean (`role_<stat>` from the same features) x maps | | Poisson(B3 mean) |

## 6. Metrics

- Point: MAE, RMSE and bias (prediction minus actual) of the mean.
- Distribution: mean log score, log P(actual count) under the forecast PMF on the integer support (floor 1e-12). The
  80% interval coverage of E-S and T is reported as a diagnostic.
- Every metric is reported by stat x scope, with n units and n series.

## 7. Inference

- Paired difference per unit (E minus B1, E minus B3, E minus T for MAE and squared error; E-S minus Poisson(B1),
  E-S minus T for log score).
- 95% interval from a series-clustered bootstrap (`gradecore.scorecard.cluster_ci`, groups = series_id, B 2,000,
  seed 7).
- **Primary cell (one, registered):** Maps 1-2 kills, the only stat and scope both platforms offer today. (a) MAE,
  E vs B1. (b) Mean log score, E-S vs Poisson(B1). Each is tested separately at 95%.
- Every other cell is **exploratory**: reported with intervals, and with no claim.
- Reading: "incremental value in this tested sample" only when the primary interval lies wholly on the engine's side.
  Otherwise "no demonstrated incremental value in this tested sample". A failed or adverse result is reported in full.

## 8. Required pre-run checks (fail = no run)

1. Every input map of every scored example has availability before the example's `as_of` (series start), and the
   example's own series is absent.
2. `artifact['trained_through']` is before 2026-09-01T00:00Z.
3. No residual used for a scored unit comes from the fit window or from the unit's own series
   (`residual_groups` raises on in-sample residuals).
4. The export MANIFEST hash matches section 1.

## 9. Output

`dev1_report.json`: counts per window, the eligibility funnel, metrics per cell, intervals, the limitations of
sections 2 and 4, and wall time and peak RSS. Written next to this file. No member-facing artifact is produced.
