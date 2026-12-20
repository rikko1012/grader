# cs2-balance-1220: adversarial verification (FACTOR_AUDIT round 12)

Verified 2026-12-20 against `PREREG.md` (e61f3840), fit (e9f4e976) and results (1f9c59a2). Read-only: `score.py` was not re-run,
no admin pull was made, nothing was written to the ops data folder, and `RESULTS.md` is unchanged. Independent code is in
`verify.py`. It has its own raw picks and forecasts loader, hits, MB-1 pools, L10, A-side MB-1 structure, sides, flips and
bootstrap. It reuses only the PREREG-cited canonical-match rule (`data.canon_map`), the live `perf.kills_pmf` / `perf.hs_pmf` and
the `h2h_core` pure rules. Hit rates here are research numbers, not member copy.

## Verdict

| Candidate | Verdict | Gates that fail on their own (B gates re-derived without the B0 coupling) |
|---|---|---|
| MB-1 | **fail confirmed** | A1, A3, B0, B1, B2, B3, B4, C1 |
| F-L10 | **fail confirmed** | A1, B1, B2 |
| H-core | **fail confirmed** | A1, A3, A5, B1, B2 |

Every fail rests on point-estimate signs that reproduce exactly:
- TEST kills dMAE is >= 0 or has an interval spanning 0, so A1 cannot pass.
- The holdout hit difference is < 0, so both B1(a) and B1(b) fail.

I found no defect that penalises a candidate or flatters live. The leakage I did find runs in the candidates' favour, and they
failed anyway (see Issues).

## Process

- **PREREG unchanged.** `PREREG.md` sha256 is `99c0b5bf...6226d` in the working tree, at e61f3840 and in `PREREG.sha256`. It
  has a single commit and no amendment file.
- **Order of events:**
  - PREREG commit 22:48:21 (-06:00).
  - Every raw pull came after it: hltv 22:55, picks from 22:55, finputs 23:04-23:18.
  - feats_A 22:59, hold_feats 23:22:08, then `fit_choice.json` written 23:22:15.
  - Fit commit 23:22:21, `score_ran.marker` 23:22:33, results.json 23:24:50, results commit 23:27:04.
- `fit_choice.json` sha256 `14293705...e03a2` matches `fit_choice.sha256`.
- The fit reads only TRAIN rows: `fit.py` asserts that non-TRAIN `y` is masked.
- **Single run (unverifiable).** The marker cannot prove `score.py` ran only once. The exploratory block was added to
  `score.py` after the fit commit, and `--again` exists. The scoring is deterministic, though, and every gating number below
  reproduces from the saved data with independent code, so a re-run could not have changed the verdict.
- **Post-fit edits.** The only edits after the fit commit are that exploratory block, which touches no gate, and a key change
  in `board.py`. The switch from team id to the pick row's team string in the MB-1 pool was made before the fit, with outcomes
  masked. It follows the PREREG text: "the team comes from the row's team".

## Reproduced: TRAIN fit

| | Results | Mine |
|---|---|---|
| Rows | 64,097 | 64,097 |
| kappa | 6.6518 | 6.651790 |
| L0 g | 0.9963 | 0.996307 |
| MB-1 alpha (TRAIN-MAE argmin) | 0.7 | 0.7 |
| F-L10 tau | 144 | 144 |
| H-core tau | 55 | 55 |

The A-side MB-1 structure, rebuilt from `hist_rows.pkl` with my own grouping, is identical on all 111,333 A rows: defined flag,
R12 and S_A + S_B. Team B's rounds per map from the opponent's `t1r/t1w` equals the row's `t2r/t2w` version (max diff 0).

## Reproduced: evaluation A (candidate minus live, my own match-grouped bootstrap with a different seed)

| Split | Rows / matches | MB-1 dMAE | F-L10 dMAE | H-core dMAE |
|---|---|---|---|---|
| VALID | 26,425 / 2,717 | -0.0042 | -0.0001 | -0.0017 |
| TEST | 20,811 / 2,123 | +0.0041 [-0.0076, +0.0152] | +0.0001 [-0.0026, +0.0028] | +0.0025 [+0.0005, +0.0045] |
| TEST sub-block (Nov 6 - Dec 18) | 9,953 / 1,016 | -0.0001 | -0.0016 | +0.0022 |

