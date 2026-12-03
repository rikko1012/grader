# DOTA-REL-1 amendment A1: per-cell evaluation and per-platform settlement for cohort c2

Status: registered 2026-12-03, revision 2 (changelog at the end), before cohort c2 (`dota_cohort2`, model_version `dota-lane-2+c2-<hash>`) has written any
forecast, so before any of its results exist. It applies to c2 cohorts only. Cohort 1 (`dota-lane-2+<hash>`, the running
production capture) stays under EVAL_PROTOCOL.md exactly as registered (sha256 4e73480b...); nothing here changes it.
Evidence class: prospective. DEV-1 and REPLAY-1 are development evidence and never enter this evaluation.

Everything in EVAL_PROTOCOL.md applies to c2 except the sections this amendment replaces: section 2 (settlement), the pooled
thresholds of section 7, the look rule of section 8, and the cross-platform pooling of section 1. Sections 1 (capture,
identity, eligibility, selection of the last eligible forecast at least 30 minutes before start, withdrawn props, offered
sides only), 3 (scored chance = P(side) / (P(over) + P(under)); picked side = `policy.grade_offer`'s choice among offered
sides), 5 (C1, C0, T) and 6 (cohort = model version; never pooled) are unchanged. Thresholds below are fixed now and are never
changed after outcomes are seen; any change is a new amendment with a new cohort.

## 1. Settlement per platform

Each leg is settled the way its own platform settles it, by `gradecore/dota_settlement.py` (rule table with source URL, page
date, read date 2026-12-03 and basis `official` / `derived_official` / `registered_assumption` / `unknown` per rule). A
`registered_assumption` is not a platform rule: it is a reading fixed here, before any c2 result, so that a leg can be graded
at all. Every decided leg resting on one is counted per cell and per assumption (`assumption:<event>`,
`decided_on_assumption`) in every progress and look file, so its share is visible; it is never presented as official. Statuses: `win`, `loss`, `void`
(the platform's rule voids it: tie on the line, inactive player, map not played, forfeit, reschedule beyond the platform's
limit), `unknown_rule` (the outcome depends on a rule the platform does not publish; never a win, loss or void), `pending`,
`unknown` (identity or result not verifiable). A series that starts more than 12 hours after the listed start counts as
rescheduled. Only `win` and `loss` enter any metric. The others are counted per cell.

Summary of the table (the module is authoritative): Underdog - tie voided; a player must play every scoped map (else void);
an unplayed scoped map voids (derived); forfeit voids; a new start more than 36 h after the original voids, within 36 h
grades; maps outside the scope never count; the feed's `graded_by` value `high_score` (on every captured Dota line) is graded
as ordinary higher/lower (registered assumption); any other value, or a line whose `graded_by` was not captured, is
`unknown_rule`. PrizePicks - tie removed (void); a player who does not take part at all is DNP (void); two registered
assumptions: a scoped prop counts its named maps only (`maps_outside_scope`), and a series starting after its listed start but
within 12 hours is graded (`late_start_within_12h`); everything else esports-specific (a missed or unplayed scoped map,
forfeit, a reschedule beyond 12 h) is unknown, because PrizePicks publishes no esports page on the web. Forfeits are seen only
as an unplayed scoped map (no DLTV game): Underdog void, PrizePicks unknown_rule.

## 2. Cells

A cell is (platform, stat, map scope, scored side). Every settled leg belongs to exactly one cell: its platform, its stat, its
scope, and the side `policy.grade_offer` chose among the sides the platform offered. Over-only lines (Underdog Dota) only ever
form Over cells. A side the platform never offered never forms a cell. **There is no Under quota and no side-balance
requirement**: an Over cell is evaluated on its own, and nothing requires Under legs that a platform does not offer.
Cells are evaluated separately and never pooled across platforms, stats, scopes or sides.

## 3. Coverage minimums (a cell below any of them is `not_evaluable_yet`: neither passed nor failed)

1. At least 7 days between the cell's first selected forecast and the newest timestamp in the rows.
2. At least 200 decided (win/loss) legs in the cell.
3. At least 40 distinct DLTV series among them.
4. Coverage: at least 60% of the distinct props of the cell's (platform, stat, scope) seen at least 30 minutes before start
   have a selected c2 forecast.
5. At most 20% of the cell's non-pending legs are `unknown_rule` or `unknown`.

## 4. Thresholds (all must pass at a cell's look)

Let K = the number of cells of the cohort that meet every coverage minimum at the time of the look (K >= 1).
- A3. Improvement over C1: the upper bound of the match-clustered interval of the per-leg log-loss difference (engine minus
  C1) is below 0, at level 1 - 0.05 / (4 K) two-sided (Bonferroni over four looks and the K evaluable cells). Every decided
  leg needs its frozen C1 chance.
- A4. Calibration: every 5-point bin of the cell holding at least 30 decided legs has |hit rate - mean stated| <= 3 points;
  at least one bin holds 30. Smaller bins are reported, not tested.
- A5. Containment on the cell's last 300 decided legs (all of them when fewer): |mean stated - hit rate| <= 2.5 points, and
  the match-clustered 95% EV interval at the platform's standard break-even (`gradecore.payouts`) lies wholly above 0.
- A6. The cell's match-clustered 95% hit-rate interval is not wholly below 50%.
Match key = DLTV series id; bootstrap `gradecore.scorecard.cluster_ci`, B 2,000, seed 7.

## 5. Looks per cell

- Before a cell's first look, owner tools show counts only for it (no win/loss split, no metric).
- Look 1: the first daily run at which the cell meets every coverage minimum. Later looks: every additional 150 decided legs
  in the cell. At most 4 looks per cell. A supplied clock never spends a look (as DOTA-REL-1).
- Cell verdicts: `not_evaluable_yet`, `not_passed_at_look`, `failed` (look 4 without a pass), `eligible_for_owner_review`
  (A3-A6 pass at a look). A cell that failed is closed; a new amendment with a new cohort is needed to test it again.

## 6. Letters

`gradecore.dota_policy` may show a letter for a c2 forecast only when (a) an intact A1 look artifact for the exact model
version marks the forecast's own cell (platform, stat, scope, chosen side) `eligible_for_owner_review`, and (b) the owner sets
`SCOUT_DOTA_GRADES_PROMOTED=<cohort id>`. Every other cell keeps "Model estimate". Fantasy points are unsupported by the
engine and never form a cell.

## 7. Report

`dota_release_a1_<cohort>_progress.json` (every run) and `dota_release_a1_<cohort>_<cell>_<look>.json` (written once per
look), owner tools only: per cell the status counts by settlement event and rule basis, coverage, the thresholds with
pass/fail, K, the level used, this file's sha256 and the settlement table.

## Changelog

- Revision 1 (2026-12-03, sha256 bb95e05e...7105): first registration.
- Revision 2 (2026-12-03, before any c2 forecast exists - `SCOUT_DOTA_FORECAST_C2` has never been set, forecasts_c2.db does
  not exist anywhere - so no c2 outcome has been seen): review findings on settlement. Underdog `graded_by` is now captured
  per line (`dota_capture`, outside the state id) and frozen into each c2 Underdog forecast; `high_score` is a registered
  assumption, every other value `unknown_rule` (revision 1 listed the field as unknown and never applied it). PrizePicks
  outside-scope maps and short delays, which revision 1's code graded silently, are now explicit registered assumptions
  counted per cell. Forfeit detection documented. Source notes corrected (UD_TIES dateModified, UD_DELAYS final URL, WebFetch
  403 / curl 200). No coverage minimum, threshold, look rule or cell definition changed.
