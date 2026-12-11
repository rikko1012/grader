# New sport coverage — implementation status, 2026-12-10

The verified Outlier / PickFinder union is 14 sports. Existing member sports are
CS2, LoL, NBA, NFL, soccer, tennis and Dota. This package adds source adapters for
MLB, NHL, WNBA, college basketball, college football, Valorant and Call of Duty.
`catalog.py` names candidate factors and card content; it is not proof that those
inputs exist, improve forecasts, or are included in a released model.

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
  backfill/correction sweeps. Valorant/CoD currently refresh recent results only;
  their archive pagination/backfill remains to be connected.
- Optional existing Render scheduler registration (`SCOUT_NEW_SPORTS_HISTORY=1`),
  existing memory admission, 180-second child timeout, and owner ops alerts.
  Default is off during integration. No workstation or manual trigger is needed
  once deployed/enabled. Disabled leaves the existing job table unchanged.

First real automatic batch: CBB 2026-12-09, 4 of 54 games, 81 new observations.
Cursor is durable and deliberately reports `cycle_complete=false`.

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

## Commands

`python -m sports.new_sports.automatic --root <persistent-directory>` runs one
bounded queue batch; the Render scheduler repeats it. The standalone per-sport
collector remains available for controlled diagnostics. The automation database
stores operational state separately from each sport's `history.db`.

## Coverage evidence

- https://www.pickfinder.app/
- https://apps.apple.com/us/app/pickfinder-betting-research/id6751739938
- https://help.outlier.bet/en/articles/6676022-find-your-next-bet-outlier-quick-start-guide
- https://www.pickfinder.app/blog/soccer/soccer-leagues-supported-on-pickfinder

Repository/source links and factor families are in `catalog.py`. Source adapters
were written locally; no third-party scraper code was copied into the product.
