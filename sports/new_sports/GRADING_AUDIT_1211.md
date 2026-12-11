# Grading expansion and existing-model audit — 2026-12-11

Status: implementation and evidence inventory, not a completed accuracy audit or
release approval. Based on this branch's code; latest main must be integrated and
the runtime flags/artifact hashes checked before claims about production behavior.
Rocket League is excluded by the owner. No new member sport is enabled here.

## What actually computes predictions

| Sport | Inspected implementation | What must be verified or built |
| --- | --- | --- |
| CS2 | `grader.py:grade_leg` — rounds, KPR/HS, map and opponent adjustments; fitted-performance path is conditional | Record which path/artifact ran; test exposure and player-rate errors separately, preserve veto/map positions, do not add role multipliers without evidence. |
| LoL | `lol/center/forecast.py:forecast_one` — player/team/opponent history, role, team-win estimate, fitted factor adjustment and optional simulation | Verify selected model and patch/league/roster populations; distinguish predraft champion mixtures from confirmed draft; exact guaranteed-map identity. |
| Dota | `dota_projection_candidate.py:project` — existing fitted distribution and team layer, ten-player roster, position checks, explicitly predraft features | Verify live promotion/capture state separately; opposing lanes, support rotations and hero uncertainty must use facts available before prediction. Fantasy rules require their own verified contract. |
| NBA | `sports/model/forward.py`, `model.py`, `nba8.py` — opportunity/rate models plus separately fitted component distributions | Audit actual role/minutes inputs versus archived pregame reports. NBA8 history currently converts missing components to zero: investigate upstream semantics before changing. Do not claim the candidate role recorders already improve the live model. |
| NFL | Same forward path; `model.py` SPEC and separate `nflv2.py` challenger | Starter/depth-chart changes need predictive inputs, not merely withheld grades. Separate passing/rushing/receiving opportunity from efficiency; distinguish live artifacts from shadow candidates. |
| Soccer | `expansion_forecasts.py:fit` — exact-history count distribution, position priors and separately dispatched component models | The inspected ordinary count path is chiefly historical counts, not a full minutes × tactical-opportunity model. Build/test minutes, confirmed lineup and opponent possession effects; a research panel is not proof of use. |
| Tennis | `expansion_forecasts.py:fit` — surface/format selection and finite-score history distributions with optional population shrink | The inspected ordinary path does not implement a serve/return matchup simulation. Test opponent return, service opportunities, surface and format jointly; do not infer accuracy from shrinkage alone. |
| WNBA | New history, identity, offers and pregame capture | Fit league-specific minutes/usage/rates, lineup changes and opponent possessions. NBA artifacts cannot be reused as validated WNBA models. |
| CBB | New history, identity, offers and pregame capture | College rotations, conference strength, transfers and neutral venues; train only on prior seasons/games with proper availability evidence. |
| CFB | New history, identity, offers and pregame capture | QB rotation, snaps/routes/carries, tempo, opponent strength, weather and conference/transfer shifts. NFL artifacts are not validation. |
| MLB | Official schedule/box-score and roster adapters | Separate hitter PA/batting-order and pitcher batters-faced/leash models; platoon, pitch mix, park/weather and bullpen. Verify current market/odds collection. |
| NHL | Official schedule/box-score and roster adapters | Separate skater EV/PP time and goalie shot workload; line/PP assignment, opponent suppression, expected goalie and score effects. |
| Valorant | VLR map results and event-specific roster identities | Map/agent/role-specific rounds × rates, attack/defense, entry opportunities, opponent and patch. VLR/THESPIKE availability and source agreement still need full coverage checks. |
| CoD | Breaking Point title/mode/map results and event-specific roster identities | Different exposure models for respawn minutes and Search rounds; title isolation, actual map order, role and opponent. Unverified player aliases and absent event rosters must remain unresolved. |

## Repairs and evidence in this branch

