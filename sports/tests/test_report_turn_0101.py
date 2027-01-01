"""report-turn-0101: model-report gets its turn before the service's 10,800 s alarm (sports/scheduler.py _report_turn).

The replay runs the production job table on one shared processor. Run times, processor seconds and peaks are the live ones of
2026-12-31 22:21 / 23:09Z (sports admin answer); the seconds "when alone" were fitted so that the replay gives those run
times back. results-public, model-report and the archive jobs had no processor reading: their figures are a guess."""
import hashlib
import json
import socket
from types import SimpleNamespace

import pytest

from sports import scheduler as sched
from sports.tests import sched_sim as sim

FLAG, MEMBER = "SPORTS_REPORT_TURN_0101", "new-sports-member"
LIVE_DIGEST = "9b7bbb0c02df4eac"
BOARDS = (MEMBER, "ui-snapshots-nba", "ui-snapshots-nfl", "soccer-quotes", "tennis-quotes")    # MEMBER: hockey, college, ...
# job -> (seconds alone, processor seconds, its last three live run times)
LIVE = {
    "prebuilt": (2.6, .6, [4., 3.7, 2.2]), "ui-snapshots-nba": (78.8, 20.3, [70.6, 123.4, 65.9]),
    "ui-snapshots-nfl": (151.6, 25.1, [135.4, 182.2, 137.7]), "sheets": (34., 9.6, [49.9, 42.5, 21.3]),
    "results-public": (353., 80., [329.1, 313., 468.2]), "mapping-audit": (193.7, 15.3, [201.4, 202.2, 146.7]),
    "slips-ingest": (1., .1, [2.4, 1.5, 1.5]), "ingest-nba": (199.6, 15.8, [219.6, 198.9, 160.7]),
    "ingest-nfl": (201.5, 19.6, [237.4, 198.1, 169.5]), "books": (217.5, 21., [233., 251.3, 193.7]),
    "ingest-kalshi": (32.7, 5.3, [37.6, 28.2, 30.5]), "settle": (2.3, .6, [381.2, 2.9, 7.2]),
    "settle-post": (189.8, 6.4, [200.5, 213.3, 171.]), "results-ledger": (163.9, 91.5, [343.9, 15.1, 374.6]),
    "pregame-news": (5.3, 1.3, [5.3, 6.3, 7.]), "picks-ingest": (1.1, .1, [1.5, 2.7, 1.4]),
    "picks-settle": (1.9, .3, [3.1, 3.1, .8]), "player-context": (107.1, 23.4, [95.5, 71., 129.7]),
    "games-backfill": (2.7, .8, [4.5, 3.3, 2.5]), "slips-settle": (3.1, .5, [2.8, 3.7, 4.9]),
    "grades-daily": (7.4, .9, [14.2, 4.5, 5.8]), "model-forward": (368.5, 55., [390.2, 318.6, 388.7]),
    "model-report": (319.7, 50., [276.9, 302.7, 307.8]), "history": (147.3, 8.8, [165., 126.3, 145.8]),
    "archive": (526.9, 90., [579., 581.5, 543.]), "archive-verify": (596., 120., [48.6, 845.9, 880.9]),
    "soccer-quotes": (6.6, 4.9, [8.9, 11.7, 13.7]), "soccer-history": (151.2, 25.1, [170.3, 158.7, 145.2]),
    "soccer-learning": (39.5, 6.7, [39.6, 42.2, 43.7]), "tennis-quotes": (6.1, 1.1, [10.6, 5.7, 4.4]),
    "tennis-history": (45.6, 12.8, [40., 63.3, 46.3]), "tennis-learning": (21.7, 3.3, [19., 27.3, 23.2]),
    "new-sports-import": (2., 1.9, [3.3, 6.2, 2.]), "new-sports-history": (10.5, 5.4, [8., 4.8, 33.1]),
    "new-sports-quotes": (5.3, .7, [1.3, 12.4, 3.9]), "new-sports-underdog": (2.9, 1.1, [1.9, 8.3, 1.3]),
    "new-sports-shadow": (140.3, 21.3, [149.2, 131.8, 146.8]), MEMBER: (46.3, 13.1, [51.2, 52.7, 46.2]),
}
CAPS = {"settle": 600, "mapping-audit": 450, "ui-snapshots-nba": 640, "ui-snapshots-nfl": 540, "ingest-nba": 320,
        "books": 108, "model-forward": 850, "soccer-history": 216, "new-sports-shadow": 400, MEMBER: 180}
