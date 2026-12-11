# Dota MAP 3 Kills prospective evaluation (DOTA-M3-1)

Status: revision 1, registered 2026-12-11 before any map-3 forecast exists. The flag `SCOUT_DOTA_MAP3_SHADOW` has never been on
anywhere and no `map3.db` exists. **No result exists.** The historical walk-forward (branch claude/dota-shadow-1211) is
development evidence only. It is never a look and never enters this check. Nothing here changes DOTA-REL-1, amendment A1,
DOTA-FAN-1 or the live Dota cohort.

## 1. Population

- Offers: "MAP 3 Kills" standard lines (`dota_map3.supported`). In practice these are PrizePicks only; Underdog has listed no
  map-3 line so far. A platform that does list them forms its own cells. Adjusted / promo variants are captured, never
  forecast, never scored.
- Forecasts: the worker's frozen receipts in `DATA_DIR/dota/forecast/map3.db` (append-only), model version
  `dota-map3-1+<hash>` (`dota_map3.model_version`: module bytes + engine model version + settings). A new hash is a new
  cohort. Cohorts are never pooled.
- Information rule: every model input is available before the **series** start (`inputs_as_of = min(made_at, series start)
  - 1 s`). Nothing from maps 1-2 of the same series is read.
- Eligibility of a forecast: made before the offer's listed start, before DLTV recorded a map-3 game, with every input
  available before `inputs_as_of`, and made for the listed revision.
- Selection, one per distinct prop (platform, platform event id, platform player id, stat, scope): the last eligible
  forecast made before map 3's own DLTV start (`games.started_at` of map 3). For an unplayed map 3, the series end is used
  instead. This replaces DOTA-REL-1's "30 minutes before the listed start", because the 2026-12-11 read-only join found
  PrizePicks posts MAP 3 lines while the series is running: 10 of 365 were first seen before the series start, 55 during
  map 1, 235 during map 2 and 65 after map 2. Withdrawn props are counted, never scored.

## 2. Outcome and settlement

- Outcome: the player's kills on the series' map 3 in DLTV (`dota_map3.observed_result`), by exact DLTV player id.
- Platform status: `gradecore.dota_settlement.status`, unchanged. The settlement table is pinned by
  `gradecore.dota_policy.SETTLEMENT_SHA256` = 5d80b036...ef3ee at registration.
  - Map 3 not played (series score shows two maps): state `void_map_not_played`. PrizePicks' rule for it is
    **unknown** (no esports page on the web), so the leg is `unknown_rule`. It is counted, never a win or a loss, and
    never assumed void or lost. On a platform whose rule is official (Underdog: void), that rule is applied.
  - Tie on the line: void (official on both platforms).
  - Player absent from a played map 3 (full scoreboard): PrizePicks `player_did_not_play_at_all`, void (official).
  - The score counts a third map but DLTV has no map-3 scoreboard: `unknown`, never scored.
  - A forecast made at or after map 3's DLTV start: `not_scored_started`. It is never scored. This should not occur
    for a selected forecast, and it is counted.
  - Pending: the series is not finished.
- Chances are conditional on map 3 being played. `p_void` (1 - the engine's map-played probability) is reported apart,
  together with the Brier score of P(map 3 played) on every selected prop whose series finished.

## 3. Cells

Cell = (platform, MAP 3 kills, scored side). The scored side is the side `gradecore.policy.grade_offer` chooses among the
sides the platform offered, as in amendment A1. There is no side quota and no balance requirement. Cells are never pooled.

## 4. Coverage minimums (below any of them a cell is `not_evaluable_yet`)

1. At least 7 days between the cell's first selected forecast and the newest row.
2. At least **300 decided (win/loss) legs** in the cell.
3. At least **60 distinct DLTV series** among them.
4. Coverage: at least 60% of the distinct props of the cell's (platform, stat, scope) seen before map 3's DLTV start have a
   selected forecast. Exclusion reasons are counted (identity, history, residual pool, started, withdrawn).
5. Among legs whose map 3 was played, at most 20% are `unknown` / `unknown_rule`. Legs with an unplayed map 3
   (`unknown_rule` by the PrizePicks gap) are reported apart and do not count toward this cap.

## 5. Thresholds (all must pass at a cell's look)

Let K be the number of cells of the cohort that meet every coverage minimum at the look. The interval level is
1 - 0.05 / (4 K), two-sided. Match key = DLTV series id. Intervals come from `gradecore.scorecard.cluster_ci` with
B = 2,000 and seed 7.

- M1. Beats the line-anchored baseline. C0 is the line read as the market median, which gives P(chosen side | decided) =
  0.5. The upper bound of the match-clustered interval of the per-leg log-loss difference (model minus C0) must be
  below 0.
- M2. Beats the history baseline. C1 is the Poisson of the player's mean kills over the last 10 maps available before
  `inputs_as_of`, frozen in each receipt. The upper bound of the paired log-loss difference interval (model minus C1)
  must be below 0.
- M3. Calibration: every 5-point bin with at least 30 decided legs has |hit rate - mean stated| <= 3 points, and at least
  one bin holds 30.
- M4. Containment on the cell's last 300 decided legs: |mean stated - hit rate| <= 2.5 points, and the match-clustered
  95% EV interval at the platform's standard break-even (`gradecore.payouts`) lies wholly above 0.
- M5. The cell's match-clustered 95% hit-rate interval is not wholly below 50%.

## 6. Looks and decision

- Before a cell's first look, owner tools show counts only: no metric and no win/loss split.
- Look 1 is the first daily run at which the cell meets every coverage minimum. Each later look comes after 150 more
  decided legs in the cell, with at most 4 looks per cell. A supplied clock never spends a look.
- Verdicts: `not_evaluable_yet`, `not_passed_at_look`, `failed` (look 4 without a pass; the cell is closed and needs a new
  cohort), and `eligible_for_owner_review` (M1-M5 pass at a look).
- **Promotion is never automatic.** `eligible_for_owner_review` only allows the result to be proposed to the owner. A
  map-3 letter needs all three of the following, and none of them exists today:
  - a code change to `gradecore.dota_policy` that reads DOTA-M3-1 look artifacts;
  - the intact look artifact for the exact model version and cell;
  - the owner's explicit promotion flag naming that cohort.
  Until then nothing from `map3.db` reaches a member page, an estimate, a slip or a stake.
- No threshold, bin, comparator, cell or selection rule is changed after any map-3 outcome has been seen. A change needs
  a new revision registered before the next cohort's first forecast.

## 7. Registered limitations (known before any result)

- PrizePicks sets most MAP 3 lines while maps 1-2 are being played, so the line can carry in-series information (the
  score, form on the day) that the forecast never uses. M1 compares against exactly that line. A model without in-play
  inputs is expected to struggle against it.
- PrizePicks' rule for an unplayed map 3 is unknown. About 58% of matched MAP 3 props in the 2026-12-02..11 join had no
  map 3 (210 of 360 finished series). Those legs are never scored.
- The engine's per-map rate has no map-number input. The map-3 residual pool sets the spread only (the bootstrap is
  tilted to the per-map rate), so any systematic map-3 level difference is not modelled. The walk-forward reports it.
- DLTV cannot tell a forfeit recorded as a played game from a real one.
