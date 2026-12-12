# New sport coverage — implementation status, 2026-12-10

## Verification update — 2026-12-11 UTC

The earlier build notes below describe their original checkpoints. Current verified
state supersedes their deployment wording:

- Source-only import is live. GitHub run `48763383005` completed all seven preserved
  transfers: WNBA 7,494; CBB 20,431; CoD 22,729; NHL 34,952; Valorant 35,638;
  MLB 37,223; CFB 60,395 observations. These are receipt totals, not unique matches
  or proof of full-year source coverage. Original snapshots remain preserved.
- This branch adds Underdog NHL exact full-game markets and Valorant Maps 1–2
  kills. A real feed check returned 370 NHL and 90 Valorant accepted standard
  offers. All 90 Valorant offers were Over-only; no Under is manufactured.
  These source fixes are reviewed but not yet deployed at this checkpoint.
- `SCOUT_NEW_SPORTS_PRIZEPICKS` and `SCOUT_NEW_SPORTS_UNDERDOG` independently
  control provider jobs. An absent override inherits `SCOUT_NEW_SPORTS_HISTORY`;
  an explicitly empty value or `0` disables that provider. `1` enables it.
  None of these switches enables a member tab, letters or stakes. Keep the
  PrizePicks override at `0` while shared provider coverage is rate-limited.
- Schedule fact timestamps are taken after the response arrives. This represents
  information-received time, not an exact database commit-visibility timestamp.
- Source captures are still disabled on Render pending combined release and
  capacity checks. Member integration and validated projections remain incomplete.
  Pregame facts have a 128 MB guard and history a 512 MB guard; automatic lossless
  archival is still required. A capacity guard is not a finished retention system.

Do not disable existing NBA/NFL history jobs: the separate handoff under review
updates games/card inputs, not the canonical NBA/NFL model training stores.

The verified Outlier / PickFinder union is 14 sports. Existing member sports are
CS2, LoL, NBA, NFL, soccer, tennis and Dota. This package adds source adapters for
MLB, NHL, WNBA, college basketball, college football, Valorant and Call of Duty.
`catalog.py` names candidate factors and card content; it is not proof that those
inputs exist, improve forecasts, or are included in a released model.

Owner clarification: no new sport may appear on the member Grader until the correct
data is connected to its exact players/events/markets/periods and the complete
card, grading and settlement path is verified. Collection does not enable tabs.
Rocket League is explicitly excluded. CoD sources: Breaking Point and official
Call of Duty League. Valorant sources: VLR and THESPIKE.

## Implemented, not deployed

- Seven source parsers tested on real completed-match responses. No absent stats
  converted to zero; map positions, CoD mode/title, and player identities retained.
- Append-only observations, latest-correction reads, and explicit coverage gaps.
  A restored original result remains a new correction; previous records survive.
- Exact-market L5/L10/L20 card research with actual denominators and map totals.
  These are historical outcomes, not model probabilities or graded recommendations.
- A durable history job with a single-writer lease, restart recovery, per-day
  progress, source cooldowns, bounded requests and independent retry state.
- Real sports: today's finals, yesterday's late finals and rolling one-year
  backfill/correction sweeps. Valorant result pagination and CoD event archives
  now have resumable cursors. Active real-sport teams receive priority backfill.
- PrizePicks captures for all seven sports and Underdog captures for CBB, CFB
  and WNBA use isolated snapshots, pacing, offered-side checks and durable quote
  history. Live Underdog validation so far covers CBB; the other two need live checks.
- PrizePicks schedule (pp-sched-1212, rollback `SCOUT_NEW_SPORTS_PP_SCHED=0`): one
  request per league (a comma list of league ids answers empty; an unfiltered
  read is untested). A fixed budget of 28 sends per 30 min (the old job's calm ~56/h;
  `SCOUT_NEW_SPORTS_PP_SEND_CAP` can only lower it) goes to the league whose member
  lines expire first. Held reads send nothing, refund their slot and keep their
  place. Real 429 / 403 schedules and every shared hold, pause and Retry-After are
  unchanged.
- Future schedules and canonical rosters resolve identities without fuzzy guesses.
  CoD uses the roster from the specific event and isolates game titles. Missing
  rosters/aliases remain excluded. VLR's actual event time must also be pregame.
