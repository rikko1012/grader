# CoD schedule evidence on December 13

At 18:20 UTC BreakingPoint's match 358267 had a 20:30 start in the preserved feed and the same time on both pick'em apps. The stored forecasts for that fixture still had a 19:00 lock. The 19:43 raw board showed 15 Map 2 rows waiting for a refresh. Of those, 14 retained their exact line revision from the earlier snapshot and one had changed. These observations come from the two inventories, without a direct read of the internal receipt ledger. A later reader has no right to extend the lock on the old receipt.

## Reproducer

Recompute a frozen forecast with the same event, player, market, quote, inputs and model. Change only the paired slot to the verified on-time start. Calling capture again returned duplicate and left the earlier schedule active. The new test feeds the change through the actual shadow job, checks the two append-only receipts and confirms only one new record per transition. During replay of the 18:20 offers and the 17:31 provider snapshot, the fresh full-roster verifier found both rosters on each app. This checks matching, not the historical availability of every receipt.

## Change

The ordinary capture worker can recheck a corrected reciprocal slot before the hourly duplicate cooldown. It requires a single same-game match with eight starters, exact start, same tournament, title, player, opponent, provider event and quote. The source must be observed after the last capture. Both observation and write must precede the old lock. Refusals remain binding and neither rescheduled games after the lock nor inferred lineups qualify. The original calculation is run again and the new decision can cite the earlier receipt in the existing detail field of the append-only key. No change to the forecast module, inputs digest, release policy or old receipts.

Disable with SCOUT_COD_CLOCK_RECHECK_1213=0. Monitor cod_schedule_rechecked, started, joined forecasts and receipt errors. Never backfill a missed pre-lock recommendation.
