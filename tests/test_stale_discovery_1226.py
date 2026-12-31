"""A deferred stale refresh is not proof of an empty tab."""
import threading
import time
from types import SimpleNamespace

import pytest

import background_turn as bt
import board_first as bf
import league_ready as lr
import server
import workspace_api as api
import workspace_newsports as wn


@pytest.fixture
def old(monkeypatch):
    now = time.time()
    key = ("ws_newsports", "nhl")
    cached = (now - 25, 200, b"{}", now + 45)
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setenv("SCOUT_BOARD_STALE_S", "60")
    monkeypatch.setenv("SCOUT_LEAGUE_READY", "1")
    monkeypatch.setattr(server, "_RESULTS", {key: cached, ("!fail", key): (now, server._REFRESH_SKIPPED, None, now+2)})
    monkeypatch.setattr(server, "_INFLIGHT", {})
    monkeypatch.setattr(wn, "enabled", lambda: {"nhl"})
    snap = dict(index={}, body=cached[2], at=cached[0], built_at=now-50, rows=0, open_until=0)
    monkeypatch.setattr(wn, "_SNAP", {"nhl": snap})
    monkeypatch.setattr(wn, "_build", lambda *a: pytest.fail("started another read"))
    monkeypatch.setattr(api, "_sport_q", lambda *a: "nhl")
    h = SimpleNamespace(send=lambda st, body, headers=None: (st, body, headers))
    return key, snap, lambda: api.get_sport_lines(h, server, {}, None, None, None)


@pytest.mark.parametrize("active", [True, False])
def test_stale_zero_does_not_cache_empty_during_refresh_or_cooldown(old, active):
    key, snap, read = old
    if active:
        server._RESULTS.pop(("!fail", key))
        server._INFLIGHT[key] = threading.Event()
    assert read() == (202, {"sport": "nhl", "warming": True}, {"Retry-After": "5"})
    assert not bt.discovering() and not bt.discovery_deferred()
    assert wn.snapshot(server, "nhl") is snap
    assert not bt.discovery_stale()
    # A new, complete zero must be conclusive immediately.
    snap["at"] = time.time()
    server._RESULTS[key] = (snap["at"], 200, snap["body"], snap["at"]+60)
    assert read() == (200, {"sport": "nhl", "books": []}, None)


def test_confirmed_open_book_stays_visible_and_retry_does_not_extend_deadlines(old, monkeypatch):
    import workspace_books
    key, snap, read = old
    now = time.time()
    snap["index"] = {("prizepicks", "x"): {"rec": {"event": {"lock_utc": "ok"}, "state": {"kind": "fresh"}}}}
    monkeypatch.setattr(workspace_books, "_lock_epoch", lambda r: now+10)
    assert read() == (200, {"sport": "nhl", "books": ["prizepicks"], "warming": True}, None)
    monkeypatch.setattr(workspace_books, "_lock_epoch", lambda r: now-1)
    assert read() == (202, {"sport": "nhl", "warming": True}, {"Retry-After": "5"})
    # The previous shared deadline ended. A denied cold turn isn't a start.
    server._RESULTS[key] = (now-90, 200, snap["body"], now-1)
    assert read() == (503, {"error": "temporarily_busy"}, {"Retry-After": "5"})


def test_all_pack_skips_the_stale_wait_and_keeps_its_place(old, monkeypatch):
    key, snap, read = old
    monkeypatch.setattr(lr, "_DUE", {"nhl"})
    monkeypatch.setattr(lr.time, "sleep", lambda *a: pytest.fail("parked All behind a skipped refresh"))
    assert bf.discovery(api._first_board)(server, "nhl") is None
    assert "nhl" in lr._DUE
    assert not bt.discovering()


def test_stale_receipt_expires_and_another_scope_cannot_inherit_it(old):
    key, snap, read = old
    with bt.discovery():
        bt.discovered_busy(stale_until=time.time()-1)
        assert bt.discovery_deferred() and not bt.discovery_stale()
        assert wn.snapshot(server, "nhl") is snap and bt.discovery_stale()
    with bt.discovery():
        assert not bt.discovery_stale() and not bt.discovery_deferred()


def test_pressure_switch_off_preserves_previous_hint_contract(old, monkeypatch):
    _, _, read = old
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "0")
    assert read() == (200, {"sport": "nhl", "books": []}, None)


def test_nothing_is_left_to_ask_once_both_apps_are_known(old, monkeypatch):
    """speed-04: the tab already has every app a recheck could add. With one app missing the page is told to look again."""
    import workspace_books
    key, snap, read = old
    monkeypatch.setattr(workspace_books, "_lock_epoch", lambda r: time.time() + 10)
    row = {"rec": {"event": {"lock_utc": "ok"}, "state": {"kind": "fresh"}}}
    snap["index"] = {("prizepicks", "x"): row, ("underdog", "y"): row}
    assert read() == (200, {"sport": "nhl", "books": ["prizepicks", "underdog"]}, None)
    snap["feeds"] = {"sleeper": {"state": "loading"}}
    assert read() == (200, {"sport": "nhl", "books": ["prizepicks", "underdog"]}, None)
    for app in ("prizepicks", "underdog"):
        snap["index"] = {(app, "x"): row}
        assert read() == (200, {"sport": "nhl", "books": [app], "warming": True}, None)