- Immutable pregame event/roster capture and point-in-time history reads preserve
  original revisions. Backfilled historical games cannot become retroactively
  available inputs for a past forecast.
- Private research previews connect quotes to exact historical stat/period rows.
  They never create grades, member tabs or slip eligibility.
- Optional existing Render scheduler registration (`SCOUT_NEW_SPORTS_HISTORY=1`),
  existing memory admission, 180-second child timeout, and owner ops alerts.
  Default is off during integration. No workstation or manual trigger is needed
  once deployed/enabled. Disabled leaves the existing job table unchanged.
  The serving job uses `--recent-only`: current/previous games and rosters only.
  Historical, priority-player and esports archive backfills run on GitHub, never
  on the serving worker. Historical cursors are retained unchanged there.

Local captured-data evidence: 104 standard PrizePicks CBB lines joined to player
history; 119 Underdog CBB lines parsed with their actual offered sides. This is
not full-season coverage, validated projections, or a production deployment.

## Required before calling the expansion complete

1. Verify historical esports discovery and every relevant player/market's coverage.
2. Connect live platform offers and sportsbook prices using existing shared source
   pacing, exact event/player/stat/period identity, offered sides, timestamps and
   payout rules. An empty feed is distinct from a broken parser.
3. Connect sport-specific projections and pregame feature capture. The catalog is
   a research agenda, not hand-picked coefficients. Keep facts known only after a
   game out of pregame inputs and date-held-out evaluation.
4. Use gradecore for assessment; do not create another letter/stake/calibration
   pipeline or turn recent hit rate into a purported forecast probability.
5. Build and refresh member board/card snapshots in background jobs, then connect
   the existing interface, slip eligibility and exact same-line comparisons.
6. Register and test platform settlement rules, late corrections, forecast receipts
   and automatic learning/evaluation. New outcomes may trigger candidate evaluation;
   they must not silently promote an untested model after every game.
7. Add bounded archive/restore before the research store's capacity guard is reached.
8. Pass scheduler contention replay, complete CI, member browser journeys and load
   tests; deploy and verify repeated autonomous cycles and recovery live.

Collector success is not evidence that odds, grades, settlement or cards are live.
Do not publish new empty tabs or invent missing data to mark this checklist done.

## Additive history handoff (built, not connected to production)

`import_history.merge` imports a checksum-verified seven-sport observation snapshot
in resumable batches. It preserves every original row and later destination
correction; it never replaces a database. Full input validation precedes writes,
capacity and disk reserves are enforced, and imported availability is recorded
separately from source timestamps to prevent retrospective input leakage.
The checksum must come from an authenticated, verified artifact downloader;
accepting an arbitrary file and its own checksum is not authentication.

An isolated rehearsal imported all 127,483 observations from the seven preserved
GitHub copies with zero missing or changed source rows, clean SQLite checks,
and zero duplicate additions on replay. The 39 import/as-of/history/preview tests
passed. These are local copies only.

The new scoped upload route, durable spool, background import job and incremental
GitHub sender are built and tested, disabled by default (`SCOUT_NEW_SPORTS_IMPORT`).
Its domain-separated credential opens only the history upload/status route, never
general admin or member endpoints. Requests cannot write a database. Sender cursors
advance only after a committed receipt with the matching packet ID and row count;
queue, storage, network or worker failures retain the source for retry.
Workflow/credential configuration, live verification and existing NBA/NFL/soccer/
tennis handoff adapters remain open. Do not disable those live history jobs yet.

## Commands

`python -m sports.new_sports.automatic --root <persistent-directory>` runs up to
six independently checkpointed batches, starting none after 90 seconds; the Render scheduler repeats it with `--recent-only`. The standalone per-sport
collector remains available for controlled diagnostics. The automation database
stores operational state separately from each sport's `history.db`.

## Coverage evidence

- https://www.pickfinder.app/
- https://apps.apple.com/us/app/pickfinder-betting-research/id6751739938
- https://help.outlier.bet/en/articles/6676022-find-your-next-bet-outlier-quick-start-guide
- https://www.pickfinder.app/blog/soccer/soccer-leagues-supported-on-pickfinder

Repository/source links and factor families are in `catalog.py`. Source adapters
were written locally; no third-party scraper code was copied into the product.
