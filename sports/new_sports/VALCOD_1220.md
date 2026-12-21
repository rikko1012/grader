# valcod-1220: Valorant and CoD grades (PLAN A4)

Branch `claude/grades-valcod-1220`. Nothing here deploys. Every switch is on by default, and `=0` rolls it back.

## Data coverage (measured 2026-12-20)

History comes from the GitHub Actions artifacts `history-valorant` (id 17390450508) and `history-cod` (id 17389859076). The
latest revision of every row was read.

| | Valorant (VLR) | CoD (BP) |
|---|---|---|
| map rows | 86,672 | 31,767 |
| series / players | 3,540 / 3,535 | 1,042 / 495 |
| span | 2020-12 to 2026-12, mostly Dec 2025 on (2.6k-10.9k rows a month) | 2025-01-24 to 2026-12-14 |
| maps by position | map1 35,330 · map2 34,041 · map3 14,861 · map4 1,640 · map5 800 | modes: Hardpoint 13,211 · S&D 10,581 · Overload 7,431 · Hijack 544 |
| kills / deaths / assists / rounds | 100% | 100% (rounds = S&D only) |
| first bloods | first_kills / first_deaths 95.6% | first_blood_count 33% (S&D only) |
| agent / mode | agents 100% (30 agents) | mode 100%; title 14: 29,615 rows, title 15 (current): 2,152 |
| opponent / patch | 81.8% / 91.7% | season, event type, best_of |
| map won / lost | **not stored** (no per-team map score) | **not stored** |

**Real lines** (ops `model_side_record`, ns-base-3, last 30 days):

| Cohort | Selected | Settled (W-L-P) | Events | Unverified |
|---|---|---|---|---|
| Valorant standard | 318 | 46-26-3 | 5 | 242 |
| Valorant one-sided | 324 | 22-34 | 9 | 107 (157 unoffered) |
| CoD standard | 241 | 8-6 | 2 | 227 |

The edge-hunt archive (logs/edge_1220) holds 29 Valorant lines over 2 games (Maps 1-2 kills) and no CoD lines.

## Why the record could not grow, and why 46-26 is not evidence

ns-settle-1 holds two rules as `rule_unverified`:

- PrizePicks `maps_beyond_scope_played`: a Maps 1-2 line with a map 3 played.
- `valorant_overtime` on both platforms.

On 32,918 VLR Maps 1-2 player-series, a line settled only when no map 3 was played and neither map went to overtime. That is
46.7% of series, with mean kills of 27.6 against 29.2 for all series. The settled lines therefore leaned Under by
construction. For CoD Maps 1-2, 96% of series play a map 3 (Bo5), so almost nothing settled.

## What is built

1. **valcod_settle.py**, the settlement rules (`SCOUT_VALCOD_UD_RULES`, `SCOUT_VALCOD_PP_RULES`). This is the one settle call
   of the shadow runner. settle.py is not edited, because its source is hashed into the counts-1 and deployment-2 trial versions.
   - Underdog Valorant overtime counts. This is Underdog's official rule, quoted in every receipt.
   - PrizePicks Maps 1-2 / 1-3 count their named maps only, and Valorant overtime counts. These rest on a **registered
     assumption**, the same A1 rule PrizePicks Dota settles on, and the receipt basis is `registered_assumption`.
   - Pending receipts retry every 72 h or sooner, so the existing backlog settles without a backfill.
   - Still held: `start_changed` (the source start differs from the offer by more than 15 min). It is returned before the rule
     table, so it is outside this overlay.
   - **Stamp:** a receipt an overlay rule decided carries `settle_overlay = valcod-settle-1220:<sha12 of the rule table>`.
     Receipts the overlay did not change are byte-identical to ns-settle-1.
   - **Trials see what they saw before.** counts-1, deployment-2, the opponent / workload trials, the residual challenger,
     arrival hints and workload recovery hash settle.py only, so they skip stamped receipts (shadow.settle_one,
     workload_recovery._reconcile). refresh_proof and early_finals stay on plain settle.py: on a stamped line they fail
     closed (no early pick-up, no re-verification), which matches the skip.
   - **Rollback reaches old results.** With `SCOUT_VALCOD_PP_RULES=0` (or `_UD_RULES=0`), that platform's stamped receipts
     read as `rule_unverified` in the evaluator and leave member Track. The receipts stay (append-only); turning the switch
     back on counts them again. Set the switch on both the worker and the web service. The ops side record
     (`model_side_record`) still counts them.
