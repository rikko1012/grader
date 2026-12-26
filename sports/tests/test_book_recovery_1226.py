"""Two direct providers on one bounded, pregame worker. No external calls."""
from datetime import datetime, timedelta, timezone
from threading import Event

import pytest

from sports.books import base, store, worker

NOW = datetime(2026, 12, 26, 3, 22, tzinfo=timezone.utc)
FD, BR = "fanduel", "betrivers"


class Direct(base.Provider):
    leagues = ("nba",)

    def __init__(self, name, games, calls):
        self.name, self.books, self.games, self.calls = name, (name,), games, calls

    def events(self, league):
        return base.FetchResult(events=[
            base.Event(f"{self.name}-{ident}", "nba", "A @ B", "B", "A", store.iso(NOW + timedelta(minutes=delay)))
            for ident, delay in self.games], requests=1)

    def props(self, league, event):
        self.calls.append((self.name, event.provider_event_id, event.start))
        common = dict(provider=self.name, book=self.name, jurisdiction="oh", league="nba",
                      provider_event_id=event.provider_event_id, start=event.start, player="Sample Jones",
                      market="points", period="game", line=20.5, market_type="standard", status="open")
        return base.FetchResult(requests=1, offers=[
            base.make_offer(**common, side="over", price_decimal=1.87),
            base.make_offer(**common, side="under", price_decimal=1.97)])


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(worker.canon, "keys_for", lambda lg, provider, events: {
        e.provider_event_id: "espn:" + e.provider_event_id.split("-")[-1] for e in events})
    monkeypatch.setenv("SPORTS_BOOKS_LADDER", "direct")
    con = store.connect(tmp_path / "books.db", dsn="")
    try:
        yield con
    finally:
        con.close()


def test_offset_times_belong_to_one_budget_boundary_but_keep_native_starts(db, monkeypatch):
    # Same game listed 03:30 and 03:40. Another starts at 03:35.
    calls, clock = [], [0.]
    providers = {FD: Direct(FD, [(1, 18), (2, 13)], calls), BR: Direct(BR, [(1, 8), (2, 13)], calls)}
    budget = worker.TimeBudget(60, clock=lambda: clock[0])
    receipts = []

    def sink(name, lg, event_id, offers, complete, seen):
        receipts.append((name, event_id, offers[0]["start"], complete, seen))
        clock[0] += 30.

    worker.run_once(db, ("nba",), NOW, providers, probe=False, sink=sink, budget=budget, until=15.)
    assert receipts == [(FD, "espn:1", "2026-12-26T03:40:00Z", True, store.iso(NOW)),
                        (BR, "espn:1", "2026-12-26T03:30:00Z", True, store.iso(NOW))]
    assert all(store.due(db, n, "nba", n + "-2") is None for n in providers)
    assert all(store.provider_state(db, n)["cooldown_until"] is None for n in providers)


@pytest.mark.parametrize("offset,unmatched", [(40, False), (18, True)])
def test_no_pairing_far_apart_or_unmatched(db, monkeypatch, offset, unmatched):
    if unmatched:
        monkeypatch.setattr(worker.canon, "keys_for", lambda lg, name, events: {})
    calls = []
    providers = {FD: Direct(FD, [(1, offset), (2, 13)], calls), BR: Direct(BR, [(1, 8)], calls)}
    worker.run_once(db, ("nba",), NOW, providers, probe=False)
    assert [c[1] for c in calls] == ["betrivers-1", "fanduel-2", "fanduel-1"]


@pytest.mark.parametrize("stall", ["listing", "props"])
def test_healthy_book_finishes_in_the_real_pair_share_when_its_peer_hangs(db, monkeypatch, stall):
    """Simulate the normal 240s job split four ways. No actual 60s wait."""
    clock, calls, limits = [0.], [], []
    providers = {FD: Direct(FD, [(1, 8)], calls), BR: Direct(BR, [(2, 9), (3, 12)], calls)}

    def bounded(call, *args, timeout=None):
        if call.__name__ == stall and not limits:
            limit = timeout if timeout is not None else worker.CALL_TIMEOUT_S
            limits.append(limit)
            clock[0] += limit
            res = base.FetchResult(error=f"no answer within {limit} s")
            res.hung = True
            return res
        return call(*args)

    monkeypatch.setattr(worker, "_bounded", bounded)
    monkeypatch.setattr(worker, "CALL_TIMEOUT_S", 60.)
    monkeypatch.setattr(worker, "_now", lambda: NOW + timedelta(seconds=clock[0]))
    budget = worker.TimeBudget(240, clock=lambda: clock[0])
    result = worker.run_once(db, ("nba",), None, providers, probe=False, budget=budget, until=budget.share(1, 4))
    assert limits == ([15.] if stall == "listing" else [30.])
    assert [c[1] for c in calls] == ["betrivers-2", "betrivers-3"]
    assert result["providers"][BR]["fetched"] == 2
    observed = NOW + timedelta(seconds=limits[0])
    assert store.setting(db, f"ok_at:{BR}:nba") == store.iso(observed)
    assert not store.setting(db, f"ok_at:{FD}:nba")
    assert store.provider_state(db, FD)["cooldown_until"] == store.iso(observed + timedelta(seconds=60))
    assert not store.provider_state(db, BR)["cooldown_until"]
    # No early retry, no duplicate of the healthy book. On the next due pass
    # only the failed source catches up with the other one.
    worker.run_once(db, ("nba",), observed + timedelta(seconds=59), providers, probe=False)
    assert len(calls) == 2
    worker.run_once(db, ("nba",), observed + timedelta(seconds=60), providers, probe=False)
    assert [c[1] for c in calls] == ["betrivers-2", "betrivers-3", "fanduel-1"]


def test_delayed_identity_lookup_does_not_hold_the_other_listing_or_publish_late(db, monkeypatch):
    calls, release, done = [], Event(), Event()
    providers = {FD: Direct(FD, [(1, 8)], calls), BR: Direct(BR, [(1, 8)], calls)}

    def stalled(league, provider, events):
        if provider == FD:
            release.wait(5)
            done.set()
        return {events[0].provider_event_id: "espn:1"}

    monkeypatch.setattr(worker.canon, "keys_for", stalled)
    monkeypatch.setattr(worker, "CALL_TIMEOUT_S", .25)
    try:
        result = worker.run_once(db, ("nba",), NOW, providers, probe=False)
        assert "no answer within 0.25 s" in result["providers"][FD]["error"]
        assert [c[1] for c in calls] == ["betrivers-1"]
    finally:
        release.set()
    assert done.wait(2)
    assert not store.setting(db, f"events_at:{FD}:nba")
    assert not store.setting(db, f"ok_at:{FD}:nba")
    assert store.setting(db, f"ok_at:{BR}:nba")
