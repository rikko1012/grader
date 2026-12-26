"""Only a real first pass can bridge the short queue before the primary shared build."""
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import background_turn as bt
import board_handoff as bh
import league_ready as lr
import server
import workspace_api as api
import workspace_listings as wl
import workspace_ready as wr
import workspace_sports as ws


HANDLER = SimpleNamespace(send=lambda status, body, headers=None: (status, body, headers))
BUSY = (503, {"error": "temporarily_busy"}, {"Retry-After": "5"})
STARTING = (503, {"error": "board_starting"}, {"Retry-After": "2"})


def hint(sport, srv=server):
    return api.get_sport_lines(HANDLER, srv, {"sport": sport}, None, None, None)


@pytest.fixture
def cold(monkeypatch):
    for flag in ("SCOUT_ONE_HEAVY", "SCOUT_WEB_HEADROOM", "SCOUT_BOARD_HANDOFF", "SCOUT_LEAGUES_READY", "SCOUT_BOARD_READY"):
        monkeypatch.setenv(flag, "1")
    for module, names in ((server, "_RESULTS _INFLIGHT"), (lr, "_RUNS _READY _FAILED _ASKED WAITED"),
                          (wr, "_RUNNING _READY _FAILED _TRIED _ASKED _ENDED WAITED"), (bh, "_RUNS _KEPT"), (wl, "LIVE")):
        for name in names.split():
            monkeypatch.setattr(module, name, {})
    for module in (bh, lr, wr):
        monkeypatch.setattr(module, "STATS", dict(module.STATS))
    monkeypatch.setattr(lr, "_USED", [0.0])
    monkeypatch.setattr(lr, "_WAKE", threading.Event())
    monkeypatch.setattr(lr, "_DUE", set())
    monkeypatch.setattr(bh, "_DONE", set())
    monkeypatch.setattr(bh, "first", lambda *a: None)
    monkeypatch.setattr(bh, "FIRST_WAIT_S", .01)
    monkeypatch.setattr(wl, "enabled", lambda: False)
    monkeypatch.setattr(wl, "view", lambda *a: None)
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setattr(bt, "_HEAVY", threading.BoundedSemaphore(3))
    monkeypatch.setattr(bt, "STATS", dict(bt.STATS))
    monkeypatch.setattr(bt, "COUNTS", dict.fromkeys(bt.COUNTS, 0))
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    for _ in range(2):
        assert bt._HEAVY.acquire(False)
    monkeypatch.setattr(api, "_sport_q", lambda h, srv, q: q.get("sport"))
    monkeypatch.setattr(api, "_v3_request", lambda h: True)
    adapter = SimpleNamespace(_SNAP={}, enabled=lambda: ("nhl", "cfb"))
    monkeypatch.setattr(api, "_adapter", lambda s: adapter)
    reads = []

    def snapshot(srv, sport):
        reads.append(sport)
        got = adapter._SNAP.get(sport)
        if got is not None:
            return got
        key = (("ws_newsports", sport) if sport in api.NEW_SPORTS else
               ("ws_sports" if sport in wr.SPORTS else "ws_expansion", sport, api.units_all.key()))
        srv.shared(key, lambda: pytest.fail("inventory took the last permit"))
        return None

    adapter.snapshot = snapshot
    yield adapter, reads
    assert not server._INFLIGHT and not bh._RUNS and not lr._RUNS and not wr._RUNNING
    assert not bt.discovering() and not bt.discovery_deferred()


@contextmanager
def waiting(monkeypatch, sport, legacy=False):
    import spent
    entered, release = threading.Event(), threading.Event()

    def wait(*a):
        entered.set()
        release.wait(3)

    if legacy:
        adapter = api._adapter(sport)
        read = adapter.snapshot
        monkeypatch.setattr(api, "_v3_request", lambda h: False)
        monkeypatch.setattr(spent, "_snap", lambda s: None)
        monkeypatch.setattr(adapter, "snapshot", lambda *a: read(*a) if bt.discovering() else wait(*a))
        runs = bh._RUNS
    elif sport in wr.SPORTS:
        monkeypatch.setattr(ws, "snapshot", wait)
        monkeypatch.setattr(wr, "_sources", lambda *a: (0, (), ()))
        monkeypatch.setattr(api, "_league_board", lambda *a: (None, None, None))
        runs = wr._RUNNING
    else:
        monkeypatch.setattr(lr, "_make", wait)
        runs = lr._RUNS
    assert api.get_board(HANDLER, server, {"sport": sport}, None, None, None) == STARTING
    assert entered.wait(1)
    event = runs[sport]
    try:
        yield event
    finally:
        release.set()
        assert event.wait(2) and sport not in runs


