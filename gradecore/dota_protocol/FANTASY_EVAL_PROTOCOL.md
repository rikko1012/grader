# Dota fantasy prospective evaluation (DOTA-FAN-1)

Status: registered 2026-12-03, before any fantasy forecast was made or scored. **No result exists.** Existing history does
not establish calibrated fantasy probabilities, and no member-facing fantasy probability has been validated. This protocol
only decides whether fantasy estimates may be **proposed** to the owner for display as "Model estimate". Dota letters,
stakes, Leans and slips are out of scope (owner rule): nothing here can enable them. DOTA-REL-1 (EVAL_PROTOCOL.md) is not
changed and does not include fantasy forecasts; they are a separate cohort in a separate journal.

## 1. Population

- Platform / stat / scope: Underdog "Fantasy Points in Games 1+2" (`fantasy_points_on_games_1_2`), standard lines only
  (`line_type` balanced, every listed side paying 1.0x). Adjusted lines are captured, never forecast or scored.
- PrizePicks Dota fantasy lines: **not supported** (scoring table not confirmed). Counted as `fantasy_scoring_unconfirmed`,
  never forecast, never scored.
- Forecasts: the capture worker's frozen pre-match forecasts in `DATA_DIR/dota/forecast/fantasy.db` (append-only), model
  version `dota-fantasy-1+<hash>` (dota_fantasy.model_version). A new hash is a new cohort; cohorts are never pooled.
- Eligibility and selection follow DOTA-REL-1 section 1 unchanged: made before the offer's start and the DLTV series start,
  inputs available before `made_at`, made for the listed revision; per distinct prop (platform, event, platform player,
  stat, scope) the last eligible forecast made at least 30 minutes before start; withdrawn props counted, not scored.

## 2. Outcome and settlement (per platform)

- Outcome: formula ud-dota-fp-1 (`dota_history.UD_FANTASY`: Kill 3, Assist 2, Death -1, Last hit 0.02; denies not counted)
  applied to each scoped map's DLTV row (kills, assists, deaths, `game_players.last_hits`) by DLTV player id, summed over
  maps 1 and 2 in integer cents (`dota_fantasy.observed_result`).
- Underdog's own text (help centre, "Pick'em Scoring - Esports", fetched 2026-12-03): only the listed maps count; "A player
  must play in all games/maps stated in their projection to be considered active"; a forfeit voids every pick on the match;
  a start moved more than 36 hours voids. Statuses: `void_map_not_played` (series ended before map 2), `dnp_or_standin`
  (full scoreboard on a scoped map without the player), `pending`, `unknown` (a stat missing, identity unverifiable).
  These are reported apart and never counted as a win, loss or push.
- Push: the total equals the line to the cent. Underdog's Dota tie rule is not stated on that page; `book_rules.PICKEM`
  (tie removed) is a search summary, not a Dota rule. A push is therefore counted separately and never enters win/loss.
- The platform's own settlement records are not available; outcomes are research outcomes from stored DLTV results.

## 3. Sides scored (offered sides only, no quota)

- Only sides the platform lists are scored. Underdog Dota lines list the Over only: every fantasy leg is an **Over** leg.
- Scored chance: P(over) / (P(over) + P(under)), the chance given a decided result, as the member display would show it.
- No Under count is required, and no threshold below asks for Unders: Underdog does not offer them. If a two-sided
  Underdog fantasy line ever appears, its Under is scored as a separate cell (Under, two-sided lines) with the same rules,
  and the Over cell is evaluated on its own.

## 4. Cells and coverage (fixed now)

- Cells: (Underdog, fantasy Maps 1-2, Over). One cell per offered side that exists.
- Coverage requirement for a look: of the distinct props listed at least 30 minutes before start, at least 70% have a
  selected forecast. Exclusion reasons are counted (identity, insufficient history or last-hit history, residual pool,
  started, withdrawn). Below 70% the cell is `not_evaluable_coverage` (no metric computed), never re-weighted.

## 5. Metrics

- Brier and log loss on decided Over legs; reliability in 5-point bins (stated vs hit) with match-clustered 95% intervals
  (`gradecore.scorecard.reliability`, `cluster_ci`, B 2000, seed 7, match = DLTV series id).
- Comparators fixed now: C0 = 0.5; CI = the same cohort's independence baseline (`dota_fantasy.independent_pmf`, same
  marginals and tilt), recomputed for each selected forecast from its frozen inputs; primary statistic = paired per-leg log
  loss, joint minus CI. A C1-style history baseline: Normal with mean = 2 x the player's mean fantasy over the last 10
  eligible maps before `made_at`, sd = sqrt(2) x their sd (floor 5 points); diagnostic only.
- 80% range coverage of the actual total; push and void counts.

## 6. Thresholds (all must pass at a look; never changed after any outcome is seen)

1. At least 7 days since the cohort's first selected forecast.
2. At least 300 decided legs in the cell and the section 4 coverage requirement met.
3. Every 5-point bin with at least 30 legs: |hit minus stated| <= 4 points, and its 95% interval contains the stated chance.
4. Log loss of the joint model below C0's, with the upper bound of the 98.75% match-clustered interval of the paired
   difference (joint minus C0) below 0 (Bonferroni 0.05/4 looks).

The joint-minus-CI difference is reported at every look; a null result is written "no demonstrated incremental value in
this tested sample", and it does not by itself fail the look.

## 7. Looks and decision

- Look 1: the first daily run where thresholds 1 and 2 hold; then every 150 more decided legs; at most 4 looks per cohort.
- `not_evaluable_yet` (1 or 2 not met), `not_evaluable_coverage`, `failed` (3 or 4 fail at the final look or the cohort is
  closed), `eligible_for_owner_review` (all pass). Only the owner may then turn on a fantasy display, and only as
  "Model estimate": never a letter, stake, Lean or slip.
- Before look 1, owner tools show counts only (no metric, no win/loss split).
- No threshold, bin, comparator or cell is changed after any fantasy outcome has been seen. A change needs a new protocol
  version registered before the next cohort's first forecast.
