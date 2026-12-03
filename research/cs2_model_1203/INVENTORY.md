# CS2 model track - S0 input inventory (written 2026-12-03, BEFORE any slice scoring in this folder)

Code read at worktree `C:/Users/tikic/cs2_scout_wt/model-cs2-1203`, branch `claude/model-cs2-1203`, fast-forwarded to
origin/main `aace19f1`. Data read: `snap_1128/cs2` (rows / last_prematch, MANIFEST, coverage.md, leakage.md), the three
saved `inputs=1` sample pages (`snap_1128/cs2/raw/inputs_sample`, 120 forecasts), the raw forecast pages
(`snap_1128/cs2/raw/forecasts_recent|forecasts_old`), the HLTV extract (`data/cs2_full/hltv`, extracted 2026-11-05T18:49Z) and
`data/lkb1_1113/hltv_2026-10-28_2026-11-13.json.gz`. Nothing was scored before this file was written.

Two things are kept apart throughout:
- **production saves it** = the value is written per forecast, at forecast time, in a table the forecast row points to, with a
  time that proves it existed before the line locked (forecast `logged_at`, plus any source time saved with it);
- **present in dev data** = it is in the snap_1128 / Nov 29-Dec 2 files I can use without new production pulls.

Snapshot facts that bound everything below: snap_1128 forecast rows were pulled WITHOUT `inputs` and with `forecasts.shadow`
reduced to live_raw + projection source + key list (MANIFEST sources `forecasts_recent` / `forecasts_old`). Only 120 forecasts
have their full inputs saved locally. A bulk `inputs=1` pull runs ~90 s per 500 rows under the writer lock (leakage.md s.2), so
it is NOT used here.

## 1. Which model serves which prop today (live, not shadow)

| stat x period | live projection | code path | consumes |
|---|---|---|---|
| kills Maps 1-2 | **perf-cm2** (cm-2 kills, live since 2026-10-20, rollback `CM2_LIVE=0`) | `cs2_scout._cm2_live` -> `cm2.projection` (`cm1.inputs` / `cm1.features`, artifact `cm2_model.json`, fit through 2026-09-30) | 14 features: log all-env kill rate, log environment (LAN/online) rate, log opponent allowance ratio, log1p weighted rounds, log1p env weighted rounds, log1p maps, LAN flag, own Elo/400, opp Elo/400, Elo diff/400, log own team historical rounds/map, log opp historical rounds/map, log opponent-adjusted player rate, log current-opponent factor |
| HS Maps 1-2 | **perf-cm2 kills x cm-2 HS/kill** (hs-cm2, live since 2026-10-21, rollback `CM2_HS_LIVE=0`) | same + `cm1.hs_ratio`; HS \| kills beta-binomial (`perf.hs_pmf`, kappa 100) | cm-2 kills features + shrunk HS per kill (k_hs 25) |
| kills / HS Map 1, Maps 1-3 | **perf-2** | `perf_live.projection` -> `perf.project` | time-weighted kill rate (HL 120 d, shrink K0 300 toward 0.93 x pro avg), LAN/online blend (KE 800), opponent kills-conceded factor (KO 300), **constant 21.74 rounds per map**, shrunk HS/kill. No Elo, no market, no format, no role |
| any, player not in HLTV | perf-2-bo3 (BO3.gg provisional) | BO3.gg rows | hidden / shadow-only since Oct 28 (D2 verdict CS2-1). Excluded from every slice below |
| AWPer HS stake | awp-hs-1 (live since Nov 12, rollback `CS2_AWP_HS_LIFT=0`) | grader gate | stake rule only - does not move the projection |

Market win price (`p_team_market` / `forecasts.p_win`) is read by the grader for the market-quality stake cap and old-pipeline
context only; `detail.market_in_projection` = False on every perf route.

## 2. Inputs per slice dimension of this study

For each: (a) where it lives, (b) production saves it per forecast with an as-of time?, (c) coverage on dev data,
(d) available before the line locks?

