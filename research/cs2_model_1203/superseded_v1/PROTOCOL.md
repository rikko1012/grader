# cr-1 - CS2 rank-direction projection candidate: DRAFT holdout protocol (2026-12-03)

**Status: DRAFT, NOT REGISTERED.** Nothing here is live or shadow-scored. The capture logger is built (branch
`claude/model-cs2-1203`: capture commit `86ed0d9b`, freeze-guard test update `9d315a57`, escaped read-only open + test fix `35506214` (head);
flag `CS2_CR1_CAPTURE`
default OFF) but not merged, deployed or enabled. Merging does not change the live model tag (picklog.py / server.py are
not in `_model_version`'s file list) and the flag is not in GRADE_ENV_SWITCHES.
Registration is done later by the main session: deploy the capture, set `CS2_CR1_CAPTURE=1`, confirm rows arrive in
`/admin/cr1_capture.json`, then write that UTC time into `REGISTERED_AT` in `score_holdout.py` (the only permitted edit to
that file) and record the file's new sha256 here. The holdout clock starts at `REGISTERED_AT`. It is separate from the
cm-1, cm-2, pl-2, fh-1 and kills_1116 clocks; no result of those is pooled with this one.

Every number in sections 2 and 7 is **DEVELOPMENT ONLY** (snap_1128, starts 2026-10-11 .. 2026-11-28; D2 already used this
window). None of it is evidence of an improvement.

## 1. Why this candidate (where the decomposition points)

`slices.py` (rule fixed beforehand in `SELECTION_RULE.md`, ~35 cells over 9 families) found the largest pointing error
mass in **kills, rank direction** (own vs opponent HLTV rank): props where the player's team is the higher-ranked side are
under-projected, and the lower-ranked side over-projected. Kills: rank-fav cell minus the rest of the family -0.765
[-1.182, -0.313], same sign in both dev halves (-0.763 / -0.778); fav - dog -0.714 [-1.121, -0.254]. HS fav - dog -0.298
[-0.564, -0.027]. A descriptive split by live route (not a re-selection;
`s1_rankdir_route.json`) shows the larger gap on **perf-2** (kills -1.29 [-2.15, -0.42]; HS -0.52 [-1.01, -0.02]) than on
perf-cm2 (kills -0.37 [-0.86, +0.16]; HS -0.11 [-0.45, +0.21]). This is consistent with the inputs (perf-2 consumes no
team-strength term; cm-2 consumes Elo own / opp / difference) but does NOT establish the route as the cause: in
development the route is confounded with date and period (the perf-2 rows before Oct 20 are mostly Maps 1-2, i.e. the
period cm-2 took over on Oct 20; from Oct 20 perf-2 is mostly Map 1).

**Fit population vs holdout population (`s3_scope_check.json`).** The perf-2 dev rows B was fitted on are Map 1 1,006
(254 before Oct 20, 196 Oct 20+ early half, 556 late half), Maps 1-2 1,745 (1,164 before Oct 20, 486 Oct 20+ early, 95
late) and Maps 1-3 170. The holdout will be mostly Map 1. On Map 1 alone (all dev, both stats) the live fav - dog gap is
-0.64 [-1.33, +0.06] (relative +5.7% [-0.6, +11.9]; B fitted on Map 1 alone would be 0.029) - same direction, CI touching
0. Every subpopulation's fitted B is positive (0.005 .. 0.038). The book line shows a smaller gap than the live model (kills fav - dog line bias -0.29
[-0.71, +0.15]), so a gain against the live model is more plausible than a gain against the line.

**Low prior, stated now.** Close relatives were tested and rejected: H01 (Elo difference multiplier fitted on HLTV history,
FACTOR_AUDIT round 8), B02 (market favourite / underdog cohorts, board-fitted, judged on staked hit), kills_1116 S1 (linear
market-strength multiplier on cm-2 kills: MAE -0.001 [-0.010, +0.008]). cr-1 differs in input (HLTV rank of BOTH teams,
not Elo or market), form (sign of rank order) and route (perf-2 only). Post-hoc observation (dated 2026-12-03, after the
pick, not used to choose): where rank direction and market favourite disagree, the kills bias follows the market
(rank-dog / market-fav -1.10 [-2.27, -0.02]; rank-fav / market-dog -0.19 [-1.42, +1.03]); `s1_extra.json`. The market arm
is carried below as a reference with no pass weight.

## 2. Frozen candidate spec

