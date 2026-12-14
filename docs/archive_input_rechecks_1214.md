# Archive recovery for the December 14 source failures

The pinned GitHub collector runs in an isolated data directory. This repair leaves the live grades, thresholds, prices and release decisions alone. A successful recovery still leaves coverage incomplete whenever the source does not have player data.

## GitHub run 49222318468

* The Turkish soccer match passed its final recheck. Its 259 active-player measurements matched the previous archive. The duplicate unused player remained excluded.
* Argentina's research CSV read failed at 06:06 UTC. The old report retained the exception class only. A digest of all sorted Argentina fixtures and price rows matched across the two archives. The newer archive kept 254 fixtures, 71 event links and 1,015 closing price rows. All six scheduled final boxes in that batch were collected independently.
* Breaking Point match 225954 and its tournament page both showed 5–1 with a best-of-seven format, no games and a terminal bracket. The collector previously quarantined a 5-win score only in one Cup region. It now records this contradiction for any already-supported Cup region. Recheck the same event on the next rotation. A corrected score by itself cannot settle a player prop.

## How to verify the next run

Inspect the soccer report for the exact file, status, provider hold and number of successful writes. On a dropped request or eligible server failure, an isolated worker can recheck that file in a later batch after five minutes. The phase still has a single-request budget. The second failure takes the normal hour delay. A provider hold, a denial or a rate limit cannot trigger the shorter retry. The tracker resolves only a matching prior attempt with clean storage and a populated, saved response. Keep the original partial-batch count.

For CoD, check the warning for series conflicts and the reason in coverage. A quarantined event has no player observations. An unrelated source error still fails the job. Always check the separate delivery steps before saying new rows are live.

## Rollback

Restore both workflow pins to 059ebdba29336946476245225bc1939fe6d1c9e8 together. The existing cache keys and database layouts stay in place. Previous code ignores the optional field in the file queue. No database rewrite or deletion is required.
