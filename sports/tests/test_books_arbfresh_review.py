"""arbfresh-1130 review fixes (books job):

  * ESPN down: the canonical resolver is built BEFORE a league's first provider read (bridge.sink's prepare), so a
    failing build sends no book request - main's behaviour - instead of one read per run of the same game whose next
    due time was never written (the sink raised after the read);
  * any other sink failure after a read: the game's next due time is already written, so it is not re-read above its
    ladder on the next run;
  * the pair tier (FanDuel / BetRivers) of EVERY league is read before any other book of any league, with at most one
    league's resolver in memory at a time.
"""
import argparse
from datetime import datetime, timedelta, timezone

import pytest

from sports import net, store
from sports import worker as canonical
from sports.books import base, providers, store as bstore, worker

NOW = datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)
CAPS = []                                               # memory caps worker.main asked for (books_env)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Feed(base.Provider):
    kind = "direct"

    def __init__(self, name, starts, calls, leagues=("nba",)):
        self.name, self.books, self.leagues = name, (name,), tuple(leagues)
        self.starts, self.calls = starts, calls

    def configured(self):
        return True, ""

    def events(self, lg):
        k = lg["key"]
        return base.FetchResult(events=[base.Event(f"{k}{g}", k, f"A{g} @ H{g}", f"H{g}", f"A{g}", s)
                                        for g, s in enumerate(self.starts)], requests=1)

    def props(self, lg, ev):
        self.calls.append((self.name, ev.provider_event_id))
        o = dict(provider=self.name, book=self.name, jurisdiction="oh", league=lg["key"],
                 provider_event_id=ev.provider_event_id, event_name=ev.name, home=ev.home, away=ev.away,
                 start=ev.start, player="P One", market="points", stat_label="Points", period="game", line=20.5,
                 market_type="standard", status="open")
        return base.FetchResult(offers=[base.make_offer(**o, side="over", price_decimal=1.9),
                                        base.make_offer(**o, side="under", price_decimal=1.9)], requests=5)


class FakeResolver:
    def player(self, name, team, event_id, day=None):
        return None, "test resolver"


@pytest.fixture
def books_env(monkeypatch):
    """The books job's real entry point on private stores: fake feeds instead of the providers, ESPN keys stubbed.
    worker.main applies the job's address-space cap (RLIMIT_AS) to its own process - in a test that process is pytest's,
    and on Linux the cap (768 MB) is below pytest's own address space, so every later test died of MemoryError (CI,
    2026-11-30; Windows has no resource module and never saw it). The cap is recorded instead of set on this process
    (sports/tests/test_memory_settings.py checks the real one in a subprocess)."""
    def cap(mb=canonical.MAX_VM_MB):
        CAPS.append(mb)
        return f"RLIMIT_AS {mb} MB"
    monkeypatch.setattr(canonical, "apply_memory_cap", cap)
    CAPS.clear()
    monkeypatch.setenv("SPORTS_INGEST", "1")
    monkeypatch.delenv("SPORTS_DB_DSN", raising=False)
    monkeypatch.setattr(canonical, "_check_budget", lambda: None)
    monkeypatch.setattr(worker.canon, "keys_for",
                        lambda lg, prov, evs, now=None: {e.provider_event_id: f"espn:{e.provider_event_id}"
                                                         for e in evs})
    monkeypatch.setattr(providers, "BLOCKED", ())
    provs = {}
    monkeypatch.setattr(providers, "PROVIDERS", provs)
    return provs


def test_espn_down_sends_no_book_request_on_any_run(books_env, monkeypatch, capsys):
    calls = []
    soon = _iso(datetime.now(timezone.utc) + timedelta(hours=1))               # the 3-minute rung
    books_env["fanduel"] = Feed("fanduel", [soon], calls)
    books_env["betrivers"] = Feed("betrivers", [soon], calls)
    builds = []

    def down(con, lg, at, out):
        builds.append(lg["key"])
        raise net.HttpError(503, "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard")
    monkeypatch.setattr(canonical, "build_resolver", down)
    for _ in range(4):                                  # the scheduler starts the job every 60 s
        canonical.main(["books", "nba"])
    assert CAPS == [canonical.MAX_VM_MB] * 4            # the job's process is still capped on every run
    assert calls == []                                  # was: the same game read on every run
    assert builds == ["nba"] * 4                        # one attempt per run, not retried inside a run
    con = store.connect()
    try:
        out = canonical.cmd_books(argparse.Namespace(leagues=["nba"]), con)
    finally:
        con.close()
    assert calls == []
    assert "HttpError" in out["nba"]["books"]["resolver_error"]["nba"]
    bdb = bstore.connect()
    try:
        for name in ("fanduel", "betrivers"):           # not a provider failure: no backoff
            assert not bstore.provider_state(bdb, name)["cooldown_until"]
    finally:
        bdb.close()


