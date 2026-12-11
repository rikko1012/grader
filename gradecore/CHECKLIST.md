# Upgrade checklist

2026-11-17 expansion integration: soccer/tennis model estimates call the existing
shared `policy.grade` without duplicating or changing its cuts/payout rules.
Owner explicitly requested publication. Their independent forecast versions,
evidence limits and forward review are documented in `sports/EXPANSION_GRADES.md`.
Existing four-sport models/containment and the shadow residual challenger remain
unchanged. This does not complete their calibration or integration checkboxes.

Status of `1Time_Scout_Ultimate_Upgrade_Brief.md`. A box is ticked only with evidence.

## Phase 0
- [x] `gradecore` skeleton, registry, no-sport-import tests (main 15dacfd)
- [x] Root `CLAUDE.md`
- [x] Latest daily report read (2026-11-03): NBA 4,614 A+B, 64.44% stated / 55.42% hit; NFL 2,216 A+B, 66.66% stated / 54.69% hit. Both fail their checks. This is report retrieval, not a new daily job.
- [x] Latest daily report read (2026-11-04, `.claude/sports-reports` read-only pull 19:19 UTC; report generated 10:07:36 UTC, game-day 2026-11-04): NBA A+B n 4,773 (75 games, 9 game days, 2026-10-24..11-02) stated 64.45% / hit 55.25% [52.78, 57.55], verdict keep (failed hit_ge_stated_minus_5pts and balance_AB_and_all_le_15pts); NFL A+B n 2,216 (27 games, 5 game days, 2026-10-25..11-02) stated 66.66% / hit 54.69% [50.13, 59.38], verdict contain (hit more than 0.10 below stated). All leans: NBA 3,854-3,131-52 (hit 55.18%, stated 61.08%), NFL 1,616-1,400-14 (hit 53.58%, stated 63.47%). Containment file: both leagues contained before and after the daily run; env `SPORTS_CONTAIN_NBA=0` / `SPORTS_CONTAIN_NFL=0` reported by the ct-1 snapshot. Report retrieval only.
- [x] Results keep pushes apart: live page 2026-11-02 reads 894-790, 17 pushes; every table sums to 1,684 picks / 894 wins
- [x] Board with no Edge sorts by start time. 2026-11-04: the header arrow / aria-sort and the phone "Sort by" select now follow the sort in effect (`table.js effectiveSort`; audit P2 misleading indicator). Display-only books fallback for the Market column behind `SPORTS_MARKET_FALLBACK` (snapshot `mk.fb`, the listed books' own stale readings at the headline line; never a lean / edge / sort input). The blanks still come from the failed-market gate, not the feed.

## Phase 1
- [x] Reuse pure modules from `claude/gradecore-phase1` afadb3e; 186 original tests pass on the integration branch. New finite-number/all-push contract checks added; no live imports.
- [ ] Merge the branch after the full suite and CI pass
- [x] Saved projection adapters: cs2, lol, nba, nfl; raw probability/identity checks and gated forecast capture.
- [x] Market and settlement enrichment (2026-11-04, shadow + admin comparison only): `adapters.market()` returns the quote saved WITH the forecast (CS2 `forecasts.quote` Underdog decimal prices; LoL `lol_forecasts.sides` Underdog decimal prices; NBA/NFL the mc-1 consensus forecast of the same forward run, passed through the flag-gated capture call) as a de-vigged `MarketQuote` with overround width and age; a one-sided, unpriced or later-than-the-forecast quote is None. `adapters.settled()` attaches the saved result (`settle()`; push never a win). `engine.assess` and the admin comparison rows carry `market`; `history.cs2/lol` rows carry `market_p` / `market_at` from the same saved quotes. No blend table is fitted, so the shadow chance does not move (model weight 1). Tests: gradecore/tests/test_adapters_market.py.
- [x] Property tests run against all four saved projection adapters (test_capture.py)
- [x] Changing one number in `policy.py` changes candidate bands in all four sports in tests
- [ ] Fit blend weights and calibration on settled history, chronological, held-out legs only. Tooling ready 2026-11-04: `python -m gradecore evaluate --rows <jsonl> --fit-end .. --calibration-end .. [--out DIR]` writes `calibration_<sport>.json` + `evaluation_<stamp>.json` to `SCOUT_GRADECORE_ARTIFACTS` (never overwrites without `--replace`, `release_allowed` false). No fitted artifact exists: no settled raw-probability export is reachable offline (see the next line).
- [x] 2026-11-05 ec-1 (owner: CALIBRATE the printed chance; branch claude/esports-calibrated-chance, not deployed): CS2 + LoL tables
  per game x side (x stat with >= 300 settled) in `gradecore/chance_cal.py` / `chance_cal_ec1.json`, fitted on the read-only
  production exports (CS2 P1 6,317; LoL 1,795 graded), walk-forward held-out Oct 29 - Nov 4. Served with intercept 0 (slope-only
  shrink, 0 side flips): no intercept variant beat it with a match-clustered CI below zero. Both games narrowly fail ct-3's
  calibration rule (CS2 Under +3.3 pts, LoL Over +2.51 pts): chances print calibrated, letters held. Default on via server.DEFAULT_ON
  `SCOUT_CAL_CHANCE`. Details and tables: MODEL_VERSIONS.md ec-1, gradecore/reports/chance_cal_ec1_heldout_2026-11-05.json.
- [ ] CS2 reliability chart on held-out legs: every bin within 3 points. `python -m gradecore reliability` writes `reliability_<sport>_<stamp>.{json,md}` with the 3-point rule. Run 2026-11-04 on the only offline CS2 copy (`C:\Users\tikic\cs2_scout\picks.db`, saved 2026-10-11, 909 forecasts over 7 model versions, 77 real settled picks, no `probs_raw` / `quote` columns - raw distributions were first logged 2026-10-15): 0 eligible rows, 0 bins, verdict "not evaluable" (gradecore/reports/cs2_reliability_2026-11-04.md). The real run needs the Render copy, read-only, in the cs2-scout Shell: `python -m gradecore cs2-local --db /data/picks.db --list`, then `--model-version <frozen tag>` and `reliability --sport cs2` (owner / ops; no production write).
- [x] Over/Under calibration check added to candidate containment ct-3; at least 60 decided picks per side in the 300-pick window, each gap <=2.5 points. Opposite errors cannot cancel.
- [x] 2026-11-05 (branch claude/letter-containment, gp-3): the owner switches can only contain (owner rule "Never force letters on"); 0 is recorded as `env_requested` and ignored. CS2 and LoL member letters now read containment.state through `letter_containment.py` lc-1 (`SCOUT_LETTER_CONTAINMENT`, default on; state file `DATA_DIR/letter_containment.json` written by a 6-hourly job with `verdict` + `apply_verdicts`). Display only. sports/containment.py ct-1a applies the same contain-only switch to NBA/NFL.
- [ ] 7-day side-by-side log on all four sports, nothing member-visible (owner sets `SCOUT_GRADECORE_SHADOW=1` on Render; the clock starts at the first captured row, `reporting.comparisons(...)["started_at"]`)
- [x] Admin comparison page built: four sports, bounded pages, raw/market/blend/calibration reasons; desktop and phone tests pass. Deployment verification is separate. 2026-11-04: rows also carry the saved market quote used (`market`), shown in the existing "Why this band" steps.
- [x] numpy in the `scout-sports-api` image: `requirements-sports.txt` line 3 `-r requirements.txt` -> `requirements.txt` line 3 `numpy>=1.26`; `Dockerfile.sports` lines 11-12 install `requirements-sports.txt` into the image. File evidence; `pip show numpy` in the running container is an owner shell check.

## Remaining brief, build order 1-4 (branch claude/remaining-brief, 2026-11-04; no live grade, chance, stake, forecast, settlement rule or flag default changed)
- [x] 1. Member wording: `web/upgrade-hub.js` Slip Studio explainer no longer carries the "does not place a bet" line (now "Tracking saves a receipt of the line and forecast you chose."). Docs: sports/RUNBOOK.md current Render resources (Standard 2 GB / 1 CPU, 5 GB disk) + security-header switches; MODEL_VERSIONS.md carries the >= 500 settled legs / clustered CI / 3-point out-of-sample rule; this file.
- [x] 2. `SCOUT_CSP` (unset/0 | `report` | `1`), `SCOUT_FRAME_ANCESTORS` (default `'self' https://whop.com https://*.whop.com`), `SCOUT_CSP_CONNECT`, `SCOUT_CSP_POLICY`, `SCOUT_CSP_REPORT_URI`, `SCOUT_HSTS` (+ `SCOUT_HSTS_MAX_AGE`) on server.py and sports/service.py; headers absent when off, bodies identical, never X-Frame-Options, Whop login redirect unchanged (tests/test_csp_headers.py, sports/tests/test_csp_headers.py).
- [x] 3. Sports table sort indicator follows the sort in effect; `SPORTS_MARKET_FALLBACK` display-only Market column fallback (sports/tests/ui_table_test.js, sports/tests/test_market_fallback.py, sports/tests/test_ui_audit.py).
- [x] 4. gp-1 shadow completion as above; `python -m gradecore` CLI (gradecore/tests/test_cli.py). Owner / ops next: `SCOUT_GRADECORE_SHADOW=1` on Render (7-day clock), the read-only CS2 export on the Render copy, the NBA/NFL gradecheck stays the daily job in the scout-sports-api Shell.
- Blocked, reported not faked: the extra odds provider (The Odds API adapter exists, key unset, event mapping not built) - no verified provider enters the book toggle or CS2/LoL market tools.

## Existing features: preserve, extend only where incomplete

The owner explicitly requested skipping completed work (2026-11-03). Existing
features below do not need a second implementation. Live UI evidence is from
9b86770 (PR43); backend and browser regression evidence is recorded with that PR.

- [x] Cross-sport account drafts and server rechecks (one platform per entry)
- [x] Separate requested slip count and 2–6 picks per slip; 8/8 distinct slips verified live
- [x] Generated batches saved to the account and restored after reload
- [x] Unified research shell, sport filters, prop drawer, mobile navigation
- [x] History chart and L5/L10/L20 columns (coverage depends on recorded stats)
- [x] Exact-event/stat/period line comparison
- [x] My Picks and sport-filtered performance record
- [x] Saved views and in-page saved-filter alerts
- [x] Prop Genie surface and existing grounded assistant tests
- [ ] Switch over to shared grading, only after prospective validation
- [ ] Correlated shared-core slip math and verified payout/EV/Kelly presentation
- [x] Public aggregate record and four-sport 30-day calendars built; mobile/desktop, retry, escaping and private-route tests pass. Activated only with SCOUT_PUBLIC_RECORD=1.
- [ ] Closing-line history and complete cohort filters
- [ ] Background alert delivery (current alerts require the page open)
- [ ] Genie integrated and verified across all four sports
- [x] Existing branded share image preserved; checked-entry requirement and no implicit tracking are covered by test_workspace_v2_browser.py.
- [ ] Operational EV/arb feed with verified rules and validated probabilities; extra verified platform

Existing UI does not certify completion of every interaction in the new brief.
Finish and test the missing connections rather than adding duplicate screens.

## Integration work, not yet deployed (2026-11-03)

- Owner-only comparison API and Tools screen built for four sports, bounded pagination, read-only databases, escaped content. Desktop and 390px phone interaction tests pass. It displays published chance/letter and candidate chance/band, with expandable raw/market/blend/calibration and grade reasons.
- Background alert cooldown no longer discards unsent revisions. A deferred revision is checked again for current availability before delivery. Consent, access and restart-dedup tests pass. Line differences are indexed once per tick, not rescanned for every member and prop. Whop experience access returned 200; opt-in capability configuration is saved for the next deploy. Actual notification delivery is not yet verified and nobody was enrolled.
- Offline historical conversion selects the last playable forecast at least 30 minutes before start, isolates frozen model versions, preserves pushes, excludes artificial rows and uses latest settlement corrections. No fitted result or improved accuracy is claimed yet.
- Sports/shared-core regression run: 1,225 passed, 34 skipped. Later history/version changes require focused checks. Combined API/core/alerts run: 512 passed before the latest additions. Full esports/browser run remains in progress.
- Release still requires chronological real-data evaluation, matching calibration artifacts, seven prospective days, and live verification. Existing public grades are unchanged.
- Real-data evaluation exposed and fixed two exporter defects: CS2 test=2 is a real automatic board forecast (test=1 is artificial); LoL outcomes join by immutable settlement unit and then verify canonical map-scope identity. LoL's frozen lol-1f/f59d290ec261 cohort selects 941 observations: fit 410, calibration 290, test 79, purged 162. The 76 decided held-out forecasts are below the 500 requirement; no improvement or promotion is established.
- Final four-sport 700-member fixture load: 19,600 requests, zero non-200 responses, all 144,200 expected receipts. p95 3,387 ms and p99 6,059 ms across the burst; this is not a measured production latency claim.

## Written decisions

- Dota (2026-12-02): `dota_projection_candidate.py` is an isolated research boundary using SavedProjection and assess. It never writes existing forecasts or publishes letters/stakes. Candidate source/model/result records are append-only in a grader-owned local SQLite research store (DOTA_CANDIDATE_JOURNAL); the grader is read-only on the collector's `dota` schema. `Offer.offered_sides` (default None = both, unchanged for every other sport) limits `assess` to the sides the platform offers. Remaining: verified pre-match roster coverage, prospective calibration and release evaluation; no member-grade promotion is enabled.
- Dota capture (2026-12-03, branch claude/dota-capture-1203, flag `SCOUT_DOTA_FORECAST_JOB`, default off): one supervised low-priority worker process (`dota_forecast_worker`) appends every PrizePicks/Underdog Dota line revision (`dota_capture`, per-read presence rows) and frozen pre-match forecasts from the existing engine to append-only SQLite under `DATA_DIR/dota/forecast/` (identity = platform offer id + revision + platform player + event + stat + scope + line + model version/artifact; offered sides only; push and void separate; per-input availability). Platform -> DLTV identity only by the exact proof chain or a verified alias (`dota_identity`); ambiguous = unmatched, counted. Nothing member-facing; owner status at `/admin/dota/capture.json`. This is the DOTA-REL-1 population only: no evaluation, letter, stake or slip change.
- Dota release gate (2026-12-03, branch claude/dota-grading-1203-eval): `gradecore/dota_policy.py` registers dota-gp-1,
  fail closed. No Dota letter, stake or slip eligibility, label "Model estimate", until BOTH a DOTA-REL-1 look artifact
  (`gradecore/dota_release.py`, EVAL_PROTOCOL.md sha256 4e73480b...) for the exact model version passes all six thresholds
  AND the owner sets `SCOUT_DOTA_GRADES_PROMOTED=<that cohort id>`. With both, letters / stakes come from the unchanged
  `policy.grade_offer`. The four live sports never read it; `GRADE_POLICY_VERSION` stays gp-3 (it is stamped into every
  Grade and every shadow-capture key, so a bump would change four-sport output for a change that alters none of it).
  `scorecard.cluster_ci` gained `level` (default bit-identical) for the protocol's 98.75% interval. Rows come from
  `python -m dota_release_export` (read-only); `python -m gradecore dota-release` writes owner-only progress / look files,
  shown on /admin/diagnostics from the saved file. First run 2026-12-03: not evaluable yet (0 frozen forecasts; 10 of 10
  PrizePicks props seen 30+ min before start had none). DEV-1 (historical, development only) never enters this gate.
  Review fixes (2026-12-03): the export now reads the worker's own journal (`forecasts.db` forecasts; `lines.db`
  offer_states + reads, digest-only reads resolved) read-only, so a saved Underdog forecast reaches selection; the protocols
  are in `gradecore/dota_protocol/` (sha-pinned). The runner uses the wall clock: a supplied `--now` may not be later than
  it, is stamped `now_source: supplied`, and dota_policy refuses such a look; threshold 1 counts days only to the newest
  row timestamp; no win/loss split before a look; rows without timestamps are left out and counted; a lost looks.json is
  rebuilt from the digest-checked look files (an edited one stops the cohort for owner review); selection compares the
  offer revision and uses the latest observed start. `dnp_or_standin` only on a complete ten-player map, else unknown.
  Remaining: a scheduled daily run; ct-3 daily after a pass (EVAL_PROTOCOL section 8) is NOT implemented, so promoted
  letters must not be wired before it; the worker records no per-prop refusal rows (coverage says "no_forecast_saved").
