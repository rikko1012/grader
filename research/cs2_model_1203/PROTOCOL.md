# mk-2p - CS2 market-strength multiplier on the perf-2 route: DRAFT holdout protocol (v2, 2026-12-03)

**Status: DRAFT, NOT REGISTERED.** v2 replaces the cr-1 protocol after the adversarial review (REVIEW.json; v1 kept
byte-for-byte in `superseded_v1/`). **cr-1 is withdrawn** by the re-plan rule `REPLAN_RULE.md` (written and hashed
before any new analysis: `REPLAN_RULE.sha256`). Nothing here is live or shadow-scored. Every number in sections 1 and 7 is
**DEVELOPMENT ONLY** (snap_1128, starts 2026-10-11 .. 2026-11-28; D2 and this track already used this window) and is not
evidence of an improvement.

**mk-2p needs no new capture and no deploy.** Every input is already saved per forecast and exported by the paged admin
routes (s.6). The cr-1 capture (`cr1_capture.py`, flag `CS2_CR1_CAPTURE`) stays default OFF and is not needed by this
protocol; its review fixes are on branch `claude/model-cs2-1203` so that it is safe if ever switched on.

**Registration (main session only; nothing below is done by the builder):**
1. The package is committed in the repo at `research/cs2_model_1203/` on branch `claude/model-cs2-1203` (pushed). The main
   session registers by pushing the registration commit and posting its sha to coordination.
2. In that commit, set ONCE in `score_holdout_mk2p.py`: `REGISTERED_AT` (UTC now) and `FROZEN_PARAMS_SHA` =
   sha256 of `frozen_params_mk2p.json` (today `a659c12e30122b086aa852688fc33b76c371f9ddba7e4de730a1c7bd71df8c81`).
   These two lines are the only permitted edits. If perf.py / perf_live.py on main differ from the hashes in
   `frozen_params_mk2p.json` (taken from origin/main aace19f1 = 2149d04f) at registration time, registration is void
   (re-plan first).
3. Record the edited scorer's sha256 here (s.6) and in HASHES.txt, and post it with the commit sha.
   No tag list is kept by hand: the scorer pins the comparator per row (s.6).

## 1. Why this candidate (re-plan, DEVELOPMENT ONLY; `replan_dev.json`, `replan_dev.out.txt`)

The v1 lead (kills rank direction, own vs opponent HLTV rank; marginal fav - dog -0.714 [-1.121, -0.254]) is real
marginally but **not incremental to the market win price that production already saves**: on perf-2 dev rows with a market
price (2,511 props / 178 matches) B(d alone) = +0.0207 [+0.0037, +0.0378], B(d | market) = **-0.0038 [-0.0267, +0.0193]**,
C(market | d) = +0.202 [+0.069, +0.328], corr(d, p_win) = 0.67 (reproduces the reviewer). Rule 1 therefore drops cr-1 (and
cr-1 also needs 408 matches at its TEST effect, above the 180-day reach of ~398; on Map 1 it needs ~526).

Rule 2 (O2 = mk-2p; C fitted on starts < 2026-11-10 only, C = 0.1645; TEST = starts >= 2026-11-10, perf-2 props with a
market price, 587 props / 33 matches): paired MAE mk-2p - live **-0.046 [-0.105, +0.003]**; placebo +0.032 [-0.025,
+0.097]; 80% power needs **94 matches** at that effect; reach in 180 days ~313 matches (1.74 / day). Side paired +0.007
[-0.024, +0.040], 72 flips hit 52.9%. All three rule-2 conditions hold, so mk-2p is the registrable candidate (low prior).

**Read this with it:**
- **Map 1 carries little of the TEST effect.** TEST Map 1 (476 of the 587 props): -0.006 [-0.030, +0.018], which needs
  ~785 matches for 80% power. The pooled effect comes from the 111 Maps 1-2 / Maps 1-3 props. The TEST mix is the latest
  population (mostly Map 1), so the pooled figure is the right planning population, but it rests on few non-Map-1 props in
  few matches. If the true effect is Map-1-like, the expected outcome is "no demonstrated incremental value in this tested
  sample".
