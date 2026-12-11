"""arbfresh-1130 (owner: "Fix arbitrage freshness at the source"): the books job was killed over its memory cap every
~19 min (the sink's withdrawal read decoded archive files through the shared LRU), its lease outlived the killed
process for 15 min, and the arbitrage-capable books were read after the AU books. Guards for each fix:

  * lease: a killed holder on this host is taken over at once, a live one / another host / an unparsable holder is
    respected, renewal follows the real clock, a takeover is a compare-and-swap, a lost lease stops the pass;
  * memory: the withdrawal check is keyed (metadata first, only unlisted identities decoded, archived ones streamed -
    never through the archive file LRU, never a full store.offers read) and returns exactly what the former full read
    did, hot and archived, per platform and for a provider prefix;
  * priority: FanDuel / BetRivers first, game by game back to back, then Bovada, then the AU books - same reads;
  * ops: the lease, per-book last successful read and the job's over-cap kills are reported (admin only).
"""
import os
import socket
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from sports import archive, config, store
from sports.books import base, bridge, store as bstore, worker

NOW = datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc)
HOST = socket.gethostname()


@pytest.fixture
def db(tmp_path):
    d = bstore.connect(tmp_path / "books.db", dsn="")
    yield d
    d.close()


def _dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


# ------------------------------------------------------------------------------------------------------------ lease

def test_a_killed_holder_on_this_host_is_taken_over_at_once(db):
    dead = f"{HOST}:{_dead_pid()}"
    assert bstore.take_lease(db, dead, 300, now=NOW)
    assert bstore.holder_dead(dead)
    assert bstore.take_lease(db, worker.HOLDER, 300, now=NOW + timedelta(seconds=5))     # not 5 min later
    assert bstore.lease(db)["holder"] == worker.HOLDER


def test_a_live_holder_another_host_or_an_unknown_holder_is_respected(db):
    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        for holder in (f"{HOST}:{live.pid}", f"other-host-{HOST}:{_dead_pid()}", "someone-else", f"{HOST}:notapid"):
            bstore.release_lease(db, bstore.lease(db)["holder"]) if bstore.lease(db) else None
            assert bstore.take_lease(db, holder, 300, now=NOW)
            assert not bstore.holder_dead(holder)
            assert not bstore.take_lease(db, worker.HOLDER, 300, now=NOW + timedelta(seconds=5))
            assert bstore.lease(db)["holder"] == holder
            assert bstore.take_lease(db, worker.HOLDER, 300, now=NOW + timedelta(seconds=301))   # the TTL still frees it
            bstore.release_lease(db, worker.HOLDER)
    finally:
        live.kill()
        live.wait()


def test_the_takeover_is_a_compare_and_swap(db, monkeypatch):
    dead = f"{HOST}:{_dead_pid()}"
    bstore.take_lease(db, dead, 300, now=NOW)
    stale_view = bstore.lease(db)
    assert bstore.take_lease(db, "w1", 300, now=NOW)                    # the first taker wins
    monkeypatch.setattr(bstore, "lease", lambda d, name="worker": stale_view)   # a racer that read the dead holder
    monkeypatch.setattr(bstore, "holder_dead", lambda h, host=None: True)
    assert not bstore.take_lease(db, "w2", 300, now=NOW)                # ... loses: the holder it saw is gone
    monkeypatch.undo()
    assert bstore.lease(db)["holder"] == "w1"


def test_a_renewal_never_takes_a_dead_holders_lease(db, monkeypatch):
    monkeypatch.setattr(bstore, "holder_dead", lambda h, host=None: True)
    bstore.take_lease(db, "x", 300, now=NOW)
    assert not bstore.take_lease(db, "y", 300, now=NOW, take_dead=False)


