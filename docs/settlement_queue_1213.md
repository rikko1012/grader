# Keep live training records ahead of historical reads

On December 13 the running tennis worker reported 21.76 seconds for settlement against a 2-second share of a 20-second pass. Capture got 0 seconds and visited 0 of 274 offers. Soccer spent 12.95 seconds on settlement. The aggregate marks confirmed repeated deferrals. These are stage timings. The historical queries are a reproducible bottleneck. Live query and event timings must be checked separately.

## Changes

* Publish the board and its projection index first. Give prospective capture the next turn, before settlement, compaction, relinking and retrospective review. Its allowance is normally 3 to 6 seconds within the existing cycle. The current slate cursor still advances on partial work. A slow provider read may still overrun its share.
* A prospective learning record can use only reviews already committed when that pass enters capture. An outcome arriving in the review stage of this same pass becomes available on the next pass. No change to the member forecast, held selection, letter boundary, price or settlement policy.
* Keep the two connections independent. A failed capture open cannot silence later review, and a failed review open cannot hide a committed capture count. The status carries the order, per-step times, time to read the settlement queue, queued/visited counts and the quality snapshot status. With an existing database, a pending quality snapshot can retry on the next pass.
* Read the current reviewed-event set directly from the indexes on review forecast ID, forecast ID, and event. An event is still eligible if a review has been removed or missed. Include later-start revisions in the set. Apply the original earliest-start, correction-window and rotation code without alteration. Use the existing narrow event and cohort indexes for the second queue. SQLite rowids live within one statement. No long-lived mapping, added indexes, schema migration or deletion.

## Local comparison

Synthetic 322.59 MB fixture with 45,600 forecasts, 35,500 reviews and 45,600 predictions. Alternate old, revised, revised, old reads on new read-only connections with a 2 MiB SQLite cache. The settlement queue took 0.268 and 0.233 seconds before versus 0.074 and 0.073 seconds after. The separate review queue took 0.089 seconds twice before versus 0.029 seconds twice after. All 50 settlement entries and 100 review entries agreed including order. This measures queue reads only. It does not predict hosted cycle times.

## Verification and rollback

Compare repeated cycles in the owner operations view. Check visits, remaining, expired offers, upstream availability, unlinked offers, evidence coverage, last review, missing or deferred quality snapshots, queue seconds and row counts independently. A repeated sweep can legitimately append nothing when no new offer qualifies. Check the active window again when offers change. Check both sport stores and worker exits. The schedule and provider limits stay fixed.

Set SPORTS_EARLY_CAPTURE_1213=0 to restore the prior order or SPORTS_QUEUE_READ_1213=0 to restore the prior reads. Set both to zero for both behaviors. The existing rotation switch is independent. The original forecast and review tables remain authoritative.
