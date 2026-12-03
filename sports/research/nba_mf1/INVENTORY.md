# NBA model track: input inventory (S0, 2026-12-03)

Written before any scoring. Code read at `origin/main` a11d011d (worktree `C:/Users/tikic/cs2_scout_wt/model-nba-1203`).
Live state was read with one GET (`/api/sports/admin/ops`, 2026-12-03 ~01:30Z). Nothing was written to production.

Target candidate: **minutes-first projection**, then a chance.
- Projection: expected minutes (from recent minutes, the player's own status and teammate absences) x per-minute rates.
- Correction: the D2 4b-4 Over-bias correction, placed before cal-mi.

## 0. Premise correction (this changes S2)

The task brief says feature rows "were NOT saved per forecast (D2: 100% missing in snap_1128)". That is true of the
**snapshot**. It is not true of **production**:

- `sports/model/forward.py:112-121` creates `<DATA_DIR>/model/forecasts.db` table `inputs`:
  `forecast_id, model_version, league, market, offer_record_id, artifact_sha, forecast_at, row_json, market_json,
  pmf_lo, pmf_json, policy_json, created_at`.
- `forward.py:518-525` writes one row there for every **inserted** sm-1 / mi-1 forecast. No flag guards it.
  - `row_json` is the full ds-1 feature row the PMF was computed from (`_row_dict`).
  - `forecast_at` is the as-of time of that row.
  - `offer_record_id` is the exact offer revision, which carries line, platform and sides.
- An **unchanged** forecast has the same `data_version` (sha of that same row; `store.py:436-443`), so the table holds
  the row for every sm-1 forecast id.
- `sports/RETENTION.md` section 5 lists `model/forecasts.db inputs` under **"Never destroyed"**.
- What is missing is an **export route**. `snap_1128/nba/leakage.md` section 2 says "feature rows (inputs.row_json) ...
  live in forecasts.db / history.db with no export route". The 100% missing in D2 is an access gap, not a capture gap.

So no new feature-row logger is needed. S2 builds only what is genuinely not saved (section 3).

## 1. Inputs the candidate needs

Legend:
- **(a)** where it lives today
- **(b)** is it saved per forecast, with an as-of time
- **(c)** coverage on the dev data (snap_1128 + D2 `hist_rows.json.gz`; 29,358 line units, 21,300 prop units)
- **(d)** is it available before the line locks (PrizePicks/Underdog NBA lines lock at tip)

| # | Input | (a) where it lives | (b) saved per forecast + as-of | (c) dev coverage | (d) pregame |
|---|---|---|---|---|---|
| 1 | Recent minutes (EW hl 3, last 5, last 10, n) | `history.db` `nba_pg.min`; frame cols `ew_min`, `l5_min`, `l10_min`, `w_min_n` (`featurize.py:196-206`) | **Yes**: `forecasts.db inputs.row_json`, as-of `forecast_at`. Not exported. | Snapshot: 0% saved. Rebuildable from prior box scores in `snap_1128/nba/raw/hist` (games with start + 4 h <= made_at): `ew_min` on 29,352 / 29,358 line units (D2 `hist_rows`). | Yes. Prior games are final before the forecast (`_assert_pit`, KNOWN_AFTER_H). |
| 2 | Prior-game starter flags (`starter_lag`, `starter_rate10`) | `history.db` `nba_pg.starter` (ESPN box) | **Yes**, in `row_json`. | `raw/hist` JSON has no starter field. Local ds-1 copy `data/nba_full/rerun_20261111/history/history_ext.db` covers box scores to 2026-11-11 04:00Z only. Dev weeks W46-W48: **not available** locally. | Yes (prior games only). |
| 3 | Per-minute rates (`S_pts/S_min`, `S_reb`, `S_ast`, `S_fg3m`, usage) | `history.db` `nba_pg`; frame `S_*` (EW hl 10 or 20) | **Yes**, in `row_json`. | Rebuildable from `raw/hist` (pts, reb, ast, fg3m, min per prior game) for every player with history. | Yes. |
| 4 | **Player's own status** (Out / Doubtful / Questionable / Day-to-day / Probable; ESPN GTD designation) | (i) store `records` kind `context`, `context_kind` injury (`adapters.py:517`), every ESPN read, with `observed_at` / `last_seen_at`; (ii) pgn-1 `pregame_news.db` table `news` kind `injury` (status, fantasy_status, return_date, detail), change-only, `observed_at` | **No.** Not in `row_json`, not in the forecast. sm-1 reads the report only for teammates' Out share. Own status is not in `data_version`, so a status change does not create a new forecast. The store / pgn-1 copies are time-stamped but not linked to a forecast or offer, and no bounded route exposes either. | **0%.** No export of the store context table or of `pregame_news.db`. | Yes. ESPN report ingested every 5-10 min on game days (`ingest-nba`); pgn-1 every 15 min (job live: 151 starts, last exit 0). |
| 5 | **Teammate absences** (who is Out, with their minutes share) | Forward: `injury_absences()` (`forward.py:247`) -> `_team_absence` -> `absent_share` (EW minutes of rotation players listed Out / 240) | **Partly.** `row_json.absent_share` (team-level share, as-of `forecast_at`) is saved. The Out player ids, their individual minutes, and the report's newest-read time are **not** saved (`listed_injuries` drops the read time). | **0% pregame.** `nba_full.db absences` and `history_ext.db nba_absent` are **post-game box-score** DNP lists: using them would be reconstructing a pregame input from post-game data (forbidden). | Yes (report). |
| 6 | Confirmed starting lineup / active flags for the game | pgn-1 `pregame_news.db` kind `lineup` (ESPN game summary starter / active / didNotPlay, read only for games starting within `SPORTS_NEWS_GAME_H` = 2 h, written "once ESPN lists them before the start"); kind `depth` (ESPN depth chart role) | **No** per forecast. Time-stamped (`observed_at`) but not linked. | **0%.** Coverage of NBA pre-tip lineup rows in `pregame_news.db`: **not determined** (no bounded route; not checkable from here). | Partly. ESPN posts NBA starters close to tip; whether they arrive before the last forward run is not determined. |
| 7 | Rest / back-to-back | frame `rest_days` (team games); `nba_full.db team_schedule` (b2b) | `rest_days` is in `row_json` (not consumed). | Rebuildable from schedule (game start times are pregame facts). | Yes. |
| 8 | Game spread / total (blowout risk) | `history.db games.spread_home`, `total_line`; in frame | In `row_json` (not consumed). | `history_ext.db` to Nov 10 only. | Yes when present. |
| 9 | Offered line, platform, sides, offer revision | store `offer` records; gradecore comparison capture (`gradecore_shadow`, `SCOUT_GRADECORE_SHADOW`), paged route `GET /api/sports/admin/model/gradecore-comparison?league=nba&before=<cursor>` | **Yes**: feed row per sm-1 forecast with `forecast_at`, `captured_at`, line, platform, listing. | 100% of snapshot rows (that is how they were built). | Yes. |
| 10 | Live sm-1 projection and chance (baseline) | store `forecast` record (`projection_mean`, `p_over`, `p_under`, `p_push`) | **Yes** (immutable record + feed). | `p_over` saved; `projection_mean` missing in snapshot (`missing_projection`); D2 back-solved the pre-calibration mean `mu` on 29,347 / 29,358 (`lib_nba.implied_mean`, validated exactly). | Yes. |
| 11 | Market price at the line (cal-mi M mode input) | `books.db` quotes; mc-1 consensus forecast | Yes (mc-1 record), market age at board time not per forecast. | `market_p_over` on 5,199 / 29,358 line units. | Yes. |
| 12 | Actual result / settlement | ESPN box -> settlement records | n/a | 27,976 settled line units (D2). | Post-game (target only). |
| 13 | Over-bias correction factor | none: a number fitted on the fit window | n/a | Fit W43-W46, test W47-W48 (dev only). | n/a |

## 2. Inputs the live model consumes, inputs that exist unused, inputs that exist nowhere

### Consumed by the live NBA path (sm-1 artifact `5ec8adf73a6dad18`, then cal-mi-1, then N4)
- **Base for every stat:** `ew_min` (EW minutes, half-life 3 played games) x shrunk EW per-minute rate (half-life 10 or 20, shrink k toward a position prior) (`model.py:78-87`).
- **Features** (standardised, log-link multipliers; `study.py:124-131`):
  - points: usage, role_stability, starter_prev, opp_pace, teammate_absent_sameday (`absent_share`)
  - assists: role_stability, starter_prev, team_pace
  - rebounds: role_stability, opp_pace, opp_positional_defence
  - threes: none
- **Eligibility only:** `prior_n >= 5` and `l10_min >= 15` (`model.py:47-51`).
- **Same-day news consumed:** teammates' Out share, points only (as a feature); every stat's row carries it, so a change re-stamps all four.
- **cal-mi-1** (displayed chance) consumes the market price (M mode) or not (S mode). **N4** consumes the market chance.

### Exist, but not consumed by any NBA grade
- Player's own injury status (store context records; pgn-1 `injury`, including ESPN fantasy status / GTD).
- Out teammate identities and their individual minutes (only the summed share is used, and only for points).
- Depth chart roles and pre-tip starter / active flags (pgn-1 `depth`, `lineup`). av-1 reads ESPN designations only to **hold** ruled-out lines; that is an availability hold, not a model input.
- `l5_min`, `l10_min` (eligibility only), `starter_rate10` (inside role_stability only), `rest_days`, `absent_share_lag`, spread / total, `nba.teammate_absent_usage` (registered candidate, not in the artifact).

### Do not exist anywhere in the system
- A pregame **minutes projection** (no external source; sm-1 uses EW past minutes).
- A minutes-restriction signal (ESPN news text is deliberately not stored; only status / type / short detail).
- An official NBA injury report feed (ESPN only), and any lineup source other than ESPN.
- A per-forecast record of the player's own status or the Out list **at the time the forecast was made**.

## 3. Consequences for S2 / S3

- **Capture that already exists:** feature rows per forecast (`forecasts.db inputs.row_json` + `forecast_at`), offered lines (gradecore comparison feed), injury status history (store context records; pgn-1). Not rebuilt.
- **Capture that does not exist** (S2 builds it, flag default OFF): a per-forecast, per-run link of
  1. the player's own status at the forecast run (status, present flag, the report's newest-read time),
  2. the Out teammate and opponent ids (ids only; the scorer derives their EW minutes from their own prior box scores),
  3. the minutes / rate inputs from the same row (so the holdout is self-contained),
  4. the offer (record id, platform, stat, variant, line, sides), forecast id and game start,
  written every run (own status is not in `data_version`), change-only (the report's read time is stored but not
  part of the change test), plus one run marker per forecast run.
- **Built:** nic-1, `SPORTS_NBA_INPUT_CAPTURE` (default OFF), branch `claude/model-nba-1203` (see PROTOCOL.md).
  Revised 2026-12-03 after review: each link also pins the comparator (model / artifact / calibration version, reason
  codes, pre-calibration model mean); the run's injury read is reused from forward; budget 512 MB with run markers
  kept past the link budget.
- **MF-1's teammate-Out input (revised 2026-12-03, before any holdout data):** the captured `absent_share` of the
  forecast row (item 5, sm-1's rotation-filtered share as of the run), not a sum over Out ids read back from
  `/api/sports/history` - that route 404s for players with no current offer (most Out players) and would count
  season-long absentees at old minutes. The Out ids stay captured for a later candidate.
- **A bounded read path** for the holdout scorer: none of the above has one today.
- **S3 on dev data** can use only inputs 1, 3, 7 rebuilt from prior box scores. Inputs 4, 5, 6 are **blocked: needs capture**. Input 2 is unavailable for W46-W48.