- **Closed relatives.** kills_1116 S1 tested the same linear form lam x (1 + a (P - 0.5)): PRIMARY (cm-2 kills) MAE -0.001
  [-0.010, +0.008]; SECONDARY pooled **cm-2 + perf-2 kills with ONE coefficient**, W1-W3 (Oct 18 - Nov 8): +0.010 [-0.017,
  +0.039]. mk-2p differs only by a perf-2-only coefficient and by covering HS (REPLAN_RULE.md first described S1 as
  cm-2-only; corrected here: its SECONDARY arm already contained perf-2 kills rows). B02 = market favourite / underdog
  stake cohorts (not a projection change). mb-1 (Dec 2) = the book prop price at the line (another input). So mk-2p is a
  route-specific refit of a form that failed pooled: **low prior**, allowed by SELECTION_RULE.md criterion 5 (new route)
  by the letter only - the rule's stated basis was wrong (`REPLAN_ADDENDUM.md`). Whether mk-2p is still worth a
  registration is a main-session / Codex call.
- C is fitted on data whose late half also informed the v1 cell selection (SELECTION_RULE criterion 2 used both halves),
  and the frozen C (0.188) is the all-dev refit. The TEST figures above are time-ordered but not an independent test.
- perf-2 consumes no team-strength term (INVENTORY s.1); `detail.market_in_projection` is False on every perf route.

## 2. Frozen candidate spec

Code `mk2p.py`; helpers from `cr1.py` (unchanged v1 file); chance on `perf_frozen_86ed0d9b.py` (byte-equal to perf.py at
aace19f1). Parameters `frozen_params_mk2p.json` (sha256 `a659c12e...df8c81`), read by the scorer and verified against
`FROZEN_PARAMS_SHA`.
- **Eligible prop:** its latest pregame forecast is on the perf-2 route (forecasts.shadow lm0.live_source, else
  old_spread.source) and carries a market price (`odds_source` not null and p_win not null). Every other prop is unchanged
  and out of the holdout.
- **Projection:** lam' = lam x (1 + C x (p_win - 0.5)), **C = 0.18817904853180623** (OLS of e = clip(actual / lam - 1,
  -1, 2) on (p_win - 0.5) over all 2,511 dev perf-2 props with a market; intercept never applied). Never refitted.
- **Chance:** kills = the live perf-2 discretised normal at lam' (sd = SPREAD[(kills, scope)] x sqrt(lam')); HS =
  `perf.hs_probs` with lam_kills' = lam_kills x lam'/lam and the live HS per kill (lam_kills = the same player's kills
  projection on the same match and period). No recalibration, no cap change.
- **Side:** the live side, flipped only when lam and lam' sit on opposite sides of the line.
- **Placebo (registered with it):** same magnitude, sign s = +/-1 from sha256("cr1-placebo|<match>|<team>") byte 0:
  lam_p = lam x (1 + C x s x |p_win - 0.5|).

## 3. Comparisons (paired, same props)

1. mk-2p vs the live model (published lam, published side, published raw chance) - comparator pinned per row by its
   model_version tag, verified against the row's own deployed commit (s.6).
2. mk-2p and the live model vs the book line: MAE(model) - MAE(line) at the offered line.
3. Placebo vs the live model (validity control).

## 4. Pass rule (decided now; every criterion is a 95% match-clustered CI or a count, never a point estimate)

PASS requires ALL of:
- **P1 projection:** paired MAE(mk-2p) - MAE(live), CI upper bound < 0.
- **P2 side, non-inferiority:** paired side-hit difference mk-2p - live at the real offered line (pushes excluded), CI
  lower bound > **-0.01**, AND at least **50** flipped sides (a run with almost no flips cannot pass P2 vacuously).
