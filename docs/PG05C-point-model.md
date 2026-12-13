# PG-05C tennis dry run, 13 December UTC

This is an offline comparison candidate. The production forecast, letters and member experience are unchanged. No deployment flag reads these fits. Revert this commit to discard the solver and replay while retaining the original ledgers.

## Scope

Apply PG-05C to singles ATP Challenger and WTA 125 only. Use the [ATP competition rules](https://www.atptour.com/-/media/files/rulebook/2026/2026-rulebook-chapter-1_atp-circuit-regulations25jan26.pdf) and the [WTA rules](https://www.wtatennis.com/WTA-rules) in force on 13 December 2026. Standard best-of-three with a seven-point tiebreak at six-all. Exclude incomplete matches, short sets, doubles and other formats. Unknown formats and competitions abstain. The pre-existing Next Gen pilot remains distinct.

The existing point model fits the opponent's return effect at the same time as each player's service effect. Ace rates are conditional on service point wins, faults on losses. Neither rate uses a fabricated second-serve denominator. First-serve splits, player fatigue and altitude remain separate candidates. No fact about today's winner, duration or score goes into prediction. Court sources are [ATP Challenger results](https://www.protennislive.com/posting/ramr/finals_challengers.pdf), [WTA event pages](https://www.wtatennis.com/tournaments/wta-125?year=2026) and the [December calendar](https://www.workbenchsteve.com/protennis/calendar/december/). These facts became available on December 13 and are never used to evaluate forecasts before then.

## Run

* Complete the PG05C-evidence.md integrity checks on a closed history artifact. Expose tuples (competition, revision, local row ID, payload) only from successfully verified stores. Include the exact saved catalog with known-at time. The calendar needs competition, venue, start and end (inclusive UTC dates), surface, surface_known_at, url and sha256. Bind confirmed alternate venue spellings to a dated week and source_competition_id. Duplicate or ambiguous weeks abstain.
* Pass these to scripts.grading_tennis.training. Record every exclusion by tour. Reconcile set scores and service, return and total points for both players. Fit the results with fit on the forecast day's UTC midnight split, training on the prior 180 days only. Keep all IDs for exclusion, input hashes and artifact hashes. At most 128 players use tennis-point-matchup-1. Larger cohorts use tennis-point-matchup-1-cg1, an explicitly versioned matrix-free Newton solve of the same ridge-10 objective, prior and convergence criterion. A failed solve stops the batch. The larger solver is tested against the original on small cohorts including zero ace and fault outcomes.
* Call paths once on a pre-match roster with known rules and surface. The sample uses a deterministic 4,096 completed matches. Use forecast for each exact dated offer at least 30 minutes before actual start. Full-game, set one and set two share the same paths. Report pushes separately. Don't score walkovers as losses. Preserve withdrawal, correction, exposure, payout, validation and source times separately. An offer with a time cannot by itself prove eligibility. Only an immutable, pre-start forecast with a matching archived control can enter the forward test.

## Rehearsal

The 13 December copy contained 4,358 final events in these two competitions. Of these, 3,837 provided two service-count rows, completed sets and an exact court. First observed exclusions were 444 missing service counts, 62 missing or ambiguous court and 15 incomplete scores. Fit cohorts (matches, distinct players) were ATP hard (2043, 865), ATP clay (1022, 417), WTA hard (362, 249), WTA clay (410, 225). The small matrix would have rejected all four cohorts.

Testing the next UTC day's input contract with the 13 December snapshot produced 46 complete simulation batches out of 56 scheduled fixtures. Ten lacked an exact fitted opponent pair. No forecast was issued for this rehearsal. It is excluded from performance measurement. It establishes computational and source coverage only.
