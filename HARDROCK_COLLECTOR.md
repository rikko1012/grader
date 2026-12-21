# Hard Rock GitHub collector

When enabled, GitHub Actions fetches the public feed. In relay mode the sports service
reads the captures. The parser supports verified NFL and NBA full-game player props.
A supported format alone does not imply a working feed. Check for a successful recent
capture and matched, unexpired lines for the league before counting it as available.
The collector requires no PC, proxy, login cookie or location override.

Enable after the tested commit is deployed:

1. Save HARDROCK_COLLECTOR_TOKEN in GitHub Actions secrets. Use an independent random secret also set
   on sports, or HMAC-SHA256 of `hardrock-collector-v1` keyed by sports ADMIN_TOKEN. GitHub never gets
   the admin token. Admin rotation requires refreshing the derived GitHub secret.
2. Sports: SPORTS_HARDROCK_RELAY=1 and SPORTS_HARDROCK=1. Web: SCOUT_BOOK_HARDROCK=1.
3. Dispatch hardrock-collector.yml. Verify upload acknowledgements, books worker writes, canonical
   matches and member prices. Upload success alone is not proof of serving.
4. Clear only Hard Rock's old cooldown/league due time if a previous direct 403 left it backed off,
   and only after a verified upload. Do not mark an empty/failed feed healthy manually.

The schedule requests a run every five minutes; GitHub can delay it. Each run reads at most 40 games,
times out after eight minutes, and never overlaps another collector. Original observation timestamps
survive retries. Endpoint accepts 120-second-old captures (30-second future tolerance); worker accepts
at most ten-minute-old captures. Replaying a capture cannot make its prices fresh.

Uploads are at most 60 KB compressed / 2 MB expanded. A bounded queue and single spool writer keep
request threads out of the database. Worker offsets resume after restart. Spool cap: 192 MB/day;
two UTC dates retained. Pruning touches transport only, never historical quotes or forecasts.

The credential opens only the collector upload/status route, not other admin or member routes.
Compaction preserves all importable prices plus original rung evidence, so alternates cannot become
standard lines. Blocked requests fail the run. Missing odds never become zeroes.

Rollback: SPORTS_HARDROCK=0 on both services and disable the workflow; retain all stored data.
NBA only: SPORTS_HARDROCK_NBA=0 on sports (and web) keeps NFL. NBA leaves the relay status, so the collector
stops paging it, and sports stops accepting or ingesting NBA captures. Default (unset) = NBA on.