- **P3 validity:** the placebo does NOT meet P1.

v1's P4 (premise as a point estimate) is dropped; the live fav - dog gap is not a pass criterion here.

A PASS makes mk-2p a candidate for an owner preview (flag, default off). It is never a promotion, and it does **not**
meet the owner's acceptance bar (judge projection changes by hit rate at real lines and graded count, Nov 9): P2 is only a
non-inferiority check. Any chance change needs the owner's preview (Nov 5 rule).

Reported separately, no pass weight: **projection** (bias, MAE, paired squared error, MAE vs line); **selection** (side hit
at the offered line, paired hit difference, flips and their hit, pushes counted apart); **calibration** (slope of the raw
Over chance, Brier, mean chance minus Over rate - a confidence change is not an accuracy improvement); coverage (eligible
props, refusals by reason, rows by model_version); payout view = hit vs the pick'em break-even (2-pick power 3x: 57.74%
per leg) and **simulated** even-money units, labelled simulated.

**"No demonstrated incremental value in this tested sample"** = P1, P2 or P3 fails. Never "adds nothing", never a
better-prediction claim.

## 5. Holdout window, size and the one scoring look

- **Population:** eligible props (s.2) whose canonical match STARTS in (REGISTERED_AT, REGISTERED_AT + **180 days**] -
  a fixed end date that is also the data cutoff (a later start is excluded, whatever the pull holds).
- **One look:** at holdout end + **3 days** (settlement grace). Before that the scorer refuses (`NOT DUE`), and its
  `status` command prints counts only (no error, hit, bias or chance metric). Below **150 matches or 2,000 props** at the
  look = "UNDERPOWERED: no conclusion".
- **Frozen pull:** after the grace, pull `/admin/picks.json` and `/admin/forecasts_page.json` (no inputs) with fixed
  cutoff ids, run `score_holdout_mk2p.py freeze`, record the bundle sha256. `final` refuses a bundle built before the
  grace ended or for another window, writes `RESULT_mk2p.json` (no wall clock inside) and `RECEIPT_mk2p.json` (sha256 of
  bundle, parameters, scorer, candidate and helper code, and of the result). A second `final` refuses;
  `final --rerun` is accepted only with identical inputs and must print IDENTICAL. `final` runs only from the
  registered checkout's `research/cs2_model_1203` folder (a copy anywhere else, e.g. the ops log folder, refuses, so no
  second lock exists), and a deployed commit missing from `--repo` stops the look before anything is written (fetch
  first). **Straight after the look, RESULT_mk2p.json and RECEIPT_mk2p.json are committed and pushed** (main session).
- **Perf change = end of eligibility:** a row is refused (and counted by tag @ commit) when perf.py or perf_live.py at its
  deployed commit differ from the frozen hashes, or when its tag is not its commit's default tag (s.6). No interim
  scoring.
- **Power (DEVELOPMENT ONLY):** ~1.74 eligible matches / day -> ~313 matches, ~5,500 props in 180 days. 80% power for
  P1 needs ~94 matches at the dev TEST effect (-0.046) but ~785 at the dev Map 1 effect (-0.006). P2 at ~300 matches has
  a CI half-width of about 0.010, so a true zero side difference passes P2 only about half the time. A PASS is therefore
  unlikely unless the pooled dev effect is real; this is stated before registration.

## 6. Data, matching and clustering

- **Sources (paged exports only):** `/admin/forecasts_page.json?after=&limit=2000&cutoff=` (no inputs: lambda, p_win,
  odds_source, model_version, probs_raw, pick, logged_at, line, shadow) and `/admin/picks.json?after=&limit=1000&cutoff=`
  (actual, status, book, line_type, scope, player_id, team, opponent, match_start, result.hltv_match). One row per line,
  saved as .jsonl.gz, then frozen into one bundle (s.5).
- **Real offered lines:** line_type standard, book PrizePicks or Underdog. Void / unsettled excluded and counted; push kept
  for projection error, counted apart, excluded from side hit and calibration.
