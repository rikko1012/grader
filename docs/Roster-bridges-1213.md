# Current team evidence for player logs

Two separate gaps appeared on December 13.

* At the 19:19 UTC check the NBA snapshot contained 1,880 distinct
  non-combo research keys, 10 missing. All ten were for Tobias Harris.
  The development archive held 77 played finals with Detroit. The
  [San Antonio roster](https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/24/roster)
  retrieved later listed the same ESPN id, 6440. Replaying after that
  observation resolved all ten with 20 games each. They are still old
  games. The snapshot does not prove why the live roster lookup failed.
* The 12-hour source cache and 40-minute research lifetime created a
  repeatable gap at the end of the source TTL. Warm active NBA and NFL
  rosters at ten hours through the existing collector. A failed early fetch
  can use the original answer only within its original twelve hours. The
  derived file must still expire before the source. Count available clubs
  and ids in the private diagnostics. The worker can make up to 20% more
  roster requests on a continuous schedule. Member requests make none.
* The NFL archive contained two distinct ids under each of two normalized
  names. Requiring one active defensive player on that club, a matching
  position group, the same id in that club's history and an exact name
  (optional omitted suffix) recovered five of the 52 missing keys. All
  five produced 20-game records on the test archive. The official
  [Seattle](https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/26/roster)
  and [Rams](https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/14/roster)
  records distinguished the two Byron Murphys and the two Byron Youngs.
  No fallback is allowed for a same-team historical collision or for
  a suffix contradicting the roster.

The replay uses the roster observation time or later. Never backdate a proof.
No forecast, wagering side, lineup, starter status or settlement is inferred.
The NFL exception is restricted to four full-game defensive box stats. No
touchdown or fantasy-scoring assumption was made. No member or contact data
are included.

To disable the NFL exception set `SPORTS_NFL_DEFENSE_ID_1213=0`. To return
to the original fetch interval set `SPORTS_ROSTER_EARLY_1213=0`. The next
worker recomputes the relevant cache token. No data migration is required.