Code: `cr1.py` (sha256 `3f0161e2...4c2b39d5`, HASHES.txt). For the chance it imports `perf_frozen_86ed0d9b.py`, a byte
copy of the live `perf.py` at commit 86ed0d9b (sha256 `15f3d77b...2cb974`), so a later perf.py change cannot move the
candidate's chance. If the live perf-2 SPREAD / probs / hs_probs change during the holdout, the holdout stops (s.5).
- **d** = +1 if the player's team is ranked and (the opponent is unranked or own rank < opponent rank); -1 if the opponent
  is ranked and (own team unranked or opponent rank < own rank); 0 otherwise (both unranked, equal, an HLTV team id
  missing, or no snapshot).
- **Ranks:** the latest stored HLTV `team_rankings` snapshot dated strictly before the match day (UTC); a team absent from
  that snapshot is unranked. Same rule in development (`build_dev.py rank_asof`) and in the capture (`cr1_capture.py
  _read_ranks`). Production's own `inputs.opp_rank` uses the latest snapshot at forecast time; it is NOT used.
- **Projection:** lam' = lam x (1 + B x d) on props whose live projection source is `perf-2` (today: Map 1, Maps 1-3, and
  Maps 1-2 lines cm-2 cannot forecast). Every other prop is unchanged and out of the holdout. HS: the same multiplier (HS =
  kills x HS per kill).
- **B = 0.0235** (frozen; `frozen_constants.json` cr1_B 0.023455, OLS of e = clip(actual / lam - 1, -1, 2) on d with an
  intercept that is never applied; all 2,921 perf-2 dev props, 218 matches). **Fit-window rule:** fitted once on the dev
  window; never refitted during the holdout.
- **Chance (second):** kills = the live perf-2 discretised normal with sd = SPREAD[(kills, scope)] x sqrt(lam'); HS =
  `perf.hs_probs` with lam_kills' = lam_kills x (1 + B d) and the live HS per kill. No recalibration, no cap change.
- **Side:** the live side, flipped only when lam and lam' sit on opposite sides of the line (lam' exactly on the line keeps
  the live side).
- **Placebo (registered with it):** same magnitude, direction s = +/-1 from sha256("cr1-placebo|<match>|<team>") byte 0
  (even = +1): lam_p = lam x (1 + B x s x |d|).
- **Reference arm (no pass weight):** lam x (1 + 0.188 x (p_win - 0.5)) where a market price exists (p_win = forecasts.p_win).

## 3. Comparisons (paired, same props)

1. cr-1 vs the live model (published lam, published side, published raw chance).
2. cr-1 and the live model vs the book line: MAE(model) - MAE(line) at the offered line.
3. Placebo vs the live model (validity control).
4. Reference market arm vs the live model (reported only).

## 4. Primary metrics and pass rule (decided now)

PASS requires ALL of:
- **P1 projection:** paired MAE(cr-1) - MAE(live) on the holdout props, match-clustered 95% CI upper bound < 0.
- **P2 side:** paired side-hit difference cr-1 - live at the real offered line, point estimate >= 0.
- **P3 validity:** the placebo does NOT meet P1.
- **P4 premise:** the live model's fav - dog bias on the holdout is negative (point estimate) - the lead replicates.

A PASS makes cr-1 a candidate for an owner preview (flag, default off). It is never a promotion by itself, and the chance
change it implies needs the owner's preview (Nov 5 rule).

Reported separately, no pass weight: bias; paired squared-error difference; fav - dog bias gap of each arm; MAE vs line;
calibration slope of the raw Over chance (live vs cr-1; a confidence change is not an accuracy improvement); side hit by
stat and scope; flips and their hit; coverage (captured props, d != 0 share, refused rows by reason); payout-aware view =
hit vs the pick'em break-even (2-pick power 3x: 57.74% per leg) and **simulated** even-money units, labelled simulated.

**"No demonstrated incremental value in this tested sample"** = P1 fails (CI upper bound >= 0), or P2 or P4 fails, or the
placebo meets P1 (the test cannot separate the candidate from noise). It is never written as "adds nothing".

## 5. Holdout size and stopping rule

