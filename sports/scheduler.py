"""Worker-side job scheduler for the sports service (Render Starter: 512 MB RAM, 0.5 CPU - owner 2026-10-24).

Every background job is a CHILD process of the service (never a request thread). One supervisor thread admits jobs
through a MEMORY-RESERVATION QUEUE:

  * each job declares a cap (MB, measured peak x margin - sports/RUNBOOK.md "Starter memory budget");
  * a job starts only when  sum(caps of running children) + its cap <= SPORTS_CHILD_BUDGET_MB  (default 290);
  * at most ONE heavy job runs at a time ("heavy" = anything but the light slip / assistant jobs);
  * an "exclusive" job (model fit / forecast, lab training) waits until NOTHING else runs and blocks every other start
    while it runs - so ingestion is paused during training;
  * a member-facing job overdue past urgent_after_s goes first and later jobs may not take its slot (2026-10-31);
  * priority with AGING (effective priority = prio - overdue / SPORTS_JOB_AGING_S, default 120 s per level), so a
    job that keeps losing the slot moves up; a job blocked only by the heavy slot / budget lets later jobs that fit
    start (backfill), but a waiting EXCLUSIVE job holds every later start back until it gets the whole budget;
  * bounded waits (stall 2026-11-09): LIGHT jobs run beside a waiting or running exclusive job whenever the
    reservation total still holds the exclusive job (an exclusive job never waits for them); an exclusive job that has
    waited SPORTS_JOB_EXCL_DRAIN_S (600) stops every other non-light start, urgent ones included, so the system drains
    and it starts - except a heavy job whose recent runs all ended within the time the running ones still need (a
    board build beside a collector), which finishes first and so never delays it; any other job overdue past
    SPORTS_JOB_STARVE_S (3600) counts as urgent, so a saturated pair of heavy slots cannot starve settle / history /
    player-context - the archive after its own starve_after_s (1,800 s, heavy-1118); a job may yield to another
    (settle-post -> settle);
  * a watchdog samples each child's RSS every 0.25 s; above its cap the child is killed (SIGKILL), counted
    (`over_cap`) and retried later with backoff - the service process itself is never the one that runs out;
  * children run at low OS priority (nice 10 / BELOW_NORMAL) so member requests keep the CPU, and on Linux mark
    themselves first in line for the kernel OOM killer (oom_score_adj 900) - the service keeps its default;
  * single-threaded native math (OPENBLAS / OMP / MKL = 1) and MALLOC_ARENA_MAX=2 in every child.

The assistant runner is ON DEMAND: `python -m sports.assistant.runner --once` starts when a question is queued in
assistant.db (checked every 2 s) and exits when the queue is empty - no idle resident process.

Cadence / cap / budget of every job are environment-overridable: SPORTS_JOB_<NAME>_EVERY_S, SPORTS_JOB_<NAME>_CAP_MB
(NAME = job name upper-cased, '-' -> '_'), SPORTS_CHILD_BUDGET_MB. Flags are read at service start.

Collector lane (r9-1204, SPORTS_COLLECTOR_LANE, DEFAULT ON since sched-1204 - shipped off, telemetry first; "0" turns it
off, read when the Scheduler is built):
  * sched-1204 flip: the live telemetry R9 asked for confirmed the attribution - 2026-12-04 15:35-16:58Z (aada4683,
    lane off, 4,954 s) soccer-quotes was deferred excl_hold 687 / drain 2,782 / budget 1,193 ticks (the gates below and
    nothing else), late_max 97 s. Replayed on the live 2026-12-04 table with yield aging on (6 h, 6 seeds) the lane keeps
    soccer-quotes' longest gap <= 51 s (off: 4.6-5.7 min) and every R9 bound holds (test_collector_lane_1204: model-forward
    longest wait / lateness, tennis-quotes' gap, declared total <= 1,200 + 144 MB). NOT shown by any replay: the
    PrizePicks 429 rate at on-time level 2 (R9 section 3 "Risks": up to 1 request per 45 s = the whole fitted IP bucket;
    the AIMD level, shared holds and 1-h ceiling still govern requests). Watch pp_429.* / coverage.halvings after deploy;
    rollback SPORTS_COLLECTOR_LANE=0;
  * live 2026-12-04 09:40-10:07Z the soccer-quotes collector (cap 144 MB, measured <= 61.2 MB, runs 2-11 s) waited in
    13 sampled ticks - 1 plain-budget block and 12 behind a waiting model-forward (850 MB) - and ran 92-148 s apart
    instead of every 45 s, which cut PrizePicks soccer keep-alive capacity 4 -> 2 -> 1 at level 2
    (cs2_scout_ops/logs/r9_1204/R9_FINDINGS.md section 1B);
  * with the lane ON, a job whose spec says lane=True (soccer and eligible expansion quotes, one at a time) is
    admitted on its own path: when due it starts iff no other lane child runs, no running job holds one of its locks and
    the scheduler is not stopping (stop_ev, or the service draining for a restart). The child budget, the exclusive hold /
    drain, held / _may_pass and yields do not apply to it;
  * its DECLARED cap is invisible to every other job's admission: left out of reserved() (so _fits / the budget sum of
    every other job, the exclusive job's own fit and "alone" check, and peak_reserved_mb) and of the "beside" sum of the
    exclusive-hold check. A lane child is never in _blocking / _left_s (it is LIGHT, so "beside"). It is invisible to
    MEMORY arithmetic only: a serial_group job is never a lane job, and a lane child's locks still gate the lane;
  * WHAT IS GUARANTEED, stated exactly (review 2026-12-04):
      - PER STATE: for any given set of running children and queue, every other job's decision (model-forward's
        included) with the lane ON equals its decision with the lane OFF and the lane child not running;
      - OVER A TIMELINE: the other jobs run exactly as if the lane jobs were not in the job table at all (replay-tested;
        its jitter has its own generator, LANE_RANDOM). That is NOT the flag-off timeline: with the lane off soccer's
        144 MB holds other jobs back, so once it is invisible individual starts move both ways. In the 6 h live replay
        model-forward's starts moved -124..+559 s jitter-free, and its longest wait over seeds 1118 / 2-8 / 0 went
        889-1285 s off vs 877-1394 s on (mean ~1075 vs ~1064 s: mixed in sign, no consistent direction); tennis-quotes'
        longest gap 257-364 s off vs 258-451 s on. test_collector_lane_1204 bounds these distributions (it does not
        claim identity), and settle-post's first start after a deploy flips between ~40 and ~80 min on some seeds in
        all three worlds (flag off, soccer absent, lane on);
      - the declared total stays <= child budget + the lane caps (1,200 + 144 MB): stats.peak_declared_mb;
  * everything else is unchanged for the lane child: it stays in self.running, so its RSS counts in the children's total
    (peak_children_rss_mb), it is killed over its cap and at its timeout, it gets the same fail_wait / fail_wait_max_s
    back-off, jitter and 30 s minimum interval, and never runs twice at once (due() skips a running job). There is no
    measured-memory (cgroup / RSS) emergency path in this scheduler besides that per-child cap kill; the service's own
    RSS watchdog (service.py rss_over_max) drains the whole process, and the lane does not start while it drains;
  * model-forward's exclusivity is about MEMORY and the canonical store: model-forward writes canonical.db
    (store.opened, forecast_keys), model/fwd/history.db and model/api/*.json; soccer-quotes writes only under
    expansion/soccer (quotes.db, board.json, its archive) and expansion/request-holds.db (the PrizePicks holds shared
    with tennis), and reads only the expansion competition stores (expansion_research, read-only). No shared sqlite
    file, lock or output file. CPU: both are nice-10 children, and soccer-quotes is LIGHT, so it already runs beside a
    running model-forward whenever the budget allowed it - the lane adds no new co-run pair.
  * rollback: SPORTS_COLLECTOR_LANE "0" = admission byte-identical to before (sports/tests/
    test_collector_lane_1204.py). The telemetry below is always on and never changes a decision.

Starvation fixes (sched-1204, each read when the Scheduler is built; rollback = the flag "0"):
  * yield aging - SPORTS_SCHED_YIELD_AGING, DEFAULT ON (SPORTS_JOB_YIELD_MAX_S, 600 s; 0 = plain yield). Live
    2026-12-04 16:58Z (aada4683, uptime 4,954 s): model-report 0 starts in 82 min, deferred ONLY by 'yield' (19,516
    ticks); at uptime 9,614 s: 1 start, late_max 6,439 s, 'yield' 25,282 - it yields to settle / settle-post /
    history, which sat queued themselves, so the yield never ended. Now a yield expires once the yielding job AND the
    due job it yields to have both waited yield_max_s: that job is held by something else (a slot, a lock, the
    drain), and yielding to it only starved the yielder. A job that just fell due still goes first. Two guards (review
    2026-12-04) keep the aged turn out of member-facing time: (1) a yielder whose longest recent run exceeds
    yield_max_s keeps the plain yield; (2) an aged yield never starts while a member-facing job (urgent_after_s) that
    the yielder yields to or shares a store lock with is due or falls due within the yielder's expected run (longest
    recent run; its timeout before the first). So settle-post still never takes model-daily while settle is due, and
    settle waits at most for a settle-post / model-report run that started before it fell due - as with the flag off.
    Replay (sports/tests/test_sched_starvation_1204.py; sched_sim.LIVE_1204_RUN_S longest / _TYPICAL_RUN_S median
    recent runs, 6 h, collector lane ON, 12 seeds 1118 / 2-12): model-report 6 -> 24 starts on the longest-run table
    (0-2 -> exactly 2 per seed: about every 3 h, NOT hourly; longest gap mean 311 -> 180 min), 25 -> 28 on the typical
    one. Every other job within +5 min of flag OFF (mean over seeds of worst lateness and of longest gap; settle 35.6
    -> 36.2 / 50.6 -> 51.1 min) except settle-post, whose model-daily turns model-report now shares (longest gap 107.1
    -> 109.9 min over 12 seeds, 103.1 -> 109.6 over the test's 6; the test bounds it at +10). settle-post gains nothing:
    it waits behind settle on model-daily - capacity, see below. Stress (settle-post 660 s, model-report 900 s):
    identical to flag OFF. Not changed: the first 83 min after a deploy (model-report 0 starts either way - both jobs
    must first wait 600 s, then settle's turns come first). Without the guards (the first sched-1204 rule) the replay
    gave settle-post +13-28 starts but settle +5-7 min mean worst lateness, at the stress run times settle 51.0 -> 64.8
    min worst and the board builds ~+10 min longest gap, and the NFL board +5.5 min on the longest-run table: that time
    came from member-facing work. Confirmed once on fresh seeds 13-24 (not used to choose the rule): model-report 2 per
    seed, settle within 0.4 min, settle-post longest gap +1.5 / +6.1 min (longest / typical table); one more job over
    +5 min there - grades-daily on the longest-run table (mean worst lateness 31.3 -> 39.9, longest gap 60.9 -> 70.3
    min; on seeds 1118 / 2-12 +0.8 / +0.2). On Starter settle has no urgent_after_s, so guard (2) does not cover it there
    (production runs Standard). With every new flag "0" the replay's starts are identical to aada4683's
    scheduler (both run tables, seeds 1118 / 2 / 3, lane on and off).
  * Evaluated on the same replay (seeds 1118 / 2 / 3) and NOT shipped: an exclusive guard (a run longer than 300 /
    600 s does not start while model-forward is due or falls due before it ends) - model-forward worst lateness 29.8 ->
    35.9 min, board-build longest gaps 28-31 -> 47-56 min: the held long jobs went 'starved' and then took the urgent
    turns; a shorter drain (SPORTS_JOB_EXCL_DRAIN_S 120 / 300, an env already) - model-forward 27.7 -> 21 min mean
    lateness but board builds' longest gap 28-31 -> 41-43 min and ingest-nba 47 -> 62 min: a trade, not a fix;
    right-sized declared caps - 'budget' is not a top gate of any starved heavy job (heavy_slot / drain / held are).
  * Capacity (why the heavy jobs still wait - no ordering rule tried here changed it ON THIS REPLAY): at live cadence and the 2026-12-04 run
    times the heavy jobs ask for 4.7-5.9 heavy slots (board builds every 60 s alone ~2.0; the rest 2.7-3.9) against 2
    slots minus model-forward's exclusive ~20% (353-370 s per 1,800 s) = ~1.6; the "canonical" store lock alone is asked
    for 1.2-1.4x its time (settle 523-632 s per 900 s = 58-70% of it, + ingest-nba / -nfl / history / Kalshi / archive).
    Replayed, heavy slots are busy ~94% of the non-exclusive time (the replay is optimistic: it shows 'drain' for 18-29%
    of the first 83 min for ui-snapshots-nba / ingest-nba, live showed 34-36%). So member-urgent jobs (board builds, settle, ingest)
    go first and every other heavy job waits for the 1-h starve rule. What would change it is capacity, not order: a
    third heavy slot (SPORTS_MAX_HEAVY=3, env: replay settle-post 0.7 -> 1.7 starts/h, sheets / prebuilt / ingest-nba
    better - but on 1 CPU run times would stretch, which the replay cannot show), shorter settle runs, results-public /
    archive-verify ending before their 900 / 1,800 s kills (today each run is wasted slot time).

Telemetry (always on, additive, r9-1204): per job deferred_by {gate: ticks} - once per tick while the job is due and not
started, keyed by the gate that held it (DEFER_GATES) - late_s (last start minus its scheduled start) and late_max_s
(since process start); stats.lane_reserved_mb, stats.peak_declared_mb (peak of reserved() + lane_reserved(); equals
peak_reserved_mb with the lane off) and stats.collector_lane. All in state() -> /api/sports/admin/ops.
"""
from __future__ import annotations
from pathlib import Path

import functools
import os
import random
import sqlite3
import subprocess
import sys
import threading
import time

from . import flags

LIGHT, HEAVY, EXCLUSIVE = "light", "heavy", "exclusive"
TICK_S = 0.25
RECENT_RUNS = 3                                     # run times kept per job for the drain fill-in (review 2026-11-09)
_LOCK = threading.Lock()
JOBS = {}                     # name -> state (ops / alerts / tests)
STATS = {"started": 0, "over_cap_kills": 0, "timeouts": 0, "deferred_ticks": 0, "peak_reserved_mb": 0,
         "peak_children_rss_mb": 0.0, "recent_timeouts": [],
         "lane_reserved_mb": 0, "collector_lane": 0,     # r9-1204 (additive): lane caps running now; 1 = lane on
         "peak_declared_mb": 0}     # r9-1204 (additive): peak of reserved() + lane_reserved() (= peak_reserved_mb when off)
# r9-1204: why a due job did not start on a tick (JOBS[name]["deferred_by"]). The names follow the gates in tick() / _fits:
#   yield              _yield_blocked: a job in its yields_to is due (settle-post -> settle)
#   excl_hold          behind an exclusive job that is waiting (sorted ahead and did not fit), before its drain
#   drain              behind an exclusive job that has waited SPORTS_JOB_EXCL_DRAIN_S (_draining)
#   held               an urgent job waits for a slot and this one may not pass it (_may_pass)
#   serial_group       a job of its serial_group runs
#   exclusive_running  an exclusive job runs and this job may not run beside it
#   excl_waits         (an exclusive job) other non-beside jobs still run
#   heavy_slot         every heavy slot is taken (max_heavy)
#   lock               a heavy job it may not pair with runs (shared store lock / same league / no locks declared)
#   budget             reserved caps + its cap > the child budget
#   lane_busy, stopping  (lane jobs only) another lane child runs / a running job holds its lock; the scheduler stops
#   handoff            (sched-sweep-1212) it would take a store lock the hand-off target waits for (_handoff_holds)
#   core_first         (sched-boot-1220, flag off by default) the archive waits for owed collector reads (_core_owed)
#   kalshi_turn        (sched-boot-1220, flag off by default) an exclusive job that could start lets Kalshi read first
DEFER_GATES = ("yield", "excl_hold", "drain", "held", "serial_group", "exclusive_running", "excl_waits", "heavy_slot",
               "lock", "budget", "lane_busy", "stopping", "handoff", "core_first", "kalshi_turn")


LANE_RANDOM = random.Random()  # r9-1204: the lane jobs' jitter (seeded from the OS, never from the shared generator)


def collector_lane_on(env=None):
    """SPORTS_COLLECTOR_LANE (r9-1204; DEFAULT ON since sched-1204): lane=True jobs run on the collector
    lane; "0" / "false" / "no" / "off" = the normal admission path (rollback)."""
    v = ((os.environ if env is None else env).get("SPORTS_COLLECTOR_LANE") or "").strip().lower()
    return v not in ("0", "false", "no", "off")


