# Recovering the prices a forecast actually used

This change addresses two different problems. The slip cache was re-reading offers and searching the full league forecast history. Separately, the statistical comparison could only see the most recent prices. Model receipts survive when a price moves out of the active table.

## Slip pool

The reference path and the new path retain the same filters, ordering, limit and no-forecast exclusions. Read the revision and last observation in the same query as the offer. Search forecasts by event with the existing event index. Keep old unchanged revisions, including ties ordered by time and row id. Resolve the latest confirmation in batches with the existing identity checks. The confirmation feature switch still applies. No change to settlement, validation, side, grades, ranking or exposure.

The three recent service runs before this change took 536.8, 517.5 and 520.6 seconds under a 600 second timeout. These are totals for the whole snapshots job. A local lookup benchmark with eight accepted legs and 120,000 unrelated league forecasts measured median 136.09 ms before and 3.43 ms after, with identical decisions. The SQL progress handler saw approximately 1.20 million instructions before and 2,200 after. The production comparison must use fresh jobs completed on the new release.

Set SPORTS_SLIP_READ_1213=0 to use the previous reader and confirmation loop.

## Private evidence

The original owner route returns hot data by default. On the same route, use archive=1 to permit recovery of a missing exact offer id from the separate cache. Include pmf=1 for the probability mass test. Read the report on every page. A partial run is descriptive only. A complete cursor means all selected score pages were visited. It does not guarantee a match, market, verified settlement rules or a final entry price for each one. Keep all refusal counts.

On the standard service with SPORTS_FORECAST enabled, the existing settle-post process reads scorecard positions in reverse and collects the exact target plus the market ids tied to that revision, forecast time and league. It walks new positions on later passes. It never substitutes a later price. Every archived selection must match the index, immutable record id, line number, kind, row count and SHA-256 of the original uncompressed part. Never serve late records. A damaged part stays queued while other parts proceed. A partial cut, checksum failure, missing input, inconsistent identity or unavailable match start cannot earn approval. Superseded decisions are filtered at read time.

No grading tables or archives are altered. The cache is a derived lookup, not another store of past games. It keeps allowlisted offer fields only. The owner evidence API has no archive file or SQL parameters. It cannot schedule work or run a decoder. A synthetic 5,000-offer part took 0.30 seconds in a separate local reader, with peak working set 29.8 MB. The first separate-job design disrupted historic scheduler replays. Recovery now takes no new scheduler slot. After both scorecards finish, allow at most 18 seconds from their remaining budget. Leave 5 seconds and 86 MB in reserve, skip partial runs and respect the existing timeout. The database has a 128 MiB cap. Skip below 3 GB free plus the cache allowance. Watch the job, database size, error count and outstanding part count. Reserve, capacity and integrity errors are identified separately under paired_prices in settle_post_stages. They never fail settlement. Successful reading of unaffected offers can continue. Set SPORTS_PAIR_RECOVERY_1213=0 to stop and bypass the derived index.

## Evaluation

Use python -m scripts.grading_sm_trials INPUT.jsonl.gz NEW.jsonl.gz for the registered feature and PMF experiments. The input consists of owner pages in cursor order, one JSON object per line. Retain the page hash, full cursor interval, observation times, exclusion details and counts. The default uses the last eligible standard quote per market and retains separate special offers. Use --exact for sensitivity to distinct lines. Use python -m scripts.grading_history for the four parallel comparisons. Report distributions separately by model artifact, sport, market, platform and scope.

The fitter sees only results that became available before the held-out day. A feature value must be supplied by that exact saved input. Weather stays untested until a pregame, timestamped weather archive is available. A stored probability, including one used for scoring in the background, is different from a recommendation received by a member. An actual entry return needs the full entry, its price and its settlement. No report here authorizes a model change.