- Population: perf-2-route distinct props whose game STARTS after `REGISTERED_AT`, with a pregame capture row.
- Minimum: **150 distinct matches and 2,000 distinct props**. Stop and score ONCE at the first of **300 matches or 120
  days** after `REGISTERED_AT`. The scored sample is fixed by rule: matches whose canonical start is before
  REGISTERED_AT + 120 days, then the first 300 of those by start (ties by match key). Either stop is scored 3 days after
  it (the 300th match's start, or day 120) so earlier games can settle; a match that is still unsettled then could in
  principle displace the 300th, so the stop is scored ONCE, at the first scorer run after the grace, and that output
  is the result.
- If the live perf-2 chance (SPREAD / probs / hs_probs in perf.py) changes during the holdout, the holdout stops at that
  release, like a source change below. No interim scoring: before the stop the scorer prints only counts ("NOT DUE"). Below the
  minimum at the stop = "UNDERPOWERED: no conclusion".
- Basis (DEVELOPMENT ONLY, `s3_dev.json` power): perf-2 dev test window = 707 props / 42 matches in 19 days (~2.2
  matches/day, 16.8 props per match), match-level sd of the paired |error| difference 2.02. 80% power needs ~408 matches at
  the dev effect (-0.017 MAE), ~283 at -0.020, ~46 at -0.050. So 300 matches is enough only for an effect of about -0.02
  or larger; a smaller true effect is likely to end as "no demonstrated incremental value in this tested sample".
- If the live projection source of Map 1 / Maps 1-3 changes during the holdout (perf-2 replaced), the holdout stops at that
  release; rows are reported by model_version tag and only perf-2-route rows count.

## 6. Data, matching and clustering

- **Pregame inputs:** `cr1_capture.db` table `cr1_capture` (flag `CS2_CR1_CAPTURE`), read through
  `/admin/cr1_capture.json?after=<id>&limit<=2000`. A row counts only if logged_at < start and read_at < start, and (when a
  snap_date is present) snap_date < match day. No input is reconstructed from post-game data; HLTV results after the game are used only for settlement.
- **Lines / settlement:** `/admin/picks.json` keyset pages (actual, status, book, line_type, scope, result.hltv_match) and
  `/admin/forecasts_page.json` without inputs (live side, raw chance). PAGED EXPORTS ONLY.
- **Line matching:** the exact line the captured forecast graded (picks row of that forecast's pick_id), line_type
  standard, platform PrizePicks or Underdog, period = picks.scope. Void excluded; push kept for error, out of side hit.
- **Distinct prop / dedupe (same as development):** (player_id, canonical match, stat, period); canonical match =
  picks.result.hltv_match, else sorted team pair + start date. The latest pregame captured forecast of the prop is used
  (ties -> PrizePicks); the same line on two books counts once.
- **Clustering:** canonical match, 2,000 bootstrap draws, seed 20261203.
- **Start time:** a match's start = the EARLIEST listed `match_start` of any pick of the same canonical match (a
  platform that lists a later start cannot let a capture made after the real start count as pregame). Used for the
  registration filter, the pregame checks and the stop.
- **Missing rank inputs:** a captured row with no team ids, no snapshot or a failed rank read is KEPT with d = 0 (the
  projection is unchanged, exactly as in development) and counted under `kept_with_d0` by reason; it is not refused.
  The snap_date < match-day check applies when a snap_date is present.
- **Scorer:** `score_holdout.py` (sha256 `6773344c...67186717` with REGISTERED_AT = None). It refuses to run while
  REGISTERED_AT is None, drops (and counts) every capture row whose game started at or before REGISTERED_AT, asserts none
  reaches scoring, truncates to the fixed sample (s.5) and enforces the stopping rule. Smoke-tested on synthetic rows
  (pre-registration and post-start captures refused, d = 0 rows kept, 300-match / day-limit truncation).

## 7. Development results (DEVELOPMENT ONLY; `s3_dev.out.txt`, fit starts < 2026-11-10 with B = 0.0204, test starts >= 2026-11-10)

Test window: 707 perf-2 props, 42 matches (358 kills / 349 HS; 556 Map 1, 95 Maps 1-2 fallback, rest Maps 1-3); d != 0 on
672 (fav 358 / dog 314). **Test-window ranks are stale** (snapshots end 2026-11-05; median 19 days old).
- **Projection error:** paired MAE cr-1 - live -0.017 [-0.052, +0.021] (kills -0.026 [-0.074, +0.021]; HS -0.007
  [-0.034, +0.027]); squared error -0.30 [-0.82, +0.23]; placebo +0.008 [-0.030, +0.047]. Bias live -0.26 [-0.90, +0.29],
  cr-1 -0.23 [-0.87, +0.32]. fav - dog bias gap live -0.99 [-2.12, +0.19] -> cr-1 -0.43 [-1.57, +0.73].
- **vs the book line:** MAE - line MAE live +0.042 [-0.010, +0.097], cr-1 +0.025 [-0.041, +0.090] (neither beats the line).
- **Side at the real offered line:** live 50.1% [46.8, 53.2], cr-1 50.1% [46.2, 53.9]; paired +0.000 [-0.028, +0.031];
  76 flips hit 50.0%.
- **Calibration slope (raw Over chance):** live 0.29 [-0.15, 0.73], cr-1 0.25 [-0.39, 0.76] - no change shown.
- **Coverage:** 707 of 707 test perf-2 props scoreable; 95% have d != 0. HS chance needs the kills projection (688 of 695).
- **Payout-aware (SIMULATED):** both arms ~50% per leg, far below the 57.74% 2-pick break-even; simulated even-money units
  ~ +0.2 per 100 props for both. No payout claim.
- Reading: in development cr-1 moves projections by ~0.26 (kills 0.35) and closes about half of the fav - dog gap; the
  MAE, side and calibration changes all have CIs that include 0.

## 8. Lead verdicts behind this protocol (S1, DEVELOPMENT ONLY; `slices.json`, `s1_extra.json`, `s1_rankdir_route.json`)

- **Stat:** CONFIRMED (kills 5,681 props / 638 matches; HS 5,205 / 633) - kills projection carries less information
  than HS (info slope kills - HS -0.25 [-0.42, -0.09];
  dMAE vs line kills +0.061 [+0.018, +0.103], HS +0.001 [-0.023, +0.028]). HS error splits ~65% kills part / ~42% HS-per-kill
  part of variance.
- **Role:** AWPer CONFIRMED with a timing-unverified label (Nov 5 role snapshot): kills under-projected vs other roles
  (1,137 props / 564 matches; -0.45 [-0.87, -0.03], both halves); AWPer HS projection more informative (961 / 524; slope
  +0.54 [+0.22, +0.91]; model beats the line dMAE -0.065 [-0.109, -0.023]) - awp-hs-1 is already live for this. Entry /
  other rifler: UNRESOLVED (kills entry 1,479 / 614, dBias +0.07 [-0.34, +0.48]; other 2,953 / 627, +0.29 [-0.05, +0.59]).
- **Opponent strength (rank band alone):** UNRESOLVED - no band's kills bias excludes 0 (top 10: 675 / 94; 11-30: 1,100 /
  168; 31-60: 1,142 / 183; 61+ / unranked: 2,688 / 383). Relative strength CONFIRMED: kills rank fav 2,976 / 618, rank
  dog 2,561 / 554 (s.1); market p < .35 991 / 224 over-projected (dBias +1.96 [+1.16, +2.77]), p .50-.65 1,456 / 305
  under-projected (-1.02 [-1.69, -0.37]).
