"""booksfix-1210: the books job ran into the scheduler's 600 s timeout on every run (live Dec 10-11), so the tail of its
order (Bovada / Unibet NBA, then NFL) was cut by the kill every time and EV / Arbitrage ran out of fresh prices.

Pinned here:
  * a hung provider call is abandoned after CALL_TIMEOUT_S; the other books still write fresh quotes and the job exits
    0 in bounded time, naming the provider it gave up on;
  * a slow (not hung) run stops at the job's time budget at a game boundary: what was read is stored, the later tiers
    still get their share, the cut providers are listed with the games they left, and those games stay due - no
    backoff, no removals;
  * a hung league-wide batch (Bovada's stream) ends that league read, not the job;
  * SPORTS_BOOKS_RUN_BUDGET_S=0 is the rollback: no budget, every due game read as before.
"""
import argparse
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from sports import store
from sports import worker as canonical
from sports.books import base, providers, store as bstore, worker

NOW = datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _offers(name, lg, ev):
    o = dict(provider=name, book=name, jurisdiction="oh", league=lg["key"], provider_event_id=ev.provider_event_id,
             event_name=ev.name, home=ev.home, away=ev.away, start=ev.start, player="P One", market="points",
             stat_label="Points", period="game", line=20.5, market_type="standard", status="open")
    return [base.make_offer(**o, side="over", price_decimal=1.9), base.make_offer(**o, side="under", price_decimal=1.9)]


class Feed(base.Provider):
    kind = "direct"

    def __init__(self, name, starts, calls, leagues=("nba",), on_props=None):
        self.name, self.books, self.leagues = name, (name,), tuple(leagues)
        self.starts, self.calls, self.on_props = starts, calls, on_props

    def configured(self):
        return True, ""

    def events(self, lg):
        k = lg["key"]
        return base.FetchResult(events=[base.Event(f"{k}{g}", k, f"A{g} @ H{g}", f"H{g}", f"A{g}", s)
                                        for g, s in enumerate(self.starts)], requests=1)

    def props(self, lg, ev):
        self.calls.append((self.name, ev.provider_event_id))
        if self.on_props:
            self.on_props(self.name, ev)
        return base.FetchResult(offers=_offers(self.name, lg, ev), requests=1)


class FakeResolver:
    def player(self, name, team, event_id, day=None):
        return None, "test resolver"


@pytest.fixture
def release():
    """Hung fake calls wait on this; set at teardown so their abandoned threads end with the test."""
    ev = threading.Event()
    yield ev
    ev.set()


@pytest.fixture
def books_env(monkeypatch):
    """The books job's real entry point (cmd_books -> books_league -> run_once -> bridge sink) on private stores, fake
    feeds instead of the providers, ESPN stubbed (as test_books_arbfresh_review)."""
    monkeypatch.setattr(canonical, "apply_memory_cap", lambda mb=canonical.MAX_VM_MB: "test")
    monkeypatch.setenv("SPORTS_INGEST", "1")
    monkeypatch.delenv("SPORTS_DB_DSN", raising=False)
    monkeypatch.setattr(canonical, "_check_budget", lambda: None)
    monkeypatch.setattr(worker.canon, "keys_for",
                        lambda lg, prov, evs, now=None: {e.provider_event_id: f"espn:{e.provider_event_id}"
                                                         for e in evs})

    def build(con, lg, at, out):
        out["espn_events"] = {}
        return FakeResolver()
    monkeypatch.setattr(canonical, "build_resolver", build)
    monkeypatch.setattr(providers, "BLOCKED", ())
    provs = {}
    monkeypatch.setattr(providers, "PROVIDERS", provs)
    return provs


def _soon(n):
    base_t = datetime.now(timezone.utc) + timedelta(hours=1)
    return [_iso(base_t + timedelta(minutes=g)) for g in range(n)]


def _run_job(leagues=("nba",)):
    con = store.connect()
    try:
        return canonical.cmd_books(argparse.Namespace(leagues=list(leagues)), con)
    finally:
        con.close()


