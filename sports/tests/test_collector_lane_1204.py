"""r9-1204: the collector lane for soccer-quotes (SPORTS_COLLECTOR_LANE, DEFAULT OFF) and the always-on admission
telemetry (deferred_by per gate, late_s / late_max_s, stats.lane_reserved_mb).

The 13 block states are the queued soccer-quotes samples of 2026-12-04 09:40-10:07Z (live ops every 20 s on c2c02a2,
cs2_scout_ops/logs/r9_1204/r9_scan_of_snap_samples.json: the running children + declared caps, and how long
model-forward had been queued). They are rebuilt here on the PRODUCTION job table (Standard 2 GB, owner budget 1,200 MB,
soccer + tennis on, cap_scale 1.8), so the caps are the live ones (soccer-quotes 144, model-forward 850, ...).

Every test pins SPORTS_COLLECTOR_LANE itself, so the file passes with the variable unset or =1 outside."""
import sys
import types

import pytest

from sports import scheduler
from sports.tests import sched_sim as sim

_REAL_SERVICE_DRAINING = scheduler._service_draining
T = 1_796_378_437.0                     # 2026-12-04 10:00:36Z (the first exclusive-hold sample)
FAR = 10 ** 7

# (sample, soccer-quotes queued s, model-forward queued s or None, running {job: running_s}) - r9_scan_of_snap_samples
R9_STATES = [
    ("094413", 2.1, None, {"ui-snapshots-nfl": 60, "books": 10, "archive": 300, "tennis-learning": 5}),
    ("100036", 10.7, 443, {"books": 10, "results-ledger": 100, "archive-verify": 100, "soccer-history": 20}),
    ("100056", 30.7, 463, {"books": 30, "results-ledger": 120, "archive-verify": 120, "soccer-history": 40}),
    ("100116", 50.7, 483, {"books": 50, "results-ledger": 140, "archive-verify": 140, "soccer-history": 60}),
    ("100136", 71.7, 504, {"books": 5, "results-ledger": 160, "archive-verify": 160, "soccer-history": 80}),
    ("100156", 90.7, 523, {"results-ledger": 180, "archive-verify": 180, "soccer-history": 100}),
    ("100256", 0.9, 584, {"books": 10, "results-ledger": 240, "archive-verify": 240, "tennis-history": 20}),
    ("100317", 19.9, 603, {"books": 30, "results-ledger": 260, "archive-verify": 260, "tennis-history": 40}),
    ("100337", 39.9, 623, {"results-ledger": 280, "archive-verify": 280, "tennis-history": 60}),
    ("100557", 3.9, 763, {"results-ledger": 420, "archive-verify": 420, "soccer-history": 10}),
    ("100617", 23.9, 783, {"results-ledger": 440, "archive-verify": 440, "soccer-history": 30}),
    ("100637", 43.9, 803, {"results-ledger": 460, "archive-verify": 460, "soccer-history": 50}),
    ("100657", 64.9, 824, {"books": 10, "results-ledger": 480, "archive-verify": 480, "soccer-history": 70}),
]
# the live reserved total of each sample (the scan's "res"), checked against the rebuilt state
R9_RESERVED = {"094413": 1188, "100036": 810, "100056": 810, "100116": 810, "100136": 810, "100156": 702,
               "100256": 810, "100317": 810, "100337": 702, "100557": 702, "100617": 702, "100637": 702,
               "100657": 810}


class FakeProc:
    n = 0

    def __init__(self, rc=None):
        FakeProc.n += 1
        self.pid, self.rc, self.killed = 70000 + FakeProc.n, rc, False

    def poll(self):
        return self.rc

    def kill(self):
        self.killed, self.rc = True, -9

    def wait(self, *_a):
        return self.rc

    def terminate(self):
        self.rc = -15


def _env(monkeypatch, lane):
    for k, v in sim.prod_env(sim.LIVE_1118_ENV).items():
        if v == "":
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    monkeypatch.delenv("SPORTS_JOB_SETTLE_CAP_MB", raising=False)
    monkeypatch.delenv("SPORTS_JOB_EXCL_DRAIN_S", raising=False)
    if lane:
        monkeypatch.setenv("SPORTS_COLLECTOR_LANE", "1")
    else:
        monkeypatch.delenv("SPORTS_COLLECTOR_LANE", raising=False)


