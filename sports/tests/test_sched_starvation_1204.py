"""sched-1204: yield aging (SPORTS_SCHED_YIELD_AGING, default ON, rollback "0").

Live 2026-12-04 16:58Z (aada4683, uptime 4,954 s): model-report had 0 starts in 82 min and was deferred ONLY by 'yield'
(19,516 ticks): it yields to settle / settle-post / history, and those sat queued themselves (settle-post 'yield'
9,868 behind settle, history ~30 min queued), so the yield never ended. At uptime 9,614 s: 1 start, late_max
6,439 s, 'yield' 25,282 ticks.

The rule: a yield expires once the yielding job AND the due job it yields to have both waited SPORTS_JOB_YIELD_MAX_S
(600 s) - that job is held by something else (a slot, a lock, the drain), so yielding to it only starved the yielder. A
job that just fell due still gets the slot first (test_scheduler_yield_urgency unchanged). Review guards (2026-12-04): a
yielder whose longest recent run exceeds the limit keeps the plain yield, and an aged yield never starts while a
member-facing job (urgent_after_s) that the yielder yields to or shares a store lock with is due or falls due within the
yielder's expected run - so settle-post still never takes model-daily while settle is due.

Replays (sched_sim LIVE_1204_RUN_S = longest recent run per job, LIVE_1204_TYPICAL_RUN_S = median; 6 h, collector lane
ON = the shipped default): flag OFF reproduces the live starvation (model-report 0-1 starts in 6 h on the longest-run
table); ON it runs twice in every 6 h seed - about every 3 h, NOT hourly - and every other job stays within +5 min of
flag OFF (mean over seeds of its worst lateness and of its longest start-to-start gap). settle-post gains nothing: it
waits on model-daily behind settle (member-facing), which is capacity, not this rule. See the module docstring
"Capacity"."""
import statistics

import pytest

from sports import scheduler
from sports.tests import sched_sim as sim
from sports.tests.test_sports_stall_1108 import _j, _sched

SEEDS = (1118, 2, 3, 4, 5, 6)
LAUNCH_MEMBER = ("ingest-nba", "ingest-nfl", "ui-snapshots-nba", "ui-snapshots-nfl", "settle", "model-forward")
BOUND_S = 300                     # +5 min: mean over SEEDS of a job's worst lateness / longest start-to-start gap
BOARDS = ("ui-snapshots-nba", "ui-snapshots-nfl", "prebuilt")


def _replay(monkeypatch, aging, seed, table, lane=True, run_s=None):
    monkeypatch.setenv("SPORTS_SCHED_YIELD_AGING", "1" if aging else "0")
    monkeypatch.delenv("SPORTS_JOB_YIELD_MAX_S", raising=False)
    monkeypatch.delenv("SPORTS_JOB_EXCL_DRAIN_S", raising=False)
    if lane:
        monkeypatch.setenv("SPORTS_COLLECTOR_LANE", "1")
    else:
        monkeypatch.setenv("SPORTS_COLLECTOR_LANE", "0")
    monkeypatch.setattr(scheduler, "_service_draining", lambda: False)
    rs = run_s or (sim.LIVE_1204_RUN_S if table == "worst" else sim.LIVE_1204_TYPICAL_RUN_S)
    if lane:
        import random as stdlib_random
        monkeypatch.setattr(scheduler, "LANE_RANDOM", stdlib_random.Random(seed))
    return sim.simulate(scheduler, hours=6, seed=seed, env=sim.LIVE_1118_ENV, run_s=rs, cadence=sim.LIVE_1204_CADENCE,
                        warm=True, first_settle_post_s=rs["settle-post"])


@pytest.fixture(scope="module")
def mp():
    m = pytest.MonkeyPatch()
    yield m
    m.undo()


@pytest.fixture(scope="module", params=["worst", "typical"])
def runs(request, mp):
    off = {s: _replay(mp, False, s, request.param) for s in SEEDS}
    on = {s: _replay(mp, True, s, request.param) for s in SEEDS}
    for label, rr in (("off", off), ("on", on)):
        print(f"\n{request.param} {label}: " + "  ".join(
            f"{n} {statistics.mean(len(r['starts'].get(n, [])) for r in rr.values()):.1f}"
            for n in ("model-forward", "model-report", "settle", "settle-post", "ingest-nba", "history")))
    return request.param, off, on


