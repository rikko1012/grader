# Dota prospective release evaluation (DOTA-REL-1)

Status: registered 2026-12-03, before any Dota forecast was scored. **No result exists.** No member-facing Dota probability
has been validated. This protocol decides when Dota letters, stakes and slip eligibility may be **proposed** to the owner.
Promotion is the owner's decision. Until a look passes, Dota shows no letter and no stake, and `slip_ok` stays False.
"Not evaluable yet" applies to this check only. It does not stop model development, which follows DEV_PROTOCOL.md.

Reused rules, quoted from the repo (main 2149d04f): `gradecore/release.py readiness`, `gradecore/containment.py`
ct-3 `verdict`, `gradecore/scorecard.py`, `gradecore/book_rules.py PICKEM`, MODEL_VERSIONS.md "gp-2 out-of-sample rule".
Nothing in this protocol changes those files.

## 1. Population: frozen pre-match forecasts on real offered lines

- **Capture.** A grader-owned, append-only journal on the persistent disk (DATA_DIR) stores every PrizePicks and Underdog
  Dota offer revision the grader sees (each platform's own offer id, revision hash, line, offered sides, start,
  `observed_at`) and every forecast the background job makes. Rows are never edited. A forecast's id is the digest of its
  body. PrizePicks lines in the collector's `dota.prop_line_snapshots` count as real offered lines when a frozen grader
  forecast exists for them. The collector table holds no forecasts.
- **Forecast identity** (owner addendum e): platform, platform offer id + revision, platform player id, platform event id,
  stat, map scope, line, model version (section 6). The DLTV series id and player id that the forecast used are recorded
  beside them, with the identity evidence tier (FACTS.md section C).
- **Eligible forecast:** `made_at` is before the offer's scheduled start **and** before the DLTV series `started_at`. Its
  inputs pass the availability rules (FACTS.md section A). It was made for the revision that was listed at `made_at`.
- **Selection, one per distinct prop.** Distinct prop = (platform, platform event id, platform player id, stat, scope).
  Selected: the **last** eligible forecast made at least 30 minutes before the scheduled start (the repo's offline
  conversion rule, gradecore/CHECKLIST.md). The scored line is the line of that forecast's revision. A prop whose revision
  is no longer listed in any capture in the final 60 minutes before start is "withdrawn": counted, not scored.
- **Cross-platform duplicates.** When PrizePicks and Underdog list the same DLTV player, series, stat and scope at the
  **same** line, the pooled count keeps one leg (the earlier forecast). At different lines both are real offered lines:
  both are kept, and match clustering absorbs the correlation. Per-platform tables keep both in every case.
- **Offered sides only.** Only sides the platform lists are assessed (`Offer.offered_sides`). A one-sided line is never
  scored or graded on its missing side.

## 2. Outcome and settlement

- The outcome is computed from stored DLTV results: the player's stat summed over the scoped maps, by DLTV player id (the
  `observed_result` logic). The platforms' own settlement records are not available to the grader.
- Status per leg: `win` / `loss` (decided against the offered side scored). `push`: the total equals the line (whole
  lines only). `void_map_not_played`: a scoped map was not played. `dnp_or_standin`: the player is absent from a scoped
  map. `pending`: results not stored yet. `unknown`: identity or result not verifiable.
- Platform rules. `book_rules.PICKEM` says a tie or DNP is removed (`push: void`, `dnp: void`). That rule comes from a web
  search summary of the PrizePicks and Underdog help centres (2026-11-12, pages not opened directly), and it is not
  Dota-specific. No repo document states either platform's Dota rule for a scoped map that is not played, for a forfeit,
  or for Underdog's `graded_by: "high_score"` field. Those are **unknown**: `void_map_not_played` and `dnp_or_standin` are
  reported as unverified voids and never treated as a win, loss or push.
- Only `win` and `loss` enter Brier, log loss, calibration, hit rate and the 500-leg count (`scorecard.decided`). Push,
  each void kind, pending and unknown are counted and reported separately.

## 3. The stated chance scored

- The engine gives P(over), P(under), P(push), conditional on every scoped map being played, and P(void) separately.
- Scored chance of a side: P(side) / (P(over) + P(under)), the chance given a decided result. The member display must show
  this same quantity, labelled "Model estimate".
- **Picked population (primary):** per leg, the offered side gradecore `policy.grade_offer` would choose (the higher
  offered side; an Over-only line is always Over). Hit rate, calibration and the ct-3 check use this side.