def _flag_on(name, default, env=None):
    """An on/off env flag: "1"/"true"/"yes"/"on" = on, "0"/"false"/"no"/"off" = off, unset / anything else = default."""
    v = ((os.environ if env is None else env).get(name) or "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    return default


def yield_aging_on(env=None):
    """SPORTS_SCHED_YIELD_AGING (sched-1204, default ON): a yield expires once the yielding job AND the due job it
    yields to have both waited SPORTS_JOB_YIELD_MAX_S. "0" = the plain yield as before."""
    return _flag_on("SPORTS_SCHED_YIELD_AGING", True, env)


# sched-launch-1210 (SPORTS_SCHED_LAUNCH_1210, DEFAULT ON; "0" = the scheduler exactly as before, replay-tested against
# 0262f17f). Live 2026-12-10 23:00Z - 2026-12-11 00:50Z (0262f17f, sports admin/ops): ingest-nba / ingest-nfl sat queued
# 14-50 min (deferred held 4,220 / exclusive_running 2,651 / heavy_slot 1,715 / drain 777 ticks) behind model-forward
# (EXCLUSIVE, 843 / 896 / 900 s runs), archive-verify (canonical lock, 1,683-1,751 s), results-ledger / results-public,
# prebuilt and the board builds; PrizePicks / Underdog source reads went 45-70 min old and ui-snapshots-nba hit its 420 s
# timeout (418 s builds). With the flag on:
#   * every job's timeout is env-overridable (SPORTS_JOB_<NAME>_TIMEOUT_S - with either flag, unset = unchanged) and the
#     NBA and NFL builds on Standard have a 600 s default timeout (NFL twice exhausted 420 on Dec 13);
#   * the pick'em collectors (ingest-<lg>, two heavy slots only) take no heavy slot (slotless: the child budget still
#     holds them; declared cap LAUNCH_COLLECTOR_CAP_MB 320 MB against live peaks 167-229 MB), may run beside their own
#     league's board build (pair_same_league: the build reads the store, as it already does beside Kalshi / books /
#     history writes), are member-urgent LAUNCH_URGENT_S after falling due (prio 1) and are never held behind a
#     maintenance job (_may_pass). They do NOT run beside a running model-forward: 850 + 320 leaves no room for the light
#     jobs and it did not shorten the NBA board's age. While a slotless job is starting or running, a heavy start leaves
#     LIGHT_RESERVE_MB (120) beside the non-light caps for the light jobs (without it: lights waited 5.6-6.8 min);
#   * a board build that owes members a fresh pick'em read (its collector ended OK after the build's last start) and
#     whose last good build ended LAUNCH_BUILD_TURN_S (600 s) ago is urgent and sorts ahead of every other urgent job
#     (_build_owed);
#   * a collector or board build that has waited LAUNCH_HOLD_MAX_S (300 s) behind a waiting exclusive job (excl_hold /
#     drain) starts once it fits - once per job per exclusive wait, so model-forward waits for at most one run of each;
#   * archive-verify keeps only its "archive" lock: it reads the store (WAL) and stamps verified_at in ONE short UPDATE
#     at the end (30 s busy timeout), so it no longer holds the collectors' "canonical" lock for ~28 min;
#   * prebuilt (only reader the /sports slips page, SPORTS_UI off; ops hits 0 / misses 0) loses its member urgency
#     (prio 5): it held a heavy slot 332-450 s of every 600 s ahead of the boards (without this: NBA board 48-54 min).
# Replays (sports/tests/test_sched_launch_1210.py, tonight's run times sched_sim.LIVE_1211_RUN_S, 6 seeds), OFF -> ON:
# NBA board age from its last build's finish 88-90 -> 27-29 min; collectors 8-9 -> 21-25 starts / 6 h, longest gap
# 82-89 -> 35-48 min. COSTS: settle 6-7 -> 4-5 starts (longest gap 86 -> 106-113 min: it shares canonical with the
# collectors); model-forward 8 -> 6-7 starts; on the Nov 9 / Nov 18 replays model-forward waits up to one bounded pass
# longer and archive / settle-post start later after a deploy (archive <= 51, settle-post <= 101 min; see the pins).
# NOT reached: a collector every ~5 min - both share the canonical lock with settle / history / Kalshi / archive, and
# neither a collector nor the NBA build (640 + 850 > 1,200) fits beside model-forward, so its 900 s run is a floor.
# Not shown by any replay: CPU - a third child (a collector beside two heavy jobs) stretches run times on 1 CPU.
LAUNCH_COLLECTOR_CAP_MB = 320
LAUNCH_URGENT_S = 60.0
LAUNCH_HOLD_MAX_S = 300.0
LAUNCH_NBA_BUILD_TIMEOUT_S = 600
LAUNCH_NFL_BUILD_TIMEOUT_S = 600
LAUNCH_BUILD_TURN_S = 600.0


def launch_1210_on(env=None):
    """SPORTS_SCHED_LAUNCH_1210 (sched-launch-1210, default ON): "0" / "off" = the scheduler exactly as before."""
    return _flag_on("SPORTS_SCHED_LAUNCH_1210", True, env)


# hist-starve-1211 (SPORTS_SCHED_STARVE_CARRY, DEFAULT ON; "0" = the scheduler exactly as before). Live 2026-12-11
# 11:35-12:41Z (7fbf0be6 -> 2c91f192, sports admin/ops): the NBA / NFL `history` job (heavy, prio 6, 49-58 s runs, every
# 900 s) sat queued 66 min with 0 starts - deferred held 6,473 / excl_hold 2,351 / drain 1,270 / exclusive_running 1,132
# / heavy_slot 994 / lock 356 ticks - while archive-verify (1,732 s) and results-ledger (1,338-1,500 s) held the heavy
# slots, model-forward drained / ran twice and the board builds / collectors took every free turn. A non-urgent heavy job
# there starts only through the 1-h starve rule (SPORTS_JOB_STARVE_S) plus its turn among the urgent jobs (replayed:
# 70-90 min after it falls due with no restart), and that rule's clock was the job's next_start - in memory, reset to
# boot + a few seconds by every deploy. That process lived 68 min (11:34:51 -> 12:43:30Z): the rule would have matured
# at ~60 min and the deploy cut the turn, so the next process began a fresh hour (live it then won a turn at uptime ~700 s,
# ~12:55Z - ~80 min after history first queued). Restart gaps since 00:07Z: 77, 99,
# 253, 56, 72, 2, 51, 77, 69 min. Replayed (sports/tests/test_sched_hist_starve_1211.py, today's longest recent runs, 4 h,
# seeds 1118 / 2 / 3): deploys every 30 / 40 / 45 min -> history, grades-daily and model-report 0 starts on 2c91f192;
# the incident's single deploy at 68 min -> history's first start 147-156 min after it fell due (6 seeds; a worst case
# on the modelled table - live a turn came sooner, above).
# With the flag on, a QUEUED WAIT SURVIVES A RESTART:
#   * the starve anchor of a due, not running, non-exclusive interval job (the scheduled start it has waited since) is
#     written to DATA_DIR/scheduler_due.json (beside scheduler_runs.json) once it is CARRY_MIN_S overdue, at most every
#     CARRY_SAVE_S when it changed, and at shutdown (terminate_all, before the children are stopped);
#   * a new process reads it back and the starve rule - and a starved job's place among the urgent ones - counts from
#     that anchor instead of the boot. Only the starve rule reads it: next_start, the member urgency, the priority aging
#     of a job that is not starved, the exclusive drain (model-forward is never carried) and the yields are unchanged.
#     The anchor ends at the job's first start;
#   * a missing / unreadable / non-object file, a value that is not a finite number, one in the future or older than
#     CARRY_MAX_AGE_S, an unknown, disabled, exclusive or lane job is ignored: that wait starts at boot, as before.
# Same replay, flag on: history first start 47-98 min and 2-4 starts per 4 h across the deploys; the incident 76-78 min;
# grades-daily / model-report / player-context run again. Member-facing longest gaps: board builds <= 30 min, collectors
# <= 28, settle <= 79, model-forward <= 83 (30-min deploys; 40-45 min: settle / model-forward <= 51). On 2c91f192 the
# same deploys gave settle / model-forward ~30 min - the turns the reset maintenance jobs never took; without deploys
# this table gives settle 45-65, model-forward 59-65 either way.
# Replayed and NOT shipped: (1) keeping the anchor of a run a restart cuts short - every long starved job (results-ledger
# 1,500 s, archive-verify 1,732 s, grades-daily) then restarts first at every boot and is cut again: settle / model-forward
# longest gap 117-152 min at 30-min deploys; (2) a short starved job first among the urgent ones - ~15 min earlier first
# start, but the NFL board's longest gap +5-9 min on 4 of 5 seeds and 6 existing replay pins broken.
# Re-replayed on the PR211 table (45df96bf: incremental results-ledger, archive-verify --fresh-for-s; WARM = verify 10 s /
# ledger 120 s, COLD = verify 1,732 s at every boot / ledger 1,200 s every run), deploys every 30 / 40 / 45 min, 3 seeds,
# 45df96bf -> this: history first start never / 37-44 min -> 37-88 (warm), never -> 47-98 (cold); settle longest gap
# 30-46 -> 42-56 (warm) / 41-75 (cold), model-forward 30-46 -> 36-50 / 45-65, board builds <= 23 -> <= 27 / <= 35,
# collectors <= 25 -> <= 36 / <= 35. Incident (one deploy at 68 min), cold: 147-157 -> 76.5-78 min; warm: 37-44 both.
# The Scheduler only uses the file when given a runs_path (the service); the replays in sched_sim pass none, and inside
# one process the anchor is never read - so every existing replay is unchanged with the flag on (pinned against
# 2c91f192). NOT changed: capacity - without restarts history still runs only through the starve rule (about every
# 70-100 min against its 900 s cadence).
CARRY_MIN_S = 300.0
CARRY_SAVE_S = 30.0
CARRY_MAX_AGE_S = 86400.0
DUE_FILE = "scheduler_due.json"


def starve_carry_on(env=None):
    """SPORTS_SCHED_STARVE_CARRY (hist-starve-1211, default ON): "0" / "off" = the scheduler exactly as before."""
    return _flag_on("SPORTS_SCHED_STARVE_CARRY", True, env)


# sched-sweep-1212 (production bug sweep 2026-12-12, sports admin/ops 15:35-15:46Z on f08a9ae3; each part behind its own
# flag, "0" = the scheduler exactly as before - replay-pinned in sports/tests/test_sched_sweep_1212.py). The hand-off is
# default ON; the next-start carry is default OFF (see (1): it moves model-forward's exclusive run, which costs board
# freshness in the hour after a restart):
#
# (1) NEXT-START CARRY (SPORTS_SCHED_NEXT_CARRY). Every job's first run was boot + 5 + 3 x prio, so a deploy made every job
#     due at once whatever it had just done: model-forward ran 15:18-15:23Z, the deploy came 15:29Z and it was due again
#     8 s after boot; its exclusive drain then stopped every other heavy start (+1,177 'drain' ticks) and 17 min after
#     boot prebuilt, history, results-ledger, Kalshi, sheets, results-public ... had 0 starts (Kalshi 106 min old, the
#     slips pool 3,800-4,450 s old against its 1,200 s limit -> member slips-pool / Auto-build 503). Now the next start
#     an OK run scheduled (rc 0 only - a failed, killed or restart-cut run never writes one) is kept in
#     DATA_DIR/scheduler_next.json for every interval job of every_s >= NEXT_CARRY_MIN_EVERY_S that is not on the
#     collector lane, and a new process starts the job no earlier than that (at most 1.1 x every_s ahead: the jitter
#     range; anything else - missing / unreadable file, non-finite, past, too far ahead, unknown / disabled job - is
#     ignored and the job runs at boot + 5 + 3 x prio as before). A run the restart cut short never wrote its record (its
#     last saved next start is before its own start), so it runs again right after boot.
#     DEFAULT OFF (coordinator, 2026-12-12): replayed per flag (today's restart, seeds 1118 / 2-6), it moves
#     model-forward's 11-min exclusive run from boot + 20 min to boot + 40-48 min, and in the hour after the restart the
#     board builds / collectors wait behind it: NFL board longest gap 18.8 -> 28.4 min, NFL collector 25.9 -> 34.3, one
#     restart at 35-65 min NBA board 33.6 -> 40.0. Over two hours it is the other way (NBA / NFL board 48.6 / 48.6 ->
#     33.9 / 45.3: f08a9ae3 runs the next model-forward just after the first hour), but boards must not get worse in
#     any window, so it stays off until a rule keeps the exclusive run off the boards. "1" turns it on.
# (2) LOCK HAND-OFF (SPORTS_SCHED_LOCK_HANDOFF). Live, settle was starved (its wait carried over) and member-urgent, but
#     the pick'em collectors - slotless, prio 1, urgent 60 s after falling due, passed by _may_pass whatever waits -
#     took the "canonical" lock back to back (NBA 8-126 s, NFL 126-326 s, NBA 326-444 s after the boot): settle deferred
#     'lock' 1,460 ticks, then 'budget' 582, first start at uptime ~553 s, its gap 76 min against a 900 s cadence. Now
#     the HAND-OFF TARGET - the first due job in queue order that is heavy, member-facing (urgent_after_s), not slotless,
#     STARVED (overdue past the starve rule, counting the wait carried over a restart) and shares a store lock with a slotless collector: settle on Standard. A maintenance job
#     (history, Kalshi, archive) is never one (as one it took settle's turn in the replay). On a tick where the target
#     FITS NOW (the lock just freed), no heavy job that would take its lock (a collector, another canonical writer)
#     starts ahead of it, so it starts. A target still waiting (on the lock, a slot, the budget) holds nobody: holding
#     the collectors then only aged the boards (replay, test_sched_launch_1210: NBA board 33-42 min). Board builds and
#     jobs on other stores are never held. BOUNDED: a job is held this way at most HANDOFF_MAX_S
#     (SPORTS_JOB_HANDOFF_MAX_S) per wait of its own (its scheduled start), then starts as before. Telemetry gate
#     'handoff'.
NEXT_FILE = "scheduler_next.json"
NEXT_CARRY_MIN_EVERY_S = 300.0
HANDOFF_MAX_S = 300.0

# sched-boot-1220 (live 2026-12-20, sports admin/ops; deploys 00:44 / 01:42 / 02:17 / 03:54 / 04:49 / 05:56Z). Two parts,
# each behind its own flag read when the Scheduler is built, BOTH DEFAULT OFF: each buys its job time from other jobs on
# the shared canonical lock (the two pick'em collectors alone take ~308 s of every 300 s cadence), and which job pays is
# an owner call. Unset / "0" = the scheduler exactly as before (replay-pinned in sports/tests/test_sched_boot_1220.py
# against 677119666). The stale Kalshi prop read is alarmed instead (sports/service.py kalshi_alerts).
# (1) KALSHI TURN (SPORTS_SCHED_KALSHI_TURN=1). ingest-kalshi (heavy, canonical lock, 21-32 s runs live) had 0 starts
#     33 min after the 05:56:46Z boot (deferred held 2,551 / exclusive_running 2,297 / lock 1,134 / drain 254 ticks) and
#     0 starts in the whole 00:44Z and 01:42Z processes: a non-urgent job reaches the canonical lock only through the 1-h
#     starve rule, the two collectors (slotless, prio 1, passed by _may_pass) take that lock back to back, and hourly
#     deploys reset the hour. With "1", on the tick an exclusive job (model-forward) fits and would start - the drain
#     has already stopped every other heavy start, so the canonical lock is free - a due Kalshi whose recent runs are all
#     short (<= KALSHI_TURN_RUN_MAX_S) starts first, once per wait of that exclusive job (its scheduled start), and the
#     exclusive job keeps its place: no other heavy job starts until it does (beside jobs as in the drain; the hold ends
#     when it starts, is no longer due, or the Kalshi run passes KALSHI_TURN_RUN_MAX_S). Kalshi's own pacing is
#     untouched: while the shared Kalshi gate holds the job is not due (kalshi_window.waiting) and nothing is sent.
#     Measured cost = one Kalshi run added in front of model-forward and everything queued behind it:
#       05:56Z boot (8 seeds): Kalshi first 11.8 min (REF none in 60 min, 7 of 8 seeds); NBA board longest gap mean
#         18.5 vs 17.4 min, single seeds 21.8 vs 15.4 / 21.7 vs 14.4; 01:42Z boot unchanged;
#       12-12 restart replay (Kalshi 86.7 s): NBA / NFL board 18.7 / 18.8 -> 20.2 / 20.2 on every seed, collectors
#         +1.1 to +5.1 min;
#       6-h / 4-h production replays: settle longest gap 49.8 -> 54.2 min (1118 table), settle-post worst 63 -> 87 min,
#         history 100 -> 115 min (test_sched_starvation_1204 / test_sports_heavy_1118 / test_ns_shadow_wait_1212 fail
#         with "1").
#     Tried and dropped: Kalshi first at boot (+2 s) or as a starved lock hand-off target (600 s) - boards up to +6 min
#     mean / +16 min worst after some deploy times.
# (2) CORE FIRST (SPORTS_SCHED_CORE_FIRST=1). After the 01:42:02Z boot the starve-carried
#     archive (600 s pass budget) took the canonical lock at 01:46:40Z for 591 s before both collectors had read once
#     (ingest-nba deferred 'lock' 1,441 ticks, NBA pick'em source 824 s old with LAL at DEN starting 02:00Z). With "1" the
#     archive does not START while a pick'em collector sharing its lock is due and has not started since the boot or the
#     end of the last exclusive run - at most CORE_FIRST_MAX_S after that, then as before. A running pass is never cut;
#     its 600 s budget and 6-h cadence are unchanged (it is already behind: pending parts). Replayed: the 01:42Z boot NFL
#     board longest gap 21.7 -> 18.0 min mean, NBA collector 23.5 -> 18.4, but settle's first start 41.7 -> 46.7 and
#     model-forward 19.2 -> 21.6; after a deploy at 45 min the NBA collector 22.9 -> 24.1 mean (30.6 -> 33.8 worst). It
#     only moves the archive's 10-min lock, it cannot shorten it.
# turns-1223 (1) RESTART TABLE (SPORTS_SCHED_TABLE, DEFAULT ON; "0" = the scheduler exactly as before). Night of
# 2026-12-23: 10 restarts between 02:13 and 08:16Z. Every start made all jobs due at once (boot + 5 + 3 x prio) whatever
# had just run, and forgot a run the restart cut short, so settle, results-public, results-ledger, grades-daily,
# model-report and the archive went back ~25 min each time and some never ran. TABLE_FILE (beside scheduler_runs.json)
# keeps per interval job of every_s >= NEXT_CARRY_MIN_EVERY_S (not on the collector lane):
#   due      the scheduled start of the wait or run in progress (after an OK run: its next start; after a failed run: the
#            time it failed, so a deploy that fixes it tries at once),
#   started  the start of a run that has not ended - after a crash that alone says it was cut,
#   cuts     runs in a row a restart cut short,
# and `ok`, the last good end, for every job. It is written atomically at most every TABLE_SAVE_S when it changed and at
# shutdown, so a crash loses at most those seconds. A new process: a due time ahead is kept (nothing runs again only
# because of the restart; the app collectors and TABLE_AGAIN do, as before: kept, their reads came later in the replay); a due
# time in the past keeps its place in the starve rule (_carry) and the job starts at its usual staggered boot time; a cut run
# does the same, but after TABLE_MAX_CUTS cuts in a row its wait begins at the boot, so a job longer than the time between
# restarts cannot be first at every one. Any entry that is not a finite number, too far ahead or older than CARRY_MAX_AGE_S is
# ignored: that job boots as before. last_ok_at survives too: the "no success for ..." alerts count from the real last success
# and not from the boot.
#   The wait of an EXCLUSIVE job (model-forward) is only reported (_waited), it does not start its drain sooner: with the
#     drain clock kept, each of several restarts in a row stopped every other heavy start soon after the boot and the NFL
#     reads paid for it (replay of the ten restarts, tests/test_sched_turns_1223.py).
#   Another version of the model (sports/model, gradecore: _model_code) -> model-forward is due at the boot as before, so a
#     change of the grades does not wait for the next half hour.
#   A table nobody wrote for CARRY_MAX_AGE_S (the service was off, or an older version ran) is ignored as a whole, and with the
#     switch off the file is removed: turned on again later, its old last successes would page for every job at once.
TABLE_FILE = "scheduler_table.json"
TABLE_SAVE_S = 5.0
TABLE_MAX_CUTS = 2
# Short runs (17 s, 4 s) that every restart repeated before: kept to their hour / half hour, a restart every 30 min made the
# longest gap between two Kalshi reads 125-133 min (87-90 before), past the 2 h of kalshi_props_stale.
TABLE_AGAIN = frozenset(("ingest-kalshi", "grades-daily"))
# turns-1223 (2) BOARD TURN (SPORTS_SCHED_BOARD_TURN, DEFAULT OFF; "1" turns it on). Off since the review of Dec 23: with that
# night's run times app lines were 0.3-1.4 min fresher, but with the longer run times of the older replays settle-post had no
# start in 3 h (test_tennis_quote_lane_1214, 2 of 6 seeds) and the NBA board stood 38 min instead of under 30
# (test_sched_launch_1210): the memory it keeps free makes every other start later when all boards are active. Light jobs pass every waiting job. An
# urgent NBA / NFL board build (640 / 540 MB) waited for memory while history and import jobs of 108-216 MB came and went in
# the room it needed ('budget' was its first gate in the replay whenever nothing else held it). While such a
# build is the job every other one waits for, a job of TURN_LIGHTS (no price, no pick, no forecast, no
# grade: the learning and shadow jobs publish the other sports' grades and are not on it) that would leave less than the build's cap free does not start, at most TURN_HOLD_S per wait of its own; then as before.
TURN_LIGHTS = frozenset(("new-sports-import", "new-sports-history", "soccer-history", "tennis-history",
                         "games-backfill"))
TURN_HOLD_S = 300.0
# Replayed for 2026-12-23 on one SHARED CPU (sched_sim.night; sports/tests/test_sched_turns_1223.py) and NOT shipped: with
# the CPU full, more jobs at once only make each slower. Caps cut to 1.5 x the real peak so that a build or a collector
# fits beside model-forward: app reads on the NBA board 17.6 -> 21.9 min old on average, model-forward's longest gap 49 ->
# 97 min, and children killed over the smaller caps; model-forward as an ordinary heavy job, also with a third heavy slot:
# 20-21 min. At most one maintenance job at a time: no gain, results-public 49 -> 73 min. A board build due again the moment
# it ends when its league's collector ended meanwhile (join-1223): no gain (12 seeds, app reads 11.64 -> 11.64 and 14.57 ->
# 14.47 min): a build of 60 s or more is due again a second after it ends anyway.
KALSHI_TURN_RUN_MAX_S = 120.0
CORE_FIRST_MAX_S = 1800.0


# report-turn-0101 (SPORTS_REPORT_TURN_0101, DEFAULT ON; "0" = every start exactly as before). Live 2027-01-01 05:53Z:
# model-report, last finished 02:20Z, was deferred by 'yield' on every tick: settle, settle-post or history is nearly always
# due, or falls due within its own ~300 s run, so the yield never aged out and the service's 10,800 s alarm rang. From
# REPORT_TURN_S after its last success it no longer yields and stands ahead of the jobs it yielded to, whenever
# _report_room says that no board job would be late because of it.
REPORT_JOB = "model-report"
REPORT_TURN_S = 8400.0
# Its 450 MB seldom fit beside the rest, so between these two ages no run of REPORT_AFTER starts before it (one that runs
# goes on). Only work no member waits for: never a board, a collector, a price reader, settle, model-forward or
# new-sports-shadow (the hockey / college board drops a forecast that job has not confirmed in time).
REPORT_HOLD_S = (9000.0, 10200.0)
REPORT_AFTER = frozenset(("settle-post", "history", "results-public", "results-ledger", "mapping-audit", "player-context",
                          "archive"))
# board / pick'em collector -> its age limit, seconds (boards and collectors always come first;
# collectors keep 1150 s cap so a ~500 s model-report never pushes ingest-nba/nfl past 1800 s)
REPORT_BOARDS = {"ui-snapshots-nba": 1800.0, "ui-snapshots-nfl": 1800.0,
                 "ingest-nba": 1150.0, "ingest-nfl": 1150.0}
# Replayed for 48 h and NOT shipped (the boards' longest ages grew): a turn from 6,000 s with a 1,200 s board limit; never
# when model-forward falls due during the run (the report then runs right behind it and the builds wait for both).


def member_boot_first_on(env=None):
    """SPORTS_MEMBER_BOOT_FIRST_0101 (default ON): after a restart, reserve new-sports-member's
    cap and give its first turn priority ahead of heavy jobs so it never waits >20 s on budget."""
    return _flag_on("SPORTS_MEMBER_BOOT_FIRST_0101", True, env)


def member_cpu_priority_on(env=None):
    """SPORTS_MEMBER_CPU_PRIORITY_0101 (default ON): give member builders and live quote collectors
    higher OS CPU priority (nice 5) than every other job (nice 10; BG_NICE for heavy background jobs)."""
    return _flag_on("SPORTS_MEMBER_CPU_PRIORITY_0101", True, env)


def lock_handoff_on(env=None):
    """SPORTS_SCHED_LOCK_HANDOFF (sched-sweep-1212, default ON): "0" / "off" = no hand-off (the scheduler as before)."""
    return _flag_on("SPORTS_SCHED_LOCK_HANDOFF", True, env)


def next_carry_on(env=None):
    """SPORTS_SCHED_NEXT_CARRY (sched-sweep-1212, default OFF): "1" / "on" = carry each interval job's next start over a
    restart; unset / "0" = every job's first run at boot as before."""
    return _flag_on("SPORTS_SCHED_NEXT_CARRY", False, env)


def table_on(env=None):
    """SPORTS_SCHED_TABLE (turns-1223, default ON): "0" / "off" = due times are not kept over a restart, as before."""
    return _flag_on("SPORTS_SCHED_TABLE", True, env)


def board_turn_on(env=None):
    """SPORTS_SCHED_BOARD_TURN (turns-1223, default OFF): unset / "0" = light jobs pass a waiting board build as before."""
    return _flag_on("SPORTS_SCHED_BOARD_TURN", False, env)


def kalshi_turn_on(env=None):
    """SPORTS_SCHED_KALSHI_TURN (sched-boot-1220, default OFF): "1" / "on" = Kalshi's read goes right before an
    exclusive job's start; unset / "0" = Kalshi admitted exactly as before."""
    return _flag_on("SPORTS_SCHED_KALSHI_TURN", False, env)


def core_first_on(env=None):
    """SPORTS_SCHED_CORE_FIRST (sched-boot-1220, default OFF): "1" / "on" = the archive waits for the owed collector
    reads; unset / "0" = the archive admitted exactly as before."""
    return _flag_on("SPORTS_SCHED_CORE_FIRST", False, env)


def _env_num(name, default, cast=float):
    try:
        return cast(os.environ.get(name, default))
    except (TypeError, ValueError):
        return cast(default)


# ------------------------------------------------------------------------------------------------ plan-aware memory
# The plan (fresh 2026-10-25): Starter 512 MB / 0.5 CPU, Standard 2 GB / 1 CPU. The caps below were measured on
# Starter; on a larger plan they scale by cap_scale() (at most x CAP_SCALE_MAX, so a board build is capped at 700 MB on
# 2 GB), the children's reservation total is ~75% of the plan minus the service's own working set, and two heavy
# jobs may run at once when they share no store write lock (max_heavy).
BASE_MEMORY_MB = 512
SERVICE_MB = 70                     # the service process itself (prod rss 69 MB at 700-member load, 2026-10-24)
CAP_SCALE_MAX = 7.0 / 3.0           # 300 MB board build -> 700 MB at 2 GB


def _cgroup_limit_mb():
    """The container's memory limit (cgroup v2 memory.max / v1 memory.limit_in_bytes) in MB, None when unreadable or
    unlimited."""
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            with open(path) as f:
                raw = f.read().strip()
        except OSError:
            continue
        if not raw.isdigit():
            continue                                    # "max" = no limit
        mb = int(raw) / (1024 * 1024)
        if 128 <= mb < 1024 * 1024:                     # v1 reports ~8 EB when unlimited
            return int(mb)
    return None


def memory_mb():
    """SPORTS_MEMORY_MB, else the cgroup limit, else 512 (Starter)."""
    v = os.environ.get("SPORTS_MEMORY_MB", "").strip()
    if v:
        try:
            return max(256, int(float(v)))
        except ValueError:
            pass
    return _cgroup_limit_mb() or BASE_MEMORY_MB


def memory_source():
    if os.environ.get("SPORTS_MEMORY_MB", "").strip():
        return "SPORTS_MEMORY_MB"
    return "cgroup" if _cgroup_limit_mb() else "default 512"


LIGHT_RESERVE_MB = 120              # light children (slips / picks ingest, assistant) kept free beside a heavy pair
PAIR_BASE_MB = 600                  # Starter caps of the pair that may co-run: board build 300 + collector 300


def standard(mem=None):
    """True on a plan of 1.5 GB or more (Render Standard 2 GB, 2026-10-25): faster cadences, two heavy slots."""
    return (memory_mb() if mem is None else mem) >= 1536


def max_heavy(mem=None):
    """Heavy children at once: 2 from 1.5 GB (Standard), else 1. SPORTS_MAX_HEAVY overrides (SPORTS_HEAVY_SLOTS, the
    cloud runbook's name, is read too)."""
    mem = memory_mb() if mem is None else mem
    dflt = 2 if standard(mem) else 1
    v = os.environ.get("SPORTS_MAX_HEAVY") or os.environ.get("SPORTS_HEAVY_SLOTS")
    try:
        return max(1, int(v)) if v else dflt
    except ValueError:
        return dflt


def cap_scale(mem=None, budget=None, heavy=None):
    """Starter cap x this = the cap on this plan: min(7/3, plan / 512) and - so the reservation total really holds
    the pair it allows - never more than (budget - light reserve) / the pair's Starter caps when two heavy jobs may
    run. Honours SPORTS_CHILD_BUDGET_MB: at 2 GB with the owner's 1200 MB -> x1.8 (board build / collector 540 MB);
    with the default 1466 MB -> x2.243 (673 MB). Never below x1."""
    mem = memory_mb() if mem is None else mem
    budget = budget_mb(mem) if budget is None else budget
    heavy = max_heavy(mem) if heavy is None else heavy
    s = min(CAP_SCALE_MAX, mem / BASE_MEMORY_MB)
    if heavy >= 2:
        s = min(s, (budget - LIGHT_RESERVE_MB) / PAIR_BASE_MB)
    return max(1.0, s)


def budget_mb(mem=None):
    """Reservation total of all children: ~75% of the plan minus the service (512 -> 314 ~ the former 310;
    2048 -> 1466). SPORTS_CHILD_BUDGET_MB overrides."""
    mem = memory_mb() if mem is None else mem
    return _env_num("SPORTS_CHILD_BUDGET_MB", int(mem * 0.75) - SERVICE_MB, int)


# heavy-1118 (live 2026-11-18 22:03-22:40 UTC, c7e7114): 36 min after a deploy the archive, settle-post, history,
# player-context, Kalshi and archive-verify had 0 starts. All of them share a store lock with settle or the collectors
# (canonical / model-daily / games); on live run times that lane is oversubscribed (NBA collector 145 s per 180 s,
# history ~800 s per 900 s, settle ~330 s, plus a 12-min exclusive model-forward every 30 min), so a non-urgent job there
# starts only by winning tie-breaks. The archive (prio 6) lost every tie to history (prio 6, same boot tick, defined
# first) and so waited for the 1-h starve rule (replay: first start 76-92 min); deploys came sooner, its first pass never
# ran and nothing was archived after 2026-11-16. It counts as starved after 30 min overdue (replays: first start 34-39
# min, sports/tests/test_sports_heavy_1118.py), then takes its turn between the member-facing jobs like any starved job;
# the lane is full, so history / player-context / Kalshi start later after a deploy (still inside the 1-h rule + turn).
# SPORTS_JOB_STARVE_S=0 still turns the rule off for every job.
ARCHIVE_STARVE_S = 1800.0
# archive-short-0101: a 600 s pass kept the canonical lock while no pick'em collector could start (live 2027-01-01
# 19:20-19:30Z: NBA read 631 s old, NFL 806 s). Half as long, and sooner again: 55,000 rows per 574 s live, so about 27,000
# per pass; canonical.db stops growing at ~560,000 a day = 21 passes. SPORTS_ARCHIVE_SHORT_0101=0: 600 s, 30 min, 5 h.
ARCHIVE_SHORT = _flag_on("SPORTS_ARCHIVE_SHORT_0101", True)
ARCHIVE_BUDGET_S = 300 if ARCHIVE_SHORT else 600
ARCHIVE_MORE_TURN_S = 2700.0            # work left and no good pass for this long: its turn comes past the held waits
ARCHIVE_CONTINUE_S = max(600.0, min(6 * 3600.0, _env_num("SPORTS_ARCHIVE_CONTINUE_S", 900.0 if ARCHIVE_SHORT else 1800.0)))


def archive_batch_0101_on(env=None):
    """G5b part 2 (SPORTS_ARCHIVE_BATCH_0101, default ON; "0" = exact prior 6h sleep): when archive
    finishes rc==0 with more_pending=True and rows_moved>0, re-queue at ARCHIVE_CONTINUE_S (default 30 min)
    so it continues draining at the saved cursor in free slots instead of sleeping 6 hours."""
    return _flag_on("SPORTS_ARCHIVE_BATCH_0101", True, env)


ARCHIVE_TURN_S = max(3600.0, min(6 * 3600.0, _env_num("SPORTS_ARCHIVE_TURN_S", 5 * 3600.0)))


def cpu_trim_0101_on(env=None):
    """G5c (SPORTS_CPU_TRIM_0101, default ON; "0" = exact prior behavior): guarantees archive gets a
    turn inside 6 h even under heavy 'held' pressure, alongside books/soccer/results CPU cuts."""
    return _flag_on("SPORTS_CPU_TRIM_0101", True, env)

BOOKS_CAP_MB = 60                   # Starter cap of the books job (x cap_scale); see the books row in sports/RUNBOOK.md

# ns-shadow-sched-1212 (live 2026-12-12 ~02:00-04:30Z, sports admin/ops): new-sports-shadow (LIGHT, prio 8, every 300 s) had
# 0 starts in 25-100 min after a restart, deferred 'budget' 5,285 ticks (9,838 before an earlier restart). Its Starter cap
# 320 x cap_scale 1.8 reserved 576 MB, so it fitted only while the other declared caps were <= 624 MB of the 1,200 MB
# budget - never beside the NBA board build (640) or model-forward (850); live the declared total was 716-1,296 MB.
# Its first two live runs (03:58-04:30Z, ops sampler cs2_scout_ops/logs/shadow_sampler_1212.jsonl) ran 96.7 / 46.6 s and
# PEAKED at 345.0 / 341.1 MB (exit 0): the child's own guard (shadow.MAX_RSS_MB 280) does NOT bound it - one forecast
# loads a whole sport's population between two guard checks. So the reservation is set from the MEASURED peak, not the
# guard: NS_SHADOW_CAP_MB = 400 = 345 + 55 MB (16%), UNSCALED (spec key cap_fixed_mb - the same on every plan: the
# child's memory does not grow with the plan). SPORTS_JOB_<NAME>_CAP_MB may only raise it (floored at cap_fixed_mb), so
# no override can put the kill under a measured run. Raise it if a live run's last_peak_rss_mb nears 400 (over_cap > 0).
# Only the reservation changes: _fit_gate, the budget, every other job's cap / order and the starve path are untouched.
# Rollback: SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB=576 (the old reservation).
# Replay (sports/tests/test_ns_shadow_sched_1212.py: the live 2026-12-12 table, shadow 96.7 s, 90 min, 16 seeds): shadow
# 1-4 (mean 2.6) -> 4-6 (mean 5.1) starts - at the owner's bar of 4, not far above it; see that file for the gaps.
# Tried and NOT shipped: making the shadow leave a waiting member-urgent job its memory (_may_pass / due board builds) -
# the board builds are due almost always, so it fell back to 0-3 starts per 90 min, and a starved shadow then held settle
# back (6 h: settle longest gap 52 -> 67-80 min).
# ns-shadow-wait-1212 (live 2026-12-12 12:00-14:30Z on 15a5f73c, sports admin/ops): the shadow still waited up to 1,527 s
# (late_max_s; 14 starts in 9,888 s) - deferred 'budget' 20,814 ticks, 'drain' 867, 'excl_hold' 435. 400 MB never fits
# beside model-forward (850 MB, live 575-675 s every 1,800 s) and the books job (108, almost always running): 850 + 108 +
# 400 = 1,358 > 1,200, and the exclusive drain's beside check (beside + cap + 850 <= 1,200) refuses it the same way, so
# each model-forward cycle (drain up to 600 s + run ~600 s) plus the races it loses to the heavy jobs left it 25-44 min
# without a turn. Since d91c86ee (2026-12-12 05:32Z) the child streams its population (shadow_population.stream_rows):
# every live run since then peaked at 165.3-186.5 MB (ops last_exit.peak_rss_mb / peak_rss_mb over 14 runs; Codex: first
# run 182.7 MB), against 341-345 MB before. The same rule as above (measured peak + 55 MB) now gives 186.5 + 55 = 241.5 ->
# NS_SHADOW_CAP_MB = 240, which fits beside model-forward + books (850 + 108 + 240 = 1,198 <= 1,200). A synthetic
# 60,000-row population (forecast.POPULATION_LIMIT, the bound of one sport) streams in +77 MB over the imports (Windows,
# scratch measurement). The child's own guard runs NS_SHADOW_GUARD_MARGIN_MB under the final cap (--max-rss-mb, set after
# any override), so a slow climb stops the run cleanly (status 'memory', its receipts kept) before the scheduler's kill.
# Replay (sports/tests/test_ns_shadow_wait_1212.py: 16 seeds x 90 min on the live 2026-12-12 14:20Z run table): shadow
# longest gap (boot included) 34.6 / 44.2 min mean / worst -> 14.2 / 18.0; starts 5.1 -> 10.6 per 90 min; see that file.
# Tried and NOT shipped (same replay): a drain pass for the shadow (start in the drain's idle memory when it ends before the
# jobs model-forward waits for) 34.6 -> 28.5 at 400 MB, and at 240 MB it cost the NFL board +5 min; a shorter starve rule
# (60-600 s) 19-22 min at 400 MB; the shadow leaving a held job its memory starved it (38 min worst).
# sweep-combined-1212: 240 is NOT shipped - NS_SHADOW_CAP_MB stays 400; the measured floor is NS_SHADOW_MIN_CAP_MB 240.
# Replay with the sched-sweep-1212 harness (sports/tests/test_sched_sweep_1212.py: today's live restart, 6 seeds x 60 min
# after boot; and a deploy at 35/45/55/65 min x 6 seeds), longest gap mean / worst in min, REF f08a9ae3 (400) -> 240:
#   live:   ingest-nba 20.1 / 20.4 -> 22.9 / 26.7, ingest-nfl 25.6 / 25.9 -> 28.4 / 32.2, boards unchanged (18.7-19.1);
#   deploy: ui-snapshots-nfl 22.6 / 29.2 -> 25.7 / 39.3, ingest-nba 22.8 / 38.1 -> 24.8 / 46.8, ingest-nfl 26.2 / 38.6 ->
#           29.7 / 42.8, ui-snapshots-nba 20.3 / 33.6 -> 21.3 / 33.3;
#   shadow gap 29.4 / 30.9 -> 13.6 / 15.8 (live), 33.8 / 46.6 -> 15.6 / 19.6 (deploy); 4.0 -> 7.5 starts per hour.
# The members see the board builds and collectors (prices); the shadow is a forward log whose forecasts live 3 h, so
# the owner's coordinator chose fresh boards (2026-12-12): at 400 every board / collector gap equals REF on all 6 x 5 runs.
# Tried and NOT shipped at 240 (same harness): the shadow yielding its memory to an owed collector / board (3 variants)
# and 'needs 400 MB free unless an exclusive job runs or drains' - none brought boards AND collectors back to REF (live
# NBA board worst up to 27, deploy collectors 42-49): the collectors wait on locks / drain, the shadow's 240 MB only
# reorders who takes the canonical / games locks.
# The 240 option: SPORTS_JOB_NEW_SPORTS_SHADOW_CAP_MB=240 (shadow ~every 15 min at the cost above; the guard follows the
# cap: 220). An override may not go under NS_SHADOW_MIN_CAP_MB (the post-streaming peak 186.5 + 55, cap_floor_mb).
NS_SHADOW_CAP_MB = 400
NS_SHADOW_MIN_CAP_MB = 240
NS_SHADOW_GUARD_MARGIN_MB = 20


def books_job_on(env=None):
    """SPORTS_BOOKS_JOB (default on): the books' own feeds run as the light "books" job, not inside ingest-<league>."""
    v = ((os.environ if env is None else env).get("SPORTS_BOOKS_JOB") or "1").strip().lower()
    return v not in ("0", "false", "no", "off")


def _py(*args):
    return [sys.executable, *args]


def default_jobs():
    """name -> spec. cap_mb from the 2026-10-24 measurements (sports/research/results/starter_2026-10-24) with margin.
    every_s None + trigger = on demand. Starter cadences (members see the freshness in RUNBOOK 'Starter')."""
    lg = os.environ.get("SPORTS_LEAGUES", "nba nfl").split()
    books_job = books_job_on()
    std = standard()                    # Standard plan cadences (2026-10-25); Starter values after "else"
    launch = launch_1210_on()           # sched-launch-1210 (see LAUNCH_* above)
    J = {
        # on demand, member-facing first
        "assistant": dict(argv=_py("-m", "sports.assistant.runner", "--once"), every_s=None, trigger="assistant_queued",
                          timeout_s=300, flag="SPORTS_ASSISTANT", cap_mb=120, cls=LIGHT, prio=0),
        # what members read
        # heavy-1118: every 600 s (was 45 / 90). After the c7e7114 memory fix a run takes 362-419 s live (112-117 MB), so
        # at 45 s it was due again 1 s after each exit (live it still started only twice in the first 36 min: the drain,
        # boards, collectors and settle held the slots - the archive fix below is what moves); its only reader is the
        # /sports slips page (web/sports/slips.js, SPORTS_UI, off), served while <= 1,200 s old (web.SNAPSHOTS) - under
        # the 25-min line rule (sports/picks.py STALE_S). Not always met: the replays' longest gap is 20-40 min, set by
        # the model-forward drain + run (every heavy start stops), not by this cadence; a stale pool answers 503
        "prebuilt": dict(argv=_py("-m", "sports.service", "snapshots"), every_s=600, timeout_s=600 if std else 120, flag="SPORTS_API",
                         urgent_after_s=300, cap_mb=160, cls=HEAVY, prio=1, locks=("prebuilt",)),  # 105-117 MB (slim slip pool)
        # the board build, ONE PROCESS PER LEAGUE (fresh 2026-10-24): both leagues in one process were killed at
        # 251-265 MB in production; an NFL week alone measured 137 MB on one live read of every board (17k offers),
        # NBA 90 MB. Cap 300 = the envelope the exclusive model jobs already run in (340): with it reserved no other
        # heavy child and no light child fits the 310 MB budget, so service (~70) + build stays near 370 of 512 MB.
        **{f"ui-snapshots-{x}": dict(argv=_py("-m", "sports.snapshots", "build", x, "--no-results"),
                                     every_s=60 if std else 180,
                                     # 2026-10-31: NBA hit 240 s on the grown store and each timeout threw the whole
                                     # build away (board 64 min old); urgent_after_s = what members read goes first
                                     # sched-launch-1210: NBA builds took 348-420 s live (killed at 420) -> 600 s
                                     # NFL Dec 13: two 420 s expiries on a slate >33k. Keep disk/RSS limits and env overrides.
                                     timeout_s=((LAUNCH_NBA_BUILD_TIMEOUT_S if x == "nba" else LAUNCH_NFL_BUILD_TIMEOUT_S)
                                                if launch else 420) if std
                                     else 240, urgent_after_s=300,
                                     flag="SPORTS_INGEST", cap_mb=300, cls=HEAVY, prio=2,
                                     league=x, locks=(f"snapshots:{x}",)) for x in lg},
        # locks (2026-10-31): a heavy job without them runs alone, so the other slot sat empty and sheets / settle / history
        # waited 50 min. sheets reads the store read-only and writes only its own files; 420 s because a partner slows it
        "sheets": dict(argv=_py("-m", "sports.sheets", "build", *lg, "--skip-results"), every_s=300,
                       timeout_s=600 if std else 300,
                       flag="SPORTS_INGEST", cap_mb=200, cls=HEAVY, prio=3, locks=("sheets",)),   # 388 s on 2026-11-02, killed twice at 420; 67 / 126 / 26 MB measured (synthetic 400-player league)
        # public Results (sports/results_public.py) as its OWN job (2026-11-08): inside sheets its ~230 s full-season
        # build was killed over the sheets cap (361 > 360 MB) every 5 minutes and took sheets / the heavy slot with it.
        # Every 30 min (results_public.REFRESH_S); read-only store, writes only results_public.json
        # "season-results" (review 2026-11-08): never beside settle-post, the other full-season build, so the two
        # never hold both heavy slots at once
        "results-public": dict(argv=_py("-m", "sports.sheets", "build", *lg, "--only", "results", "--force"),
                               every_s=1800, timeout_s=900, flag="SPORTS_INGEST", cap_mb=200, cls=HEAVY, prio=4,
                               locks=("results-public", "season-results")),
        # locks (review 2026-11-08): a heavy job without locks starts only when NO heavy job runs, and the other slot is
        # always backfilled first - mapping-audit sat 4 h unstarted. It reads the store and writes only its own
        # snapshots/<lg>/mapping_audit.json, so it pairs like sheets
        # svc-1220 (SVC-2): every run was killed at 240 s (no file, no last_ok); the child now stops itself at
        # --budget-s (SPORTS_MAPPING_AUDIT_BUDGET_S, default 200 = mapping_audit.BUDGET_S, under this kill) and writes
        # what it checked with "complete": false. Rollback: SPORTS_MAPPING_AUDIT_BUDGET_S=0 (no in-child deadline)
        "mapping-audit": dict(argv=_py("-m", "sports.mapping_audit", *lg, *(
                                  ("--budget-s", str(_env_num("SPORTS_MAPPING_AUDIT_BUDGET_S", 200, int)))
                                  if _env_num("SPORTS_MAPPING_AUDIT_BUDGET_S", 200, int) > 0 else ())),
                              every_s=3600, timeout_s=240,
                              flag="SPORTS_INGEST", cap_mb=250, cls=HEAVY, prio=3,
                              locks=("mapping-audit",)),  # one offer scan per league / hour
        "slips-ingest": dict(argv=_py("-m", "sports.slips", "ingest"), every_s=300, timeout_s=300,
                             flag="SPORTS_INGEST", cap_mb=60, cls=LIGHT, prio=2),    # 23 MB
        # collection: the one collector, one job PER LEAGUE on a GAME-DAY cadence (fresh 2026-10-24, owner audit bug 1):
        # every SPORTS_INGEST_HOT_S (300) from SPORTS_INGEST_HOT_H (2) hours before that league's earliest upcoming
        # tip, SPORTS_INGEST_GAMEDAY_S (600) on a game day, SPORTS_INGEST_IDLE_S (900) otherwise; each successful
        # cycle starts the board build at once ("then"). --bucket-min 1: a 5-minute cycle is never skipped as 'done'.
        **{f"ingest-{x}": dict(argv=_py("-m", "sports.worker", "ingest", x, "--bucket-min", "1", "--sources",
                                        "espn,pp,ud,injuries,oddsapi,polymarket," + ("" if books_job else "books,")
                                        + "games"),
                               every_s=600 if std else 900, cadence=("gameday", (x,)), then=(f"ui-snapshots-{x}",), collector=True,
                               # 2026-10-31: a board shows only collected lines; 15 min overdue goes first (replay: 5 min
                               # stopped settle / forecasts, none left line gaps of 55 min)
                               urgent_after_s=900 if std else None,
                               timeout_s=900, flag="SPORTS_INGEST", cap_mb=300, cls=EXCLUSIVE, prio=3,
                               league=x, locks=("canonical", "books", "games", "cache"),
                               # 2026-11-01: the worker's own 300 s limit restarted any 300+ s cycle up to 3 times
                               # beside the old thread until this 900 s kill (ingest-nfl took 180-290 s, twice killed)
                               env={"SPORTS_WORKER_CONCURRENCY": "1", "SPORTS_JOB_TIMEOUT_S": "870"})
                            for x in lg},   # 191-197 MB both leagues
        # the books' own feeds (FanDuel / BetRivers, + OddsPapi when its guard allows) as their OWN light job
        # (owner 2026-11-06, book-cadence): inside a ~4-minute ingest cycle that waited behind settle (~20 min) the
        # quotes were read every 36-60 min and failed every consumer's freshness rule (market chance 15 min, Tools +EV
        # 30 min). Every minute on a game day it checks books.db (no request) and reads only the games the direct
        # ladder says are due (books/schedule.py: 3 / 5 / 8 / 8 min inside 2 / 8 / 24 / 72 h). Light: no heavy slot, so settle
        # / board builds / sheets never hold it back; its writes are short per-game transactions (books.db under the
        # books worker's lease, sc-1 offers in BEGIN IMMEDIATE with a 30 s busy timeout). SPORTS_BOOKS_JOB=0 puts the
        # books source back into the ingest cycles (rollback).
        **({"books": dict(argv=_py("-m", "sports.worker", "books", *lg), every_s=60, cadence=("books", tuple(lg)),
                          timeout_s=600, flag="SPORTS_INGEST", cap_mb=BOOKS_CAP_MB, cls=LIGHT, prio=2,
                          # arbfresh-1130: a 24 MB archive file cache (default 32). A returning line whose identity was
                          # archived is read through it (store.put). Measured on Windows, one process running the whole
                          # job (cmd_books, both passes) over a SYNTHETIC NBA (10 games) + NFL (14 games) world, 4 fake
                          # feeds, a synthetic resolver (2,000 events + 32 x 60 roster players; ESPN build transients
                          # NOT measured), worst case NBA 10% / NFL every line returning from the archive: peak 84 MB /
                          # 70 s at 16 (1,338 file loads - the cache thrashes), 91 MB / 29 s at 24 (38 loads), 100 MB /
                          # 26 s at 32 (7). None returning: 58 MB / 15 s. 24 keeps 17 MB under the 108 MB cap
                          # (unchanged) without the thrash. Check scheduler.jobs.books.last_peak_rss_mb after deploy.
                          # SPORTS_JOB_BOOKS_ARCHIVE_CACHE_MB overrides it
                          locks=("books",), env={"SPORTS_WORKER_CONCURRENCY": "1",
                                                 "SPORTS_ARCHIVE_CACHE_MB": os.environ.get(
                                                     "SPORTS_JOB_BOOKS_ARCHIVE_CACHE_MB", "24")},
                          # live 2026-11-06 22:19-22:25: a WAITING exclusive model-forward held every later start for
                          # 6+ min (and a running one blocks all starts for up to 15 min) - so the books job runs
                          # beside exclusive jobs; network-bound, 108 MB of the 1,200 MB budget on Standard
                          beside_exclusive=True)} if books_job else {}),
        "ingest-kalshi": dict(argv=_py("-m", "sports.worker", "ingest", *lg, "--bucket-min", "1", "--sources",
                                       "kalshi"),
                              every_s=1800 if std else 3600, cadence=("kalshi", tuple(lg)), then=tuple(f"ui-snapshots-{x}" for x in lg),
                              timeout_s=900, flag="SPORTS_INGEST", cap_mb=240, cls=HEAVY, prio=3,
                              locks=("canonical", "cache"), env={"SPORTS_WORKER_CONCURRENCY": "1", "SPORTS_JOB_TIMEOUT_S": "870"}),   # 70-84 MB (production 2026-10-25)
        # --no-post (2026-11-08): settling only (~64 s + ESPN reads); the results ledger + model / shadow scorecards
        # (~1,000 s and growing) made every run hit the 1,500 s kill - they run as "settle-post", started right after
        "settle": dict(argv=_py("-m", "sports.worker", "settle", *lg, "--no-post"), every_s=900 if std else 3600,
                       timeout_s=1500 if std else 900,      # 764 s beside a partner on 2026-11-01, still rising
                       then=("settle-post",),
                       # stall 2026-11-09: 0 starts in 72 min - a non-urgent heavy job never got a slot from the
                       # board builds / collectors (always urgent on Standard). Settlement feeds members' picks
                       urgent_after_s=900 if std else None,
                       flag="SPORTS_INGEST", cap_mb=240 if std else 120, cls=HEAVY, prio=4,
                       locks=("canonical", "books", "games", "cache", "model-daily"),      # never beside a collector
                       # Settlement also imports the model scorecard's native libraries. The old collector VM
                       # limit (320 MB) lets settlement finish but breaks that import. RSS remains watchdog-bound.
                       # the worker's own job limit just below this kill (bug sweep 2026-11-06 #12): the default 300 s
                       # timed out every long settle and restarted it beside the still-running first attempt
                       env={"SPORTS_WORKER_MAX_VM_MB": str(_env_num("SPORTS_JOB_SETTLE_VM_MB", 1280, int)),
                            "SPORTS_JOB_TIMEOUT_S": "1440"}
                       if std else {"SPORTS_JOB_TIMEOUT_S": "840"}),
        # after each settle run (then=) and on its own cadence: the model + shadow scorecards (learning.db / shadow.db),
        # then results.json per league (streamed through a spill file: memory flat with the season). Reads the store
        # only; never writes a settlement. Each event's scoring commits with its progress mark, so a killed run resumes
        # where it stopped; the scorecards go first so a killed ledger never starves them. model-daily: never beside
        # settle (whose settlements it reads) or the daily fit (which reads learning.db)
        # cap 150 (x1.8 = 270 MB on Standard, review 2026-11-08): measured peaks scorecards 56 MB, ledger 69-76 MB
        # (spill, flat with the season). The former 340 (612 MB) left no room for a board build (540) beside a light
        # job while settle-post ran - and it runs most of the time
        # stall 2026-11-09: its first production run held model-daily (and so settle) for the whole 2,400 s kill. Now
        # the scorecards stop between events after --budget-s (their per-event marks keep the progress; the next run
        # resumes), the ledger follows, and the job never starts while settle is due (yields_to; with
        # SPORTS_SCHED_YIELD_AGING the aged yield still never expires into a due member-facing job that shares a lock -
        # settle is member-facing (urgent_after_s) on Standard only) -
        # settle waits at most one bounded settle-post run (~budget + ledger, kill at timeout_s)
        # settle-post 2026-11-20: the run went 1,085 -> 1,214 s -> its 1,500 s kill (learning 943 s, 343 s past a budget
        # only checked between events, then the ledger's 430-650 s). Now the scorecards alone, the budget checked per
        # forecast (+ a 60 s statement backstop; the shadow scorecard keeps the last 15% as its own slice), so a run ends
        # near --budget-s at worst; the ledger is "results-ledger" below
        "settle-post": dict(argv=_py("-m", "sports.worker", "settle-post", *lg, "--budget-s",
                                     str(_env_num("SPORTS_SETTLE_POST_BUDGET_S", 600, int))),
                            every_s=900 if std else 3600,
                            timeout_s=1500 if std else 1800, flag="SPORTS_INGEST", cap_mb=150,
                            cls=HEAVY, prio=5, locks=("model-daily", "settle-post"),
                            yields_to=("settle",), inherit_yield_priority=True,
                            env={"SPORTS_WORKER_MAX_VM_MB": str(_env_num("SPORTS_JOB_SETTLE_VM_MB", 1280, int))}
                            if std else {}),
        # the results ledger (<league>/results.json: admin Results + the board's settled-by-model counts) as its OWN job
        # (2026-11-20, out of settle-post): a full-season rebuild (430-650 s live, growing with the season) that cannot
        # resume. Reads the store only, so no model-daily / canonical lock - it never holds settle back; "season-results"
        # keeps it off results-public (the other full-season build). Oldest league first, so a kill never starves one.
        # Admin-only file: hourly (the stall replays - test_sports_stall_1108 / test_sports_heavy_1118 - keep every
        # board-build / collector bound at prio 6 + 3,600 s; at 1,800 s one of them slides past its bound)
        # ledger-incr-1211 (live 2026-12-11: killed at 1,500 s, NBA alone 1,492.8 s, RSS 205 MB): INCREMENTAL now -
        # only events whose settlements / forecasts changed are read again, inside --budget-s (assembly included),
        # resumed by the next run; the file stays byte-identical to the full rebuild (`--full`, manual only)
        "results-ledger": dict(argv=_py("-m", "sports.worker", "results-ledger", *lg, "--budget-s",
                                        str(_env_num("SPORTS_RESULTS_LEDGER_BUDGET_S", 1000, int))), every_s=3600,
                               timeout_s=1500 if std else 1800, flag="SPORTS_INGEST", cap_mb=150, cls=HEAVY, prio=6,
                               locks=("results-ledger", "season-results"),
                               env={"SPORTS_WORKER_MAX_VM_MB": str(_env_num("SPORTS_JOB_SETTLE_VM_MB", 1280, int))}
                               if std else {}),
        # pre-game news archive (pgn-1, pregame_news/): injury report + depth charts through the shared caches and the
        # game summary of games starting within 2 h -> pregame_news.db, append-only, change-only. Research input only.
        "pregame-news": dict(argv=_py("-m", "sports.pregame_news", "run", *lg), every_s=900, timeout_s=300,
                             flag="SPORTS_INGEST", cap_mb=80, cls=LIGHT, prio=4, locks=("pregame-news",)),
        "picks-ingest": dict(argv=_py("-m", "sports.picks", "ingest"), every_s=60, timeout_s=120,
                             flag="SPORTS_INGEST", cap_mb=60, cls=LIGHT, prio=2),    # member picks: spool -> picks.db
        "picks-settle": dict(argv=_py("-m", "sports.picks", "settle"), every_s=900 if std else 3600, timeout_s=600,
                             flag="SPORTS_INGEST", cap_mb=80, cls=LIGHT, prio=4),
        # game store backfill (current + previous season, resumable, time-bounded) so the factor engine behind the
        # player page (sports/player_context.py) has whole seasons, not only the games since launch
        # the engine's player-page context, out of the 3-minute ui-snapshots job (319 MB inline with whole seasons vs
        # its 250 MB cap); ui-snapshots embeds the latest result one player file at a time (199 MB)
        "player-context": dict(argv=_py("-m", "sports.player_context", "build", *lg), every_s=1800, timeout_s=600,
                               flag="SPORTS_INGEST", cap_mb=260, cls=HEAVY, prio=5, locks=("games",)),   # 170 MB, 13 s (1,724 games)
        "games-backfill": dict(argv=_py("-m", "sports.games.backfill_job", "--budget", "120"), every_s=900,
                               timeout_s=300, flag="SPORTS_INGEST", cap_mb=60, cls=LIGHT, prio=6),   # 43-47 MB
        "slips-settle": dict(argv=_py("-m", "sports.slips", "settle"), every_s=900 if std else 3600, timeout_s=600,
                             flag="SPORTS_INGEST", cap_mb=60, cls=LIGHT, prio=4),    # 22 MB
        # REGISTER A9a: daily cal-mi fit (hysteresis) -> gradecheck -> containment. The child checks itself and exits
        # at once unless due: once per game-day, after 10:00 UTC (overnight settlement), only when something new
        # settled. Heavy slot (numpy fit + read-only gradecheck); SPORTS_CAL_AUTOFIT / SPORTS_GRADECHECK_DAILY = 0 skip
        # its steps. Reads learning.db / forecasts.db / canonical.db read-only; writes only model/*.json.
        # measured (synthetic, both leagues): 3.5k settled props 6.5 s / 72 MB, 10k props over 12 days 131 s / 96 MB;
        # the walk-forward refits once per game-day, so time grows ~ days^2 - one hour of headroom, once a day
        # gd-mem-1211: killed at 541-551 MB (cap 540) on every run 2026-12-11 (~58k settled props): the loaders kept every
        # sm-1 revision + every market scorecard row until the end. They now keep the chosen forecast per prop only
        # (same outputs, sports/tests/test_grades_daily_mem_1211.py). Synthetic production scale (60.3k props x 3
        # revisions, 482k scorecard rows; Windows peak working set): whole run 477 -> 234 MB, gradecheck 472 -> 230, cal
        # fit 322 -> 202; cap unchanged. Still grows ~3.3 MB per 1k settled props (~940 props/day Dec 9-11): roughly
        # 2.5 months to the cap at that rate - a bounded walk-forward window would change the fits (owner decision)
        "grades-daily": dict(argv=_py("-m", "sports.model.daily", "run"), every_s=1800, timeout_s=3600,
                             flag="SPORTS_INGEST", cap_mb=300, cls=HEAVY, prio=6, locks=("model-daily",)),
        # forward forecasts, INFERENCE ONLY (sports/model/fwd.py): frozen hash-verified artifacts, no fit / learn /
        # retrain. SPORTS_FORECAST - independent of SPORTS_TRAIN (owner 2026-10-24). Exclusive: never beside ingestion.
        "model-forward": dict(argv=_py("-m", "sports.model.fwd", "run", *lg), every_s=1800, timeout_s=900,
                              # 2026-11-16: the run peaked past its 720 MB (400 x1.8) on the grown offer set and was killed 9 times
                              # in a row - 40 h with no new forecast, so the whole NBA slate showed no grade. 472 x1.8 = 850 MB: the
                              # most the stall replays allow (test_sports_stall_1108: at 900 MB nothing may run beside the waiting
                              # exclusive job inside the 1,200 MB child budget and the collectors back up).
                              flag="SPORTS_FORECAST", cap_mb=472 if std else 340, cls=EXCLUSIVE, prio=5),
        # Historical admin reporting must not extend the exclusive forward job.
        # Own timestamp and child process; a failure keeps the previous report.
        "model-report": dict(argv=_py("-m", "sports.model.report"), every_s=3600,
                             timeout_s=900, flag="SPORTS_FORECAST", cap_mb=250,
                             cls=HEAVY, prio=7, locks=("model-daily", "model-report"),
                             yields_to=("settle", "settle-post", "history")),
        # model (worker `train` commands need SPORTS_TRAIN - foundation rule)
        "model-forecast": dict(argv=_py("-m", "sports.worker", "train", "forecast", *lg), every_s=3600, timeout_s=900,
                               flag="SPORTS_TRAIN", cap_mb=340, cls=EXCLUSIVE, prio=5),   # 272-311 MB
        "model-learn": dict(argv=_py("-m", "sports.worker", "train", "learn"), every_s=3600, timeout_s=600,
                            flag="SPORTS_TRAIN", cap_mb=250, cls=HEAVY, prio=5),   # 78-218 MB (reads every forecast)
        "model-snapshot": dict(argv=_py("-m", "sports.worker", "train", "snapshot"), every_s=1800, timeout_s=600,
                               flag="SPORTS_TRAIN", cap_mb=250, cls=HEAVY, prio=5),   # 77-217 MB (reads every forecast)
        "model-fit": dict(argv=_py("-m", "sports.worker", "train", "fit"), every_s=7 * 86400, timeout_s=3600,
                          flag="SPORTS_TRAIN", cap_mb=340, cls=EXCLUSIVE, prio=7),    # 306-309 MB
        "lab": dict(argv=_py("-m", "sports.lab.runner", "--once"), every_s=900, timeout_s=3600, flag="SPORTS_TRAIN",
                    cap_mb=340, cls=EXCLUSIVE, prio=7),                        # idle 34 MB; training up to fit size
        # slow / maintenance
        # player game logs: small rotating batches (least recently checked first) every 15 min, so every board player
        # is re-read within ~3 h and a finished game reaches the player page the same night
        "history": dict(argv=_py("-m", "sports.snapshots", "history", *lg, "--max-players", "60"), every_s=900,
                        timeout_s=900, flag="SPORTS_INGEST", cap_mb=200, cls=HEAVY, prio=6,
                        locks=("canonical", "cache")),
        # live 2026-11-22/23: peak ~308 MB at 60 players (the service sets a higher cap than 200 by env); five runs in a row hit
        # the 900 s timeout, so the job now stops starting players at a 720 s budget (snapshots.HISTORY_BUDGET_S) and exits 0
        # locks (review 2026-11-08): lockless, both waited for an empty heavy pair that backfill never leaves (a starved
        # archive lets the hot records table grow). They write canonical.db (archive moves cold offers in one
        # transaction, verify stamps verified_at): "canonical" keeps them off every store writer (collectors, settle,
        # history, kalshi), "archive" off each other; beside the read-only heavies (board builds, sheets, results)
        # 2026-11-17: the pass holds the "canonical" lock the NBA / NFL collectors need. A 20-min parts budget plus setup ran it 24-28 min
        # on the 23 GB store, past the 25-min freshness rule (sports/picks.py STALE_S): every pick'em line went stale and every Auto-build
        # slip with an NBA / NFL leg failed its recheck. A 10-min parts budget keeps the lock well under 25 min (same 6-h cadence: the
        # stall replays allow no more runs); the rest waits for the next pass.
        "archive": dict(argv=_py("-m", "sports.archive", "pass", "--time-budget-s", str(ARCHIVE_BUDGET_S)), every_s=6 * 3600, timeout_s=1800,
                        flag="SPORTS_INGEST", cap_mb=200, cls=HEAVY, prio=6,
                        starve_after_s=ARCHIVE_STARVE_S,      # heavy-1118: not the global hour
                        locks=("canonical", "archive")),      # 140 MB (80k rows)
        "archive-verify": dict(argv=_py("-m", "sports.archive", "verify", "--fresh-for-s", "86400"), every_s=86400, timeout_s=1800,
                               flag="SPORTS_INGEST", cap_mb=120, cls=HEAVY, prio=8, locks=("canonical", "archive")),
    }
    # Separate opt-in collectors and stores; never feed an existing sport's model.
    for sport in ("soccer", "tennis"):
        if os.environ.get(f"SCOUT_{sport.upper()}_ENABLED") != "1":
            continue
        # ppsoccer-1119: soccer reads the PrizePicks soccer tabs in rotation, an adaptive number of requests a run
        # (AIMD on PrizePicks 429s, expansion_board._soccer_prizepicks) -> short runs every 45 s; 180 s with the
        # per-league tabs off (SCOUT_SOCCER_PP_LEAGUES=0)
        every = 45 if sport == "soccer" and os.environ.get("SCOUT_SOCCER_PP_LEAGUES", "1") != "0" else 180
        J[f"{sport}-quotes"] = dict(argv=_py("-m", "sports.expansion_board", sport), every_s=every,
            # Independent quote stores, measured 58/42 MB and ~4 s per live run.
            # Like books, keep fresh during long exclusive model jobs. Admission
            # still reserves the cap against the existing child memory budget.
            timeout_s=90, flag=f"SCOUT_{sport.upper()}_ENABLED", cap_mb=80, cls=LIGHT, prio=2,
            # soccer-board-1125: board.json is refused once it is 300 s old (the whole sport answers 503, and a 5xx
            # trips the main service's shared breaker for every sport). The plain failure back-off reaches 720 s at
            # the 4th failure in a row, so on 2026-11-25 a job killed on every start left the sport dark for hours.
            # A failed SOCCER quotes run is tried again at most 120 s later: that job paces its own requests (shared
            # holds, AIMD level, credit), so a retry costs a few seconds of a LIGHT slot and no extra request to a
            # source that asked us to wait. Tennis keeps the plain back-off: it has no pacing of its own, and each
            # tennis 429 on the shared PrizePicks IP halves soccer's level.
            **({"fail_wait_max_s": 120} if sport == "soccer" else {}),
            # r9-1204: the collector lane (SPORTS_COLLECTOR_LANE, default on since sched-1204; "0" = off) admits soccer-quotes outside the
            # child budget / exclusive hold. Decide if tennis can share this slot after overrides below.
            **({"lane": True} if sport == "soccer" else {}),
            locks=(f"{sport}-quotes",))
        # Independent, bounded history stores (measured <60 MB including member
        # research publication). Do not starve cards behind long NBA/NFL fits.
        # LIGHT still reserves its full cap against the common child budget.
        J[f"{sport}-history"] = dict(argv=_py("-m", "sports.expansion_history", sport), every_s=300,
            timeout_s=180, flag=f"SCOUT_{sport.upper()}_ENABLED", cap_mb=120, cls=LIGHT, prio=6,
            locks=(f"{sport}-history",), serial_group=f"expansion:{sport}")
        # sg-stability 2026-11-20: LIGHT (was HEAVY prio 8). This job alone publishes the sport's grades
        # (forecasts.json); as a heavy prio-8 job it ran 2 / 1 times in 85 min live (start-to-start gaps 47-57 min in the
        # replays). Peaks 53 / 43 MB, runs 3-21 s. LIGHT keeps its full cap reserved against the child budget and its
        # serial group with history; 8-seed replay on the 2026-11-20 live run times (cs2_scout_ops/logs/
        # soccer_grades_1120/stability/sched_grid2.txt): learning gap 53 -> 6.6 min worst, soccer-quotes <= 3.3 min,
        # settle-post -8.3 min, prebuilt -6 min; player-context's worst seed +9.8 min (median 76.3 -> 75.9)
        J[f"{sport}-learning"] = dict(argv=_py("-m", "sports.expansion_learning", sport), every_s=180,
            timeout_s=45, flag=f"SCOUT_{sport.upper()}_ENABLED", cap_mb=100, cls=LIGHT, prio=8,
            locks=(f"{sport}-history",f"{sport}-learning"), serial_group=f"expansion:{sport}")
    # Opt-in while the new coverage is verified. No change to the existing job
    # table when off. A single bounded child shares the normal memory admission;
    # it never bypasses the collector lane or an exclusive model job.
    if os.environ.get("SCOUT_NEW_SPORTS_IMPORT", "0") == "1":
        J["new-sports-import"] = dict(argv=_py("-m", "sports.new_sports.handoff"),every_s=60,
            timeout_s=90,flag="SCOUT_NEW_SPORTS_IMPORT",cap_mb=100,cls=LIGHT,prio=7,
            locks=("new-sports-history",), fail_wait_max_s=120)
    # existing-history-1211: GitHub -> Render additive history for NBA / NFL / soccer / tennis (sports/
    # existing_history_handoff). Off: no job added. Each drain holds the lock of the store's own writers, one short
    # packet transaction at a time.
    if os.environ.get("SCOUT_EXISTING_HISTORY_IMPORT", "0") == "1":
        J["existing-history-games"] = dict(argv=_py("-m", "sports.existing_history_handoff", "games"), every_s=300,
            timeout_s=60, flag="SCOUT_EXISTING_HISTORY_IMPORT", cap_mb=120, cls=LIGHT, prio=7, locks=("games",))
        for sport in ("soccer", "tennis"):
            J[f"existing-history-{sport}"] = dict(argv=_py("-m", "sports.existing_history_handoff", sport),
                every_s=120, timeout_s=60, flag="SCOUT_EXISTING_HISTORY_IMPORT", cap_mb=120, cls=LIGHT, prio=7,
                locks=(f"{sport}-history",), serial_group=f"expansion:{sport}")
    if os.environ.get("SCOUT_NEW_SPORTS_HISTORY", "0") == "1":
        J["new-sports-history"] = dict(
            argv=_py("-m", "sports.new_sports.automatic", "--recent-only"), every_s=60,
            timeout_s=180, flag="SCOUT_NEW_SPORTS_HISTORY", cap_mb=100,
            cls=LIGHT, prio=7, locks=("new-sports-history",), fail_wait_max_s=300)
    # Each provider can be enabled or paused independently. This permits
    # Underdog capture while PrizePicks is rate-limited, without changing any
    # member flag or the established collector's settings. Absent overrides
    # retain the original HISTORY switch behavior.
    pp_capture_flag = "SCOUT_NEW_SPORTS_PRIZEPICKS" if "SCOUT_NEW_SPORTS_PRIZEPICKS" in os.environ else "SCOUT_NEW_SPORTS_HISTORY"
    ud_capture_flag = "SCOUT_NEW_SPORTS_UNDERDOG" if "SCOUT_NEW_SPORTS_UNDERDOG" in os.environ else "SCOUT_NEW_SPORTS_HISTORY"
    if os.environ.get(pp_capture_flag, "0") == "1":
        J["new-sports-quotes"] = dict(
            argv=_py("-m", "sports.new_sports.quotes"), every_s=20,
            timeout_s=60, flag=pp_capture_flag, cap_mb=80,
            cls=LIGHT, prio=5, locks=("new-sports-quotes",), fail_wait_max_s=120)
    if os.environ.get(ud_capture_flag, "0") == "1":
        J["new-sports-underdog"] = dict(
            # Five leagues, one request per invocation: 60s left no headroom
            # against the member quote TTL of 300s. Provider pacing still applies.
            argv=_py("-m", "sports.new_sports.quotes", "--platform", "underdog"), every_s=40,
            timeout_s=60, flag=ud_capture_flag, cap_mb=80,
            cls=LIGHT, prio=5, locks=("new-sports-quotes",), fail_wait_max_s=120)
    # ns-shadow-1: shadow-only ns-base-3 capture + ns-settle-1 settlement (never member-visible). Default OFF; the child
    # also refuses to write unless SCOUT_NEW_SPORTS_SHADOW=1. Bounded per run (2,000 forecasts, 300 settlements, 120 s,
    # RSS guard 280 MB; stores 512 / 256 / 128 MB, 'archive_required' at 90%). Peak 241 MB measured with a 54.6k-row
    # (synthetic) population, one sport's population held at a time; settlement ~32 MB over a 483 MB receipt store.
    # Reads history.db read-only, so it takes no history lock.
    # ns-shadow-sched-1212: an explicit, unscaled cap from its measured live peak (NS_SHADOW_CAP_MB, cap_fixed_mb below).
    if os.environ.get("SCOUT_NEW_SPORTS_SHADOW", "0") == "1":
        J["new-sports-shadow"] = dict(
            argv=_py("-m", "sports.new_sports.shadow"), every_s=300,
            timeout_s=180, flag="SCOUT_NEW_SPORTS_SHADOW", cap_mb=NS_SHADOW_CAP_MB,
            cls=LIGHT, prio=8, locks=("new-sports-shadow",), fail_wait_max_s=300,
            # Reserve a turn after two missed cycles. A busy board can
            # otherwise postpone every forecast for an hour across restarts.
            cap_fixed_mb=NS_SHADOW_CAP_MB, cap_floor_mb=NS_SHADOW_MIN_CAP_MB, starve_after_s=600,
            rss_guard_margin_mb=NS_SHADOW_GUARD_MARGIN_MB)
    # ns-src-archive-1: lossless rotation of the new-seven SOURCE stores (history.db / pregame.db) into verified,
    # immutable segments (sports/new_sports/source_archive.py). Default OFF; the child also refuses unless
    # SCOUT_NEW_SPORTS_SOURCE_ARCHIVE=1. Rotates a store only at >= 80% of its cap (or when a writer hit the cap), at most
    # 4 segments per store per run inside a 240 s budget; verifies one segment per run. Holds the history writers' lock.
    # Outcomes (stdout JSON "outcome", automatic-maintenance-1211): rotated / nothing_due exit 0; refused (disk reserve,
    # lock busy, verify / durability failure, due but nothing eligible) exits 3 (storage_corrupt 2), so a refusal never
    # counts as a success for the success-age alert and gets the bounded failure back-off.
    if os.environ.get("SCOUT_NEW_SPORTS_SOURCE_ARCHIVE", "0") == "1":
        J["new-sports-source-archive"] = dict(
            argv=_py("-m", "sports.new_sports.source_archive"), every_s=900,
            timeout_s=300, flag="SCOUT_NEW_SPORTS_SOURCE_ARCHIVE", cap_mb=200,
            cls=LIGHT, prio=8, locks=("new-sports-history",), fail_wait_max_s=900)
    # ns-member-1: the persisted member snapshot per new sport (sports/new_sports/member.py) from the shadow forecast receipts
    # and the current offers. Default OFF; the child refuses to write unless SCOUT_NEWSPORT_MEMBER_SNAPSHOT=1. Reads
    # forecast-receipts.db and the offer files read-only (no history store, no forecasting); bounded 7,000 rows / 12 MiB per sport
    # (110 MB at 1,600 fully joined rows). Release each sport before verifying its file and starting the next.
    if os.environ.get("SCOUT_NEWSPORT_MEMBER_SNAPSHOT", "0") == "1":
        J["new-sports-member"] = dict(
            argv=_py("-m", "sports.new_sports.member"), every_s=60,
            timeout_s=90, flag="SCOUT_NEWSPORT_MEMBER_SNAPSHOT", cap_mb=180,
            cls=LIGHT, prio=6, locks=("new-sports-member",), fail_wait_max_s=120,
            cap_fixed_mb=180, starve_after_s=60)
    scale, two = cap_scale(), max_heavy() >= 2
    for name, spec in J.items():
        key = "SPORTS_JOB_" + name.upper().replace("-", "_")
        fixed = spec.get("cap_fixed_mb")
        # ns-shadow-sched-1212: a cap set from a measured peak (cap_fixed_mb) is the same on every plan, not x cap_scale
        spec["cap_mb"] = int(fixed) if fixed else int(round(spec["cap_mb"] * scale))
        if two and spec.get("collector"):               # a collector may run beside the OTHER league's board build
            spec["cls"] = HEAVY
            if launch:                                  # sched-launch-1210: see LAUNCH_* above
                spec.update(slotless=True, pair_same_league=True, prio=1, urgent_after_s=LAUNCH_URGENT_S,
                            hold_max_s=LAUNCH_HOLD_MAX_S, cap_mb=min(spec["cap_mb"], LAUNCH_COLLECTOR_CAP_MB))
        if launch and two and name.startswith("ui-snapshots-"):
            spec.update(pair_same_league=True, hold_max_s=LAUNCH_HOLD_MAX_S)
        if launch and name == "archive-verify":
            spec["locks"] = ("archive",)
        if launch and two and name == "prebuilt":
            # its only reader is the /sports slips page (SPORTS_UI, off; ops prebuilt hits 0 / misses 0 on 2026-12-11):
            # maintenance priority, no member urgency - it held a heavy slot 332-450 s of every 600 s ahead of the boards
            spec.pop("urgent_after_s", None)
            spec["prio"] = 5
        if spec.get("timeout_s") is not None and os.environ.get(key + "_TIMEOUT_S"):
            spec["timeout_s"] = _env_num(key + "_TIMEOUT_S", spec["timeout_s"])     # sched-launch-1210 (any flag)
        if spec["every_s"] is not None:
            spec["every_s"] = _env_num(key + "_EVERY_S", spec["every_s"])
            if os.environ.get(key + "_EVERY_S"):        # an explicit override pins the interval (no game-day cadence)
                spec.pop("cadence", None)
            if name in ("soccer-quotes", "tennis-quotes"):
                spec["every_s"] = max(30.0, spec["every_s"])   # never a PrizePicks run more often than every 30 s
        spec["cap_mb"] = _env_num(key + "_CAP_MB", spec["cap_mb"], int)
        floor = spec.get("cap_floor_mb") or fixed        # sweep-combined-1212: a measured floor under the shipped cap
        if floor:                                       # an override may raise it, never put the kill under a measured run
            spec["cap_mb"] = max(spec["cap_mb"], int(floor))
        if spec["cls"] == EXCLUSIVE:
            spec["cap_mb"] = max(spec["cap_mb"], 1)
        if spec.get("rss_guard_margin_mb"):             # ns-shadow-wait-1212: the child stops itself under the final cap
            spec["argv"] = [*spec["argv"], "--max-rss-mb", str(spec["cap_mb"] - int(spec["rss_guard_margin_mb"]))]
    # A busy board kept the new quote readers waiting beyond the 300 s quote life.
    # Share the existing single collector slot, never reserve another one. Check
    # final caps AFTER overrides. Large readers stay in the ordinary budget.
    # All feed-specific pacing, cooldowns and send limits still apply in quotes.py.
    soccer = J.get("soccer-quotes", {})
    if (soccer.get("lane") and memory_mb() >= 2048 and collector_lane_on()
            and os.getenv("SCOUT_NEW_SPORTS_QUOTE_LANE", "1") != "0"):
        for reader in ("new-sports-quotes", "new-sports-underdog"):
            if reader in J and 0 < J[reader]["cap_mb"] <= min(144, soccer["cap_mb"]):
                J[reader]["lane"] = True
        # 2026-12-14: the busy multi-sport table delayed tennis by 211 s
        # past its next start. Completions were 397 s apart (quotes expire at
        # 300 s). Allow borrowing the existing slot only after normal admission
        # fails for a due read AND the last board risks expiry. Permanent lane
        # membership changed the order of other builds when there was no risk.
        # The same cap, timeout, lock, provider cooldown and failure backoff
        # apply. History/learning never run in this slot. Independent rollback.
        combined = any(J.get(n, {}).get("lane") for n in ("new-sports-quotes", "new-sports-underdog"))
        tennis = J.get("tennis-quotes", {})
        if (combined and os.getenv("SCOUT_TENNIS_QUOTE_LANE", "1") != "0"
                and 0 < tennis.get("cap_mb", 0) <= min(144, soccer["cap_mb"])):
            tennis["rescue_lane"] = True
        # Snapshots still run in budget, independently of the network readers.
        if "new-sports-member" in J and combined:
            J["new-sports-member"]["starve_after_s"] = 30
    return J


# ------------------------------------------------------------------------------------------------ process helpers
def rss_mb(pid):
    """Resident set of one process (Linux /proc; psutil elsewhere when installed). None when unknown."""
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    try:
        import psutil
        return psutil.Process(pid).memory_info().rss / 1e6
    except Exception:                                   # noqa: BLE001
        return None


def cpu_s(pid):
    """CPU seconds (user + system) one process has used (Linux /proc); None when unknown. Telemetry only (turns-1223):
    no admission rule reads it. With it, ops can say how much of a run was work and how much was waiting."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            tail = f.read().rpartition(")")[2].split()
        return (int(tail[11]) + int(tail[12])) / float(os.sysconf("SC_CLK_TCK"))
    except (OSError, ValueError, IndexError, AttributeError):
        return None


@functools.lru_cache(maxsize=1)
def _model_code():
    """A fingerprint of the files the forecasts are computed with (3.7 MB, read once per start); None = cannot be told."""
    import hashlib
    root, h = Path(__file__).resolve().parent, hashlib.sha256()
    try:
        for d in (root / "model", root.parent / "gradecore"):
            for f in sorted(d.rglob("*")):
                if f.suffix in (".py", ".json") and not {"tests", "research"} & set(f.parts):
                    h.update(f"|{f.name}|".encode() + hashlib.sha256(f.read_bytes()).digest())
        return h.hexdigest()
    except OSError:
        return None


def cpu_state():
    """The container's CPU limit and use (cgroup v2: cpu.max / cpu.stat), {} when unreadable. Telemetry only."""
    out = {}
    try:
        with open("/sys/fs/cgroup/cpu.max", encoding="utf-8") as f:
            out["max"] = f.read().strip()
        with open("/sys/fs/cgroup/cpu.stat", encoding="utf-8") as f:
            for line in f:
                k, _, v = line.partition(" ")
                if k in ("usage_usec", "nr_periods", "nr_throttled", "throttled_usec"):
                    out[k] = int(v)
    except (OSError, ValueError):
        pass
    return out


def _child_env(spec):
    from .kalshi_feed import KEYED, SECRETS, keyed
    e = {k: v for k, v in os.environ.items() if k not in SECRETS}       # no job needs Kalshi's key: only its own child has it
    e.update({"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "MALLOC_ARENA_MAX": "2",
              "PYTHONUNBUFFERED": "1"})
    e.update(spec.get("env") or {})
    for k in SECRETS:                                                    # nor does a job's own list bring it back
        e.pop(k, None)
    e[KEYED] = "1" if keyed() else "0"                                   # only this yes or no: may it read the prices the stream saved
    # Reuse one existing worker only when the normal publication slot does not exist.
    # The monotonic deadline includes process startup and all prebuilt work.
    e.pop("_SCOUT_RESEARCH_WINDOW", None)
    if (spec.get("argv") == _py("-m", "sports.service", "snapshots") and flags.on("SPORTS_API")
            and e.get("SCOUT_NEW_SPORTS_IMPORT") != "1" and e.get("SCOUT_RESEARCH_1220") != "0"
            and spec.get("timeout_s") and spec.get("cap_mb")):
        e["_SCOUT_RESEARCH_WINDOW"] = f"{time.monotonic() + spec['timeout_s']}|{spec['cap_mb']}"
    return e


_NICE_MEMBER_MODULES = frozenset(("sports.new_sports.member", "sports.new_sports.quotes",
                                    "sports.expansion_board"))
# The CPU is full most of the day. At nice 18 a job gets a few per cent of it: results-public (73 s of CPU, 900 s limit),
# model-forward (900 s) and archive-verify (200 s of CPU, 1,800 s) would be stopped before they end, hold their memory and
# locks longer, and a late new-sports-shadow drops hockey and college forecasts. Builders at 5 get three times their share.
BG_NICE = 10
_NICE_BG_MODULES = frozenset(("sports.archive", "sports.sheets", "sports.model.daily", "sports.model.report",
                              "sports.model.fwd", "sports.lab.runner", "sports.player_context",
                              "sports.mapping_audit", "sports.new_sports.shadow",
                              "sports.new_sports.source_archive"))


def child_nice(spec, env=None):
    """POSIX nice increment for a spawned child (0 = web/API parent).

    Member builders and live quote collectors get nice 5 (CFS weight 335);
    the NBA / NFL / Kalshi reads and the cleanup pass, which hold the canonical store, too;
    ordinary operational jobs (settle) stay at nice 10 (weight 110);
    heavy background/maintenance jobs (archive-verify, results-public,
    results-ledger, grades-daily, model-report, history, prebuilt, sheets,
    shadow, etc.) run at BG_NICE.
    With SPORTS_MEMBER_CPU_PRIORITY_0101=0, every child stays at nice 10.
    """
    if not member_cpu_priority_on(env):
        return 10
    argv = tuple(str(x) for x in ((spec or {}).get("argv") or ()))
    mod = sub = ""
    for i, tok in enumerate(argv):
        if tok == "-m" and i + 1 < len(argv):
            mod = argv[i + 1]
            sub = argv[i + 2] if i + 2 < len(argv) else ""
            break
    if mod in _NICE_MEMBER_MODULES:
        return 5
    if mod == "sports.snapshots" and sub == "build":
        return 5
    if mod == "sports.worker" and sub == "books":
        return 5
    if mod in ("sports.picks", "sports.slips") and sub == "ingest":
        return 5
    # nice-hold-0101: these hold the canonical store. At nice 10 the NFL read took 197 s for 19 s of processor time (live
    # 2027-01-01 20:36Z) and every later NBA / NFL read waited for it: 2 NFL reads in 45 minutes. SPORTS_NICE_HOLD_0101=0: 10.
    if ((mod == "sports.worker" and sub == "ingest") or (mod == "sports.archive" and sub == "pass")) and _flag_on("SPORTS_NICE_HOLD_0101", True, env):
        return 5
    if mod in _NICE_BG_MODULES:
        return BG_NICE
    if mod == "sports.worker" and sub in ("results-ledger", "train"):
        return BG_NICE
    if mod == "sports.snapshots" and sub in ("history", "prebuilt"):
        return BG_NICE
    if mod == "sports.service" and sub == "snapshots":
        return BG_NICE
    return 10


def _posix_child_setup(nice_delta=10):                  # runs in the child before exec (Linux)
    try:
        os.nice(int(nice_delta))
    except OSError:
        pass
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("900")
    except OSError:
        pass


def spawn(spec):
    kw = dict(stdin=subprocess.DEVNULL, env=_child_env(spec))
    nice_delta = child_nice(spec)
    if os.name == "posix":
        if nice_delta == 10:
            kw["preexec_fn"] = _posix_child_setup
        else:
            kw["preexec_fn"] = lambda d=nice_delta: _posix_child_setup(d)
    else:
        if nice_delta >= 15:
            kw["creationflags"] = getattr(subprocess, "IDLE_PRIORITY_CLASS",
                                          getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        else:
            kw["creationflags"] = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    return subprocess.Popen(spec["argv"], **kw)


def _kill(p):
    try:
        p.kill()
        p.wait(10)
    except Exception:                                   # noqa: BLE001
        pass


# ------------------------------------------------------------------------------------------------------ triggers
def assistant_queued():
    """True when assistant.db holds a queued run (read-only, cheap; False when the file does not exist)."""
    from . import config
    p = config.DATA_DIR / "assistant.db"
    if not p.exists():
        return False
    try:
        con = sqlite3.connect(Path(p).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            return con.execute("SELECT 1 FROM runs WHERE state='queued' LIMIT 1").fetchone() is not None
        finally:
            con.close()
    except sqlite3.Error:
        return False


TRIGGERS = {"assistant_queued": assistant_queued}


def _job_on(flag):
    if flag in flags.FLAGS:
        return flags.on(flag)
    return os.environ.get(flag, "").strip().lower() in ("1", "true", "yes", "on")


# ------------------------------------------------------------------------------------------------ game-day cadence
def cadence_settings():
    std = standard()                    # Standard 2 GB / 1 CPU: 3 / 5 / 10 min, Kalshi 10 / 30 (Starter 5/10/15, 20/60)
    return {"hot_s": _env_num("SPORTS_INGEST_HOT_S", 180.0 if std else 300.0),
            "gameday_s": _env_num("SPORTS_INGEST_GAMEDAY_S", 300.0 if std else 600.0),
            "idle_s": _env_num("SPORTS_INGEST_IDLE_S", 600.0 if std else 900.0),
            "hot_h": _env_num("SPORTS_INGEST_HOT_H", 2.0),
            "gameday_h": _env_num("SPORTS_INGEST_GAMEDAY_H", 18.0),
            "books_hot_s": _env_num("SPORTS_BOOKS_HOT_S", 60.0),
            "books_gameday_s": _env_num("SPORTS_BOOKS_GAMEDAY_S", 60.0),
            "books_idle_s": _env_num("SPORTS_BOOKS_IDLE_S", 180.0),
            # site audit 2026-11-06 N1: the books job checks at its game-day pace while a game is within this many hours (the
            # books ladder reads every game inside 72 h every 3-8 min, so a quote stays under the 10-min Price check rule)
            "books_gameday_h": _env_num("SPORTS_BOOKS_GAMEDAY_H", 72.0),
            "kalshi_hot_s": _env_num("SPORTS_KALSHI_HOT_S", 600.0 if std else 1200.0),
            "kalshi_idle_s": _env_num("SPORTS_KALSHI_IDLE_S", 1800.0 if std else 3600.0)}


def _iso_ts(x):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def league_phase(league, now_ts, snap_root=None, gameday_h=None):
    """'hot' (earliest upcoming tip within hot_h hours), 'gameday' (a tip within gameday_h hours or a game under way),
    'idle', or 'unknown' (no slate file yet). From the league's slate snapshot (<snapshots>/<league>/slate.json - a
    small file the board build writes), never the store."""
    import json
    from pathlib import Path
    if snap_root is None:
        from . import config
        snap_root = config.DATA_DIR / "snapshots"
    try:
        evs = json.loads((Path(snap_root) / league / "slate.json").read_text(encoding="utf-8")).get("events") or []
    except (OSError, ValueError):
        return "unknown"
    c = cadence_settings()
    nxt, live = None, False
    for e in evs:
        t = _iso_ts(e.get("start_utc"))
        if t is None or e.get("status") in ("final", "cancelled", "postponed"):
            continue
        if t > now_ts:
            nxt = t if nxt is None else min(nxt, t)
        elif now_ts - t < 4 * 3600:
            live = True
    if nxt is not None and nxt - now_ts <= c["hot_h"] * 3600:
        return "hot"
    if live or (nxt is not None and nxt - now_ts <= (c["gameday_h"] if gameday_h is None else gameday_h) * 3600):
        return "gameday"
    return "idle"


def cadence_every(cadence, now_ts, snap_root=None):
    """Seconds between runs for a ('gameday' | 'kalshi' | 'books', leagues) cadence: the fastest phase over its
    leagues."""
    kind, leagues = cadence
    c = cadence_settings()
    phases = {league_phase(x, now_ts, snap_root) for x in leagues}
    if kind == "kalshi":
        return c["kalshi_hot_s"] if "hot" in phases else c["kalshi_idle_s"]
    if kind == "books":                 # the check is a books.db read; requests follow the direct ladder, not this
        phases = {league_phase(x, now_ts, snap_root, gameday_h=c["books_gameday_h"]) for x in leagues}
        if "hot" in phases:
            return c["books_hot_s"]
        return c["books_gameday_s"] if ("gameday" in phases or "unknown" in phases) else c["books_idle_s"]
    if "hot" in phases:
        return c["hot_s"]
    if "gameday" in phases or "unknown" in phases:
        return c["gameday_s"]
    return c["idle_s"]


# ---------------------------------------------------------------------------------------------------- scheduler
class Scheduler:
    report_turn = False         # report-turn-0101 (set in __init__)
    lane = frozenset()          # r9-1204: the collector-lane jobs (set in __init__; empty = lane off)
    lane_on = False
    _member_until = 0.0  # No active reservation before startup, including capacity-only schedulers.

    def __init__(self, jobs=None, budget=None, now=time.time, tick_s=TICK_S, triggers=None, aging_s=None,
                 snap_root=None, max_heavy_n=None, runs_path=None):
        self.specs = jobs if jobs is not None else default_jobs()
        # recent run times survive a restart (the fill-in rule needs them right after a deploy): a small JSON file
        # the service passes (DATA_DIR/scheduler_runs.json); None keeps them in memory only (tests, the replay)
        self.runs_path = runs_path
        self.snap_root = snap_root
        self._cad = {}                                  # cadence -> (computed_at, every_s): re-read every 30 s
        self.budget = budget if budget is not None else budget_mb()
        self.max_heavy = max_heavy_n if max_heavy_n is not None else max_heavy()
        self.now = now
        self.tick_s = tick_s
        self.aging_s = aging_s if aging_s is not None else _env_num("SPORTS_JOB_AGING_S", 120.0)
        # stall 2026-11-09 (sports/RUNBOOK.md "Bounded waits"): 0 disables either rule
        self.drain_s = _env_num("SPORTS_JOB_EXCL_DRAIN_S", 600.0)
        self.publication_turn = _flag_on("SPORTS_SCHED_PUBLICATION_TURN_0102", True)
        self.catchup_1222 = _flag_on("SPORTS_SCHED_CATCHUP_1222", True)
        self.adaptive_forward = self.catchup_1222 and not os.getenv("SPORTS_JOB_EXCL_DRAIN_S")
        self.starve_s = _env_num("SPORTS_JOB_STARVE_S", 3600.0)
        # sched-1204 (module docstring "Starvation fixes"): each behind its own flag, read when the Scheduler is built
        self.yield_aging = yield_aging_on()
        self.yield_max_s = _env_num("SPORTS_JOB_YIELD_MAX_S", 600.0)
        self.triggers = triggers or TRIGGERS
        self._hold_pass = {}                            # sched-launch-1210: job -> exclusive wait it passed (hold_max_s)
        self.launch = launch_1210_on()                  # sched-launch-1210: due() turn for a build owing a fresh read
        self.report_turn = _flag_on("SPORTS_REPORT_TURN_0101", True) and self.yield_aging and self.launch
        self.member_boot_first = member_boot_first_on()
        # hist-starve-1211 (CARRY_* above): starve anchors carried over a restart, written beside the run-times file
        self.carry_on = starve_carry_on()
        self.due_path = (Path(runs_path).with_name(DUE_FILE) if (runs_path and self.carry_on) else None)
        self._carry = {}                                # job -> starve anchor read at boot (dropped at its first start)
        self._carry_saved, self._carry_saved_at = None, None
        # sched-sweep-1212 (1): the next start each OK run scheduled, carried over a restart (NEXT_FILE)
        self.next_path = (Path(runs_path).with_name(NEXT_FILE) if (runs_path and next_carry_on()) else None)
        self._next_saved = {}
        self._next_drain = {}
        self.table_path = Path(runs_path).with_name(TABLE_FILE) if (runs_path and table_on()) else None    # turns-1223
        self._table, self._table_text, self._table_at = {}, None, None
        self._waited, self._model = {}, None
        if runs_path and not self.table_path:
            try:
                Path(runs_path).with_name(TABLE_FILE).unlink()
            except OSError:                             # none there, as a rule
                pass
        # sched-sweep-1212 (2): the lock hand-off (_handoff_target / _handoff_holds)
        self.handoff_on = lock_handoff_on()
        self.handoff_max_s = _env_num("SPORTS_JOB_HANDOFF_MAX_S", HANDOFF_MAX_S)
        self._handoff_since = {}                        # job held by a hand-off -> (its scheduled start, held since)
        # sched-boot-1220: (1) the Kalshi turn, (2) core ingest before the archive after a boot (flags above)
        self.kalshi_turn = kalshi_turn_on()
        self.daily_fill = _flag_on("SPORTS_SCHED_DAILY_FILL", True)
        self._sheets_catchup_until = 0.
        self.core_first = core_first_on()
        self._kalshi_pass = None                        # (1): the exclusive wait Kalshi last took its turn before
        self._kalshi_hold = None                        # (1): the exclusive job held for while Kalshi's turn runs
        self.core_first_max_s = _env_num("SPORTS_JOB_CORE_FIRST_MAX_S", CORE_FIRST_MAX_S)
        self.boot_t = self.now()
        self._core_ref = self.boot_t                    # (2): the boot, then the end of the last exclusive run
        self.board_turn = board_turn_on()               # turns-1223 (2)
        self.running = {}                               # name -> (Popen, start_t)
        self.stop_ev = threading.Event()
        self.history = []                               # (t, event, name, detail) - bounded, for tests / ops
        # r9-1204 collector lane (module docstring): the lane jobs, empty while SPORTS_COLLECTOR_LANE is off
        self.lane_on = collector_lane_on()
        self._borrowed_quote = None
        # (LIGHT only: a heavy / exclusive job in the lane would hold store locks / slots other jobs check; and never a
        # serial_group job - a serial group is a correctness lock, not memory, so it is never made invisible)
        self.lane = (frozenset(n for n, s in self.specs.items()
                               if s.get("lane") and s["cls"] == LIGHT and not s.get("serial_group"))
                     if self.lane_on else frozenset())
        with _LOCK:
            STATS["collector_lane"] = 1 if self.lane_on else 0
            STATS["lane_reserved_mb"] = 0
        t = self.now()
        for name, spec in self.specs.items():
            enabled = _job_on(spec["flag"])
            JOBS[name] = {"enabled": enabled, "flag": spec["flag"], "cls": spec["cls"], "cap_mb": spec["cap_mb"],
                          "every_s": spec["every_s"], "timeout_s": spec.get("timeout_s"),
                          "prio": spec["prio"], "pid": None, "starts": 0,
                          "last_start": None, "last_exit": None, "failures_in_a_row": 0, "over_cap": 0,
                          "rss_mb": None, "peak_rss_mb": 0.0, "last_peak_rss_mb": None, "last_ok_at": None,
                          # first run soon after start, staggered by priority so jobs do not pile up at boot
                          "next_start": (t + spec.get("first_s", 5 + 3 * spec["prio"])) if spec["every_s"] is not None
                          else None,
                          "queued_since": None,
                          "recent_ran_s": [],           # last RECENT_RUNS run times (s), any exit: the fill-in rule
                          # r9-1204 telemetry (additive, never read by admission)
                          "lane": name in self.lane, "deferred_by": {g: 0 for g in DEFER_GATES},
                          "late_s": None, "late_max_s": None}
        self._load_runs()
        self._load_carry()
        self._load_next()
        self._load_table()
        self._resume_archive(t)
        self._member_until = 0.
        self._member_boot_until = 0.
        self._member_turns = {}
        self._recover_member_start(t)

    def _recover_member_start(self, t):
        """Resume a due nonempty local board before the big builds can fill the budget.

        Use the existing tiny publish receipts only. No provider, snapshot payload,
        cadence change, backoff reset, new memory slot or extended price lifetime.
        """
        name = "new-sports-member"
        st = JOBS.get(name, {})
        if (not self.runs_path or not st.get("enabled") or not self.lane.intersection(
                {"new-sports-quotes", "new-sports-underdog"})
                or not _flag_on("SPORTS_MEMBER_FIRST_1213", True)):
            return
        if st.get("next_carry"):
            if not self.member_boot_first:
                return
            sport = self._member_receipt(t, st["every_s"], 900, boot=st)
            if sport:
                st["next_start"] = min(st["next_start"], t)
                st["member_resume"] = sport
                self._member_boot_until = t + 90.0
            elif (st.get("member_tie_until")
                  or (self._member_receipt(t, 0, st["every_s"]) and st["next_start"] <= t + 30.0)):
                self._member_boot_until = max(t, st["next_start"]) + 60.0
            return
        sport = self._member_receipt(t, st["every_s"], 900, boot=st)
        if sport:
            st["next_start"] = t
            st["member_resume"] = sport
            if self.member_boot_first:
                self._member_boot_until = t + 90.0
        elif self.member_boot_first and st.get("member_tie_until"):
            self._member_boot_until = t + 90.0

    def _member_boot_reserve(self, name, t):
        """SPORTS_MEMBER_BOOT_FIRST_0101: after a restart with a live nonempty new-sports board,
        reserve new-sports-member's cap ahead of heavy jobs until its first post-boot run starts
        (bounded to 90 s from boot so a broken job can never hold the budget)."""
        member = "new-sports-member"
        if not self.member_boot_first or not self._member_boot_until or t >= self._member_boot_until:
            return False
        if name == member or name in self.lane or member not in self.specs or member in self.running:
            return False
        st = JOBS.get(member) or {}
        if not st.get("enabled") or st.get("starts") or st.get("failures_in_a_row"):
            return False
        ns = st.get("next_start")
        if ns is None or ns > t + 30.0:
            return False
        if ns <= t and self.specs[name]["cls"] != LIGHT:
            return True
        return self.reserved() + self.specs[name]["cap_mb"] + self.specs[member]["cap_mb"] > self.budget

    def _member_receipt(self, t, min_age, max_age, *, boot=None):
        import json
        from sports.new_sports.catalog import NEW_SPORTS
        root = Path(self.runs_path).parent / "new_sports"
        for sport in NEW_SPORTS:
            try:
                with (root / sport / "member-status.json").open("rb") as f:
                    data = f.read(4097)
                if len(data) > 4096:
                    continue
                doc = json.loads(data)
                if (not isinstance(doc, dict) or doc.get("schema") != "ns-member-status-1"
                        or doc.get("sport") != sport or doc.get("stage") != "member_snapshot"
                        or doc.get("status") != "written" or type(doc.get("rows")) is not int
                        or doc["rows"] <= 0 or type(doc.get("checked_at")) not in (float, int)):
                    continue
                if min_age <= t - doc["checked_at"] < max_age:
                    return sport
                # The verified write can finish much later than the board's
                # data clock. Keep the ordinary stagger for a recent write.
                if (boot is not None and 0 <= t - doc["checked_at"] < min_age
                        and _flag_on("SPORTS_MEMBER_BOOT_TIE_1227", True)):
                    stamp = doc.get("built_at")
                    if isinstance(stamp, str) and stamp[10:11] == "T" and stamp.endswith(("+00:00", "Z")):
                        built = _iso_ts(stamp)
                        if (built is not None and 60 <= t - built < 180
                                and 0 <= doc["checked_at"] - built <= 90):
                            boot["member_tie_until"] = max(boot.get("member_tie_until", 0), built + 180)
            except (OSError, ValueError, OverflowError, RecursionError):
                continue
        return None

    def _track_member_window(self, rc):
        """Use the last successful, nonempty publication only. A failed or
        disabled job cannot claim a slot while it waits to retry."""
        self._member_until = 0.
        if (rc or not self.runs_path or not self.lane.intersection(
                {"new-sports-quotes", "new-sports-underdog"})
                or not _flag_on("SPORTS_MEMBER_WINDOW_1213", True)):
            return
        t = self.now()
        if self._member_receipt(t, 0, 90):
            self._member_until = t + 180

    def _daily_board_gap(self, t, member):
        """Leave a short gap after a rebuild for a late NBA snapshot.

        Even a single 108 MB reader can keep the 640 MB build from
        fitting beside the 540 MB writer. Only delay a fresh books
        restart. The build must still pass every normal admission gate.
        """
        board = "ui-snapshots-nba"
        daily = self.running.get("grades-daily")
        if (not daily or not self.daily_fill or board in self.running
                or not _flag_on("SPORTS_DAILY_BOARD_TURN_1226", True)):
            return False
        elapsed = t - daily[1]
        history = JOBS["grades-daily"].get("recent_ran_s")
        if (elapsed < 150 or not history or elapsed < min(history) + 120
                or elapsed + 120 >= self.specs["grades-daily"]["timeout_s"]):
            return False
        nba, books = JOBS.get(board) or {}, JOBS["books"]
        recent = nba.get("recent_ran_s")
        runs = JOBS[member].get("recent_ran_s")
        last = books.get("last_ok_at")
        if (not nba.get("enabled") or nba.get("failures_in_a_row")
                or not recent or not runs or max(recent) > 90
                or max(recent) + max(runs) + self.tick_s > 165
                or nba.get("next_start") is None or self._overdue(board, t) < 600
                or books.get("failures_in_a_row") or last is None or not 0 <= t - last < 90
                or books.get("next_start") is None or not 0 <= t - books["next_start"] < 15):
            return False
        return (self.reserved() - self.specs[member]["cap_mb"] + self.specs[board]["cap_mb"] <= self.budget
                and self._left_s([member]) <= 14 and t - self.running[member][1] <= max(runs) + 2)

    def _protect_member(self, name):
        """Defer an overlapping job only when its reservations crowd
        out an active board through its next rebuild. No extra slot, no cap
        change and no extension to a price, forecast or retry lifetime.
        """
        if not self._member_until:
            return False
        t = self.now()
        member = "new-sports-member"
        st = JOBS.get(member) or {}
        if t >= self._member_until or not st.get("enabled") or st.get("last_start") is None:
            return False
        if member in self.running:
            return name == "books" and self._daily_board_gap(t, member)
        busy = [n for n in self.running if n not in self.lane]
        if not busy:
            return False
        held = sum(self.specs[n]["cap_mb"] for n in busy)
        if held + self.specs[name]["cap_mb"] + self.specs[member]["cap_mb"] <= self.budget:
            return False
        # A short fill may still run. Leave ~55 s for a rebuild from the
        # 180 s lifetime. Do not assume an overrunning job ends this tick.
        # A 108 MB book reader plus two heavy jobs can exhaust this
        # budget. Releasing the shortest child may still leave no room.
        # Count every reservation expected to overlap the rebuild.
        window = 125. - (t - st["last_start"])
        duration = max(JOBS[name].get("recent_ran_s") or [self.specs[name]["timeout_s"]])
        # A 216 MB tennis read started 102 ms before a funded restart,
        # pushing it back 43 s. The other due readers could fill the same
        # space. Give each at most one turn per wait. Keep inbound work first.
        reader = (name in ("tennis-history", "tennis-learning", "soccer-learning",
                           "new-sports-history", "new-sports-import")
                  and self.specs[name]["cls"] == LIGHT
                  and not (JOBS[name].get("delivery") or {}).get("pending")
                  and _flag_on("SPORTS_MEMBER_HISTORY_TURN_0101", True))
        if duration < window or reader:
            # A 25s sheets fill took 137s after two cheap checks. Protect
            # one immediate, already-funded restart after a successful
            # overrun, only if even clearing all light readers won't help.
            if ((reader or name == "sheets" and _flag_on("SPORTS_MEMBER_TURN_1226", True))
                    and held + max(self.specs[name]["cap_mb"], self.specs[member]["cap_mb"]) <= self.budget
                    and sum(self.specs[n]["cap_mb"] for n in busy if self.specs[n]["cls"] != LIGHT)
                    + self.specs[name]["cap_mb"] + self.specs[member]["cap_mb"] > self.budget):
                done = st.get("last_exit") or {}
                due = JOBS[name].get("next_start")
                if (isinstance(done, dict) and done.get("code") == 0
                        and all(type(v) in (int, float) for v in (done.get("at"), done.get("ran_s"),
                                    st.get("every_s"), st.get("next_start"), due))
                        and 0 <= t - done["at"] < 2
                        and done["ran_s"] >= st["every_s"]
                        and st["next_start"] <= done["at"] + 1.2
                        and due <= t and not self._urgent(name, t)):
                    turn = (due, st["last_start"])
                    prior = self._member_turns.get(name)
                    if prior is None or prior[0] != due or prior == turn:
                        self._member_turns[name] = turn
                        return True
            if duration < window:
                return False
        active = sum(self.specs[n]["cap_mb"] for n in busy if max(40., self._left_s([n])) >= window)
        return active + self.specs[name]["cap_mb"] + self.specs[member]["cap_mb"] > self.budget

    # -- next starts carried over a restart (sched-sweep-1212 (1)) -------------------------------------------------
    def _next_carries(self, name):
        spec, st = self.specs[name], JOBS.get(name) or {}
        return (spec.get("every_s") is not None and float(spec["every_s"]) >= NEXT_CARRY_MIN_EVERY_S
                and name not in self.lane and bool(st.get("enabled")))

    def _load_next(self):
        if not self.next_path:
            return
        try:
            import json
            import math
            with open(self.next_path, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return                                      # no file yet / unreadable: every job runs at boot as before
        if not isinstance(saved, dict):
            return
        t = self.now()
        for name, v in saved.items():
            if name not in self.specs or name not in JOBS or not self._next_carries(name):
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                continue
            every = float(self.specs[name]["every_s"])
            if v <= t:
                # due before this boot and never run OK since (a run would have written a later entry): it was waiting
                # when the deploy came. It runs at boot as before, and an exclusive job's drain counts from that
                # carried start, so a deploy no longer resets the drain each time - replay (test_sched_hist_starve_1211,
                # deploys every 30 min): model-forward's longest gap 93.6 min without this (bound 90, REF 64.8)
                if t - v <= every:
                    self._next_drain[name] = float(v)
                continue
            if v - t > 1.1 * every + 1.0:
                continue                                # clock or file trouble
            self._next_saved[name] = float(v)
            st = JOBS[name]
            st["next_start"] = max(st["next_start"], float(v))
            st["next_carry"] = float(v)                 # ops (additive): the next start this process started with

    def _save_next(self, name):
        if not self.next_path or not self._next_carries(name):
            return
        self._next_saved[name] = round(JOBS[name]["next_start"], 3)
        try:
            import json
            tmp = f"{self.next_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({n: v for n, v in self._next_saved.items() if n in self.specs}, f)
            os.replace(tmp, self.next_path)
        except OSError:                                 # a full / read-only disk never stops the scheduler
            pass

    # -- the table of due times kept over a restart (turns-1223) ---------------------------------------------------
    def _load_table(self):
        if not self.table_path:
            return
        import json
        import math
        try:
            self._model = _model_code()
            with open(self.table_path, encoding="utf-8") as f:
                doc = json.load(f)
            items, at, model = list(doc["jobs"].items()), doc.get("at"), doc.get("model")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return                                      # none yet / unreadable: every job boots as before
        t = self.now()
        if not isinstance(at, (int, float)) or isinstance(at, bool) or not 0 <= t - at <= CARRY_MAX_AGE_S:
            return

        def num(v):
            return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None
        for name, rec in items:
            st = JOBS.get(name)
            if name not in self.specs or st is None or not st["enabled"] or not isinstance(rec, dict):
                continue
            ok = num(rec.get("ok"))
            if ok is not None and 0 < ok <= t:
                st["last_ok_at"] = ok
                self._table.setdefault(name, {})["ok"] = ok
            due = num(rec.get("due"))
            if not self._next_carries(name) or due is None or t - due > CARRY_MAX_AGE_S:
                continue
            every = float(self.specs[name]["every_s"])
            cuts = int(num(rec.get("cuts")) or 0)
            if rec.get("started") is not None:
                cuts += 1
                st["restart_cuts"] = cuts               # ops (additive)
            # A completed short retry can have one prior slow sweep. Match
            # both saved histories so a changed runs file cannot grant it a
            # turn. The worker receipt and unspent credit are checked below.
            recent = st.get("recent_ran_s") or ()
            mixed = (name == "ingest-kalshi" and self._mixed_kalshi(recent)
                     and rec.get("deferred_runs") == recent
                     and all(type(v) in (int, float) for v in rec["deferred_runs"]))
            if (name == "ingest-kalshi" and self.catchup_1222 and ("deferred_runs" not in rec or mixed)
                    and (due > t or "deferred_due" in rec or mixed) and type(doc.get("v")) is int and doc["v"] == 1
                    and "started" not in rec and "cuts" not in rec
                    and ("deferred_due" not in rec or num(rec["deferred_due"]) == due)):
                # TABLE_AGAIN keeps its normal boot start. A second restart
                # must revalidate the same short worker deferral against the
                # original due, including whether its retry was still pending.
                done = num(rec.get("deferred_at"))
                if (done and 0 < done <= at and 0 < due - done <= 4020 and t - done < 7200
                        and ("ok" not in rec or (ok and 0 < ok < done))
                        and len(recent) == RECENT_RUNS and (max(recent) <= 60 or mixed)):
                    from . import kalshi_cycle
                    cycle = kalshi_cycle.last_cycle()
                    checked = num(cycle.get("checked_at")) if isinstance(cycle, dict) else None
                    if (checked and cycle.get("state") == "deferred"
                            and 0 < checked <= min(t, done + .1)
                            and done - recent[-1] - .2 <= checked and (ok is None or ok < checked)):
                        retry = num(cycle.get("next_retry"))
                        if retry == 0 and not mixed and "deferred_retry" not in rec:
                            st.update(deferred_carry_at=done, deferred_due=due)
                        elif (retry and _flag_on("SPORTS_SCHED_PENDING_RETRY_1229", True)
                              and (("deferred_due" not in rec and "deferred_retry" not in rec and due == round(retry, 1))
                                   or ("deferred_due" in rec and due == retry == num(rec.get("deferred_retry"))))):
                            # Only the original table rounds to tenths. Keep the
                            # exact worker time on subsequent boots. Never start a
                            # clock early or substitute a spent retry for a live one.
                            from . import kalshi_window
                            until = kalshi_window.pending_retry_deadline(checked, retry)
                            if until and t < until:
                                st.update(deferred_carry_at=done, deferred_due=retry, deferred_retry_until=until)
            if due > t:
                if self.specs[name].get("collector") or name in TABLE_AGAIN:
                    continue                            # the app reads follow every start at once, as before
                if name == "model-forward" and model != self._model:
                    st["model_changed"] = True          # ops (additive)
                    continue
                if due - t <= 1.1 * every + 1.0:        # else clock or file trouble
                    st["next_start"] = max(st["next_start"], due)
                    st["next_carry"] = due
                continue
            self._table.setdefault(name, {})["cuts"] = cuts
            if (name == "ingest-kalshi" and self.catchup_1222 and not cuts and doc.get("v") == 1
                    and rec.get("started") is None and not rec.get("cuts") and "deferred_due" not in rec
                    and "deferred_retry" not in rec and "deferred_runs" not in rec):
                # A restart used to forget why a short, fully deferred pass
                # left the last good price unchanged. Match the completed
                # child to the same worker cycle before recovering priority.
                done = num(rec.get("deferred_at"))
                recent = st.get("recent_ran_s") or ()
                if (done and 0 < done <= min(at, due) and t - done < 7200
                        and (ok is None or ok < done) and recent and max(recent) <= 60):
                    from . import kalshi_cycle
                    cycle = kalshi_cycle.last_cycle()
                    checked = num(cycle.get("checked_at"))
                    if (cycle.get("state") == "deferred" and checked is not None
                            and done - recent[-1] - .2 <= checked <= done + .1):
                        st["deferred_carry_at"] = done
                elif ("deferred_at" not in rec and ok and len(recent) == RECENT_RUNS
                      and max(recent) <= 60 and 0 < ok < due):
                    # Older tables prove only a wait. A completed worker
                    # cycle with exhausted retry credit independently proves
                    # deferred discovery. This gets the slower 20-minute
                    # threshold only, never evidence of a successful exit.
                    from . import kalshi_cycle
                    cycle = kalshi_cycle.last_cycle()
                    checked = num(cycle.get("checked_at"))
                    if (cycle.get("state") == "deferred" and num(cycle.get("next_retry")) == 0
                            and checked and ok < checked <= min(at, due)
                            and due - checked <= 4020 and t - checked < 7200):
                        st["deferred_scan_at"] = checked
            if self.specs[name]["cls"] == EXCLUSIVE:
                self._waited[name] = st["starve_carry"] = due       # for ops; admission does not read it
            elif cuts >= TABLE_MAX_CUTS and rec.get("started") is not None:
                self._carry.pop(name, None)
            else:
                self._carry[name] = min(due, self._carry.get(name, due))
                st["starve_carry"] = self._carry[name]

    def _save_table(self, t, force=False):
        """Write the table when it changed (at most every TABLE_SAVE_S; force: at shutdown). Never stops the scheduler."""
        if not self.table_path or (not force and self._table_at is not None and t - self._table_at < TABLE_SAVE_S):
            return
        import json
        jobs = {}
        for name in self.specs:
            st = JOBS.get(name) or {}
            if not st.get("enabled"):
                continue
            rec, old = {}, self._table.get(name) or {}
            if st.get("last_ok_at"):
                rec["ok"] = round(st["last_ok_at"], 1)
            if self._next_carries(name):
                run = self.running.get(name)
                if run:
                    rec.update(due=round(old.get("run_due", run[1]), 1), started=round(run[1], 1))
                else:
                    a = min(self._starve_ns(name), self._next_drain.get(name, float("inf")), self._waited.get(name, float("inf")))
                    if st["failures_in_a_row"]:
                        a = min(a, (st.get("last_exit") or {}).get("at") or a)
                    rec["due"] = round(a, 1)
                    if (name == "ingest-kalshi" and self.catchup_1222 and st.get("deferred_due")
                            and 0 <= t - st["deferred_carry_at"] < 7200 and t < st.get("deferred_retry_until", float("inf"))):
                        rec.update(due=st["deferred_due"], deferred_due=st["deferred_due"],
                                   deferred_at=st["deferred_carry_at"])
                        if st.get("deferred_retry_until"):
                            rec["deferred_retry"] = st["deferred_due"]
                    elif name == "ingest-kalshi" and self.catchup_1222 and self._deferred_kalshi(st, t):
                        done = (st.get("last_exit") or {}).get("at") or st.get("deferred_carry_at")
                        if done and 0 < done <= a and 0 <= t - done < 7200:
                            rec["deferred_at"] = round(done, 1)
                    if name == "ingest-kalshi" and not st.get("deferred_scan_at"):
                        rec.setdefault("deferred_at", 0)  # newer non-deferred or failed passes cannot bootstrap
                        recent = st.get("recent_ran_s") or ()
                        if rec["deferred_at"] and self._mixed_kalshi(recent):
                            rec["deferred_runs"] = list(recent)
                if old.get("cuts"):
                    rec["cuts"] = old["cuts"]
            if rec:
                jobs[name] = rec
        text = json.dumps(jobs)
        self._table_at = t
        if text == self._table_text:
            return
        try:
            tmp = f"{self.table_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(json.dumps({"v": 1, "at": round(t, 1), "model": self._model, "jobs": jobs}))
            os.replace(tmp, self.table_path)
            self._table_text = text
        except OSError:                                 # a full / read-only disk never stops the scheduler
            pass

    # -- recent run times (the fill-in rule, review 2026-11-09) ----------------------------------------------------
    def _load_runs(self):
        if not self.runs_path:
            return
        try:
            import json
            with open(self.runs_path, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return                                      # no file yet / unreadable: learn from the next runs
        if not isinstance(saved, dict):
            return
        for name, rec in saved.items():
            if name in JOBS and name in self.specs and isinstance(rec, list):
                ok = [float(x) for x in rec if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0]
                JOBS[name]["recent_ran_s"] = ok[-RECENT_RUNS:]

    def _save_runs(self):
        if not self.runs_path:
            return
        try:
            import json
            data = {n: JOBS[n]["recent_ran_s"] for n in self.specs
                    if n in JOBS and JOBS[n].get("recent_ran_s") and self.specs[n]["cls"] != LIGHT}
            tmp = f"{self.runs_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.runs_path)
        except OSError:                                 # a full / read-only disk never stops the scheduler
            pass

    # -- starve anchors carried over a restart (hist-starve-1211) -------------------------------------------------
    def _carries(self, name):
        """May `name`'s starve anchor be carried over a restart: an enabled interval job the starve rule applies to (not
        exclusive - the drain has its own clock - and not on the collector lane)."""
        spec, st = self.specs[name], JOBS.get(name) or {}
        return (spec.get("every_s") is not None and spec["cls"] != EXCLUSIVE and name not in self.lane
                and bool(st.get("enabled")))

    def _load_carry(self):
        if not self.due_path:
            return
        try:
            import json
            import math
            with open(self.due_path, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return                                      # no file yet / unreadable: every wait starts at boot
        if not isinstance(saved, dict):
            return
        t = self.now()
        for name, v in saved.items():
            if name not in self.specs or name not in JOBS or not self._carries(name):
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                continue
            if v > t or t - v > CARRY_MAX_AGE_S:        # a future anchor (clock / file trouble) or a stale one
                continue
            self._carry[name] = float(v)
            JOBS[name]["starve_carry"] = float(v)       # ops (additive): the anchor this process started with

    def _starve_ns(self, name):
        """The time the starve rule counts from: next_start, or the anchor carried over a restart when earlier."""
        ns = JOBS[name]["next_start"]
        if (name == "ingest-kalshi" and JOBS[name].get("deferred_due")
                and self._deferred_kalshi(JOBS[name], self.now())):
            return JOBS[name]["deferred_due"]
        c = self._carry.get(name)
        return ns if (c is None or ns is None) else min(ns, c)

    def _save_carry(self, t, force=False):
        """Write the anchor (_starve_ns) of every carried job that is due, not running and CARRY_MIN_S overdue or more
        - when they changed and at most every CARRY_SAVE_S (force: at shutdown)."""
        if not self.due_path or (not force and self._carry_saved_at is not None and t - self._carry_saved_at < CARRY_SAVE_S):
            return
        cur = {}
        for name in self.specs:
            if name in self.running or name not in JOBS or not self._carries(name):
                continue
            a = self._starve_ns(name)
            if a is not None and t - a >= CARRY_MIN_S:
                cur[name] = round(a, 3)
        if cur == self._carry_saved:
            return
        try:
            import json
            tmp = f"{self.due_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cur, f)
            os.replace(tmp, self.due_path)
            self._carry_saved, self._carry_saved_at = cur, t
        except OSError:                                 # a full / read-only disk never stops the scheduler
            pass

    # -- admission ----------------------------------------------------------------------------------------------
    def reserved(self):
        """Declared caps of the running children that count against the budget: every one except a collector-lane
        child (r9-1204; with the lane off self.lane is empty, so this is every running child as before)."""
        return sum(self.specs[n]["cap_mb"] for n in self.running if n not in self.lane)

    def lane_reserved(self):
        """Declared caps of the running collector-lane children (0 with the lane off): outside the child budget."""
        return sum(self.specs[n]["cap_mb"] for n in self.running if n in self.lane)

    def _note_lane(self):
        with _LOCK:
            STATS["lane_reserved_mb"] = self.lane_reserved()

    def _lane_gate(self, name):
        """None when the collector-lane job `name` may start now, else the gate: 'stopping' (the scheduler stops - a
        deploy's SIGTERM - or the service drains for an RSS restart), 'lane_busy' (another lane child runs, or a running
        job holds one of its locks). due() never lists a running job, so the job itself never runs twice."""
        if self.stop_ev.is_set() or _service_draining():
            return "stopping"
        locks = set(self.specs[name].get("locks") or ())
        for n in self.running:
            if n == name:
                return "lane_busy"
            if n in self.lane or (locks and locks & set(self.specs[n].get("locks") or ())):
                return "lane_busy"
        return None

    @staticmethod
    def _pairable(a, b):
        """Two heavy specs may run together: both declare their store write locks, share none, and are not one
        league's collector beside that SAME league's board build (the build follows the cycle - 'then')."""
        la, lb = a.get("locks"), b.get("locks")
        if not la or not lb or set(la) & set(lb):
            return False
        if a.get("pair_same_league") and b.get("pair_same_league"):
            return True                                 # sched-launch-1210: a collector beside its own league's build
        return not (a.get("league") and a.get("league") == b.get("league"))

    @staticmethod
    def _beside(spec):
        """May run beside an exclusive job, which does not wait for it (the reservation total still holds both):
        beside_exclusive (the books job, 2026-11-06) and every LIGHT job (stall 2026-11-09: picks-ingest sat 65 min
        behind a waiting model-forward while member picks went unrecorded; lights are small, short and touch only
        their own stores)."""
        return bool(spec.get("beside_exclusive")) or spec["cls"] == LIGHT

    def _fits(self, name):
        return self._fit_gate(name) is None

    def _fit_gate(self, name):
        """None when `name` fits now, else the gate that stops it (DEFER_GATES; r9-1204: _fits is this is None, the
        checks and their order unchanged)."""
        spec = self.specs[name]
        # Explicit cross-class serialization for isolated history writers and their
        # learning readers. Existing jobs have no serial_group and are unchanged.
        group = spec.get("serial_group")
        # Imports and local history both write the same stores. LIGHT jobs
        # normally skip the heavy-pair lock check, including on a drain.
        # Only take this additional lock for an actual inbound batch. Empty
        # queue bookkeeping has no history writes and no reason to serialize.
        if ("new-sports-history" in spec.get("locks", ()) and
                (JOBS.get("new-sports-import", {}).get("delivery") or {}).get("pending") and
                _flag_on("SPORTS_HISTORY_DELIVERY_TURN_1226", True) and any(
                    "new-sports-history" in self.specs[n].get("locks", ())
                    and "new-sports-import" in (name, n) for n in self.running)):
            return "lock"
        if group and any(self.specs[n].get("serial_group") == group for n in self.running):
            return "serial_group"
        others = [n for n in self.running if not self._beside(self.specs[n])]
        if any(self.specs[n]["cls"] == EXCLUSIVE for n in self.running) and not self._beside(spec):
            return "exclusive_running"
        if self._member_boot_reserve(name, self.now()):
            return "budget"
        if spec["cls"] == EXCLUSIVE:
            if others:
                return "excl_waits"
            # alone it may start whatever its cap; a lane child neither counts as "running" here nor in reserved()
            alone = not any(n not in self.lane for n in self.running)
            return None if (alone or self.reserved() + spec["cap_mb"] <= self.budget) else "budget"
        if spec["cls"] == HEAVY:
            heavy = [self.specs[n] for n in self.running if self.specs[n]["cls"] == HEAVY]
            # sched-launch-1210: a slotless job (the pick'em collectors) neither takes nor waits for a heavy slot; its
            # store locks still pair against every running heavy job and the child budget still holds it
            if not spec.get("slotless") and sum(1 for h in heavy if not h.get("slotless")) >= self.max_heavy:
                return "heavy_slot"
            if not all(self._pairable(spec, h) for h in heavy):
                return "lock"
            # sched-launch-1210: with a slotless job (a third heavy child) starting or running, a heavy start leaves
            # LIGHT_RESERVE_MB beside the non-light caps for the light jobs (picks / slips ingest, books); without it the
            # Nov 9 replay's lights waited up to 5.6-6.8 min (2 min before). A board build + collector is 960 MB: fits.
            if spec.get("slotless") or any(h.get("slotless") for h in heavy):
                held_mb = sum(self.specs[n]["cap_mb"] for n in self.running
                              if n not in self.lane and self.specs[n]["cls"] != LIGHT)
                if held_mb + spec["cap_mb"] + LIGHT_RESERVE_MB > self.budget:
                    return "budget"
        if name != "new-sports-member" and self._member_until and self._protect_member(name):
            return "budget"
        return None if self.reserved() + spec["cap_mb"] <= self.budget else "budget"

    def _urgent(self, name, t):
        """A member-facing job overdue past its urgent_after_s: ahead of everything, however aged the others are.
        Any other non-exclusive job counts as urgent once overdue past starve_s (stall 2026-11-09: on Standard the
        board builds / collectors are always urgent, so settle, history, player-context ... never got a slot)."""
        return self._urgency(name, t) is not None

    def _urgency(self, name, t):
        """'member' (overdue past urgent_after_s), 'starved' (overdue past starve_s, not an exclusive job) or None."""
        spec, ns = self.specs[name], JOBS[name]["next_start"]
        if ns is None:
            return None
        after = 24 if name == "new-sports-member" and t < self._member_until else spec.get("urgent_after_s")
        if after and t - ns >= after:
            return "member"
        starve = self._starve_after(name)
        # hist-starve-1211: counted from the anchor carried over a restart when there is one (_carry empty = next_start)
        if starve and spec["cls"] != EXCLUSIVE and t - self._starve_ns(name) >= starve:
            return "starved"
        return None

    def _verify_overrun(self, t):
        """Only a measured short verifier now taking more than twice its budgeted history."""
        run = self.running.get("archive-verify")
        if not self.catchup_1222 or not run or t - run[1] < 600:
            return False
        recent = JOBS["archive-verify"].get("recent_ran_s") or ()
        return bool(recent and max(recent) <= 300)

    @staticmethod
    def _mixed_kalshi(recent):
        return (len(recent) == RECENT_RUNS and 0 < min(recent) and recent[-1] <= 60
                and max(recent) <= KALSHI_TURN_RUN_MAX_S and sum(seconds > 60 for seconds in recent) == 1)

    @staticmethod
    def _deferred_kalshi(job, now):
        """Admission evidence only. Never synthesize a successful worker exit, price or request."""
        if job.get("last_exit"):
            return job.get("rate_deferred") and job["last_exit"].get("code") == 0
        done = job.get("deferred_carry_at")
        return (done is not None and 0 <= now - done < 7200
                and job.get("deferred_due", done) <= now < job.get("deferred_retry_until", float("inf")))

    @staticmethod
    def _prior_kalshi(job, now):
        done, due = job.get("deferred_scan_at"), job.get("starve_carry")
        return (done is not None and due is not None and not job.get("last_exit") and not job.get("starts")
                and 0 <= now - done < 7200 and now - due >= 1200)

    def _context_catchup(self, t):
        """Age a short, already queued context build only on a turn it can use."""
        name = "player-context"
        anchor = self._carry.get(name)
        if not (self.launch and self.carry_on and self.table_path and anchor and anchor <= self.boot_t
                and 1800 <= t - anchor <= CARRY_MAX_AGE_S):
            return False
        job = JOBS[name]
        good = job.get("last_ok_at")
        runs = job.get("recent_ran_s") or ()
        # A normal saved due time includes up to 10% cadence jitter.
        if (job.get("starts") or job.get("failures_in_a_row") or self._table.get(name, {}).get("cuts")
                or job.get("every_s") != 1800 or not good or not 0 < anchor - good <= job["every_s"] * 1.1
                or t - good < 3600 or len(runs) != RECENT_RUNS or not 0 < min(runs) <= max(runs) <= 90):
            return False
        # Let each collector finish its first pass. Keep the ordinary queue
        # when a full collector interval has already been missed.
        for n in ("ingest-nba", "ingest-nfl"):
            if n in self.specs and JOBS[n]["enabled"]:
                reader = JOBS[n]
                if ((reader.get("last_ok_at") or 0) < self.boot_t
                        or t - reader["next_start"] >= reader["every_s"]):
                    return False
        if "settle" in self.specs and JOBS["settle"]["enabled"] and JOBS["settle"]["next_start"] <= t:
            if self._urgency("settle", t) or self._settle_carry_age(t) is not None:
                return False
            # A due settlement also inherits its waiting follow-up's priority.
            post = "settle-post"
            if (self.specs.get(post, {}).get("inherit_yield_priority") and JOBS[post]["enabled"]
                    and post not in self.running and JOBS[post]["next_start"] <= t and self._urgent(post, t)):
                return False
        # Never reserve a heavy slot behind a busy games lock or memory
        # limit. The usual admission, drain and handoff checks still apply.
        return self._fit_gate(name) is None

    def _starve_after(self, name):
        """Seconds overdue after which a non-exclusive job counts as starved: SPORTS_JOB_STARVE_S (0 = the rule is off),
        or the job's own shorter starve_after_s (heavy-1118, ARCHIVE_STARVE_S: the archive shares the canonical lock with
        the collectors / settle / history, which keep that lane busy; at the global hour a deploy every hour or two
        reset it before it ever ran)."""
        if not self.starve_s:
            return 0.0
        own = self.specs[name].get("starve_after_s")
        # A 30-minute cadence plus the ordinary one-hour wait reaches
        # context's stale warning before the build has even started.
        if self.catchup_1222 and name == "player-context" and self._context_catchup(self.now()):
            own = min(1800., float(own or 1800.))
        # Observed 84 / 79 min queue delays for history / Kalshi despite runs under one minute.
        # Age only short successful jobs. No changes to due times, locks, slots or provider holds.
        if self.catchup_1222 and name in ("history", "ingest-kalshi"):
            job = JOBS[name]
            recent = job.get("recent_ran_s") or ()
            deferred = name == "ingest-kalshi" and self._deferred_kalshi(job, self.now())
            prior = name == "ingest-kalshi" and self._prior_kalshi(job, self.now())
            if recent and max(recent) <= 60 and (deferred or prior or (job.get("last_exit") or {}).get("code") == 0):
                # A wholly deferred Kalshi read has a finite recovery window after
                # next_start. Age it earlier, still subject to kalshi_window.waiting,
                # canonical lock and all transport cooldowns. No new requests.
                delay = 300. if deferred else 1200.
                own = min(delay, float(own or delay))
            elif (deferred and (job.get("rate_deferred") or job.get("deferred_retry_until"))
                  and self._mixed_kalshi(recent)):
                # A single slow sweep in the rolling window otherwise gives a
                # fast, deferred retry the full one-hour queue delay. Give
                # this mixed history twice the normal recovery wait. due()
                # and _fit_gate still enforce the provider and worker limits.
                own = min(600., float(own or 600.))
        # Sheets waited 35+ minutes after a 16s pass. Age only successful,
        # bounded readers after three missed cycles. Keep the normal first run
        # and never compete early following a timeout or long read.
        if name in ("sheets", "prebuilt") and self._verify_overrun(self.now()):
            job = JOBS[name]
            recent = job.get("recent_ran_s") or ()
            limit = 60. if name == "sheets" else 120.
            if (recent and recent[-1] <= limit and max(recent) <= 240
                    and (job.get("last_exit") or {}).get("code") == 0):
                delay = 900. if name == "sheets" else 1800.
                own = min(delay, float(own or delay))
        # While active members need the reserve, promote late history and
        # follow-up settlements after one extra cycle. Don't let the traffic
        # protected above crowd out the very logs those cards depend on.
        if name in ("history", "settle-post") and self._member_until and self.now() < self._member_until:
            own = min(900., float(own or 900.))
        # After the long writer, an exclusive and a backlog of maintenance
        # can take the next 20+ minutes. Age sheets after one missed cycle
        # for this recovery window. No bump to ordinary or startup work.
        if name == "sheets" and self.now() < self._sheets_catchup_until:
            own = min(300., float(own or 300.))
        return min(self.starve_s, float(own)) if own else self.starve_s

    def _draining(self, due, t):
        """The exclusive job that has waited drain_s or longer (the first in due order), else None. While one drains
        no other job starts unless it may run beside it, so the running ones finish and it gets the budget: before
        2026-11-09 urgent jobs passed a waiting exclusive job forever and model-forward waited 72+ min."""
        if not self.drain_s:
            return None
        for n in due:
            qs = JOBS[n]["queued_since"]
            if qs is not None and n in self._next_drain:   # sched-sweep-1212: a wait cut by a deploy keeps its drain
                qs = min(qs, self._next_drain[n])           # clock (see _load_next)
            threshold = self.drain_s
            if n == "model-forward" and self.adaptive_forward:
                # Avoid another long admission delay after a late, expensive pass. Never
                # interrupt a running worker or overrule an explicit operator drain value.
                job = JOBS[n]
                recent = job.get("recent_ran_s") or ()
                # On busy canonical workloads early drains lengthen collector and board
                # gaps. Require observed headroom on both competing canonical readers.
                light_reads = all(max(JOBS.get(k, {}).get("recent_ran_s") or [61]) <= 60
                                  for k in ("history", "ingest-kalshi"))
                if (light_reads and recent and max(recent) >= 360 and (job.get("late_s") or 0) >= 450
                        and (job.get("last_exit") or {}).get("code") == 0):
                    threshold = min(threshold, 450.)
            if self.specs[n]["cls"] == EXCLUSIVE and qs is not None and t - qs >= threshold:
                return n
        return None

    def _left_s(self, names):
        """Seconds until the last of the running jobs `names` is expected to end: per job the SHORTEST of its recent
        runs minus the time it has run so far, so the estimate errs early. A job with no recorded run (its first since
        the run-times file began) counts its timeout - the scheduler kills it there - so a short job may still use the
        idle slot; if the job ends sooner, the waiting job waits at most for that one short run."""
        t, left = self.now(), 0.0
        for n in names:
            if n not in self.running:
                continue
            rec = JOBS[n].get("recent_ran_s")
            est = min(rec) if rec else float(self.specs[n].get("timeout_s") or 0.0)
            left = max(left, est - (t - self.running[n][1]))
        return left

    def _ends_first(self, name, names):
        """Is the heavy job `name` expected to end before the running jobs `names` that another job waits for (review
        2026-11-09)? The LONGEST of its recent runs, plus a tick, against _left_s: it finishes first, so the waiting job
        starts no later - a board build (60-220 s) uses the idle heavy slot beside a collector (290-360 s) or the
        archive instead of the slot sitting empty. Never before the job's first recorded run."""
        rec = JOBS[name].get("recent_ran_s")
        return (self.specs[name]["cls"] == HEAVY and bool(rec) and bool(names)
                and max(rec) + self.tick_s < self._left_s(names))

    def _history_delivery(self, t):
        """Measure the actual durable queue, including packets received after
        the last drain. Looking at the previous drain's report alone can say
        empty for an entire GitHub transfer. Read filenames and mtimes only.
        """
        name = "new-sports-import"
        job = JOBS.get(name)
        if not self.runs_path or not job or not job.get("enabled") or name not in self.specs:
            return False
        status = job.get("delivery")
        if not status or not 0 <= t - status["at"] < 10:
            folder = Path(self.runs_path).parent / "new_sports_handoff" / "pending"
            oldest, count, error = None, 0, False
            try:
                with os.scandir(folder) as entries:
                    for i, entry in enumerate(entries):
                        if i >= 1100:  # spare space for concurrent atomic writes
                            error = True
                            break
                        if not entry.name.endswith(".json"):
                            continue
                        if count >= 1000:
                            error = True
                            break
                        try:
                            if not entry.is_file(follow_symlinks=False):
                                continue
                            stamp = entry.stat(follow_symlinks=False).st_mtime
                        except FileNotFoundError:
                            continue  # already committed while looking
                        if stamp <= 0 or stamp > t + 60:
                            error = True
                        count += 1
                        oldest = stamp if oldest is None else min(stamp, oldest)
            except FileNotFoundError:
                pass  # no first packet yet
            except OSError:
                error = True
            status = {"at": t, "pending": count, "oldest_at": oldest, "unread": error}
            job["delivery"] = status
        # Idle rollups and optional reports never inherit this priority.
        # Keep the ordinary cadence, failure backoff, and all running gates.
        return (not status["unread"] and status["pending"] > 0 and t - status["oldest_at"] >= 15
                and not job.get("failures_in_a_row")
                and _flag_on("SPORTS_HISTORY_DELIVERY_TURN_1226", True))

    def _delivery_fill(self, t):
        """A full daily fit can outlast the entire delivery window.
        Only pass a reservation that this running writer already blocks.
        Leave room for the entire import timeout before the writer's limit.
        """
        daily = self.running.get("grades-daily")
        if not daily or not self.daily_fill:
            return False
        elapsed = t - daily[1]
        timeout = self.specs["new-sports-import"]["timeout_s"]
        return (150 <= elapsed and timeout <= 90
                and elapsed + timeout + self.tick_s < self.specs["grades-daily"]["timeout_s"])

    def _import_during_results(self, t):
        """Use a measured gap in a model reservation, never a running job's cap.

        A results build holds the model out for minutes. A member refresh and
        books can leave no room *beside the future model* for a short drain,
        even though it fits now. Empty drains also publish up to 27 s of
        research. Require measured time for that work before the board turns
        over and for the full import timeout before results are expected back.
        Recent light drains peaked at 27-32 MB, heavier ones at 59-65 MB.
        """
        name, member = "new-sports-import", "new-sports-member"
        job = JOBS[name]
        status = job.get("delivery") or {}
        recent = job.get("recent_ran_s")
        ok = job.get("last_ok_at")
        last = job.get("last_exit") or {}
        peak = last.get("peak_rss_mb")
        timeout = self.specs[name]["timeout_s"]
        if (not _flag_on("SPORTS_IMPORT_RESULTS_FILL_1227", True)
                or status.get("unread") is not False or status.get("pending") != 0
                or status.get("oldest_at") is not None or not 0 <= t - status.get("at", 0) < 10
                or job.get("failures_in_a_row") or last.get("code") != 0 or ok is None or t - ok < 120
                or self._overdue(name, t) < 60 or not recent or max(recent) > 35
                or type(peak) not in (int, float) or not 0 < peak <= 40
                or not 0 < timeout <= 90 or member not in self.running or not JOBS[member].get("recent_ran_s")
                or self._left_s([member]) <= 35 + self.tick_s
                or any("new-sports-history" in self.specs[n].get("locks", ()) for n in self.running)):
            return False
        return any(n in self.running and JOBS[n].get("recent_ran_s")
                   and self._left_s([n]) > timeout + self.tick_s
                   for n in ("results-public", "results-ledger"))

    def _daily_fills(self, due, t):
        """Bounded exceptions to a waiting reservation, never to a running job's gates.

        The cheap grades-daily check took 3-4 s, the full pass 1,539 s. After 4 s
        _left_s predicted zero spare time for the entire pass. A waiting exclusive
        or settlement (same model-daily lock) then left a heavy slot idle. During
        a confirmed overrun only, allow short, late board work beside the writer.
        The reservation may wait for the tail of a fill if daily ends first. A
        slow fill loses eligibility on its next turn. Never speculate on a first
        run, or close to the daily timeout. No change to any job's next_start.
        """
        daily = self.running.get("grades-daily")
        if not daily or not self.daily_fill:
            return ()
        elapsed = t - daily[1]
        history = JOBS["grades-daily"].get("recent_ran_s")
        if elapsed < 150 or not history or elapsed < min(history) + 120:
            return ()
        # Allow the maintenance backlog two hourly cycles to clear. This
        # changes queue priority only. No recovery state persists over boot.
        self._sheets_catchup_until = t + 7200.
        remaining = self.specs["grades-daily"]["timeout_s"] - elapsed
        member = JOBS.get("new-sports-member") or {}
        last = member.get("last_start")
        aged = (member.get("enabled") and "new-sports-member" not in self.running
                and last is not None and t - last >= 90)
        eligible = {}
        for n in due:
            if n not in ("ui-snapshots-nba", "ui-snapshots-nfl", "ingest-nba", "ingest-nfl",
                         "sheets", "new-sports-shadow"):
                continue
            if aged and n in ("ui-snapshots-nba", "ui-snapshots-nfl", "new-sports-shadow"):
                continue
            rec = JOBS[n].get("recent_ran_s")
            late = self._overdue(n, t)
            if late >= 120 and rec and max(rec) + self.tick_s <= 150 and max(rec) + self.tick_s < remaining:
                eligible[n] = late
        # A 640 MB NBA build beside the 540 MB writer has only 20 MB
        # spare. Leave the next gap between lights for an aging board.
        # Only these extra fills yield here. Ordinary starts are unchanged.
        oldest = max((v for n, v in eligible.items() if n.startswith("ui-snapshots-") or n == "sheets"), default=0)
        fills = tuple(n for n, v in eligible.items() if oldest <= 240 or v >= oldest)
        # The exclusive reservation can block a rebuild even when a running
        # history reader and member both fit beside the writer. Keep the
        # same opportunity for the books reader that already fits without
        # the member. Never grant a second start or waive a running gate.
        rebuild = "new-sports-member"
        if (remaining > 120 and "model-forward" in due and t < self._member_until and member.get("enabled")
                and ("soccer-history" in self.running or "tennis-history" in self.running)
                and _flag_on("SPORTS_DAILY_BOARD_TURN_1226", True)):
            success = member.get("last_ok_at")
            recent = member.get("recent_ran_s")
            if (rebuild in due and success is not None and t - success >= 50
                    and not member.get("failures_in_a_row") and self._overdue(rebuild, t) >= 20
                    and recent and max(recent) + self.tick_s <= 90):
                fills += (rebuild,)
            if ("books" in due and (rebuild in fills or rebuild in self.running)
                    and self._overdue("books", t) > 20 and not JOBS["books"].get("failures_in_a_row")
                    and JOBS["books"].get("recent_ran_s")
                    and max(JOBS["books"]["recent_ran_s"]) + self.tick_s < remaining
                    and self.specs["model-forward"]["cap_mb"] + self.specs["books"]["cap_mb"]
                    + sum(self.specs[n]["cap_mb"] for n in self.running if n != rebuild
                          and n not in self.lane and self._beside(self.specs[n])) <= self.budget):
                fills += ("books",)
        return fills

    def _settlement_turn(self, waiting, t):
        """Recover one measured pair after the writer blocked settlement.

        The success deadline is 2,700 s. A 517 s model-forward plus 190 s
        settle and 178 s post can exhaust the last 1,050 s. Use the age
        of actual success (uptime on boot), not the already-delayed due
        time. Never spend an exclusive wait on unknown or long estimates.
        """
        post = "settle-post"
        if t >= self._sheets_catchup_until or post not in waiting or "grades-daily" in self.running:
            return False
        success = JOBS[post].get("last_ok_at")
        if t - (self.boot_t if success is None else success) < 1650:
            return False
        for name in ("settle", post):
            state = JOBS.get(name) or {}
            history = state.get("recent_ran_s")
            if state.get("failures_in_a_row") or not history or max(history) + self.tick_s > 240:
                return False
        return True

    def _shadow_during_recovery(self, waiting, t, excl=None):
        """Let an overdue forecast finish in a measured window. Use the
        running follow-up or a protected follow-up waiting on its prerequisite.
        After two missed cycles also use the exclusive drain when the shortest
        measured remaining blocker outlasts the longest forecast plus a tick.
        """
        name = "new-sports-shadow"
        if t >= self._sheets_catchup_until or self._overdue(name, t) < 300:
            return False
        rec = JOBS[name].get("recent_ran_s")
        if JOBS[name].get("failures_in_a_row") or not rec or max(rec) + self.tick_s > 150:
            return False
        left = self._left_s(["settle-post"])
        if "settle" in self.running and self._settlement_turn(waiting, t):
            left = min(JOBS["settle-post"]["recent_ran_s"])
        if excl and self._overdue(name, t) >= 600:
            measured = [n for n in self._blocking(excl) if JOBS[n].get("recent_ran_s")]
            left = max(left, self._left_s(measured))
        return max(rec) + self.tick_s < left

    def _blocking(self, name):
        """The running jobs `name` cannot start beside (an exclusive job: every non-beside one; a heavy job: a shared
        store lock, the same league's collector / board build, or a running exclusive job)."""
        spec = self.specs[name]
        out = []
        for n in self.running:
            other = self.specs[n]
            if self._beside(other):
                continue
            if spec["cls"] == EXCLUSIVE or other["cls"] == EXCLUSIVE or not self._pairable(spec, other):
                out.append(n)
        return out

    def _may_pass(self, name, held):
        """May `name` start while the urgent job `held` waits? Only if it leaves that job its slot and memory - or
        (review 2026-11-09) `held` waits on a store lock / an exclusive job that runs longer than `name` will."""
        spec, want = self.specs[name], self.specs[held]
        if spec["cls"] == LIGHT:
            # A 400 MB shadow run is a light job for lock purposes but can take
            # the last board reservation during a slow archive verification.
            # Give a fresh board one bounded chance to claim that memory.
            # Never delay member builds, live collectors, or a running child.
            if self.launch and self.catchup_1222 and name == "new-sports-shadow" and "archive-verify" in self.running:
                now = self.now()
                if (self._verify_overrun(now) and self._build_owed(held, now)
                        and self.reserved() + spec["cap_mb"] + want["cap_mb"] > self.budget):
                    first = JOBS[name].setdefault("board_wait_since", now)
                    if now - first < 120:
                        return False
            if self._board_turn_holds(name, held):
                return False
            return True
        if spec.get("slotless") and not want.get("hold_max_s"):
            return True     # sched-launch-1210: a pick'em collector is never held behind a maintenance job
        if spec["cls"] == EXCLUSIVE:
            return False
        if self._pairable(spec, want):
            heavy = sum(1 for n in self.running if self.specs[n]["cls"] == HEAVY and not self.specs[n].get("slotless"))
            heavy += (0 if spec.get("slotless") else 1) + (0 if want.get("slotless") else 1)
            # (a slotless passer leaves every heavy slot as it is: only the memory for both counts)
            if (spec.get("slotless") or heavy <= self.max_heavy) and \
                    self.reserved() + spec["cap_mb"] + want["cap_mb"] <= self.budget:
                return True
        return self._ends_first(name, self._blocking(held))

    def _board_turn_holds(self, name, held):
        """turns-1223 (2): must the light job `name` leave its memory to the urgent board build `held`?"""
        if not self.board_turn or name not in TURN_LIGHTS or not held.startswith("ui-snapshots-"):
            return False
        t = self.now()
        if self.reserved() + self.specs[name]["cap_mb"] + self.specs[held]["cap_mb"] <= self.budget:
            return False
        first = JOBS[name].setdefault("turn_wait_since", t)
        return t - first < TURN_HOLD_S

    def _overdue(self, name, t):
        ns = JOBS[name]["next_start"]
        return 0.0 if ns is None else max(0.0, t - ns)

    def _report_boards_ok(self, t):
        """True when each NBA / NFL board build and pick'em collector would stay inside its age limit
        even if it waited for the whole model-report run plus two of its own runs."""
        run = max(JOBS[REPORT_JOB].get("recent_ran_s") or [self.specs[REPORT_JOB]["timeout_s"]])
        for n, limit in REPORT_BOARDS.items():
            st = JOBS.get(n) or {}
            if n not in self.specs or not st.get("enabled") or n in self.running:
                continue
            if (n.startswith("ui-snapshots-") and st.get("next_start") is not None
                    and st["next_start"] <= t and self._build_owed(n, t)):
                return False
            own = max(st.get("recent_ran_s") or [self.specs[n].get("timeout_s") or 0])
            if t - (st.get("last_ok_at") or self.boot_t) + run + 2 * own > limit:
                return False                            # (its rows are as old as the start of its last good run)
        mf = JOBS.get("model-forward") or {}
        if mf.get("enabled") and mf.get("next_start") is not None:
            mrec = mf.get("recent_ran_s") or ()
            if mrec and max(mrec) >= 600 and mf["next_start"] <= t + run + 600:
                return False
        return True

    def _report_room(self, t, *, boards_ok=False):
        """May model-report start now? Each NBA / NFL board build and pick'em collector, were it to wait for
        the whole run, would still publish inside its age limit; and the hockey / college board job is running,
        so that this start never comes just before its turn and the memory for its next turn stays free."""
        if (JOBS.get("new-sports-member") or {}).get("enabled") and "new-sports-member" not in self.running:
            return False
        if not boards_ok and not self._report_boards_ok(t):
            return False
        return self.reserved() + self.specs[REPORT_JOB]["cap_mb"] <= self.budget

    def _report_age(self, due, t):
        """Seconds since model-report's last success while it is due and boards/collectors have room
        (0 = not due, flag off, yield_aging off, or a board/collector would exceed its limit)."""
        if not self.report_turn or REPORT_JOB not in due:
            return 0.0
        age = t - (JOBS[REPORT_JOB].get("last_ok_at") or self.boot_t)
        if age < min(REPORT_TURN_S, REPORT_HOLD_S[0]):
            return 0.0
        if not self._report_boards_ok(t):
            return 0.0
        return age

    def _report_turn(self, due, t):
        """report-turn-0101: is it model-report's turn? Then it no longer yields to settle / settle-post /
        history while keeping its normal queue order (never jumps ahead of boards, collectors or settlement)."""
        return self._report_age(due, t) >= REPORT_TURN_S and self._report_room(t, boards_ok=True)

    def _yield_blocked(self, name, waiting, t=None):
        """`name` gives way to a due job in its yields_to (settle-post -> settle: they share the model-daily lock).
        sched-1204 yield aging (SPORTS_SCHED_YIELD_AGING, default on): not to a due job that has itself waited
        yield_max_s once `name` has waited as long too - that job is held by something else (a slot, a lock, a drain),
        so the yield only starved `name` (live 2026-12-04: model-report 0 starts in 80 min, deferred only by 'yield',
        while settle-post / history sat queued). A job that just fell due still gets the slot first; an aged yield
        never expires for a long-running yielder or into a member-facing job's turn (below)."""
        ys = [y for y in (self.specs[name].get("yields_to") or ()) if y in waiting]
        if not ys:
            return False
        if not (self.yield_aging and self.yield_max_s):
            return True
        t = self.now() if t is None else t
        if self._overdue(name, t) < self.yield_max_s:
            return True
        if any(self._overdue(y, t) < self.yield_max_s for y in ys):
            return True
        # review 2026-12-04: the aged yield takes no time from member-facing work. (1) A yielder whose longest recent
        # run exceeds yield_max_s keeps the plain yield (stress replay: model-report at its 900 s timeout cost the board
        # builds ~10 min of longest gap). (2) It never starts while a member-facing job (urgent_after_s) that it yields
        # to or shares a store lock with is due or falls due within its expected run (longest recent run, its timeout
        # before the first): settle-post / model-report hold model-daily, which settle needs (replay: without this
        # settle's mean worst lateness +5-7 min on the longest-run table) - so settle-post still never takes the lock
        # while settle is due, and settle waits at most a run that started before it fell due, as before.
        rec = JOBS[name].get("recent_ran_s")
        if rec and max(rec) > self.yield_max_s:
            return True
        est = max(rec) if rec else float(self.specs[name].get("timeout_s") or 0.0)
        mine = set(self.specs[name].get("locks") or ())
        for m, sp in self.specs.items():
            st = JOBS.get(m) or {}
            if m == name or m in self.running or not sp.get("urgent_after_s") or not st.get("enabled"):
                continue
            if m not in ys and not mine & set(sp.get("locks") or ()):
                continue
            ns = st.get("next_start")
            if ns is not None and ns <= t + est:
                return True
        return False

    def every(self, name):
        """The job's current interval: its game-day cadence when it has one (cached 30 s), else every_s."""
        spec = self.specs[name]
        cad = spec.get("cadence")
        if not cad:
            return spec["every_s"]
        t = self.now()
        hit = self._cad.get(cad)
        if hit is None or t - hit[0] >= 30:
            try:
                hit = (t, float(cadence_every(cad, t, self.snap_root)))
            except Exception:                           # noqa: BLE001 - the cadence never stops a job
                hit = (t, float(spec["every_s"]))
            self._cad[cad] = hit
        return hit[1]

    def _settle_carry_age(self, t):
        """Preserve an already urgent wait across a restart in queue order only.
        Keep the boot stagger, the first collector turns and the normal handoff.
        The saved wait ends at the first start, including a failed attempt.
        """
        job = JOBS["settle"]
        anchor = self._carry.get("settle")
        good = job.get("last_ok_at")
        after = self.specs["settle"].get("urgent_after_s")
        runs = job.get("recent_ran_s")
        if (not self.launch or not self.starve_s or not after or not good or not anchor
                or not good < anchor <= self.boot_t - after or t - anchor > CARRY_MAX_AGE_S
                or t - good < 2100 or job.get("last_start") is not None or job.get("failures_in_a_row")
                or self._table.get("settle", {}).get("cuts") or not runs or max(runs) + self.tick_s > 300):
            return None
        if any((JOBS[n].get("last_start") or 0) < self.boot_t for n in ("ingest-nba", "ingest-nfl")
               if n in self.specs and JOBS[n].get("enabled")):
            return None
        # Age only the wait beyond normal member urgency. No extra collector
        # hold and no change to the recorded due time or last success.
        return t - anchor - after

    def due(self):
        t = self.now()
        out = []
        for name, spec in self.specs.items():
            st = JOBS[name]
            if not st["enabled"] or name in self.running:
                continue
            if spec.get("cadence") and spec["every_s"] is not None:
                e = self.every(name)
                st["every_s"] = e
                le = st.get("last_exit") or {}
                if le.get("code") == 0 and st["last_start"] is not None and st["next_start"] > st["last_start"] + e:
                    st["next_start"] = st["last_start"] + e     # a phase change (2 h before tip) pulls the next run in
            if spec["every_s"] is None:
                trig = self.triggers.get(spec.get("trigger"))
                ns = st["next_start"]
                if trig and (ns is None or t >= ns) and trig():
                    out.append(name)
            elif t >= st["next_start"]:
                if name == "ingest-kalshi":
                    from . import kalshi_window
                    if kalshi_window.waiting(st, t):
                        continue
                out.append(name)
        def eff(n):
            ns = JOBS[n]["next_start"] or t
            over = max(0.0, t - ns)
            kind = self._urgency(n, t)
            if kind == "starved":
                # among urgent jobs a starved one ages from the moment it became urgent: it takes its turn between
                # the member-facing jobs (each slot it waits for is held), it does not jump all of them at once
                # (hist-starve-1211: from the carried anchor when there is one - identical to `over` without it)
                over = max(0.0, t - self._starve_ns(n)) - self._starve_after(n)
            # sched-launch-1210 (flag on; off: the middle term is always 0, the order unchanged): a board build that owes
            # members a fresh pick'em read (_build_owed) is urgent and sorts ahead of every other urgent job
            tier = 0
            if self.launch and self._build_owed(n, t):
                kind, tier = kind or "member", -1
            priority = 3 if n == "new-sports-member" and t < self._member_until else self.specs[n]["prio"]
            return (kind is None, tier, priority - over / self.aging_s, ns)
        priorities = {n: eff(n) for n in out}
        # Opt-in priority inheritance: a starved follow-up yields to its prerequisite,
        # so that prerequisite must carry its urgency. Otherwise maintenance can
        # repeatedly take the slot while BOTH settlement jobs remain queued.
        # Ordinary reporting must not promote several unrelated workers merely
        # because its own report is old. Relax only opted-in due dependencies;
        # bounded passes also terminate on a cycle.
        for _ in out:
            changed = False
            for n in out:
                if priorities[n][0] or not self.specs[n].get("inherit_yield_priority"):
                    continue
                for target in self.specs[n].get("yields_to") or ():
                    if target in priorities and priorities[n] < priorities[target]:
                        priorities[target] = priorities[n]
                        changed = True
            if not changed:
                break
        self._due_urgent = {n for n in out if not priorities[n][0]}
        out.sort(key=priorities.__getitem__)
        # All three readers normally fall due together 23 s after boot.
        # Use only an exact nonurgent tie on the first turn, before expiry.
        member = "new-sports-member"
        if (self.member_boot_first and member in priorities and t < self._member_boot_until
                and JOBS[member].get("member_resume") and not JOBS[member]["starts"]
                and not JOBS[member]["failures_in_a_row"]):
            out.insert(0, out.pop(out.index(member)))
            self._due_urgent.add(member)
        elif (member in priorities and t < JOBS[member].get("member_tie_until", 0)
                and not JOBS[member]["starts"] and not JOBS[member]["failures_in_a_row"]
                and member not in self._due_urgent):
            i = out.index(member)
            while (i and out[i - 1] in ("soccer-history", "tennis-history")
                   and priorities[out[i - 1]] == priorities[member]):
                out[i - 1], out[i] = out[i], out[i - 1]
                i -= 1
        # A restart resets next_start, even for a settlement already waiting
        # behind the model. Move only that first attempt, never past a price
        # reader or the launch tier for a board owed a fresh collector read.
        if "settle" in out and self._urgency("settle", t) is None:
            carried = self._settle_carry_age(t)
            if carried is not None:
                priority = (False, 0, self.specs["settle"]["prio"] - carried / self.aging_s, t)
                old = new = out.index("settle")
                while new:
                    n = out[new - 1]
                    if (priorities[n] <= priority or self.specs[n].get("collector") or n in self.lane
                            or n in ("books", "ingest-kalshi", "tennis-quotes", "soccer-quotes",
                                     "new-sports-quotes", "new-sports-underdog")):
                        break
                    new -= 1
                if new < old:
                    out.insert(new, out.pop(old))
                    self._due_urgent.add("settle")
        if self._archive_turn(out, t):
            self._due_urgent.add("archive")
            old = out.index("archive")
            new = old
            while new:
                n = out[new - 1]
                if (self.specs[n].get("collector") or n in self.lane
                        or n in ("books", "ingest-kalshi", "tennis-quotes", "soccer-quotes",
                                 "new-sports-quotes", "new-sports-underdog", "new-sports-member",
                                 "ui-snapshots-nba", "ui-snapshots-nfl", "settle")):
                    break
                new -= 1
            if new < old:
                out.insert(new, out.pop(old))
        self._publication_turn(out, t)
        return out

    def _daily_already_done(self, last, t):
        """Short timings alone cannot distinguish a check from a new day's fit."""
        from datetime import datetime, timezone
        from sports.model import daily
        if not self.runs_path:
            return False
        day = daily.game_day(datetime.fromtimestamp(t, timezone.utc))
        key = (last, day)
        if getattr(self, "_daily_proof", (None,))[0] != key:
            state = daily._read_json(Path(self.runs_path).parent / "model" / "daily_state.json")
            proven = (isinstance(state, dict) and state.get("last_day") == day and
                      not state.get("last_error") and not state.get("publish_pending"))
            self._daily_proof = (key, proven)
        return self._daily_proof[1]

    def _publication_turn(self, due, t):
        """Let one overdue publication get in line before another round of builds.

        Repeated board turns can outrank even hours of carried wait. Use the
        last *success* on both sides, including across restarts. Only promote
        a measured job if the queue has missed three intervals and the live
        boards and their collectors have time for that job and their own
        next run. Keep all admission, reserve, delivery and lock checks.
        """
        # Requires persistent due times. The optional board turn already
        # reserves a different place in this queue. Never stack the two.
        if not (self.table_path and not self.board_turn and self.publication_turn and self.launch
                and self.starve_s and self.catchup_1222 and t < self._member_until):
            return
        order = ("settle", "settle-post", "results-public", "grades-daily")
        if not any(n in due and JOBS[n].get("last_ok_at") and t - JOBS[n]["last_ok_at"] >= 3 * self.specs[n]["every_s"]
                   for n in order):
            return
        for name in order:
            if name not in due or (name == "settle-post" and "settle" in due):
                continue
            job = JOBS[name]
            last = job.get("last_ok_at")
            recent = job.get("recent_ran_s") or ()
            dependent = name == "settle" and "settle-post" in due and JOBS["settle-post"].get("last_ok_at")
            since = min(last, dependent) if last and dependent else last
            if (not since or job.get("failures_in_a_row") or not recent
                    or t - since < (1700 if name in ("settle", "settle-post") else 3600)):
                continue
            # The full daily fit is much longer than these checks. Never
            # reserve earlier on the strength of a single short run.
            daily = name == "grades-daily"
            run = max(recent[-2:] if daily else recent)
            if run > (30 if daily else 320) or (daily and (len(recent) < 2 or not self._daily_already_done(last, t))):
                continue
            for n, limit in REPORT_BOARDS.items():
                state = JOBS.get(n) or {}
                if n not in self.specs or not state.get("enabled") or n in self.running:
                    continue
                times = state.get("recent_ran_s")
                if (not times or not state.get("last_ok_at") or state.get("failures_in_a_row")
                        or t - state["last_ok_at"] + run + max(times) > limit):
                    break
            else:
                member = "new-sports-member"
                if (member in due and self._fits(member) and self.reserved() + self.specs[name]["cap_mb"]
                        + self.specs[member]["cap_mb"] > self.budget):
                    continue
                due.insert(0, due.pop(due.index(name)))
                self._due_urgent.add(name)
                return

    def _archive_turn(self, waiting, t):
        """G5c: once archive has gone ARCHIVE_TURN_S (default 5 h) without a successful run and is due,
        give it a turn ahead of non-member maintenance and past unrelated 'held' waits so it always
        runs at least every 6 h."""
        if not cpu_trim_0101_on() or "archive" not in waiting or "archive" in self.running:
            return False
        st = JOBS.get("archive") or {}
        if not st.get("enabled"):
            return False
        if self._core_owed("archive", waiting, t):
            return False
        if "settle" in waiting or "settle-post" in waiting:     # both need the store the cleanup locks: results first
            return False
        after = ARCHIVE_MORE_TURN_S if (ARCHIVE_SHORT and self._archive_left) else ARCHIVE_TURN_S
        return t - (st.get("last_ok_at") or self.boot_t) >= after

    def _handoff_target(self, due, t):
        """sched-sweep-1212 (2): the first due job (queue order) that is heavy, member-facing (urgent_after_s), not
        slotless, not on the lane, starved (the starve rule, carried wait included), shares a store lock with a slotless
        collector (settle on Standard) and fits now - or None (flag off / none). A maintenance job (history, Kalshi,
        archive) is never a target: as one it took settle's turn in the replay (settle yielded to a starved history)."""
        if not (self.handoff_on and self.handoff_max_s):
            return None
        col = set()
        for s in self.specs.values():
            if s.get("slotless"):
                col.update(s.get("locks") or ())
        if not col:
            return None
        for n in due:
            sp = self.specs[n]
            if n in self.lane or sp["cls"] != HEAVY or sp.get("slotless") or not sp.get("urgent_after_s") \
                    or not (set(sp.get("locks") or ()) & col):
                continue
            starve = self._starve_after(n)              # STARVED only (overdue past the starve rule, the carried wait
            if not starve or t - self._starve_ns(n) < starve:   # counted): the live failure; a member-urgent settle
                continue                                # still takes its usual turn (holding for it aged the boards)
            # only on a tick where it can start NOW (the lock just freed): the collectors that sort ahead of it wait that
            # tick and it takes the lock. Holding them while it still waited (on the lock, a slot or the budget) only
            # aged the boards - replay (test_sched_launch_1210): NBA board 33-42 min old instead of <= 30.
            if self._fit_gate(n) is None:
                return n
            return None                                 # the first urgent candidate decides: no later one jumps it
        return None

    def _kalshi_before(self, name, waiting, t):
        """sched-boot-1220 (1): the exclusive job `name` fits and would start now. If ingest-kalshi is due (so the shared
        Kalshi gate does not hold it), not running, every recent run short (<= KALSHI_TURN_RUN_MAX_S; none recorded = no
        turn: an unknown run could hold the canonical lock for its 900 s timeout), fits now and has not taken this turn
        for this wait of `name` (keyed by its scheduled start), Kalshi starts instead and `name` starts after its ~30 s
        run. The drain has already stopped every other heavy start, so the turn costs the exclusive job ~30 s and moves
        nothing else. -> True when Kalshi started."""
        k = "ingest-kalshi"
        if k not in waiting or k in self.running or k in self.lane or k not in self.specs:
            return False
        rec = JOBS[k].get("recent_ran_s")
        if not rec or max(rec) > KALSHI_TURN_RUN_MAX_S:
            return False
        if not self.kalshi_turn:
            # A short, wholly deferred read can otherwise lose its next open
            # window to a long forecast. Only reorder already-due work. Keep
            # an explicit operator opt-out and all transport gates binding.
            job = JOBS[k]
            if (not self.catchup_1222 or "SPORTS_SCHED_KALSHI_TURN" in os.environ
                    or name != "model-forward" or not (self._deferred_kalshi(job, t) or self._prior_kalshi(job, t))
                    or max(rec) > 60
                    or job.get("next_start") is None or t - job.get("deferred_due", job["next_start"]) < 120):
                return False
        key = (name, JOBS[name].get("next_start"))
        if self._kalshi_pass == key or self._fit_gate(k) is not None:
            return False
        self._kalshi_pass = key
        self._kalshi_hold = name
        st = JOBS[k]
        st["kalshi_turns"] = st.get("kalshi_turns", 0) + 1      # ops (additive)
        self.start(k)
        return True

    def _core_owed(self, name, waiting, t):
        """sched-boot-1220 (2): the archive (flag on) does not start while a core canonical job - a slotless pick'em
        collector sharing one of its locks - is due and has not started since the reference time: this
        boot, then the end of the last exclusive run (model-forward: every collector is owed a read after its ~12-min
        freeze). At most core_first_max_s after that reference, then as before. -> True = hold the archive this tick."""
        ref = self._core_ref
        if not self.core_first or name != "archive" or t - ref >= self.core_first_max_s:
            return False
        mine = set(self.specs[name].get("locks") or ())
        for n in waiting:
            sp = self.specs.get(n) or {}
            core = sp.get("slotless") and bool(mine & set(sp.get("locks") or ()))
            if not core:
                continue
            ls = JOBS[n].get("last_start")
            if ls is None or ls < ref:
                return True
        return False

    def _handoff_holds(self, name, target, t):
        """May the heavy job `name` not start now because the hand-off target can start this tick and `name` would take
        its store lock? Only a heavy job sharing a lock with the target, and at most handoff_max_s per wait of its own (keyed by its
        scheduled start): after that it starts as before."""
        if target is None or name == target or name in self.lane:
            return False
        sp = self.specs[name]
        # only a job that would take the target's lock (a collector, another canonical writer): a board build or any job
        # on other stores never delays it - replay (test_sched_launch_1210) put the NBA board 33-42 min old otherwise
        if sp["cls"] != HEAVY or not (set(sp.get("locks") or ()) & set(self.specs[target].get("locks") or ())):
            return False
        key = JOBS[name]["next_start"]
        k0, since = self._handoff_since.get(name, (None, None))
        if k0 != key:
            self._handoff_since[name] = (key, t)
            since = t
        return t - since < self.handoff_max_s

    def _build_owed(self, name, t):
        """sched-launch-1210: the board build `name` (hold_max_s, not a collector) owes members a fresh pick'em read - its
        league's collector ended OK after the build's last start - and its last good build ended LAUNCH_BUILD_TURN_S ago
        or more (for long builds the catch-up rule counts from their slate read)."""
        spec = self.specs[name]
        if not spec.get("hold_max_s") or spec.get("collector") or not spec.get("league"):
            return False
        col = next((n for n, s in self.specs.items() if s.get("collector") and s.get("league") == spec["league"]), None)
        if col is None:
            return False
        ok, st = JOBS[col].get("last_ok_at"), JOBS[name].get("last_start")
        if ok is None or (st is not None and st >= ok):
            return False
        le = JOBS[name].get("last_exit") or {}
        done = le.get("at") if le.get("code") == 0 else None
        # Long builds read the slate at startup. Waiting another full turn
        # after completion counted those minutes twice. When fresh data is
        # waiting, measure from that read with at least five minutes of rest.
        if (self._verify_overrun(t) and done is not None and st is not None
                and le.get("ran_s", 0) >= 90 and t - done >= 300):
            return t - st >= LAUNCH_BUILD_TURN_S
        return done is None or t - done >= LAUNCH_BUILD_TURN_S

    @staticmethod
    def _deferred(name, gate):
        """r9-1204 telemetry: one count per tick for a due job that did not start, under the gate that held it."""
        d = JOBS[name].setdefault("deferred_by", {})
        with _LOCK:
            d[gate] = d.get(gate, 0) + 1

    def _event(self, ev, name, detail=None):
        self.history.append((round(self.now(), 3), ev, name, detail))
        if len(self.history) > 2000:
            del self.history[:500]

    def start(self, name):
        spec = self.specs[name]
        st = JOBS[name]
        try:
            p = spawn(spec)
        except OSError as e:
            self._finish(name, f"spawn failed: {e}", 0.0)
            return
        t = self.now()
        # r9-1204 telemetry: how late this start is against its scheduled start (on-demand jobs: since first queued)
        ns = st["next_start"] if spec["every_s"] is not None else st["queued_since"]
        late = round(max(0.0, t - ns), 3) if ns is not None else 0.0
        self.running[name] = (p, t)
        if name == "new-sports-member":
            self._member_boot_until = 0.
        st.pop("cpu_s", None)
        if self.table_path and self._next_carries(name):        # turns-1223: what this run was due for, if it is cut
            self._table.setdefault(name, {})["run_due"] = min(self._starve_ns(name), self._next_drain.get(name, t),
                                                              self._waited.get(name, t), t)
        st.pop("board_wait_since", None)
        st.pop("turn_wait_since", None)
        st.pop("deferred_carry_at", None)
        st.pop("deferred_due", None)
        st.pop("deferred_retry_until", None)
        st.pop("deferred_scan_at", None)
        self._carry.pop(name, None)                     # hist-starve-1211: the carried wait ends at the first start
        self._next_drain.pop(name, None)                # sched-sweep-1212: so does the carried drain clock
        self._waited.pop(name, None)
        st.update(pid=p.pid, starts=st["starts"] + 1, last_start=t, queued_since=None, rss_mb=None,
                  last_peak_rss_mb=0.0, late_s=late, late_max_s=max(late, st.get("late_max_s") or 0.0))
        with _LOCK:
            STATS["started"] += 1
            STATS["peak_reserved_mb"] = max(STATS["peak_reserved_mb"], self.reserved())
            STATS["lane_reserved_mb"] = self.lane_reserved()
            # r9-1204 telemetry (never read by admission): the whole declared total, lane included - at most the child
            # budget + the lane caps (1,200 + 144 MB on Standard); with the lane off it equals peak_reserved_mb
            STATS["peak_declared_mb"] = max(STATS.get("peak_declared_mb") or 0, self.reserved() + self.lane_reserved())
        self._event("start", name, {"reserved_mb": self.reserved()})

    def _tennis_board_expiring(self, t):
        """An atomic board write is the last local publication. A stat cannot
        refresh a quote. Only an existing snapshot can claim the rescue slot.
        """
        if not self.runs_path:
            return False
        folder = os.environ.get("SCOUT_EXPANSION_DATA_DIR") or Path(self.runs_path).parent / "expansion"
        try:
            stat = (Path(folder) / "tennis" / "board.json").stat()
        except (OSError, ValueError):
            return False
        return stat.st_size > 0 and t - stat.st_mtime >= 210

    def _tennis_rescue(self, name, t):
        """After normal admission has failed, let a due quote read share
        the existing serial slot if its previous publication risks expiry.
        """
        if name != "tennis-quotes" or name in self.lane or not self.lane_on:
            return False
        spec, st = self.specs[name], JOBS[name]
        if (not spec.get("rescue_lane") or spec["cls"] != LIGHT or spec.get("serial_group")
                or not self.lane.intersection({"new-sports-quotes", "new-sports-underdog"})
                or st.get("queued_since") is None or st["next_start"] > t
                or self._lane_gate(name) is not None
                or not self._tennis_board_expiring(t)):
            return False
        self.lane = self.lane | {name}
        self._borrowed_quote = name
        st["lane"] = True
        st["rescue_starts"] = st.get("rescue_starts", 0) + 1
        self.start(name)
        return True

    def _resume_archive(self, t):
        """A cleanup pass that ended with work left goes on ARCHIVE_CONTINUE_S after it, over a restart too: the start
        kept from before may be the 6 h one of a version without that rule (live 2027-01-01: 0 passes in 72 min). Only
        ever earlier, never within 2 min of the boot; the gates and the collectors' first reads are unchanged."""
        st = JOBS.get("archive") or {}
        ok = st.get("last_ok_at")
        self._archive_left = bool(archive_batch_0101_on() and self._archive_more_pending(None))
        if not st.get("enabled") or not ok or not self._archive_left:
            return
        due = max(t + 120.0, ok + ARCHIVE_CONTINUE_S)
        if due < st["next_start"]:
            st["next_start"] = due
            if st.get("next_carry"):
                st["next_carry"] = due

    def _archive_more_pending(self, last_start):
        """True when the just-finished archive pass reported more_pending=True with rows_moved>0."""
        if not self.runs_path:
            return False
        path = Path(self.runs_path).parent / "archive" / "records" / "last_pass.json"
        try:
            if not path.is_file() or path.stat().st_size > 65536:
                return False
            import json
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(doc, dict):
            return False
        if not (doc.get("finished") is True and doc.get("more_pending") is True):
            return False
        if (doc.get("rows_moved") or doc.get("rows") or 0) <= 0:
            return False
        written = doc.get("written_at")
        if last_start is not None and isinstance(written, (int, float)) and written < last_start - 5:
            return False
        return True

    def _finish(self, name, rc, ran):
        # A formerly active 180s board cannot tolerate another full 120s
        # sleep after a single 90s timeout. Capture the nonempty signal
        # before clearing its reservation. Only the next due time changes.
        retry_active_board = (name == "new-sports-member" and rc == "timeout"
                              and self._member_until > self.now()
                              and _flag_on("SPORTS_MEMBER_TIMEOUT_RETRY_1229", True))
        if name == self._borrowed_quote:
            self.lane = self.lane - {name}
            self._borrowed_quote = None
            JOBS[name]["lane"] = False
        if name == "new-sports-member":
            self._member_boot_until = 0.
            self._track_member_window(rc)
        spec, st = self.specs[name], JOBS[name]
        if spec["cls"] == EXCLUSIVE and ran > 0:
            self._core_ref = max(self._core_ref, self.now())    # sched-boot-1220 (2): core reads owed again
        st.update(pid=None, last_exit={"code": rc, "at": self.now(), "ran_s": round(ran, 1),
                                       "peak_rss_mb": st.get("last_peak_rss_mb"), "cpu_s": st.pop("cpu_s", None)})
        if ran > 0:                                     # a spawn failure (0 s) says nothing about the run time
            st["recent_ran_s"] = (list(st.get("recent_ran_s") or []) + [round(ran, 1)])[-RECENT_RUNS:]
            if spec["cls"] != LIGHT:                    # lights never block anyone: not worth a write
                self._save_runs()
        st["failures_in_a_row"] = 0 if rc == 0 else st["failures_in_a_row"] + 1
        if spec["every_s"] is None:                     # on demand: re-check the trigger after a short pause
            wait = 2.0 if rc == 0 else min(900.0, 30.0 * (2 ** min(st["failures_in_a_row"], 5)))
        else:
            every = self.every(name)
            # r9-1204: a lane job jitters from its own generator, so it takes no draw from the one every other job
            # uses - with the lane on, the other jobs run exactly as if it were not in the table (same 0.9-1.1 range)
            rnd = LANE_RANDOM if name in self.lane else random
            if spec.get("cadence"):                     # a cadence is start to start and never jitters later
                wait = max(1.0, every - ran) * (0.95 + rnd.random() * 0.05)
            else:
                wait = max(1.0, every - ran) * (0.9 + rnd.random() * 0.2)
            if rc != 0:
                back = min(6 * 3600.0, every * (2 ** min(st["failures_in_a_row"], 4)))
                if spec.get("fail_wait_max_s"):         # soccer-board-1125: a job whose output goes stale sooner than
                    back = min(back, float(spec["fail_wait_max_s"]))    # the plain back-off (quotes: rows live 300 s)
                if retry_active_board and st["failures_in_a_row"] == 1:
                    back = min(back, 15.0)
                wait = max(wait, back)
        if name == "archive" and rc == 0:
            self._archive_left = bool(archive_batch_0101_on() and self._archive_more_pending(st.get("last_start")))
            if self._archive_left:
                wait = min(wait, ARCHIVE_CONTINUE_S)
        no_quotes, retry_at = False, None
        if name=="ingest-kalshi" and rc==0:
            from . import kalshi_cycle
            # A pending retry is relative to the clock passed to recovery().
            # Adding that delay to a second clock after the database read can
            # change the saved tenth and break exact validation on reboot.
            # None leaves ordinary cadence and spent retries on the usual clock.
            checked = self.now()
            retry, no_quotes = kalshi_cycle.recovery(checked, st["last_start"], None)
            if retry is not None:
                retry_at = checked + retry
        if name=="ingest-kalshi":
            # A spawn failure also ends the prior claim, before start() can clear it.
            st.pop("deferred_scan_at", None)
            st.pop("deferred_carry_at", None)
            st.pop("deferred_due", None)
            st.pop("deferred_retry_until", None)
            st["rate_deferred"]=no_quotes
        if rc == 0 and not no_quotes:
            st["last_ok_at"] = self.now()
        if rc == 0 or ran > 0:                          # turns-1223: it ended by itself, so the row of cuts ends
            self._table.get(name, {}).pop("cuts", None)
        st["next_start"] = retry_at if retry_at is not None else self.now() + wait
        if rc == 0:
            if spec["every_s"] is not None:
                self._save_next(name)                   # sched-sweep-1212 (1): OK runs only (no-op without a runs_path)
            for nxt in (() if no_quotes else spec.get("then") or ()):  # a wholly held read has no new UI input
                ns = JOBS.get(nxt) or {}
                if ns.get("enabled") and nxt not in self.running and ns.get("next_start") is not None:
                    ns["next_start"] = min(ns["next_start"], self.now())
                    self._event("then", nxt, {"after": name})
        self._event("exit", name, {"code": rc, "ran_s": round(ran, 1), "peak_rss_mb": st.get("last_peak_rss_mb")})

    # -- one tick -------------------------------------------------------------------------------------------------
    def tick(self):
        t = self.now()
        total = 0.0
        for name, (p, t0) in list(self.running.items()):
            spec, st = self.specs[name], JOBS[name]
            rc = p.poll()
            if rc is None:
                mb = rss_mb(p.pid)
                if mb is not None:
                    total += mb
                    st["rss_mb"] = round(mb, 1)
                    st["last_peak_rss_mb"] = round(max(st["last_peak_rss_mb"] or 0.0, mb), 1)
                    st["peak_rss_mb"] = round(max(st["peak_rss_mb"], mb), 1)
                    if t - (st.get("cpu_at") or 0) >= 1:            # turns-1223 (telemetry only)
                        st["cpu_at"], used = t, cpu_s(p.pid)
                        if used is not None:
                            st["cpu_s"] = round(used, 1)
                    if mb > spec["cap_mb"]:
                        _kill(p)
                        st["over_cap"] += 1
                        with _LOCK:
                            STATS["over_cap_kills"] += 1
                        del self.running[name]
                        self._finish(name, f"killed_over_cap ({mb:.0f} > {spec['cap_mb']} MB)", t - t0)
                        continue
                if spec.get("timeout_s") and t - t0 > spec["timeout_s"]:
                    _kill(p)
                    with _LOCK:
                        STATS["timeouts"] += 1
                        STATS["recent_timeouts"] = (STATS["recent_timeouts"] + [
                            {"job": name, "at": t, "ran_s": round(t - t0, 1),
                             "peak_rss_mb": st.get("last_peak_rss_mb")}])[-10:]   # last_exit is gone after the next run
                    del self.running[name]
                    self._finish(name, "timeout", t - t0)
                continue
            del self.running[name]
            self._finish(name, rc, t - t0)
        with _LOCK:
            STATS["peak_children_rss_mb"] = round(max(STATS["peak_children_rss_mb"], total), 1)
            STATS["lane_reserved_mb"] = self.lane_reserved()
        held = None                                     # an urgent job waiting for a slot
        due = self.due()
        waiting = set(due)
        delivery = self._history_delivery(t) and "new-sports-import" in waiting
        if delivery:
            # Leave a due member refresh in front of the receiver. Existing
            # settlement, shutdown, lane and handoff rules still apply below.
            due.sort(key=lambda n: 0 if n == "new-sports-member" else
                     1 if n == "new-sports-import" else 2)
        settlement = self._settlement_turn(waiting, t)
        if settlement:
            due.sort(key=lambda n: n not in ("settle", "settle-post"))
        report_age = self._report_age(waiting, t)       # report-turn-0101: 0 with the flag off
        report = report_age >= REPORT_TURN_S and self._report_room(t, boards_ok=True)
        report_hold = REPORT_HOLD_S[0] <= report_age < REPORT_HOLD_S[1]
        archive_turn = self._archive_turn(waiting, t)
        # an exclusive job waiting for everything else to finish; one that has waited drain_s holds every start from
        # the top of the queue (urgent ones too), not only the starts after it
        excl = self._draining(due, t)
        excl_gate = "drain" if excl is not None else None   # r9-1204 telemetry: which hold (never read by admission)
        handoff = self._handoff_target(due, t)          # sched-sweep-1212 (2): None with the flag off
        daily_fills = self._daily_fills(due, t)
        kh = self._kalshi_hold                          # sched-boot-1220 (1): the exclusive job Kalshi's turn went before
        kr = self.running.get("ingest-kalshi")
        if kh is not None and (kh in self.running or kh not in waiting
                               or (kr is not None and t - kr[1] > KALSHI_TURN_RUN_MAX_S)):
            # it started, is no longer due, or the Kalshi run overran its short bound: the hold ends (the exclusive job
            # then waits for that run as for any other)
            kh = self._kalshi_hold = None
        stopping = self.stop_ev.is_set() or _service_draining()     # audit-1215 #10: no new run during a drain
        for name in due:
            spec = self.specs[name]
            if name in self.running:
                # sched-boot-1220 (1) review: started earlier in this tick by a Kalshi turn (_kalshi_before) - never
                # admitted twice, no queued_since / deferral stamped on a running job. No other path starts a job other
                # than the one being admitted, so with the flag off this never triggers.
                continue
            if self._tennis_rescue(name, t):
                continue
            if name in self.lane:
                # r9-1204 collector lane (SPORTS_COLLECTOR_LANE=1; empty when off): its own lock / lane slot and the
                # scheduler's stop only - no budget, exclusive hold, drain, held / _may_pass or yield. It never sets
                # held / excl and never counts in deferred_ticks, so no other job's admission sees it
                gate = self._lane_gate(name)
                if gate is None:
                    self.start(name)
                    continue
                if JOBS[name]["queued_since"] is None:
                    JOBS[name]["queued_since"] = t
                self._deferred(name, gate)
                continue
            if stopping:
                # audit-1215 #10: the scheduler stops (deploy SIGTERM) or the service drains for an RSS restart - the
                # same gate the lane already had; running children are still reaped above
                if JOBS[name]["queued_since"] is None:
                    JOBS[name]["queued_since"] = t
                self._deferred(name, "stopping")
                continue
            if (name in REPORT_AFTER and report_hold and REPORT_JOB not in self.running) or (
                    not (report and name == REPORT_JOB) and self._yield_blocked(name, waiting, t)):
                # e.g. settle-post (shares model-daily with settle) never takes the lock while settle is due (an aged
                # yield, SPORTS_SCHED_YIELD_AGING, never expires into a due / soon-due member-facing job either: settle
                # on Standard, where it has urgent_after_s)
                if JOBS[name]["queued_since"] is None:
                    JOBS[name]["queued_since"] = t
                self._deferred(name, "yield")
                continue
            if kh is not None and name != kh and not self._beside(spec):
                # sched-boot-1220 (1): the exclusive job keeps its place while Kalshi's ~30 s turn runs - no other heavy
                # start takes it (as during the drain); beside jobs as in the drain below
                if JOBS[name]["queued_since"] is None:
                    JOBS[name]["queued_since"] = t
                self._deferred(name, "kalshi_turn")
                continue
            if kh is not None and name != kh:
                beside = sum(self.specs[n]["cap_mb"] for n in self.running
                             if self._beside(self.specs[n]) and n not in self.lane)
                if not (self._fits(name) and beside + spec["cap_mb"] + self.specs[kh]["cap_mb"] <= self.budget):
                    if JOBS[name]["queued_since"] is None:
                        JOBS[name]["queued_since"] = t
                    self._deferred(name, self._fit_gate(name) or "kalshi_turn")
                    continue
                self.start(name)
                continue
            if self._core_owed(name, waiting, t):
                # sched-boot-1220 (2): the pick'em collectors read once after the boot before the archive's lock
                if JOBS[name]["queued_since"] is None:
                    JOBS[name]["queued_since"] = t
                self._deferred(name, "core_first")
                continue
            if handoff is not None and self._handoff_holds(name, handoff, t):
                # sched-sweep-1212 (2): the store lock stays free for the waiting hand-off target (bounded per wait)
                if JOBS[name]["queued_since"] is None:
                    JOBS[name]["queued_since"] = t
                self._deferred(name, "handoff")
                continue
            if (delivery and name == "new-sports-import" and self._delivery_fill(t)
                    and (excl is not None and "grades-daily" in self._blocking(excl)
                         or excl is None and held and "grades-daily" in self._blocking(held))
                    and self._fits(name)):
                self.start(name)
                continue
            if name in daily_fills and (excl is not None or (held and "grades-daily" in self._blocking(held))) \
                    and self._fits(name):
                self.start(name)
                continue
            if ((settlement and name in ("settle", "settle-post"))
                    or (name == "new-sports-shadow" and self._shadow_during_recovery(waiting, t, excl))) and self._fits(name):
                self.start(name)
                continue
            if excl is not None and name != excl:
                # behind a waiting exclusive job only a job that may run beside it (books, the light jobs) may start,
                # and only if the exclusive job still fits beside every such job once the others (which it waits for
                # anyway) are done - so neither ever starves the other
                beside = sum(self.specs[n]["cap_mb"] for n in self.running
                             if self._beside(self.specs[n]) and n not in self.lane)     # r9-1204: lane left out
                # Shadow is LIGHT but cannot overlap model-forward (400 + 850 MB).
                # Both shadow and the writer must leave before the exclusive fits.
                # For priority lights only, reserve against the surviving jobs.
                # _fits still counts *all* incumbents against the real budget.
                if self.daily_fill and "new-sports-shadow" in self.running \
                        and ("grades-daily" in self.running or (t < self._sheets_catchup_until
                             and ("settle" in self.running or "settle-post" in self.running))) \
                        and "new-sports-shadow" not in self.lane and name in (
                            "new-sports-member", "books", "picks-ingest", "slips-ingest", "picks-settle", "slips-settle"):
                    shadow_mb = self.specs["new-sports-shadow"]["cap_mb"]
                    if shadow_mb + self.specs[excl]["cap_mb"] > self.budget:
                        beside -= shadow_mb
                if (self._beside(spec) and self._fits(name) and
                        (beside + spec["cap_mb"] + self.specs[excl]["cap_mb"] <= self.budget
                         or (name == "new-sports-import" and excl == "model-forward"
                             and self._import_during_results(t)))):
                    self.start(name)
                    continue
                # a heavy job that ends before the running ones may take the idle heavy slot: the exclusive job
                # waits for those anyway (review 2026-11-09: the drain had stopped every board build for ~5 min with
                # one heavy slot empty while a collector finished)
                if (held is None or self._may_pass(name, held)) and self._fits(name) and \
                        self._ends_first(name, self._blocking(excl)):
                    self.start(name)
                    continue
                # sched-launch-1210: a collector / board build (hold_max_s) waits behind a waiting exclusive job at most
                # that long, then starts once it fits - once per job per exclusive wait (keyed by the exclusive job's
                # queued_since), so the exclusive job waits for at most one run of each
                hm, qs = spec.get("hold_max_s"), JOBS[name]["queued_since"]
                ep = (excl, JOBS[excl]["queued_since"])
                if hm and qs is not None and t - qs >= hm and self._hold_pass.get(name) != ep and \
                        (held is None or self._may_pass(name, held)) and self._fits(name):
                    self._hold_pass[name] = ep
                    self.start(name)
                    continue
                if JOBS[name]["queued_since"] is None:
                    JOBS[name]["queued_since"] = t
                # telemetry: a beside job that does not fit names its own gate; otherwise the hold itself
                fg = self._fit_gate(name) if self._beside(spec) else None
                self._deferred(name, fg or excl_gate or "excl_hold")
                continue
            may_pass = held is None or self._may_pass(name, held) or (archive_turn and name == "archive")
            fg = self._fit_gate(name) if may_pass else None
            if may_pass and fg is None:
                if spec["cls"] == EXCLUSIVE and self._kalshi_before(name, waiting, t):
                    # sched-boot-1220 (1, flag): Kalshi's read first; the exclusive job starts once it ends. The hold
                    # applies from THIS tick (review: with only self._kalshi_hold set, a heavy job later in the same
                    # tick's queue took the free slot and model-forward waited its whole run - 389 s for results-public)
                    kh = name
                    if JOBS[name]["queued_since"] is None:
                        JOBS[name]["queued_since"] = t
                    self._deferred(name, "kalshi_turn")
                    continue
                self.start(name)
                continue
            if JOBS[name]["queued_since"] is None:
                JOBS[name]["queued_since"] = t
            self._deferred(name, "held" if not may_pass else fg)
            with _LOCK:
                STATS["deferred_ticks"] += 1
            if self.specs[name]["cls"] == EXCLUSIVE:
                if excl is None:
                    excl = name                         # hold everything behind a waiting exclusive job (no starvation)
                    excl_gate = "excl_hold"
                continue
            if held is None and name in self._due_urgent:
                held = name                             # nothing may take the slot it is waiting for
        self._save_carry(t)                             # hist-starve-1211 (no-op without a runs_path / flag off)
        self._save_table(t)                             # turns-1223 (the same)

    def run(self):
        while not self.stop_ev.is_set():
            try:
                self.tick()
            except Exception as e:                      # noqa: BLE001 - the scheduler never dies
                sys.stderr.write(f"  sports scheduler tick failed: {type(e).__name__}: {str(e)[:200]}\n")
            self.stop_ev.wait(self.tick_s)
        self.terminate_all()

    def terminate_all(self, grace_s=None):
        """sg-stability 2026-11-20: on a stop (deploy SIGTERM) every running child first gets SIGTERM and up to grace_s
        (SPORTS_CHILD_TERM_GRACE_S, 8 s) to checkpoint and exit - the soccer / tennis history job saves its catalog and
        cursor on it - and only then the kill. Before, children were killed at once and a history run lost its
        in-memory catalog marks and cursor (the next runs re-read those summaries). -> {name: exit}."""
        grace = _env_num("SPORTS_CHILD_TERM_GRACE_S", 8.0) if grace_s is None else grace_s
        self._save_carry(self.now(), force=True)        # hist-starve-1211: the queued waits survive this restart
        self._save_table(self.now(), force=True)        # turns-1223: before the children are cut (they stay "started")
        out = {}
        procs = list(self.running.items())
        for _name, (p, _t0) in procs:
            try:
                p.terminate()
            except Exception:                           # noqa: BLE001 - already gone
                pass
        deadline = time.monotonic() + max(0.0, grace)
        for name, (p, t0) in procs:
            rc = None
            try:
                rc = p.wait(max(0.0, deadline - time.monotonic()))
            except Exception:                           # noqa: BLE001 - TimeoutExpired: killed below
                _kill(p)
            self.running.pop(name, None)
            out[name] = "stopped" if rc is None else f"stopped (exit {rc})"
            self._finish(name, out[name], 0.0)          # 0.0: a cut run never enters recent_ran_s (fill-in rule)
        self._note_lane()
        return out

    def stop(self):
        self.stop_ev.set()


def _service_draining():
    """True while the sports service drains for a restart (service.py _STATE["draining"]: SIGTERM, or its RSS over the
    self-restart ceiling). Read from the already-loaded module only - the scheduler never imports the service - so
    in tests / the replay (no service module loaded) it is False. Production runs `python -m sports.service`, so the
    live module is __main__ (its __spec__.name is sports.service); an imported sports.service is checked too."""
    try:
        for key in ("__main__", "sports.service"):
            mod = sys.modules.get(key)
            if mod is None:
                continue
            spec = getattr(mod, "__spec__", None)
            if key == "__main__" and getattr(spec, "name", None) != "sports.service":
                continue
            st = getattr(mod, "_STATE", None)
            if isinstance(st, dict) and st.get("draining"):
                return True
    except Exception:                                   # noqa: BLE001 - never stops the scheduler
        pass
    return False


def _job_copy(v):
    d = dict(v)
    if isinstance(d.get("deferred_by"), dict):          # r9-1204: the scheduler thread updates it in place
        with _LOCK:
            d["deferred_by"] = dict(d["deferred_by"])
    return d


def state():
    with _LOCK:
        s = dict(STATS)
    mem = memory_mb()
    return {"budget_mb": budget_mb(mem), "memory_mb": mem, "memory_source": memory_source(),
            "cap_scale": round(cap_scale(mem), 3), "max_heavy": max_heavy(mem), "stats": s, "cpu": cpu_state(),
            "jobs": {k: _job_copy(v) for k, v in JOBS.items()}}
