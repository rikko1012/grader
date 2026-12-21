"""Replay the 21 Dec mixed cheap-check/full grades-daily incident. Synthetic children only."""
import random
from itertools import combinations

from sports import kalshi_window, scheduler as m
from sports.tests import sched_sim as sim
from sports.tests.test_sched_sweep_1212 import LIVE_1212B_ENV


# Sanitized recent runtime triples in seconds. Replay the last run for each job,
# except the daily writer's later checks. No visibility of the long pass at boot.
RUNS = {
    "prebuilt": (100.4, 106.3, 140.3), "ui-snapshots-nba": (78.9, 108.4, 68.7),
    "ui-snapshots-nfl": (34.3, 47.8, 40.1), "sheets": (16.8, 69.7, 93.6),
    "results-public": (322.1, 264.8, 292.1), "mapping-audit": (75.8, 71.0, 58.6),
    "slips-ingest": (0.8, 0.5, 1.7), "ingest-nba": (123.2, 115.7, 100.1),
    "ingest-nfl": (105.9, 108.1, 98.6), "books": (97.5, 68.4, 39.6),
    "ingest-kalshi": (4.8, 11.9, 11.9), "settle": (191.5, 1.0, 189.4),
    "settle-post": (206.1, 168.5, 208.9), "results-ledger": (53.0, 80.9, 98.3),
    "pregame-news": (3.8, 34.4, 1.8), "picks-ingest": (0.5, 1.1, 0.8),
    "picks-settle": (1.1, 1.8, 1.1), "player-context": (36.5, 31.4, 22.9),
    "games-backfill": (1.0, 1.1, 3.2), "slips-settle": (1.3, 1.3, 2.6),
    "grades-daily": (4.1, 3.4, 1539.3), "model-forward": (355.4, 583.3, 466.0),
    "model-report": (245.0, 278.5, 240.6), "history": (50.6, 73.1, 75.0),
    "archive": (507.8, 208.7, 127.5), "archive-verify": (1143.1, 197.4, 180.7),
    "soccer-quotes": (3.4, 2.1, 3.5), "soccer-history": (88.2, 68.5, 72.4),
    "soccer-learning": (16.5, 18.4, 16.6), "tennis-quotes": (2.1, 1.9, 2.4),
    "tennis-history": (31.7, 32.3, 31.4), "tennis-learning": (9.8, 9.4, 8.3),
    "new-sports-import": (24.6, 25.0, 24.8), "new-sports-history": (18.6, 6.5, 20.2),
    "new-sports-quotes": (5.5, 2.2, 2.3), "new-sports-underdog": (1.8, 4.3, 1.3),
    "new-sports-shadow": (83.9, 91.1, 112.5), "new-sports-member": (20.5, 33.0, 16.7),
}
HORIZON = 132 * 60
BOARDS = ("ui-snapshots-nba", "ui-snapshots-nfl", "ingest-nba", "ingest-nfl")


def replay(mp, enabled=True, daily_s=1539.3, tick=1., seed=1118):
    clock = [sim.T0]
    starts = {}
    env = sim.prod_env(dict(LIVE_1212B_ENV, SPORTS_SCHED_DAILY_FILL=str(int(enabled))))
    mp.setattr(m, "_service_draining", lambda: False)
    mp.setattr(kalshi_window, "waiting", lambda *_: False)
    mp.setattr(m, "LANE_RANDOM", random.Random(seed))
    with sim._Patched(m, env, seed, {"gameday:nba": 300., "gameday:nfl": 300.}):
        specs = m.default_jobs()

        def spawn(spec):
            name = next(k for k, v in specs.items() if v is spec)
            duration = RUNS[name][-1]
            if name == "grades-daily":
                duration = 4 if starts.get(name) else daily_s
            starts.setdefault(name, []).append(clock[0] - sim.T0)
            return sim.FakeChild(clock, duration)

        m.spawn = spawn
        sch = m.Scheduler(jobs=specs, now=lambda: clock[0], tick_s=tick)
        # Emulate a current receipt after each successful member build.
        sch._track_member_window = lambda rc: setattr(sch, "_member_until", clock[0] + 180)
        assert sch.budget == 1200 and sch.max_heavy == 2 and sch.daily_fill == enabled
        for name, rec in RUNS.items():
            m.JOBS[name]["recent_ran_s"] = list(rec[:-1] if name == "grades-daily" else rec)
        while clock[0] < sim.T0 + HORIZON:
            sch.tick()
            assert sch.reserved() <= sch.budget
            heavy = [specs[n] for n in sch.running if specs[n]["cls"] == m.HEAVY]
            assert sum(not s.get("slotless") for s in heavy) <= sch.max_heavy
            assert all(sch._pairable(a, b) for a, b in combinations(heavy, 2))
            if "model-forward" in sch.running:
                assert not any(not sch._beside(s) for s in heavy)
            clock[0] += tick
    return starts