- **Distinct prop:** (player_id, canonical match, stat, period); canonical match = picks.result.hltv_match, else sorted
  team pair + start date. **Start** = the EARLIEST listed match_start of any pick of the canonical match.
- **Forecast used:** the prop's LATEST forecast logged before the start over its standard PrizePicks / Underdog lines
  (real lines are chosen FIRST, as in development; ties -> PrizePicks). Eligibility (route, market, version) is judged
  on THAT forecast; an ineligible latest forecast is excluded, never replaced by an older eligible one. Post-start
  forecasts are never used.
- **Comparator pinned per row:** each forecast carries `model_version` and `git_commit` (the deployed commit). The
  scorer recomputes the tag from the files listed in that commit's `picklog._model_version` (git show, read-only) and
  requires it to equal the row's tag (so no non-default grade env switch was hashed in), and requires perf.py and
  perf_live.py at that commit to hash to the frozen values. Checked on snap_1128: the recomputed tag equals the logged
  tag on all 224 (commit, tag) pairs of 112,367 forecasts; git_commit is non-null on all of them. A later commit whose
  `_model_version` no longer has the parsed shape is refused per row and counted (`tag_rule_unreadable_at_commit`).
- **Clustering:** canonical match, 2,000 bootstrap draws, seed 20261203.
- **Scorer:** `score_holdout_mk2p.py` (sha256 recorded in HASHES.txt with REGISTERED_AT / FROZEN_PARAMS_SHA = None; it
  refuses to run while either is None). The one-look lock (RECEIPT_mk2p.json) lives in the scorer's own folder (no
  option moves it), and `final` refuses unless the candidate, helper and frozen perf code it loaded come from that folder.
  Tests: `test_score_holdout_mk2p.py` (12 synthetic test functions: unregistered / changed parameters refused, no peeking, early
  bundle refused, data cutoff, one look + identical re-run + changed input refused + no lock option, latest pregame
  forecast only, ineligible latest forecast not replaced, per-row version check (env-switched tag, changed perf
  files), real lines chosen first, frozen code loaded from the folder, pushes and the P2 flip minimum, a commit missing from the repo refuses before the
  look is spent, an unreadable tag rule is a counted refusal, `final` only from the package folder). Pipeline check
  on REAL export rows (`replay_dev.py`, DEVELOPMENT ONLY, in-sample): 624 props / 36 matches for starts Nov 10-28, 15 of
  15 (commit, tag) pairs pass the version check, paired MAE -0.052 [-0.114, +0.002] - the scorer reads the export
  vocabulary and reproduces the development pipeline; it is not evidence.

## 7. Development record (DEVELOPMENT ONLY)

- v1 cr-1 TEST (`s3_dev.out.txt`): 707 props / 42 matches, paired MAE -0.017 [-0.052, +0.021]; Map 1 -0.008 [-0.030,
  +0.015]; side +0.000 [-0.028, +0.031]. The TEST half (starts >= Nov 10) also informed the v1 cell selection
  (SELECTION_RULE criterion 2), so it was never an independent test.
- Re-plan (`replan_dev.out.txt`): section 1. The reviewer's market-controlled regression and Map 1 power were known when
  REPLAN_RULE.md was written (stated in it).
- Calibration (replay, in-sample): raw Over chance slope live 0.16, mk-2p 0.35 - reported only; not an accuracy claim.

## 8. Lead verdicts (S1, DEVELOPMENT ONLY; corrected after the review)

- **Stat:** CONFIRMED - kills projection less informative than HS (info slope kills - HS -0.25 [-0.42, -0.09]).
- **Role AWPer (kills):** **UNRESOLVED** - -0.45 [-0.87, -0.03] in the builder's run but -0.468 [-0.891, +0.000] in the
  reviewer's; early half -0.70 [-1.26, -0.15], late half -0.05 [-0.84, +0.65]; the role label is one Nov 5 snapshot
  whose window covers the early-half games (retrospective, timing-unverified). AWPer HS: awp-hs-1 is already live.