@pytest.mark.parametrize("sport,legacy", [("nhl", False), ("soccer", False), ("tennis", True), ("nba", False)])
def test_first_pass_short_circuits_only_its_own_unadmitted_inventory(cold, monkeypatch, sport, legacy):
    adapter, reads = cold
    assert hint(sport) == BUSY       # A declined discovery is no evidence of a worker.
    with waiting(monkeypatch, sport, legacy):
        assert hint(sport) == (202, {"sport": sport, "warming": True}, {"Retry-After": "5"})
        assert reads == [sport] and not server._INFLIGHT
        assert hint("cfb") == BUSY
        adapter._SNAP[sport] = {"body": b"{}", "index": {}}
        assert hint(sport) == (200, {"sport": sport, "books": []}, None)
        adapter._SNAP.clear()
    assert hint(sport) == BUSY


def test_queued_work_never_hides_cached_failure_or_changes_policy(cold, monkeypatch):
    with waiting(monkeypatch, "soccer"):
        key = ("ws_expansion", "soccer", api.units_all.key())
        server._RESULTS[("!fail", key)] = (time.time(), (503, b"source"), None, time.time() + 10)
        assert hint("soccer") == (503, {"error": "board_unavailable"}, None)
        server._RESULTS.clear()
        monkeypatch.setattr(api.units_all, "key", lambda: ("changed",))
        assert hint("soccer") == BUSY


def test_no_worker_or_wrong_server_never_claims_a_start(cold, monkeypatch):
    lr._DUE.add("nhl")
    wr._RUNNING["nfl"] = threading.Event()  # an optional refresh, no first primary
    try:
        assert hint("nfl") == BUSY
        assert hint("nhl") == BUSY
    finally:
        wr._RUNNING.clear()
    with waiting(monkeypatch, "nhl"):
        other = SimpleNamespace(_RG=server._RG, _INFLIGHT={}, shared=server.shared)
        assert hint("nhl", other) == BUSY
        monkeypatch.setenv("SCOUT_BOARD_HANDOFF", "0")
        assert hint("nhl") == BUSY


def test_failed_primary_followed_by_listing_work_is_not_a_queued_primary(cold, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(ws, "snapshot", lambda *a: None)
    monkeypatch.setattr(wr, "_sources", lambda *a: (0, (), ()))

    def listing(*a):
        entered.set()
        release.wait(3)
        return None, None, None

    token = wr._start(server, "nfl", listing, first=True)
    try:
        assert entered.wait(1)
        assert hint("nfl") == BUSY
    finally:
        release.set()
        assert token.wait(2)


def test_expired_or_inaccessible_initial_worker_is_not_evidence(cold, monkeypatch):
    adapter, reads = cold
    with waiting(monkeypatch, "nhl") as event:
        with monkeypatch.context() as m:
            m.setattr(api, "_sport_q", lambda *a: None)
            assert hint("nhl") == (404, {"error": "not found"}, None)
            assert not reads
        with monkeypatch.context() as m:
            m.setattr(adapter, "enabled", lambda: ())
            assert hint("nhl") == BUSY
        with monkeypatch.context() as m:
            m.setenv("SCOUT_LEAGUES_READY", "0")
            assert hint("nhl") == BUSY
        with monkeypatch.context() as m:
            m.setenv("SCOUT_WEB_HEADROOM", "0")
            m.setattr(adapter, "snapshot", lambda *a: None)
            assert hint("nhl") == (503, {"error": "board_unavailable"}, None)
        event.primary = (*event.primary[:2], time.monotonic() - 1)
        assert hint("nhl") == BUSY


def test_hint_failure_does_not_stop_the_member_build(cold, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(bh, "primary_key", lambda _: 1 / 0)
        with waiting(m, "soccer") as event:
            assert getattr(event, "primary", None) is None


def test_join_race_uses_a_real_leader_only_after_decline(cold, monkeypatch):
    adapter, reads = cold
    snapshot = adapter.snapshot
    key = ("ws_newsports", "nhl")
    event = threading.Event()

    def overlap(srv, sport):
        got = snapshot(srv, sport)
        assert bt.discovery_deferred()
        srv._INFLIGHT[key] = event
        return got

    monkeypatch.setattr(adapter, "snapshot", overlap)
    try:
        assert hint("nhl") == (202, {"sport": "nhl", "warming": True}, {"Retry-After": "5"})
        assert reads == ["nhl"]
        event.set()
        assert hint("nhl") == BUSY
    finally:
        server._INFLIGHT.clear()
