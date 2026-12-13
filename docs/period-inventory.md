# NBA and NFL period listings

An offer, a recent-form estimate and a graded recommendation answer different questions.
Only the normal forecast and validation path can produce a side, grade, stake or tracked slip.

## Data path

The existing combined PrizePicks and Underdog readers pass each parsed item to an observer.
This adds no provider requests. Only a complete, validated response can publish a new file.
Pregame identity includes the league, game, player or combination, book, stat and exact period.
The display follows the existing standard-line policy, rejecting live games, promos, unconfirmed
sides and discounted or alternate markets. An explicit earlier lock closes the quote without
turning it into another game.

The sports service keeps only the latest small per-league files in the new_sports directory.
The member worker reads the local games database in read-only mode, with a time budget, after
saving its normal snapshots. A missing database or a failed optional pass never prevents the
primary board from being saved. It does not write to the games database, settle a bet or persist
a page. A 10-minute refresh window amortizes unchanged research. The full series expires after
40 minutes. Fresh inventory can still be displayed without a score.

The sports board's inventory part carries up to 225 seconds of original quote age.
A shared read in the main service resolves that information against its canonical index. Matching
healthy primary rows keep their original record and grade. A more recent line at a changed number
does not inherit that grade. Supplementary rows have a separate ID, are read-only and do not enter
the actionable index. Original forecasts and receipts are unaffected. Both services honor
`SCOUT_PERIOD_LISTINGS=0` for rollback. Each source also respects its own combined-feed switch.

## Reading results

History requires one unambiguous ESPN athlete on the named team. The worker considers final
regular-season and playoff games available before the read, up to 24 played appearances within
550 days, returning up to 20 matching observations. No DNP, future result or incomplete game
qualifies. For observed period totals the underlying plays must be complete and ordered and
the player's totals must reconcile to the final box. Missing values stay missing. A real zero is
kept. Sparse event fields may only be completed when the team totals reconcile.
The recent-form value is a separate, descriptive estimate based on at least three results.
It is never a probability, a payout forecast or a grade. Past meetings use the same period.

[PrizePicks NFL scoring](https://www.prizepicks.com/playbook-article/how-to-play-prizepicks-nfl-fantasy-scoring-system)
defines separate offensive and kicker fantasy totals. The calculation requires reconciled
scoring plays. Kicking points and kicker fantasy score remain different stats.
[Underdog NFL rules](https://help.underdogsports.com/en/articles/8974214-pick-em-scoring-nfl)
distinguish period results and additive markets. The other book's formula is never reused.
An unsupported formula or a combined player line can be visible without a synthetic single-player
history. Do not turn an unverified side, missing component or void into a zero.

## Release check

Run the period inventory, combined slate, member inventory, research hub browser and board load
tests. Compare original offer IDs after mapping against primary and supplementary rows, not
raw counts from different capture times. Verify in particular a changed number, a single-sided
offer, a cold primary, a stale book next to a fresh book, the deadline boundary and a shared
card on a narrow phone. A 200 response or empty board by itself is insufficient evidence.
