"""Independent prefetch never permits a second assembly, a duplicate, or an early non-board job."""
import threading
import time

import pytest

import start_order as stages
import workspace_ready as wr
from tests.test_board_proof_warm_1231 import fake_pass


@pytest.mark.parametrize("mode, expected", [("normal", 0), ("serial", 90), ("tight", 90), ("probe-error", 90)])
def test_sources_start_together_but_background_tasks_still_wait(monkeypatch, mode, expected):
    monkeypatch.setenv("SCOUT_START_ORDER", "1")
    monkeypatch.setenv("SCOUT_PARALLEL_START_0102", "0" if mode == "serial" else "1")
    def room():
        if mode == "probe-error":
            raise OSError()
        return mode != "tight"
    monkeypatch.setattr(wr.membudget, "optional_room", room)
    monkeypatch.setattr(stages, "STATE", {"steps":[]})
    clock = [0.]
    q = stages.Queue(clock=lambda: clock[0], nap=lambda d: clock.__setitem__(0, clock[0] + d))
    calls = []
    monkeypatch.setattr(q, "_begin", lambda name, what: calls.append((name, clock[0])) or True)
    q.add("nba-nfl", None, done=lambda: 1 / 0, most=90)
    q.add("other boards", None, done=lambda: clock[0] >= expected + 55, most=60)
    q.add("pictures", None, done=lambda: True, most=30)
    q.run()
    assert calls == [("nba-nfl", 0), ("other boards", expected), ("pictures", max(90, expected + 55))]
    assert [(r["why"], r["held_s"]) for r in stages.STATE["steps"]] == [("limit", 90), ("done", 55), ("done", 0)]


def test_stall_one_sport_while_peer_publishes_and_runs_again(monkeypatch):
    wall, runs, _ = fake_pass(monkeypatch)
    monkeypatch.setattr(wr, "_extras", lambda *a: None)
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: True)
    gate, busy = threading.Event(), threading.Event()
    launched = []
    def one(srv, sport, make, token):
        try:
            launched.append(token)
            assert token.scheduled
            runs.append(sport)
            if sport == "nfl":
                busy.set()
                gate.wait(4)
            wr._ENDED[sport] = wall[0]
            return True
        finally:
            wr._finish(sport, token)
    monkeypatch.setattr(wr, "_run", one)
    def wait_for(n):
        stop = time.monotonic() + 2
        while (len(runs) < n or "nba" in wr._RUNNING) and time.monotonic() < stop:
            time.sleep(.005)
        assert len(runs) == n and "nba" not in wr._RUNNING
    try:
        wr.warm_once(None, None, parallel=True)
        assert busy.wait(2)
        wait_for(2)
        assert set(runs) == {"nba", "nfl"}
        wall[0] += 20
        wr.warm_once(None, None, parallel=True)
        wait_for(3)
        assert runs.count("nfl") == 1 and runs.count("nba") == 2
        assert list(wr._RUNNING) == ["nfl"]
    finally:
        gate.set()
        for t in launched:
            assert t.wait(2)
    assert not wr._RUNNING


def test_no_leaked_claim_if_cannot_launch(monkeypatch):
    _, runs, _ = fake_pass(monkeypatch)
    monkeypatch.setattr(wr.membudget, "optional_room", lambda: True)
    def denied(self):
        raise RuntimeError("cannot launch")
    monkeypatch.setattr(threading.Thread, "start", denied)
    wr.warm_once(None, None, parallel=True)
    assert not runs and not wr._RUNNING


@pytest.mark.parametrize("disabled", [True, False])
def test_live_worker_can_return_to_serial(monkeypatch, disabled):
    monkeypatch.setenv("SCOUT_MAJOR_PARALLEL_0102", "0" if disabled else "1")
    monkeypatch.setattr(wr, "_ASKED", {})
    monkeypatch.setattr(wr, "warm_on", lambda: True)
    ran = []
    monkeypatch.setattr(wr, "warm_once", lambda *a, **k: ran.append(k))
    def tick(_):
        if ran:
            raise StopIteration
    with pytest.raises(StopIteration):
        wr.warm_forever(None, None, sleep=tick, parallel=True)
    assert ran == ([{}] if disabled else [{"parallel": True}])
