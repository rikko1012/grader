# cs2-balance-1220: pre-registration (FACTOR_AUDIT round 12)

Written 2026-12-20 (UTC) BEFORE any candidate below was scored on any window. Research only: no live grade, chance, side,
letter, stake, flag or member page changes. This file is never edited after its commit. Any change is a separate dated
`PREREG_AMEND<n>.md`, allowed only under section 9.

**Nothing has been scored yet.** At commit time the only numbers looked at are:
- row and coverage counts (section 6);
- the motivating live-board sums quoted below, which come from unsettled lines and carry no outcome.

## 1. Question and the three candidates

All three candidates touch the live CS2 **Maps 1-2 kills** projection. Headshots follow through the live HS-per-kill path
(section 2). Each candidate is tested **alone**; no combinations are tested.

Motivation, as observed on the live board on 2026-12-20 and passed to this study (lines unsettled, no outcomes):
- BC.Game vs FlyQuest: the sum of all 10 players' Maps 1-2 kill projections was 272.3, against 296.7 for the same players'
  last-10 averages (ratio 0.918);
- NAVI Junior vs QUAZAR: ratio 0.952;
- B8 vs Inner Circle: ratio 0.985;
- the board stood at 79 Under / 30 Over.

### MB-1: match kill balance

**Hypothesis.** cm-2 docks every player by his opponent's "kills given up" factor (`log_current_opponent_factor` = the
opponent's refit D, and `log_opponent_allowance_ratio`). When both teams concede little, both sides are docked at once. In a
match, one team's kills are the other team's deaths, so the match's projected total kills then fall below what the expected
rounds imply.

**Deaths and rounds.** The live model has no separate deaths projection. MB-1 does not add one, because that would count the
opponent's defence twice: it is already inside each lambda through D and the allowance ratio. Instead MB-1 makes the two
sides consistent by identity:
- team B's projected deaths = team A's projected kills, and the reverse;
- the match's total projected kills = kills per round x projected rounds.

Notation for one match, teams A and B, with the five players of each team:
- `lam_i` is the live cm-2 Maps 1-2 kills projection of player i;
- `S_A = sum over A of lam_i`, and `S_B` likewise.

