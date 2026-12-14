# NFL opportunity audit - game-day archive

Owner-only read. A replay previously looked up the canonical event string
in an ESPN-number field. A missing event report in that replay was not
proof of a clean lineup. NFL availability on member pages already uses the
number. This change does not re-grade past decisions.

## Two reads

* The existing forecast-ID endpoint now reads archived event statuses using
  the raw ESPN key. It checks the original scope and scheduled start. A
  game rescheduled in the archive fails closed. Missing, withdrawn or
  truncated data cannot establish anyone played.
* On the same admin model opportunity-evidence path, supply the ESPN game
  number as game, a UTC kickoff in seconds precision ending in Z as start
  and up to 24 comma-separated ESPN numeric player IDs as players. Only
  completed clock windows can be read. The requested time is a boundary,
  never evidence that this was the actual kickoff. Match it independently
  to both the archived scheduled start and the actual event. Supply prior
  teammates from before that cutoff, not participants from the final box.
  Limit changes to this NFL fixture and each subject's prior week with
  at most one carry-in state per scope. A missing scope is unknown. The
  event-specific observations must carry the requested game and start.
  Medical details, free text, vendor bodies and member data are excluded.

Use only changes observed by the decision. A change time is evidence of
one read, not repeated confirmation or the time news was first published.
Order is ascending archive timestamp and insertion order for ties.
Respect removals within a scope, conflicting statuses and changed teams.
Treat a future source clock as ineligible. A past read is not proof the
status is still fresh. For exact training require evidence of a timely
read, roster and identity match, pregame lock and consistent reported
status. Missing data must not be silently coded as an active teammate.
These diagnostic reads neither collect extra pages nor change any grades.

Limits: 0.8 s read budget, 60 ms busy timeout, 128 records examined and
48 changes returned per player, 128 KiB row budget. Split a batch on 413.
Rollback of the timeline only: SPORTS_ROLE_CLOCK_1214=0. Disable both
replay paths with SPORTS_ROLE_REPLAY_1213=0. No migration or data deletion.
