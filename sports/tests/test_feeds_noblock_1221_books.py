"""feeds-noblock-1221: a Kambi 404 on ONE event's betoffer read is that event withdrawn, not a BetRivers / Unibet AU failure.

Live 2026-12-21: BetRivers NFL 21 min stale, BetRivers + Unibet AU "failures 2" from ongoing 404s. Before: any incomplete event
read failed and cooled down the whole provider (worker._direct_reads -> _cooldown), and the dead event's due time was set only on
success, so it was asked again every pass. No network: sports.net.get_json is replaced."""
from datetime import datetime, timedelta, timezone

import pytest

from sports import net
from sports.books import betrivers, store, unibet_au
from sports.books import worker as book_worker
from sports.books.base import Event, FetchResult

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def db(tmp_path):
    d = store.connect(tmp_path / "books.db", dsn="")
    yield d
    d.close()


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.delenv("SPORTS_KAMBI_404_WITHDRAWN", raising=False)
    monkeypatch.delenv("SPORTS_BOOKS_LADDER", raising=False)
    monkeypatch.setattr(book_worker.canon, "keys_for", lambda lg, prov, evs, now=None: {
        e.provider_event_id: "espn:401" + e.provider_event_id[-1] for e in evs})


def _game(pid, minutes):
    return Event(pid, "nba", "A @ H", "H", "A", _iso(NOW + timedelta(minutes=minutes)))


class Rivers(betrivers.BetRivers):
    """The real BetRivers betoffer read (props) behind a fixed game list."""
    def __init__(self, games):
        self.games = games

    def configured(self):
        return True, ""

    def events(self, lg):
        return FetchResult(events=[g for g in self.games if g.league == lg["key"]], requests=1, http_status=200)


class Net:
    def __init__(self, dead):
        self.dead, self.calls = set(dead), []

    def __call__(self, url, params=None, tries=None, timeout=None, **kw):
        self.calls.append(url)
        if any(f"/event/{d}.json" in url for d in self.dead):
            raise net.HttpError(404, url)
        return {"betOffers": [], "events": []}


def test_one_404_event_is_withdrawn_not_a_provider_failure(db, monkeypatch):
    fake = Net({"g1"})
    monkeypatch.setattr(betrivers.net, "get_json", fake)
    prov = Rivers([_game("g1", 60), _game("g2", 90)])
    s = book_worker.run_once(db, ("nba",), NOW, {"betrivers": prov}, probe=False)
    info = s["providers"]["betrivers"]
    assert "error" not in info and "cooling_down_until" not in info
    st = store.provider_state(db, "betrivers")
    assert st["failures"] == 0 and not st["cooldown_until"]
    due = store.due(db, "betrivers", "nba", "g1")
    assert due and due >= _iso(NOW + timedelta(minutes=3))          # pushed to its rung, not asked again next minute
    n = len(fake.calls)
    book_worker.run_once(db, ("nba",), NOW + timedelta(minutes=1), {"betrivers": prov}, probe=False)
    assert not any("/event/g1.json" in u for u in fake.calls[n:])


def test_every_event_404_is_still_a_provider_failure(db, monkeypatch):
    monkeypatch.setattr(betrivers.net, "get_json", Net({"g1", "g2"}))
    prov = Rivers([_game("g1", 60), _game("g2", 90)])
    s = book_worker.run_once(db, ("nba",), NOW, {"betrivers": prov}, probe=False)
    info = s["providers"]["betrivers"]
    assert "every event read answered 404" in info["error"] and info["cooling_down_until"]
    assert store.provider_state(db, "betrivers")["failures"] == 1


def test_rollback_keeps_the_old_rule(db, monkeypatch):
    monkeypatch.setenv("SPORTS_KAMBI_404_WITHDRAWN", "0")
    monkeypatch.setattr(betrivers.net, "get_json", Net({"g1"}))
    prov = Rivers([_game("g1", 60), _game("g2", 90)])
    s = book_worker.run_once(db, ("nba",), NOW, {"betrivers": prov}, probe=False)
    assert "404" in s["providers"]["betrivers"]["error"]