**Projected rounds, Maps 1-2.** These are cm-2's own shrunk rounds-per-map inputs (cm1.features), taken from any player's saved or
reconstructed inputs; they are team-level and identical across teammates:

    trpm_A = (t1r + 21.74 * 10) / (t1w + 10)        (team A's own historical rounds per map; t1r, t1w from cm-2 inputs)
    trpm_B = the same for team B (= orpm in team A's players' inputs)
    R12    = trpm_A + trpm_B                         (two maps)

**Kills per projected round,** fitted on TRAIN only (section 4). The sums run over TRAIN matches where MB-1 is defined, and
`Y_match` is the actual Maps 1-2 kills of all ten players:

    kappa = sum(Y_match) / sum(R12)

**Correction:**

    T     = kappa * R12                              (target match total = A's kills + B's kills = B's deaths + A's deaths)
    m     = T / (S_A + S_B)
    lam_i' = lam_i * m ** alpha                      (all ten players; alpha in [0, 1])

- The live model's split between the teams is kept: `S_A / (S_A + S_B)`.
- Team A's new projected kills, `S_A * m^alpha`, are by construction team B's new projected deaths.
- With alpha = 1 the match total equals `kappa * R12` exactly.
- `alpha` is chosen on TRAIN from {0.0, 0.1, ..., 1.0} by the lowest TRAIN kills MAE (player rows). A tie goes to the smaller
  alpha. alpha = 0 is the live projection, so it cannot pass.
- **Defined** only when both teams have exactly 5 players with a cm-2 kills projection (section 5 says from which source). Otherwise
  the live projection is kept for every row of that match.

**Control L0 (diagnostic, never promotable):** a plain level multiplier, `lam_i' = lam_i * g`.
- `g = sum(y) / sum(lam)` on TRAIN rows of MB-1-defined matches;
- applied to the same rows MB-1 is defined on.

MB-1 must beat L0 (section 7, gate C1), so that a pass cannot come from a global level shift. A global level correction already
failed on 2026-11-09, and round 11's TT was barred as correlated by construction.

### F-L10: last-10 Maps 1-2 average blend

The card's "last 10" figure (`cs2_scout.recent_form`, `last10`), rebuilt from HLTV history strictly before the match day:
- **Usable series:** his HLTV series (match ids) in the 365 days before the match day, with both Map 1 and Map 2 played
  and his kills recorded.
- **Order:** newest first, by date and then by match id.
- **Selection:** his last 10 such series. When tonight's environment (LAN / online) is known and he has 5 or more usable
  series in that environment, only those count, otherwise all of them do.

`L10` is the mean of their Maps 1-2 kill totals and `n` is the number of series used (1 to 10). With `n = 0` the candidate is
undefined and live is kept.

    lam' = lam + (n / (n + tau)) * (L10 - lam)

`tau` is chosen on TRAIN from {1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, inf} by the lowest TRAIN kills MAE. A tie goes
to the larger tau, and tau = inf is live.

Note: round 3's R3-form (Oct 10) used the last 10 series' kills per round against perf-2's rate. This candidate uses the Maps 1-2
kill average the card shows, blended into cm-2.

### H-core: roster-core head-to-head blend

This uses the owner's rule (2026-11-20) and the pure functions of `h2h_core.py`, applied to HLTV history strictly before the
match day.

**Opponent's current five:**
- the opponent team id's newest HLTV series before the match day, no older than 60 days;
- the five players with the most maps there, and exactly 5 of them;
- when 3 or more of the five have since played a newer series for another team id (`h2h_core.moved_players`, series before
  the match day only), there is no core.

**Meetings:** his series in the 365 days before the match day in which at least 3 of those five played on the side against
him, with both Map 1 and Map 2 played. Team ids and names are ignored, and series where they were his teammates never count.

`H` is the mean of his Maps 1-2 kills over the meetings and `n_h` is the number of meetings. With `n_h = 0` the candidate is
undefined and live is kept.

    lam' = lam + (n_h / (n_h + tau)) * (H - lam)

`tau` uses the same grid and tie rule as F-L10.

Note: hc-1 (2026-11-20) tested a residual form of the same meeting set and rejected it. This is the level-blend form.

### Headshots, all candidates

HS Maps 1-2 follows the live hs-cm2 path:
- `lam_k'` = the candidate's kills projection;
- `hs_per_kill` = cm1.hs_ratio of the same inputs, unchanged;
- distribution: `perf.hs_pmf(lam_k', "12", hs_per_kill, kappa=100, c=1.4756515691194962)`.

No candidate refits any HS parameter.

## 2. Live baseline

- **Kills Maps 1-2 (`perf-cm2`).**
  - Projection: `lam = cm2.projection(...)["lambda"]`, with cm2_model.json artifact `6e586047c5b1823a` and fit through
    2026-09-30.
  - Distribution: normal, sd = 1.4757 x sqrt(lam), cut at the line by `grader.p_three` (whole lines have a push band).
  - Side: Over if P(Over) > P(Under), which for kills is lam > line. The kills cap (22-78%) clamps the chance, never the side.
- **HS Maps 1-2 (hs-cm2).**
  - Distribution: `perf.hs_pmf(lam_k, "12", hs_per_kill, 100, c=1.4757)`.
  - Side: Over if sum P(Y > line) > sum P(Y < line).
- **Out of scope** (counted, never scored): perf-2, perf-2-bo3 and legacy routes; Map 1 and Maps 1-3 lines.

### Reconstruction checks (run before any outcome is read; thresholds frozen here)

- **R1, saved replay (B).** For every holdout row, the saved `inputs.perf.cm2_live.features` are put through cm-2's
  arithmetic (intercept + standardized coefficients, `exp`) and must reproduce the saved `cm2_live.lambda` within 1e-6
  relative error.
  - For kills, the saved row lambda must equal `cm2_live.lambda` within 0.01.
  - For HS, the saved `lambda_kills` must equal `cm2_live.lambda` within 0.01.
  - Failing rows are excluded and counted. If more than 1% fail, stop (section 9).
- **R2, offline rebuild (A).** The cm-2 tables are rebuilt on the extended extract with the `baseline.py` code.
  - The rebuilt `cm2_lam12` must equal `baseline.pkl`'s value within 0.05 kills on at least 99% of the shared rows
    (2025-11-01 .. 2026-11-05).
  - The local extract rows must match the `/admin/hltv_export` rows on the overlap window 2026-10-06 .. 2026-11-05, keyed by
    (match, map number, player, kills, HS), on at least 99%.
- **R3, offline vs saved (B).** For holdout kills rows, the offline cm-2 lambda (extended extract, same player / team /
  opponent ids, match day, environment) must be within 0.5 kills of the saved lambda on at least 90% of rows. Median |diff|
  is also reported. This shows that the history the L10 / H-core inputs come from is the history the live model saw.
- **R4, reported only (not a gate).** Agreement between offline `L10` and the saved card value `factors.recent_avg` where
  `recent_n` = 10, as the share within 0.5 kills. Before 2026-12-05 the card could include BO3.gg numbers.

## 3. Data (frozen bounds)

### History, for evaluation A
- **Local extract:** `cs2_scout_ops/data/cs2_full` (match days 2024-01-09 .. 2026-11-05). sha256:
  - `work/player_map.csv.gz` `3e880813a1547e2215241d3cce452d7dbca9997b1b61c3414c5d9633528310dd`;
  - `work/team_match_ctx.csv.gz` `06f3509f82edf56b9a441e7cc6279ea99575eddc237a909919b73ad36b453d7d`;
  - `proj_full/baseline.pkl` `5a7a68d9161a8c0d2173c4946ef03ea9bfa7c09dfae5171fbb91131650ca3f61` (115,698 series-player
    rows; 111,747 with cm-2 lambda; 11,554 matches, 10,170 with all ten players; match days 2025-11-01 .. 2026-11-05).
- **Extension:**
  - Source: `/admin/hltv_export`, read-only, through `cs2_scout_ops/opsget.py`, in date windows of at most 31 days, one call
    at a time with about 1 s between calls.
  - Windows: 2026-10-06..2026-11-05 (overlap check only), 2026-11-06..2026-12-06 and 2026-12-07..2026-12-18.
  - Rows dated up to 2026-11-05 come from the local extract, and rows from 2026-11-06 from the export.
  - Derived columns (rounds, complete scoreboard, kills conceded, hs_ok, lineups) follow
    `research/proj_cs2_full_2026_11_05/features.py` (`load_maps`) and `make_fixture` rules.
  - Each pulled file's sha256 is recorded in `DATA.md` before any outcome is read.
  - Fallback: if the export cannot be pulled, TEST ends 2026-11-05 and this is stated.

### Real lines, for evaluation B
- `/admin/picks.json`, paged at 1,000 rows, ids at or below **cutoff_id 53085**. This is the first published grade per line.
- Joined on `pick_id` to its `/admin/forecasts_page.json?inputs=1` record of kind `first`, ids at or below **cutoff_id
  312583**, for the saved `perf` (cm2_live lambda, features, inputs, lambda_kills, hs_per_kill).
- Paged with `/health` between calls; each file's sha256 is recorded in `DATA.md`.

## 4. Evaluation A: history walk-forward

- **Rows:** series-players with a cm-2 lambda (the live route's eligibility) and both Map 1 and Map 2 played.
  - `y` = Map 1 + Map 2 kills;
  - HS: `hs12`, used for HS MAE only.
- **Splits by match day:**
  - TRAIN 2025-11-01 .. 2026-06-30;
  - VALID 2026-07-01 .. 2026-09-30;
  - TEST 2026-10-01 .. 2026-12-18.
- **Why TEST starts 2026-10-01:** it is the first day after cm-2's own fit window. TRAIN and VALID sit inside that fit window,
  so the baseline is in-sample there; this is stated in the results.
- **H-core sub-block:** TEST 2026-11-06 .. 2026-12-18, the days after hc-1's data.
- **Fitting:** kappa, alpha, tau and g are fitted on TRAIN only. VALID is used only for the sign check (A2), and nothing is
  re-tuned after VALID or TEST.
- **Population for dMAE:** all A rows of the split. Where a candidate is undefined, it equals live (difference 0). The same
  dMAE on the rows where it is defined is also reported.
- **Metrics (candidate minus live, TEST):**
  - kills MAE;
  - mean log-score of the actual under the kills distribution, using
    `perf.kills_pmf(lam, "12", c=1.4756515691194962)` (higher is better);
  - mean signed error (y - lam);
  - HS MAE (secondary);
  - all with match-grouped 95% intervals.
- **"Both teams docked" strata (diagnostic):** team A is docked when the D factor applied to its players (cm-2 input `dup` =
  the opponent's refit D) is below 1. MB-1-defined TEST matches are split into both docked / one docked / neither.
  - Per stratum: mean signed error per player row and per match total (10 players), for live, MB-1 and L0, with 95% intervals.
  - Also reported: the same by quintile of `(S_A + S_B) / (kappa * R12)`.
- **Bootstrap:** match-grouped by HLTV match id, 2,000 resamples, `numpy.random.default_rng(20261220)`, clusters sorted,
  percentile intervals. The one-sided p is the share of draws with dMAE >= 0.

## 5. Evaluation B: real-line holdout

- **Population:** first-grade rows meeting all of these:
  - `on_board` 1 or 2; book PrizePicks or Underdog; `test` != 1; standard line type;
  - prop kills or hs; scope 12;
  - live route `perf-cm2`, from the saved forecast's `perf.version`;
  - logged before its listed start;
  - canonical match start from 2026-11-09T00:00Z up to but not including 2026-12-19T00:00Z;
  - status settled with a numeric actual, actual != line (pushes out), pick More / Less.
- **Canonical match and clustering:** the canonical match follows `research/proj_upgrade_2026_12_09/pu_data.py`. The same line
  on both apps is two rows, and intervals cluster by canonical match.
- **Counted, not scored:** unsettled and void rows.
- **Live side:** the saved pick.
- **Candidate side:** recomputed with section 2's functions from the candidate projection and the row's line.
  - The candidate flips the live pick only when its side differs from the side recomputed from the saved live projection.
  - Rows where the saved pick disagrees with its own recomputed side keep the live pick.
  - A candidate projection exactly on the line keeps the live pick.
  - So the graded count never changes.
- **Candidate projections on holdout rows:**
  - **MB-1:**
    - Inputs: the ten players' saved cm-2 kills lambdas (`cm2_live.lambda`) from first-grade forecasts of the same canonical
      match (any book, kills or HS Maps 1-2, `perf-cm2`) logged at or before the scored row's `logged_at`. The latest per
      player is used, and the team comes from the row's team.
    - `R12` comes from the scored row's saved inputs (t1r, t1w, t2r, t2w) and `kappa` / `alpha` from TRAIN.
    - Defined only with exactly 5 + 5 players. There is no offline fill-in for players without a board row.
  - **F-L10 / H-core:**
    - `L10` / `H` are computed offline from the extended HLTV extract, strictly before the match day, using the player's and
      opponent's HLTV ids from the saved inputs.
    - The candidate projection is applied to the saved `lambda_kills`, and HS uses the saved `hs_per_kill`.
- **Metrics:** with match-grouped 95% intervals and the same bootstrap as section 4:
  - side hit rate, live vs candidate: overall, Over-picks and Under-picks separately, and kills and HS separately;
  - the paired difference (candidate - live);
  - number of flipped sides, and hit rate on the flipped rows (live vs candidate);
  - Over share;
  - exact counts and W-L.
- **Calibration, judged separately and never gating:** stated chance of the picked side minus hit, by band (50-55, 55-60,
  60+), for live and candidate.

## 6. Coverage counted before the freeze (no outcome field read)

- **Local picks pull** `picks_1209_cut46485.jsonl.gz`, starts 2026-11-09 .. 2026-12-09, PP/UD board, standard, Maps 1-2:
  - by live source: perf-cm2 16,089 rows (kills 8,873, HS 7,216; 479 match slugs), perf-2 548, perf-2-bo3 581, legacy 57;
  - logged before start: 16,020 perf-cm2 rows;
  - 258 slugs (11,469 rows, 72%) have exactly 5 + 5 board players, which is MB-1's holdout coverage on that part.
  - Rows from 2026-12-10 onward (picks ids 46,486 .. 53,085) are pulled after this commit.
- **History splits, baseline.pkl rows with cm-2 lambda (any format; the Maps 1-2 subset is smaller):**
  - TRAIN 70,644 rows / 7,341 matches;
  - VALID 28,426 / 2,922;
  - TEST up to 2026-11-05: 12,677 / 1,291;
  - TEST from 2026-11-06 comes from the extension.

## 7. Pass rule (frozen; family size 3, Holm across MB-1, F-L10, H-core)

A candidate **passes** only if every gate below holds.

**Evaluation A (TEST unless stated):**
- **A1:** the kills dMAE 95% interval lies entirely below 0, AND the Holm-adjusted one-sided bootstrap p < 0.05.
- **A2:** VALID kills dMAE < 0 (point), with the TRAIN-fitted parameter.
- **A3:** dLogScore >= 0 (point).
- **A4:** |mean signed error| of the candidate <= |live's| + 0.10 kills.
- **A5 (H-core only):** dMAE < 0 (point) on the 2026-11-06 .. 2026-12-18 sub-block.

**Evaluation B (kills and HS pooled, section 5):**
- **B0, testability:**
  - the candidate is defined on at least 50% of holdout rows of each stat;
  - at least 30 flipped rows over at least 10 matches.
  - Otherwise B is "not testable" and the candidate cannot pass.
- **B1:** either of these holds.
  - (a) Significant: the paired hit-rate difference is > 0, its 95% interval lower bound is > 0, and the Holm-adjusted
    one-sided p < 0.05.
  - (b) Non-inferior: the difference is >= 0 (point) and the 95% lower bound is >= -1.0 point.
- **B2:** Over-pick hit and Under-pick hit, each not lower than live's (point).
- **B3:** the Over share is not more than 3 points further from 50% than live's.
- **B4:** neither kills nor HS alone has a difference below -0.5 points (point).

**Control (MB-1 only):**
- **C1:** MB-1's TEST kills MAE < L0's TEST MAE (point), AND MB-1's B hit difference >= L0's B hit difference (point).

**Outcome:**
- **Pass:** a shadow challenger only. It gets a new module behind an env flag (default OFF; cs2_scout.py, grader.py, cm2.py and
  perf.py are untouched), a board preview (sides / letters / stakes that would change, Over / Under split) and a **forward
  confirmation**. That confirmation uses lines starting after this freeze commit, with at least 300 decided kills + HS lines
  over at least 30 matches, judged by B1(b), B2 and B3. Promotion needs the owner's go-ahead.
- **Fail:** nothing moves. The result is appended to FACTOR_AUDIT.md.

## 8. Prior reads of these weeks and related forms (disclosure)

The holdout weeks are **not untouched**. Aggregate live outcomes in them were read by:
- round 9 (audit_1121 holdout, Nov 11-21);
- round 11 (proj-upgrade-1209 TEST, Nov 22 - Dec 9) and the round-9 forward review;
- the Dec 16-17 studies `logs/proj_1217` and `logs/sel_1217`, which used CS2 results through about Dec 16 (CS2 kills ~52-53%
  at real lines).

None of them computed MB-1, F-L10 or H-core, and none of this study's parameters are fitted on holdout rows. All are fitted on
HLTV TRAIN, which ends 2026-06-30.

Related prior failures:
- R3-form, R3-h2h (Oct 10);
- round 8 H06 / H07 (form), H14 (opponent kills allowed), H22 (h2h), B08 (last-10 tape vs projection);
- hc-1 (roster-core H2H residual, 2026-11-20);
- round 11 TT (team total, diagnostic).

MB-1's match-level balance has not been tested before.

## 9. Run procedure and amendments

1. Pull the data (section 3) and record the file hashes in `DATA.md`.
2. Run R1-R4. Outcomes stay masked: the loader drops `actual`, `hit`, `result`, `settled_at`, `clv`, `won`, `y` and `hs12`
   from VALID, TEST and holdout rows until step 4.
3. `fit.py` fits on TRAIN only and writes `fit_choice.json` (kappa, alpha, tau per candidate, g, TRAIN MAEs). That file is
   committed and its sha256 recorded before step 4.
4. `score.py` runs once. It unmasks, scores A (VALID, TEST) and B, and writes `results.json` and `RESULTS.md`.

Amendments:
- Allowed only before step 4.
- Only to fix a data or reconstruction defect: a failed R1-R3, a broken join, or an export that is unavailable.
- An amendment never changes a candidate formula, grid, split, metric or gate.
- After step 4 nothing is re-run with other choices. Anything further is labelled exploratory.

Files: `pull.py`, `data.py` (loader with masking), `cands.py`, `checks.py` (R1-R4), `fit.py`, `score.py`.
