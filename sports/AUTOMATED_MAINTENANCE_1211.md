# Automatic maintenance and freshness release contract

Scope: existing NBA, NFL, soccer, tennis, CS2, LoL and Dota plus WNBA, CBB,
CFB, MLB, NHL, Valorant and CoD. This is a release checklist, not a claim
that every sport has already passed. No new member sport is enabled here.

## Changes in this patch

- Every enabled periodic sports scheduler job gets a success-age alert,
  including imports, history, Results and archives. Existing collector alerts
  retain their own rules without duplicate paging. On-demand and disabled jobs
  are excluded. A successful later run clears the stale-success condition.
- New-sport import, history, quote and shadow jobs have bounded failure backoff.
  Existing memory admission, locks, provider pacing and Retry-After remain in force.
- Underdog's five supported new-sport feeds are revisited on a 40-second worker
  cadence rather than 60 seconds. A deterministic paced sweep with worst positive
  jitter revisits every populated feed within 300 seconds. This is not a live
  load guarantee; queue delay and network latency still require observation.
- Empty quote feeds are revisited after five minutes rather than an hour.
  Empty is a valid source response, not an error or fabricated opportunity.
- Admin ops reads bounded provider status files. It separately exposes retry,
  stale/missing/corrupt status and quote-history write failures. A worker's exit
  code 0 cannot hide a provider retry. Original source timestamps are unchanged.

## Required for every sport before declaring it maintained

Record one row per stage: collector -> identity mapping -> source history ->
forecast -> grade policy -> member snapshot -> slip validation -> settlement ->
evaluation/calibration -> archive/backup. Each row needs its owner job,
enable flag, expected cadence, source/output timestamp, last successful commit,
error state, retry rule and tested recovery receipt. Separate source freshness
from file modification time and process success.

Verify with actual failures: provider 429/403, timeout, malformed payload,
missing field, stopped collector, old forecast, interrupted import, duplicate
delivery, worker restart, disk reserve, missing archive and database contention.
Use bounded retries with jitter and provider cooldowns. Resume from durable
checkpoints; never reset a cursor or overwrite historical receipts to recover.
Prioritize current member data over deep backfill inside resource limits.

Historical results do not become invalid merely because the match was old.
Freshness applies to the latest successful synchronization and available new
events. Use source watermarks and coverage gaps, not a rule that all match dates
must be recent. Do not replace unknown stats with zero.

When an upstream source is unavailable, preserve last-good data and its true
timestamp. Remove stale quotes from actionable recommendations and slips;
keep historical research identifiable as such. Never refresh timestamps to
make stale data appear current or relax freshness limits to fill the board.

## Automatic adjustment boundaries

Operational retries, checkpoint continuation, bounded archive verification and
eligible current-snapshot rebuilds can run automatically. Respect kill switches
and idempotency. Do not automatically buy capacity, increase memory indefinitely,
delete source history, change identity matches or invent missing data.

Run model evaluation and calibration automatically against immutable as-shown
forecasts and settled real offers. Promote only through the existing registered
validation and rollback policy for the exact sport/market/period/model cohort.
Do not fit on future information, rewrite past picks, force high probabilities,
or substitute confidence changes for demonstrated projection improvement.

## Claude integration and verification

Merge this patch into the current integration without resetting an unrelated
running CI. Reconcile the small new-sport job-spec edits with the member/archive
builders. Run exact-commit CI and resource checks before release. After release,
observe full capture sweeps, successful import commits, advancing forecast and
settlement watermarks, and clean recovery after a controlled fixture failure.
Check actual member board/card/slip stale exclusions separately from ops alerts.

The member snapshot and source-archive branches remain separately owned.
This patch does not certify their correctness, all-14 coverage, full-year data,
prediction accuracy or perpetual source availability. CS2/LoL/Dota services and
GitHub backfill workflows need the same stage-level evidence in their own paths.