def _patch(monkeypatch, rss=10.0):
    monkeypatch.setattr(scheduler, "JOBS", {})
    monkeypatch.setattr(scheduler, "STATS", {k: (0 if isinstance(v, (int, float)) else ([] if isinstance(v, list) else v))
                                             for k, v in scheduler.STATS.items()})
    monkeypatch.setattr(scheduler, "rss_mb", lambda pid: rss)
    monkeypatch.setattr(scheduler, "spawn", lambda spec: FakeProc())
    monkeypatch.setattr(scheduler, "cadence_every", lambda cad, t, root=None: 60.0)
    monkeypatch.setattr(scheduler, "random", types.SimpleNamespace(random=lambda: 0.5))   # jitter x1.0
    monkeypatch.setattr(scheduler, "LANE_RANDOM", types.SimpleNamespace(random=lambda: 0.5))
    monkeypatch.setattr(scheduler, "_service_draining", lambda: False)


def _prod(monkeypatch, lane, clock):
    """The production scheduler (live job table) on a fake clock, nothing due."""
    _env(monkeypatch, lane)
    _patch(monkeypatch)
    jobs = scheduler.default_jobs()
    sch = scheduler.Scheduler(jobs=jobs, now=lambda: clock[0])
    for n in jobs:
        scheduler.JOBS[n]["next_start"] = clock[0] + FAR
    return sch


def _r9_state(monkeypatch, lane, sample):
    _name, q, mfq, running = sample
    clock = [T]
    sch = _prod(monkeypatch, lane, clock)
    for n, ran in running.items():
        sch.running[n] = (FakeProc(), clock[0] - ran)
    scheduler.JOBS["soccer-quotes"]["next_start"] = clock[0] - q
    if mfq is not None:
        scheduler.JOBS["model-forward"]["next_start"] = clock[0] - mfq
        scheduler.JOBS["model-forward"]["queued_since"] = clock[0] - mfq
    return sch, clock


def _gate_counts(name):
    return {k: v for k, v in scheduler.JOBS[name]["deferred_by"].items() if v}


# ------------------------------------------------------------------------------------------------ the 13 R9 states
def test_the_rebuilt_states_carry_the_live_caps_and_reserved_totals(monkeypatch):
    for sample in R9_STATES:
        sch, _c = _r9_state(monkeypatch, False, sample)
        assert sch.budget == 1200 and sch.specs["soccer-quotes"]["cap_mb"] == 144
        assert sch.specs["model-forward"]["cap_mb"] == 850 and sch.specs["soccer-quotes"].get("lane") is True
        assert not sch.specs["tennis-quotes"].get("lane")                   # tennis stays on the normal path
        assert sch.reserved() == R9_RESERVED[sample[0]], sample[0]
        assert sch.lane == frozenset()                                      # flag off: no lane job


@pytest.mark.parametrize("sample", R9_STATES, ids=[s[0] for s in R9_STATES])
def test_flag_off_soccer_waits_in_every_r9_state_with_the_gate_that_held_it(monkeypatch, sample):
    """Flag OFF (today): soccer-quotes is deferred in all 13 states; the plain-budget sample counts 'budget', the
    exclusive-hold samples 'excl_hold' while model-forward has waited < 600 s and 'drain' from 600 s."""
    sch, _c = _r9_state(monkeypatch, False, sample)
    before = set(sch.running)
    sch.tick()
    assert "soccer-quotes" not in sch.running
    assert set(sch.running) == before                                        # nothing else started either
    mfq = sample[2]
    want = "budget" if mfq is None else ("drain" if mfq >= 600 else "excl_hold")
    assert _gate_counts("soccer-quotes") == {want: 1}, (sample[0], _gate_counts("soccer-quotes"))
    if mfq is not None:
        assert _gate_counts("model-forward") == {"excl_waits": 1}           # it waits for the two heavies
    assert scheduler.JOBS["soccer-quotes"]["queued_since"] == T
    assert scheduler.STATS["lane_reserved_mb"] == 0 and scheduler.STATS["collector_lane"] == 0


