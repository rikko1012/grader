# NBA minutes-first track: holdout protocol (DRAFT, NOT REGISTERED)

Status, 2026-12-03 (revised after the adversarial review, `logs/model_1203/nba/REVIEW.json`):
- **Not registered.** `REGISTERED_AT = None` and `FROZEN_PARAMS_SHA = None` in `score_holdout.py`. The main session
  registers once capture is live. This agent did not register anything, set no env var, deployed nothing.
- **Code** is on branch `claude/model-nba-1203` (pushed; not merged, no PR):
  - capture nic-1: `sports/model/nba_capture.py`, hook in `sports/model/forward.py`, admin route in `sports/api_model.py`;
  - this protocol, the scorer and the vendored PMF code: `sports/research/nba_mf1/`;
  - tests: `sports/tests/test_nba_capture.py`, `sports/tests/test_nba_mf1_scorer.py`.
  - A copy of `PROTOCOL.md` and `score_holdout.py` sits in `C:/Users/tikic/cs2_scout_ops/logs/model_1203/nba/`; the
    branch copy is the one that counts (registration = a pushed commit of it).
- Flag `SPORTS_NBA_INPUT_CAPTURE`, default OFF.
- **Every dev number below is DEVELOPMENT ONLY.** It comes from snap_1128 (games Oct 24 - Nov 28), which D2 already used.
- **Changed after the review, before any holdout data exists** (no post-registration data was looked at; there is none):
  Underdog balanced lines are scored; MF-1's teammate-Out input is the captured pregame share, not a history-route sum;
  B0 is pinned per row; the data cutoff and the single look are mechanical; run markers gate staleness; own-status
  mapping corrected; freeze guards; B1 added as a secondary comparison; comparison 3 is descriptive only.

## 1. What is being tested

The question: does a minutes-first projection that uses pregame **own status** and **teammate Out** inputs project NBA
props better than the live sm-1 at real offered lines? A secondary question is whether the D2 4b-4 Over-bias correction
changes calibration-in-the-large.

### Models (frozen spec)

| id | what | parameters | fitted where |
|---|---|---|---|
| **B0** | Live sm-1 (artifact `5ec8adf73a6dad18`), pinned per row (section 6): the **pre-calibration model mean** `model_mean` and the stored `p_over` / `p_under` of that forecast | none | live |
| **MF-0** | Minutes-first without captured inputs (S3 "C2"): `E[min]` x rate x `f2` | `DEV_PARAMS` in `score_holdout.py` (table below) | dev FIT window (games before 2026-11-16), frozen now |
| **MF-1** (primary) | MF-0 x captured inputs: `E[min]` x `m_status[own category]` x (1 + `a_min` x `out_share`) x rate x (1 + `b_rate[stat]` x `out_share`) x `f2` | `m_status`, `a_min`, `b_rate`: fitted by `score_holdout.py freeze` with the fixed rule in section 4 | capture window **before** REGISTERED_AT only, frozen by sha |
| **B1** (secondary) | B0's model mean x `m_status[own category]` (the own-status minutes factor on the live base; sm-1 already uses the teammate-Out share for points) | the same frozen `m_status` | as MF-1 |
| **C1b** (secondary, confidence only) | B0's chance with an intercept shift `d[stat]` on logit P(Over \| no push) | `d`: points 0.07338, rebounds 0.10259, assists 0.01912, threes 0.11443 | dev FIT window, frozen now |

MF-0 / MF-1 base parameters (`DEV_PARAMS`, frozen from `s3_dev_candidate.json`):

| stat | h_m (minutes EW half-life, games) | h_r (rate half-life) | k (shrink, minutes) | g_b2b | f2 | pop_rate |
|---|---|---|---|---|---|---|
| points | 2 | 10 | 0 | 1.0189 | 0.9721 | 0.51857 |
| rebounds | 2 | 20 | 0 | 1.0214 | 0.9924 | 0.18504 |
| assists | 2 | 40 | 100 | 1.0104 | 0.9852 | 0.13652 |
| threes | 2 | 10 | 0 | 1.0231 | 1.0139 | 0.0613 |

Inputs and outputs:
- **`E[min]`:** EW mean of the player's prior **played** minutes. A prior game counts only if its start + 4 h <= the
  link's `run_forecast_at`. If the player last played <= 1.5 days earlier, `E[min]` is multiplied by `g_b2b`.