class Feed(base.Provider):
    kind = "direct"

    def __init__(self, name, games, calls, on_props=None):
        self.name, self.books, self.leagues = name, (name,), ("nba",)
        self.games, self.calls, self.on_props = games, calls, on_props

    def configured(self):
        return True, ""

    def events(self, lg):
        return base.FetchResult(events=[base.Event(f"{self.name}-{g}", "nba", f"A{g} @ H{g}", f"H{g}", f"A{g}", s)
                                        for g, s in self.games], requests=1)

    def props(self, lg, ev):
        self.calls.append((self.name, ev.provider_event_id.rsplit("-", 1)[1]))
        if self.on_props:
            self.on_props(self.name, ev)
        o = dict(provider=self.name, book=self.name, jurisdiction="oh", league="nba", provider_event_id=ev.provider_event_id,
                 event_name=ev.name, home=ev.home, away=ev.away, start=ev.start, player="P One", market="points",
                 stat_label="Points", period="game", line=20.5, market_type="standard", status="open")
        return base.FetchResult(offers=[base.make_offer(**o, side="over", price_decimal=1.9),
                                        base.make_offer(**o, side="under", price_decimal=1.9)], requests=1)


@pytest.fixture
def espn(monkeypatch):
    monkeypatch.setattr(worker.canon, "keys_for",
                        lambda lg, prov, evs, now=None: {e.provider_event_id: f"espn:{e.provider_event_id.rsplit('-', 1)[1]}"
                                                         for e in evs})


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_renewal_follows_the_real_clock(db, espn, monkeypatch):
    # booksfix-1210: this fake reads books.db INSIDE props (a real provider never touches storage) and sqlite connections
    # are thread-bound, so its calls run inline instead of on the capped call thread (worker._bounded)
    monkeypatch.setattr(worker, "CALL_TIMEOUT_S", 0)
    clock = [NOW]

    def tick():
        clock[0] += timedelta(minutes=2)
        return clock[0]
    monkeypatch.setattr(worker, "_now", tick)
    seen = []
    calls = []
    games = [(g, _iso(NOW + timedelta(hours=1, minutes=g))) for g in range(3)]
    feed = Feed("fanduel", games, calls, on_props=lambda n, ev: seen.append((clock[0], bstore.lease(db)["expires_at"])))
    worker.run_once(db, ("nba",), None, {"fanduel": feed}, probe=False)
    assert len(seen) == 3
    for t, exp in seen:                                 # each read runs under a lease renewed at ITS time
        assert exp == _iso(t + timedelta(seconds=worker.LEASE_TTL_S))
    assert len({exp for _, exp in seen}) == 3           # the expiry moved with the clock (was fixed at the pass start)
    assert bstore.lease(db) is None                     # released at the end


def test_a_lost_lease_stops_the_pass_and_is_not_released(db, espn, monkeypatch):
    monkeypatch.setattr(worker, "CALL_TIMEOUT_S", 0)    # the fake writes books.db inside props (see above)
    calls = []

    def thief(name, ev):
        if len(calls) == 1:                             # our lease expired and another worker took it
            db.execute("UPDATE sports_book_lease SET holder = 'other:1', expires_at = ?", (_iso(NOW + timedelta(hours=1)),))
            db.commit()
    games = [(g, _iso(NOW + timedelta(hours=1, minutes=g))) for g in range(3)]
    s = worker.run_once(db, ("nba",), NOW, {"fanduel": Feed("fanduel", games, calls, on_props=thief)}, probe=False)
    assert calls == [("fanduel", "0")] and s["lease_lost"] is True
    assert bstore.lease(db)["holder"] == "other:1"      # never released someone else's lease


def test_the_lease_ttl_is_short_but_covers_one_game_read():
    assert worker.LEASE_TTL_S == 300
    assert 5 * 30 < worker.LEASE_TTL_S                  # FanDuel: 5 tabs x 30 s timeout between two renewals


# --------------------------------------------------------------------------------------------------------- priority