@pytest.mark.parametrize("sample", R9_STATES, ids=[s[0] for s in R9_STATES])
def test_flag_on_soccer_starts_in_every_r9_state_and_nothing_else_changes(monkeypatch, sample):
    off, _c = _r9_state(monkeypatch, False, sample)
    off.tick()
    off_running, off_mf = set(off.running), dict(scheduler.JOBS["model-forward"])
    on, _c = _r9_state(monkeypatch, True, sample)
    on.tick()
    assert "soccer-quotes" in on.running
    assert set(on.running) - {"soccer-quotes"} == off_running               # every other decision as with the lane off
    mf = scheduler.JOBS["model-forward"]
    assert (mf["queued_since"], mf["next_start"], mf["starts"]) == (off_mf["queued_since"], off_mf["next_start"],
                                                                     off_mf["starts"])
    assert _gate_counts("soccer-quotes") == {}
    assert scheduler.JOBS["soccer-quotes"]["late_s"] == pytest.approx(sample[1], abs=1e-3)
    assert scheduler.STATS["lane_reserved_mb"] == 144 and scheduler.STATS["collector_lane"] == 1
    assert on.reserved() == R9_RESERVED[sample[0]]                          # the lane cap is outside the budget sum
    assert scheduler.STATS["peak_reserved_mb"] <= on.budget


# ------------------------------------------------------------------------------------------- model-forward unchanged
def _mf_states():
    """States around model-forward: due with heavies running / with only lights running / with a lane child running."""
    return [
        ({"results-ledger": 100, "books": 5}, None),
        ({"books": 5, "soccer-history": 5}, None),
        ({"books": 5, "soccer-history": 5, "tennis-learning": 5}, None),
        ({"books": 5, "soccer-history": 5}, "soccer-quotes"),               # 108 + 216 + 144 + 850 > 1,200 when counted
        ({"tennis-history": 5}, "soccer-quotes"),
        ({}, "soccer-quotes"),
        ({"archive": 50}, "soccer-quotes"),
    ]


@pytest.mark.parametrize("state", _mf_states())
def test_model_forward_admission_is_the_same_with_the_lane_on_as_without_the_lane_child(monkeypatch, state):
    """Per state: model-forward's decision with the lane ON equals its decision with the lane OFF and the lane child
    not running - the lane child is invisible to it - and equals the lane-OFF decision whenever soccer is not running."""
    running, lane_child = state
    out = {}
    for lane, with_child in ((False, False), (True, False), (True, True)):
        if with_child and not lane_child:
            continue
        clock = [T]
        sch = _prod(monkeypatch, lane, clock)
        for n, ran in running.items():
            sch.running[n] = (FakeProc(), clock[0] - ran)
        if with_child:
            sch.running[lane_child] = (FakeProc(), clock[0] - 2)
        scheduler.JOBS["model-forward"]["next_start"] = clock[0] - 650
        scheduler.JOBS["model-forward"]["queued_since"] = clock[0] - 650
        sch.tick()
        out[(lane, with_child)] = ("model-forward" in sch.running, _gate_counts("model-forward"))
    assert out[(True, False)] == out[(False, False)], out
    if (True, True) in out:
        assert out[(True, True)] == out[(False, False)], out


def _episode(monkeypatch, lane):
    """The R9 hold episode on the production table: results-ledger / archive-verify run on, model-forward is due, soccer
    + its history / learning and books cycle. Returns (model-forward start, soccer starts, soccer max running)."""
    clock = [T]
    sch = _prod(monkeypatch, lane, clock)
    ends = {}

    def spawn(spec):
        name = next(n for n, s in sch.specs.items() if s is spec)
        p = FakeProc()
        ends[p.pid] = clock[0] + {"soccer-quotes": 5, "soccer-history": 60, "tennis-history": 50, "books": 30,
                                  "tennis-quotes": 5, "soccer-learning": 20, "tennis-learning": 8,
                                  "model-forward": 300}.get(name, 30)
        p.poll = lambda p=p: p.rc if p.rc is not None else (0 if clock[0] >= ends[p.pid] else None)
        return p
    monkeypatch.setattr(scheduler, "spawn", spawn)
    for n, end_in in (("results-ledger", 400), ("archive-verify", 240)):
        p = FakeProc()
        ends[p.pid] = clock[0] + end_in
        p.poll = lambda p=p: 0 if clock[0] >= ends[p.pid] else None
        sch.running[n] = (p, clock[0] - 100)
    for n in ("soccer-quotes", "soccer-history", "tennis-history", "books", "tennis-quotes", "soccer-learning",
              "tennis-learning"):
        scheduler.JOBS[n]["next_start"] = clock[0]
    scheduler.JOBS["model-forward"]["next_start"] = clock[0] - 300
    scheduler.JOBS["model-forward"]["queued_since"] = clock[0] - 300
    mf_start, soccer = None, []
    for _ in range(int(900 / 0.25)):
        before = set(sch.running)
        sch.tick()
        if "soccer-quotes" in set(sch.running) - before:
            soccer.append(clock[0] - T)
        if "model-forward" in sch.running and mf_start is None:
            mf_start = clock[0] - T
        clock[0] += 0.25
    return mf_start, soccer, sch


