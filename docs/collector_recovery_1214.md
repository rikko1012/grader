# Collector recovery on 14 December

## CoD

The archived GitHub run [49194246035](https://github.com/rikko1012/grader/actions/runs/49194246035) identified 52 complete matches without player rows and a separate tournament lookup failure. A replay of all 52 public detail pages and their tournament lists found an explicit empty games array and disabled bracket records in every case. The [North America](https://breakingpoint.gg/events/190) and [EMEA](https://breakingpoint.gg/events/191) qualifiers account for 49. The [Latin America](https://breakingpoint.gg/events/152) elimination final crosses the UTC day boundary. The remaining two [Cup 6](https://breakingpoint.gg/events/151) and [Cup 7](https://breakingpoint.gg/events/155) finals report five wins in a best-of-seven. Those two remain quarantined as format conflicts. An independent observation of the [next tournament page](https://breakingpoint.gg/events/150) returned 14 completed series.

Record the distinction between 50 series-only scores and two unresolved conflicts. No rows for player history, modeling, or settlement can come from these classifications. Their original dates remain UTC. A single source, absent fields, wrong opponent, conflicting bracket path, newly missing correction, or empty current result still fails. On each later rotation recheck for map boxes. The source gap report must remain visible. A completed collected batch does not imply complete player coverage.

The GitHub worker can spend its existing single spare request on the same explicitly catalogued tournament index after a transient 404 without a Retry-After. It does not retry match-detail 404s, denials or throttling. A missing index after the bounded attempt leaves an error, a saved gap and all the original game cursors. Continue to the next tournament without declaring a full-year cycle until every active missing index returns.

## Kalshi

After two consecutive throttling responses in ten minutes, share a four-dispatch rolling minute across the existing workers during recovery. This is a conservative local rule. The provider's longer holds, both host names and five-second spacing still apply. No new calls, credentials or hosts are introduced. The existing job rotates series, so an early deferral does not mark untouched series as attempted.

A local wait now appears as local_wait in the exchanges phase with its next permitted check, and earlier work remains visible even if the phase reaches its time or request budget. A real rejection, an unreadable local timing store and a data error still surface as failures. Price expiry stays unchanged. Check the exchange phase, real HTTP 429 count and last successful series time by league before declaring recovery.

## Controls

The collection warning uses the same capacity decision as the history writer. Explicit rollback controls are SCOUT_COD_SERIES_ONLY_1213=0, SCOUT_HISTORY_RECOVERY=0, SCOUT_KALSHI_RECOVERY_1214=0 and SPORTS_CBB_HISTORY_ROOM=0, for their respective functions. Restore both workflow pins together to the previous verified revision to revert the isolated worker. Revert the service changes independently. Retain all stored observations and receipts.
