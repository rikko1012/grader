# Scout Sports model register (sm-1 / mi-1 / sports-gp-1) - written and committed BEFORE any comparison

Registered 2026-10-23 by the model agent, before any candidate was fitted or scored. The commit that adds this file
precedes every result in `sports/research/results/model_*`. Changing anything below after results exist makes the
affected result **post-hoc / development evidence** and it must be labelled so; the locked test is scored once per
registered candidate set (section 9).

Owner rules applied: chronological train / tune+calibration / locked test grouped by game; promotion criteria before
comparisons; failed candidates stay shadow; no invented weights (every coefficient is fitted on train or tune and
reported); factors get influence only with measured effect; one distribution per prop for every line and both sides;
unconditional pOver / pUnder / pPush; grades from unrounded calibrated probabilities; stakes 0 until a registered gate
passes; replay-deterministic.

## 1. Markets

| Sport | Markets (canonical keys, sports/markets.py) | Box-score source |
|---|---|---|
| NBA | points, rebounds, assists, threes (3-pointers made) | ESPN summary box score (ds-1 `nba_pg`) |
| NFL | pass_yds, rush_yds, rec_yds, rush_att (carries), rec (receptions) | nflverse weekly player stats (ds-1 `nfl_pg`) |

Combos, touchdowns, double-doubles, spreads / totals are out of scope (capability gate refuses them).

## 2. Data (ds-1, sports/model/datasets.py)

- NBA: ESPN public site API, every final regular-season, play-in and playoff game of 2023-24, 2024-25, 2025-26 and the
  current 2026-27 season through 2026-10-22. Player rows: minutes, points, FGM/FGA, 3PM/3PA, FTM/FTA, OREB/DREB/REB,
  AST, STL, BLK, TOV, PF, +/-, starter flag, did-not-play + reason. Team totals per game. ESPN pickcenter game spread /
  total when present (provider and capture time NOT stated - treated as near-closing).
- NFL: nflverse-data releases 2022-2026: weekly player stats, snap counts (PFR id -> gsis id via players.csv),
  schedules (kickoff, roof, temp, wind, closing spread / total), play-by-play (red-zone targets / carries inside the
  20 and the 10; team plays; neutral pass rate). A player with offensive snaps but no stats row is a ZERO row (he
  played and recorded nothing); a player in neither file did not play.
- Point-in-time: a row may feed a forecast only if its game started before the forecast game AND its rule-based
  known_at (start + 4 h NBA, start + 6 h NFL) <= forecast_at. Historical forecast_at = game start - 60 min.

## 3. Eligible rows (defined from pre-game information only)

The distribution is CONDITIONAL ON PLAYING (pick'em platforms void a DNP; Kalshi settles an inactive player at a fair
price) - a player who does not play is not an outcome of the prop. The probability that an eligible player does not
play is reported separately (diagnostic), never mixed into pOver / pUnder.

- NBA: played (minutes > 0); >= 5 prior played games in ds-1; mean minutes of the last <= 10 prior played games >= 15.
- NFL (QB / RB / WR / TE; played = offensive snaps > 0 or a stats row): >= 3 prior played games; pool by market from
  the mean of the last <= 6 prior played games: pass_yds - position QB and mean pass attempts >= 15; rush_yds and
  rush_att - mean carries >= 6; rec and rec_yds - mean targets >= 3.

## 4. Partitions (by game start; every row of one game falls in one partition)

| Sport | Train | Tune + calibration | LOCKED test | Secondary locked (out of time) | Prospective |
|---|---|---|---|---|---|
| NBA | start < 2025-10-01 (2023-24, 2024-25) | 2025-10-01 <= start < 2026-02-01 | 2026-02-01 <= start < 2026-07-01 | - | forecasts after the sm-1 freeze |
| NFL | seasons 2022-2024 | 2025 weeks 1-9 | 2025 week 10 - postseason | 2026 weeks 1-7 (played before 2026-10-23) | forecasts after the sm-1 freeze |

NBA 2026-27 games before the freeze are used only in the final refit (never scored). History features of a row may
use earlier rows of any partition (they are inputs, not labels); every fitted parameter (population priors,
shrinkage strength, regression coefficients, dispersion, residual distributions) is fitted on TRAIN rows only;
distribution family, half-lives and calibration are chosen on TUNE only.

## 5. Candidates

Baselines
- **B0 hist-rate** - the player's last <= 10 prior played games: projection = their mean; distribution = their
  empirical CDF (CRPS); binary probability at a line = (games over + 0.5) / (n + 1). NLL not defined (reported n/a).
- **B1 history-shape** (the data branch's incumbent `projection.baseline` + `fair.py`): recency-weighted mean (half-life
  10 games NBA / 5 NFL, last <= 40 / 20 games), distribution = fair.py shape with `dispersion.json` as shipped. Note:
  dispersion.json was fitted on 2025-26 NBA and 2025 NFL box scores, which overlap the tune and test partitions - this
  favours B1; it is kept as the incumbent reference unchanged.

Statistical-only candidate **sm-1** (no market input of any kind)
- NBA mean: E[minutes] x per-minute rate x exp(beta . x). E[minutes] = exponentially weighted prior minutes (half-life
  h_m in {3, 5, 10} games, chosen on tune). Rate = empirical-Bayes shrinkage (sum_w stat + k * r_pos) / (sum_w min + k)
  with weights of half-life h_r in {10, 20, 40}; r_pos = train population per-minute rate of the position group (G /
  F / C), k fitted on train by Poisson deviance. Minutes and rate are estimated separately and multiplied ONCE (one
  measure of opportunity, one of conversion - no second opportunity measure is stacked).
- NFL mean: E[opportunity] x efficiency x exp(beta . x): rec = E[targets] x catch rate; rec_yds = E[targets] x yards
  per target; rush_att = E[carries]; rush_yds = E[carries] x yards per carry; pass_yds = E[attempts] x yards per
  attempt. E[opportunity] = EW mean (half-life in {2, 4, 8} games, chosen on tune); efficiency shrunk to the train
  position prior with k fitted on train.
- beta . x: candidate features (sports/features.py, status "available + candidate" with a computed definition) enter
  only through the selection protocol below. beta fitted on train by a Poisson log-link GLM with the base mean as
  offset (yards markets use the same log-link quasi-Poisson fit).
- **Feature selection protocol** (tune only): each candidate feature is added alone to the offset-only base and fitted
  on train; it is KEPT if its tune CRPS improvement has a game-clustered 95% bootstrap interval entirely below 0. The
  kept features are then fitted jointly; the joint model is used only if its tune CRPS beats the base with an
  interval entirely below 0, otherwise sm-1 = the base. Every feature's tune effect (point + interval) is published
  in the registry's `observed_effect`, kept or not.
- **Distribution families** (one per market, chosen on tune by mean CRPS; all centred on the same sm-1 mean):
  counts (NBA points / rebounds / assists / threes, NFL rec / rush_att): Poisson; negative binomial with
  var = mu + alpha mu^2 (alpha ML-fitted on train); opportunity mixture = joint distribution computed by deterministic quadrature (amendment A1) of opportunity (minutes / targets / carries / attempts drawn from the train distribution of actual /
  expected opportunity) then outcome given opportunity (NB conditional on minutes; receptions ~ Binomial(targets,
  catch rate); threes ~ Binomial(3PA, 3P%)); empirical-ratio (train ratios y / mu of the same mu-quintile).
  yards (NFL pass / rush / rec yards): normal with var = a mu + b mu^2 (train fit); empirical-ratio; opportunity
  mixture (opportunity draw, then yards = n * efficiency + sqrt(n) * sigma * e with e drawn from the train
  standardised per-game residuals - right skew kept; receptions <= targets and completions <= attempts in every draw).
- **Calibration cal-1** (fit on tune, frozen for test): per market a mean factor c (mu -> c mu) and a dispersion scale
  s (spread around the mean scaled by s) on the grids c in 0.90..1.10 step 0.01, s in 0.80..1.30 step 0.02, searched
  by coordinate descent (c with s = 1, then s, then c again; amendment A1) by tune CRPS. Probabilities used for grades are the calibrated distribution's.

Market track (statistical-only and market candidates are never pooled into one claim)
- **mi-hist** (history study only): sm-1 + game spread / total features (ESPN pickcenter NBA, nflverse closing lines
  NFL). Labelled "market-informed (closing game lines; available about kickoff)". Same selection protocol, separate
  table; never used as evidence for the statistical-only candidate.