- **Entry / other rifler:** UNRESOLVED. **Opponent rank band alone:** UNRESOLVED. **Format (Map 1 BO1 vs BO3):** UNRESOLVED.
  **Period:** Map 1 kills UNRESOLVED; Map 1 HS CONFIRMED weak; Maps 1-3 UNRESOLVED.
- **Relative strength, rank direction:** CONFIRMED marginally; **not incremental to the market price** (s.1).
- **Expected rounds (closeness):** **explained by the market favourite / underdog effect**, not a rounds effect: lopsided
  favourites (p >= .7) -0.14 [-0.76, +0.44], lopsided underdogs (p <= .3) +1.27 [+0.33, +2.19] (reviewer probe).
- **Market favourite / underdog (p_win):** the strongest pointing input (p < .35 over-projected +1.96 [+1.16, +2.77]) - the
  basis of mk-2p.

## 9. Known limitations

- ~35 S1 cells plus the re-plan were examined on the same development window; C is in-sample for every dev figure except
  the time-ordered TEST split, and that split informed selection. Low prior.
- The pooled TEST effect rests on ~111 non-Map-1 props; Map 1 alone is underpowered (s.5).
- The market price is whatever the forecast saved (thunderpick / polymarket by odds policy); a price-source change during
  the holdout changes the input but not the rule (odds_source is reported in the bundle).
- The per-row version check pins perf.py / perf_live.py and the tag; other files in the tag (e.g. route selection in
  cs2_scout.py, HLTV inputs) can still change which props are perf-2 and their lam. Rows are reported by tag and commit.
- HS chance needs the same player's kills prop on the same match and period; HS rows without it have no mk-2p chance
  (counted in calibration n).

## 10. cr-1 (withdrawn) and the capture

- cr-1 files stay for the record (`cr1.py`, `score_holdout.py`, `s3_dev.*`, `superseded_v1/`); `score_holdout.py` is
  withdrawn and must not be registered (its P2 / P4 were point estimates).
- Capture review fixes (branch `claude/model-cs2-1203`): perf-2 rows only; never deletes (hard cap 250,000 rows,
  skip-and-count, counted across writer processes); counters stored and returned by `/admin/cr1_capture.json`; one
  snapshot read per match day; a failed or slow (> 2 s) read starts a 300 s cooldown; a busy HLTV pool or open breaker
  is skipped, never waited for; one read in flight. **The rank read runs on its own background thread, never on the
  pick-log writer** (re-fix Dec 3): a row whose match day is not cached yet is saved at once with reason "rank read
  pending" (counted). A read that never returns no longer holds the writer (test: board + member writes in < 1 s while
  the read is stuck; 30 s on the previous module). The capture store's own SQLite busy wait is 1 s. 700 members logging
  at once with a failing 0.5 s read: all 761 rows written, one read, drain 13.2 s vs 11.6 s flag off; the gap is the
  capture's own save on the writer (measured ~14 ms per captured row, p95 ~19 ms: connect, max(id), insert, commit), i.e.
  ~0.8 s for the 60 board rows. Steady state at ~610 perf-2 forecast rows a day (median, upper bound; max 2,633) that is
  ~9 s (max ~37 s) of writer time a day. load_audit700 (700 members, 4,200 requests, flag on): 0 5xx, 0 non-200 - the
  member routes there use stubbed grades, so it shows the flag does not touch them, not the capture under load.
  **Coverage cost:** a row whose match day is not cached (first row of a day, or after the hourly expiry) is saved as
  "rank read pending", rows of other days during that read as "another read in flight"; an unchanged forecast is never
  re-captured, so those rows keep no rank. They are counted, the share is unmeasured. The rank SQL
  has never run against the real Postgres table. Not needed by mk-2p; keep it OFF.