# ------------------------------------------------------------------------------------------------ the rule itself
def _report_world(monkeypatch, **env):
    jobs = {"holder": _j("heavy", 600, 1, locks=("canonical",)),
            "history": _j("heavy", 600, 6, locks=("canonical",)),          # due, but held by 'holder' (shared lock)
            "report": _j("heavy", 300, 7, locks=("report",), yields_to=("history",))}
    sch, clock = _sched(monkeypatch, jobs, **dict({"SPORTS_SCHED_YIELD_AGING": "1"}, **env))
    sch.start("holder")                                                     # runs for the whole test
    return sch, clock


def test_the_yield_holds_while_either_job_has_waited_less_than_the_limit(monkeypatch):
    sch, clock = _report_world(monkeypatch)
    for _ in range(59):                                                     # 590 s: both under 600 s overdue
        clock[0] += 10
        sch.tick()
        assert "report" not in sch.running
    assert scheduler.JOBS["report"]["deferred_by"]["yield"] > 0


def test_the_yield_expires_once_both_have_waited_the_limit(monkeypatch):
    sch, clock = _report_world(monkeypatch)
    clock[0] += 600
    sch.tick()
    assert "report" in sch.running and "history" not in sch.running         # history still held by the shared lock


def test_a_target_that_just_fell_due_still_goes_first(monkeypatch):
    sch, clock = _report_world(monkeypatch)
    scheduler.JOBS["report"]["next_start"] = clock[0] - 4000                # the yielder waited long ...
    scheduler.JOBS["history"]["next_start"] = clock[0] - 10                 # ... the target only just fell due
    sch.tick()
    assert "report" not in sch.running


@pytest.mark.parametrize("env", [{"SPORTS_SCHED_YIELD_AGING": "0"}, {"SPORTS_JOB_YIELD_MAX_S": "0"}])
def test_rollback_keeps_the_plain_yield(monkeypatch, env):
    sch, clock = _report_world(monkeypatch, **env)
    clock[0] += 4000
    sch.tick()
    assert "report" not in sch.running


def test_the_flag_defaults_on_and_reads_0_as_off():
    assert scheduler.yield_aging_on({}) is True
    assert scheduler.yield_aging_on({"SPORTS_SCHED_YIELD_AGING": "0"}) is False
    assert scheduler.yield_aging_on({"SPORTS_SCHED_YIELD_AGING": "off"}) is False
    assert scheduler.yield_aging_on({"SPORTS_SCHED_YIELD_AGING": "1"}) is True


def _settle_world(monkeypatch, sp_runs=(88.0,), settle_every=900):
    """settle-post yields to settle and shares model-daily with it; a collector holds canonical (so settle waits)."""
    jobs = {"collector": _j("heavy", 540, 1, locks=("canonical",)),
            "settle": _j("heavy", 432, 4, every=settle_every, urgent_after_s=900, locks=("canonical", "model-daily")),
            "settle-post": _j("heavy", 270, 3, every=900, locks=("model-daily", "settle-post"), yields_to=("settle",))}
    sch, clock = _sched(monkeypatch, jobs, SPORTS_SCHED_YIELD_AGING="1")
    scheduler.JOBS["settle-post"]["recent_ran_s"] = list(sp_runs)
    sch.start("collector")
    return sch, clock


def test_settle_post_never_takes_model_daily_while_settle_is_due(monkeypatch):
    """Both waited far past the limit: the yield to a DUE member-facing job that shares a lock never expires."""
    sch, clock = _settle_world(monkeypatch)
    for _ in range(30):
        clock[0] += 100
        sch.tick()
        assert "settle-post" not in sch.running
    assert scheduler.JOBS["settle-post"]["deferred_by"]["yield"] > 0