def test_pair_books_first_back_to_back_then_bovada_then_au_books(db, espn):
    calls = []
    games = [(g, _iso(NOW + timedelta(hours=1, minutes=10 * g))) for g in range(3)]
    provs = {n: Feed(n, games, calls) for n in ("unibet_au", "bovada", "betrivers", "fanduel")}
    for n, mins in (("unibet_au", 60), ("bovada", 50), ("betrivers", 10), ("fanduel", 5)):
        bstore.start_fetch(db, n, "nba", "props", now=NOW - timedelta(minutes=mins))   # AU book least recently tried
    worker.run_once(db, ("nba",), NOW, provs, probe=False)
    assert calls == [("betrivers", "0"), ("fanduel", "0"), ("betrivers", "1"), ("fanduel", "1"),
                     ("betrivers", "2"), ("fanduel", "2"),            # pair books per game; the older-tried one first
                     ("bovada", "0"), ("bovada", "1"), ("bovada", "2"),
                     ("unibet_au", "0"), ("unibet_au", "1"), ("unibet_au", "2")]
    assert [n for n, _ in worker._collection_order(db, provs)] == ["betrivers", "fanduel", "bovada", "unibet_au"]


def test_same_reads_as_before_only_the_order_changes(db, espn):
    calls = []
    games = [(g, _iso(NOW + timedelta(hours=1 + 5 * g))) for g in range(4)]       # 1 h / 6 h / 11 h / 16 h out
    provs = {n: Feed(n, games, calls) for n in ("unibet_au", "betrivers", "fanduel")}
    worker.run_once(db, ("nba",), NOW, provs, probe=False)
    assert sorted(calls) == sorted((n, str(g)) for n in provs for g in range(4))
    calls.clear()
    worker.run_once(db, ("nba",), NOW + timedelta(minutes=3), provs, probe=False)       # the 3-min rung: game 0 only
    assert sorted(calls) == sorted((n, "0") for n in provs)
    for n in provs:                                     # the per-book last successful read is kept for ops
        assert bstore.setting(db, f"ok_at:{n}:nba") == _iso(NOW + timedelta(minutes=3))


def test_a_failing_pair_book_does_not_stop_its_partner(db, espn):
    calls = []
    games = [(g, _iso(NOW + timedelta(hours=1, minutes=g))) for g in range(2)]

    class Broken(Feed):
        def props(self, lg, ev):
            self.calls.append((self.name, ev.provider_event_id.rsplit("-", 1)[1]))
            return base.FetchResult(error="HTTP 503", http_status=503, requests=1)
    s = worker.run_once(db, ("nba",), NOW, {"fanduel": Broken("fanduel", games, calls),
                                             "betrivers": Feed("betrivers", games, calls)}, probe=False)
    assert calls == [("fanduel", "0"), ("betrivers", "0"), ("betrivers", "1")]
    assert s["providers"]["fanduel"]["cooling_down_until"] and "error" not in s["providers"]["betrivers"]


# ------------------------------------------------------------------------------------- memory: keyed withdrawal read

LG = config.league("nba")
OLD_T = "2026-11-20T18:00:00Z"                          # > 72 h before NOW: archived by the pass
MID_T = "2026-11-29T18:00:00Z"                          # hot


def _offers(plat, ev, lines, provider=None):
    out = []
    for i, line in enumerate(lines):
        o = dict(provider=provider or plat, book=plat, jurisdiction="oh", league="nba", provider_event_id=f"{plat}-{ev}",
                 event_name="A @ H", home="H", away="A", start="2026-12-01T01:00:00Z", player=f"P {i}",
                 market="points", stat_label="Points", period="game", line=line, market_type="standard", status="open")
        out += [base.make_offer(**o, side="over", price_decimal=1.9), base.make_offer(**o, side="under", price_decimal=1.9)]
    return out


def _put(con, plat, ev, lines, t, complete=True, provider=None, prefix=None):
    offers = _offers(plat, ev, lines, provider)
    b = bridge.to_offers(offers, LG, f"espn:{ev}", t)
    return bridge.store_game(con, "nba", [plat], f"nba:espn:{ev}", b, t, complete, prefix=prefix)


def _former_withdrawals(con, league, platforms, event_id, batch, observed_at, prefix=None):
    """The former bridge.store_game withdrawal read, verbatim (reference for the equality check)."""
    seen = {(r.platform, r.offer_id) for r in batch.records}
    stale = []
    if prefix:
        plats = set(platforms)
        current = (o for _, o in store.offers(con, league=league, event_id=event_id, limit=100000)
                   if o.platform in plats or o.platform.startswith(prefix))
    else:
        current = (o for p in platforms
                   for _, o in store.offers(con, league=league, event_id=event_id, platform=p, limit=100000))
    for o in current:
        if (o.platform, o.offer_id) in seen or o.availability == "removed":
            continue
        stale.append(store.withdrawn(o, observed_at))
    return stale


