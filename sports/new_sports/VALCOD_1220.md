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
2. **valcod_release.py**, the first NS-REL-3 artifact producer (`SCOUT_VALCOD_RELEASE`). It runs every 30 min in the shadow
   worker, in spare time, for at most 20 s.
   - **Index:** forecast receipts are read incrementally by rowid, read-only, 400 per page. Selection is
     protocol.select_captures, using capture fields only.
   - **Settlement:** one read snapshot of the latest settlement receipt per offered side (live and sealed segments).
   - **Metrics:** 3-outcome Brier difference against empirical-at-line-1, with an event-clustered CI (2000 reps, seed 7).
     Calibration covers the ≥57% region and its bins. Over and Under are reported separately.
   - **Reported only (no pass rule):** log loss of the model and the baseline, projection MAE and bias, and decided offers by
     the basis of the settlement rule they used (`registered_assumption` counts separately).
   - **Exclusions** are counted as the protocol lists them.
   - **Output:** every cohort's look goes to `<DATA_DIR>/new_sports/valcod-release-looks/`, digest = protocol.body_digest.
     The gate folder `valcod-release/` holds **only eligible** artifacts. A cohort that stops passing loses its file there.
   - **Summary:** `valcod-release-summary.json`, ops `valcod_release`. It lists the counts, the failed thresholds,
     `letters_authorised` and **what is missing** per cohort (settled offers short of 300, events short of 60).
   - **Partial passes:** a pass that runs out of time (index behind, settlement read or scoring over budget) writes the
     summary with that state (`complete: false`). It keeps the last complete look and runs again next cycle. A partial index
     is never scored.
3. **VAL_GRADES / COD_GRADES**: each Valorant / CoD row's policy names its own cohort artifact.
   - The frozen gate (gradecore.new_sports_policy, ns-gp-1) re-derives every threshold, digest, protocol sha, cohort and model
     artifact.
   - A letter appears only for a cohort that passed. A failing or missing artifact leaves the row as today: "Model estimate",
     no letter. This is tested: the row policies of today's board are unchanged.
   - **No separate owner step.** The protocol's verdict string is "eligible_for_owner_review". With the switch on, an
     eligible cohort shows letters at once, following the owner rule "no shadow - ship live". `VAL_GRADES=0` /
     `COD_GRADES=0` restores owner-review-only.
   - member.board's cache key includes the artifacts' (name, mtime, size), so a withdrawn artifact removes letters at the next
     board read. The directory scan is shared for 5 s.
   - Slip-time validation uses the same per-cohort artifact.
4. **valcod_context.py** and **workspace_valcod.py**: agent / map / mode data for the card filters (`SCOUT_VALCOD_CONTEXT`).
   No UI was built.
   - **Snapshot:** each row gets `valcod`, with per-series, per-map `[position, map, agent|mode, rounds, value]` for exactly the
     series on the row, plus option counts. One indexed read per player, at most 8 s, inside the snapshot's byte room.
   - **Real stores:** 60 Valorant players took 0.35 s at about 1.9 KB a row; 60 CoD players took 0.21 s at about 3.0 KB a row.
     Map names arrive clean, with the trailing `mm:ss` cut.
   - **Card document (line_doc):** each game in `history.series` gains `map_names`, `agents` (Valorant) or `modes` (CoD),
     `rounds`, and the flags `overtime` / `high_round` / `blowout`. The fields `maps` / `values` are added only when they sum
     exactly to the game value, which is Codex's `_card_row` contract. Receipt `splits` gain `map` / `agent` / `mode` /
     `rounds`, copied and never mutated.
   - `doc.filters` = `{maps, agents|modes, flags}`.
   - High-round and blowout definitions:
     - Valorant: high-round = a map reached 24+ rounds (13-11 or overtime); blowout = 18 rounds or fewer (13-5 or wider, the 8+ margin the CS2 card uses).
     - CoD: S&D only; high-round = 10+ rounds; blowout = 7 or fewer.
     - A flag is absent when its rounds are unknown. Missing is never false.

## How this compares with PickFinder

PickFinder shows these lines without a model check. Here a Valorant or CoD letter can exist only for a cohort that passed a
frozen forward test at real lines: event-clustered Brier against a market-free baseline, plus calibration. The test runs on a
settlement that no longer drops overtime and three-map series, so the record that decides letters is unbiased.

The filters use per-map agent, mode, overtime and blowout facts from the same verified history. They feed the existing card,
history series and Auto-build guards. Nothing new is shown as a pick.

## Not done, and why

- **No letters today.** Every cohort is far below 300 settled offers and 60 events. The VCT offseason and almost no CoD
  captures mean several weeks of forward lines at the least. Ops `valcod_release` shows the exact shortfall per cohort.
- **PrizePicks rules are an assumption, and this is the owner's call.** PrizePicks publishes no esports settlement page.
  The assumption feeds both the evidence the letters gate reads and the **member Track results**. member.settle_answers
  reads these receipts, so tracked PrizePicks Valorant / CoD lines held as unverified will now settle. Rollback:
  `SCOUT_VALCOD_PP_RULES=0`. Decided offers settled under the assumption are counted separately in every look.
- **`start_changed` stays pending.** Underdog's official 36 h esports delay rule is on file, but settle.py does not apply it.
- **No map won/lost fields.** Neither parser stores a per-team map score, so the map won/lost and won/lost map 1 filters need
  a parser change (VLR match page map scores; BP series map results).
- **Admin routes returned 401** to the read-only export: api/sports/admin/newsports/coverage, api/sports/status and
  api/sports/admin/model/grading-quality. Ops coverage was taken from api/sports/admin/ops.
- **Archived forecast segments are not read.** The evaluator indexes the live forecast store only. Captures sealed into
  archive segments before the first run are not scored, and that count is not reported yet.
- **No new collection was needed.** The PrizePicks (leagues 159 / 145) and Underdog collectors already capture both sports.
