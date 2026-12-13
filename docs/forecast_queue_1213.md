# Sports queue relief, 2026-12-13

At 15:11 UTC the latest completed forward pass on 0bd13e96 took 837.8 s with a 900 s stop, 382.2 MB peak. In the stage breakdown, NBA took 130.6 s, NFL 480.4 s and snapshot publication 189.3 s. Other large competing reads included the NFL board at 323.1 s, both Games Without panels at 425.9 s together and public results at 611.4 s even with zero missed result chunks. At 15:21 the previous successful settlement pass was more than an hour old. A current collector alone cannot establish grading or result freshness.

## Forward scope

One private window for upcoming players, non-target quotes and targets per sport, discarded before the first forecast write. The first read uses the physical event traversal with a covering, all-events revision check. In contrast to the board reader this includes withdrawn records so the existing model gates retain all inputs. The forward filter, market eligibility, quote times, forecast ranking and write order remain in place. The window checks the SQLite connection, local writes, external changes, read scope and intervening known times. Any change invalidates reuse. In a transaction the old per-quote metadata lookups remain. Missing covering indexes use the original reader.

The separate publication query reads record IDs in physical order when the store enforces per-identity unique revisions. It takes the same per-batch maximum as the reference. The snapshot winner logic and update checks stay unchanged.

A local NBA-shaped test with 100,200 revisions and 33,400 identities ran all three filters. Ordered offer hashes agreed on all three passes (33,400 / 31,096 / 31,096). Combined read time 6.97 to 2.78 s, approximately 7.05 to 2.99 million SQLite steps. Single process RSS samples 193 to 159 MB. A local current-offer query took 0.50 to 0.22-0.24 s. This fixture measures reads, not end-to-end production latency.

Tests cover a second writer, newer known times, retractions, event changes, out-of-order records, multiple event batches, missing indexes, equal forecast writes and equal repeated confirmations. Set SPORTS_FORWARD_READ_1213=0 to restore both original forward reads. No data migration is necessary.

## Research-only recovery

The first 18-second window used only 8.1 seconds, with zero archive parts pending. If there is no decoder queue, allow the durable cursor to resume inside the same deadline, preserving the original row cap. Any pending part keeps its time. The 18-second limit, memory reserve, 128 MiB cache ceiling, disk floor, exact-revision checks and separate verification of every compressed segment stay unchanged. No new job, schedule or member request is added. SPORTS_PAIR_RECOVERY_1213=0 bypasses this optional cache.

After rollout check both forward stamps, publication time, settlement age, last successful shadow run and price recovery cursor. Check the actual board separately. Continue investigating if any job stays overdue. No claim of probability improvement follows from faster reads.