- **Rate:** (EW sum of the stat + k x pop_rate) / (EW sum of minutes + k).
- **Own category:** from nic-1 `own_json` (the ESPN injury report as read by the run):
  - `none`: report fresh and the player not listed; **or** listed with ESPN status `active` / `present = no`
  - `probable`
  - `questionable`: questionable / day-to-day
  - `doubtful`
  - `out`: out / IR / suspended. These rows are excluded from scoring and counted.
  - `listed_unknown`: listed with a status the adapter could not map. Coefficient 1.
  - `unknown`: no fresh report. Coefficient 1.
- **`out_share`:** the captured `row_json.absent_share` of the forecast row: sm-1's own pregame share (EW minutes of
  the player's **rotation** teammates the ESPN report lists Out, / 240; `featurize._team_absence`). It is saved per
  link as of the run, needs no later read, and already excludes long-absent players (rotation = EW minutes >= 20 and
  played within the team's last 3 games). When it is missing (no fresh report) the term is 0 and the row is counted
  (`out_share_unknown_rows`).
  - *Why this changed (review blocker 2):* the draft summed each Out id's EW minutes from
    `/api/sports/history`, which 404s for any player with no current offer (most Out players), and would also count
    season-long absentees at their old minutes. That is a design change made with development reasoning only.
  - The Out ids (`team_out`, `opp_out`) are still captured, for a later candidate.
- **Chance, every model:** P(Over \| no push) of the **frozen sm-1 PMF family** (artifact `5ec8adf73a6dad18`) at the
  model's mean, except B0 (stored chance) and C1b (shifted B0 chance). The family code and artifact are vendored in
  `vendor/` and checked by sha256 before use (`dists.py` `74f7ebe2...`, `sm1_nba.json` `b9453a65...`, both the git
  blobs of main d0f71c0d, line endings normalised).
  - For B1 vs B0 the side comparison uses **B0r** = the same family at B0's model mean, so both sides of that
    comparison go through the same function. The share of rows where B0r and the stored B0 chance pick the same side is
    reported.
  - cal-mi-1 and N4 are **not** replayed (their weights are refit daily). This protocol compares projections and raw
    chances, not the displayed chance.

## 2. Comparisons (registered before any holdout scoring)

1. **Primary.** MF-1 vs B0, game-clustered CIs:
   - (a) projection MAE vs actual on distinct (event, player, stat)
   - (b) side hit rate at the real offered line on prop rows
2. **Vs the book line.** For each model, MAE(model) - MAE(line) on the same distinct rows.
3. **Input value, descriptive only.** MF-1 vs MF-0 MAE difference with CI. **No pass rule**; never worded as a result
   on its own. (Dev: MF-0 was already worse than B0, so MF-1 must first recover that deficit.)
4. **Secondary: own status on the live base.** B1 vs B0 with the same pass-rule table as the primary (MAE vs B0's model
   mean; side vs B0r). Reported as secondary; it cannot make the primary verdict.
5. **Secondary (confidence only).** C1b vs B0 on the Over gap (mean P(Over) - actual Over rate) and log loss.
   C1b is never reported as better picking.

Reported separately for every model, per stat and pooled:
- projection error and bias
- side accuracy (pushes excluded and **counted separately**)
- calibration slope (logistic, with CI) and log loss - calibration and selection are reported in separate blocks
- coverage: every drop reason with its count (section 6). The denominator is offered standard lines that carry an
  sm-1 forecast; lines sm-1 never forecast are outside this test
- payout-aware view: SIMULATED units only; a flat unit on the model side; a win pays 1/p* - 1 with p* = 0.5345 (gp-1 C
  band) and separately p* = 0.5774 (PrizePicks 2-pick power, 3x)

## 3. Pass rule (decided now)

| Result | Rule |
|---|---|
| Projection pass | Pooled MF-1 - B0 MAE: CI upper bound < 0, **and** no single stat with CI lower bound > 0. |
| Side non-inferior | Pooled MF-1 - B0 side hit: CI lower bound > -1.0 point. |
| Side pass | Pooled MF-1 - B0 side hit: CI lower bound > 0 (reported; not required). |
| **Demonstrated incremental projection value in this tested sample** | Projection pass **and** side non-inferior, at a stop where both minimum sizes were met. |
| **"No demonstrated incremental value in this tested sample"** | Anything else, including any result at the 45-day stop below the minimum sample ("underpowered"). Never worded as "adds nothing". |
| B1 | Same table, secondary. |
| C1b | A calibration-in-the-large change: Over-gap CI and log-loss difference CI. It cannot pass as a picking improvement. |

- Calibration, coverage and payout results never decide a pass. A confidence change is not an accuracy improvement.
- CIs decide, never point estimates. No better-prediction claim is made from any result here.

## 4. Fit rule for MF-1's captured-input coefficients (fixed now, run before registration)

`python score_holdout.py freeze --bundle B --fit-end T` reads only the sealed bundle B and only games that started
before T. It refuses if T > REGISTERED_AT (once set), if the bundle was pulled less than 48 h after T, or if the fit
window is thinner than **7 days of capture runs and 50 games with a played actual** before T.

- **Rows:** the same row builder as scoring (section 6: standard lines, pregame, B0 pinned, a clean run marker <= 3 h
  before tip, played games only).
- **`m_status[c]`** for c in probable / questionable / doubtful: (sum actual minutes / sum `E[min]`) in c, divided by
  the same ratio for `none`. Needs n >= 30 rows, else 1.0. With no `none` rows the ratio is undefined: every
  coefficient is 1.0 and `a_min` is 0 (reported as `base_none_ratio: null`).
- **`a_min`:** OLS slope of (actual minutes / (`E[min]` x `m_status`) / base - 1) on `out_share`. Needs n >= 200, else 0.
- **`b_rate[stat]`:** OLS slope of (actual per-minute stat / rate - 1) on `out_share`. Needs n >= 200, else 0.
- **Units:** minutes terms on distinct (event, player); rate terms on distinct (event, player, stat) - one row when
  PrizePicks and Underdog both list the prop.
- **Output:** `frozen_params.json` beside the bundle, with the bundle sha, counts per category, and join coverage
  (links before T vs scored rows, so an id mismatch shows before registration). Its sha256 goes into
  `FROZEN_PARAMS_SHA` at the same time as `REGISTERED_AT`.

## 5. Holdout window, stopping rule and the single look

- **Holdout population:** games with REGISTERED_AT < start_utc <= **END_AT = REGISTERED_AT + 45 days**. The scorer
  raises if REGISTERED_AT is None, and raises again if any row it would score started at or before REGISTERED_AT.
- **Minimum:** >= 150 distinct games **and** >= 8,000 settled (non-push) standard prop rows (PrizePicks standard +
  Underdog balanced, all four stats).
  - Size check (DEVELOPMENT ONLY): dev TEST had 7,162 settled prop rows in 88 games with both platforms (~81 per game),
    so 150 games give ~12,000; 8,000 is reached near 100 games. With Underdog dropped (the draft's bug) it would have
    needed ~180 games.
- **Scheduled checks:** REGISTERED_AT + 7, 14, 21, 28, 35, 42 days, and END_AT.
- **Data cutoff (derived, never chosen):** the **first** scheduled check C at which the games starting in
  (REGISTERED_AT, C] reach both minimums; if none does, END_AT (verdict "underpowered"). A check is evaluated only once
  C + 48 h has passed both on the real clock and in the bundle's pull time (box scores settled). Games after the cutoff
  are never scored.
- **Frozen data file:** `pull` -> `seal` writes one deterministic gzip bundle; its sha256 is printed and written into
  the receipt. `freeze`, `status` and `score` read only a sealed bundle.
- **No peeking:** `status` and `score` without `--final` print counts and drop reasons only (no hit rate, MAE, bias or
  Over rate). `score --final` prints metrics only when the cutoff is determinable as above; otherwise counts only.
  A clock later than the real one is refused (the draft's `--now` is gone).
- **One scoring look:** the first `score --final` past the cutoff writes `holdout_result.json` and
  `C:/Users/tikic/cs2_scout_ops/logs/model_1203/nba/holdout_receipt.json` (bundle sha, scorer sha, frozen-params sha,
  result sha, cutoff). A second `--final` refuses; `--final --rerun` is allowed only with the **same** bundle and must
  reproduce the receipt's result sha byte for byte, else it refuses.
- **Size reference (DEVELOPMENT ONLY):** 7,162 prop rows / 4,370 distinct / 88 games gave pooled CI half-widths of
  about 0.015 points of MAE and about 1.3 points of side hit.

## 6. Pregame inputs, line matching and drops

- **Inputs:** nic-1 links. The flag must be on in production before the fit window starts.
  - Each link carries: `run_forecast_at` and `logged_at`; the injury read (`report_read_at`, `report_state`); own
    status; Out ids; a feature-row subset by `data_version` (with `absent_share`); the offer revision
    (`offer_record_id`, platform, stat, scope, variant, line, sides); the stored forecast id and its sm-1 outputs with
    `model_version`, `artifact`, `calibration_version`, reason `codes` and the pre-calibration `model_mean`.
  - Links are written every run, change-only; the report read time is stored but not part of the change test. A `runs`
    table holds one marker per forecast run (time, read time, report state, offers seen, links written / unchanged,
    budget_skipped, errors).
- **Pregame rule:** the **last** link per (event, player, stat, platform) with `logged_at` < start and
  `run_forecast_at` < start. Others: `not_pregame`. History games count only when start + 4 h <= `run_forecast_at`.
  Never post-game lineups or DNP lists as inputs.
- **Run-marker rule (fixed now, X = 3 h):** the last run marker with `run_forecast_at` < start and `logged_at` < start
  must exist, be no earlier than the link's own run, be <= 3 h before the start, and record `errors = 0` and
  `budget_skipped = 0`. Otherwise the row is dropped and counted (`no_run_marker_before_start`,
  `last_run_gap_over_3h`, `last_run_errors`, `last_run_budget_skipped`).
- **B0 pin:** `model_version = sm-1`, `artifact = sm-1:5ec8adf73a6dad18` exactly (no `+tw-1`, no `tw-1` code),
  `calibration_version` = the artifact's own `cal-1:c,s` for that stat, and `model_mean`, `p_over`, `p_under` present.
  Otherwise dropped and counted (`b0_model_version`, `b0_artifact`, `b0_calibration_version`,
  `b0_mean_or_chance_missing`). `SPORTS_FIX_PROJ_MEAN` changes only the stored `projection_mean`, not `model_mean` or
  the chances, so it does not void rows; rows carrying `proj_mean:pmf` are counted in the output.
- **Line:** the exact line of that link's offer revision. PrizePicks or Underdog; scope `full_game`; variant
  `standard`, `balanced` or `main` (the ordinary line; gradecheck's definition). Goblin / demon / alternate /
  one_sided / ladder_rung / missing variant are dropped and counted by name.
  - One row per (event, player, stat, platform) for side metrics; distinct (event, player, stat) for projection
    metrics (the earliest-id row).
  - Pushes (value == line) are excluded from side metrics and counted (`pushes_excluded`, `final_counts.pushes`).
- **Actuals:** ESPN box via `GET /api/sports/history?league=nba&id=<player>`, pulled read-only for every captured
  **prop** player (paged capture route, 500 rows a page). A 404 is recorded per id; timeouts / 5xx get 3 attempts with
  backoff and are then recorded as `error`. Rows are dropped and counted separately: `history_not_found_404`,
  `history_pull_error`, `history_missing`, `pending` (game not yet in the box), `dnp_void` (in the box, did not play:
  pick'em void), `mf_not_scorable` (< 5 prior played games).
- **Clustering unit:** game (`event_id`). 1,000 bootstrap draws, seed 1203, 95% percentile CIs.

## 7. Capture storage and run cost (nic-1)

- **Measured** (`test_bytes_per_link_bounded` and a synthetic benchmark of the recorder, 2026-12-03):
  - ~1.8 KB per link in the worst case (every link with a new row subset); ~0.96 KB per link with one row subset per
    four links (22,340 links, 21.4 MB).
  - Recorder cost per run: 0.17 s for 2,400 offers, 0.48 s for 6,000 offers; peak RSS +8 to +10 MB over the
    process baseline (SQLite page cache and the per-market buffer). The injury report is now decoded once per run
    (forward's read is reused), so the capture adds no store read.
- **Estimate:** 1,000-3,500 links/day -> ~1-6.3 MB/day.
- **Budget:** `SPORTS_NBA_INPUT_CAPTURE_MAX_MB`, default **512**. Links and rows stop at 97% of it (~497 MB: >= 79
  days at the high estimate, covering the minimum 7 days before registration + 45 days + 2 days to settle with margin);
  run markers may use the last 3%, so a budget stop is visible per run (`budget_skipped`) and voids the affected rows
  by the run-marker rule. At 100% everything is skipped and counted (`meta.budget_skipped`, `meta.runs_skipped`).
  Nothing is ever deleted; the tables are append-only by trigger.
- **Disk:** `sports/RETENTION.md` (2026-10-24) describes a 5 GB disk; `sports/worker.py` (2026-11-05) describes the
  data on a 105 GB disk. Not verified live. On 5 GB, 512 MB is ~10% of the disk; check free space before turning the
  flag on (`/api/sports/admin/ops` storage) and lower the budget if it is the 5 GB disk.
- **Retention:** `model/nba_capture.db` is listed under "Never destroyed" in `sports/RETENTION.md`; no sweep deletes
  under `model/`.
- **Load:** no member request path. Call sites: `forward.py` (the EXCLUSIVE `model-forward` job, a child process) and
  the admin route `GET /api/sports/admin/model/nba-capture` (ADMIN wildcard, LIMIT <= 500, read-only `mode=ro`
  connection, closed per request). Concurrent admin reads never block the writer (WAL; tested with 16 reader threads).
  With the flag off the cost is one env check per run.
  - load700 (`test_700_members_byte_identical_with_capture_on_and_admin_reads`, fixture world): 700 members at once on
    the member model route while 4 admin threads page the capture and the recorder writes (2,000 new links, then
    unchanged passes) through the whole member window: all 200, no
    member request reads the capture, member bodies byte-identical with the flag on and off.

## 8. Development results (DEVELOPMENT ONLY: not evidence for any claim)

Split: FIT = games before 2026-11-16; TEST = Nov 16-28. TEST size: 88 games, 4,370 distinct player-game-stats, 7,162
settled prop rows. Pooled over the four stats; game-clustered 95% CIs.

| | B0 (live sm-1) | C1 (mean factor) | C1b (logit shift) | MF-0 / C2 (minutes-first) |
|---|---|---|---|---|
| MAE vs actual (line MAE 2.543) | 2.567 | 2.570 | = B0 | 2.590 |
| Minus B0 MAE | - | +0.003 [+0.001, +0.005] | - | +0.023 [+0.008, +0.039] |
| MAE minus line MAE | +0.024 [-0.005, +0.055] | +0.027 [-0.001, +0.056] | - | +0.047 [+0.017, +0.080] |
| Bias (mean - actual) | -0.19 [-0.33, -0.06] | -0.14 [-0.26, -0.01] | - | -0.10 [-0.24, +0.04] |
| Side hit at offered line | 52.9% [51.4, 54.4] | 52.8% [51.2, 54.4] | 52.8% [51.2, 54.4] | 53.4% [51.9, 54.9] |
| Minus B0 side hit | - | -0.1 [-0.5, +0.4] | -0.1 [-1.0, +0.7] | +0.5 [-0.9, +1.8] |
| Over gap (mean P(Over) - actual) | -3.05 [-4.78, -1.48] | -2.40 [-4.12, -0.75] | -1.13 [-2.81, +0.48] | -2.05 [-3.77, -0.38] |
| Log loss minus B0 | - | -0.0008 [-0.0013, -0.0002] | -0.0015 [-0.0028, -0.0002] | +0.0032 [-0.0004, +0.0065] |
| Calibration slope | 0.36 [0.19, 0.53] | 0.36 [0.20, 0.52] | 0.36 [0.19, 0.52] | 0.29 [0.13, 0.46] |
| Sim. units / prop at p* .5345 | -0.010 [-0.036, +0.017] | -0.012 [-0.040, +0.016] | -0.012 [-0.040, +0.018] | -0.001 [-0.031, +0.026] |

Notes:
- **Coverage:** 7,667 / 7,667 TEST prop rows that carry an sm-1 forecast were scorable by every model; all had >= 5
  prior played games. Offered lines sm-1 never forecast are not in this denominator. Dev rows include both platforms
  (snap_1128 prop rows: Underdog 11,696, PrizePicks 9,604).
- **Minutes:** `E[min]` MAE 4.1 min with either half-life 2 or 3. EW minutes run 0.4-0.6 min low on played games.
- **What dev shows:**
  - Minutes-first **without** the captured inputs (MF-0): no demonstrated incremental value in this tested sample. Its
    MAE CI vs sm-1 is above 0; its side hit is not distinguishable.
  - The mean-factor correction (C1) under-corrected the TEST bias (still -0.14 [-0.26, -0.01]) and barely moved the
    Over gap. **Whether the remaining gap is a skew effect was not tested.**
  - The chance-level shift (C1b) brings the pooled Over-gap CI to include 0 and lowers log loss slightly. That is a
    confidence / calibration change, not better picking: side hit is unchanged, and threes side hit is
    -2.5 [-4.5, -0.6] in dev.
- **S1 lead "registered features barely move the projection" (DEVELOPMENT ONLY):** pre-declared rule: **REFUTED** (on
  the back-solved points term); post-hoc review: **unresolved** (the back-solve fails its sanity check on 16.4% of
  rows; the exact history-only points term's flip CI [7.9, 10.5]% straddles the 10% threshold and is a lower bound).
  Rebounds and assists: **confirmed (size claim only)**. Points must not be described as "barely moved".
- **What dev cannot show:** the value of own status, the captured teammate-Out share at the forecast time, or lineups.
  Those are **blocked: needs capture**.

## 9. Registration checklist (main session, in this order)

1. Owner decision to deploy `claude/model-nba-1203` and set `SPORTS_NBA_INPUT_CAPTURE=1` on the sports service. Not
   done by this agent.
2. Confirm capture (day 1): `GET /api/sports/admin/model/nba-capture?limit=5` and `?kind=runs&limit=5` show rows,
   `report_state: fresh` on game days, `errors: 0`, `meta` without `errors` / `budget_skipped`; model-forward duration
   and peak RSS within the prior week's range.
3. After >= 7 days and >= 50 games: `pull --out D`, `seal --data D --out D/bundle_fit.json.gz`,
   `status --bundle ...` (join coverage, drop reasons), then `freeze --bundle D/bundle_fit.json.gz --fit-end T`
   (T at least 48 h before the pull).
4. Set `REGISTERED_AT` (>= T and >= the time of the commit) and `FROZEN_PARAMS_SHA` in `score_holdout.py` - the only
   two lines that change. Record both and the file's new sha256 here, commit and push, post the sha to coordination.
5. Weekly: `pull`, `seal`, `status` (counts only). At the first check where `status` shows the cutoff is settled:
   `score --bundle <sealed> --final`, once.

## 10. Known limits

- B0 is sm-1's **raw** output. The displayed chance (cal-mi-1 M mode, about 87% market for points) is not compared.
- ESPN's fantasy GTD designation and near-tip lineup flags (pgn-1 `pregame_news.db`) are not linked and not used.
- An offer withdrawn before tip (for example a player ruled out late) keeps its last link; run markers do not list the
  offers they saw. If the player then does not play, the row is a DNP void; if he plays, the last captured status is
  used.
- The forward cadence (~30-46 min) means a status change in the last hour before tip can be missed; the run-marker
  rule bounds the gap at 3 h but does not correct for it.
- The history route returns the player's recent games only (60 in a sample read); enough for the half-lives used.
- History files are refreshed only while the player is on the board. A player who leaves the board after his last
  captured game (for example, hurt in that game) can keep that game `pending` in every later pull. Such rows are
  dropped and counted (`pending`) and are missing for every model alike, so they shrink the sample but do not tilt the
  comparison. How often this happens is not known before capture runs.

## 11. Versions

- `score_holdout.py` sha256 (LF-normalised = the git blob content; a raw `sha256sum` of a CRLF checkout differs):
  `e311112308f3b4284827696d150eb979bd7c9ec0b4046e895a30eba2e1bbeeea` (draft, unregistered). At registration only the
  `REGISTERED_AT` and `FROZEN_PARAMS_SHA` lines change; record the new sha here. Every result prints `scorer_sha256`.
- Draft before the review: sha `790235f4a822aaf0819595d74611d9acf6942a3e3893efd254b0af8b94892f66` (superseded; kept as
  `logs/model_1203/nba/score_holdout.draft_790235f4.py`).
- Dev evidence: `s3_dev_candidate.py` (sha `55402b0a...`) -> `s3_dev_candidate.json` (sha `63d40259...`);
  `s1_feature_movement.py` -> `s1_feature_movement.json` (in `logs/model_1203/nba/`).