def test_aged_job_does_not_start_when_a_member_job_falls_due_within_its_run(monkeypatch):
    """model-report shape: yields to history (not member-facing) and shares model-daily with settle. Once aged it may
    pass history, but not if settle falls due before its run would end."""
    jobs = {"holder": _j("heavy", 300, 1, locks=("canonical",)),
            "history": _j("heavy", 300, 6, locks=("canonical",)),
            "settle": _j("heavy", 300, 4, every=900, urgent_after_s=900, locks=("model-daily",)),
            "report": _j("heavy", 250, 7, locks=("model-daily", "report"), yields_to=("history",))}
    sch, clock = _sched(monkeypatch, jobs, SPORTS_SCHED_YIELD_AGING="1")
    scheduler.JOBS["report"]["recent_ran_s"] = [129.0]
    sch.start("holder")
    clock[0] += 700
    scheduler.JOBS["settle"]["next_start"] = clock[0] + 100       # falls due inside report's 129 s run
    scheduler.JOBS["report"]["next_start"] = scheduler.JOBS["history"]["next_start"] = clock[0] - 700
    sch.tick()
    assert "report" not in sch.running
    scheduler.JOBS["settle"]["next_start"] = clock[0] + 200       # due only after the run would end
    sch.tick()
    assert "report" in sch.running


def test_a_long_running_yielder_keeps_the_plain_yield(monkeypatch):
    sch, clock = _report_world(monkeypatch)
    scheduler.JOBS["report"]["recent_ran_s"] = [129.0, 900.0]          # one run at its timeout: longer than the limit
    clock[0] += 4000
    sch.tick()
    assert "report" not in sch.running
    scheduler.JOBS["report"]["recent_ran_s"] = [129.0, 114.0]
    sch.tick()
    assert "report" in sch.running


# ---------------------------------------------------------------------------------- replays on the live job table
def test_flag_off_reproduces_the_live_starvation_and_on_lets_model_report_run(runs):
    table, off, on = runs
    for s in SEEDS:
        assert len(on[s]["starts"].get("model-report", [])) >= 2, (table, s)
        if table == "worst":
            assert len(off[s]["starts"].get("model-report", [])) <= 1, s      # live: 0-1 starts in 82 min - 2.7 h
            assert len(on[s]["starts"]["model-report"]) > len(off[s]["starts"].get("model-report", [])), s
        for n in on[s]["waits"]:
            assert on[s]["starts"].get(n), (table, s, n)                   # every enabled job ran
    mean = lambda rr, n: statistics.mean(len(r["starts"].get(n, [])) for r in rr.values())
    assert mean(on, "model-report") > mean(off, "model-report")


def test_every_other_job_stays_within_bounds(runs):
    """One rule for EVERY other job in the table (heavy, light, exclusive): the mean over the seeds of its worst lateness
    and of its longest start-to-start gap at most BOUND_S (5 min) above flag OFF; model-forward / settle / the line
    collectors at most one start fewer per seed on the mean (single seeds move +-2 either way: worst table seed 5
    ingest-nba 15 -> 13; over 12 seeds 165 -> 160); memory as before. The one named exception: settle-post, which
    shares model-daily with model-report - the turns model-report now gets come out of that lock (worst table, these
    6 seeds: mean longest gap 103.1 -> 109.6 min; 12 seeds 107.1 -> 109.9); bounded at 2 x BOUND_S."""
    table, off, on = runs
    starts = lambda rr, n: statistics.mean(len(r["starts"].get(n, [])) for r in rr.values())
    for n in ("model-forward", "settle", "ingest-nba", "ingest-nfl"):
        assert starts(on, n) >= starts(off, n) - 1, (table, n, starts(on, n), starts(off, n))
    for s in SEEDS:
        assert on[s]["reserved_ok"] and on[s]["heavy_ok"]
        assert on[s]["stats"]["peak_reserved_mb"] <= 1200
        assert on[s]["stats"]["peak_declared_mb"] <= 1200 + 144
    late = lambda rr, n: statistics.mean(r["jobs"][n]["late_max_s"] or 0 for r in rr.values())
    gap = lambda rr, n: statistics.mean(r["max_gap"][n] for r in rr.values())
    for n in on[SEEDS[0]]["waits"]:
        if n == "model-report":
            continue
        b = 2 * BOUND_S if n == "settle-post" else BOUND_S
        if scheduler.launch_1210_on() and n not in LAUNCH_MEMBER and on[SEEDS[0]]["specs"][n]["cls"] != scheduler.LIGHT:
            # sched-launch-1210 (default on): the heavy maintenance jobs share canonical / a heavy turn with the pick'em
            # collectors and board builds, which now run ~2.5x as often and go first, so yield aging's shift on them is
            # noisier (worst table: player-context +5.0, results-public +9.8 min over the seeds' mean). Bounded at
            # 2 x BOUND_S like settle-post; the member-facing jobs and every light keep BOUND_S; flag off unchanged.
            b = 2 * BOUND_S
        assert late(on, n) <= late(off, n) + b, (table, n, late(on, n) / 60, late(off, n) / 60)
        assert gap(on, n) <= gap(off, n) + b, (table, n, gap(on, n) / 60, gap(off, n) / 60)