def test_the_r9_episode_model_forward_starts_at_the_same_time_and_soccer_keeps_its_cadence(monkeypatch):
    mf_off, soccer_off, _s = _episode(monkeypatch, False)
    mf_on, soccer_on, sch = _episode(monkeypatch, True)
    assert mf_off is not None and mf_on == mf_off                           # model-forward: same start, lane on or off
    gaps_on = [b - a for a, b in zip(soccer_on, soccer_on[1:])]
    gaps_off = [b - a for a, b in zip([0.0] + soccer_off, soccer_off)]
    assert max(gaps_on) <= 45 + 0.5 and len(soccer_on) >= 15                # every 45 s through the wait and the run
    assert max(gaps_off) >= 90                                              # today: held while model-forward waits (90 s)
    assert scheduler.JOBS["soccer-quotes"]["late_max_s"] <= 0.25 + 1e-9


@pytest.mark.parametrize("seed", [1118, 2])
def test_full_replay_with_the_lane_on_every_other_job_runs_as_if_soccer_quotes_did_not_exist(monkeypatch, seed):
    """6 h on the 2026-11-18 live run times with the real (seeded) jitter: with the lane ON, every non-lane job starts at
    exactly the times it starts when soccer-quotes is not in the table at all - the lane child takes no admission room
    and no draw from the shared jitter generator (it has its own, LANE_RANDOM)."""
    import random as stdlib_random

    def run(lane, drop):
        _env(monkeypatch, lane)
        monkeypatch.setattr(scheduler, "_service_draining", lambda: False)
        monkeypatch.setattr(scheduler, "LANE_RANDOM", stdlib_random.Random(seed))
        hook = (lambda J: {k: v for k, v in J.items() if k != "soccer-quotes"}) if drop else None
        return sim.simulate(scheduler, hours=6, seed=seed, env=sim.LIVE_1118_ENV, run_s=sim.LIVE_1118_RUN_S,
                            cadence=sim.LIVE_1118_CADENCE, warm=True, jobs_hook=hook)
    on, absent = run(True, False), run(False, True)
    others = lambda r: {k: v for k, v in r["starts"].items() if k != "soccer-quotes"}
    assert others(on) == others(absent)
    assert on["reserved_ok"] and on["heavy_ok"]
    assert on["max_gap"]["soccer-quotes"] <= 51                             # 45 s x jitter <= 1.1 (40 s wait), 1 s ticks
    assert on["jobs"]["soccer-quotes"]["late_max_s"] <= 1.0 + 1e-9
    starts = on["starts"]["soccer-quotes"]
    ends = [t for t, _c in on["ends"]["soccer-quotes"]]
    assert all(e <= s for e, s in zip(ends, starts[1:]))                    # never two soccer-quotes runs at once


# ----------------------------------------------------------------------------------------- lane rules kept
def _lane_only(monkeypatch, lane=True):
    clock = [T]
    sch = _prod(monkeypatch, lane, clock)
    scheduler.JOBS["soccer-quotes"]["next_start"] = clock[0]
    return sch, clock


def test_never_two_soccer_runs_and_a_held_lock_keeps_it_waiting(monkeypatch):
    sch, clock = _lane_only(monkeypatch)
    sch.tick()
    assert "soccer-quotes" in sch.running
    first = sch.running["soccer-quotes"][0]
    clock[0] += 60                                                          # due again on the clock, still running
    scheduler.JOBS["soccer-quotes"]["next_start"] = clock[0] - 10
    sch.tick()
    assert sch.running["soccer-quotes"][0] is first and scheduler.JOBS["soccer-quotes"]["starts"] == 1
    first.rc = 0
    # a job holding its lock (none does in production; the rule is generic) keeps it waiting
    sch.specs["tennis-quotes"] = dict(sch.specs["tennis-quotes"], locks=("soccer-quotes",))
    sch.running["tennis-quotes"] = (FakeProc(), clock[0])
    clock[0] += 0.25
    sch.tick()
    scheduler.JOBS["soccer-quotes"]["next_start"] = clock[0]
    clock[0] += 0.25
    sch.tick()
    assert "soccer-quotes" not in sch.running and _gate_counts("soccer-quotes") == {"lane_busy": 1}
    del sch.running["tennis-quotes"]
    clock[0] += 0.25
    sch.tick()
    assert "soccer-quotes" in sch.running


