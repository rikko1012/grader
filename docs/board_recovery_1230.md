# Checking a busy board and missing NHL histories

The website and the sports worker have separate lifetimes. Record both versions and
the time of the last restart. Compare differences between samples on the same process.
The counters restart with the process.

## What the member saw

* The timing report counts all server errors. Its recent list is a rolling window.
  Count repeated errors at the same time separately and avoid counting the same
  window twice.
* For board responses, check `start.handoff.board_retries` in the owner audit. It
  groups actual requests to try again by sport and cause. The companion
  `board_waiting_for` shows which part was running when the response went out.
  A timeout in the first wait can still succeed when a verified result was already
  published. A request that joins an existing repair can also time out.
* On NBA and NFL, compare `boards_ready.panels`, `panel_stops`, `hold_stops`,
  `early_pulls`, and `superseded`. The first two stop counters refer to work
  abandoned during grading. They are not counts of failed member requests.
  A withdrawal retires the old board even when another offer used the removed one
  as a source. A joined reader can end the optional renewal wait when the current
  inventory confirms a removal and all relevant deadlines have enough room.
* Record failures on team odds and market comparisons separately. For comparisons,
  verify the offer, its generation, the document time, the delivery timestamp and
  the earliest event or price cutoff. A newer response from another route must
  never make an expired quote usable again.

## Checking hockey

Record a full hour after both services are ready. Preserve unsuccessful first
attempts and count recoveries on retry separately. For each platform and period
track the offer count, provider-only player IDs and the number of rows with no
recent results. A provider ID alone does not prove a missing history. Compare
unchanged offer IDs, revisions, stat, period and line before calling a loss a
regression. Separate offers added or repriced during the window.

The first-period completion path on a medium PrizePicks board uses only verified
facts already open in the worker. Several stats on one skater may share a turn.
Each offer still needs its own validation. Existing rows, locks and byte limits
retain priority. The ordinary cutoff may leave up to 450 ms for checks and another
100 ms for sealing, within the existing worker allowance. The worker can still stop
early. A missing or inconsistent source stays empty. A retained proof expires at
its original deadline, at most 300 seconds from issue.

When all estimates fit alongside their prices and the initial pass still has
at least one second left, the normal finish can decline. A first-period check can
then take the same spare window at the actual cutoff if at least three quarters
of all keys were ready. The two windows never stack.

For a targeted rollback, `SPORTS_NHL_PP_ROOMY_1230=0` removes that last check.
`SPORTS_NHL_PP_PERIOD_FRAMES_1230=0` restores individual
turns. `SPORTS_NHL_PP_MIDDLE_1230=0` disables the additional middle-size finish.
The web service must understand the worker's evidence before the new worker
publishes. For an incompatible rollback restore the worker first. Check a changed
line, a source lock, an expired proof and a verified unchanged offer afterward.

## Regression evidence

The focused checks include `test_nhl_pp_middle_1230.py`,
`test_nhl_full_1230.py`, `test_hot_board_withdrawal_1230.py`,
`test_board_stage_1230.py`, `test_board_interrupt_price_1230.py`,
`test_market_receipt_1230.py`, and `test_grade_references_1230.py`.
For grading changes, compare complete board bytes at the same captured clock, both
as saved and after rebuilding grades. Keep prices, holds and stake policy constant.
Use aggregate results only in shared diagnostics.
