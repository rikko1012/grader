# NHL card history under load, December 13

Two private board snapshots contained 488 and 487 offers. Of the 153 and 156
awaiting a separate forecast, 105 and 53 had game logs. Missing logs clustered
toward the end of the traversal. Both runs fit the seven-second cutoff
hypothesis. The old snapshots have no per-query timings, so this is an
inference. It is possible for a fresh offer to have no legitimate history.

The optional player log reader made a query for every requested player, then
sought individual import timestamps by revision hash. The NHL batch path
visits the current slate's rows in storage order and streams availability once
per store. It expires with the board read. No new table or persisted cache.

## Boundaries

* Only an unsegmented WAL view within the existing read transaction qualifies.
  A rotation, missing index, small list, exhausted budget or too much data
  selects the canonical per-player reader. No cursor survives a rotation.
* Match the original observed, import and start cutoffs before ranking by
  event and scope. Resolve tied corrections by rowid within this snapshot.
  Keep only the first 40 events/periods in the same order.
* Request hints come from the board. Every player and opponent must still
  pass today's independent identity check. Price and grade inputs are untouched.
* Bound each of two readers to 128 players, 16,384 observations, 8 MiB
  of serialized ASCII payload text and a fraction of the original time.
  Aborted attempts never return a partial player history.
* Regression checks include a real segment rotation followed by a newer
  correction on an archived event. The rowid reader audit lists this reader.

## Replay

We used preserved NHL databases with 61,618 main and 106,646 split rows.
On separate local copies, import stamps were simulated with every hundredth
revision held back to exercise the time filter. Matching used the later
official roster at its observation time. This is diagnostic evidence only.

| Offers | Logs with canonical reader | Logs with batch | Old median | New median |
| --- | ---: | ---: | ---: | ---: |
| 488 | 153 | 153 | 1.147 s | 0.776 s |
| 487 | 156 | 156 | 1.159 s | 0.776 s |

Five runs per method per board, alternating order. Every output row matched.
The first snapshot's requested 112 primary and 67 split keys took 6 queries
instead of 358 in isolation. SQLite page-cache misses went from 55,788 to
18,248 with a 2 MiB page cache on each reader. Those are SQLite counters,
not physical disk reads. Peak traced Python allocations during one 487-row
replay rose from 19.98 to 24.81 MiB. Check live job memory and log counts
on the next nonempty NHL board. No claim about forecast accuracy.

To roll back just the optimization, revert the NHL prefetch call in
`member_research._attach`. It is safe to leave the reader unused.