- Added point-in-time history reads that select the latest revision **available at
  forecast time**, not today's latest correction. Tests cover correction replay,
  newly backfilled old matches and timezone/future-cutoff refusal.
- Added `gradecore/projection_study.py`, a shared paired evaluation contract for
  all sports. It rejects late fitting, future inputs, duplicate offer captures,
  changing model versions and invalid values. It reports projection MAE/bias and
  point-side diagnostics separately, keeps voids/equal outcomes separate, and
  resamples whole events with bounded memory.
- Identical player projections repeated across books/alternate lines are not
  counted as extra projection observations. Side diagnostics remain explicitly
  offer-level diagnostics, not a claimed public pick record or betting return.
- This evaluator never releases a model. Probability calibration, distribution
  quality and platform payout/settlement validation are additional requirements.
- New source/identity/automation/evaluation focused suite: 95 passed at this step.
  Full sports suite remains in progress and has failures to investigate. No
  assertion of complete regression success, deployment or improved accuracy.

## Required evidence before model promotion

1. Inventory inputs with source time, first observed time, exact identity and
   whether each is a predictor, research-only context or missing.
2. Freeze model/artifact, feature candidates, cohort exclusions, primary metric,
   comparison baseline and test windows before examining test outcomes. Historical
   replay from newly collected data is development evidence, not a frozen forward test.
3. Fit exposure and efficiency separately where appropriate. Test factor groups
   and their interactions on chronological development splits; avoid hand-picked
   percentage boosts and selection based on the final holdout.
4. Evaluate paired forecasts on the same offered lines and match cohorts, with
   missing-forecast coverage reported. Report MAE/bias, distribution score,
   calibration, Over/Under results, exact payouts and event-clustered intervals.
   Do not enforce a balanced side ratio or a minimum attractive probability.
5. Distinguish genuine role shifts, cold starts, transfers, changed formats and
   missing stats from ordinary high/low projections. Never substitute missing
   inputs with zero unless the source's stat contract proves zero.
6. Preserve forecast receipts and append corrections. Settlement follows each
   platform's verified participation, push, void, overtime and map rules.
7. Automatic learning creates a versioned challenger and evaluates it. A settled
   game does not automatically authorize new coefficients or grade policies.
8. Run final combined regression/CI, memory/load checks and member journeys; then
   verify actual deployed artifacts and several autonomous data cycles.

No empirical projection improvement has yet been established by this branch.

## Follow-up integrity repairs (2026-12-10 America/Chicago)

- Result capture rejects observations before event start and backdated revisions;
  a rejected revision rolls back its entire batch, preserving earlier history.
- Recent-result and selected-map histories compare actual timestamps across time
  zones. Selected maps retain the requested order and the latest availability
  time; inconsistent opponent, team or series-start identities cannot be summed.
- Six new reproducing regression cases passed after the fixes; the combined
  history, replay, preview and automatic collection checks passed (44 tests).
- Canonical SQLite readers now escape filesystem paths correctly; missing optional
  match catalogs no longer hide verified history. Phone/desktop checks passed.
- Soccer exposure/rate and tennis point-level matchup candidate engines have
  mechanism tests, but still need real-data fitting and registered evaluation.
  They are not member models and do not establish improved prediction accuracy.
- Full combined sports regression and GitHub CI are still running. New sport
  settlement, complete coverage, production activation and model promotion remain
  incomplete. This is not a release-readiness sign-off.

### Probability evidence checks

`gradecore/distribution_study.py` now evaluates frozen exact-line three-outcome
probabilities (Over/Under/Push) separately from point-projection error. It reports
Brier score, log loss, explicit impossible observed outcomes, fixed-bin non-push
calibration and event-clustered paired Brier differences. Platforms/stat/period
cohorts stay separate; voids are excluded; duplicate evidence, future inputs and
invalid probabilities are rejected. It does not change predictions, promote a
model or establish payout profitability. Full gradecore suite: 551 passed.