| # | input | (a) where it lives / code path | (b) saved per forecast with as-of? | (c) dev coverage (snap_1128 + local HLTV) | (d) pregame? |
|---|---|---|---|---|---|
| I1 | live projection lambda (kills / HS) | `forecasts.lambda`; `picks.lambda`; inputs.perf.lambda | YES - `forecasts.logged_at` | 100% of forecast rows (`projection_mean`) | yes (made_at < start enforced by last_prematch rule) |
| I2 | offered line, platform, line type, sides offered | `forecasts.line`, `forecasts.quote` (board_at, updated_at, sides) | YES - `quote.board_at` <= made_at checked 0 violations (leakage.md s.2) | 100% (`line`, `platform`, `line_type`); sides carry the null-availability artifact (verdict CS2-2) | yes |
| I3 | stat, period (Map 1 / Maps 1-2 / Maps 1-3) | `picks.prop`, `picks.scope` | YES (immutable pick row) | 100% | yes |
| I4 | series format (BO1/BO3/BO5) | inputs.`bo` (HLTV / source schedule); shadow.market_rounds.bo | YES in `forecasts.inputs` (logged_at) | NOT in snap rows. HLTV extract `player_map.bo` (scheduled format, `bo_source`) for matches to Nov 5; later matches: only inferable from the offer structure (a Maps 1-2 line on the same match = BO3+) | yes - the scheduled format is a pregame fact |
| I5 | market series win prob (closeness / favourite) | `forecasts.p_win` (2 dp) + `forecasts.odds_source`; inputs.`p_team_market` + `odds_provenance.retrieved_at` | YES - p_win column on every forecast row, logged_at; retrieved_at in inputs | p_win present in the raw forecast pages for every forecast id (to verify in the build: `odds_source` null => p_win 0.5 default = "no market") | yes (retrieved_at <= made_at; quote-age rules in market_odds) |
| I6 | opponent HLTV rank | inputs.`opp_rank`, `rank_band`; HLTV `team_rankings` table (stored daily snapshot) | YES in inputs (logged_at) | NOT in snap rows. Local `team_rankings` daily snapshots 2026-10-11 .. 2026-11-05 only; later matches -> last known (stale) rank | yes when the snapshot date < match day. Local snapshots are production's stored daily copies (MODEL_VERSIONS n0-r4) |
| I7 | Elo (own / opp / diff) | cm-2 tables (`cm1.inputs` elo_own/elo_opp), saved in inputs.perf.`cm2_live.inputs` + `.features` | YES for cm-2 rows (inputs.perf.cm2_live, logged_at) | NOT in snap rows. Local `work/team_match_ctx.csv.gz` has a RECOMPUTED Elo to Nov 5 -> "retrospective, timing-unverified" | yes in production (ratings after days strictly before the match day) |
| I8 | role: AWPer | inputs.`sniping`, `gate_sources.awp` (HLTV weapon stats 90 d, dated window end); HLTV `player_roles` / `player_awp` (wiki + weapon share) | YES (`sniping` + gate text with its window end date, logged_at) | NOT in snap rows. Local `player_roles` / `player_awp` = ONE Nov 5 snapshot (window Aug 3 - Nov 1) -> "retrospective, timing-unverified" for Oct matches | yes in production |
| I9 | role: entry / support (opening-duel share) | HLTV `map_player_stats.ok/od` (opening kills / deaths per map) | NO - no per-forecast field (inputs carry `opening` = None, `trade_pr`, `firepower`/`trading` None) | local extract to Nov 5 (as-of from maps strictly before the match day; HLTV row arrival times unverified) | derivable pregame from prior maps; NOT captured at forecast time |
| I10 | role: IGL | inputs.`is_igl`; `player_roles.is_igl` | YES (inputs) | local Nov 5 snapshot only | yes |
| I11 | expected rounds (closeness, OT) | perf-2: constant 21.74/map; cm-2: own/opp historical rounds per map + Elo; shadows: rr-1 `market_rounds` (H, rounds_sum), vm-1 (`rounds_mean`, `ot_prob`) in `forecasts.shadow` | YES (shadow blob per forecast, logged_at; market_retrieved_at inside) | snap kept only the shadow KEY list, not values | yes |
| I12 | actual rounds played in scope | HLTV match_maps / matches (own + opp score per map) | n/a (post-game) | local extract to Nov 5 + lkb1 to Nov 13 (+ a bounded `/admin/hltv_export` date window, if pulled) | **NO - post-game. Used ONLY to decompose error (rate vs rounds), never as a candidate input** |
| I13 | player rate windows (kpr, kpr_last5, form, rating, teammate ratings, kpr by map) | inputs.`kpr`, `kpr_last5`, `form_trend`, `rating`, `teammate_ratings`, `map_stats` | YES (inputs) | not in snap rows; HLTV history reconstructable to Nov 5/13 | yes |
| I14 | predicted maps (pre-veto) / confirmed veto | inputs.`map_probs` (veto-1 prediction), shadow.`veto` (state pending/confirmed, at) | YES | not in snap rows | pre-veto prediction yes; confirmed veto only once posted (often after the line is up) |
| I15 | LAN / online tonight | inputs.`environment.tonight`; cm-2 LAN flag | YES | not in snap rows; HLTV `lan` per match (extract) | yes |
| I16 | stand-in / roster confirmed | inputs.`is_standin`, `roster_confirmed`, `standin_for` | YES | not in snap rows | yes (as known at forecast time) |