- Live TEST MAE is 6.0932. L0's TEST MAE is 6.0910, below MB-1's 6.0972, so C1 fails.
- TEST dLogScore, recomputed on all rows with the live `perf.kills_pmf`, matches RESULTS: MB-1 -0.00013, F-L10 +0.00056 and
  H-core -0.00026.
- `cands.kills_logp` agrees with `perf.kills_pmf` to within 1.8e-4 in log p.
- Mean signed error (TEST) is live +0.287, MB-1 +0.206, F-L10 +0.264 and H-core +0.282, so A4 passes for all three.
- Independent L10 on a random 2,000-row TEST sample equals `feats_A` on 2,000/2,000. None of them includes the row's own match.

## Reproduced: evaluation B (19,512 rows / 516 matches)

**Population and outcomes:**
- The population rebuilt from raw pages has the same id set as `hold_feats.pkl`: 0 rows only in mine, 0 only in theirs.
- The exclusion counts are identical: perf-2 684, perf-2-bo3 723, no route 57, logged after start 78, void 661, open 95, push 169.
- My own hit (`actual > line` vs the pick) disagrees with the saved `hit` on **0 of 19,512** rows.
- The pick's `actual` equals the HLTV-history Maps 1+2 kills/HS for that HLTV match and player on 19,508 rows. The other 4 have
  no HLTV id. There are 0 mismatches.

**First grade:**
- On all 10,800 kills rows the pick row's lambda equals the first forecast's `cm2_live.lambda`.
- The pick's `logged_at` equals the first forecast's `logged_at` (within 120 s) on all rows.
- The highest forecast id used is 309,208, under the 312,583 cutoff.
- The saved pick disagrees with the recomputed live side on 4 rows, which keep the live pick.

**Results:**

| | W-L | Over picks W-L (hit) | Under picks W-L (hit) | Over share | diff (pts) | flips (matches) | flipped: live -> cand |
|---|---|---|---|---|---|---|---|
| live | 10,463-9,049 | 5,358-4,611 (53.75%) | 5,105-4,438 (53.49%) | 51.1% | - | - | - |
| MB-1 | 10,415-9,097 | 5,682-4,983 (53.28%) | 4,733-4,114 (53.50%) | 54.7% | -0.25 [-0.85, +0.31] | 1,160 (232) | 604-556 -> 556-604 |
| L0 | 10,451-9,061 | 5,220-4,485 (53.79%) | 5,231-4,576 (53.34%) | 49.7% | -0.06 | 264 (140) | 138-126 -> 126-138 |
| F-L10 | 10,416-9,096 | 5,443-4,743 (53.44%) | 4,973-4,353 (53.32%) | 52.2% | -0.24 [-0.65, +0.14] | 737 (302) | 392-345 -> 345-392 |
| H-core | 10,437-9,075 | 5,367-4,646 (53.60%) | 5,070-4,429 (53.37%) | 51.3% | -0.13 [-0.36, +0.11] | 416 (150) | 221-195 -> 195-221 |

**Notes on the table:**
- Live overall is 53.62% [52.3, 55.0]. Kills are 5,746-5,054 and HS 4,717-3,995.
- MB-1 by stat: kills -0.75 [-1.52, -0.04] pts, so B4 fails, and HS +0.38.
- MB-1 coverage reproduces exactly, by my own pool code: 45.3% of kills and 43.8% of HS rows, so B0 fails.
- The untimed pool, which is not the PREREG rule, would cover 73.4% / 74.0%.
- MB-1's Over share is 4.66 pts from 50%, against the allowed 1.09 + 3 = 4.09, so B3 fails.
- Every W-L, flip count and Over share matches RESULTS exactly. The intervals differ from RESULTS only by bootstrap seed.
- Holm: my own bootstrap gives A1 one-sided p values of MB-1 0.754, F-L10 0.514 and H-core 0.995. RESULTS has 0.756 / 0.543 /
  0.994 with its own seed. Either set adjusts to 1.0. My B1(a) p values are 0.80, 0.88 and 0.87, which also adjust to 1.0.
- **Untimed MB-1 (exploratory, re-derived with my own pool):**
  - defined on 73.4% of kills and 74.0% of HS rows;
  - W-L 10,387-9,125, diff -0.39 [-1.25, +0.39] pts;
  - 1,804 flips (1,422 to Over), flipped rows 940-864 -> 864-940.

  This matches RESULTS.

