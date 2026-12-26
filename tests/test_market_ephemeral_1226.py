"""A cut larger than the cache limit can be handed to matching waiters only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import threading
import weakref

import pytest

import background_turn
import workspace_markets as wm


@pytest.fixture
def handoff(monkeypatch):
    monkeypatch.setattr(wm, "_CUT", {})
    monkeypatch.setattr(wm, "_CUT_LOADING", None)
    monkeypatch.setattr(wm, "CUT_MAX_BYTES", 1)
    calls = []
    started, waiting, go = threading.Event(), threading.Event(), threading.Event()
    raw = json.dumps({"sports": {"nba": {"ev": []}, "nfl": {"ev": []}},
                      "method": {"ev": "owner only"}}).encode()

    @contextmanager
    def turn(mb, *, kind):
        assert kind == "cut"
        calls.append(mb)
        if len(calls) == 1:
            started.set()
            assert go.wait(5)
        yield True

    monkeypatch.setattr(background_turn, "allocation", turn)

    def run(body, allowed, owner, principal=None):
        with ThreadPoolExecutor(max_workers=2) as pool:
            leader = pool.submit(wm.member_bytes, raw, principal or {"nba": True, "nfl": True}, True)
            try:
                assert started.wait(5)
                ref = weakref.ref(wm._CUT_LOADING)

                def witness(timeout):
                    waiting.set()
                    return threading.Event.wait(ref(), timeout)

                wm._CUT_LOADING.wait = witness
                follower = pool.submit(wm.member_bytes, body, allowed, owner)
                assert waiting.wait(5)
            finally:
                go.set()
            a, b = leader.result(5), follower.result(5)
        assert wm._CUT_LOADING is None and not wm._CUT
        assert ref() is None                           # the event cannot pin the large sheet or the response
        return a, b
    return raw, run, calls


def test_only_the_current_burst_gets_the_same_oversized_response(handoff):
    raw, run, calls = handoff
    grants = {"nfl": True, "nba": True, "soccer": False}
    a, b = run(raw, grants, True)
    assert len(calls) == 1 and a is b
    assert wm.member_bytes(raw, grants, True) is not a
    assert len(calls) == 2 and not wm._CUT


@pytest.mark.parametrize("change", ["equal_but_distinct", "new", "grant", "owner", "extra_grant"])
def test_handoff_requires_the_same_body_identity_and_exact_access(handoff, change):
    raw, run, calls = handoff
    body, grants, owner = raw, {"nba": True, "nfl": True}, True
    if change == "equal_but_distinct":
        body = bytes(bytearray(raw))
        assert raw == body and raw is not body
    elif change == "new":
        body = raw.replace(b"owner only", b"new generation")
    elif change == "grant":
        grants["nba"] = False
    elif change == "extra_grant":
        grants["soccer"] = True
    else:
        owner = False
    a, b = run(body, grants, owner)
    assert len(calls) == 2 and a is not b
    assert json.loads(b) == wm.for_member(body, grants, owner)


def test_reply_access_is_the_same_snapshot_used_to_filter_the_body(handoff, monkeypatch):
    raw, run, calls = handoff
    principal = {"nba": True, "nfl": True}
    original = wm._new_cut

    def update(*a, **kw):
        result = original(*a, **kw)
        principal["nfl"] = False
        return result

    monkeypatch.setattr(wm, "_new_cut", update)
    a, b = run(raw, {"nba": True}, True, principal)
    assert set(json.loads(a)["sports"]) == {"nba", "nfl"}
    assert set(json.loads(b)["sports"]) == {"nba"} and len(calls) == 2


def test_large_response_cannot_outlive_its_deadline_while_a_waiter_resumes(handoff, monkeypatch):
    raw, run, calls = handoff
    now = [1800000000.]
    monkeypatch.setattr(wm.time, "time", lambda: now[0])
    original = wm._flight_access

    def delayed(allowed, owner):
        # The leader seals the bytes. Only the waiting reader crosses the clock.
        if len(reads) == 1:
            now[0] += 1
        reads.append(owner)
        return original(allowed, owner)

    reads = []
    monkeypatch.setattr(wm, "_lifetime", lambda *a: 1)
    monkeypatch.setattr(wm, "_flight_access", delayed)
    with pytest.raises(wm.CutExpired):
        run(raw, {"nba": True, "nfl": True}, True)
    assert len(calls) == 1 and reads == [True, True] and wm._CUT_LOADING is None