## 3. Consumed vs exists-but-unused vs does-not-exist

**Consumed by the live projection (above):** player kill rate (all-env + environment), opponent kills-conceded / allowance,
opponent-adjusted player rate (cm-2), Elo own/opp/diff (cm-2 only), historical team/opponent rounds per map (cm-2 only),
history size terms, LAN flag, HS per kill. perf-2 routes (Map 1, Maps 1-3) consume no Elo, no rounds expectation, no format.

**Exists, saved per forecast, NOT used by any live projection:** market series win prob (`p_win` / `p_team_market`),
series format `bo`, opponent HLTV rank / rank band, AWP share (`sniping`, used for a stake gate only), IGL flag, `trade_pr`,
kpr last-5 / form / rating / teammate ratings, per-map player rates `map_stats`, pre-veto `map_probs`, rr-1 market-rounds
lambda (shadow), vm-1 veto-rounds lambda / OT prob (shadow), stand-in / roster flags (stake gates only).

**Exists in the HLTV database but NOT saved per forecast:** opening-duel share (entry role, `ok`/`od`), economy / pistol /
side / trade round data (r7: tested, no gain on pd-1), dated wiki role snapshots (collected daily since 2026-10-09, not
attached to forecasts).

**Does not exist anywhere:** a confirmed map pick at forecast time for most lines (veto posts after many lines are graded);
an independent second projection (no paid odds - owner Nov 9); a forecast-time record of the expected lineup beyond the
roster flags; per-forecast opponent HLTV rank in the snapshot rows (exists only inside the unpulled inputs blob).

## 4. Already-closed arms (not re-run as the answer here)

K1-K10 rate (kills_1116/rate), S1-S6 strength + Z1-Z5 (kills_1116/strength; Z1 = rr-1 failed holdout), rounds C1-C6
(kills_1116/rounds), r7 round-level groups, FACTOR_AUDIT rounds 1-9 (incl. H01-H23 opponent strength / closeness / OT /
kill share / entry / AWPer / IGL multipliers on the live projection - all rejected at real lines; B01-B12 market closeness
cohorts; R2_bo1_proj BO1 projection multiplier - failed train, 0 holdout lines), vm-1 (no gain), rm-1 / th-1 shadows.
A per-slice candidate below must therefore be a NEW form or a slice those arms did not cover, and is labelled low-prior.

## 5. Candidate-specific inventory

Appended below as a dated addendum once the S1 decomposition has picked the slice (rule: written before any S3 scoring).

## 5. Candidate addendum (2026-12-03, written after S1 / before any S3 scoring)

S1 (`slices.out.txt`, rule `SELECTION_RULE.md`) picked the **kills rank-direction cell** (own vs opponent HLTV rank;
error mass 0.506 x 2,976). A descriptive route split (`s1_rankdir_route.json`, not a re-selection) puts the gap on the
**perf-2 route** (kills fav - dog -1.29 [-2.15, -0.42]; perf-cm2 -0.37 [-0.86, +0.16]). perf-2 consumes no team-strength
term; cm-2 consumes Elo own/opp/diff. Candidate **cr-1** = a rank-direction multiplier on perf-2-route projections.