@pytest.fixture
def world():
    """Event 7 on fanduel / betrivers / oddspapi:draftkings: archived removed identities, an archived OPEN identity (a
    feed that did not read the game for 3 days), hot removed, hot open, and other events / platforms beside them."""
    con = store.connect()
    for ev in (7, 8):
        for plat in ("fanduel", "betrivers"):
            _put(con, plat, ev, [10.5, 11.5, 12.5], OLD_T)                       # line set 1
            _put(con, plat, ev, [13.5, 14.5], "2026-11-21T18:00:00Z")            # set 2 -> set 1 withdrawn, cold
        _put(con, "oddspapi:draftkings", ev, [9.5, 30.5], OLD_T, provider="oddspapi", prefix="oddspapi:")
    _put(con, "fanduel", 7, [15.5, 16.5, 17.5], MID_T)                           # set 2 withdrawn (hot), set 3 open
    _put(con, "betrivers", 7, [99.5], "2026-11-21T18:00:00Z", complete=False)    # cold and still OPEN (partial read)
    out = archive.run_pass(con, now=NOW)
    assert out["error"] is None and out["rows"] > 0
    yield con
    con.close()


@pytest.mark.parametrize("plats,lines,prefix", [
    (["fanduel"], [16.5, 18.5], None),                  # withdraws 15.5 / 17.5 (hot open); archived ones untouched
    (["betrivers"], [13.5], None),                      # withdraws 14.5 (hot) and the cold OPEN 99.5 (archived)
    (["fanduel", "betrivers"], [], None),
    (["oddspapi:draftkings"], [9.5], "oddspapi:"),      # prefix: every oddspapi:* platform on the game
])
def test_keyed_withdrawals_equal_the_former_full_read(world, plats, lines, prefix):
    con = world
    t = _iso(NOW)
    offers = [o for p in plats for o in _offers(p, 7, lines, "oddspapi" if prefix else None)]
    batch = bridge.to_offers(offers, LG, "espn:7", t)
    old = _former_withdrawals(con, "nba", plats, "nba:espn:7", batch, t, prefix)
    new = bridge.withdrawals(con, "nba", plats, "nba:espn:7", batch, t, prefix)
    assert [o.to_dict() for o in new] == [o.to_dict() for o in old]
    assert old or plats == ["oddspapi:draftkings"]      # the check is not vacuous
    if plats == ["betrivers"]:
        assert {o.line for o in new} == {14.5, 99.5}    # the archived open identity is found and withdrawn


def test_the_withdrawal_check_reads_no_archive_file_through_the_lru_and_no_full_offer_list(world, monkeypatch):
    con = world
    monkeypatch.setattr(archive, "FILES", archive._Files())
    monkeypatch.setattr(store, "offers", lambda *a, **k: pytest.fail("no full current-offer read in the sink"))
    t = _iso(NOW)
    batch = bridge.to_offers(_offers("fanduel", 7, [15.5]), LG, "espn:7", t)          # "P 0" 15.5 still listed
    stale = bridge.withdrawals(con, "nba", ["fanduel"], "nba:espn:7", batch, t)
    assert {o.line for o in stale} == {16.5, 17.5}      # the hot open ones; the archived removed ones were checked too
    assert archive.FILES.stats == {"loads": 0, "hits": 0} and not archive.FILES.lru
    res = _put(con, "betrivers", 7, [13.5], t)
    assert res["removed"] == 2                          # 14.5 and the archived open 99.5
    res = _put(con, "betrivers", 7, [13.5], t)          # again: nothing left to withdraw
    assert res["removed"] == 0