- **sharp-2** (foundation, market-only, Kalshi midpoint ladder + dispersion.json shape) and **mi-1** (market-informed:
  location solved from the same eligible Kalshi rungs, shape = sm-1's calibrated distribution for that player) are
  FORWARD ONLY: no historical player-prop quotes exist in ds-1 or the store (sports/AUDIT.md). The anchor is Kalshi
  only; the target books (PrizePicks, Underdog) are never in the anchor and the target line / price is never an input.
  When a target-book offer exists, mi-1 and sharp-2 use the same rungs (same eligibility: sharp2.eligible_rung).

## 6. Metrics (all declared now)

- Projection: MAE, RMSE, bias (mean prediction - actual) of the mean.
- Probability (primary): mean **CRPS** over the integer support = sum over every threshold k of the Brier score of
  P(X <= k); it scores every alternate line at once. Secondary: NLL of the observed integer (P floored at 1e-6),
  log-loss and Brier of the binary event X > L_ref at the reference line, central 50 / 80 / 90% interval coverage.
- Reference line L_ref (defined pre-game, independent of every candidate): floor(B0 mean) + 0.5 (half point, no push).
  Push behaviour is checked separately at the whole line round(B0 mean).
- Reliability: 10 equal-width bins of P(X > L_ref), bins with n >= 50; ECE = sum n_b |mean p_b - hit_b| / n;
  calibration-in-the-large = mean p - hit rate.
- Uncertainty: paired differences (candidate - baseline) with **game-clustered bootstrap** 95% intervals (B = 2,000,
  seed 20261023); secondary **date-block** bootstrap (NBA: ISO week blocks; NFL: season-week blocks).
- Slices (declared): sport, stat, side (favoured side at L_ref: Over if P(X > L_ref) > 0.5), role (NBA: started his
  previous game yes / no; NFL: position QB / RB / WR / TE), history depth (NBA prior games 5-9 / 10-19 / 20-39 / 40+;
  NFL 3-5 / 6-11 / 12+), probability band of P(X > L_ref) (< 0.4 / 0.4-0.6 / >= 0.6), season type (regular /
  postseason). Price bands exist only for real quotes (forward).

## 7. Promotion criteria (history gate H, per market, on the LOCKED test)

sm-1 is **history-validated** for a market only if ALL hold:
1. CRPS difference vs B1 and vs B0: 95% game-clustered interval entirely below 0.
2. Reference-line log-loss difference vs B1: point estimate <= 0.
3. Calibration at L_ref: |calibration-in-the-large| <= 0.02 and ECE <= 0.03.
4. 80% central interval coverage within [0.76, 0.84].
5. No declared slice with n >= 300 whose CRPS difference vs B1 has an interval entirely above 0.
6. NFL: the secondary locked test (2026 weeks 1-7) CRPS difference vs B1 has point estimate < 0.
A market that fails stays shadow (research only, projections may be displayed with their validation state).

History validation is NOT a stake gate. **Forward gate F** (per sport x market group, on forecasts recorded after the
freeze, at REAL offered lines, settled): >= 300 distinct settled props from >= 100 distinct games; chosen-side
calibration |mean p - hit rate| <= 0.03 with the game-clustered interval of (hit - p) containing 0; log-loss at the
offered line better than sharp-2 on the same props (interval entirely below 0) or, where sharp-2 has no anchor,
better than B1. Reviews only at 300 / 600 / 1,000 settled-prop windows. Until F passes for a group: stake 0 and the
grade policy shows the validation state (section 8). Promotion additionally needs the existing owner release
process - nothing auto-promotes.

## 8. Grade policy sports-gp-1 (separate from every esports band)

- Input: the calibrated distribution's UNROUNDED unconditional probability of each OFFERED side at the offer's line.
  A side that is not offered is `unavailable` (no probability shown as tradable, cannot enter a slip).
- Chosen side = the offered side with the higher unconditional probability.
- Bands (chosen-side unconditional probability p; anchored on published Underdog break-evens, sports/AUDIT.md 1 -
  lowest 53.45%, highest 55.59%): A p >= 0.60; B 0.5559 <= p < 0.60; C 0.5345 <= p < 0.5559; below 0.5345 = "Lean
  Over / Lean Under". PrizePicks payouts are unpublished, so no band claims a PrizePicks break-even.
- Output fields (separate): `validation_state` (unvalidated / history-validated / forward-validated), `band` (the
  letter the probability falls in), `grade` (= band only when validation_state is forward-validated, else None),
  `stake_units` (0 until gate F; then sports-sp-1), `stake_reason` (why 0), `data_quality` (codes: thin history,
  role change, teammate absence unknown, no Kalshi anchor ...). A 0U pick keeps its letter + reason once validated; it
  never becomes a Lean because its stake is 0.
- Concise member text while unvalidated: "Projection only - model not yet validated" (no confidence words).

## 9. Prospective freeze, inspection and retraining

- The forward artifact = the configuration chosen on tune (family, half-lives, kept features, cal-1), refit on every
  ds-1 row through 2026-10-22; its sha256 is recorded in MODEL_CARD files and in each Forecast (artifact_version).
- Forward forecasts count only if forecast_at > freeze time and < event start. Same inputs + artifact + seed replay
  the identical Forecast.
- The locked test is evaluated ONCE for this registered candidate set; results are committed as is. Any re-run after
  changes is labelled post-hoc.
- Retraining (worker only, `train learn` checks it): cadence weekly (NBA every 7 days; NFL on Tuesday after a week's
  games) OR sample trigger >= 2,000 new settled NBA player-games / >= 600 NFL player-games since the last fit. A
  retrain makes a CHALLENGER artifact in the registry (same frozen configuration, new data); the champion is never
  replaced automatically.
- Every settlement updates the scorecard and the diagnostic queue (largest |PIT - 0.5| misses, settlement
  corrections, voids) automatically in the worker.

## Amendments (each dated, all BEFORE any comparison was run)

- **A1 (2026-10-23, before any fit or score):** (a) the opportunity-mixture family is computed by deterministic
  quadrature over opportunity counts / 40 quantiles of the train opportunity-ratio distribution / 25 quantiles of the
  train standardised residuals instead of seeded Monte-Carlo draws - same model, exact and replay-identical without a
  seed; (b) cal-1 searches its two grids by coordinate descent instead of the full product (cost); (c) ESPN summaries
  carry the CURRENT injury report (dates of the read day, 2026-10-23), not the report at game time, and historical
  NBA pickcenter game lines are empty for the games checked - so NBA historical injury context is taken only from
  box-score did-not-play rows, and NBA mi-hist runs only if game lines exist for >= 50% of eligible rows (coverage is
  reported either way); (d) NFL rush_att has no separate opportunity under it, so its mixture family is not defined
  (Poisson / NB / empirical-ratio compared).
- **A2 (2026-10-23, after a development run on train / tune only, before any locked-test score):** (a) the sm-1 base
  includes a fitted intercept (train) - without it any feature with a non-zero mean passed the tune test by acting as
  a level shift (seen in development: `postseason` "passed" on a tune partition with no postseason game); (b) a
  feature that is constant or has < 30 known values on the tune rows is recorded "not evaluable on tune" and cannot be
  kept. No locked-test row had been scored.
- **A3 (2026-10-23, after the NFL tune-partition dry run of the scoring code, before any locked-test score):** interval
  coverage of a DISCRETE forecast is measured with the randomised PIT (the expected share of [F(y-), F(y)] inside
  the central band; exactly the nominal level for a calibrated forecast). The inclusive quantile interval
  [q_(1-l)/2, q_(1+l)/2] over-covers by construction when atoms are large (receptions: 0.90 "80%" coverage on tune
  for a forecast whose PIT is calibrated) - criterion 4 would have rejected every count market for a reason that is
  not miscalibration. The inclusive-interval number is still reported (`cov80_inclusive_interval`). Criterion 4's
  band [0.76, 0.84] is unchanged.
- **A4 (2026-10-24, integration repair; before any mkt-fanduel / mkt-betrivers forecast exists - the code that can
  write one lands in the same commit as this text):** the direct book feeds FanDuel (own sbapi feed, Ohio) and
  BetRivers (Kambi offering API, Ohio), collected by the canonical ingestion loop (`sports.worker` source `books`)
  and stored as sc-1 offers with platform `fanduel` / `betrivers`, are judged by EXACTLY the per-book rule section 10
  gives The Odds API books (both sides at the same line, decimal odds > 1, multiplicative de-vig on that exhaustive
  pair only, age from the book's own change time when it publishes one - BetRivers changedDate - else observed age,
  <= 15 min and before the start; ordinary main lines only - their alternate lines are variant `alternate` and never
  compatible). They are evaluated ONLY as single-source candidates `mkt-fanduel` / `mkt-betrivers`. They are NOT
  sources of mc-1 or mi-1: those two keep the source set registered in section 10 (Kalshi, Polymarket, each Odds API
  book), so no mc-1 / mi-1 number changes because a direct feed was added and nothing is refitted. Adding them to the
  consensus would need its own dated amendment before any comparison. OddsPapi stays excluded (section 10).

## 10. Market candidates (owner decision 2026-10-23: every book is a primary source) - registered before any evaluation

All forward only (no historical player-prop quotes exist). Implemented in `sports/model/market.py`; sources in
`sports/books/`.
- **mc-1 market-only consensus.** Quote eligibility per source: Kalshi = `sharp2.eligible_rung`; Polymarket =
  two-sided YES quote, spread <= 0.05, liquidity > 0, observed before the start and <= 15 min before the forecast;
  The Odds API (each book separately) = both sides at the same line, decimal odds > 1, de-vigged multiplicatively on
  that exhaustive pair only, age from the book's last_update (else observed age) <= 15 min; Thunderpick and OddsPapi
  excluded until their format is verified from a live answer. Only the same canonical event, player, stat, full-game
  scope and ordinary variants (capabilities.compatible). Every source gives P(Over | no push) at its line (books
  refund pushes); Polymarket resolves a non-playing player NO, so its midpoint is divided by (1 - d), d = the frozen
  DNP share in `sports/model/artifacts/market_mc1.json` (NBA measured on ds-1 TRAIN rows; NFL 0, reason-coded).
  Lines are translated with the foundation's dispersion.json shape (fair.at_line), never sm-1. Per source the quote
  nearest the target line (ties: lower line). Combination: equal-weight mean of log-odds over sources (weights fixed
  now; nothing estimated). 1 source = "single source", >= 2 = "consensus". The target's own platform is never a source
  for it. Unconditional output with the shape's push mass at a whole target line.
- **mkt-<source>**: the same rule with one source (each book evaluated on its own). Also the direct book feeds
  `mkt-fanduel` / `mkt-betrivers` (amendment A4: single-source only, never in mc-1 / mi-1).
- **mi-1 market-informed**: sm-1's calibrated PMF for the player, shifted by one mean factor c fitted (least squares on
  log-odds) to the same eligible sources' P(Over | no push).
- Evaluation: on the same settled target offers, separately per version (sm-1, mi-1, mc-1, mkt-*, sharp-2): log-loss
  and Brier at the offered line, chosen-side calibration (hit - p, game-clustered interval), counts by source. Gate F
  (section 7) applies to sm-1, mi-1 and mc-1 alike. A source that changes the consensus is reported with the cases
  where it actually moved the anchor (sources field of each forecast).
- Stake policy sports-sp-1 (reachable only after gate F): A 1.0U, B 0.5U, C / Lean 0U; any data-quality code = 0U
  with its reason; the letter stays.

## Amendment A5 - factor round 2 / candidate sm-2 (2026-10-24, registered BEFORE any round-2 factor was scored)

Owner 2026-10-24: "make sure grades are taking into account every possible factor". Grades are sports-gp-1 bands of
the calibrated probability, so a factor reaches a grade only by entering the distribution through a tested model
version. Standing rule: a factor moves grades ONLY if it passes a chronological test; every other factor is shown at
weight 0 ("tested - no measured effect") or as not available with its reason; no weight is ever set by hand.

What existed when this was written: the code that computes the round-2 factors (`sports/model/featurize2.py`, ds-2
extras tables `nfl_pgx` / `nfl_tgx` from the same nflverse play-by-play pass, registry fr-2 in `sports/features.py`) and
the protocol code (`sports/model/study2.py`). Value ranges / coverage of the new columns were inspected (no target,
no score). No round-2 factor had been fitted against an outcome or scored.

1. **Candidates (fr-2, registry entries with `round: 2`).** Factors that were derivable but not built in fr-1, plus
   factors whose forward source changed (NFL wind / temperature now have the NWS kickoff forecast; game spread / total
   are now tested as model inputs, not only in the separate mi-hist track). Round-1 results of every other factor
   STAND and are not re-tested (no second look at the same data). NBA: ts_pct, ft_rate, three_share, ast_to,
   opp_3pa_allow, team_ortg, opp_drtg, games_in_4, travel, starter_today, teammate_absent_usage; game lines (game
   total, |spread|, implied team total). NFL: route_proxy, target_share_trend, redzone_share, inside10, carry_share,
   carry_share_trend, scramble_rate, qb_designed_runs, qb_adot, pass / rush / rec EPA per opportunity, team EPA / play,
   team explosive rate, opponent defensive EPA / success / explosive allowed, neutral seconds per play, teammates out
   (target share, carry share), rest days, post-bye, travel, wind, temperature; game lines (spread, implied total, game
   total, |spread|). Players' own injury statuses have no point-in-time history (A1c): status "forward only (logged)",
   recorded with every shadow forecast, testable only on forward data.
2. **Point in time.** Own-player history = earlier rows known at the forecast (start + 4 h NBA / 6 h NFL <= forecast,
   forecast = start - 60 min); team / opponent history = final games public before min(start - 60 min, as_of); schedule
   facts known in advance; same-game facts (starter tonight, teammates out tonight) are used as known at the lineup /
   inactive report - NFL inactives are published ~90 min before kickoff (before the forecast time); NBA same-game
   facts are a stated assumption exactly like sm-1's nba.teammate_absent_sameday, and forward they come from the report
   or are UNKNOWN (missing indicator, data-quality code). Game lines: nflverse closing line (history), ESPN pickcenter
   NBA 2025-26 (history); forward = the games-store pickcenter snapshot observed before the forecast. Unit tests
   enforce each of these (sports/tests/test_factors_round2.py).
3. **Reference and candidate.** Reference = sm-1's frozen configuration for the market (half-lives, kept fr-1
   features, family) refit on the split's fit rows. Candidate = reference + ONE round-2 factor; same family, family
   parameters refit on the fit rows; standardised term with missing indicator exactly as sm-1 (REGISTER 5, A2).
4. **One-at-a-time test (stage A, statistical factors).** Split = the round-1 TRAIN (fit) / TUNE (evaluate)
   partitions (section 4). A factor PASSES iff the tune CRPS difference (candidate - reference) has a game-clustered
   bootstrap 95% interval entirely below 0 (B = 2,000, seed 20261023). Constant or < 30 known values -> "not
   evaluable". **Joint test:** reference + every passed factor; the market gets a stage-A sm-2 set only if the joint
   interval is entirely below 0, otherwise no stage-A factor is added.
5. **Game-line factors (stage B)**, on top of the stage-A set, same one-at-a-time + joint rule. NFL: round-1 split.
   NBA: train rows have no game lines (A1c), so split **R2**: fit rows start < 2026-02-01, evaluation rows 2026-02-01
   .. 2026-07-01. That evaluation window was the round-1 LOCKED test of sm-1; it is reused here only as a development
   window for the new game-line factors (no claim about sm-1 changes) and is labelled so. A game-line factor is
   evaluable only if lines cover >= 50% of the evaluation rows.
6. **Multiple testing** is acknowledged: ~10-20 factors per market at a one-sided 2.5% false-pass rate. That is why no
   tune pass promotes anything: the decision is the new locked test (8).
7. **Challenger.** A market whose joint test passes gets an sm-2 configuration (cal-1 re-searched on the window it was
   selected on, same grids) frozen in `sports/model/artifacts/model_config2_<sport>.json`, and a forward artifact
   `sm2_<sport>.json` refit on every row known at the freeze (hash manifest `MANIFEST_SM2.json`). Markets with no pass
   stay sm-1 only (no sm-2 artifact, nothing shadowed). sm-2 runs in SHADOW: its forecasts are recorded (own table,
   never in the member snapshot, never a grade shown) by the forward job in the same scheduler slot.
8. **New locked test L2 (forward, untouched).** The round-1 locked tests (NBA 2026-02-01..07-01; NFL 2025 week 10 -
   postseason and 2026 weeks 1-7) are used. No historical period remains that no model has seen (the sm-1 artifact was
   refit through 2026-10-22), so L2 = every game starting after the sm-2 freeze time recorded in MANIFEST_SM2.json.
   Scored ONCE, per market, when L2 first holds >= 150 NBA games / >= 48 NFL games with box scores (checked by the
   learning job; the result is committed as is; a later re-run is post-hoc). Both versions are scored from their
   frozen artifacts at the registered forecast time (start - 60 min) on the same eligible rows.
   **Promotion rule per market (all must hold):** (a) L2 CRPS sm-2 - sm-1: game-clustered 95% interval entirely below
   0; (b) L2 log-loss at the pre-game reference line: point estimate <= that of sm-1; (c) calibration at the reference
   line |in-the-large| <= 0.02 and ECE <= 0.03; (d) randomised-PIT 80% coverage in [0.76, 0.84] (A3); then (e) gate F
   (section 7) at REAL offered lines on the shadow forecasts, exactly as for sm-1, log-loss compared with sm-1 on the
   same props. Nothing promotes automatically: the owner release process decides after (a)-(e).
9. **Metrics reported for every tested factor:** tune CRPS difference + interval, standardised coefficient, coverage
   on fit / evaluation rows; for passed factors and the joint model also log-loss at the reference line, ECE /
   in-the-large and 80% PIT coverage on the evaluation window. Real-line metrics exist only forward (shadow).
10. **Display.** Every factor of the registry is shown on the player page with its status: used (value), tested - no
   measured effect (weight 0, with its interval), not available (reason). A factor that passes tune but is only in
   the sm-2 shadow is "in the sm-2 challenger (shadow) - not in the shown grade".