- Dota member display (2026-12-03, branch claude/dota-grading-1203, flag `SCOUT_DOTA_FORECAST_SHOW`, default off; off = the
  origin/main board and cards byte for byte): `dota_estimates` reads the capture worker's `forecasts.db` read-only in a
  background thread; rows show the latest frozen forecast of their exact offer revision as a separate `dota_estimate` block,
  labelled by `dota_policy.grade` ("Model estimate", the exact card explanation, offered sides only). scout.* stays empty and
  slip_ok False even if a cohort were promoted: promoted letters/stakes/slips (scout fields, check_leg, settlement) are NOT
  wired yet. Reasons = measured effect of each artifact-consumed input (O(keys), cached per forecast id; lane inputs carry
  their own window and group labels). Review fixes (2026-12-03): the worker appends a `withdrawals` mark when an offer it
  forecast is later excluded (identity, late input, engine refusal) and the display hides older forecasts of that revision; a
  changed lineup, a moved start or a withdrawn newest forecast is never held by the 1 h / 20 min gap (model_version unchanged:
  compact() and FIT_SETTINGS untouched). The display checks the row's CURRENT start (reschedules), withholds the estimate and
  the card's player data when the card's DLTV player differs from the forecast's proof-chain player (counted in status), and
  shows member chances between 0.1% and 99.9%. A row without a forecast stays main's row and card (no status label).
  Known limits, owner decisions (not changed here):
  * Fit/serve availability: the production fit (`fit_bundle` -> `timed_maps`) keeps collector `first_seen_at` for
    timing-verified maps; 8,378 of 9,434 exported games were first stored 2026-12-02/03 by the backfill, so training rests
    mostly on NULL-first_seen maps with reconstructed timing and short histories, while serving sees the full window. DEV-1
    used reconstructed match-end availability on every map, 12 months and a fixed split. The served artifact is therefore
    NOT the DEV-1 model; DEV-1 is never cited for served estimates. Changing it is an engine / FIT_SETTINGS change with a new
    model_version (new cohort): owner call. Lane keys may enter the artifact mid-cohort as post-Dec-3 lane rows precede
    training games (the artifact id changes; the model_version cohort does not).
  * Training examples use each map's realized lineup and recorded roles (only hero / lane are stripped); serving uses the
    pre-match series roles. DEV_PROTOCOL section 2 discloses this optimistic bias; it applies to the production fit too.
  * Provenance `all_inputs_before_made_at` audits the player's own input maps and lanes plus the read times; pooled inputs
    (opponent, lane partner / opponents, role and league pools, residual pool) rely on History.before / known(), proven by
    tests/test_dota_forecast_supersede.py (a late opponent- or partner-only map changes no stored input).
  * Keep DOTA_CANDIDATE_JOURNAL unset on Render: `dota_projection_public.context` (main) reads it on every Dota card.
