"""A skipped inventory read must stay optional through the merged-view cache."""
import threading

import pytest

import background_turn as bt
import membudget
import server
import workspace_listings as wl


@pytest.mark.parametrize("admission", [False, True])
def test_deferred_source_cannot_deny_real_member_but_provider_failure_still_backs_off(monkeypatch, admission):
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setattr(membudget, "process_memory", lambda: {})
    for name in ("_INFLIGHT", "_RESULTS"):
        monkeypatch.setattr(server, name, {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setattr(bt, "_HEAVY", threading.BoundedSemaphore(3))
    monkeypatch.setattr(wl, "LIVE", {})
    monkeypatch.setattr(wl, "_SOURCES", {})
    monkeypatch.setattr(wl, "enabled", lambda: True)
    calls = []
    monkeypatch.setattr(wl.core, "call", lambda *a, **k: (calls.append("read") or {"books": []}, None))
    monkeypatch.setattr(wl, "build", lambda lg, snap, raw, now: dict(at=now, stop=now+1, gen=snap["gen"], body=b"current"))
    key, snap = ("ws_period_listings", "nba"), {"gen": 4}
    # The previous generation's source refresh left its normal 2 s cooldown.
    if admission:
        assert bt._HEAVY.acquire(False) and bt._HEAVY.acquire(False)
    with bt.discovery():
        assert server.shared(key+("source",), lambda: (503, b"provider"))[0] == 503
    if admission:
        bt._HEAVY.release()
    with bt.discovery():
        assert wl.view(server, "nba", snap) is None
        assert bt.discovery_deferred() is admission
    # A user can retry the skipped source immediately. A provider failure
    # retains its original backoff, including across board generations.
    view = wl.view(server, "nba", snap)
    if admission:
        assert view and view["body"] == b"current" and calls == ["read"]
    else:
        assert view is None and not calls
    assert not server._INFLIGHT