def test_a_hung_provider_never_blocks_the_others_and_the_job_exits_in_bounded_time(books_env, monkeypatch, release):
    monkeypatch.setattr(worker, "CALL_TIMEOUT_S", 0.5)
    calls = []
    starts = _soon(3)

    def hang(name, ev):
        release.wait(30)                                # a socket that never answers (no requests timeout fires)
    books_env["fanduel"] = Feed("fanduel", starts, calls, on_props=hang)
    books_env["betrivers"] = Feed("betrivers", starts, calls)
    books_env["unibet_au"] = Feed("unibet_au", starts, calls)
    t0 = time.monotonic()
    canonical.main(["books", "nba"])                    # the scheduler's command: returns normally = exit 0
    took = time.monotonic() - t0
    assert took < 10, took                              # was: killed at 600 s by the scheduler
    bdb = bstore.connect()
    try:
        for name in ("betrivers", "unibet_au"):         # the others wrote every game, fresh
            assert bstore.setting(bdb, f"ok_at:{name}:nba"), name
            for g in range(3):
                assert bstore.due(bdb, name, "nba", f"nba{g}") is not None
        assert bstore.setting(bdb, "ok_at:fanduel:nba") is None
        st = bstore.provider_state(bdb, "fanduel")      # the hang is FanDuel's failure (backs off), nobody else's
        assert st["cooldown_until"] and "no answer within" in st["last_error"]
        assert not bstore.provider_state(bdb, "betrivers")["cooldown_until"]
    finally:
        bdb.close()
    assert [c for c in calls if c[0] == "fanduel"] == [("fanduel", "nba0")]   # abandoned once, not retried per game
    assert {c for c in calls if c[0] == "betrivers"} == {("betrivers", f"nba{g}") for g in range(3)}
    # the summary names the provider it gave up on, and the canonical store got the others' quotes
    out = _run_job()                                    # next run: FanDuel cools down, nothing else due
    assert out["time"]["budget_s"] == worker.RUN_BUDGET_S


def test_the_summary_reports_the_abandoned_call(books_env, monkeypatch, release):
    monkeypatch.setattr(worker, "CALL_TIMEOUT_S", 0.3)
    calls = []
    starts = _soon(2)
    books_env["fanduel"] = Feed("fanduel", starts, calls, on_props=lambda n, ev: release.wait(30))
    books_env["betrivers"] = Feed("betrivers", starts, calls)
    out = _run_job()
    skipped = out["time"]["skipped"]
    assert [(s["provider"], s["league"], s["games_left"]) for s in skipped] == [("fanduel", "nba", 1)]
    assert "no answer within 0.3 s" in skipped[0]["reason"]
    assert out["nba"]["books"]["sc1_offers"]["betrivers"]["offers"] == 2    # one two-sided line per game
    assert out["nba"]["books"]["providers"]["betrivers"]["fetched"] == 2


def test_a_slow_run_stops_at_the_budget_and_every_tier_still_gets_its_share(books_env, monkeypatch):
    """Nothing hangs, every read is just slow (fake clock: 50 s per pair-book read). The pair pass stops at its share,
    the other books still read, the cut is listed with the games left, and those games stay due without backoff."""
    clock = [1000.0]
    monkeypatch.setattr(worker, "_mono", lambda: clock[0])
    monkeypatch.setattr(worker, "RUN_BUDGET_S", 240.0)
    calls = []
    starts = _soon(6)

    def slow(name, ev):
        clock[0] += 50.0

    def quick(name, ev):
        clock[0] += 1.0
    books_env["fanduel"] = Feed("fanduel", starts, calls, on_props=slow)
    books_env["betrivers"] = Feed("betrivers", starts, calls, on_props=slow)
    books_env["bovada"] = Feed("bovada", starts, calls, on_props=quick)
    books_env["unibet_au"] = Feed("unibet_au", starts, calls, on_props=quick)
    out = _run_job()
    t = out["time"]
    assert t["elapsed_s"] <= 240 + 50                   # at most one read past the budget, never the 600 s kill
    pair = [c for c in calls if c[0] in ("fanduel", "betrivers")]
    # cut between games (both legs of a game read): 2 games x 2 books x 50 s - the 120 s pair share is used up
    assert pair == [(n, f"nba{g}") for g in range(2) for n in ("fanduel", "betrivers")]
    for name in ("bovada", "unibet_au"):                # ...and the later tiers still read every game
        assert {c for c in calls if c[0] == name} == {(name, f"nba{g}") for g in range(6)}
    cut = {s["provider"]: s for s in t["skipped"]}
    assert set(cut) == {"fanduel", "betrivers"}
    assert all(s["reason"] == "time budget" and s["games_left"] == 4 for s in cut.values())
    assert t["timing"]["fanduel:nba"]["reads"] >= 1 and t["timing"]["fanduel:nba"]["fetch_s"] >= 50
    bdb = bstore.connect()
    try:
        for name in ("fanduel", "betrivers"):           # not a failure: no backoff; the unread games are still due
            assert not bstore.provider_state(bdb, name)["cooldown_until"]
            assert bstore.setting(bdb, f"ok_at:{name}:nba")
            assert bstore.due(bdb, name, "nba", "nba5") is None
        assert worker.pending(bdb, ("nba",))
    finally:
        bdb.close()
    # the next run (a minute later) reads the games this one left, soonest first
    calls.clear()
    _run_job()
    assert [c for c in calls if c[0] in ("fanduel", "betrivers")][:2] == [("fanduel", "nba2"), ("betrivers", "nba2")]