def test_fail_wait_holds_the_lane_job_exactly_as_before(monkeypatch):
    for lane in (False, True):
        sch, clock = _lane_only(monkeypatch, lane)
        sch.tick()
        p = sch.running["soccer-quotes"][0]
        clock[0] += 3
        p.rc = 1
        sch.tick()                                                          # exit 1: back-off, capped at 120 s
        assert scheduler.JOBS["soccer-quotes"]["failures_in_a_row"] == 1
        ns = scheduler.JOBS["soccer-quotes"]["next_start"]
        assert ns == pytest.approx(clock[0] + 90.0)                         # 45 x 2 (1st failure), under the 120 cap
        clock[0] = ns - 0.5
        sch.tick()
        assert "soccer-quotes" not in sch.running
        clock[0] = ns
        sch.tick()
        assert "soccer-quotes" in sch.running


def test_the_lane_never_starts_while_the_scheduler_stops_or_the_service_drains(monkeypatch):
    sch, clock = _lane_only(monkeypatch)
    sch.stop()                                                              # a deploy's SIGTERM (service._stop_children)
    sch.tick()
    assert "soccer-quotes" not in sch.running and _gate_counts("soccer-quotes") == {"stopping": 1}
    # the service draining for a restart (rss_over_max / SIGTERM): read from the loaded module, never imported
    sch, clock = _lane_only(monkeypatch)
    monkeypatch.setattr(scheduler, "_service_draining", _REAL_SERVICE_DRAINING)
    svc = types.SimpleNamespace(_STATE={"draining": True})
    monkeypatch.setitem(sys.modules, "sports.service", svc)
    sch.tick()
    assert "soccer-quotes" not in sch.running and _gate_counts("soccer-quotes") == {"stopping": 1}
    svc._STATE["draining"] = False
    sch.tick()
    assert "soccer-quotes" in sch.running


def test_the_draining_check_reads_the_service_run_as_main(monkeypatch):
    """Production starts `python -m sports.service`: the live _STATE is on __main__ (spec name sports.service)."""
    monkeypatch.delitem(sys.modules, "sports.service", raising=False)
    main = types.SimpleNamespace(__spec__=types.SimpleNamespace(name="sports.service"), _STATE={"draining": False})
    monkeypatch.setitem(sys.modules, "__main__", main)
    assert _REAL_SERVICE_DRAINING() is False
    main._STATE["draining"] = True
    assert _REAL_SERVICE_DRAINING() is True
    main.__spec__ = types.SimpleNamespace(name="pytest")                    # another program's __main__: ignored
    assert _REAL_SERVICE_DRAINING() is False


@pytest.mark.parametrize("lane", [False, True])
def test_a_lane_child_over_its_cap_is_killed_and_a_hung_one_times_out_as_before(monkeypatch, lane):
    sch, clock = _lane_only(monkeypatch, lane)
    sch.tick()
    p = sch.running["soccer-quotes"][0]
    monkeypatch.setattr(scheduler, "rss_mb", lambda pid: 150.0)             # > the 144 MB cap
    clock[0] += 1
    sch.tick()
    st = scheduler.JOBS["soccer-quotes"]
    assert p.killed and "soccer-quotes" not in sch.running and st["over_cap"] == 1
    assert str(st["last_exit"]["code"]).startswith("killed_over_cap (150 > 144 MB)")
    assert scheduler.STATS["over_cap_kills"] == 1 and scheduler.STATS["peak_children_rss_mb"] >= 150
    assert st["next_start"] == pytest.approx(clock[0] + 90.0)               # failure back-off as before
    monkeypatch.setattr(scheduler, "rss_mb", lambda pid: 50.0)
    clock[0] = st["next_start"]
    sch.tick()
    p = sch.running["soccer-quotes"][0]
    clock[0] += 90.5                                                        # past timeout_s 90
    sch.tick()
    assert p.killed and st["last_exit"]["code"] == "timeout" and scheduler.STATS["timeouts"] == 1
    assert scheduler.STATS["lane_reserved_mb"] == 0