def test_archived_payloads_stream_identically_to_records_all(world):
    con = world
    rows = con.execute("SELECT rid, payload FROM records_all WHERE kind = 'offer'").fetchall()
    arch = {rid for rid in archive._locate(con, [r[0] for r in rows])}
    assert arch
    want = {r[0]: r[1] for r in rows if r[0] in arch}
    got = dict(archive.stream_payloads(con, list(want) + [r[0] for r in rows if r[0] not in arch][:3]))
    assert got == want                                  # hot rids are not returned by the archive helper
    recs = dict(store.records_by_rid(con, [r[0] for r in rows]))
    assert set(recs) == {r[0] for r in rows}
    for rid, payload in ((r[0], r[1]) for r in rows):
        assert recs[rid] == store.from_dict(store._unpack(payload))


# -------------------------------------------------------------------------------------------------------------- ops

def test_ops_state_shows_the_lease_each_books_last_read_and_over_cap_kills(db, espn):
    dead = f"{HOST}:{_dead_pid()}"
    bstore.take_lease(db, dead, 300, now=NOW)
    st = worker.ops_state(db, now=NOW, job={"cap_mb": 108, "over_cap": 28, "starts": 385,
                                             "last_exit": {"code": "killed_over_cap (117 > 108 MB)"}})
    assert st["lease"]["holder"] == dead and st["lease"]["holder_gone"] is True and st["lease"]["expires_in_s"] == 300
    assert st["job"]["over_cap"] == 28 and st["lease_ttl_s"] == 300
    calls = []
    worker.run_once(db, ("nba",), NOW, {"fanduel": Feed("fanduel", [(0, _iso(NOW + timedelta(hours=1)))], calls)},
                    probe=False)
    st = worker.ops_state(db, now=NOW + timedelta(minutes=2))
    fd = st["providers"]["fanduel"]
    assert fd["tier"] == 0 and fd["last_ok_by_league"]["nba"] == _iso(NOW) and fd["age_min_by_league"]["nba"] == 2.0
    assert st["providers"]["unibet_au"]["tier"] == 2 and st["lease"] is None


def test_pid_liveness_on_linux_reads_proc(monkeypatch):
    """Production (Render, Linux) decides through /proc: no /proc/<pid> = gone, a zombie = gone, running = alive."""
    import builtins
    import io
    stat = {101: "101 (python) S 1 101", 102: "102 (py (x)) Z 1 102"}
    real_isdir, real_exists, real_open = os.path.isdir, os.path.exists, builtins.open
    monkeypatch.setattr(os.path, "isdir", lambda p: True if p == "/proc/self" else real_isdir(p))
    monkeypatch.setattr(os.path, "exists",
                        lambda p: (int(p.split("/")[2]) in stat) if str(p).startswith("/proc/") else real_exists(p))

    def fake_open(p, *a, **k):
        if str(p).startswith("/proc/"):
            return io.StringIO(stat[int(str(p).split("/")[2])])
        return real_open(p, *a, **k)
    monkeypatch.setattr(builtins, "open", fake_open)
    assert bstore.pid_alive(101) is True
    assert bstore.pid_alive(102) is False               # zombie (its name holds a ')' too)
    assert bstore.pid_alive(103) is False               # no /proc entry
    assert bstore.holder_dead(f"{HOST}:103") and not bstore.holder_dead(f"{HOST}:101")


def test_archive_parsed_rows_are_a_bounded_working_set(world):
    con = world
    lines = archive._Lines([b'{"a": %d}' % i for i in range(archive.PARSED_ROWS_MAX * 3)])
    assert [lines[i]["a"] for i in range(len(lines))] == list(range(len(lines)))
    assert len(lines.done) <= archive.PARSED_ROWS_MAX
    rows = con.execute("SELECT rid, payload, content_hash FROM records_all WHERE kind = 'offer'").fetchall()
    assert rows and all(r[1] and r[2] for r in rows)    # the file-backed columns still read back


def test_the_books_job_gets_a_smaller_archive_cache_not_a_bigger_cap(monkeypatch):
    from sports import scheduler
    monkeypatch.setenv("SPORTS_MEMORY_MB", "2048")
    monkeypatch.setenv("SPORTS_CHILD_BUDGET_MB", "1200")
    spec = scheduler.default_jobs()["books"]
    assert spec["env"]["SPORTS_ARCHIVE_CACHE_MB"] == "24" and spec["cap_mb"] == 108