def test_every_league_gets_a_share(books_env, monkeypatch):
    """NBA's pair books are slow: NFL's pair books are still read in the same run (was: NFL waited behind NBA and the
    kill came first - FanDuel / BetRivers NFL 70 min old on launch night)."""
    clock = [0.0]
    monkeypatch.setattr(worker, "_mono", lambda: clock[0])
    monkeypatch.setattr(worker, "RUN_BUDGET_S", 240.0)
    calls = []

    def slow_nba(name, ev):
        clock[0] += 40.0 if ev.provider_event_id.startswith("nba") else 1.0
    for n in ("fanduel", "betrivers"):
        books_env[n] = Feed(n, _soon(8), calls, leagues=("nba", "nfl"), on_props=slow_nba)
    out = _run_job(("nba", "nfl"))
    assert {c[1] for c in calls if c[1].startswith("nfl")} == {f"nfl{g}" for g in range(8)}
    assert any(s["league"] == "nba" for s in out["time"]["skipped"])
    assert out["time"]["elapsed_s"] <= 240 + 40


def test_a_hung_league_batch_ends_that_read_only(monkeypatch, tmp_path, release):
    """Bovada's league read streams game batches (network only): a batch that never comes back ends Bovada's league
    read as a failure after CALL_TIMEOUT_S - the game already streamed stays stored - and the next book still reads."""
    monkeypatch.setattr(worker, "CALL_TIMEOUT_S", 0.3)
    monkeypatch.setattr(worker.canon, "keys_for",
                        lambda lg, prov, evs, now=None: {e.provider_event_id: f"espn:{e.provider_event_id}"
                                                         for e in evs})
    starts = [_iso(NOW + timedelta(hours=1, minutes=g)) for g in range(3)]

    class Stream(base.Provider):
        name, books, kind, network_only = "bovada", ("bovada",), "feed_league", True

        def configured(self):
            return True, ""

        def interval_min(self, db, n, now):
            return 5

        def read_batches(self, db, lg, now=None):
            for g, s in enumerate(starts):
                if g == 1:
                    release.wait(30)                    # the stream stalls
                ev = base.Event(f"nba{g}", "nba", f"A{g} @ H{g}", f"H{g}", f"A{g}", s)
                yield base.FetchResult(events=[ev], offers=_offers("bovada", lg, ev), requests=1)
    calls = []
    db = bstore.connect(tmp_path / "books.db", dsn="")
    try:
        t0 = time.monotonic()
        s = worker.run_once(db, ("nba",), NOW, {"bovada": Stream(), "unibet_au": Feed("unibet_au", starts, calls)},
                            probe=False)
        assert time.monotonic() - t0 < 10
        assert "no answer within" in s["providers"]["bovada"]["error"]
        assert bstore.setting(db, "ok_at:bovada:nba")    # the game streamed before the stall was stored
        assert len(calls) == 3                          # Unibet AU read every game
        assert [x["provider"] for x in s["time"]["skipped"]] == ["bovada"]
    finally:
        db.close()


def test_budget_zero_is_the_rollback(books_env, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(worker, "_mono", lambda: clock[0])
    monkeypatch.setattr(worker, "RUN_BUDGET_S", 0.0)
    calls = []

    def slow(name, ev):
        clock[0] += 500.0
    for n in ("fanduel", "betrivers"):
        books_env[n] = Feed(n, _soon(3), calls, on_props=slow)
    out = _run_job()
    assert len(calls) == 6 and out["time"]["budget_s"] is None and out["time"]["skipped"] == []


def test_the_caps_fit_inside_the_scheduler_timeout_and_the_lease():
    assert worker.RUN_BUDGET_S == 240 and worker.CALL_TIMEOUT_S == 60
    # worst case: the budget, plus one capped call and one game's write (2 x 30 s busy timeout) past it
    assert worker.RUN_BUDGET_S + worker.CALL_TIMEOUT_S + 60 < 600
    assert worker.CALL_TIMEOUT_S < worker.LEASE_TTL_S   # one capped call never outlives the lease between renewals


def test_a_hung_game_list_is_named_and_the_others_still_read(books_env, monkeypatch, release):
    monkeypatch.setattr(worker, "CALL_TIMEOUT_S", 0.3)
    calls = []

    class HungList(Feed):
        def events(self, lg):
            release.wait(30)
            return super().events(lg)
    books_env["fanduel"] = HungList("fanduel", _soon(2), calls)
    books_env["betrivers"] = Feed("betrivers", _soon(2), calls)
    out = _run_job()
    assert [(s["provider"], s["league"]) for s in out["time"]["skipped"]] == [("fanduel", "nba")]
    assert "no answer within" in out["time"]["skipped"][0]["reason"]
    assert calls == [("betrivers", "nba0"), ("betrivers", "nba1")]


def test_no_thread_falls_back_to_an_inline_call(monkeypatch):
    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")
    monkeypatch.setattr(worker.threading, "Thread", NoThread)
    res = worker._bounded(lambda: base.FetchResult(requests=1))
    assert res.error is None and res.requests == 1