def test_readers_only_treat_the_event_read_as_withdrawn(monkeypatch):
    lg = {"key": "nba", "family": "basketball"}
    ev = _game("g9", 60)
    dead = Net({"g9"})
    monkeypatch.setattr(betrivers.net, "get_json", dead)
    r = betrivers.BetRivers().props(lg, ev)
    assert r.withdrawn and r.error is None and r.offers == [] and r.requests == 1
    monkeypatch.setattr(unibet_au.net, "get_json", dead)
    r = unibet_au.UnibetAU().props(lg, ev)
    assert r.withdrawn and r.error is None and r.offers == []

    def list_404(url, **kw):
        raise net.HttpError(404, url)
    monkeypatch.setattr(betrivers.net, "get_json", list_404)
    monkeypatch.setattr(unibet_au.net, "get_json", list_404)
    assert betrivers.BetRivers().events(lg).error and not betrivers.BetRivers().events(lg).withdrawn
    assert unibet_au.UnibetAU().events(lg).error                       # the list route 404 stays a failure

    def refused(url, **kw):
        raise net.HttpError(403, url)
    monkeypatch.setattr(betrivers.net, "get_json", refused)
    r = betrivers.BetRivers().props(lg, ev)
    assert r.error and r.blocked and not r.withdrawn


def test_withdrawn_reads_never_reset_the_failure_streak(db, monkeypatch):
    """A book whose every event 404s escalates its backoff across passes (60 s, 120 s, ...): the 404s are no success."""
    monkeypatch.setattr(betrivers.net, "get_json", Net({"g1", "g2"}))
    prov = Rivers([_game("g1", 600), _game("g2", 900)])
    t, waits = NOW, []
    for _ in range(3):
        s = book_worker.run_once(db, ("nba",), t, {"betrivers": prov}, probe=False)
        until = datetime.fromisoformat(s["providers"]["betrivers"]["cooling_down_until"].replace("Z", "+00:00"))
        waits.append((until - t).total_seconds())
        for g in ("g1", "g2"):                                   # make both games due again for the next pass
            store.set_due(db, "betrivers", "nba", g, until)
        t = until + timedelta(seconds=1)
    assert waits[0] < waits[1] < waits[2], waits
    st = store.provider_state(db, "betrivers")
    assert st["failures"] == 3 and not st["last_ok_at"]
    assert store.setting(db, "ok_at:betrivers:nba") is None


def test_one_withdrawn_event_never_counts_as_a_last_ok_read(db, monkeypatch):
    monkeypatch.setattr(betrivers.net, "get_json", Net({"g1"}))
    prov = Rivers([_game("g1", 60)])
    book_worker.run_once(db, ("nba",), NOW, {"betrivers": prov}, probe=False)
    st = store.provider_state(db, "betrivers")
    assert st["failures"] == 0 and not st["cooldown_until"] and not st["last_ok_at"]


def test_a_broken_route_stops_after_three_404s_not_every_event(db, monkeypatch):
    """Review: on base the first 404 stopped the provider (1 request). A route that answers 404 for every event must not cost a
    request per due event before failing: it stops after GONE_STOP reads with no good one."""
    games = [_game(f"g{i}", 60 + i) for i in range(8)]
    fake = Net({g.provider_event_id for g in games})
    monkeypatch.setattr(betrivers.net, "get_json", fake)
    s = book_worker.run_once(db, ("nba",), NOW, {"betrivers": Rivers(games)}, probe=False)
    assert len([u for u in fake.calls if "/betoffer/event/" in u]) == book_worker.GONE_STOP
    assert "every event read answered 404" in s["providers"]["betrivers"]["error"]
    assert store.provider_state(db, "betrivers")["failures"] == 1
