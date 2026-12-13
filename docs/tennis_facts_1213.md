# Tennis audit · exact player matches and service data

This change resolves identities and saves point counts. It does not change fitted probabilities, letter bands, validation thresholds or stake schedules. A newly resolved offer can use the existing forecast path only when the underlying event and book still allow it. Every pair still needs a unique match, two distinct participants, the correct level and both full names. When the offered player uses a new spelling, both the book ID and the tennis data source ID must match. The opponent label is checked against the other participant. The existing two-hour event search window stays in effect. The pregame checks in expansion_forecasts and expansion_learning require both start times to be in the future.

## Dec 13 UTC replay

A fixed 248-offer board and 6,873 catalog entries reproduced 27 misses. The change matched the following 27 records without changing any of the other 221. These are offer counts across books, stats and sides, not distinct matches. They do not measure prediction accuracy.

| Checked participant | 365Scores ID | Opponent | Event | Rows |
| --- | ---: | --- | --- | ---: |
| [Jil Teichmann](https://www.wtatennis.com/players/320926/jil-teichmann) | 30026 | Tubello | 4921355 | 11 |
| [Luis Carlos Alvarez Valdes](https://www.itftennis.com/en/players/luis-carlos-alvarez-valdes/800561700/mex/mt/D/overview/) | 74905 | Andrade Da Silva | 4921338 | 7 |
| [Juan Cruz Martin Manzano](https://www.atptour.com/en/players/juan-cruz%20martin%20manzano/m0r4/player-stats) | 70030 | Cazaux | 4921410 | 3 |
| [Vadym Ursu](https://www.itftennis.com/en/players/vadym-ursu/800316495/ukr/mt/) | [50338](https://www.365scores.com/tennis/match/ankara-9172/tuncay-duran-vadyrn-ursu-50338-71464-9172) | Ghibaudo | 4921419 | 3 |
| [Tina Nadine Smith](https://www.itftennis.com/en/players/tina-nadine-smith/800421250/aus/wt/d/overview/) | 75154 | Martynov | 4921280 | 3 |

Smith's two listed starts differed by 55 minutes. The earlier start still stops a new pregame forecast. No already-started offer can earn a backdated prediction. Switching SCOUT_TENNIS_NAMES_1213 to 0 drops just the five new spelling rules on the next research pass and invalidates cached lower-tour joins.

## Point accounting

The existing completed-match fetch can save first serves made and second-serve opportunities when both totals reconcile. Opportunity count equals points served minus first serves in. A double fault is still an opportunity. On 365Scores event 4919583 the two reported in-play second-serve counts were 17 and 18. With two double faults each the correct denominators were 19 and 20. Require server and returner counts to agree, the two service wins to add to service points won, a consistent full match score and an unchanged participant order. Ambiguous counts, missing rows and impossible combinations leave both additional fields missing. Existing stats and correction history remain intact. No extra provider requests. SCOUT_TENNIS_SERVES_1213=0 stops writing these two facts.

These lower-tour facts are timestamped when observed. Do not backdate them into old simulations. Surface, conditions, injury, main-tour service point coverage and point-in-time pricing require their own evidence. A successful join is never evidence for expanding a letter-eligible cohort.