| input | (a) where it lives | (b) saved per forecast with as-of? | (c) dev coverage | (d) pregame? |
|---|---|---|---|---|
| live projection lambda + source | `forecasts.lambda`; source in `forecasts.shadow` (lm0/old_spread source) and inputs.perf.version | YES (logged_at) | 100% of dev props; source known on 95.3% (514 'unknown' early rows) | yes |
| opponent HLTV team id | inputs.perf.`round_share.opp_id` / `hltv_opp_team` | YES (inputs, logged_at) | dev: from the HLTV match row (98.7% joined) | yes |
| own HLTV team id | inputs.perf.`round_share.team_id` | YES (inputs) | dev: HLTV match row | yes |
| opponent rank | inputs.`opp_rank` = LATEST stored snapshot at forecast time (`hltv._ranking`) | YES, but a different as-of rule than dev | dev: `team_rankings` latest date < match day | yes |
| **own team rank** | `team_rankings` (HLTV Postgres, daily stored snapshots) | **NO - not saved per forecast anywhere** | dev: same table, Oct 11 - Nov 5 only; 4,071 props use a stale (Nov 5) rank | yes when read at forecast time |
| real offered line / platform / sides | `forecasts.line`, `forecasts.quote`, picks.book | YES | 100% | yes |

**Capture built (S2):** `cr1_capture.py` + hooks in `picklog.py` (`pick_row` / `write_row` / `_forecast`) + admin read
`/admin/cr1_capture.json` in `server.py`; branch `claude/model-cs2-1203`, commit `86ed0d9b` (+ freeze-guard test update `9d315a57`, escaped read-only open `35506214` = head); flag **`CS2_CR1_CAPTURE`**
(default OFF). Table `cr1_capture` in `cr1_capture.db` beside `picks.db`: forecast_id, pick_id, logged_at, read_at,
match_start, prop, scope, line, lambda, source, team_id, opp_id, snap_date, own_rank, opp_rank, bo, p_win, reason, rec.
Rank rule (identical to dev): latest stored snapshot dated strictly before the match day (UTC); a team absent from it =
unranked. As-of proof per row: read_at and logged_at (both before match_start for a pregame row) and snap_date < match day.
Not deployed, not enabled.

## 6. Re-plan addendum (2026-12-03, after the adversarial review; written before any new analysis except the row counts below)

- **Correction to I5 / s.1:** "no market" is marked by `forecasts.odds_source` = null, not by p_win = 0.5. In the perf-2
  dev rows: 2,511 have an odds source (thunderpick 2,010 / polymarket 501); 410 have none (306 of them p_win = 0.5
  exactly, 104 carry another p_win). The 2,511 reproduce the reviewer's count.
- **Correction to s.5:** the own-team rank is not saved per forecast, but the rank lead it served is not incremental to
  the market price (PROTOCOL.md s.1), so cr-1 is withdrawn and no new capture is needed.
- **mk-2p inputs (all saved per forecast, exported by `/admin/forecasts_page.json` without inputs):**

| input | where it lives | saved per forecast with as-of? | pregame? |
|---|---|---|---|
| live projection lambda | `forecasts.lambda` | YES (logged_at) | yes |
| projection route | `forecasts.shadow` lm0.live_source (else old_spread.source) | YES | yes |
| market win price | `forecasts.p_win` + `forecasts.odds_source` (null = no market) | YES (logged_at; odds retrieved_at <= made_at per leakage.md) | yes |
| comparator version | `forecasts.model_version` (tag) | YES | yes |
| live side / raw chance | `forecasts.pick`, `forecasts.probs_raw` | YES | yes |
| offered line / book / type / settlement | `picks.line`, `book`, `line_type`, `status`, `actual`, `result.hltv_match` | line YES; settlement post-game (scoring only) | line yes |

- Field check (no outcomes): lambda, model_version, pick, probs_raw, logged_at, line, p_win and a projection route are
  present and non-null on all 112,367 snap_1128 `forecasts_recent` rows; `replay_dev.py` ran the scorer on 62,404
  forecast rows / 12,249 picks rows of starts Nov 10-28 (PROTOCOL.md s.6). `git_commit` (deployed commit) is non-null on
  all 112,367 rows, and the model_version tag recomputed from each commit's files equals the logged tag on all 224
  (commit, tag) pairs.