2. **valcod_release.py**, the first NS-REL-3 artifact producer (`SCOUT_VALCOD_RELEASE`). It runs every 30 min in the shadow
   worker, in spare time, for at most 20 s.
   - **Index:** forecast receipts are read incrementally by rowid, read-only, 400 per page. Selection is
     protocol.select_captures, using capture fields only.
   - **Settlement** reads the latest receipt of every offered side from one snapshot of live and sealed segments.
     The evaluator checks the provider and source event and player, app, sport, stat, period, offer ID, side, line and
     forecast input hash. Each result needs a wall-clock stamp after both starts and before the evaluation cutoff.
     Both sides must agree on the value, outcome and exact map revisions. A mismatched correction excludes the result.
   - **Metrics:** 3-outcome Brier difference against empirical-at-line-1, with an event-clustered CI (2000 reps, seed 7).
     Calibration covers the ≥57% region and its bins. Over and Under are reported separately.
   - **Reported only (no pass rule):** log loss of the model and the baseline, projection MAE and bias, and decided offers by
     the basis of the settlement rule they used (`registered_assumption` counts separately).
   - **Exclusions** are counted as the protocol lists them.
   - **Index** also reads every sealed forecast segment once (captures archived before the first pass or while it was off).
   - **Migration** starts a fresh `valcod-release-v2.db` with no old cursors or passing streaks. The worker reindexes
     the original forecasts, including archived segments. Older gate files, looks and summaries confer no authority.
     Every new cohort evaluation goes to `<DATA_DIR>/new_sports/valcod-release-v2-looks/`.
   - **Release rule (evaluator only; the frozen protocol is unchanged):** a cohort's artifact goes to the gate folder
     `valcod-release-v2/` only after **3 consecutive complete eligible looks, each at least 24 h and 50 settled offers after
     the previous counted one**. Any complete failing look resets the streak and removes the file. The file is rewritten on
     every complete passing look. This limits letters from one lucky look among the 30-minute re-tests; it is not a formal
     correction for repeated looks.
   - **Assumption check, reported only:** the Brier difference (with its CI) on offers an assumed rule helped settle and on
     the rest. It is not a gate: for PrizePicks the no-assumption subset is the no-map-3 / no-overtime sample, biased by
     construction.
   - **Supplied clock:** a run with a supplied `now` writes looks marked `supplied_clock` (the gate refuses them) and never
     touches the streak or the gate folder.
   - **Summary** in `valcod-release-v2-summary.json`, ops `valcod_release`, lists the counts, the failed thresholds,
     `letters_authorised` and **what is missing** per cohort (settled offers short of 300, events short of 60).
   - **Partial passes:** a pass that runs out of time (index behind, settlement read or scoring over budget) writes the
     summary with that state (`complete: false`). It keeps the last complete look and retries after 5 minutes. A partial
     index is never scored. It runs before counts-1 in the shadow worker, in spare time.
