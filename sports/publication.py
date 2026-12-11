"""Pending -> activation protocol for additive history imports (existing-four handoff, new-seven importer).

Two transactions in the TARGET SQLite file, never one:

  1. STAGE (bulk).  BEGIN IMMEDIATE -> the batch's verified rows are written to a staging table of the target file
     (existing four: history_handoff_staged, one row per packet; new seven: history_import_pending) -> COMMIT.
     Staged rows are durable but PENDING: no reader of the store reads a staging table, so no as-of read (serving,
     research, line_vs_usual, player_context, factors, game_books, store.history) and no current read can see them.
  2. ACTIVATE.  Starts only after the STAGE COMMIT has returned (the staged data is durable). BEGIN IMMEDIATE ->
     production conflict check against the staged rows (production may have moved since staging) -> rows copied into
     the serving tables (provisional stamp) -> LAST STEP: T = activation_stamp(clock()) sampled now, after every check
     and insert, rounded UP to a whole second -> the batch's rows re-stamped to T (canonical known_at / stored_at,
     games ledger imported_at, new-seven import_availability.imported_at), staged rows deleted -> COMMIT.

Timestamps:
  durable data   the STAGE COMMIT (staged_at records the clock just before it; informational only).
  availability   T, the value every as-of reader compares: sampled after the STAGE COMMIT returned AND after all of
                 ACTIVATE's checks and inserts.
  visibility     live readers see the rows from the ACTIVATE COMMIT. T precedes it only by the COMMIT itself (writing
                 the batch's pages); a replay at an instant inside that COMMIT treats the rows as available while the
                 live view did not show them yet. Exact atomic visibility at T is NOT claimed.
  A process stopped after STAGE and before the ACTIVATE COMMIT leaves only staged rows (invisible; an interrupted
  ACTIVATE rolls back); a retry RESUMES activation (the batch is not 'done' until ACTIVATE committed) and samples T
  then. A stalled ACTIVATE COMMIT delays visibility. No margins are added.
  New seven (import_history.py, ns-import-2, 2026-12-11): a third STAMP transaction closes the COMMIT gap there - ACTIVATE
  writes imported_at = UNSTAMPED (after every as-of cutoff), and T is sampled only after the ACTIVATE COMMIT returned,
  under the STAMP transaction's lock. The existing-four path above is unchanged. `fixed` (a caller's now=) is a TEST CLOCK
  used verbatim, never production backdating.
"""
from datetime import datetime, timedelta, timezone


def clock():
    return datetime.now(timezone.utc)


def activation_stamp(t):
    """t rounded UP to a whole second (UTC): never earlier than t."""
    t = t.astimezone(timezone.utc)
    whole = t.replace(microsecond=0)
    return whole if whole == t else whole + timedelta(seconds=1)
