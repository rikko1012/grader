# Faster exact-event history reads

On archived stores, SQLite sometimes used a player-first index for the revision window and scanned every player in a sport to answer a one-game query. The reader now requests the existing non-partial `event_history(sport,event)` index when it has exactly those columns. Older and differently indexed stores retain the original planner choice. No schema migration, cache or persisted calculation is added.

The query still ranks the latest available revision for each player and scope, including the original observation and import cutoffs, row-ID tie breaker, live and archived union, and 2,000-row cap. The reader refuses an indexed payload that disagrees about sport, event, player, scope, game start or observation time. It never substitutes a different fixture or a superseded row.

Local single-CPU checks compared the same requested event and cutoff using copies of nine preserved databases. The original and new JSON results had identical hashes, including every revision and source clock. Each read used a new connection. These timings measure first calls and repeated calls on local copies, with no attempt to clear the operating system's page cache.

| Store | Total rows | Original first call in ms | Indexed first call in ms | Indexed median of five more calls in ms |
| --- | ---: | ---: | ---: | ---: |
| CFB | 134375 | 607.70 | 3.38 | 2.18 |
| CFB splits | 9587 | 24.63 | 1.76 | 2.23 |
| NHL | 61778 | 381.21 | 2.32 | 1.67 |
| NHL splits | 106934 | 643.91 | 2.32 | 2.41 |
| CBB | 367748 | 2045.02 | 2.28 | 1.63 |
| WNBA | 24155 | 100.88 | 3.13 | 1.94 |
| Valorant | 146497 | 1586.84 | 10.35 | 2.92 |
| CoD | 32284 | 118.58 | 2.70 | 1.94 |
| MLB | 120605 | 785.37 | 2.45 | 2.29 |

The regression test places 12,000 unrelated rows around one requested event and limits SQLite to 10,000 virtual-machine steps per read. It also covers missing or incompatible indexes, revision ties, imported observations, rescheduled games, an archive union and corrupted payloads. Revert the reader change to restore the old query plan.