### CoD automatic roster repair

A real bounded collection run failed on upcoming match 358261 because both teams
were still null in the source. The oldest-first retry then starved later events.
Invalid detail now saves a retry marker, removes only current eligibility, and
lets subsequent events refresh. Append-only facts remain intact. The next live
batch advanced through four unresolved matches (358261–358264), recording each
exclusion rather than stopping. Team payload IDs must also match the match's
explicit team IDs, not just its tournament. Collector and entity regression checks
passed; missing source teams are still missing, never inferred from old rosters.

### GitHub backfill execution and preservation

The owner requires GitHub Actions execution and preservation of existing data.
The new workflow has independent, non-cancelling sport jobs for NBA, NFL, soccer,
tennis, MLB, NHL, WNBA, CBB, CFB, Valorant and CoD. Each runner has a separate data
folder and sport-specific cache. A second artifact copy can restore an evicted
cache. Both copies are saved after partial source failures. No production DSN is
provided and no serving database is replaced. These artifacts still need a
verified additive handoff before they extend live history; they are not deployment.

The existing local expansion data was copied with SQLite's consistent backup API
on 2026-12-11 at 05:04 UTC: 104 files, 14 databases, 4,224,359 bytes. Database
quick-checks passed. The separate backup has per-file SHA-256 hashes and table
counts in its manifest. Existing local and production stores remain untouched.
Existing CS2/Dota collectors live in the scraper repository; Dota's latest run
48673281130 completed successfully. This does not mean every sport is running yet.

## Direct repairs after the owner's correction

The owner correctly rejected calling the modeling gaps fixed. Codex retains
implementation ownership. The following additional changes are implemented on
the branch, not verified live:

- Serving soccer/tennis history and component models now compare UTC instants
  rather than timestamp strings. Eligible corrections are selected newest-first;
  future corrections are still excluded. The history aggregate carries the latest
  contributing provider's availability time instead of only the alphabetically
  first provider's time. Five regression cases failed before these changes.
- The existing 365Scores tennis collector retains service-point and return-point
  opportunities when both players' counts reconcile to the same match total.
  It rejects duplicate, incomplete, wrong-period and inconsistent fractions.
  `Service Games` comparison shares are explicitly not treated as games served.
  Six capture tests exercise the saved provider fixture and corruptions.
- `projection_candidates/tennis_fit.py` fits server and opponent-return effects
  jointly from point counts for one competition and verified surface. It feeds
  the existing point simulator and requires dated, frozen artifacts. Eight tests
  cover opponent effects and evidence rejection. It is not a promoted model:
  complete surface-matched real-data cohorts and forward evaluation are outstanding.
- The results-cache regression's profiler now resolves each filename once while
  still recording every called function. The production time budget is unchanged.
  The relevant results-cache/component/collector run passed 75 tests; the broader
  soccer/tennis serving-history run passed 138 tests. These runs overlap and must
  not be added together as a unique total.

The existing frozen November exports also explicitly mark missing projection
means, input snapshots and some player/opponent identities. They cannot establish
out-of-sample improvement for the new models. No historic receipts, forecast
records, canonical databases or backfill data were overwritten. No accuracy gain,
completed 14-sport expansion, production activation or live repair is claimed.

### Recovering the evidence already stored

The owner-only results export accepts `evidence=1` to include the original saved
forecast payload and its SHA-256, missing-field list, and latest review id. The
normal response is unchanged. Detailed pages are capped at 25 rows, each payload
at 32 KB; an oversized payload is explicitly marked omitted, not silently
truncated. This makes stored projections/identities/input timestamps auditable
without reconstructing them from today's data. Old compacted payloads remain
missing if their evidence was already removed; nothing is invented or backdated.
Authorization, bounded pagination, hash and preserved-payload checks passed
(9 tests including existing export/settlement checks). The two 700-member
fixture load checks for soccer and NBA research/cards passed.