def gap(starts, name):
    times = [0, *starts[name], HORIZON]
    return max(b - a for a, b in zip(times, times[1:]))


def test_daily_overrun_uses_idle_slot_and_drains_backlog(monkeypatch):
    before = replay(monkeypatch, enabled=False)
    assert gap(before, "sheets") > 3000
    for daily in (1539.3, 1154.5):  # full capture and a simulated 25% speedup
        after = replay(monkeypatch, daily_s=daily)
        assert set(before) | set(RUNS) <= set(after)
        for name in BOARDS + ("sheets", "new-sports-shadow"):
            assert gap(after, name) < gap(before, name)
            start = after["grades-daily"][0]
            assert any(start < t < start + daily for t in after[name]), name
        assert gap(after, "sheets") < 1800
        assert gap(after, "new-sports-member") < 180
        assert gap(after, "books") < 240
        assert all(len(after[n]) >= 2 for n in ("model-forward", "settle", "settle-post", "ingest-kalshi"))
        assert all(after[n][0] < 300 for n in BOARDS)
        for n in ("picks-ingest", "slips-ingest", "new-sports-quotes", "new-sports-underdog"):
            assert len(after[n]) >= len(before[n]) * .8


def test_daily_fills_are_bounded(monkeypatch):
    with sim._Patched(m, sim.prod_env(LIVE_1212B_ENV)):
        clock = [sim.T0]
        sch = m.Scheduler(now=lambda: clock[0])
        sch.daily_fill = True
        normal = sch._starve_after("sheets")
        sch.running["grades-daily"] = (None, sim.T0)
        m.JOBS["grades-daily"]["recent_ran_s"] = [3, 4]
        target = m.JOBS["sheets"]
        target["next_start"] = sim.T0
        due = ("sheets", "settle", "model-forward")
        assert not sch._daily_fills(due, sim.T0 + 300)
        target["recent_ran_s"] = [151, 4]
        assert not sch._daily_fills(due, sim.T0 + 300)
        target["recent_ran_s"] = [90]
        assert not sch._daily_fills(due, sim.T0 + 140)
        assert sch._daily_fills(due, sim.T0 + 300) == ("sheets",)
        assert sch._starve_after("sheets") == 300
        assert not sch._daily_fills(due, sim.T0 + 3550)
        clock[0] += 3550 + 7201
        assert sch._starve_after("sheets") == normal
        m.JOBS["grades-daily"]["recent_ran_s"] = [550]
        assert not sch._daily_fills(due, sim.T0 + 300)
        sch.daily_fill = False
        assert not sch._daily_fills(due, sim.T0 + 800)


def test_settlement_recovery_is_measured_and_never_bypasses_writer(monkeypatch):
    with sim._Patched(m, sim.prod_env(LIVE_1212B_ENV)):
        t = sim.T0
        sch = m.Scheduler(now=lambda: t)
        waiting = {"settle", "settle-post", "new-sports-shadow", "model-forward"}
        for n in waiting:
            m.JOBS[n]["recent_ran_s"] = list(RUNS[n])
        t = sim.T0 + 1900
        assert not sch._settlement_turn(waiting, t)
        sch._sheets_catchup_until = t + 7200
        sch.running["grades-daily"] = (None, sim.T0 + 600)
        assert not sch._settlement_turn(waiting, t)
        sch.running.clear()
        assert sch._settlement_turn(waiting, t)
        sch.running["settle"] = (None, t)
        assert not sch._fits("settle-post")
        assert sch._shadow_during_recovery(waiting, t)
        sch.running.clear()
        post = m.JOBS["settle-post"]
        post["last_ok_at"] = t - 900
        assert not sch._settlement_turn(waiting, t)
        post["last_ok_at"] = None
        post["failures_in_a_row"] = 1
        assert not sch._settlement_turn(waiting, t)
        post["failures_in_a_row"] = 0
        post["recent_ran_s"] = []
        assert not sch._settlement_turn(waiting, t)
        post["recent_ran_s"] = [300]
        assert not sch._settlement_turn(waiting, t)
        sch.running["prebuilt"] = (None, t)
        m.JOBS["prebuilt"]["recent_ran_s"] = []
        assert not sch._shadow_during_recovery(waiting, t, "model-forward")
        m.JOBS["prebuilt"]["recent_ran_s"] = [80, 180]
        assert not sch._shadow_during_recovery(waiting, t, "model-forward")
        m.JOBS["prebuilt"]["recent_ran_s"] = [152, 180]
        assert sch._shadow_during_recovery(waiting, t, "model-forward")
