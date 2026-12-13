# Player history queue on December 13

The NBA and NFL game log job waited over an hour while competing for slots and the canonical/cache locks. At 19:39 UTC its last three completed runs had taken 211–259 seconds. It first rebuilt the entire live offer list twice to obtain two lists of unique players. The rotations themselves require no odds or grades.

Read the same event IDs and as-of time, enumerate the player/row index by physical row, then test a batch of candidates at once. Each open candidate must be the last on-time revision at that cutoff, including remaps off slate and withdrawals. A newer conflicting source key from another provider cannot cancel it. Fetch until every player has an open offer or exhausts the candidates. Keep the caller's transaction. Preserve existing game log priority, worker memory limits, cancellation budget, query backoff, cache rotation, member data and release rules.

## Local measurements

Three interleaved trials per path on the same synthetic SQLite files using a fresh SQLite page cache between trials. File system cache may be warm. Times cover only selecting the identities.

| Revisions | Identities | Players with open offers | Old median | New median |
| --- | --- | --- | --- | --- |
| 48,000 | 12,000 | 456 | 1.428s | 0.249s |
| 100,200 | 33,400 | 1 | 3.761s | 0.287s |

The second sample stresses repeated offers for one player. Neither timing predicts production speed. An isolated change to use a different index for member board reads regressed the larger fixture and was discarded. Queue delays also depend on other jobs. Check successful history completion, its age, board refreshes, and source rates after deploying. Set SPORTS_HISTORY_IDS_1213=0 to restore the previous reader. The old path runs automatically without the required indexes.
