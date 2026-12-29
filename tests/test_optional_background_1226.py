"""No actual web requests, collector runs, or alerts."""
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import membudget as mb


@pytest.fixture
def held(monkeypatch):
    m = {"container_limit_mb": 4295, "container_mb": 4250, "container_anon_mb": 3800}
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    monkeypatch.setattr(mb, "process_memory", lambda: m)
    return m


def test_asked_primary_warmer_releases_waiters_and_rechecks_after_wait(held, monkeypatch):
    import workspace_ready as wr
    import img_index
    now = time.time()
    made, seen = [], []
    for key in ("_READY", "_RUNNING", "_FAILED", "_ENDED", "_TRIED"):
        monkeypatch.setattr(wr, key, {})
    monkeypatch.setattr(wr, "_ASKED", {"nfl": now})
    monkeypatch.setattr(wr, "refresh", lambda *a, **k: made.append(a[1]) or True)
    monkeypatch.setattr(wr, "_cards", lambda *a: made.append("cards"))
    monkeypatch.setattr(img_index, "index", lambda *a, **k: made.append("pictures"))
    assert wr.warm_once(None, None, now) == [] and not made and not wr._RUNNING
    token = threading.Event()
    wr._RUNNING["nfl"] = token
    wr._run(None, "nfl", None, token, first=True)
    assert token.is_set() and made == ["nfl"] and not wr._RUNNING
    made.clear()

    @contextmanager
    def wait(*a):
        seen.append(wr._RUNNING["nfl"])
        held["container_anon_mb"] = 3900
        yield

    with monkeypatch.context() as c:
        c.setattr(wr.background_turn, "turn", wait)
        held["container_anon_mb"] = 1900
        assert wr.warm_once(None, None, now) == [] and not made
        assert len(seen) == 1 and seen[0].is_set() and not wr._RUNNING
        assert not wr._FAILED and not wr._ENDED
    held["container_anon_mb"] = 1900
    assert wr.warm_once(None, None, now) == ["nfl"] and made == ["nfl", "pictures", "cards"]


def test_expansion_rechecks_after_snapshot_preserves_due_and_avoids_failure_penalty(held, monkeypatch):
    import league_ready as lr
    monkeypatch.setattr(lr, "SPORTS", ("nhl",))
    monkeypatch.setattr(lr, "_wanted", lambda *a: True)
    monkeypatch.setattr(lr, "_open", lambda *a: True)
    monkeypatch.setattr(lr, "_DUE", {"nhl"})
    monkeypatch.setattr(lr, "_READY", {})
    monkeypatch.setattr(lr, "_LATER", {})
    monkeypatch.setattr(lr, "STATS", dict(lr.STATS))
    snapshots, made = [], []
    monkeypatch.setattr(lr, "_make", lambda *a: made.append("nhl") or True)

    def snap(*a):
        snapshots.append("read")
        if len(snapshots) == 1:
            held["container_anon_mb"] = 3900
        return {"at": time.time()}

    assert lr.warm_once(None, None, snap) == [] and not snapshots
    held["container_anon_mb"] = 1900
    assert lr.warm_once(None, None, snap) == [] and snapshots == ["read"] and not made
    assert not lr._LATER and "nhl" in lr._DUE
    held["container_anon_mb"] = 1900
    assert lr.warm_once(None, None, snap) == ["nhl"] and made == ["nhl"] and not lr._DUE


def test_research_defers_only_one_pass_and_returns_the_lock(held, monkeypatch):
    import research_index as ri
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    called = []
    monkeypatch.setattr(ri, "_refresh", lambda *a: called.append(a[1]) or True)
    with pytest.raises(ri._Deferred):
        ri.refresh(None, "cs2")
    assert not called
    held["container_anon_mb"] = 1900
    assert ri.refresh(None, "cs2") and called == ["cs2"]


def test_alert_tick_never_sees_a_partial_batch_and_keeps_its_normal_delay(held, monkeypatch):
    import workspace_alerts as wa
    import workspace_api as api
    import whop_auth
    import grade_every
    monkeypatch.setattr(wa, "_THREAD", None)
    monkeypatch.setattr(wa, "_STATUS", {})
    monkeypatch.setattr(wa, "slim_on", lambda: False)
    monkeypatch.setattr(api, "SPORTS", ("cs2", "nba"))
    monkeypatch.setattr(api, "data_dir", lambda: None)
    monkeypatch.setattr(api, "store", lambda: SimpleNamespace(get_state=None))
    monkeypatch.setattr(grade_every, "for_slips", lambda *a: [])
    monkeypatch.setenv("SPORTS_UI", "1")
    checked, naps, ticks = [], [], []

    def read(label):
        checked.append(label)
        if len(checked) == 1:
            held["container_anon_mb"] = 3900
        return {"body": b'{"records":[]}'}

    def nap(delay):
        naps.append(delay)
        held["container_anon_mb"] = 1900

    monkeypatch.setattr(wa, "configured", lambda: len(naps) < 3)
    monkeypatch.setattr(wa, "_notify", lambda: None)  # Exercise the saved-filter path independent of local notification setup.
    monkeypatch.setattr(wa, "time", SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=nap))
    monkeypatch.setattr(wa, "threading", SimpleNamespace(Thread=lambda target, **k: SimpleNamespace(start=target)))
    monkeypatch.setattr(api, "snapshot", lambda srv: read("cs2"))
    monkeypatch.setattr(api, "_adapter", lambda sport: SimpleNamespace(snapshot=lambda *a: read("nba")))
    monkeypatch.setattr(wa, "tick", lambda *a, **kw: ticks.append(len(naps)) or {"scanned": 0})
    wa.start(None)
    assert naps == [60, 60, 60] and ticks == [2] and checked == ["cs2", "cs2", "nba"]
    assert wa._STATUS["state"] == "running"
