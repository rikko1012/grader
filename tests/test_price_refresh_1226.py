"""The current EV/Arb cache key must wait for both revisions without chaining their HTTP latency."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event
from types import SimpleNamespace

import pytest

import workspace_live_prices as live

AT = 1798255320


def response(league, age=0, *, complete=True):
    t = datetime.fromtimestamp(AT - age, timezone.utc).isoformat()
    rows = [[league + ":player:espn:6", "points", "full_game", 4.5, 1.92, 1.91, "main"]]
    return {"version": "live-1", "league": league, "groups": [
        {"book": "fanduel", "event": league + ":espn:12", "at": t, "complete": complete, "rows": rows}]}, "v1"


@pytest.fixture
def srv(monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE_BOOK_PRICES", "1")
    monkeypatch.setattr(live, "_CACHE", {})
    monkeypatch.setattr(live.ws, "internal_base", lambda: "")
    return SimpleNamespace()


def test_price_key_survives_memory_diagnostics_during_second_read(monkeypatch, srv):
    import gc

    sampled = []

    def groups(app, league, now):
        if league == "nfl":
            # The diagnostic can hold objects while this request is in I/O.
            sampled.append(gc.get_objects())
        return {league: (now, [1])}

    monkeypatch.setattr(live, "_enabled", lambda: False)  # no background I/O
    monkeypatch.setattr(live, "active", groups)
    try:
        assert live.suffix(srv, AT) == (((("nba", AT, 1),), (("nfl", AT, 1),)),)
    finally:
        sampled.clear()


@pytest.mark.parametrize("failed", ["nba", "nfl"])
def test_slow_league_cannot_hold_back_the_healthy_read_or_multiply_requests(monkeypatch, srv, failed):
    healthy = "nba" if failed == "nfl" else "nfl"
    calls, ready = Counter(), Event()

    def feed(app, path, query, **opts):
        league = query["league"]
        assert app is srv and query["part"] == "prices" and opts["timeout"] == 1.25
        calls[league] += 1
        if league == failed:
            assert ready.wait(2), "other league was blocked behind this read"
            raise live.ws.Down("unavailable")
        ready.set()
        return response(league)

    monkeypatch.setattr(live.ws, "call", feed)
    # The first cold request must start both. Subsequent concurrent requests
    # see the same published revision without another network read.
    first = live.suffix(srv, AT)
    assert first and calls == {"nba": 1, "nfl": 1}
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert all(got == first for got in pool.map(lambda _: live.suffix(srv, AT + 1), range(50)))
    assert calls == {"nba": 1, "nfl": 1}
    assert not live.cached(srv, failed, AT + 1)
    assert live.cached(srv, healthy, AT + 1)["fanduel", healthy + ":espn:12"][0] == AT
    monkeypatch.setattr(live.ws, "call", lambda app, path, query, **opts: response(query["league"], -12))
    assert live.suffix(srv, AT + 12) != first
    assert all(live.cached(srv, lg, AT + 12)["fanduel", lg + ":espn:12"][0] == AT + 12 for lg in ("nba", "nfl"))


def test_cache_key_includes_slower_withdrawal_before_draft_lookup(monkeypatch, srv):
    refresh, slow, finished = Event(), Event(), Event()

    def read(app, path, query, etag, timeout):
        league = query["league"]
        if not refresh.is_set():
            return response(league)
        assert etag == "v1"
        if league == "nba":
            slow.set()
            return live.ws._NOT_MODIFIED, etag
        assert slow.wait(2)
        finished.set()
        return response("nfl", -14, complete=False)

    monkeypatch.setattr(live.ws, "call", read)
    old = live.suffix(srv, AT)
    refresh.set()
    new = live.suffix(srv, AT + 15)
    assert finished.is_set() and new != old
    assert live.cached(srv, "nfl", AT + 15)["fanduel", "nfl:espn:12"] == (AT + 14, [])
    assert live.cached(srv, "nba", AT + 15)["fanduel", "nba:espn:12"][0] == AT


def test_no_threads_and_disabled_price_read_are_safe(monkeypatch, srv):
    calls = []

    def no_thread(**kw):
        calls.append("helper")
        raise RuntimeError("out of threads")

    def feed(app, path, query, **opts):
        calls.append(query["league"])
        return response(query["league"])

    monkeypatch.setattr(live, "threading", SimpleNamespace(Thread=no_thread))
    monkeypatch.setattr(live.ws, "call", feed)
    monkeypatch.setenv("SCOUT_LIVE_BOOK_PRICES", "0")
    assert live.suffix(srv, AT) == () and not calls
    monkeypatch.setenv("SCOUT_LIVE_BOOK_PRICES", "1")
    assert live.suffix(srv, AT) and calls == ["helper", "nba", "nfl"]
    live.suffix(srv, AT + 1)
    assert len(calls) == 3 and not live._OVERLAP.locked()
