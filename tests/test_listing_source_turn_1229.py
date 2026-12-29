"""One admitted merge and its stale inventory source must run in the correct order."""
from contextlib import contextmanager
import gzip
import weakref
import threading
import time
from types import SimpleNamespace

import pytest

import background_turn as bt
import membudget
import server
import workspace_listings as wl


@pytest.fixture
def scene(monkeypatch):
    for name in ("SCOUT_ONE_HEAVY", "SCOUT_WEB_HEADROOM", "SCOUT_LISTED_SKIP", "SCOUT_LISTING_SOURCE_JOIN_1229"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("SCOUT_BOARD_STALE_S", "60")
    for mod, attrs in ((server, ("_INFLIGHT", "_RESULTS")), (wl, ("_SOURCES", "LIVE", "_MERGES", "_PUBLISHED"))):
        for name in attrs:
            monkeypatch.setattr(mod, name, {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setattr(server, "_SWEPT", [0.])
    monkeypatch.setattr(wl, "enabled", lambda: True)
    monkeypatch.setattr(membudget, "process_memory", lambda: {})
    monkeypatch.setattr(bt, "LOCAL", threading.local())
    monkeypatch.setattr(bt, "_REFRESH", threading.Lock())
    monkeypatch.setattr(bt, "REFRESH_S", 0)
    p = SimpleNamespace(now=1798571868., queue=[], runs=[], source=("ws_period_listings", "nba", "source"))
    clock = SimpleNamespace(time=lambda: p.now, monotonic=time.monotonic)
    monkeypatch.setattr(server, "time", clock)
    monkeypatch.setattr(wl, "time", clock)

    # Run exactly one queued worker at a time. A source refresh queued behind
    # the merge has no opportunity to win the race by scheduling luck.
    def thread(*, target, args, **kwargs):
        def run():
            nonlocal args
            try:
                target(*args)
            finally:
                args = ()  # Thread.run also drops its arguments after the call.
        return SimpleNamespace(start=lambda: p.queue.append(run))

    monkeypatch.setattr(server, "threading", SimpleNamespace(Event=threading.Event, Thread=thread))
    p.parent = ("ws_period_listings", "nba", 3)
    p.stale = lambda data: (p.now - 30, 200, data, p.now + 50)
    p.pump = lambda: p.queue.pop(0)()
    yield p
    assert not bt._REFRESH.locked()
    assert not getattr(bt.LOCAL, "refresh_key", None)
    assert not getattr(bt.LOCAL, "building", False)
    assert not p.queue and not server._INFLIGHT


@pytest.mark.parametrize("lg", ["nba", "nfl"])
def test_renewed_source_precedes_the_same_background_merge(scene, monkeypatch, lg):
    p = scene
    parent = ("ws_period_listings", lg, 3)
    source = ("ws_period_listings", lg, "source")
    old = gzip.compress(wl._dump({"books": [], "version": "prior"}))
    wl._SOURCES[lg] = "prior", old
    original = wl.LIVE[lg] = dict(gen=3, tag="prior", at=p.now-30, body=b"prior", full_at=p.now-30,
                                  limit=p.now+6, stop=p.now+6, hold=p.now+6)
    server._RESULTS[parent] = p.stale(b"")
    server._RESULTS[source] = p.stale(old)

    def read(srv, path, query, etag, timeout):
        assert (query, etag, timeout) == (dict(league=lg, part="inventory"), "prior", 2)
        p.runs.append("fetch")
        return {"books": [], "version": "current"}, "current"

    def merge(sport, snap, doc, now):
        p.runs.append("merge-" + doc["version"])
        return dict(gen=snap["gen"], body=doc["version"].encode(), at=now, stop=now+120)

    monkeypatch.setattr(wl.core, "call", read)
    monkeypatch.setattr(wl, "build", merge)
    assert wl.view(server, lg, {"gen": 3}) is original
    assert not p.runs and len(p.queue) == 1
    p.pump()
    while p.queue:
        p.pump()
    assert p.runs == ["fetch", "merge-current"]
    assert wl.LIVE[lg]["body"] == b"current" and wl.LIVE[lg]["tag"] == "current"
    assert server._RESULTS[source][3] == p.now + wl.READ_TTL + 60
    assert original["stop"] == p.now + 6


@pytest.mark.parametrize("mode", ["ok", "not_modified", "negative", "failure", "exception",
                                   "timeout", "refused", "existing", "busy_existing", "backoff"])
def test_leader_owns_only_one_fetch_and_preserves_transient_limits(scene, monkeypatch, mode):
    p = scene
    previous = server._RESULTS[p.source] = p.stale(b"prior")
    server._RESULTS[p.parent] = p.stale(b"outer")
    events, calls, answers = [], [], []
    if mode in ("existing", "busy_existing"):
        parked = server._INFLIGHT[p.source] = threading.Event()
        monkeypatch.setattr(parked, "wait", lambda *a: pytest.fail("joined another source while holding refresh"))
    if mode == "backoff":
        server._RESULTS["!fail", p.source] = (p.now, (503, b""), None, p.now + server.FAIL_KEEP)
    if mode == "refused":
        @contextmanager
        def gate(*args, **kwargs):
            yield not getattr(bt.LOCAL, "building", False)
        monkeypatch.setattr(membudget, "optional_turn", gate)

    def fetch():
        calls.append(1)
        events.append(server._INFLIGHT[p.source])
        assert bt._REFRESH.locked() and bt.LOCAL.optional
        if mode == "exception":
            raise OSError("transient")
        if mode == "timeout":
            p.now = previous[3]
            return 503, b"timeout"
        if mode == "negative":
            return 404, b""
        if mode == "failure":
            return 503, b"error"
        return 200, b"prior" if mode == "not_modified" else b"new"

    def merge():
        answers.append(server.shared(p.source, fetch, ttl=20))
        return 200, b"merged"

    assert server.shared(p.parent, merge, ttl=20) == (200, b"outer")
    assert not answers and len(p.queue) == 1
    if mode == "busy_existing":
        with bt._REFRESH:
            p.pump()
    else:
        p.pump()
    if mode in ("failure", "exception") and p.queue:
        p.pump()  # Compare final fallback and throttling against the separate-worker path.
    assert not p.queue
    if mode in ("existing", "busy_existing"):
        assert server._INFLIGHT.pop(p.source) is parked and not parked.is_set()
    assert len(calls) == int(mode not in ("existing", "busy_existing", "backoff", "refused"))
    if calls:
        assert events[0].is_set()
    if mode == "exception":
        ref = weakref.ref(events.pop())
        assert ref() is None  # A retained exception cannot own its waiter.
    expected = {"ok": (200, b"new"), "negative": (404, b""), "timeout": (503, b"timeout")}
    assert answers == [expected.get(mode, (200, b"prior"))]
    if mode in ("failure", "exception", "refused", "backoff"):
        assert server._RESULTS[p.source] is previous
        failure = server._RESULTS["!fail", p.source]
        assert failure[3] == p.now + server.FAIL_KEEP
        assert (failure[1] is server._REFRESH_SKIPPED) == (mode == "refused")
        assert server.shared(p.source, fetch, ttl=20) == (200, b"prior")
    elif mode in ("ok", "negative", "not_modified"):
        assert server._RESULTS[p.source][1:3] == answers[0]
        assert server._RESULTS[p.source][3] == p.now + 80


@pytest.mark.parametrize("mode", ["other_league", "other_route", "invalid_generation", "other_source",
                                   "no_pressure", "no_turn", "foreground", "discovery", "expiry_key", "rollback", "elsewhere"])
def test_non_matching_and_unadmitted_contexts_still_schedule_normally(scene, monkeypatch, mode):
    p = scene
    if mode == "other_league":
        p.parent = ("ws_period_listings", "nfl", 3)
    if mode == "other_route":
        p.parent = ("ws_sports", "nba", 3)
    if mode == "invalid_generation":
        p.parent = ("ws_period_listings", "nba", "other")
    if mode == "other_source":
        p.source += ("other",)
    if mode == "expiry_key":
        p.parent += (p.now - 2,)
    if mode == "no_pressure":
        monkeypatch.setenv("SCOUT_WEB_HEADROOM", "0")
    if mode == "rollback":
        monkeypatch.setenv("SCOUT_LISTING_SOURCE_JOIN_1229", "0")
    if mode == "no_turn":
        monkeypatch.setenv("SCOUT_ONE_HEAVY", "0")
    server._RESULTS[p.source] = p.stale(b"prior")
    if mode != "foreground":
        server._RESULTS[p.parent] = p.stale(b"outer")

    def merge():
        p.runs.append(server.shared(p.source, lambda: (200, b"new"), ttl=20)[1])
        return 200, b"merged"

    if mode == "discovery":
        with bt.discovery():
            server.shared(p.parent, merge, ttl=20)
    else:
        server.shared(p.parent, merge, ttl=20)
    if mode == "elsewhere":
        with bt._REFRESH:  # The outer sweep runs beside the owner after its wait.
            p.pump()
    elif mode != "foreground":
        p.pump()
    assert p.runs == ([b"new"] if mode == "expiry_key" else [b"prior"])
    if mode != "expiry_key":
        assert len(p.queue) == 1
        p.pump()


def test_other_readers_never_wait_on_the_optional_source_or_fetch_twice(scene):
    p = scene
    server._RESULTS[p.source] = p.stale(b"prior")
    server._RESULTS[p.parent] = p.stale(b"outer")
    began, finish = threading.Event(), threading.Event()
    replies = []

    def fetch():
        began.set()
        assert finish.wait(3)
        return 200, b"current"

    def merge():
        replies.append(server.shared(p.source, fetch, ttl=20))
        return 200, b"merged"

    assert server.shared(p.parent, merge, ttl=20) == (200, b"outer")
    worker = threading.Thread(target=p.pump)
    worker.start()
    try:
        assert began.wait(2)
        assert bt._REFRESH.locked()
        for _ in range(12):
            assert server.shared(p.source, fetch, ttl=20) == (200, b"prior")
            assert server.shared(p.parent, merge, ttl=20) == (200, b"outer")
        assert not p.queue
    finally:
        finish.set()
        worker.join(2)
    assert not worker.is_alive()
    assert replies == [(200, b"current")]
    assert server._RESULTS[p.parent][2] == b"merged"


@pytest.mark.parametrize("failure", [True, False])
def test_optional_source_rechecks_nested_memory_and_never_takes_a_second_slot(scene, monkeypatch, failure):
    p = scene
    server._RESULTS[p.source] = p.stale(b"prior")
    server._RESULTS[p.parent] = p.stale(b"outer")
    slots, checks, responses = [], [], []
    request = bt._take_slot

    def slot(optional, kind):
        slots.append((optional, kind))
        return request(optional, kind)

    @contextmanager
    def gate(reserve):
        checks.append(reserve)
        yield len(checks) == 1 or not failure

    def merge():
        responses.append(server.shared(p.source, lambda: (200, b"new"), ttl=20))
        return 200, b"merged"

    monkeypatch.setattr(bt, "_take_slot", slot)
    monkeypatch.setattr(membudget, "optional_turn", gate)
    server.shared(p.parent, merge, ttl=20)
    p.pump()
    assert responses == [(200, b"prior" if failure else b"new")]
    assert slots == [(True, "boards")] and checks == [440, 440]
    assert (("!fail", p.source) in server._RESULTS) is failure
