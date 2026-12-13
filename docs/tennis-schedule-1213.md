# Match times and tennis player history, December 13

The sportsbook can list several matches in a draw at one time. The tournament schedule can have a different start, sometimes on the following day. There are two independent checks.

1. The forecasting and settlement path keeps its original two-hour match window. Lower-tour research cached before a reschedule cannot use a now conflicting start to fit or carry a forecast. The current offer still has the original platform, event, time, line, player and side. An old saved forecast or receipt is never edited.
2. When that join fails but both starts are future, show verified historical scores under **Check start time** only when the player and opponent are unambiguous. Keep these scores separate from the empty forecast fields. No grade, stake, recent-form projection, price-derived estimate, tracking or slip. The maximum difference of 26 hours bounds this secondary search for match history only. No time window has been widened for betting.

For Underdog require a single matching draw at the listed level and tournament. Verify both participant names or existing per-player aliases on the same fixture and provider IDs. For a tourless PrizePicks offer require another app with matching player, opponent and a verified match time and tournament. Suppress ambiguous, already started, unverified and unsupported rows. Full matches and first sets use separate series. All results use the existing participation, finality, duplicate and known-at checks. Recheck current binding and both times on the member board. Empty or expired supplemental data returns to the ordinary unlinked state. The supplemental read has a sub-budget inside the existing worker deadline and is removed first if the wire file would overflow.

## Speed

The previous hot query cost 5.86 seconds across 620 historical game lookups in one local instrumented replay. When a single event source is proven, the worker can seek through the existing index by source and key, keeping the same cutoff, late predicate and revision order. Check the read connection's generation before and after. Fall back for a changed or mixed database. No indexes, schema migrations, or archive changes. Reuse the complete player stat page across lookups in the same store revision, cutoff and athlete, as on soccer. Keep the independent query for any page reaching the 2,000-row limit.

Compared 2,064 historical lookups on 82 soccer and four tennis stores including pre-availability and actual observation cutoffs. All equaled the old lookup. Also tested a second provider arriving while the first reader remained open.

## Fixed inputs, different schedules

On the same local archives with 203 verified segments and two separate December 13 feed and fixture captures, the results were as follows.

| Offers from both apps | Regular | Player histories before | Extra histories | Additional past results | Exact forecast outputs unchanged | Local time before / after |
| --- | --- | --- | --- | --- | --- | --- |
| 250 | 190 | 129 | 46 | 498 | 132 of 132 | 5.16 s / 1.40 s |
| 253 | 190 | 80 | 89 | 741 | 82 of 82 | 4.40 s / 1.22 s |

These are local research replays with fixed schedules and a historical database snapshot. Data was frozen independently for each replay. Suppressing the additional display-only field left every existing research entry equal, including empty ones. Production timing and data availability vary. No accuracy claim follows from these tests.

## Rollback

Set SPORTS_TENNIS_SCHEDULE_HISTORY_1213=0 on sports and SCOUT_TENNIS_SCHEDULE_HISTORY_1213=0 on web to turn off the new history treatment. SPORTS_TENNIS_PAGE_READ_1213=0 disables tennis page sharing. SPORTS_EVENT_SEEK_1213=0 restores the old event lookup on both sports. Observe member_unlinked, member_missing, deferred_by_time and schedule_history separately. Supplemental series remain explicitly unlinked for forecasting.

## Review of the three schedule exclusions

14 additions in three locations keep the 2-hour rule in force at fit, timeout carry
and display. A cached schedule-only record with no match identity cannot restore
an earlier grade even if a refresh has no time left. A zero-budget test reproduced
that carry with a synthetic old Lean before the final correction.

The original production file has Git blob ee0b11cc6095209462b0c606bc99f5b9d7a292d1.
The reviewed version is b1865f73eb3ddcbd47cf9b880f2668e0f25f13d9. In addition to
pinning the reviewed version, a separate test reconstructs and verifies the old
file, checks the exact new guards and helper, and tests failure on two changes.

At each saved cutoff, the old and proposed make_forecast received the same facts
and the same offer. Counts below include repeat observations of offers across
refreshes. They measure behavior preservation only. They are not a settled or
independent model test.

| Dec 13 cutoff UTC | sport | byte-identical results | same refusal | newly withheld |
|---|---|---:|---:|---:|
|17:45:45|soccer|794|5|0|
|17:40:21|tennis|144|106|0|
|18:01:02|soccer|792|8|0|
|17:58:59|tennis|142|108|0|
|18:10:48|soccer|792|8|0|
|18:13:19|tennis|85|167|1|
|18:38:57|soccer|683|18|0|
|18:39:15|tennis|100|146|0|

The one exclusion was an Underdog Feistel vs Minnen full-match sets-won
replay, December 14 09:00Z against December 15 09:00Z in the event record.
The base function computed an A+ under local configuration. This is not evidence
that a member saw that grade. No member receipt or result was rewritten.
