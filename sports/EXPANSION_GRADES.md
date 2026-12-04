# Soccer and tennis model estimates

Owner request, 2026-11-17: connect forecasts and publish grades on the existing
Scout board. This releases model estimates, not a claim of validated accuracy.

`expansion-count-predictive-v1.1` uses up to 20 distinct completed games at the
same player, competition, stat and period; at least five are required. Inputs
must be known before issuance, and the canonical event must still be scheduled.
Missing, conflicting or nonparticipating results never become zeros.

Soccer counts use a Poisson-Gamma predictive distribution, widened when observed
game variance is greater. A half-count prior retains uncertainty after all-zero
results. It models historical rates and variation, not opponent tactics,
projected minutes, injuries or weather. Full-match/regulation equivalence is
restricted to the listed non-knockout league competitions.

Tennis scores use finite categorical distributions with one total pseudogame
spread over score support. Aces, double faults and breaks use the count model.
Full-match histories require matching best-of format. A known current surface
requires matching historical surface. First-set history is never full-match
history. Explicit Challenger/WTA125 singles formats use these official rules,
checked 2026-11-17:

- [ATP 2026 Circuit Regulations](https://www.atptour.com/-/media/files/rulebook/2026/2026-rulebook-chapter-1_atp-circuit-regulations19dec25.pdf)
- [WTA 2026 Rulebook](https://photoresources.wtatennis.com/wta/document/2025/12/24/b300b2a4-8d71-4346-969f-1f6b9399661f/2026-WTA-Rulebook-12-22-2025-.pdf)

The unchanged `gradecore.policy` assigns letters to offered sides using its
existing payout policy and non-push probabilities. Unknown variant payouts do
not receive invented letters or EV. No stakes are assigned by this new model.
Cards identify Model estimates and retain real sample counts and push counts.
One-sided lines (decision 1, 2026-11-20): the graded side is the higher-chance
OFFERED side, with the model's own chance for that side (the
`gradecore.policy.grade_offer` rule). When the model favours the side the line
does not offer, the offered side gets its honest low chance and letter (usually
Lean); no letter is ever shown for a side the line does not offer. Two-sided
lines and lines that offer the model's side are unchanged (byte-identical).
No existing sport's grading rules, models or containment change.

The existing learning worker publishes with `SPORTS_FORECAST=1`; training stays
off. Each sport has its own append-only `forecasts.db`, storing exact offer
revision, identity, inputs, probabilities and model/policy versions. Identical
inputs retain original issuance; changed inputs append a new prediction.
Member reads use a bounded materialized file, with no fitting or history scans.

Completed outcomes append model-evaluation reviews. Corrections append another
review without rewriting a forecast. These are not bookmaker retirement/void
settlements or member-pick tracking. The existing residual experiment remains
shadow-only. Automatic model promotion or recalibration is not enabled.

Database budget: 128 MB per sport. Publication receives one-third of the existing
20-second learning-worker budget, evaluation one-sixth. No new service or paid
resource. Tennis history backfill uses seven-day bounded windows.

Release checks cover distributions/pushes, offered sides, unknown payouts,
input timing, identity/format/surface/period isolation, immutable issuance,
corrections and desktop/phone cards. Passing them does not establish prediction
accuracy. Forward calibration and complete data coverage remain separate work.

## sg-scope (2026-11-20): extra-time scope per fixture, kept extra-time history, history inputs

Owner mandate 2026-11-20: every offered soccer / tennis prop gets a grade from a model. This part removes
`extra_time_scope_unverified` at the root and widens history inputs where a walk-forward passed.

- **Scope per fixture** (`sports/expansion_scope.py`). ESPN scoreboards now carry each fixture's stage
  (`season.type` id + slug), leg and final period / clock into the catalog. The history job keeps the finished
  matches' stage outcomes in `stages.json` (bounded 1.5 MB, survives the 100-day catalog). A full-game line in a
  competition outside `REGULATION_LEAGUES` equals the regulation total when the fixture is a first leg, or its
  stage (or the same stage name in earlier seasons) has >= 2 drawn single-leg full-time finals and no extra-time /
  penalty finish. Otherwise the fixture CAN reach extra time and the platform rule decides:
  PrizePicks counts extra time (not shootouts), Underdog counts regulation + stoppage only. Both rules are CITED,
  not read first-hand (the X post returned 402, the Underdog page 403 on 2026-11-20); with `ET_SHARE = 0` the
  PrizePicks rule changes no chance, only which box total a model review uses. An extra-time finish in the stage
  or in the same-named stage of an earlier season vetoes "no extra time".
  `REGULATION_LEAGUES` lines are untouched (byte-identical forecasts: 4,026 of 4,026 graded grid cases).
- **Walk-forward** (pre-registered, `cs2_scout_ops/logs/soccer_grades_1120/scope/`): 4,444 fixtures classified
  "no extra time" from earlier finals only across eng.1, ita.1, aus.1, mex.1, usa.1 and UCL, 0 went to extra time.
  For PrizePicks lines on fixtures that can reach extra time, a regulation + 30-minute mixture lost to the
  regulation predictive (log loss +0.0063, 95% CI +0.0050..+0.0079; box totals incl. extra time came in 7.4% under
  the regulation projection). So `ET_SHARE = 0`: those lines use the regulation predictive and settle on the
  extra-time box total (`settle_scopes`), else the 90-minute total. That predictive on those fixtures: ECE 0.0198
  (control 0.0114, diff CI +0.0026..+0.0141), bias +0.0267 (CI +0.020..+0.034) - inside the pre-registered bounds
  but leaning Over (knockout games run lower than the regular-season history; no stage factor is applied).
- Test lines in the walk-forward are synthetic (floor of the prior mean + 0.5): calibration evidence, not hit rate
  at offered lines. ATP/WTA full-match lines unlocked by the tour format rule had no walk-forward here.
- **Extra-time history is kept**: ESPN summaries of AET / penalty finals are stored as scope `full_game`
  (`includes_overtime` yes / unknown; shootout kicks are not in ESPN's player totals). Regulation readers skip them.
- **History inputs** (`PROMOTED_INPUTS`, same pre-registered criterion: ECE within 0.03 of the graded control at the
  upper 95% bound, |bias| <= 0.03): aus.1 ESPN shots / shots on target / goals / assists / fouls (ECE 0.0117 vs
  control 0.0114, diff CI -0.0041..+0.0047; aus.1 saves NOT promoted: bias -0.054 on 548 tests);
  FotMob passes / tackles / crosses / clearances / dribbles for mex.1, aus.1, usa.1 and UCL (ECE 0.0104-0.0197 vs
  eng.1 FotMob 0.0153, every diff CI upper bound <= 0.0153). Newer competitions get 4 more "deficit" summaries a run (never-read finals of
  teams with an offered fixture, ESPN only, +6 requests max), read once each.
- **Tennis tour format** (`expansion_formats.tour_rule`): from ESPN's Grand Slam flag, WTA singles and ATP
  non-major singles (ATP Finals included) are best of three; men's majors and Next Gen are not inferred. Used for
  full-match lines and their history only; set-scope lines keep their bytes.
- **Ops**: `learning-status.json published_model.pending_by` counts each pending reason by
  competition | stat | platform (top 60).
- Stakes: unchanged (this model assigns none); new paths carry `scope_rule` / `settlement_scope` / `format_rule`.

## Component models for the other stat types (sg-stats, 2026-11-20)

`expansion-components-v1` (`sports/expansion_stats.py`) gives a model, a letter and a
chance to the soccer and tennis stat types the count model never graded. It builds
each one from component stats the history workers already store, and collects
nothing new. Count-model forecasts keep their exact payloads and ids. A golden test
pins one against origin/main e6e155d. Component-model offers run after every
count-model offer, so the research and publish budgets cannot drop an existing grade.

| Stat (book label) | Model | Walk-forward tier |
|---|---|---|
| Goal + Assist (PP), Goals + Assists (UD) | count predictive on the per-game goals + assists, population prior (m0 0.153, k 8) | failed (A band 69% printed / 63% hit) |
| Cards (UD; 0.5 lines only, where the red-card weight cannot matter) | count on yellow + red, prior (0.131, 16) | close (max band gap 1.3 pts) |
| Shots Assisted (PP) | count on FotMob chances created, prior (0.657, 4) | close (1.8 pts) |
| 1H Goals (UD) | regulation-goals predictive, prior (0.090, 8), binomial thinning at the measured first-half share 0.442 | passed |
| Outfield Fantasy Score (PP) | PP playbook formula per past game, kernel mixture, 0.2 shrink to 8.05 | close (2.3 pts) |
| Goalie Fantasy Score (PP) | 5 + 2 x saves - 2 x conceded (catalog score) + 5 clean sheet, Student-t, 0.4 shrink to 9.36 | failed (3.4 pts) |
| Fantasy Score (PP tennis) | 10 + games won - lost + 3 x sets won - 3 x lost + 0.5 x aces - 0.5 x DFs, kernel mixture | failed (games/sets part only) |
| 2nd Set Total Games (PP tennis) | both players' set-2 games, finite-score Dirichlet | failed |
| 1st Set Total Games Won (PP), Fouls Committed / Fouls Drawn (UD) | the existing count model (label maps only) | (count model) |

- **Tiers.** All three tiers ship at 0 units, each with its letter, its chance and a definite stake reason (display gd-1).
- **Walk-forward data.** Every forecast used only that player's earlier games (latest 20, at least 5). The test covers:
  - 2,749 ESPN match summaries across nine leagues;
  - 1,449 FotMob matches from the top five leagues;
  - ESPN ATP/WTA set scores for Jan 1 – Nov 19, 2026.
- **Tuning and holdout.** Every setting was chosen on matches before Sep 1 by tune-window log loss. The Sep 1 – Nov 19 holdout was NOT scored only once: it was printed in a partial-data smoke run and in a first full run, and the population priors and shrinkage were added after that first run. It is therefore not untouched.
- **Tiers.** The pre-registered rule ('passed') is met by 1 of 8 models (1H Goals, whose evidence is almost all one Under band). The 'close' tier and its 3-point cut were defined after the holdout had been seen.
- **Lines.** The lines are synthetic. Count models use fixed offered values (0.5 / 1.5 / 2.5), and fantasy uses the player's history mean plus offsets. No past real lines exist for these stats.
- **Underdog letters.** Underdog soccer lines are Higher-only, and on 0.5 lines the model picks Under almost every time. Those props get a chance but, under the current letter rules, rarely a letter.
- **Reliability.** Over-chance deciles for the 0.5-line count models are in `stats/reliability_and_size.json`.
- **Where the evidence is.** Tables are in `cs2_scout_ops/logs/soccer_grades_1120/stats/wf_final/`.
- **FotMob fields.** FotMob lists a stat only when it is non-zero. Across 44,170 played player-games there was no contradiction, and the key shares are in `fotmob_zero_check.json`.
  - An absent FotMob component counts as 0 when FotMob reported that player's match, which is shown by a minutes row.
  - The live crosses and attempted-dribbles histories hold only non-zero games. They are therefore biased toward Over. This release does not change them.
- **Not modelled.** PrizePicks tennis "Matches Won" covers a whole tournament, not one match, so it is not modelled.
- **Unverified scoring rules, all at 0U:** FotMob tackles (won or attempted), the PrizePicks goalie start and clean-sheet conditions, the tennis fantasy formula (Rotowire) and Underdog Cards above 0.5.

## Thin-history models (soccer-grades-1120)

Lines whose player has fewer than 5 exact past games were left blank (`more_exact_history_needed`). They now get a
letter and chance from a population-prior model at **0U** with a definite reason; lines with 5+ games keep the
unchanged count model (byte-identical).

| Model | Lines | Walk-forward (tune < 2026-09-01, holdout 09-01..11-19, synthetic lines) | Stake |
|---|---|---|---|
| thin-1 | soccer shots, shots on target, goals, assists, fouls, saves (ESPN inputs) | passed: shots, SOT, goals, assists, fouls; failed: saves | 0U, tier reason |
| thin-t1 | tennis games won / played, sets won / played, tie-breaks (full match, tour best-of known), set-1 games won / played | **failed** every stat (Brier equal to the base rate, bands outside their intervals; v1 with an all-player prior failed worse and was scored first, so the holdout was seen twice) | 0U, "missed its walk-forward test" |

thin-t1 prior: ESPN ATP / WTA singles, the tune window's thin player-matches per (gender, best-of, scope, stat);
K = 20 for every stat (a player's own 0-4 matches add almost nothing - the line's matchup is not in the model).
Challenger / WTA 125 use the tour prior untested. Evidence: `cs2_scout_ops/logs/soccer_grades_1120/integrate/wf/`.
(thin-2 and thin-t2 below now cover the stats this table left blank.)

## Gaps closed after review e5a86ac (decisions 1-4, 2026-11-20)

- **One-sided lines (decision 1).** See "One-sided lines" above: the graded side is the higher-chance offered side.
- **Member reasons (decision 2).** Member cards show short facts mapped in `workspace_expansion.member_stake_reason`
  ("Stake 0U · new model", "Stake 0U · under 5 past games", "Stake 0U · payout not published"). The stored forecast
  keeps its full reason (admin / ops / logs) and its bytes and id.
- **Failed-test models letter at 0U (decision 3).** Every thin / component tier below ships its letter at 0 units.
- **Member scope (decision 4).** A lettered line with no saved game (thin / population models) still gets its member
  card (the card's average shows "—").
- **thin-2** (soccer, 0-4 exact games): FotMob counts - passes (close), crosses (close), attempted dribbles (passed),
  tackles (failed), clearances (failed) - and the component models Shots Assisted (failed), Goal + Assist (passed),
  cards (failed), outfield fantasy (failed), goalie fantasy (failed), 1H goals (thin-1 goals prior thinned, untested).
  Population prior per position group, tune window before 2026-09-01, holdout 2026-09-01..11-19 scored once on the
  frozen definition (`cs2_scout_ops/logs/soccer_grades_1120/gaps_1120/wf_thin2.py`, `thin2_walkforward.json`).
  Rows outside FORECAST_INPUTS stay weight 0: such a line gets the prior alone (n = 0).
- **thin-t2** (tennis, 0-4 exact matches): aces, double faults, break points won and the PrizePicks tennis Fantasy
  Score, population prior per (tour, best-of) from theScore singles details (`wf_thin_t2.py`,
  `thin_t2_walkforward.json`; tiers in the code constants).
- **Identity.** First rosters: a never-loaded team of an offered fixture (board offers plus every league tab's last good
  rows) gets a roster-only ESPN read, next kickoff first, up to 4 a run on their own 4 requests, after the base work.
  Checked book player labels (`BOOK_PLAYER_ALIASES`, hand-checked: same team / tournament, same start, other side
  exact; never fuzzy). A tennis pair listed by the tour store and its Challenger / WTA 125 store at the same start is
  one match (tour identity). PrizePicks set lines name the opponent as "<name> 1st Set" (exact period suffix accepted).
- **Board.** PrizePicks demons / goblins without the side field are More-only (9,031 of 9,031 listed rows); PrizePicks
  tennis Fantasy Score rows (their own projection type) reach the board.
- **Not closed, with reasons:** PrizePicks "Matches Won" (a whole-tournament count; whether earlier-round wins count is
  not published; one goblin row seen in four pulls, never on the standard board) is not modelled. Doubles pairs have no
  stored doubles fixtures (the ESPN / 365Scores collectors read singles), so they get no identity and no letter.
  Lines on a PrizePicks league tab that was not re-read within 300 s are hidden by the member freshness rule (the
  PrizePicks request level is rate-limit bound and unchanged).


## FotMob team-name aliases (fm-team-1204, data repair)

The FotMob match join (`sports/expansion_soccer_detail.resolve_match`) needs each FotMob team name to equal an ESPN name,
short name or abbreviation, or an exact FotMob-id-keyed `TEAM_ALIASES` entry. Bayern München (9823), Mainz 05 (9905),
Hamburger SV (9790) and 1. FC Köln (8722) matched nothing, so their matches (both sides) had no FotMob rows. They are now
aliased to ESPN 'Bayern Munich' / 'Mainz' / 'Hamburg SV' / 'FC Cologne', each verified on one fixture in both feeds (ids in
the code and in MODEL_VERSIONS.md "fm-team-1204"). The score and exact-roster checks still apply. The missing matches are
re-read on the collector's daily rotation (not prioritised). Meanwhile a player with 0 FotMob games is held by elig-1
and one with 1-4 FotMob games against 5+ stored games by hc-1; from 5 games the model letter applies.

## Eligibility holds (expansion-elig-1204, containment, not tested model changes)

A soccer / tennis letter needs matched, complete player history. Registered in MODEL_VERSIONS.md ("elig-1 / hc-1 / ir-1 /
elig-1s / elig-1d"); frozen definitions in `cs2_scout_ops/logs/expansion_elig_1204/PREREG*.md`.

| Tag | Flag (default) | Rule |
|---|---|---|
| elig-1 | `EXPANSION_ELIG_1` (ON) | 0 player games in the model -> Lean 0U (model letter kept in `lean_cap`) |
| hc-1 | `EXPANSION_COVERAGE_HOLD` (ON) | thin row with < 5 stored input rows while the player has 5+ stored games, or an incomplete stat-facts read -> Lean 0U; gated links only after a complete re-read |
| ir-1 | `EXPANSION_INGEST_RAMP` (ON) | a source still reading a competition's backlog (collector-declared) is left out of research |
| elig-1s | `EXPANSION_ELIG_ZERO_STAKE` (ON) | held / 0-game rows 0U (ua-1 Lean 0.5U when =0; owner call) |
| elig-1d | `EXPANSION_ELIG_DISPLAY` (ON) | carried pre-elig letters on held lines shown as Lean; held rows state the model sample |
| elig-1f | `EXPANSION_ELIG_FAILED_THIN` (ON; worker and web, rollback =0 on both) | thin row, 1-4 player games, walk-forward tier FAILED its registered test -> Lean 0U |
| elig-1f (unpassed arm) | `EXPANSION_ELIG_UNPASSED_THIN` (OFF; worker and web, =1 on both) | the same for a close / untested / missing tier - no tested basis, a proposal (combined-1204 POLICY_EVIDENCE.md) |
| xrg-1 | `EXPANSION_RATIO_GUARD` (OFF since combined-1204; worker and web, =1 on both) | a letter at >= 85% with the projection over 2x / under half the line (line >= 1) -> Lean 0U - no tested basis, a proposal |
| elig-1p | `EXPANSION_ELIG_PASSED_STAKE` (ON) | 1-4-game thin letter or Lean of a passed tier: letter and chance kept, stake 0U (owner call vs ua-1) |
| elig-1c | `EXPANSION_ELIG_COMPONENT_STAKE` (ON) | component model (not thin, not doubles) whose walk-forward tier is failed / close / untested: letter and chance kept, stake 0U "new model" (owner call vs ua-1) |
| ecw-1 | `EXPANSION_CHANCE_WITHHOLD` (ON) | held lines show no chance (board, card, comparisons, receipts), cannot be tracked, and name their hold |

Thin rows with 1-4 games of a PASSED tier keep the model letter at 0U (elig-1p); no thin row's letter is a tested stake.