- Dota fantasy cohort (2026-12-03, branch claude/dota-fantasy-1203, flag `SCOUT_DOTA_FANTASY_FORECAST`, default off; needs
  `SCOUT_DOTA_FORECAST_JOB=1`): Underdog "Fantasy Points in Games 1+2" standard lines only (PrizePicks Dota fantasy scoring
  is unconfirmed: excluded and counted). Scoring = `dota_history.UD_FANTASY`, a versioned FantasyFormula (ud-dota-fp-1;
  owner formula = the official Underdog help-centre table, fetched 2026-12-03). `dota_fantasy` builds the total from the
  JOINT distribution: engine K/A/D means + a last-hit GLM, with each out-of-sample (series, player) group's own K/A/D/LH
  residuals on both maps kept together (empirical copula), tilted to the summed mean; `independent_pmf` is a baseline only.
  Forecasts go to their own append-only `fantasy.db` (model_version `dota-fantasy-1+<hash>`, which embeds the engine
  version); forecasts.db, the existing cohort (dota-lane-2+9338c51d5391) and the member board are unchanged with the flag on
  or off (tests/test_dota_fantasy.py, incl. a journal written by main 925ddfda). The worker reads `game_players.last_hits`
  read-only (cache/lh.json.gz). Prospective check: `gradecore/dota_protocol/FANTASY_EVAL_PROTOCOL.md` (DOTA-FAN-1,
  sha-pinned), Over only for Underdog's Over-only lines, no Under quota. No member display, letter, stake or slip.
  Review 1203 fixes: the worker parent checks the flag before importing `dota_fantasy` (numpy stays out of the parent, flag
  on or off; fresh-process test); the last-hit read time is provenance, not an input (no duplicate rows per cache refresh);
  the independence and history comparators are frozen in each body; Underdog voids (start before `made_at`, start moved
  more than 36 h, forfeit only where marked, possible forfeit = unknown, tie = void, cited articles/8974260 and 10982174);
  fantasy errors and withdrawals count under `st['fantasy']` only. DOTA-FAN-1 re-registered as revision 2 (sha
  03d96960...) before any fantasy forecast. DEV-F1 is development evidence for DEV-1's configuration only; a
  production-configuration replay (lane A) is required before any fantasy display proposal.