11. **Grade-band validation.** Independently of letters being shown, the admin learning report groups settled forward
   props by sports-gp-1 band (A / B / C / Lean of the chosen side's unconditional probability) per league x stat x
   model version: n, games, hit rate, mean probability, hit - p with a game-clustered interval.
- **A5a (2026-10-24, after the round-2 tune results; operational only - no criterion, threshold, split or metric
  changes):** (a) the forward job COUNTS the L2 games each run (a SQL count, bounded) and reports "threshold reached";
  the one-time L2 score itself is run by `python -m sports.model.shadow l2 <history.db> <sport>` (it builds full feature
  frames, ~300 MB, too large for the forward job's 340 MB cap) and writes `<SPORTS_DATA_DIR>/model/l2_<sport>.json`
  once; an existing result is never re-scored. (b) Known forward limitation recorded before any L2 / shadow evidence:
  NBA `starter_today` (kept in all four NBA sm-2 markets) has NO pre-game lineup source in this build, so forward it
  is unknown on every row and the shadow forecasts of NBA sm-2 are the degraded model (starter term at its train
  mean). The L2 box-score test scores sm-2 with the box-score starter flag, exactly as tuned (the registered same-day
  assumption); NBA real-line shadow evidence is labelled "starter unknown" and is not evidence for the tuned model
  until a pre-game lineup source exists.

## Amendment A6 - NFL challenger sm-nfl-2 (participation split + bias calibration) - registered 2026-10-24, BEFORE any sm-nfl-2 fit or score

Why (measured, sports/MODEL_CARD_NFL.md "Owner re-audit 2026-10-24"): sm-1 failed gate H in all five NFL markets and
leans Under at book lines. Two causes are model structure: (1) partial-participation games (offensive snap share
< 50%: injury exits, backup weeks) enter the opportunity history at full weight, so ~21% of the rec_yds PMF mass sits at
<= 25% of the line; (2) pass_yds (-9.9 yds, 2026 weeks 1-7) and rush_att (-0.37 carries; -0.54 on the 2025 locked
test) are under-forecast, and cal-1 chooses the mean factor c by CRPS, which for right-skewed outcomes tracks the
median and moves the mean DOWN (sm-1 c = 0.94 rush_yds, 0.97 rush_att). NFL stays CONTAINED (no lean / edge /
confidence; projection only, "NFL model not validated", sports/board_view.py vg-1) until a market passes this protocol.
Honesty note: this design was written after sm-1's locked-test and 2026 bias numbers were known, so those spent windows
can never be evidence for sm-nfl-2 (they are diagnostic D only, item 7).

1. **Candidate sm-nfl-2 (per NFL market; nothing is selected on a scored window).** Same eligible population (section
   3), same half-lives and family as sm-1's frozen configuration for the market, same EB efficiency (all prior games, k
   refit on train), plus:
   a. **Role games.** A game is FULL-ROLE iff offense_pct >= 0.50; offense_pct unknown -> full-role (as in sm-1).
   b. **Performance given role.** E_full[opportunity] = EW mean (the market's half-life; partial games skipped but
      ageing the weights) over the player's PRIOR full-role games only; a player with no prior full-role game uses
      sm-1's all-games EW and carries the flag no_full_history = 1. mu_full = E_full x efficiency x exp(beta . x);
      beta (intercept + the market's sm-2 round-2 set from A5 - pass_yds wind; rush_yds mates_out_carries; rec_yds
      snap_share + implied_total; rush_att home + scramble + mates_out_carries + spread; rec team_explosive + travel -
      not re-tested; same standardisation and missing indicators) fitted by the same log-link GLM on TRAIN rows whose
      own game was full-role. Full-role component = sm-1's family for the market, parameters fitted on those rows.
   c. **Partial component.** The empirical distribution of y / mu_full on TRAIN rows whose own game was partial (200
      quantiles; separately for no_full_history 0 / 1, pooled when a group has < 50 rows), read like the ratio family.
   d. **Participation model.** pi = P(full role | pre-game inputs), logistic regression fitted on all eligible TRAIN
      rows: intercept + standardised EW snap share (all prior games), previous game's snap share, EW share of prior
      partial games, no_full_history, position indicators (constant ones dropped); missing -> train mean. Inputs use
      prior games only (featurize point-in-time rule). PMF = pi x P_full + (1 - pi) x P_partial (still conditional on
      playing; a DNP is not an outcome, section 3).
   e. **Calibration cal-2 (fitted on TUNE only; the same rule for every market).** Mean factor c = sum(y) / sum(E[X])
      on the tune rows (removes the tune signed bias; clipped to the cal-1 range 0.90..1.10), then the spread scale s
      by tune CRPS on the cal-1 S grid with c fixed; applied like cal-1, around the PMF's own mean.
   f. **Forward artifact.** Configuration (a-e) with every fitted piece refit on all eligible rows known at the freeze
      (cal-2 stays the tune-fitted one): `model_config_nflv2.json`, `smnfl2_nfl.json`, hash manifest
      `MANIFEST_NFLV2.json` (sha256 of every file + content sha of the artifact; a mismatch refuses to load), with
      freeze_at recorded there.
2. **Tune report (development evidence, not a gate).** On the round-1 tune partition (2025 weeks 1-9; fitted on
   train): sm-nfl-2 vs sm-1 (sm-1's frozen configuration refit on train) - CRPS difference with game-clustered 95%
   interval (B = 2,000, seed 20261023), signed bias, log-loss / Brier / ECE / in-the-large at the pre-game reference
   line L_ref (section 6), randomised-PIT 80% coverage. Sanity rule (the only tune decision): a market whose tune CRPS
   difference interval lies entirely ABOVE 0 is dropped (no artifact, no shadow).
3. **Held-out partition H2.** No historical NFL period remains that no NFL model has scored (ds-1 ends with 2026 week
   7's Thursday game; every season is train / tune / locked / secondary-locked), so H2 is FORWARD ONLY: every NFL game
   starting after freeze_at in MANIFEST_NFLV2.json.
   - H2-box: all eligible rows of H2 games with a box score, both frozen forward artifacts (sm-1 `sm1_nfl.json`,
     sm-nfl-2 `smnfl2_nfl.json`) at the registered forecast time (start - 60 min). Scored ONCE when H2 first holds
     >= 48 NFL games with box scores (the forward job only counts; `python -m sports.model.nflv2 heldout` scores and
     writes `<SPORTS_DATA_DIR>/model/heldout_nflv2.json`; an existing result is never re-scored).
   - H2-book: sm-nfl-2 SHADOW forecasts at real target-book lines (PrizePicks / Underdog offers, recorded by the
     forward job beside sm-1's forecast of the same offer at the same forecast time), H2 games only; one row per (game,
     player, stat, line) = the last pre-start forecast; outcome from the box score; pushes (y = line) excluded,
     probabilities read conditional on no push. Scored ONCE per market when it first holds >= 150 such props from
     >= 30 games.
4. **Metrics.** H2-box: CRPS (primary), log-loss and binary Brier at L_ref, ECE / in-the-large at L_ref,
   randomised-PIT 80% coverage, signed bias (mean - actual), all paired with sm-1 on the same rows (game-clustered
   intervals). H2-book: in-the-large (mean P(Over | no push) - over-rate) with the game-clustered interval of
   (hit - p), ECE (10 bins, n >= 20 per bin), log-loss and Brier paired with sm-1 on the same props, over-rate o,
   share s of props whose P(Over) > P(Under), signed bias of the projection vs the book line.
5. **Per-market promotion rule (all must hold; nothing promotes automatically).**
   (a) H2-box CRPS sm-nfl-2 - sm-1: game-clustered 95% interval entirely below 0;
   (b) H2-box at L_ref: |in-the-large| <= 0.02 and ECE <= 0.03; (c) randomised-PIT 80% coverage in [0.76, 0.84];
   (d) H2-box log-loss at L_ref: point estimate <= sm-1's;
   (e) H2-book calibration: |in-the-large| <= 0.03 and the game-clustered interval of (hit - p) contains 0;
   (f) H2-book log-loss: point estimate <= sm-1's on the same props;
   (g) NOT one-sided: |s - o| <= 0.15 and 0.25 <= s <= 0.75 (o = that market's H2-book over-rate).
   A market meeting (a)-(g) is PROMOTION-ELIGIBLE (it stays shadow; the owner release process decides).
   **Display bar (stricter; lifting containment for that market is the coordinator's decision):** (a)-(g) AND the
   H2-book sample reaches the gate-F size (>= 300 props from >= 100 games) with (e)-(g) still holding on it. Grades /
   stakes keep gate F (section 7) unchanged. A market that fails stays contained.
6. **Shadow.** Every market not dropped by the sanity rule (2) is recorded in SHADOW from the freeze on (it must be, or
   H2-book could never be measured): rows in `<SPORTS_DATA_DIR>/model/shadow.db` table shadow_forecasts with
   model_version `sm-nfl-2` (+ table shadow_inputs: the saved feature row and sm-1's probabilities for the same offer,
   for replay and the paired book-line metrics); never a store record, never in a member snapshot, never a grade
   shown; same scheduler slot and process as sm-1 (`model-forward`, cap 340 MB); off switch SPORTS_SHADOW_NFLV2=0.
7. **Diagnostic D (post-hoc, never a gate input).** After the configuration is frozen, the train-fit sm-nfl-2 and sm-1
   are also scored on sm-1's spent windows (2025 week 10 - postseason; 2026 weeks 1-7) with the same metrics,
   labelled "post-hoc diagnostic - window already used by sm-1" and committed as is; nothing is changed after it.

## Amendment A7 - tw-1 walk-forward fine-tuning from past games (registered 2026-10-25, BEFORE any A7 candidate was fitted or scored)

Owner 2026-10-25: "finish calibration for NBA and NFL ASAP" / "use previous matches to fine tune" - do not wait for
the forward windows (A5 L2, A6 H2, ~Nov 9-10); use past games now, honestly. What existed when this was written: the
frozen sm-1 configs (`model_config_<sport>.json`), the A6 config (`model_config_nflv2.json`), ds-1 through 2026-10-23
UTC. No A7 candidate had been fitted against an outcome or scored; the code (`sports/model/tune.py`) is written after
this text and implements it.

**Honesty statement.** A rolling-origin (walk-forward) evaluation is honest out-of-sample evidence for the PROCEDURE:
every forecast uses only parameters fitted on games known before its origin. It is WEAKER than a never-seen period:
every window below has been scored before (NBA span = inside sm-1's locked test 2026-02-01..07-01 plus the 2026-27
opening days; NFL span = sm-1's locked + secondary locked tests, also sm-nfl-2 diagnostic D), and the candidate ideas
were motivated by results on these windows (MODEL_CARD_NFL re-audit, MODEL_CARD_SMNFL2). Every result is labelled
"walk-forward (procedure out-of-sample; windows previously inspected)".

1. **Span and origins.**
   - NFL: one origin per game-week (season, week). Scored span = 2025 week 10 through the 2025 postseason + 2026
     weeks 1-7. Warm-up = 2025 weeks 1-9: their out-of-sample forecasts feed calibration layers only, never scored.
   - NBA: game-day = UTC date of (start - 10 h). Scored span = the last 60 game-days of ds-1 with eligible rows
     (ending 2026-10-22); warm-up = the 30 game-days before it.
   - **Selection block** = the first 25% of scored origins (NFL 5 game-weeks, NBA 15 game-days): used ONLY to choose
     each candidate's half-life / window (item 4). **Evaluation block** = the remaining origins; every promotion
     statistic comes from it, on identical rows for live and candidate (paired).
2. **Procedure at origin t** (t = earliest start among the origin's games - 60 min). Fit rows = eligible rows (section
   3) whose known_at (start + 6 h NFL / + 4 h NBA) <= t. Every fitted parameter (priors, k, GLM beta, family
   parameters; the sm-nfl-2 participation model and partial component; the sn snap regression) is REFIT at every
   origin on the fit rows only. Configuration (half-lives, features, family; live's cal-1) = the frozen sm-1 / A6
   configs, chosen on windows before the span. Forecast = every eligible row of the origin's games; features are the
   frames' point-in-time columns (prior games only). Calibration layers read only out-of-sample forecasts of EARLIER
   origins whose rows have known_at <= t.
3. **Arms (per market).**
   - `live`: the sm-1 frozen config refit at each origin, cal-1 frozen (the production procedure).
   - `rc` (all 9 markets), recency-weighted recalibration of the live distribution: PMF_rc = transform(PMF_live, c_t,
     s_t) around its own mean (the cal-1 transform). c_t = sum w y / sum w E_live[X] over earlier OOS rows (bias
     removal of the projection, clipped 0.90..1.10); s_t = argmin weighted CRPS over the cal-1 S grid with c_t
     fixed; w = 0.5^(age / h), age = days from that row's start to t (NFL in weeks = days / 7). Grid h: NFL {2, 4, 8,
     16 weeks, inf}, NBA {7, 14, 28, 56 days, inf}. Fewer than 200 earlier OOS rows -> c = s = 1 (= live).
   - `v2` (pass_yds, rec_yds, rec - the A6 shadow markets): sm-nfl-2 (A6 1a-d, A6 features) refit at each origin;
     its raw PMF then gets the `rc` rule fitted on its OWN earlier OOS raw forecasts (replacing cal-2's tune c).
   - `sn` (rush_yds, rush_att), running-back fix with snap share as a continuous input (not the 50% split):
     E[opp] = R x S. R = sum_w opp / sum_w snap over prior games with a known snap share > 0 (EW, the market's
     half-life; no such game -> sm-1's EW opportunity). S = linear regression (fit rows) of the game's offense snap
     share on the EW snap share, the previous game's snap share, the EW share of partial (< 50%) games and position
     indicators, clipped to [0.05, 1]. Then sm-1's EB efficiency, intercept + GLM features and family exactly as sm-1
     around that mean, then the `rc` rule on its own OOS raw forecasts.
   - `dr` (pass_yds, rush_att), level drift: PMF_dr = transform(PMF_live, c_t, 1), c_t = sum y / sum E_live[X] over
     the OOS rows of the previous k game-weeks only (k in {2, 3, 4, 6}), clipped 0.90..1.10; fewer than 100 rows -> 1.
   - NBA: `live` and `rc` only.
4. **Choice of h / k** per candidate x market: the lowest mean CRPS over the selection block (ties -> the longer h /
   k). Never revisited after the evaluation block is scored.
5. **Metrics (evaluation block).** CRPS (primary) paired cand - live with a game-clustered 95% interval (B = 2,000,
   seed 20261023) and a date-block interval (NFL season-week, NBA ISO week); log-loss / Brier at L_ref (section 6);
   ECE and in-the-large at L_ref; randomised-PIT 80% coverage (A3); signed bias; grade bands at L_ref: chosen side =
   the side with the higher probability, band by sports-gp-1 (section 8) - per band n, games, mean p, hit rate,
   hit - p with a game-clustered interval.
6. **Book-line calibration `bl-1`** (forward, settled props). Location-only recalibration of a forecast's whole CDF
   (one distribution for every line kept): F'(k) = sigmoid(logit F(k) + a); a fitted by maximum likelihood on the
   binary outcome at the offered line (P(Over | no push), pushes excluded) of settled target-book props (PrizePicks /
   Underdog; one row per (game, player, stat, line) = the last pre-start forecast) whose settlement was known BEFORE
   the forecast's forecast_at; needs >= 100 props from >= 20 games, else a = 0; rolling (refit per forecast time),
   scored on the later props only. No slope term: shrinking chances toward 50% is never used to fit bands (owner
   rule). Metrics: log-loss / Brier paired with live (game-clustered interval), in-the-large, over-rate o vs share
   favouring Over s, by market. Production settled props are in the service's learning.db (scorecard); the scorer
   runs where the data is (`python -m sports.model.tune bookline`); a locally reconstructed sample is labelled so.
7. **Promotion rule per market** (the candidate with its selected h / k; all must hold):
   (a) evaluation-block CRPS cand - live: game-clustered 95% interval entirely below 0;
   (b) at L_ref: |in-the-large| <= 0.02 and ECE <= 0.03;
   (c) randomised-PIT 80% coverage in [0.76, 0.84];
   (d) at book lines (>= 100 settled props from >= 20 games): log-loss cand - live point estimate <= 0 AND not
       one-sided, |s - o| <= 0.15; below that sample "not evaluable";
   (e) grade bands: evaluation block at L_ref, every band with n >= 100: |hit - mean p| <= 0.03; at book lines,
       every band with >= 30 graded props: |hit - mean p| <= 0.05 or its game-clustered interval contains 0 (else
       not evaluable).
   Owner rule: a candidate is never chosen for moving chances toward 50%; the report gives c_t, s_t and the change in
   mean chosen-side probability. Several passing candidates for one market -> the lowest evaluation-block CRPS (a
   selection on the evaluation block, reported with every candidate's numbers). Multiple testing: 16 candidate x
   market tests at a one-sided 2.5% false-pass rate each (~0.4 expected false passes), stated in the report.
   **Decision.** (a), (b), (c) and the evaluation-block part of (e) pass, and (d) / book-line (e) pass or are not
   evaluable -> the market SWITCHES to tw-1 (labelled "book-line evidence pending" while (d) is not evaluable; the
   first check at >= 100 settled props is reported by the CLI, and a failure switches the market back through its
   off switch). NFL containment (vg-1) is lifted for a market only when (a)-(e) hold with (d) and book-line (e)
   evaluated on >= 300 props from >= 100 games (the A6 display bar). Grades / stakes keep gate F (section 7).
8. **Freeze and forward use.** Switched markets -> `sports/model/artifacts/tw1_<sport>.json` (arm, h / k, parameters
   fitted at the end of the span on all OOS rows, sha of the sm-1 artifact it applies to) + `MANIFEST_TW1.json`
   (sha256 of every file + content sha; a mismatch or a different sm-1 artifact refuses to load -> sm-1 unchanged).
   The forward job applies a switched market's layer to sm-1's PMF; per-market switch = the artifact's market list;
   global off switch `SPORTS_TUNE_TW1=0`. Forecast records keep model_version `sm-1` (the displayed product line);
   artifact_version `sm-1:<sha>+tw-1:<sha>`, calibration_version `tw-1:<arm>:c=..,s=..` and reason code `tw-1` name
   the exact version; old forecasts are untouched (new content -> new forecast ids). The sm-2 / sm-nfl-2 shadows keep
   comparing with the frozen sm-1 probabilities. A re-run on new data makes a challenger artifact; nothing switches
   automatically. Results: `sports/research/results/model_tw1_<sport>.json`, committed as produced.

- **A7b (2026-10-25, after the A7 results; registered BEFORE any so-1 fit or score) - NBA season-opening minutes
  challenger `so-1`.** Why (post-hoc diagnostic of the A7 NBA evaluation block, labelled so in the results): the 2026-27
  opening days (262 rows / 16 games, 2026-10-20..22) show live points bias +3.3 and EW minutes 27.6 vs 24.7 played -
  the minutes history of a regular-season forecast is carried over from last season's playoffs / end of season.
  That window is spent (seen) and is never evidence for so-1.
  1. Candidate `so-1`: identical to the live arm except E[minutes]: for a REGULAR-season forecast row, the EW minutes
     (sm-1 half-life h_m) are taken over the player's prior REGULAR-season games only (postseason and play-in games
     skipped but still ageing the weights, ew_prior semantics); no prior regular-season game -> sm-1's all-games value.
     Postseason / play-in rows are unchanged. Every fitted parameter refit at each origin with the same column (A7 2).
  2. Windows (walk-forward, A7 2 procedure, never scored for this question): the first 15 regular-season game-days of
     2024-25 and of 2025-26, pooled (30 origins); no warm-up, no selection block (nothing to choose). The 2026-27
     opening days are reported separately as post-hoc.
  3. Promotion rule per market: A7 7 (a), (b), (c) and the evaluation-block part of (e) on the pooled windows, paired
     with the live arm on identical rows; the book-line parts (d) / (e) as in A7 7. A market that passes gets an so-1
     forward artifact (sm-1 config refit on the so-1 minutes column, own hash manifest) and switches through the same
     per-market switch for regular-season forecasts; otherwise nothing changes. Results:
     `sports/research/results/model_so1_nba.json`.

## Amendment A8 - cal-mi-1 market-informed calibration of the displayed Scout chance at book lines (registered 2026-10-25, BEFORE any cal-mi fit or score)

Owner 2026-10-25: "we need everything calibrated and fixed TODAY, this hit rate is terrible." What existed when this was
written: the production bl-1 book-line check (`python -m sports.model.tune bookline`, settled forward props, ~8
game-days per league; the owner relayed: NBA Overs won 0.54-0.67 while Scout favoured Over on 0.27-0.42 of props; NBA A
bands stated ~0.70 hit 0.47-0.58; NFL A pass_yds 0.72 / 0.04 (27), rush_att 0.75 / 0.46, rec 0.73 / 0.56, rec_yds
0.70 / 0.68). No cal-mi candidate had been fitted or scored; `sports/model/cal.py` is written after this text.
Hypothesis: sm-1 ignores the information in the book line / market price (lines sit above player history).

**OWNER OVERRIDE (stated risk).** The owner directs that cal-mi is evaluated NOW on the available settled props,
below the registered 20-game minimum of A7 6 / 7(d). Risks: few independent game-days (outcomes inside one game and
one night are correlated, so one slate can dominate a fit); the game-clustered intervals are wide and a point-estimate
pass can be noise; walk-forward days at the start have no fit. Every result is labelled "below the 20-game minimum
(owner override)". The decision is reversible every day (the weights file is refit daily; per-market and global off
switches), forward evidence stays forward, and nothing here changes stakes (all stakes stay 0U, gate F unchanged).

1. **Candidate `cal-mi-1`** (per league x stat). For an sm-1 Scout chance at an offered target-board line (PrizePicks
   / Underdog; pushes excluded): s = logit P_scout(Over | no push), m = logit P_market(Over | no push).
   - variant M (a market chance exists at that exact quote): P(Over | no push) = sigmoid(a + w_s s + w_m m);
   - variant S (no market chance): P(Over | no push) = sigmoid(b + v_s s) (w_m = 0, v_s shrunk by the prior below).
   Unconditional output: P'(Over) = (1 - P(Push)) q, P'(Under) = (1 - P(Push)) (1 - q), P'(Push) = sm-1's P(Push)
   (sums to one; the push atom is unchanged). One input per side, both sides from the same q (no separate fits).
   - Market chance at serve time = mv-1 display consensus at that exact quote (`board_view.market_at`: the offer's own
     `mk.at[record]`, else the headline when it is at the same line; mc-1 rule, nearest line of each book moved to the
     target line with dispersion.json = the market's line read). In the fit / evaluation (settled props) = the
     equal-weight log-odds mean of the settled single-source forecasts `mkt-<source>` made for the same offer at the
     same forecast_at (= the mc-1 rule over every eligible source = the mv-1 source set), else the `mc-1` row, else
     none (variant S).
2. **Fit.** Penalised maximum likelihood (Newton), Gaussian prior with precision LAMBDA = 20 per parameter, centred
   on the IDENTITY (a = 0, w_s = 1, w_m = 0; b = 0, v_s = 1 = the live Scout chance). Two levels: league pooled (all
   stats of the league; M on the rows with a market chance, S on all rows using s only); per stat with the prior
   centred on the league fit. A level with fewer than MIN_FIT = 50 props or fewer than 2 games takes its parent (stat
   -> league -> identity). |each parameter| is bounded by 5 (a fit outside is refused -> parent). No other shrinkage;
   the prior centre is the live chance, never 50%.
3. **Data (production).** `learning.db` scorecard rows of model sm-1 on PrizePicks / Underdog, superseded = 0, status
   win / loss, value != line; one row per (event, platform, offer, stat, line) = the last pre-start forecast (offer from
   `forecasts.db` inputs; without inputs one row per forecast as bl-1). Outcome = value > line.
4. **Walk-forward by game-day.** Game-day D = UTC date of (forecast_at - 10 h). For day D the parameters are fitted
   only on props whose settled_at < the earliest forecast_at of D (no look-ahead); D's props are scored with them.
   Days whose training set gives no fit at any level are not scored (counted as such).
5. **Metrics per league x stat** (scored walk-forward rows, paired with live on identical rows): log loss cal - live
   with a game-clustered 95% interval (evaluate.boot_mean, B = 2,000, seed 20261023), Brier, calibration-in-the-large
   (mean p - over rate), share favouring Over s vs realised over rate o, grade bands (sports-gp-1 on the chosen-side
   chance) stated vs hit, and the variant mix (M / S).
6. **Promotion rule per league x stat** (needs >= 30 scored props from >= 2 game-days, else "not evaluable" -> OFF):
   PASS if (i) the log-loss difference's game-clustered interval is entirely below 0, OR (ii) (too few games for a
   significant result) the log-loss difference point estimate <= 0 AND |in-the-large| <= 0.03 AND |s - o| <= 0.15.
   PASS -> the market is ON with the parameters fitted on ALL settled props up to the run; FAIL -> OFF (the raw sm-1
   chance is displayed). Grade bands then use the calibrated chance (owner rule: accuracy from more information, never
   an arbitrary shrink toward 50%; the report gives w_s, w_m, v_s and the mean chosen-side chance before / after).
7. **Forward use.** One function (`sports/model/cal.py adjust`) applied where the snapshot builds every quote's Scout
   view (`snapshots.guard_row`, `sheets`), so the board, research grades (rg-1 = sports-gp-1 band of the calibrated
   chance), sheets, compare, slips and tracked picks all read the same calibrated chance; the raw sm-1 chance stays in
   the forecast record (unchanged) and in the quote's detail (`ca.raw`). mi-1 / market-only views are never
   recalibrated. The lean rule (lean_of with the mean, N4 positive edge vs the market) and the vg-1 / sg-1 guards are
   unchanged. Version `cal-mi-1:<params sha>`. Weights: `<SPORTS_DATA_DIR>/model/cal_mi.json` written by
   `python -m sports.model.cal fit` (validated: schema, version, finite bounded parameters, sha; invalid -> the
   committed default `sports/model/artifacts/cal_mi_default.json`; invalid default -> off). Per-market switch = the
   file's `on` flag per league x stat; global off switch `SPORTS_CAL_MI=0`.
8. **Committed default (local data).** The best local sample: settled props reconstructed from the scratch store of the
   2026-10-23 NBA slate (one game-day, 7 games) joined to the store's own mkt-* / mc-1 forecasts at the same offer and
   forecast_at. Walk-forward is impossible on one game-day, so the default uses the weaker leave-one-GAME-out check
   (fit on the other games, score the held-out game) with rule 6 (ii) on >= 30 props from >= 5 games; a market that
   passes is ON in the committed default with the parameters fitted on all local props, else OFF. Labelled
   "local leave-one-game-out, one night, below the 20-game minimum (owner override)". The owner's Shell `fit` run on
   production data supersedes it as soon as it is written.

## Amendment A8a - balance check on both cal-mi-1 pass paths (registered 2026-10-26, BEFORE the second NBA game-day is scored)

Owner decision 2026-10-26. Production `fit` on the first scored NBA night (Oct 25, 7 games) showed nba:points with a
log-loss interval entirely below 0 while the calibrated chance favoured Over on 100% of props (over rate 56.3%): a
one-night Over lean would have passed A8 6 (i), which had no balance condition. A8 6 is amended (stricter only):

1. `|share favouring Over - over rate| <= 0.15` is REQUIRED on both paths. PASS (i) = log-loss game-clustered interval
   entirely below 0 AND balanced; PASS (ii) unchanged (it already required it).
2. Nothing else changes (minimums, tolerances, data, walk-forward, switches).
3. Known limitation: a well-calibrated model on a market whose over rate is far from 50% favours that side more often
   than the over rate, so this check can block an honest fit there; accepted (owner's correlated-night risk ranks first).

## Amendment A9 - multilevel grade check gc-1 and the research-letter containment / release rule (registered 2026-10-28, BEFORE `gradecheck` was run on any settled data)

Owner directive 2026-10-28: "do a multilevel full check for grading logic across every single board; we have enough
data for NFL and NBA grades now." State when this was written: NBA research letters shown (rg-1 = sports-gp-1 band of
the unrounded lean-side chance; A >= 0.60, B >= 0.5559, C >= 0.5345, else Lean); NFL letters OFF since 2026-10-25
(`board_view.VG_CONTAIN_LEAN = True`, owner decision after A pass_yds hit 1 of 27 at real lines); cal-mi-1 live with
every market OFF (A8 + A8a); stakes 0U everywhere. No `gradecheck` output existed. The CLI
(`python -m sports.model.tune gradecheck`, sports/model/gradecheck.py) lands in the commit AFTER this text.

1. **Data (gc-1).** `learning.db` scorecard rows of sm-1, superseded = 0, PrizePicks / Underdog, with the forecast's
   saved inputs (`forecasts.db`) and, when reachable, the canonical store (offer variant, event home / away, start)
   and the game store (ESPN pickcenter moneyline / Kalshi home-win). One row per (event, platform, offer, stat, line)
   = the last pre-start forecast (A8 3). Status win / loss are scored; push / void / unresolved counted apart. The
   `--days N` window is by forecast_at (default: everything).
2. **Chance.** The raw sm-1 unconditional chance in the scorecard = the chance the board showed while the market's
   cal-mi-1 flag is OFF. For a market whose flag is ON in the weights in use, the A8 4 walk-forward cal-mi chance
   replaces it on the rows that have one (rows before the first fit keep the raw chance). "stated" = the mean lean-side
   chance given no push (p_side / (1 - p_push)), the same conditioning as the hit rate wins / (wins + losses).
3. **Side = the board lean**, never the scorecard's max-chance side: `board_view.lean_of` (chance > 50% on the side
   where the projection mean sits; mean from the saved PMF, chance alone without one). Rows without a lean are counted
   ("no_lean") and not scored. The scorecard's max-chance side is reported alongside as `chosen_side` for comparison
   only. The "as shown" set additionally removes rows the live board would have held: N4 (a market chance at the quote
   priced the lean side at least as high - from the settled `mkt-*` / `mc-1` forecasts of the same offer and
   forecast_at, A8 1), sg-1 ratio holds (mean < 25% of the line or > 4x the line, line >= 2), and sg-1 l10_contra
   when the history store is reachable (counted "unknown" otherwise). Letter = sports-gp-1 band of the unrounded
   lean-side unconditional chance. vg-1 containment is NOT applied (the point is to score what the letters would be).
4. **Levels** (per league, each with n, W-L-P, hit rate, stated, game-clustered 95% interval of the hit rate
   (evaluate.boot_mean, B = 2,000, seed 20261023), balance = share of leans that are Over vs the realised over rate):
   overall -> stat -> letter (A / B / C / Lean, order holds = hit(A) >= hit(B) >= hit(C) >= hit(Lean) on the bands
   with n >= 30) -> Over / Under -> platform -> variant (standard / goblin / demon / other) -> home / away ->
   favourite / underdog (pickcenter moneyline, else Kalshi home-win; unknown otherwise) -> |line - mean| bins (< 0.5,
   0.5-1.5, 1.5-3, >= 3) -> market chance at the quote yes / no -> day of week and back-to-back (NBA: rest_days <= 1.1)
   -> forecast age before start (< 1 h, 1-3 h, 3-12 h, >= 12 h) -> model / artifact sha. Also: vg-1 gate state per
   stat, sg-1 and N4 counts with the hit rate of what they removed, cf-2 confidence bins (signal() rebuilt from the
   saved inputs; the time-dependent stale cap left out), the cal-mi-1 walk-forward with A8a (cal.run_eval, unchanged),
   and calibration (hit - stated, in-the-large) reported SEPARATELY from selection (hit rate vs 50%, vs the over rate).
   Intervals from fewer than 2 games are null. Every slice with n < 30 is printed with n only (no verdict is read
   from it).
5. **Verdict rule per league** (read by the owner from the production output; nothing changes automatically; the
   letters of a league change only through the owner release process). Game-day = UTC date of (event start - 10 h),
   else of (forecast_at - 10 h). AB = the "as shown" rows with letter A or B pooled (A + B is what a member would act
   on; C and Lean are reported but do not enter the verdict - at 53-56% stated, 150 props cannot separate them from
   50%).
   - **release** (NFL: the owner may set `VG_CONTAIN_LEAN = False`; NBA: letters stay on) requires ALL of:
     (1) n(AB) >= 150 scored props from >= 3 game-days and >= 10 games;
     (2) hit(AB) >= stated(AB) - 0.05;
     (3) the game-clustered 95% interval of hit(AB) has lower bound >= 0.50;
     (4) balance |share Over - over rate| <= 0.15 on AB and on the league's whole scored set;
     (5) no stat with >= 30 AB props whose hit interval upper bound is < 0.50.
   - **contain** (NFL stays contained; NBA: the owner withdraws the letters of the league or of the named stat):
     n(AB) >= 150 from >= 3 game-days and (the hit(AB) interval upper bound < 0.50 OR hit(AB) < stated(AB) - 0.10);
     or any stat with >= 60 AB props whose hit interval upper bound is < 0.50 -> "contain:<stat>".
   - **keep** when n(AB) >= 150 from >= 3 game-days and neither release nor contain holds (letters stay as they are).
   - **insufficient** when n(AB) < 150 or fewer than 3 game-days: no change either way.
   A release of NFL letters keeps edges, confidence and edge ranking withheld (vg-1 unchanged) and stakes at 0U.
6. **Nothing else changes.** sports-gp-1 bands, sports-sp-1 (0U), gate H / gate F, A8 / A8a, cf-2, N4, sg-1 and
   `VG_CONTAIN_LEAN` are unchanged by this amendment. `gradecheck` is read-only (it writes no file and no row).

## Amendment A9a - A9 applied automatically on the service: daily cal-mi fit, daily grade check, data-driven containment (registered 2026-10-28, BEFORE any of the code below was written)

Owner 2026-10-28: "finish this ... we have enough data for NFL and NBA grades now." State when this was written: the
owner ran `gradecheck` on the live service (2026-10-28): NBA verdict CONTAIN (A+B 1,634 props, 3 game-days, hit 53.43%
vs stated 65.56%); NFL verdict INSUFFICIENT (A+B 900 props, 2 game-days, hit 58.78% vs stated 67.83%). Production
sports data lives only on the service disk. A9 5 said "nothing changes automatically; the letters of a league change
only through the owner release process". A9a replaces that sentence with a data-driven process that applies A9 5
verbatim on the service, once a day. Nothing in the A9 5 rule itself (numbers, sets, conditions) changes.

1. **Seed state (owner decision from the production run above).** NBA letters CONTAINED and NFL letters CONTAINED
   from the first deploy of this amendment (committed seed `sports/model/artifacts/containment_default.json`, one log
   entry per league, source "owner-run gradecheck 2026-10-28", with the numbers above). NBA is contained by the A9 5
   contain rule (hit 53.43% is more than 0.10 below stated 65.56%). NFL stays contained (insufficient = no change, and
   it was contained).
2. **Daily cal-mi fit (job `grades-daily`, step 1).** At most once per game-day (UTC date of now - 10 h, the A8 4
   boundary), not before SPORTS_DAILY_AFTER_UTC_H = 10:00 UTC (after the overnight settlement), and only when
   learning.db holds a settlement newer than the last daily run. The service runs the exact `sports.model.cal` fit path
   (A8 2-6 + A8a: `rows_from_learning` -> `walk` -> `report` -> `weights_obj`) and writes
   `<SPORTS_DATA_DIR>/model/cal_mi.json`. Per-market switch with hysteresis: a market switches ON on the first daily
   fit whose A8 6 + A8a rule it passes. A market that is ON switches OFF only after 2 CONSECUTIVE daily fails (one fail
   keeps it ON with the newly fitted parameters; "not evaluable" counts as a fail). Each market's decision (date, n
   scored, verdict, on before / after, consecutive fails, why) is appended to `model/cal_mi_log.jsonl`.
   `SPORTS_CAL_AUTOFIT=0` disables this step. The owner's manual `python -m sports.model.cal fit` keeps working
   unchanged (no hysteresis on a manual fit, as A8 7); its file is the "before" state of the next daily run.
3. **Daily grade check (job `grades-daily`, step 2).** After step 1, in the same child: `gradecheck.run` (gc-1,
   unchanged) on every league, reading the weights step 1 just wrote (A9 2: a market ON scores its A8 4 walk-forward
   chance = the chance the board shows). Output: `model/gradecheck.json` (compact, under 400 lines) plus dated copies
   `model/gradecheck/gradecheck_<game-day>.json` (newest 30 kept). Read-only admin route
   `GET /api/sports/admin/model/gradecheck`; the headline per league (n, stated, hit, CI, verdict, letter table) in
   `GET /api/sports/admin/model/learning` ("grades") and in the admin diagnostics page. `SPORTS_GRADECHECK_DAILY=0`
   disables steps 3-4.
4. **Containment from the verdict (step 3, the A9 5 reading).** Per league, from the latest gradecheck verdict:
   `release` -> letters shown; `contain` -> letters hidden for the whole league; `contain:<stats>` -> letters hidden for
   those stats (a league already hidden as a whole stays hidden: it did not pass release); `keep` and `insufficient` ->
   unchanged. State + decision log (date, n, hit, stated, CI, verdict, before / after, source) in
   `model/containment.json`. THE containment source is `sports/containment.py contained(league, stat)`: env
   `SPORTS_CONTAIN_NBA=0|1` / `SPORTS_CONTAIN_NFL=0|1` wins over everything; else `model/containment.json`; else the
   committed seed (1); else the legacy rule (`board_view.VG_CONTAIN_LEAN` and the stat's gate failed). Board, cards,
   compare, sheets, slips, tracked picks and the public results page all read it through `board_view.contain_reason`.
   A contained league shows the existing contained-league wording (today's NFL text, `board_view.GATE_TEXT` with the
   league name); no new label of any kind on member pages. The same rule applies to both leagues (owner: accuracy,
   not a special case). sports-gp-1 bands are unchanged.
5. **Calibration can release letters; selection cannot be faked.** Because step 3 scores a market that is ON in cal-mi
   with its calibrated chance, a passing fit lowers "stated" toward the hit rate. Release still needs the A9 5
   selection conditions (hit interval lower bound >= 0.50, balance, no failing stat), which calibration cannot change.
   After a release, letters are the sports-gp-1 bands of the calibrated chance (A8 6).
6. **What members saw is stored.** While a market is ON, the displayed (calibrated) chance of every board quote's
   forecast is persisted at snapshot-build time in `model/shown.db` (forecast id -> shown chance + cal version; first
   write wins). The raw chance stays in the immutable forecast record. The public results page scores the lean side
   with the shown chance when one exists (closing the A9 audit gap noted in `results_public.grades`).
7. **Nothing else changes.** A8 / A8a / A9 rules, gate H / gate F, sports-sp-1 (0U everywhere), cf-2, N4, sg-1; edges,
   confidence and rank stay withheld for a failed-gate market even when its letters are released (A9 5).

## Amendment A9b - the owner's switch can only contain (registered 2026-11-04, owner absolute rule "Never force letters on")

1. `SPORTS_CONTAIN_NBA` / `SPORTS_CONTAIN_NFL` = 1 contains a league (wins over everything, as in A9a 4). A value of
   0 / off / false no longer releases a league: it is logged ("asked to release; applied: contained") and ignored, so
   the A9a 4 order for a 0 is file -> seed -> legacy. The A9a text "`SPORTS_CONTAIN_NBA=0|1` ... wins over everything"
   now reads "1 wins over everything; 0 is ignored". Release happens only through the daily verdict (A9a 3-4).
2. Reason: on 2026-11-04 both switches were 0 on the service while the daily check held NFL (stated 66.7%, hit 54.7%,
   n 2,216) and failed NBA (64.5% vs 55.3%, n 4,773); members saw NFL "A" letters on 70% chances.
3. Reported in `gradecheck.json` (`leagues.<lg>.guards.containment.env_asked / env_applied`) and the admin view
   (`containment.env_requests`, `containment.letters`). No band, gate, chance or logged forecast changes.

### A9b amendment note - ct-1b: owner release of NBA and NFL letters (owner decision 2026-11-08)

4. Owner, 2026-11-08, in chat: publish the NBA and NFL grades ("drop grades for NFL and NBA"). Rule id ct-1b
   (`sports/containment.py` `OWNER_RELEASE`): NBA and NFL letters and leans are shown on every member surface (hub
   board, classic board and cards, compare, sheets, slips, tracked picks, public results). This is an owner release,
   not a model validation, and it supersedes "release happens only through the daily verdict" (1) for these two leagues.
5. Order now: `SPORTS_CONTAIN_<LG>=1` contains (the owner's kill switch, unchanged) -> owner release (shown) -> pc-1
   held-out failure (A10 5) -> daily verdict file -> seed -> legacy. For a released league the daily A9 5 verdict
   (league and per-stat `contain:<stat>`) and the pc-1 held-out result are still computed and LOGGED - the file log
   carries `"applied": "owner release ct-1b: verdict logged, letters shown"`, the admin view shows
   `containment.verdict` beside `containment.letters` and `containment.owner_release` - but they do not hide letters.
   A 0 / off / false switch still changes nothing.
6. Unchanged: projections, the printed chance (pc-1 / cal-mi calibrated, exactly as before), the sports-gp-1 bands,
   0U stakes (sports-sp-1), "Lean Over / Under" wording, and the data-integrity holds (sg-2 sanity holds, one-sided
   lines, no matching forecast). Failed-gate markets (vg-1, NFL) keep their edges, confidence and rank withheld (A9 5)
   but are slip legs again while released. Member pages carry no "not validated" / "held" text beside released letters.

## Amendment A10 - pc-1: the printed NBA / NFL chance is the calibrated chance (owner decision 2026-11-05)

Owner, 2026-11-05: "we're grading every prop on the board these props will never hit 60% printed chance" -> CALIBRATE.
This supersedes the older "never lower percentages" rule for NBA / NFL. Still forbidden: an untested cut, raising
stakes to compensate, forcing Over / Under balance.

1. **Form** (`sports/model/chance_cal.py`). z = logit of the saved sm-1 P(Over | no push); spec `platt`
   q = sigmoid(a + b z) or `split` q = sigmoid(a + b_over max(z, 0) + b_under min(z, 0)); optional per-stat
   parameters penalised toward the league fit. Printed: P(Over) = (1 - pp) q, P(Under) = (1 - pp)(1 - q), push mass
   unchanged.
2. **Data.** gradecore-export-1 (`sports/model/gradecore_export.py`): the last saved sm-1 forecast >= 30 min before
   the start per event / player / stat / period / line / book, settled win / loss (push / void dropped), read through
   the read-only admin route. Game-day = start - 10 h.
3. **Chronology.** Spec chosen on an inner split of the fit window only (its last 2 game-days); the chosen spec fitted
   on the whole fit window and scored once on the held-out window (game-days >= 2026-11-01). Served parameters = the
   same spec refitted on every exported row; the held-out verdict travels with them.
4. **Pass rule per league** (held-out window): calibrated log loss below raw with the game-clustered 95% interval of
   the difference entirely below 0; |stated - hit| <= 3 pts on the chosen side overall; for Over-leaning and
   Under-leaning rows separately, |stated - hit| <= 3 pts or the stated chance inside the hit interval.
5. **Letters.** Letters come only from the printed (calibrated) chance with the sports-gp-1 thresholds; rows under
   C stay "Lean Over / Under". A league that FAILED (4) keeps its letters held (`containment.contained` -> True, the
   existing contained wording) while its printed chance is still calibrated (since ct-1b, 2026-11-08: reported, not
   applied, for the owner-released NBA and NFL - A9b note 5). A league that passed keeps the A9a 4
   containment rule (release only from the daily verdict). The daily grade check scores the pc-1 chance walk-forward
   (refit per game-day on props settled before that day's first forecast, >= 300 decided rows), so its verdict judges
   the chance members see.
6. **Serving.** Default ON with the committed `sports/model/artifacts/chance_cal_pc1.json`;
   `<SPORTS_DATA_DIR>/model/chance_cal.json` overrides it (a Shell refit: `python -m sports.model.chance_cal fit`);
   `SPORTS_CHANCE_CAL=0` turns it off (cal-mi-1 / raw as before). pc-1 supersedes cal-mi-1 for display while on.
   Applies to sm-1 views (own forecast and line reads); mi-1 is not in the fitted population and is not changed.
   The forecast record keeps the raw chance; `ca.raw` and `model/shown.db` keep raw beside the printed chance.
7. **First fit (2026-11-05, export built 2026-11-03 23:07 UTC).** NBA: fit 2026-10-24..10-31 (6,447), test
   11-01..11-02 (2,118, 19 games), spec platt; log loss 0.7015 -> 0.6885, difference [-0.0279, +0.0017] -> FAIL
   (letters held). NFL: fit 10-25..10-29 (1,550), test 11-01..11-02 (2,248, 13 games), spec platt; log loss 0.7315
   -> 0.6891, difference [-0.0778, -0.0098], in-the-large and both sides pass -> PASS (letters follow A9a 4). Full
   tables: `sports/research/pc1_heldout_2026-11-05.json` (numbers above = the first, free-intercept fit; see 8). The pass rule in 4 was written after an exploratory
   league-level look at the same held-out window (point estimates only); it was not changed after the run.
8. **Intercept (coordinator review 2026-11-05, before shipping).** The first fit had a free logit shift; on NFL it
   turned 641 of 2,248 held-out sides from Over to Under (calibrated Under on 97% of rows, from two Sundays with a 47%
   Over rate) - the correlated-Under risk the owner warned about. Rule now: intercept 0 (shrink toward 50% only, the
   printed side is always the model's side) unless a shift beats it on held-out log loss with the game-clustered 95%
   interval of the difference entirely below 0. Compared on the same windows: "free" and "games" (shift penalised as
   one row per game, prior sd 0.25 logit). Neither cleared the rule (NBA free - zero +0.00006 [-0.0007, +0.0008];
   NFL free - zero -0.0002 [-0.0062, +0.0071]), so both leagues serve intercept 0 (NBA b 0.281, NFL b 0.157).
   Verdicts unchanged: NBA FAIL (difference vs raw [-0.0283, +0.0020]), NFL PASS ([-0.0781, -0.0081]).

## Amendment A11 - sn-1 snap-trend shadow for NFL rec / rec_yds (registered 2026-11-05, BEFORE any sn-1 artifact was fitted or any forward row recorded)

Numbering note: committed as "A10" in 89e3e59 (before the sn-1 fit, b6fd3f1) on a branch, while main's A10 (pc-1)
landed in parallel; renumbered A11 at the merge. The text below is unchanged except for its section references.

Why: the two-way walk-forward (sports/research/two_way_position.md, weekly refits 2025 W10 - 2026 W7) found that adding
`nfl.snap_trend` (fr-1: L3 snap share - EW snap share) to sm-1 lowered CRPS on the whole eligible population. rec:
-0.0128 [-0.0206, -0.0052]; rec_yds: -0.128 [-0.210, -0.041]. Logloss at the reference line was also lower.
Honesty note: snap_trend already failed the original tune (rec CI [-0.017, +0.0001]). Those weeks were the spent locked
test / test2 windows, and this was a second look at a failed candidate. **None of that is evidence here; only forward
rows count.**

1. **Candidate sn-1 (per market, rec and rec_yds only).** Exactly sm-1's frozen configuration for the market
   (model_config_nfl.json: half-lives, features, family, cal-1) with `nfl.snap_trend` appended to the feature list. It is
   refit with forward.fit's recipe at the SAME data_as_of and on the SAME packaged history as the live sm-1 NFL artifact
   (2026-10-23T23:00:00Z, history_ds1_2026-10-23.db, sm-1 sha cc56aeb8b88c31d8). The training rows are identical, so the
   only difference is the added term. Artifact: `sn1_nfl.json` + `MANIFEST_SN1.json`, file and content sha verified at
   load; any mismatch skips the shadow.
2. **Recording.** Inside the existing forward job (no new job or frame), after sm-1 writes the market, for every target
   offer that got an sm-1 forecast. Each row goes to `shadow.db` shadow_forecasts (model_version `sn-1`), plus
   `sn1_inputs` with the frozen base sm-1 PMF and mean of the same row (before any tw-1 layer), the snap_trend value, and
   the ds-1 ids. Never displayed and never graded: shadow rows are not store records. Off switch: SPORTS_SHADOW_SN1=0.
   It never changes sm-1: the recorder reads the frame without adding columns, and any error skips the shadow.
3. **Held-out window.** NFL games that start after the first recorded sn-1 row. No interim looks: the forward job only
   counts games. Each score runs once, through the CLI, when its threshold is reached, and is written once to
   `<SPORTS_DATA_DIR>/model/heldout_sn1.json`.
4. **Box part (accuracy), once at >= 48 final games with a recorded sn-1 row.** Per market, on unique (game, player)
   rows that were sm-1-eligible: paired CRPS (sn-1 - base sm-1) against the box-score result, with a game-clustered
   bootstrap 95% CI (evaluate.boot_mean, B = 2000, SEED). **Pass = the CI is entirely < 0.**
5. **Book part (calibration, judged separately), once per market at >= 150 props from >= 30 games.** On every recorded
   offer at its own line, pushes excluded: paired logloss of P(over | no push) against the result, with a game-clustered
   CI. **Fail = the CI is entirely > 0.** Always reported, not gates: Over / Under share of chosen sides for sn-1 vs sm-1,
   hit rate by side with CIs, and reliability bins. The Over/Under side balance is reported because of the owner's
   Under-lean concern.
6. **Decision.** A market passes only if box passes AND book does not fail. A pass makes sn-1 eligible for an **owner
   decision** to switch that market: config change + GRADE_POLICY / model version bump + refit + the usual release
   checks. Nothing switches automatically. A fail retires sn-1 for that market, and snap_trend is not re-tested there
   without a new registered reason.
7. **Two-way players** (defensive listing) are outside this question. They stay at sm-1's floor with the sg-2 hold;
   SCOUT_NFL_TWO_WAY stays off.

## Amendment A12 - nrm-1 NFL role-trend mean shadow for rush_att / rec (registered 2026-11-09, BEFORE the nrm-1 artifact was frozen or any forward row recorded)

Owner 2026-11-09: a projection change is accepted when it raises HIT RATE at the real offered lines (side = Scout's lean,
every graded prop), judged on Over picks and Under picks separately, without shrinking the graded count and without a
more lopsided Over/Under split; calibration and log loss are information only. "Start the hidden NFL minutes/role test
(rm-1) for rush attempts and receptions as a forward SHADOW ... decide after >= 48 games."

Why: sacc-1109 / hit-1109 (cs2_scout_ops/logs/sports_accuracy_2026-11-09.md). On the development book-line window
(NFL weeks 8-9 + TNF, 28 games; the window had been inspected for the diagnosis, so this is NOT evidence) rm-1 rush_att
raised hit rate on all props +1.9 pts [-0.6, +4.7] and graded +1.1 [-1.1, +3.0], both sides up, graded count 455 vs
447, Over share 26% vs 25%. rec: all props +0.5 [-1.6, +2.8], graded +1.5 [-0.4, +3.5] but graded count 606 vs 650.
**Only forward rows count.**

1. **Candidate nrm-1 (rush_att, rec).** The printed sm-1 PMF's frozen base (base_of, before any tw-1 layer) moved by one
   multiplier r = exp(clip(gamma . z, -2, 2)), x -> r x on the grid. z (sports/model/nrm1.py Z_NAMES): const,
   log((last-game opp + 1)/(EW4 opp + 1)), log((EW2 opp + 1)/(EW4 opp + 1)), L3 - EW4 snap share, team spread / 7,
   (implied team total - 22) / 5, back from a 10+ day absence, lagged QB change, team change; opp = carries (rush_att)
   or targets (rec). gamma per market fitted ONCE by Poisson deviance (offset = out-of-sample sm-1 mean, ridge 1e-2) on
   every sacc-1109 walk-forward window through 2026 week 9; box scores only, the book line is never an input. Artifact
   `nrm1_nfl.json` (content sha + pairing with the live sm-1 NFL sha verified at load; any mismatch skips the shadow).
   The production inputs equal the research inputs row for row (hit_1109/nrm1_fit.py parity: max |diff| 0 on 24,118
   rows per market).
2. **Recording.** Inside the existing forward job, after sm-1 writes the market, for every target offer that got an sm-1
   forecast: `shadow.db` shadow_forecasts (model_version `nrm-1`) + `nrm1_inputs` (base sm-1 PMF / chances, the PRINTED
   sm-1 chances, z, r). Never displayed, never graded, never changes a grade; the sm-1 frame is read, not written. Off
   switch SPORTS_SHADOW_NRM1=0. Any error skips the shadow.
3. **Held-out window.** NFL games starting after the first recorded nrm-1 row. No interim looks (status only counts).
4. **Threshold.** Each market is scored once, through `python -m sports.model.nrm1 heldout <history.db>`, when >= 48
   final games have a recorded row; written once to `<SPORTS_DATA_DIR>/model/heldout_nrm1.json`, never re-scored.
5. **Score.** Last pre-start row per (game, player, stat, line) on PrizePicks / Underdog, pushes and no-box rows dropped.
   Side = the lean (P(Over) >= P(Under)). nrm-1 vs the PRINTED sm-1 chance: hit rate on all props and on graded props
   (chosen side >= 53.45%), Over picks and Under picks separately, game-clustered bootstrap 95% CIs (B = 2000) of the
   differences, graded counts, graded Over share, side flips.
6. **Decision (pre-stated).** Pass = hit rate up on all props AND graded props (point estimate > 0, CI upper bound > 0)
   AND neither Over picks nor Under picks down (point estimate) AND graded count >= sm-1's AND graded Over share no
   further from 50% than sm-1's. A pass makes nrm-1 eligible for an **owner decision** to switch that market (model
   version bump + the usual release checks). A fail retires nrm-1 for that market. Nothing switches automatically.

## Data note 2026-11-09 (av-1) - injury freshness in the shadow inputs (A5 / A6 / A12 evidence windows)
Before this fix, shadow._report (sm-2 statuses and teammates-out, sm-nfl-2 absences) and the live NBA input
forward.injury_absences judged an ESPN injury entry fresh by its FIRST sighting, so an entry unchanged for more than
24 h read as "not on the report". From the av-1 release on, both judge it by the newest sighting (store last_seen_at)
and count only entries in the newest report read (sports/availability.py current()). Shadow forward rows recorded
before the release under-count long-standing absences; label evidence windows as before / after the release when
these shadows are reviewed. No shadow definition, artifact or decision rule changes.

## Amendment A13 - NFL audit_1121 round 2: pc-cap, rush-1 shadow, F12_freshcap1 shadow (registered 2026-11-21)

Code: `sports/model/nflfix.py`, wired in `forward.forecast_league` (NFL only) and `forward.replay`. Evidence:
`C:/Users/tikic/cs2_scout_ops/logs/audit_1121/round2/nfl/` (cap/, rush/ with PREREG.md written before scoring, f12/).

1. **pc-cap** (`SPORTS_NFL_PMF_CAP`, default OFF; calibration-only evidence, owner decision with a board preview). When the larger side of an NFL sm-1 PMF at the
   offered line is above 0.90 given no push, the offer's PMF is mixed with the same PMF shifted onto the line, with
   the smallest weight that brings that side to exactly 0.90. Side and letter never move (0.90 >= A band); mi-1 keeps
   the unrepaired PMF. Reason code `pmf_cap:0.9`; replay re-applies it. Walk-forward (cap picked on earlier days by
   log loss): 0.90 in 9/9 folds, paired log loss -0.048 per row, game CI [-0.101, -0.013] (6,710 rows, 43 games).
   Calibration objective only (grid set after the extreme rows were seen, 0.90 is the grid edge, no PREREG); hit
   rate cannot change, so it is not a grading passer. Any repair error keeps the raw PMF.
   Exceptions to "side and letter never move" (prover, 2026-11-22; evidence round2/nfl/prover/): (a) a forecast held
   today by the sg-2 'certain' rule (a chance >= 99.9%) is capped to 90% and so is no longer held - it shows an A;
   (b) it holds only at the offer's own line - other-line reads of the repaired PMF changed the lean on 20 of 425
   reads (73 capped rush PMFs). Live NFL primary board replay 2026-11-22 02:11Z (own-line quotes only, the cap
   approximated as a clamp of the larger side at 0.90): 55 quotes touched, 40 visibly changed - 34 print 90% instead
   of 95-99% with the letter unchanged, 6 quotes of 1 prop go from 'certain' hold to Under A; 647 lettered line-read
   quotes were not replayable from the board copy.
2. **rush-1** (`SPORTS_NFL_RUSH1`, default OFF, shadow). Two PMF layers for RB rush_att / rush_yds were fitted
   walk-forward by CRPS and scored at the real lines (R1 scale/spread, R2 line-anchored mean). Neither passed
   (R1 +0.19 pt, game CI [-3.25, +3.64]; R2 +2.66 pt, CI [-6.69, +11.55]). R2's last-fold layer is logged as
   `rush1_p_over` for forward evaluation; it never enters a forecast.
3. **F12_freshcap1** (`SPORTS_NFL_F12_SHADOW`, default OFF, shadow). The audit's frozen rule (sha256
   a6d73d01...b4de), ported unchanged (identical decisions on all 8,630 audit rows), applied to each forward run's
   NFL slate and logged to `<SPORTS_DATA_DIR>/model/shadow_f12.db` table `f12_shadow`. In a live run every forecast
   shares one forecast_at, so "fresh" reduces to the variant test. p_side is read from the RAW sm-1 PMF at the
   line (never a capped chance); start_utc is logged so a P1 run per game can be chosen later. Promotion needs settled forward rows over several
   Sundays (the confirmation rests on 11-15: 152 of 179 kept rows) and an owner decision on the 17% volume.

## Amendment A14 - wx-3 NFL weather round 3 (registered 2026-11-27 UTC, BEFORE any wx-3 feature was computed against outcomes)

Owner request 2026-11-26: "take into account weather issues for football now". Status before this amendment: no live
NFL market uses weather (sm-1 artifact cc56aeb8b88c31d8); the one weather pass (A5 round 2, pass_yds linear wind) FAILED
its L2 forward score (run 2026-11-27 on a locally rebuilt ds-1 from nflverse, 69 games after the sm-2 freeze: CRPS
sm2-sm1 -0.286 [-0.835, +0.227], ECE 0.034). Caveat found while setting this up: the nflverse schedule has wind / temp for
only 43 of 177 outdoor 2026 games and 107 of 188 outdoor 2022 games, so that L2 score saw real wind on a minority of
rows. Round 3 tests non-linear and precipitation hypotheses that were never tested, with the weather gaps filled.

1. **Weather values (game level, frozen).** outdoor = nflverse roof not in {dome, closed}; SoFi Stadium games count as
   covered (roof 'dome' in nflverse). Wind / temp = nflverse schedule value when present, else parsed from the
   play-by-play `weather` text ("Wind: <dir> N mph" -> N; "Wind: Calm" or "C 0" -> 0; "Temp: N° F" -> N). Wet = the
   `weather` text matches /rain|shower|drizzle|snow|sleet|flurr|wintry|thunder/i. Indoor rows: all features 0.
   Outdoor rows with no value after the fill: missing -> the existing design indicator (model.design).
2. **Features.** wx.wind_hi = max(0, wind - 12) mph; wx.cold_hi = max(0, 32 - temp) °F; wx.wet = 0/1.
3. **Tests (13).** wind_hi, cold_hi, wet on pass_yds, rec_yds, rec; wind_hi, wet on rush_att, rush_yds.
   Hypothesised sign: negative on pass_yds / rec_yds / rec; positive on rush_att; rush_yds two-sided.
4. **Model.** Each market's live sm-1 structure (features, family, half-lives from sm1_nfl.json), refitted per fold;
   the candidate adds the one feature to the GLM. Calibration (1, 1) for both arms (paired, no tuning).
5. **Folds.** Expanding walk-forward by season: test 2023, 2024, 2025, 2026 (regular season, final games on the
   2026-11-27 nflverse files); train = eligible rows that started before the test season's first game. Disclosure:
   2026 weeks 1-7 were already used as sm-1's locked window; no wx-3 feature has been scored on them.
6. **Metrics.** Paired per-row CRPS (candidate - base), aggregated per game, pooled over folds; 95% game-clustered
   bootstrap (2,000 resamples, seed 1126) and a one-sided bootstrap p. Log loss at the registered reference line
   floor(mean of last <= 10) + 0.5. Descriptive: the same diff on rows where the feature is non-zero.
7. **Pass (all four).** (a) Holm-adjusted one-sided p < 0.05 across the 13 tests; (b) pooled reference log-loss diff
   <= 0; (c) CRPS diff < 0 in at least 3 of 4 folds; (d) the fitted coefficient has the hypothesised sign in every fold
   (rush_yds: the same sign in every fold).
8. **What a pass means.** A passing factor is a registered candidate for a weather challenger (shadow); it moves no
   grade until a forward score on NWS kickoff forecasts (>= 48 NFL games after the challenger freeze) and gate F at
   real offered lines pass and the owner releases it. A failing factor stays shown at weight 0. Results are written to
   sports/research/results/wx3_nfl.json whatever they are.

### A14 result (2026-11-27): 0 of 13 pass - no weather factor moves an NFL grade
Run after an independent check found two departures from the A14 text (wind parser rejected spelled-out directions
such as "South 13 mph"; test folds kept postseason games); both fixed before the result below, verdict unchanged
(the first run was also 0 / 13). Results: sports/research/results/wx3_nfl.json.
- Closest: wx.cold_hi | rec (CRPS -0.0003 [-0.00056, -0.00003], 4/4 folds, Holm p 0.234); wx.wind_hi | pass_yds
  (-0.080 [-0.233, +0.076], 3/4 folds, Holm p 1.0). Every test fails (a); several also fail (b) - (d).
- Power (post-hoc, not a gate): pass_yds wind has ~215 high-wind test rows; the smallest pooled effect detectable under
  Holm is ~0.26 CRPS, larger than any achievable gain. Post-hoc observation: live sm-1 over-projects pass_yds on rows
  with wind > 12 mph (mean residual about -17 yds, game-clustered CI about [-30, -5], first run's folds). This is a
  hypothesis for a NEW single pre-registered test, not evidence that can change this verdict.
- Correction to the A14 preamble: the sm-2 L2 local score had 0 of 97 outdoor pass_yds rows with a real wind value
  (all on the missing indicator; nflverse schedule wind is absent for played 2026 games), so that L2 fail says nothing
  about wind either way.

## A11 3 procedural amendment (2026-11-29, lr-1): the forward job runs the one-time score itself
A11 3 said each sn-1 score "runs once, through the CLI, when its threshold is reached". Nothing ran it, so the book parts stayed unscored. At 2026-11-29 the forward job showed rec at 998 props / 47 games and rec_yds at 2,847 / 47, both past the 150 / 30 threshold, while the box part was at 47 of 48 games.

From this amendment:
- After a run is stamped and published, the forward job calls the same `sn1.heldout()` when a part is due (`fwd.sn1_autoscore`).
- It runs at most once per 20 h and never raises. `SPORTS_SN1_AUTO_HELDOUT=0` restores counts only.

Unchanged:
- the scoring functions;
- the thresholds;
- the rule that each part is scored once and never re-scored;
- the decision rule (A11 6, owner decides any switch).

The book parts are scored late, so they use every recorded prop up to the run that scores them rather than the first 150. This is disclosed here, before any score exists.

## Amendment A16 - rvs-1 NFL rush attempts = team rush volume x player share, prospective shadow (registered 2026-12-14, BEFORE the rvs-1 artifact was fitted, any forward row recorded, or the Dec 13 cases replayed through it)
Owner decision 2026-12-14: historical outperformance is no longer the sole promotion path; upgrades are built and
compared prospectively. The Dec 13 misses (Monangai, Taylor, Hubbard) and the PG-05B studies have been SEEN; nothing
here is a confirmation on them. Forward protocol: `rvs-1-rush-att-dec14-v1`, registered 2026-12-14T07:56:27Z
(digest de3e0002424509c04b785eb114d613df4d3a142dd16985bef88d3ad79193f313), baseline sm-1, period full_game.

1. **What it is.** `sports/model/rvs1.py`: E[carries] = V x s. Never displayed, never graded, sm-1 untouched.
   Recorder switch `SPORTS_SHADOW_RVS1` (default ON, 0 = off). No serving switch exists in this amendment.
2. **Team volume V.** Expected TEAM carries (ds-1 `nfl_tg.carries`: every rush in the box, QB scrambles and kneel-downs
   included - ds-1 has no play type, so they are not separated; they sit in the non-back share and are never
   redistributed). Poisson log-linear, frozen coefficients: const, log EW team carries, log EW team plays, log EW
   carries allowed by the opponent (all EW over up to 8 prior final games within 400 days, half-life 4 games, at least
   3 games each), home, team spread / 7 and (implied team total - 22) / 5 multiplied by a has-line flag, and a
   line-missing indicator. Missing game line = its own indicator, never 0 / 22. (Fit note, same day, before any
   replay: every ds-1 game has a line, so one indicator coefficient is not identifiable; the missing-line case uses
   SEPARATELY FITTED no-line coefficients - the same inputs without the two script terms - and the flag line_missing.) Training lines are nflverse closing
   lines (stated mismatch with a live pregame line). The prop line is never an input.
3. **Player share.** Backs = ds-1 position RB / FB. Window = the team's last 6 final games within 63 days. A back's own
   share q = EW sum of his carries / EW sum of team carries over the window games he APPEARS in (a missed game is not
   zero usage); the target needs >= 2 appearances. Rotation = backs with >= 2 appearances in the window and one in the
   last 3 games. RB budget B = EW RB carries / EW team carries over the window.
4. **Availability (point-in-time).** Archive rows with observed_at <= forecast time only: the ESPN league report entry
   judged by `availability.ruling` (the definite-Out bar) and the game-day lineup flags keyed on the raw ESPN game number
   with the archived start equal to the scheduled start (PR #335 join). Team state KNOWN = a league-report read within
   24 h before the forecast time, or lineup flags for the game. Otherwise UNKNOWN: share = q (the player's own
   appearances, no assumption about any teammate), flagged, no redistribution. Questionable / doubtful keep their share.
5. **Redistribution (KNOWN only).** Present-state shares p_b = q_b x min(1, B / sum of rotation q). Vacated v = sum of
   p over rotation backs ruled Out. Each remaining rotation back gains rho x v x q^gamma / sum over remaining q^gamma;
   (1 - rho) x v stays unassigned (replacements). When the team has games in its last 10 (same season) that every Out
   back missed and the target played, the target's share in those games (n games) is blended: (n x share_without +
   kappa x proportional) / (n + kappa). Caps: share <= cap (frozen 99th percentile of single-game RB shares); the
   remaining backs together never exceed the rotation budget (gains scaled down), so remaining + unassigned = budget.
   rho, gamma, kappa are fitted on box scores (a rotation back with p >= 0.10 absent from the box = the vacancy, used
   for FITTING only; a forecast never infers Out from a box).
6. **Distribution.** Negative binomial on the sm-1 integer grid 0..50 (`dists.negbin`), one frozen alpha fitted by
   likelihood on walk-forward UNKNOWN-mode means (no availability hindsight -> not too narrow). Not the sm-1 ratio
   family (its quintile-edge jump, PG-05B8).
7. **Missing inputs.** Not a back, target ruled Out, short team / opponent / player history, unreconciled team totals,
   no artifact: no forecast, reason recorded in the row (candidate NULL). Missing game line and unknown availability
   are flags on an emitted forecast.
8. **Fit.** Packaged ds-1 (`history_ds1_2026-10-23.db.gz`), games final and started before 2026-10-23T00:00:00Z.
   Box scores only.
9. **Record.** One row per PrizePicks / Underdog rush_att offer with a stored sm-1 forecast, written pregame by wall
   clock (issued < scheduled start), append-only, each run's rows sealed as one batch (sha256 of the contract JSON).
   Probabilities are stored as raw research values only (no as-shown baseline is verified by the recorder).
10. **Evaluation.** Codex's forward review (evaluator f6c4667f) on the sealed rows; primary = MAE with fallback to the
    baseline when rvs-1 abstains, per-game bootstrap. No promotion, grade, stake or display follows from this amendment.

### A16 artifact (2026-12-14): rvs1_nfl.json sha 8d9dbe8c8d8ae108
Fitted by `python -m sports.model.rvs1 fit` on the packaged ds-1 (cutoff 2026-10-23T00:00:00Z): 2,368 team games,
1,433 box-score vacancy cases, 5,812 back player-games. rho 0.55, gamma 1.0, kappa 1.0, share cap 0.857, alpha 0.30.
In-sample descriptions only (not a held-out score): team-volume MAE 5.78 vs 6.12 for the EW team carries alone;
vacancy share RMSE 0.145 vs 0.188 with no transfer.

## Amendment A17 - nmr-1 NBA minutes x per-minute rate with stat-specific teammate redistribution, prospective shadow (registered 2026-12-14; forward protocol opportunity-1214-v1, hash cec2c266cae174bf7f5f1890b27a013936c75f292201000190ed7a899691b65b, registered 2026-12-14T15:09:52Z)

Order of events, stated exactly: the protocol was registered 15:09:52Z; the nmr-1 artifact was fitted 15:17:54Z on box
scores of games started before 2026-10-23T00:00:00Z (nothing after the cutoff was read); this entry was written the
same day, before any forward row was recorded. No historical test of nmr-1 was run and none is claimed.

1. **Scope.** NBA points, rebounds, assists, threes; PrizePicks / Underdog offers that have a stored sm-1 forecast.
   SHADOW only: `nmr1_*` tables of shadow.db, switch `SPORTS_SHADOW_NMR1` (default on), never read by a forecast, grade,
   stake, board or member page. Not nrm-1 (A12).
2. **Model.** E[stat] = minutes x own per-minute rate x (1 + theta_stat x x_stat) x level_stat. Minutes: a frozen linear
   model on own EW minutes (half-life 5 played games), last-3 trend, the pregame starter flag of this game's lineup when
   archived at or before the forecast time (else the recent starter rate and the no-lineup coefficients, flag
   `lineup_missing`), back-to-back and 3+ days rest; plus teammate redistribution. Rates: own EW per-minute, half-life 20.
3. **Redistribution (availability KNOWN only).** A rotation teammate definitely Out (`availability.ruling` on pgn-1 rows
   observed at or before the forecast time) vacates presence x EW minutes; a fraction lambda goes to the remaining
   rotation in proportion to minutes, weight kappa for the same position group, capped at 42 minutes; the rest is
   unassigned. sum(gains) + unassigned = vacated. Stat-specific rate channels: points and threes via vacated usage /
   remaining usage, assists via vacated assists / remaining assists, rebounds via vacated frontcourt minutes / remaining
   frontcourt minutes.
4. **Unknown is never healthy.** No league-report read within 24 h and no lineup flags (or an unmapped rotation
   teammate): the no-absence-information path (base minutes, plain rate), flag `availability_unknown`. The target ruled
   Out: no forecast (`target_ruled_out`). Short player / team history: no forecast, reason in the row.
5. **No market input, no double count with cal-mi.** Inputs are ds-1 box scores, the schedule and the pgn-1 archive.
   The prop line, every market chance, every book quote and the NBA game line are never read. The baseline of every row
   is the stored sm-1 model mean / chance (pre pc-1, pre cal-mi), version = that record's artifact_version. sm-1's
   `absent_share` is one team-level regression feature; nmr-1 names who is Out and moves minutes and rates per stat.
6. **Record / evaluation.** `sports/model/fwdrec.py`: contract rows, one seal per market call, no row issued before the
   registration, results by the fr-1 settlement step. Review by Codex's forward review only; no promotion, grade, stake
   or display follows from this amendment.

### A17 artifact (2026-12-14): nmr1_nba.json sha 92b96882d1b7c7a5
`python -m sports.model.nmr1 fit` on the packaged ds-1 (cutoff 2026-10-23T00:00:00Z): 76,261 played player-games,
52,358 with a rotation teammate absent. lambda 0.15, kappa 3.0; theta points 0.268, threes 0.060, assists 0.250,
rebounds 0.073. In-sample descriptions only (not a held-out score): minutes MAE 4.64 vs 4.97 for EW minutes alone;
vacancy-row minutes RMSE 6.00 vs 6.04 with no transfer; the stat MAE on vacancy rows is within 0.005 of the no-effect
model for all four stats (points 4.762 vs 4.767; rebounds, assists and threes marginally worse). The teammate effects
are small in-sample. Nothing is claimed before settled forward rows.

## Amendment A18 - rvs-2 NFL play volume x run / pass rates x shares for rush_att, rec, rec_yds, pass_yds, prospective shadow (registered 2026-12-14; forward protocol opportunity-1214-v1, same hash and registration as A17)

Order of events: protocol registered 15:09:52Z; rvs-2 artifact fitted 15:21:59Z on box scores of games started before
2026-10-23T00:00:00Z; this entry written the same day, before any forward row. rvs-1 (A16) is unchanged: its module,
artifact (8d9dbe8c8d8ae108), protocol, tables and rows are not touched and the two cohorts are never merged.

1. **Scope.** NFL rush_att (backs and confirmed-starter quarterbacks), rec and rec_yds (WR / TE / RB / FB), pass_yds
   (confirmed starting quarterback). rush_yds is NOT covered (yards per carry not fitted). SHADOW only: `rvs2_*` tables,
   switch `SPORTS_SHADOW_RVS2` (default on).
2. **Team volume.** plays (Poisson log-linear), non-QB carry rate and pass-attempt rate (logit-linear), each on the
   team's EW value, the opponent's EW value allowed, home, and - only when a game line is stored with observed_at <= the
   forecast time - team spread / 7 and (implied team total - 22) / 5; otherwise the no-line coefficients, flag
   `line_missing`. Targets = pass attempts x the team's EW targets per attempt. QB carries (scrambles, kneel-downs,
   designed runs) are outside the backs' volume by construction; a scramble is not separated from a designed QB run
   (no play type in ds-1).
3. **Shares.** rvs-1's rotation-share rule on non-QB carries (backs) and on targets (WR / TE / RB), redistribution on a
   definite Out with rvs-2's own fitted rho / gamma / kappa / cap per quantity (`rvs1.allocate`, imported);
   remaining + unassigned = budget. Receptions = targets x shrunk catch rate; receiving yards = targets x shrunk yards
   per target; passing yards = team pass attempts x shrunk yards per attempt, with the fitted qb_change factor and a
   harder shrink when the previous primary passer is definitely Out.
4. **Unknown is never healthy / no market input.** As A16 4 and A17 4-5. The only market-derived input is the stored
   GAME line (as rvs-1); the prop line and every market chance are never read.
5. **Record / evaluation.** As A17 6.

### A18 artifact (2026-12-14): rvs2_nfl.json sha d42a7e0ea3a6ff9e
`python -m sports.model.rvs2 fit` on the packaged ds-1 (cutoff 2026-10-23T00:00:00Z): 2,368 team games; carry share
rho 0.55, gamma 1.0, kappa 2.0, cap 0.958 (1,612 vacancy cases, share RMSE 0.171 vs 0.217 with no transfer); target
share rho 0.45, gamma 1.0, kappa 8.0, cap 0.381 (7,632 cases, RMSE 0.0695 vs 0.0711); qb_change pass-attempt factor
0.981. In-sample MAE on the availability-unknown path: rush_att 2.83 (7,711 player-games), rec 1.23 and rec_yds 15.6
(21,112), pass_yds 56.1 (1,966). Descriptions of the fit, not a held-out score.


## Amendment A19 - private workload extensions, December 14, 2026

The dated files take priority over this operational summary. The review covers
new offers recorded after deployment. It cannot reconstruct a missing pregame forecast.

* NFL `nop-1` follows `sports/model/nop1_protocol.json` at 16:39:49 UTC.
  It compares targets, pass attempts, completions, passing touchdowns,
  interceptions, passing plus rushing yards, and rushing plus receiving yards
  with their actual offered lines. There is no production comparator or return
  estimate in this study. See `sports/model/NOP_1214.md`.
* NBA `n8r-1` and the separate `market-rivals-1` study follow
  `gradecore/coverage_1214.json` at 16:33:12 UTC. The NBA control is the
  existing joint research model for eight markets. Only same-run, pregame
  records with matching athlete, event and line enter. The treatment uses
  updated rotational minutes and rates. No independent sum of probabilities.
* Market comparisons use the raw statistical probability before display
  blending. No second market adjustment is applied to a published probability.
  Require two verified families on the same event, player, stat, period,
  exact line and compatible rule, outside the target family. Keep samples
  missing prices in the coverage counts. Retain the time, source identities
  and rule basis. Fit within each exact cohort at most once per worker pass on
  the preceding UTC days. Use up to 3,000 recent played results per league,
  500 distinct event-player pairs per cohort, 60 decisions and 15 independent
  events before a fit. These limits govern fitting only. They do not authorize
  promotion. Push, void, unverified timing, current-event and future rows cannot
  train the rival. Compare probabilities within matched samples and resample
  whole events. Report the number of priced offers. Check the stored
  out-of-sample prediction, never a refit on the results being scored.
* The enabled workers continue to preserve the original model and its published
  stakes. All side-by-side records can be stopped independently. The private
  report never enables a grade.

Rollback requires only the corresponding switch set to zero.
`SPORTS_SHADOW_N8R1` controls the eight extra NBA markets, `SPORTS_SHADOW_NOP1`
controls the extra NFL markets, and `SPORTS_MARKET_RIVALS` controls exact prices.
The NBA extension requires both the NBA research model and `nmr-1` to run.
The price study follows the native `nmr-1` and `rvs-2` streams.

## pa-1b: NFL projection and chance pulled toward the line (2026-12-16, ON by owner decision after the board preview; `SPORTS_NFL_PA1=0` turns it off)

Code: `sports/model/nflpa.py`, read by `snapshots.guard_row` and `sheets.sheet_markets`. Display only: the stored sm-1 forecast never
changes and every hold still reads the raw numbers. Evidence: `cs2_scout_ops/logs/props_1202/conf1216/` (PROTOCOL_PA1.md, pa.py, pb.py).

* pa-1 (with an intercept, frozen first) passed on pass_yds only; it changed sides and lost them on rec, rush_att and rush_yds.
* pa-1b (no intercept, so a main line's side never changes) was formed AFTER those scores: a second look at the same 4,288
  props / 101 games, not a confirmation. Scaled miss -0.17 [-0.20, -0.14] against sm-1, +0.03 [-0.01, +0.08] against the line; log loss
  0.779 -> 0.693. No pick changes side, so no pick's result changes: this is calibration, not a better win rate.
* pass_yds, rush_att and rush_yds showed no signal in the chance: side and projection kept, Lean, no stake.
* Alternates, rungs and book lines were not tested: they move with the nearest main line, no letter, no stake.

Forward test, frozen now: W and V stay as committed. Score the same way (last forecast before start, one main line per prop) on games
starting after 2026-12-17T00:00Z, once, at 600 props on rec + rec_yds and 25 games or after the regular season, whichever is first. Passes
when the paired log-loss and the scaled-miss differences against raw sm-1 both have game-bootstrap 95% intervals below 0. Report
printed against won for every letter whatever the result. Failing turns the switch off.

## px-1: the same correction for tennis and soccer (2026-12-16, ON, `EXPANSION_PX1=0` turns it off)

Code: `offer_contracts/expansion_px.py`, applied once in `workspace_expansion._forecast`. The protocol was frozen before any score
(`conf1216/PROTOCOL_PX1.md`); 17,001 settled props, day-by-day. Eight groups passed and are corrected: tennis games_won set1, sets_won,
games_played (match, set1); soccer passes_attempted, saves, tackles, attempted_dribbles. Goals, shots, shots on target, assists, fouls,
clearances, sets_played and tie_breakers did not pass and keep their numbers. Alternate lines were checked after the scores: too few to
decide, unchanged. Sides never change. The stored forecasts, their reviews and the PG-04F control stay raw.

Forward check, frozen now: w and v stay as committed. Score each group the same way on starts after 2026-12-18T00:00Z, once, at 300 props.
A group whose log-loss and miss intervals are both above 0 against the raw forecast is removed.