- **All-lines population (diagnostic):** P(over) on every leg whose Over was offered, so full-distribution calibration is
  visible. Two-sided lines are scored once (Over only), so they are not double counted.
- P(void) is scored separately (Brier of map played vs not), only where a scoped map could go unplayed.

## 4. Metrics (all reported by platform, stat, map scope, whole vs half line, and pooled)

- Brier and log loss (`scorecard.brier`, `scorecard.log_loss`).
- Calibration: 5-point bins (`scorecard.reliability`), stated vs hit, with match-clustered intervals.
- Hit rate at the actual offered lines, with a match-clustered 95% interval. EV against each leg's platform standard
  break-even (`gradecore.payouts`).
- Coverage: distinct offered props seen at least 30 minutes before start vs props with a selected forecast, with the
  exclusion reasons counted (identity unmatched or ambiguous, insufficient history, unsupported stat such as fantasy
  points, fixture or roster missing, job not run, withdrawn).
- Clustering: match key = DLTV series id (all players and scopes of one series cluster together). Bootstrap
  `scorecard.cluster_ci`, B 2,000, seed 7.

## 5. Comparators (fixed now)

- **C1 (primary): history baseline.** Poisson with mean = the player's mean over the last 10 eligible maps available before
  `made_at` x maps in scope, evaluated at the exact line, same decided conditioning.
- **C0:** 0.5 on the scored side.
- **T (diagnostic only):** the team-kill layer's NB forecast.
- No market comparator. Dota player props have no independent priced book (PrizePicks and Underdog are
  `NEVER_A_SOURCE`, and DLTV odds are series markets).
- **Primary statistic:** paired per-leg log-loss difference, engine minus C1, on the picked population.

## 6. Cohort and model version

- Model version = `dota_projection.VERSION` + the sha256 of the engine source files + the fit settings. The scheduled
  background job may refit on newer data with that same code. Each forecast records its `artifact_id`. The evaluation
  scores the frozen procedure, not one artifact.
- Any change to engine code, fit settings, residual rule or probability stage starts a **new cohort**, with a new 7-day
  clock and a new count. Cohorts are never pooled.

## 7. Thresholds (all must pass at a look)

1. At least 7 days since the cohort's first captured forecast (`release.readiness` minimum_days).
2. At least 500 settled (win/loss) distinct prospective legs, pooled (`release.readiness` minimum_forecasts; MODEL_VERSIONS
   gp-2).
3. Improvement over C1. The upper bound of the match-clustered interval of the log-loss difference (engine minus C1) is
   below 0. The interval is 98.75% two-sided, Bonferroni 0.05/4 for up to four looks; that is stricter than the 95% in
   `release.py`.
4. Calibration: every 5-point bin of the picked population has |hit minus stated| <= 3 points (`release.readiness`, as
   written, with no minimum bin size).
5. ct-3 on the last 300 decided legs: |stated minus hit| <= 2.5 points, an EV interval wholly above 0, at least 60 decided
   legs on **each** side, and each side's gap <= 2.5 points (`side_balance_pass`). Over-only Underdog lines supply Over
   legs only. If fewer than 60 decided Under legs exist (they can only come from two-sided lines), the check fails as
   written. It is not waived.
6. No stat with at least 60 legs has a hit interval wholly below 50% (ct-3 stat containment).

`release.readiness()` also requires a historical gate against **saved published chances**. Dota has none, so readiness
will keep listing "Comparison against saved published chances is incomplete". The report shows that reason unchanged,
with C1 standing in only as this protocol's comparator. Whether that substitution is acceptable is the owner's call.

## 8. Looks and decision rule

- Before the first look, owner tools show progress only: counts, days, coverage. No verdict and no metric is shown on any
  member page.
- Look 1: the first daily run where thresholds 1 and 2 are both met. Later looks: every additional 250 decided legs.
  At most 4 looks per cohort.
- Outcome of a look:
  - `not_evaluable_yet`: threshold 1 or 2 not met.
  - `failed`: any of 3-6 fails, at the final look or when the cohort is ended.
  - `eligible_for_owner_review`: all of 1-6 pass. Only then may the registered Dota gradecore policy show letters, stakes
    and slip eligibility, **after the owner approves**.
- After a pass, ct-3 containment (`containment.verdict`, 300-leg window) keeps running daily as for the other sports.
- After four looks without a pass, the cohort is closed. A new cohort needs a new registered version.

## 9. Report

`dota_release_eval_<cohort>_<look>.json` in owner tools only: every count in sections 2-4, the metrics and intervals, the
threshold table with pass/fail, coverage and exclusions, the cohort id, and this file's sha256.
