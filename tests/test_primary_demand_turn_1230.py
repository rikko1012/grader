"""A member opening a just-withdrawn board must not wait for a quiet scheduler's timer."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from types import SimpleNamespace

import pytest

import background_turn as bt
import board_handoff as bh
import membudget as mb
import workspace_ready as wr
import workspace_sports as ws
from tests.test_board_withdrawal_1229 import _case, _keys, _merge
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture(autouse=True)
def quiet(monkeypatch, limits):
    for name in ("_RUNNING", "_ENDED", "_FAILED", "_TRIED", "_CARD_READ"):
        monkeypatch.setattr(wr, name, {})
    monkeypatch.setattr(wr, "ONE", threading.Lock())
    monkeypatch.setattr(wr, "STATS", dict.fromkeys(wr.STATS, 0))
    monkeypatch.setattr(bh, "FIRST_WAIT_S", .95)
    monkeypatch.setattr(bt, "_ONE", threading.Lock())
    monkeypatch.setattr(bt, "STATS", dict.fromkeys(bt.STATS, 0))
    monkeypatch.setattr(wr, "TURN_MAX_S", 3.)
    monkeypatch.setenv("SCOUT_BOARD_READY", "1")
    yield
    assert mb._OPTIONAL_RESERVED == 0
    assert not wr._RUNNING


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_real_withdrawal_wakes_queued_pass_once(monkeypatch, sport):
    p = _case(monkeypatch, sport)
    monkeypatch.setattr(wr, "_patience", lambda *_: 3.)
    bt._ONE.acquire()
    try:
        assert wr._start(p.srv, sport, p.make)
        until = time.monotonic() + 2
        while not bt.STATS["waited"] and time.monotonic() < until:
            time.sleep(.01)
        assert bt.STATS["waited"] and not p.made
        token = wr._RUNNING[sport]
        assert p.answer() is p.old and not getattr(token, "demanded", False)
        assert _merge(p, p.now - 58, p.rows)["omit"] == {p.key}
        with ThreadPoolExecutor(max_workers=6) as pool:
            answers = list(pool.map(lambda _: p.answer(), range(6)))
        assert all(_keys(e) == _keys(p.old) - {p.key} for e in answers)
        assert p.made == [sport] and not wr.STATS["deferred"]
        assert bt._ONE.locked() and token.is_set()
    finally:
        bt._ONE.release()
        for running in list(wr._RUNNING.values()):
            assert running.wait(3)


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_demanded_pass_does_not_wait_for_a_nonexistent_refresh(monkeypatch, sport):
    p = _case(monkeypatch, sport)
    start = time.monotonic()
    monkeypatch.setattr(wr, "time", SimpleNamespace(time=lambda: p.now + (time.monotonic() - start),
                                                    monotonic=time.monotonic, sleep=time.sleep))
    p.snap["at"] = p.now - ws.BOARD_TTL - 1
    p.srv._RG, p.srv._INFLIGHT = threading.Lock(), {}
    monkeypatch.setattr(wr, "WAIT_NEW_S", 1.5)
    seen = threading.Event()
    def snapshot(*args):
        seen.set()
        return p.snap
    monkeypatch.setattr(ws, "snapshot", snapshot)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(wr.refresh, p.srv, sport, p.make, True)
        assert seen.wait(1) and not p.made
        _merge(p, p.now - 58, p.rows)
        answer = p.answer()
        assert future.result(1)
    assert _keys(answer) == _keys(p.old) - {p.key}
    assert p.made == [sport]


def test_scheduled_pass_claims_memory_only_during_active_work(monkeypatch):
    import img_index
    p = _case(monkeypatch, "nba")
    monkeypatch.setattr(wr, "SPORTS", ("nba",))
    monkeypatch.setattr(wr, "_due", lambda *_: True)
    monkeypatch.setattr(wr, "_ASKED", {"nba": time.time()})
    monkeypatch.setattr(img_index, "index", lambda *_a, **_k: None)
    monkeypatch.setattr(wr, "_cards", lambda *a: None)
    observations = []
    class Park:
        def __enter__(self):
            observations.append(("wait", mb._OPTIONAL_RESERVED))
        def __exit__(self, *_):
            pass
    monkeypatch.setattr(wr, "ONE", Park())
    def get(*args):
        observations.append(("read", mb._OPTIONAL_RESERVED))
        return p.snap
    monkeypatch.setattr(ws, "snapshot", get)
    def make(*args):
        observations.append(("grade", mb._OPTIONAL_RESERVED))
        return p.make(*args)
    assert wr.warm_once(p.srv, make) == ["nba"]
    assert observations[:3] == [("read", 350), ("wait", 0), ("grade", 350)]


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_scheduled_pass_does_not_idle_behind_a_declined_renewal(monkeypatch, sport):
    """A refused optional renewal leaves no event to wait for. Move on to the
    checked assembly. Otherwise every league queued behind us loses 15s."""
    p = _case(monkeypatch, sport)
    p.snap["at"] = p.now - ws.BOARD_TTL - 1
    p.srv._RG, p.srv._INFLIGHT = threading.Lock(), {}
    monkeypatch.setattr(ws, "snapshot", lambda *args: p.snap)
    monkeypatch.setattr(wr, "WAIT_NEW_S", .6)
    sleeps = []
    monkeypatch.setattr(wr, "time", SimpleNamespace(time=lambda: p.now, monotonic=time.monotonic,
                                                    sleep=lambda t: sleeps.append(t) or time.sleep(t)))
    run = threading.Event()
    run.scheduled = True
    assert wr.refresh(p.srv, sport, p.make, True, run)
    assert not sleeps and p.made == [sport]