def test_the_lane_child_still_counts_in_measured_memory(monkeypatch):
    sch, clock = _lane_only(monkeypatch)
    sch.running["books"] = (FakeProc(), clock[0])
    monkeypatch.setattr(scheduler, "rss_mb", lambda pid: 40.0)
    sch.tick()
    clock[0] += 0.25
    sch.tick()
    assert scheduler.STATS["peak_children_rss_mb"] == 80.0                  # books + soccer, measured
    assert sch.reserved() == 108 and sch.lane_reserved() == 144


# ------------------------------------------------------------------------------------------------- telemetry
def _j(cls, cap, prio, every=60, **kw):
    return dict(argv=["x"], every_s=every, timeout_s=10_000, flag="SPORTS_API", cap_mb=cap, cls=cls, prio=prio, **kw)


def _small(monkeypatch, jobs, budget=1200, max_heavy=2):
    monkeypatch.delenv("SPORTS_COLLECTOR_LANE", raising=False)
    monkeypatch.delenv("SPORTS_JOB_EXCL_DRAIN_S", raising=False)
    monkeypatch.setenv("SPORTS_API", "1")
    _patch(monkeypatch, rss=1.0)
    clock = [T]
    sch = scheduler.Scheduler(jobs=jobs, budget=budget, now=lambda: clock[0], max_heavy_n=max_heavy)
    for n in jobs:
        scheduler.JOBS[n]["next_start"] = clock[0] + FAR
    return sch, clock


def test_deferred_by_names_each_gate(monkeypatch):
    jobs = {"h1": _j("heavy", 100, 1, locks=("a",)), "h2": _j("heavy", 100, 1, locks=("b",)),
            "h3": _j("heavy", 100, 3, locks=("c",)), "hl": _j("heavy", 100, 3, locks=("a",)),
            "big": _j("light", 1100, 3), "g1": _j("light", 10, 3, serial_group="g"), "g2": _j("light", 10, 3, serial_group="g"),
            "x": _j("exclusive", 500, 5), "s": _j("heavy", 50, 4, locks=("s",)), "sp": _j("heavy", 50, 5, locks=("sp",),
                                                                                         yields_to=("s",))}
    sch, clock = _small(monkeypatch, jobs)
    for n in ("h1", "h2", "g1"):
        sch.running[n] = (FakeProc(), clock[0])
    for n in ("h3", "hl", "big", "g2"):
        scheduler.JOBS[n]["next_start"] = clock[0]
    sch.tick()
    assert _gate_counts("h3") == {"heavy_slot": 1} and _gate_counts("big") == {"budget": 1}
    assert _gate_counts("g2") == {"serial_group": 1} and _gate_counts("hl") == {"heavy_slot": 1}
    del sch.running["h2"]
    scheduler.JOBS["h3"]["next_start"] = clock[0] + FAR
    sch.tick()
    assert _gate_counts("hl") == {"heavy_slot": 1, "lock": 1}               # shares lock "a" with h1
    # yield
    for n in ("hl", "big", "g2"):
        scheduler.JOBS[n]["next_start"] = clock[0] + FAR
    sch.running["h2"] = (FakeProc(), clock[0])
    scheduler.JOBS["s"]["next_start"] = scheduler.JOBS["sp"]["next_start"] = clock[0]
    sch.tick()
    assert _gate_counts("sp") == {"yield": 1} and _gate_counts("s") == {"heavy_slot": 1}
    # an exclusive job waits for the heavies (excl_waits), then holds a later heavy start (excl_hold), then drains
    for n in ("s", "sp"):
        scheduler.JOBS[n]["next_start"] = clock[0] + FAR
    del sch.running["h2"]
    scheduler.JOBS["x"]["next_start"] = clock[0] - 1000
    scheduler.JOBS["h3"]["next_start"] = clock[0]
    sch.tick()
    assert _gate_counts("x") == {"excl_waits": 1} and _gate_counts("h3") == {"heavy_slot": 1, "excl_hold": 1}
    clock[0] += 700
    sch.tick()
    assert _gate_counts("h3") == {"heavy_slot": 1, "excl_hold": 1, "drain": 1}
    for n in ("h1", "g1"):
        del sch.running[n]
    sch.tick()
    assert "x" in sch.running
    scheduler.JOBS["h1"]["next_start"] = clock[0]
    scheduler.JOBS["h3"]["next_start"] = clock[0] + FAR
    sch.tick()
    assert _gate_counts("h1") == {"exclusive_running": 1}
    assert scheduler.JOBS["x"]["late_s"] == pytest.approx(1700.0)           # start minus its scheduled start
    assert scheduler.JOBS["x"]["late_max_s"] == pytest.approx(1700.0)


