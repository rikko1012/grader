"""sched-1204: yield aging (SPORTS_SCHED_YIELD_AGING, default ON, rollback "0").

Live 2026-12-04 16:58Z (aada4683, uptime 4,954 s): model-report had 0 starts in 82 min and was deferred ONLY by 'yield'
(19,516 ticks): it yields to settle / settle-post / history, and those sat queued themselves (settle-post 'yield'
9,868 behind settle, history ~30 min queued), so the yield never ended. settle-post: 1 start, deferred by 'yield' 9,868.

The rule: a yield expires once the yielding job AND the due job it yields to have both waited SPORTS_JOB_YIELD_MAX_S
(600 s) - that job is held by something else (a slot, a lock, the drain), so yielding to it only starved the yielder. A
job that just fell due still gets the slot first (test_scheduler_yield_urgency unchanged).

Replays (sched_sim LIVE_1204_RUN_S = longest recent run per job, LIVE_1204_TYPICAL_RUN_S = median; 6 h): flag OFF
reproduces the live 0 model-report starts; ON model-report runs (2-4 times in 6 h - NOT hourly) and settle-post runs
more often, while every other job stays inside the bounds below. What it does NOT do: the heavy lane is oversubscribed (see the module docstring
"Capacity"), so jobs that are not urgent still wait for the 1-h starve rule; no ordering rule changes that."""
import statistics

import pytest

from sports import scheduler
from sports.tests import sched_sim as sim
from sports.tests.test_sports_stall_1108 import _j, _sched

SEEDS = (1118, 2, 3)
BOARDS = ("ui-snapshots-nba", "ui-snapshots-nfl", "prebuilt")


def _replay(monkeypatch, aging, seed, table, lane=False):
    monkeypatch.setenv("SPORTS_SCHED_YIELD_AGING", "1" if aging else "0")
    monkeypatch.delenv("SPORTS_JOB_YIELD_MAX_S", raising=False)
    monkeypatch.delenv("SPORTS_JOB_EXCL_DRAIN_S", raising=False)
    if lane:
        monkeypatch.setenv("SPORTS_COLLECTOR_LANE", "1")
    else:
        monkeypatch.setenv("SPORTS_COLLECTOR_LANE", "0")
    monkeypatch.setattr(scheduler, "_service_draining", lambda: False)
    rs = sim.LIVE_1204_RUN_S if table == "worst" else sim.LIVE_1204_TYPICAL_RUN_S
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


def test_settle_post_still_never_runs_beside_settle(monkeypatch):
    jobs = {"collector": _j("heavy", 540, 1, locks=("canonical",)),
            "settle": _j("heavy", 432, 4, locks=("canonical", "model-daily")),
            "settle-post": _j("heavy", 270, 3, locks=("model-daily", "settle-post"), yields_to=("settle",))}
    sch, clock = _sched(monkeypatch, jobs, SPORTS_SCHED_YIELD_AGING="1")
    sch.start("collector")
    clock[0] += 700                                                         # both waited past the limit
    sch.tick()
    assert "settle-post" in sch.running                                     # the yield expired: it uses the slot
    sch.running["collector"][0].rc = 0
    clock[0] += 1
    sch.tick()
    assert "settle" not in sch.running                                      # model-daily: settle waits for it
    sch.running["settle-post"][0].rc = 0
    clock[0] += 1
    sch.tick()
    assert "settle" in sch.running


# ---------------------------------------------------------------------------------- replays on the live job table
def test_flag_off_reproduces_the_live_starvation_and_on_lets_model_report_run(runs):
    table, off, on = runs
    for s in SEEDS:
        if table == "worst":
            assert off[s]["starts"].get("model-report", []) == [], s        # live: 0 starts in 82 min
        assert len(on[s]["starts"].get("model-report", [])) >= 2, (table, s)
        assert len(on[s]["starts"].get("model-report", [])) > len(off[s]["starts"].get("model-report", [])), (table, s)
        for n in on[s]["waits"]:
            assert on[s]["starts"].get(n), (table, s, n)                   # every enabled job ran
    mean = lambda rr, n: statistics.mean(len(r["starts"].get(n, [])) for r in rr.values())
    assert mean(on, "settle-post") >= mean(off, "settle-post")


def test_every_other_job_stays_within_bounds(runs):
    """Starts move both ways once model-report / settle-post take turns. Bounded, not pinned: per seed at most one
    start fewer for model-forward / settle / the collectors; over the seeds the worst lateness of model-forward, the
    collectors and settle at most 5 min above flag OFF, and the board builds' / prebuilt's mean longest gap at most
    5 min above."""
    table, off, on = runs
    for s in SEEDS:
        for n in ("model-forward", "settle", "ingest-nba", "ingest-nfl"):
            assert len(on[s]["starts"][n]) >= len(off[s]["starts"][n]) - 1, (table, s, n)
        assert on[s]["reserved_ok"] and on[s]["heavy_ok"]
        assert on[s]["stats"]["peak_reserved_mb"] <= 1200
    worst = lambda rr, n: max(r["jobs"][n]["late_max_s"] or 0 for r in rr.values())
    for n in ("model-forward", "settle", "ingest-nba", "ingest-nfl"):
        assert worst(on, n) <= worst(off, n) + 300, (table, n, worst(on, n), worst(off, n))
    gap = lambda rr, n: statistics.mean(r["max_gap"][n] for r in rr.values())
    for n in BOARDS:
        assert gap(on, n) <= gap(off, n) + 300, (table, n, gap(on, n) / 60, gap(off, n) / 60)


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