NIGHT = {"gameday:nba": 180., "gameday:nfl": 300., "kalshi": 3600., "books": 60.}              # as live at 23:09Z
DAY = {"gameday:nba": 300., "gameday:nfl": 600., "kalshi": 3600., "books": 60.}
SETTLE = (191., 37.1, 3000.)            # a settle with real work: seconds alone, processor seconds, how often
WEB = .20                               # the web service's own part of the processor
START_H = 22                            # the replay begins at 22:00 UTC; games start 23:00 - 03:00


def games_near(hour):
    return (START_H + hour) % 24 in (22, 23, 0, 1, 2)


def play(mod, tmp, seed, on=True, hours=6., hang=None, fail=(), tick_s=1., **kw):
    """One replay. hang: (job, which run of it) never ends; fail: jobs that end with exit code 1 each time."""
    nth = {}

    class Child(sim.CpuChild):
        def __init__(self, name, work, share, peak):
            super().__init__(name, work, share, peak)
            if name == "settle" and work > 60:
                self.share = SETTLE[1] / SETTLE[0]
            nth[name] = nth.get(name, 0) + 1
            if (name, nth[name]) == hang:
                self.left = self.total = 1e9

        def step(self, dt, load):
            super().step(dt, load + WEB)
            if self.rc == 0 and self.name in fail:
                self.rc = 1
    most = {"caps": 0}

    def watch(sch, t, _out):
        now = NIGHT if games_near(int(t // 3600)) else DAY
        mod.cadence_every = lambda cad, *_: now[cad[0] if cad[0] != "gameday" else f"gameday:{cad[1][0]}"]
        most["caps"] = max(most["caps"], sum(sch.specs[n]["cap_mb"] for n in sch.running))

    def no_socket(*_a, **_k):
        raise AssertionError("the replay never opens a connection")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(socket.socket, "connect", no_socket)
        mp.setattr(mod, "cpu_s", lambda pid: None)
        mp.setattr(sim, "CpuChild", Child)
        mp.setattr(sim, "NIGHT_CPU", {n: min(1., c / w) for n, (w, c, _r) in LIVE.items()})
        mp.setattr(sim, "NIGHT_1223_CADENCE", NIGHT)
        files = {"scheduler_runs.json": {n: r for n, (_w, _c, r) in LIVE.items()},
                 "scheduler_table.json": {"v": 1, "at": sim.T0, "model": None, "jobs": {
                     "archive": {"due": sim.T0 + 9600}, "archive-verify": {"due": sim.T0 + 50000}}}}
        r = sim.night(mod, tmp, hours=hours, seed=seed, work={n: v[0] for n, v in LIVE.items()}, spread=.05, tick_s=tick_s,
                      env={FLAG: "1" if on else "0"}, files=files, full={"settle": (SETTLE[0], SETTLE[2])}, watch=watch, **kw)
    r["caps"] = most["caps"]
    r["ok_gap"] = {n: max(b - a for a, b in zip(e, e[1:])) for n in r["gap"]
                   for e in [[0.] + [b for _a, b in good(r, n)] + [r["end"]]]}
    return r


def good(r, n):
    return [(a, b) for a, (b, c) in zip(r["starts"].get(n, []), r["ends"].get(n, [])) if c == 0]


def ages(r, n):
    """Per hour (mean, greatest) age in seconds of the board job `n` wrote, counted from the start of the run that wrote it."""
    done, i, cur, by = good(r, n), 0, 0., {}
    for t in range(0, int(r["end"]), 5):
        while i < len(done) and done[i][1] <= t:
            cur, i = done[i][0], i + 1
        by.setdefault(t // 3600, []).append(t - cur)
    return {h: (sum(v) / len(v), max(v)) for h, v in by.items()}


def digest(r):
    rows = sorted((n, round(a, 1), round(b, 1), str(c)) for n in r["starts"] for a, (b, c) in zip(r["starts"][n], r["ends"].get(n, [])))
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def limit_s(spec):
    """The age at which the service raises its own alarm for a job without success (service.alerts)."""
    from sports import service
    return service._job_limit(spec["name"], max(3 * spec["every_s"], spec["every_s"] + (spec.get("timeout_s") or 0), 1800))


# ------------------------------------------------------------------------------------------------------ single decisions
REPORT = sched.REPORT_JOB


@pytest.fixture
def moment(tmp_path, monkeypatch):
    """history is due, as on most live ticks; model-report ended `age` seconds ago."""
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    monkeypatch.setattr(sched, "cpu_s", lambda pid: None)
    clock = [sim.T0]

    def build(age, on="1", running=(MEMBER,), board_age=300., collector_age=300., member_due_in=60.,
              due=("history",), report_overdue=None, yield_aging="1"):
        monkeypatch.setenv(FLAG, on)
        monkeypatch.setenv("SPORTS_SCHED_YIELD_AGING", yield_aging)
        s = sched.Scheduler(jobs=sched.default_jobs(), now=lambda: clock[0], runs_path=tmp_path / "runs.json")
        for n, st in sched.JOBS.items():
            st["next_start"] = clock[0] + 9e5
            st["recent_ran_s"] = list(LIVE.get(n, (0, 0, []))[2])
            st["last_ok_at"] = clock[0] - 300
        for n in due:
            sched.JOBS[n]["next_start"] = clock[0] - 30
        ov = (age - 3600) if report_overdue is None else report_overdue
        sched.JOBS[REPORT].update(next_start=clock[0] - ov, last_ok_at=clock[0] - age)
        sched.JOBS["ui-snapshots-nba"]["last_ok_at"] = clock[0] - board_age
        sched.JOBS["ingest-nba"]["last_ok_at"] = clock[0] - collector_age
        sched.JOBS[MEMBER]["next_start"] = clock[0] + member_due_in
        for n in running:
            s.running[n] = (sim.FakeChild(clock, 1e6), clock[0] - 30)
        monkeypatch.setattr(sched, "spawn", lambda spec: sim.FakeChild(clock, 50))
        s.tick()
        build.running = set(s.running)
        return REPORT in s.running
    with sim._Patched(sched, sim.prod_env(sim.NIGHT_1223_ENV), 101, NIGHT):
        yield build


def test_from_its_turn_on_it_no_longer_gives_way(moment):
    assert not moment(sched.REPORT_TURN_S - 10)         # before that: yields to history as on live
    assert moment(sched.REPORT_TURN_S + 10)
    assert not moment(12700., on="0")                   # live 2027-01-01 05:53Z: still waiting, 12,792 s old
    assert not moment(sched.REPORT_TURN_S + 10, yield_aging="0")  # SPORTS_SCHED_YIELD_AGING=0 disables report_turn


def test_it_never_takes_a_board_or_collector_past_its_limit(moment):
    assert not moment(9000., board_age=1800. - 307.8 - 2 * 123.4 + 1)
    assert moment(9000., board_age=1800. - 307.8 - 2 * 123.4 - 1)
    assert not moment(9000., collector_age=1150. - 307.8 - 2 * 219.6 + 1)
    assert moment(9000., collector_age=1150. - 307.8 - 2 * 219.6 - 1)
    assert not moment(9000., running=(MEMBER, "settle-post"))              # the same store lock
    assert not moment(9000., running=(MEMBER, "ui-snapshots-nba"))         # 640 + 180 + 450 > 1,200


@pytest.mark.parametrize("due_in", [-5., 0., .1, 30.])
def test_it_never_starts_just_before_the_hockey_boards_turn(moment, due_in):
    """Only while that job runs: not when it is due, nor a moment before."""
    assert not moment(9000., running=(), member_due_in=due_in)
    assert moment(9000., running=(MEMBER,), member_due_in=due_in)


@pytest.mark.parametrize("job", ["results-ledger", "history", "player-context"])
def test_maintenance_waits_for_it_for_a_bounded_time_only(moment, job):
    first, last = sched.REPORT_HOLD_S
    started = lambda age, **kw: (moment(age, running=("settle-post",), due=(job,), report_overdue=30., **kw),
                                 job in moment.running)[1]  # noqa: E731
    assert started(first - 10) and not started(first + 10) and not started(last - 10) and started(last + 10)
    assert started(first + 10, on="0")
    # Collector near limit also releases report_hold so maintenance / boards are never held on stale collectors
    assert started(first + 10, collector_age=1150. - 307.8 - 2 * 219.6 + 1)


def test_no_board_price_reader_or_settle_waits_for_it(moment):
    for job in ("settle", "ui-snapshots-nfl", "ingest-nba", "books", "new-sports-shadow"):
        moment(sched.REPORT_HOLD_S[0] + 10, running=(), due=(job,))
        assert job in moment.running, job
    # settle wins ahead of model-report when not starved (no _report_turn queue jump ahead of settle)
    assert not moment(sched.REPORT_HOLD_S[0] + 10, running=(MEMBER,), due=("settle",), report_overdue=30.)
    assert "settle" in moment.running
    assert sched.REPORT_HOLD_S[1] - sched.REPORT_HOLD_S[0] <= 3000
    assert not sched.REPORT_AFTER & {MEMBER, "settle", "model-forward", "sheets", "prebuilt", "soccer-quotes", "tennis-quotes"}


# ---------------------------------------------------------------------------------------------------- the replayed days
@pytest.fixture(scope="module")
def days_off(tmp_path_factory):
    """48 h with two game nights, flag off."""
    return play(sched, tmp_path_factory.mktemp("days_off"), 41, on=False, hours=48., tick_s=2.)


@pytest.fixture(scope="module")
def days_on(tmp_path_factory):
    """48 h with two game nights, flag on."""
    return play(sched, tmp_path_factory.mktemp("days_on"), 41, on=True, hours=48., tick_s=2.)


def test_over_two_days_off_breaches_report_limit(days_off):
    assert days_off["ok_gap"][REPORT] > 10800


def test_over_two_days_the_report_stays_inside_its_limit_and_the_boards_as_fresh(days_off, days_on):
    was, now = days_off, days_on
    assert limit_s(dict(now["specs"][REPORT], name=REPORT)) == 10800
    assert was["ok_gap"][REPORT] > 10800 > now["ok_gap"][REPORT]
    mean = lambda r, b, i: sum(v[i] for v in ages(r, b).values()) / 48                                        # noqa: E731
    for b in BOARDS:
        assert mean(now, b, 0) <= 1.04 * mean(was, b, 0), b                # the average age
        assert mean(now, b, 1) <= 1.08 * mean(was, b, 1), b                # the greatest age of an hour, on average
    assert now["reserved_ok"] and now["heavy_ok"] and now["locks_ok"]


def test_switched_off_every_start_is_the_one_before(tmp_path):
    """Starts and ends of 4 h with a restart, recorded with the scheduler of e96e7a3f4."""
    r = play(sched, tmp_path, 7, on=False, hours=4., restarts=(7000,))
    assert digest(r) == LIVE_DIGEST