- **Period:** Map 1 kills UNRESOLVED (542 / 65; +0.31 [-0.44, +1.04]); Map 1 HS CONFIRMED weak (482 / 62; info slope vs
  other periods -0.80 [-1.30, -0.31], both halves; dMAE vs line +0.067 [+0.027, +0.111]); Maps 1-3 UNRESOLVED (93 props /
  10 matches).
- **Format (Map 1 BO1 vs BO3):** UNRESOLVED (kills BO1 402 / 46, BO3+ 136 / 19; +0.11 [-1.24, +1.52]); the round-9 note (BO1 kills
  actual / projection 0.919) was not reproduced here.
- **Expected rounds (closeness):** CONFIRMED for kills - lopsided matches (|p - .5| >= .20; 1,532 / 196) over-projected
  (+0.87 [+0.03, +1.70]), close matches (< .10; 1,974 / 221) under-projected (-0.84 [-1.65, -0.02]), both halves; the rounds part of the log error differs (-0.040 vs +0.005).
  Overlaps the favourite / underdog effect; rr-1 (market rounds) already failed its holdout.
- **Rate vs rounds:** rate part 69% of kills log-error variance, rounds part 30% (HS 86% / 20%); consistent with the known 61%.

## 9. Known limitations

- About 35 cells were examined; ~2 can exclude 0 by chance. Close relatives (H01, B02, S1) failed - hence low prior.
- Development ranks after Nov 5 were stale; the holdout uses fresh ranks, so the true effect there can differ.
- The candidate covers the perf-2 route only (~2.2 matches/day), so the holdout is slow and can detect only effects of
  about -0.02 MAE or larger within 300 matches.
- B is fitted on development data D2 already examined.
- B's fit population is mostly Maps 1-2 before Oct 20 (s.1); the holdout is mostly Map 1, where the dev gap is
  -0.64 [-1.33, +0.06]. P4 (premise replicates) guards this: if the live fav - dog gap is not negative on the holdout,
  cr-1 cannot pass.
- The route split is confounded with date and period; the holdout tests cr-1 on perf-2 rows, not the causal claim.
- Development ranks after Nov 5 were up to ~3 weeks stale, so the dev effect was measured with stale inputs; capture
  reads the latest snapshot before the match day.
- Capture is a shadow logger only. The rank SQL (`_read_ranks`) has run only against a fake in tests, the admin route
  has not been called on a deployed server, storage per day is an estimate, and no load test was run (the read is
  cached per day + team set and happens outside the pick-log lock).
- A d = 0 row is unchanged by construction; if team ids are often missing in production (round_share can error), the
  effective sample shrinks - reported in `kept_with_d0`.