def test_held_gate_counts_a_job_that_may_not_pass_an_urgent_one(monkeypatch):
    jobs = {"run1": _j("heavy", 100, 1, locks=("a",)), "run2": _j("heavy", 100, 1, locks=("b",)),
            "urgent": _j("heavy", 100, 1, locks=("u",), urgent_after_s=10), "later": _j("heavy", 100, 6, locks=("l",))}
    sch, clock = _small(monkeypatch, jobs)
    for n in ("run1", "run2"):
        sch.running[n] = (FakeProc(), clock[0])
    scheduler.JOBS["urgent"]["next_start"] = clock[0] - 100
    scheduler.JOBS["later"]["next_start"] = clock[0]
    sch.tick()
    assert _gate_counts("urgent") == {"heavy_slot": 1} and _gate_counts("later") == {"held": 1}


def test_late_s_is_start_minus_scheduled_start_and_late_max_keeps_the_worst(monkeypatch):
    jobs = {"a": _j("light", 10, 1, every=60)}
    sch, clock = _small(monkeypatch, jobs)
    scheduler.JOBS["a"]["next_start"] = clock[0] - 12.5
    sch.tick()
    assert scheduler.JOBS["a"]["late_s"] == 12.5 and scheduler.JOBS["a"]["late_max_s"] == 12.5
    sch.running["a"][0].rc = 0
    clock[0] += 1
    sch.tick()
    clock[0] = scheduler.JOBS["a"]["next_start"] + 2
    sch.tick()
    assert scheduler.JOBS["a"]["late_s"] == 2.0 and scheduler.JOBS["a"]["late_max_s"] == 12.5


def test_ops_state_is_additive_and_copies_the_counters(monkeypatch):
    sch, clock = _lane_only(monkeypatch, lane=True)
    sch.tick()
    st = scheduler.state()
    old_job_keys = {"enabled", "flag", "cls", "cap_mb", "every_s", "timeout_s", "prio", "pid", "starts", "last_start",
                    "last_exit", "failures_in_a_row", "over_cap", "rss_mb", "peak_rss_mb", "last_peak_rss_mb",
                    "last_ok_at", "next_start", "queued_since", "recent_ran_s"}
    old_stats = {"started", "over_cap_kills", "timeouts", "deferred_ticks", "peak_reserved_mb", "peak_children_rss_mb",
                 "recent_timeouts"}
    job = st["jobs"]["soccer-quotes"]
    assert old_job_keys <= set(job) and set(job) - old_job_keys == {"lane", "deferred_by", "late_s", "late_max_s"}
    assert old_stats <= set(st["stats"]) and set(st["stats"]) - old_stats == {"lane_reserved_mb", "collector_lane"}
    assert set(job["deferred_by"]) == set(scheduler.DEFER_GATES) and job["lane"] is True
    assert st["stats"]["lane_reserved_mb"] == 144 and st["stats"]["collector_lane"] == 1
    assert {"budget_mb", "memory_mb", "memory_source", "cap_scale", "max_heavy", "stats", "jobs"} == set(st)
    job["deferred_by"]["budget"] = 99                                       # a copy: the live counters are untouched
    assert scheduler.JOBS["soccer-quotes"]["deferred_by"]["budget"] == 0


def test_the_flag_reads_1_as_on_and_defaults_off(monkeypatch):
    assert scheduler.collector_lane_on({}) is False
    assert scheduler.collector_lane_on({"SPORTS_COLLECTOR_LANE": "0"}) is False
    assert scheduler.collector_lane_on({"SPORTS_COLLECTOR_LANE": "1"}) is True
    clock = [T]
    sch = _prod(monkeypatch, False, clock)
    assert sch.lane == frozenset() and scheduler.JOBS["soccer-quotes"]["lane"] is False
    sch = _prod(monkeypatch, True, clock)
    assert sch.lane == frozenset({"soccer-quotes"}) and scheduler.JOBS["tennis-quotes"]["lane"] is False