def test_a_sink_failure_after_a_read_still_advances_the_game(tmp_path, monkeypatch):
    monkeypatch.setattr(worker.canon, "keys_for",
                        lambda lg, prov, evs, now=None: {e.provider_event_id: f"espn:{e.provider_event_id}"
                                                         for e in evs})
    db = bstore.connect(tmp_path / "books.db", dsn="")
    calls = []
    starts = [_iso(NOW + timedelta(hours=1, minutes=10 * g)) for g in range(3)]
    provs = {n: Feed(n, starts, calls) for n in ("fanduel", "betrivers")}

    def sink(*a):
        raise RuntimeError("canonical store locked")
    try:
        for i in range(10):                             # every minute for 10 min, each run stops at its first read
            with pytest.raises(RuntimeError):
                worker.run_once(db, ("nba",), NOW + timedelta(minutes=i), provs, probe=False, sink=sink)
        per = {}
        for c in calls:
            per[c] = per.get(c, 0) + 1
        # 3-minute rung: a game is read at most at minutes 0, 3, 6, 9 -> 4 times per book (was: 10 reads of game 0)
        assert max(per.values()) <= 4
        assert len(per) > 1
        assert bstore.due(db, "fanduel", "nba", "nba0") is not None
    finally:
        db.close()


def test_pair_books_of_every_league_first_one_resolver_at_a_time(books_env, monkeypatch):
    calls = []
    starts = [_iso(datetime.now(timezone.utc) + timedelta(hours=1, minutes=g)) for g in range(2)]
    for n in ("unibet_au", "bovada", "betrivers", "fanduel"):
        books_env[n] = Feed(n, starts, calls, leagues=("nba", "nfl"))
    live, builds = [], []

    class Tracked(FakeResolver):
        def __init__(self, league):
            self.league = league
            live.append(league)

        def __del__(self):
            live.remove(self.league)

    def build(con, lg, at, out):
        builds.append((lg["key"], list(live)))          # what was still held when a build started
        out["espn_events"] = {}
        return Tracked(lg["key"])
    monkeypatch.setattr(canonical, "build_resolver", build)
    con = store.connect()
    try:
        out = canonical.cmd_books(argparse.Namespace(leagues=["nba", "nfl"]), con)
    finally:
        con.close()
    tiers = [worker.PRIORITY[name] for name, _ in calls]
    assert tiers[:8] == [0] * 8 and 0 not in tiers[8:]  # every pair read (both leagues) before any other book
    pair = [c for c in calls if worker.PRIORITY[c[0]] == 0]
    assert [c[1] for c in pair] == ["nba0", "nba0", "nba1", "nba1", "nfl0", "nfl0", "nfl1", "nfl1"]
    for lg in ("nba", "nfl"):                           # inside a league: Bovada before the AU book
        t = [worker.PRIORITY[n] for n, e in calls[8:] if e.startswith(lg)]
        assert t == [1, 1, 2, 2]
    assert len(calls) == 16                             # the same reads: every due game of every book once
    # NBA, NFL (pair pass), NFL reused, NBA again (other pass); the other league's resolver released before a build
    assert [b[0] for b in builds] == ["nba", "nfl", "nba"] and all(b[1] == [] for b in builds)
    assert out["resolver_builds"] == ["nba", "nfl", "nba"]
    assert out["nba"]["books"]["providers"]["fanduel"]["fetched"] == 2
    assert out["nfl"]["books_other"]["providers"]["unibet_au"]["fetched"] == 2
    assert out["nba"]["resolver_built"] and out["nfl"]["resolver_built"]