## Live baseline reconstruction (re-derived, `verify.py --checks`)

- **R1:** I replayed the saved `cm2_live.features` through `cm2.FIT` on all 19,512 rows: 0 failures.
  - All rows carry `artifact_sha` `6e586047c5b1823a` and model `cm-2`.
  - Every HS row's `lambda_kills` and every kills row's `lambda` equals `cm2_live.lambda` within 0.01.
- **R2:** `hist_rows.lam` equals `baseline.pkl` `cm2_lam12` on 111,747 shared rows. 100% are within 0.05 and the max diff is
  5.7e-14.
- **R3:** I rebuilt the cm-2 tables from `hist_maps.pkl` with the live `cm2.build_tables` and re-projected every kills row.
  - 92.77% of 10,800 kills rows are within 0.5 of the saved lambda.
  - Among the 10,077 rows with saved team and opponent ids, 99.42% are within 0.5. The median |diff| is 0.0038.
  - 723 rows lack an id.
  - This is as reported, and it supports an as-of offline baseline.
- **Picks export serves first grades.** 17,997 of the scored rows were later regraded (`regrades` > 0). Even so, the pick row's
  lambda (kills rows) and its `logged_at` equal the first forecast's on every row.

**Duplicates (exploratory, not gating):** the 19,512 rows are only 8,479 distinct (match, player, prop). Line moves and the two
apps create repeats, and 5,368 (match, player, prop, book) keys have 2 or more rows. The intervals cluster by canonical match, as
the PREREG requires. Using one row per (match, player, prop), the first logged:
- live hits 54.41%;
- MB-1 -0.13, F-L10 -0.25 and H-core -0.05 pts.

They are all still negative, so the duplication does not hide a win.

## Issues found (none changes a verdict)

1. **Own-match leakage, in the candidates' favour and tiny.**
   - On 8 of the 19,512 holdout rows, HLTV dates the match one day before the saved `inputs.day`. Its own Maps 1-2 kills then
     enter that row's L10.
   - In a 400-row H-core spot check, 1 row had its own match among the meetings, for the same reason.
   - Day agreement between HLTV and the saved inputs is 19,476 same day, 24 at +1 and 8 at -1.
2. **Look-ahead from logging time to match day, in the candidates' favour.**
   - On 10,746 holdout rows the match day is after the date the line was logged; first grades can be weeks early.
   - The PREREG's "strictly before the match day" lets L10 and H-core use series played between the first grade and the match,
     which the live first grade could not see.
   - The candidates still lost.
3. **MB-1 and B0.** The freeze-time 72% coverage counted every board player of the match. Under the frozen, timed rule MB-1 falls
   under the 50% floor, so it is "not testable" on B. Its point results are negative anyway, both timed (-0.25) and untimed
   (-0.39, exploratory). The fail does not depend on B0.
4. **R3 coverage.** 723 kills rows lack a saved team or opponent id. They count as R3 misses (92.8%; I re-derived this). H-core
   is undefined wherever the opponent id is missing.
5. **HS rows' `lambda` is the HS projection, not kills.** This is expected. The kills-lambda check was done on kills rows only,
   and R1 already ties the HS rows' `lambda_kills` to `cm2_live.lambda`.
6. **Scope note.** `FACTOR_AUDIT.md` (repo root) gained a Round 12 section, which PREREG section 7 requires on a fail. Its
   figures match the results.

## Board Overs (recounted from the raw board pull `board/board.json.gz`, board_at 2026-12-20 05:23:22 UTC)

- I filtered the raw pull to `market.period == maps12` and stat kills/hs: 105 records, `scout.side` 28 Over and 77 Under.
- The 28 Over keys (match, player, stat, line, platform) are identical to `board_effect.json`.
- The 28 Over names and lines match the agent's list. Each line on both apps counts twice.
- This is a snapshot, and the live board has moved since.
- The 11 MB-1 Under-to-Over flips also match, giving 39 / 66.
- MB-1 is defined on 2 of the 5 matches (BC.Game-FlyQuest and B8-Inner Circle).
- MB-1 failed, so none of these flips is live.
