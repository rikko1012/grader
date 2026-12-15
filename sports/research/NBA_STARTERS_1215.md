# NBA starter evidence for A17

Beginning with the December 15, 2026 Eastern slate, the existing pregame news
job can supply a confirmed starter to the frozen nmr-1 minutes model. This
is prospective research. The original model, its coefficients, previously
sealed receipts and the registered protocol remain unchanged.

## Collection

During the final hour before a scheduled game, a run makes at most one
NBA daily slate request. The [NBA file](https://stats.nba.com/js/data/leaders/00_daily_lineups_20261214.json)
is keyed by the scheduled Eastern date. The worker uses one attempt, a 512 KiB
response limit and a 60-second cache. Each hit keeps the original scrape time.
The worker checks the ESPN game's pregame state, home and away teams, Eastern
tip time, NBA status 1 and the actual wall clock. A response completed at or
after tip cannot establish a starter. An early live transition or an explicit
loss of confirmation on a fresh matching game cancels earlier evidence.

The NBA can mark reserves as confirmed. A team qualifies only with five
distinct active, confirmed players holding the five starting positions.
Every player needs an unambiguous full name and team match in the existing
ESPN roster cache. Numeric IDs remain provider-specific. The reader allows
accent and punctuation differences and complete first/last field inversion.
It preserves name suffixes. Ambiguous matches and stale rosters fail closed.
No additional roster request is made.

The job saves positive event snapshots under `nba_starters_v1`. It records
the platform, NBA and ESPN IDs, roster time, NBA player time, HTTP response and
modification times, scrape time and local observation. The provider's naive
player times are interpreted as Eastern, with DST checked against the schedule.
A source clock older than 25 minutes cannot establish a role. Cached reads and
HTTP-only refreshes cannot advance the original observation. A withdrawal
contains no player or availability assertion.

## Projection and review

The reader accepts only a snapshot observed by the forecast cutoff with the
same event, schedule, sides and player. The only addition to model inputs is
`starter=True` for that player. An explicit ESPN role or negative availability
takes precedence. Other players retain their existing fallback. The new
source cannot establish team health, remove an absence, create a live hold,
or make someone a reserve.

Keep the entire enabled input version separate in comparisons, including
forecasts without a confirmed starter. Its candidate version is
`nmr-1:92b96882d1b7c7a5+nba_starters_v1` for the current artifact. The
dependent n8r-1 research version also hashes this complete parent identifier.
Existing first-receipt rules still apply. A late role revision is useful
for coverage and workload checks and does not replace the first forecast.

The job reports `nba_starters` counts. The forward run reports
`shadow_nmr1.nba_starters`, including player-games with evidence and newly
sealed forecasts by platform and stat. Only forecasts that actually used the
starter carry the `nba_starters_v1` flag. Their minutes detail includes
`role.archive_row`, the source clocks and `role.minutes_without_confirmation`
for comparison with `minutes.value`.

To count usage in an interval, run this read-only query on the research database.
Bind the UTC boundaries as whole-second ISO times ending in Z.

```sql
SELECT s.candidate_version, r.platform, r.stat,
       COUNT(*) AS sealed_projections,
       SUM(EXISTS (
         SELECT 1 FROM json_each(r.row_json, '$.flags')
         WHERE value = 'nba_starters_v1'
       )) AS with_official_starter
FROM nmr1_seals AS s
JOIN nmr1_rows AS r ON r.batch_id = s.batch_id
WHERE s.sealed >= ? AND s.sealed < ? AND r.candidate IS NOT NULL
GROUP BY s.candidate_version, r.platform, r.stat
```

Use the corresponding n8r1 tables to check the joint research forecasts.
These counts include revisions. They measure use of the input and do not
establish forecast accuracy.

Set `SPORTS_NBA_STARTERS_1215=0` to disable collection and return to the
original researcher input version. No migration or deletion is required.
An unavailable provider yields the ordinary minutes fallback. Validate access
from the worker and the first real pregame confirmations before claiming
live coverage. Offline identity checks on live or completed games are
ineligible as pregame evidence.