- Dota cohort c2 (2026-12-03, branch claude/dota-cohort-1203, flag `SCOUT_DOTA_FORECAST_C2`, default off, needs
  `SCOUT_DOTA_FORECAST_JOB=1`): `dota_cohort2` fits the unchanged engine on match-end availability for every map (the
  timing serving uses), on the same 6-month read and 70/30 holdout, with a lean example store (same fit arithmetic, tested
  to 1e-10), in its own low-priority fit child (`python -m dota_cohort2 fit`, every 24 h, the worker's 600 MB reserve and RSS
  cap, its own lock and 90-min wall clock, never within 2 h of a listed start; a 'running' state left by a restart is a
  counted failure, a learning-cycle clash a 'deferred' retry; daily counts in `c2_fit_daily.json`). The cohort-1 pass then also projects the same listed offers into its own append-only
  `forecasts_c2.db` (cohort 'c2' in every identity; model_version `dota-lane-2+c2-<hash>`). Off: not imported, no file
  touched, cohort 1 (`dota-lane-2+9338c51d5391`) byte for byte. Members never see c2 (no member module reads it).
  Evaluation: amendment A1 (`gradecore/dota_protocol/EVAL_AMENDMENT_C2.md`, sha-pinned) per platform x stat x scope x
  offered side, coverage minimums registered before any c2 result, Over-only Underdog cells evaluated on their own (no Under
  quota), per-platform settlement in `gradecore/dota_settlement.py` (sources and read dates; unpublished PrizePicks esports
  rules = `unknown_rule`, never a win/loss/void; two PrizePicks gaps and Underdog's `graded_by: high_score` are explicit
  `registered_assumption`s counted per cell; Underdog `graded_by` is captured, only with C2 on, outside the state id). Cohort 1 keeps EVAL_PROTOCOL.md unchanged. Development replay evidence:
  `cs2_scout_ops/logs/dota_cohort_1203/RESULT.md`.