3. **VAL_GRADES / COD_GRADES**: each Valorant / CoD row's policy names its own cohort artifact.
   - The frozen gate (gradecore.new_sports_policy, ns-gp-1) re-derives every threshold, digest, protocol sha, cohort and model
     artifact.
   - A letter appears only for a cohort that passed. A failing or missing artifact leaves the row as today: "Model estimate",
     no letter. This is tested: the row policies of today's board are unchanged.
   - **No separate owner review of the artifact.** The protocol's verdict string is "eligible_for_owner_review". With the
     switch on, a released cohort shows letters without that review, following the owner rule "no shadow - ship live".
     `VAL_GRADES=0` / `COD_GRADES=0` withdraws grades for that sport. Members still see the sport only with
     `SCOUT_NEWSPORT_MEMBER_VALORANT=1` / `SCOUT_NEWSPORT_MEMBER_COD=1`.
   - **Expiry and rollback** require a current rules version, three qualifying evaluations and both a file and
     evaluation timestamp younger than six hours. `SCOUT_VALCOD_RELEASE=0` or `SCOUT_NEW_SPORTS_SHADOW=0` stops letters.
     Explicitly pausing a platform's collector or disabling its settlement rules withdraws its grades. Keep the worker
     and web service switches in sync. The board rechecks enabled inputs and the fresh artifacts on each read.
     Only absence of files may be cached for five seconds while the directory remains unchanged.
   - The gate's artifact cache (gradecore.new_sports_policy.load) keeps one slot per path and returns each caller its own
     read, so two cohorts' artifacts never cross under concurrent slip checks.
   - Slip-time validation uses the same per-cohort artifact.
4. **Card filter data: dropped in review.** It added fields to `/line` (WAVE_B_SPEC F6: `/line` bytes must not change) and
   duplicated Codex's `offer_contracts/research_maps.py` (maps, agents, modes, rounds, `high_round` via
   `/api/upgrade/player-research`). Definitions for Codex (to relay) for `research_maps._add_segments`:
   - Valorant overtime: a map with more than 24 rounds (regulation ends at 13-11 = 24).
   - Valorant blowout: a map with 18 rounds or fewer (13-5 or wider, the CS2 card's 8+ margin).
   - CoD Search & Destroy: high-round = 10 or more rounds; blowout = 7 or fewer. Other modes have no round count.
   - A flag is absent when its rounds are unknown. Missing is never false.

## How this compares with the rival app

The rival app shows these lines without a model check. Here a Valorant or CoD letter can exist only for a cohort that passed a
frozen forward test at real lines: event-clustered Brier against a market-free baseline, plus calibration. The test runs on a
settlement that no longer drops overtime and three-map series, so the record that decides letters is unbiased.

The per-map agent / mode / round facts on the card come from Codex's research_maps over the same verified history.

## Not done, and why

- **No letters today.** Every cohort is far below 300 settled offers and 60 events. Events are the slower limit: ops shows
  5 Valorant and 2 CoD events with selected standard lines in 30 days. At that pace 60 events is months away, not weeks;
  the VCT season start will raise it, but the first possible release also needs the 3-look / 48 h streak after both
  thresholds pass. Ops `valcod_release` shows the exact shortfall and passing looks per cohort.
- **PrizePicks rules are an assumption, and this is the owner's call.** PrizePicks publishes no esports settlement page.
  The assumption feeds both the evidence the letters gate reads and the **member Track results**. member.settle_answers
  reads these receipts, so tracked PrizePicks Valorant / CoD lines held as unverified will now settle. Rollback:
  `SCOUT_VALCOD_PP_RULES=0`. Decided offers settled under the assumption are counted separately in every look.
- **`start_changed` stays pending.** Underdog's official 36 h esports delay rule is on file, but settle.py does not apply it.
- **No map won/lost fields.** Neither parser stores a per-team map score, so the map won/lost and won/lost map 1 filters need
  a parser change (VLR match page map scores; BP series map results).
- **Admin routes returned 401** to the read-only export: api/sports/admin/newsports/coverage, api/sports/status and
  api/sports/admin/model/grading-quality. Ops coverage was taken from api/sports/admin/ops.
- **Settlement rescans every selected key each complete pass.** About 560 selected Valorant / CoD lines a month is about
  1,100 side keys, 3 indexed batches per store or segment; outcomes are not cached because settle.record allows later
  corrections. Revisit if a pass reports `budget_settlements`.
- **No new collection was needed.** The PrizePicks (leagues 159 / 145) and Underdog collectors already capture both sports.