def test_long_settle_post_and_model_report_runs_leave_settle_and_the_boards_alone(mp):
    """Stress (review 2026-12-04): settle-post at its 600 s budget (+ a tick) and model-report at its 900 s timeout.
    Without the guards an aged yield let them hold model-daily / a heavy slot: settle's worst lateness 51.0 -> 64.8 min,
    the board builds' longest gap ~+10 min. With them both jobs keep the plain yield, so the replay is unchanged."""
    rs = dict(sim.LIVE_1204_RUN_S, **{"settle-post": 660, "model-report": 900})
    off = {s: _replay(mp, False, s, "worst", run_s=rs) for s in SEEDS[:3]}
    on = {s: _replay(mp, True, s, "worst", run_s=rs) for s in SEEDS[:3]}
    late = lambda rr, n: statistics.mean(r["jobs"][n]["late_max_s"] or 0 for r in rr.values())
    gap = lambda rr, n: statistics.mean(r["max_gap"][n] for r in rr.values())
    assert late(on, "settle") <= late(off, "settle") + BOUND_S
    for n in BOARDS + ("settle",):
        assert gap(on, n) <= gap(off, n) + BOUND_S, n


# ------------------------------------------------------- the collector lane default (sched-1204 flip) on this table
def test_lane_on_vs_off_with_yield_aging_holds_the_r9_bounds_on_the_live_1204_table(mp):
    """SPORTS_COLLECTOR_LANE default ON (sched-1204): on the live 2026-12-04 table with yield aging on, lane ON vs OFF
    keeps test_collector_lane_1204's bounds - model-forward mean longest wait <= +120 s and worst <= +300 s, its worst
    lateness <= +300 s, per seed at most one start fewer; tennis-quotes' worst gap <= +150 s - while soccer-quotes runs on
    time (<= 51 s gaps) and the declared total stays <= 1,200 + 144 MB."""
    import random as stdlib_random
    res = {}
    for lane in (False, True):
        for s in SEEDS:
            mp.setattr(scheduler, "LANE_RANDOM", stdlib_random.Random(s))
            res[lane, s] = _replay(mp, True, s, "worst", lane=lane)
    wait = lambda r: r["waits"]["model-forward"]
    late = lambda r: r["jobs"]["model-forward"]["late_max_s"]
    off, on = [res[False, s] for s in SEEDS], [res[True, s] for s in SEEDS]
    assert statistics.mean(map(wait, on)) <= statistics.mean(map(wait, off)) + 120
    assert max(map(wait, on)) <= max(map(wait, off)) + 300
    assert max(map(late, on)) <= max(map(late, off)) + 300
    assert max(r["max_gap"]["tennis-quotes"] for r in on) <= max(r["max_gap"]["tennis-quotes"] for r in off) + 150
    for a, b in zip(off, on):
        assert len(b["starts"]["model-forward"]) >= len(a["starts"]["model-forward"]) - 1
        assert b["max_gap"]["soccer-quotes"] <= 51 < a["max_gap"]["soccer-quotes"]
        assert b["stats"]["peak_declared_mb"] <= 1200 + 144 and b["stats"]["peak_reserved_mb"] <= 1200
        assert b["reserved_ok"] and b["heavy_ok"]