- Dota integration (2026-12-03, branch claude/dota-integ-1203 = fantasy + cohort c2 on main): both flags off = main's
  worker exactly. Both on: the pass child runs cohort 1, then c2 `forecast_listed` (never raises), then the fantasy cohort
  (its `_guard` MemoryError can stop only what comes after it, so c2 is never starved); status.json carries `c2` and
  `fantasy` blocks. The c2 fit child is the only other child kind (one child at a time); fantasy has no child of its own.
  A pass refused for memory keeps its place: the c2 fit is not spawned until that pass has been admitted (so a fit can
  never take the slot ahead of a waiting pass), and a fantasy.db read fault stays inside the `fantasy` status block.
- Dota MAP 3 Kills shadow (2026-12-11, branch claude/dota-shadow-1211, flag `SCOUT_DOTA_MAP3_SHADOW`, default off, needs
  `SCOUT_DOTA_FORECAST_JOB=1`): PrizePicks lists MAP 3 Kills as its own game, in play (first seen during map 1/2 for ~80% of
  props), so the live chain (900 s window, upcoming fixtures, made-before-start) never matched it. `dota_map3` forecasts it
  with exact identity only (read-only stable alias or exact DLTV nickname; upcoming or live series within 8 h; team proven by
  exact name, exact opponent name or 3+ roster core), inputs frozen at the series start, the engine per-map rate and the
  Poisson-PIT bootstrap; P(map 3 played) is reported apart and the kills distribution is conditional on it. Settlement is the
  unchanged table: unplayed map 3 on PrizePicks = `unknown_rule` (never scored). Receipts go to their own append-only
  `map3.db` (model_version `dota-map3-1+<hash>`, artifact id, quote revision); forecasts.db and the live model version
  (dota-lane-2+9338c51d5391) are byte-identical with the flag on or off; flag off = module never imported. Promotion test:
  `gradecore/dota_protocol/MAP3_EVAL_PROTOCOL.md` (DOTA-M3-1, sha-pinned). Fantasy letters test for the existing fantasy
  cohort: `FANTASY_LETTERS_PROTOCOL.md` (DOTA-FAN-L1, sha-pinned; DOTA-FAN-1 unchanged). No automatic promotion. Walk-forward
  (development only): research/dota_shadow_1211/walkforward.py, results in ops logs dota_shadow_1211.
- **Accuracy and profit are separate.** Calibration says stated chances match results; profit needs results above break-even. Neither proves the other, and each is reported on its own.
- **Coverage is reported with accuracy.** Every grade change shows the accuracy change and how many letters changed. Fewer grades is not an accuracy gain.
- **Unknown payouts stay unknown.** Verified official PrizePicks base payout tiers are shown as a reference, not an entry-specific promise. Goblin/demon overrides and live EV/stakes still require the applicable contest payout and validated probabilities.
- **Width direction in the new brief:** shrink toward the market as width grows. The reused `blend.py` implements that direction. It remains disconnected from live grades until chronological fitting and held-out comparison pass; a wide market can separately cap a stake through `gates`.
- **No official NBA/NFL announcement** while the daily check fails.
