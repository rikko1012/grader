# Share the NBA and NFL research window

On December 13 the private 19:09 and 19:11 UTC reports showed the NBA pass
stopping after approximately 4.3 seconds, having reused 52 and 92 final games.
The NFL report already said current and used less than 0.2 seconds both times.
A later pass succeeded. A miss of the optional worker can leave an offer
without its game log even after the listing itself is present.

The two leagues have a shared 11-second work budget. Check both league inputs
and their exact freshness tokens first. When both need a build, reserve NFL's
share. When only one needs work, give it the unused time. Check for time used
during preparation and cap the SQL work at the same end time. As before, the
deadline is cooperative and the final game, serialization and atomic file
replacement can take a little longer. A partial pass may preserve completed
period summaries, never a partial member file.

Keep a bounded list of participant ids during identity resolution, before
name matching. Skip a second roster read only when the final game has no
remaining requested players. Discard this optimization on overflow or a
concurrent update detected between the identity and schedule reads. A
positive match still uses the entire NFL roster and team totals for defensive
stats. Neither player identity rules nor grade/offer eligibility change.

## Local comparison

Saved listings from the prior December 13 release and preserved games were read separately for
each league. The NBA fixture does not include the live team roster cache.
Every output series, including the game log and recent-form estimate,
was identical on the two code paths. Four runs per path with order
alternated. Cold and warm refer to the period memo, not the OS disk cache.

| League | Offers | Resolved keys | Roster reads before / after | Cold median | Warm median |
| --- | ---: | ---: | ---: | ---: | ---: |
| NBA | 1,949 | 1,782 | 1,684 / 388 | 3.250 / 3.117 s | 0.711 / 0.641 s |
| NFL | 2,600 | 2,202 | 479 / 394 | 2.274 / 2.430 s | 1.179 / 1.164 s |

The cold NFL median rose 0.156 s. There is no demonstrated NFL latency
gain in this fixture. The repeatable changes here are fewer roster reads
and the budget available to finish a lone rebuild. Watch budget, ready,
seconds, inputs and events reused in the private period research report.
Set `SPORTS_RESEARCH_SHARE_1213=0` for the old league limits and full reads.
No schema change, new dependency, provider request or model change.
