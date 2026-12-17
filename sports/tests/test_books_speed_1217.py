"""speed-1217: the books job writes the same rows and publishes the same prices with far less work per read.

One scripted evening runs twice - both switches off (the former path) and on - on fixed clocks, and every stored row
(canonical records and quarantine with their rids, every books.db table) and the bytes of prices.json after every read
must be equal. The rest pins the list carried between reads (books/heads.py): it is only a cache."""
import sqlite3
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

import pytest

from sports import archive, config, store
from sports.books import base, bridge, heads, live_prices, worker
from sports.books import store as bstore

NOW = datetime(2026, 12, 16, 23, 0, tzinfo=timezone.utc)
START = "2026-12-17T03:00:00Z"
TABLES = ("quotes", "offer_state", "events", "fetches", "provider_state", "schedule", "settings")


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Resolver:
    def player(self, name, team, event_id, day=None):
        n = int(name.split()[1])
        return (None, "not on a roster") if n == 9 else (f"nba:player:espn:{100 + n}", None)


def _offers(book, game, lines, price=1.9, upd=None, status="open", provider=None):
    out = []
    for n, line in lines:
        for side in ("over", "under"):
            out.append(base.make_offer(
                provider=provider or book, book=book, jurisdiction="oh", league="nba", provider_event_id=game, event_name="A @ H",
                home="H", away="A", start=START, player=f"P {n}", market="points", stat_label="Points", period="game",
                line=line, side=side, price_decimal=price + n / 100, market_type="standard", status=status,
                provider_market_id=f"m{n}", provider_selection_id=f"s{n}{side}", provider_updated_at=upd))
    return out


class Feed(base.Provider):
    kind = "direct"

    def __init__(self, name, games, script):
        self.name, self.books, self.leagues, self.games, self.script = name, (name,), ("nba",), games, script

    def events(self, lg):
        return base.FetchResult(events=[base.Event(g, "nba", "A @ H", "H", "A", START) for g in self.games], requests=1)

    def props(self, lg, ev):
        return self.script(self.name, ev.provider_event_id)


class LeagueFeed(Feed):
    """Bovada / OddsPapi: the whole league per read, one batch per game; g2 is listed without props."""
    kind, network_only = "feed_league", True

    def interval_min(self, db, leagues_today, now):
        return 5

    def read_batches(self, db, lg, now=None):
        for ev in self.events(lg).events:
            res = self.script(self.name, ev.provider_event_id)
            rows = [] if ev.provider_event_id == "g2" else res.offers
            if self.name == "oddspapi":                 # two books per read; one of them drops the game half-way
                two = [{**o, "provider": "oddspapi", "book": b} for o in rows for b in
                       (("draftkings", "caesars") if len(rows) > 6 else ("draftkings",))]
                rows = [base.make_offer(**{k: v for k, v in o.items() if k in base.OFFER_FIELDS}) for o in two]
            yield base.FetchResult(events=[ev], offers=rows, requests=1, error=res.error, http_status=200)


def _switch(monkeypatch, on):
    for k in ("SPORTS_BOOKS_HEADS_1217", "SPORTS_BOOKS_FAST_WRITE_1217"):
        monkeypatch.setenv(k, "1" if on else "0")


A, B = [(0, 10.5), (1, 11.5), (2, 12.5), (9, 9.5)], [(0, 10.5), (1, 12.5), (3, 8.5), (9, 9.5)]


def _evening(monkeypatch, folder, on):
    """-> every stored row and every published file of the scripted evening."""
    monkeypatch.setattr(config, "DATA_DIR", folder)
    _switch(monkeypatch, on)
    clock = [NOW]
    monkeypatch.setattr(store, "now_utc", lambda: _iso(clock[0]))
    monkeypatch.setattr(live_prices, "now_utc", lambda: _iso(clock[0]))
    monkeypatch.setattr(worker, "_now", lambda: clock[0])
    monkeypatch.setattr(worker, "HOLDER", "test:1")
    monkeypatch.setattr(worker.canon, "keys_for", lambda lg, prov, evs, now=None: {
        e.provider_event_id: (f"espn:{e.provider_event_id[-1]}" if e.provider_event_id != "g3" else "x:unmapped")
        for e in evs})
    ok = lambda rows: base.FetchResult(offers=rows, requests=1, http_status=200)     # noqa: E731
    bad = lambda rows: base.FetchResult(offers=rows, requests=1, error="tab 2: HTTP 500")    # noqa: E731
    d = timedelta
    plan = [                                            # (clock, what each book answers for every game)
        (NOW - d(days=6), lambda b, g: ok(_offers(b, g, A))),
        (NOW - d(days=5), lambda b, g: ok(_offers(b, g, B))),                        # 11.5 / 12.5 withdrawn
        (NOW - d(hours=3), lambda b, g: ok(_offers(b, g, B, 2.1))),                  # (archive pass before this one)
        (NOW - d(minutes=50), lambda b, g: ok(_offers(b, g, A, 2.1, _iso(NOW - d(minutes=52))))),   # A returns
        (NOW - d(minutes=40), lambda b, g: ok(_offers(b, g, A, 2.1, _iso(NOW - d(minutes=52))))),   # unchanged
        (NOW - d(minutes=30), lambda b, g: bad(_offers(b, g, A[:1], 2.2)) if b == "betrivers" else
         ok(_offers(b, g, A[:2], 2.2, status="suspended"))),
        (NOW - d(minutes=20), lambda b, g: ok([])),                                  # complete and empty
        (NOW - d(minutes=10), lambda b, g: ok(_offers(b, g, B + A[:1], 2.0, _iso(NOW - d(hours=9))))),  # delayed source
        (NOW, lambda b, g: ok(_offers(b, g, B, 1.8))),
    ]
    con, db, published = store.connect(), bstore.connect(), []
    try:
        sink = bridge.sink(con, lambda lg: Resolver())

        def put(*a):
            sink(*a)
            f = folder / "snapshots" / "nba" / live_prices.FILE
            published.append(f.read_bytes() if f.exists() else b"")
        put.partial = sink.partial
        for i, (at, script) in enumerate(plan):
            clock[0] = at
            if i == 2:
                got = archive.run_pass(con, now=at)
                assert got["error"] is None and got["rows"] > 0
            if i == 4:                                  # another job's rows on the same game between two reads
                other = bridge.to_offers(_offers("fanduel", "g1", A), {"key": "nba"}, "espn:1", _iso(at), Resolver())
                store.put_many(con, [store.from_dict({**r.to_dict(), "platform": "prizepicks"}) for r in other.records])
            db.execute("DELETE FROM sports_book_schedule")
            db.execute("UPDATE sports_book_provider_state SET cooldown_until = NULL")
            db.commit()
            provs = {b: (LeagueFeed if b in ("bovada", "oddspapi") else Feed)(b, ("g1", "g2", "g3"), script)
                     for b in ("fanduel", "betrivers", "bovada", "oddspapi")}
            out = worker.run_once(db, ("nba",), provs=provs, probe=False, sink=put)
            assert out["providers"]["fanduel"]["fetched"] == 3
        # a read that arrives late (observed before what is stored) and one observed twice at the same second
        late = _offers("fanduel", "g1", A, 3.0)
        for at in (NOW - d(minutes=15), NOW, NOW):
            put("fanduel", {"key": "nba"}, "espn:1", late, True, _iso(at))
        rows = {"records": [tuple(r) for r in con.execute("SELECT * FROM records ORDER BY rid")],
                "archived": [tuple(r) for r in con.execute("SELECT * FROM records_all ORDER BY rid")],
                "quarantine": [tuple(r) for r in con.execute("SELECT * FROM quarantine ORDER BY qid")]}
        for t in TABLES:
            rows[t] = [tuple(r.values()) for r in db.all(f"SELECT * FROM sports_book_{t} ORDER BY 1, 2, 3")]
        return rows, published, sink.totals
    finally:
        con.close()
        db.close()


def test_the_same_evening_stores_the_same_rows_and_publishes_the_same_prices(monkeypatch, tmp_path):
    old = _evening(monkeypatch, tmp_path / "old", False)
    new = _evening(monkeypatch, tmp_path / "new", True)
    assert not (tmp_path / "old" / heads.FILE).exists() and (tmp_path / "new" / heads.FILE).exists()
    for k in old[0]:
        assert new[0][k] == old[0][k], k
    assert new[1] == old[1] and new[2] == old[2]
    assert len(old[0]["archived"]) > len(old[0]["records"]) and any(old[1])          # not vacuous
    assert old[2]["fanduel"]["removed"] and old[2]["fanduel"]["duplicate"] and old[2]["fanduel"]["revision"]
    assert old[2]["bovada"]["removed"] and old[2]["oddspapi"]["removed"]     # the league-wide reads ran too
    assert {r[3] for r in old[0]["records"]} >= {"bovada", "oddspapi:draftkings", "oddspapi:caesars", "prizepicks"}


@pytest.fixture
def con(monkeypatch):
    _switch(monkeypatch, True)
    c = store.connect()
    yield c
    c.close()


def _read(con, lines, minute, complete=True, book="fanduel", price=1.9, game=1):
    t = _iso(NOW + timedelta(minutes=minute))
    batch = bridge.to_offers(_offers(book, "g1", lines, price), {"key": "nba"}, f"espn:{game}", t, Resolver())
    return bridge.store_game(con, "nba", [book], f"nba:espn:{game}", batch, t, complete)


def test_a_repeat_read_selects_no_history_and_decodes_no_offer_already_withdrawn(con, monkeypatch):
    _read(con, A, 0)
    assert _read(con, B, 5)["removed"] == 2
    _read(con, B, 10)                                   # learns that the two are removed
    monkeypatch.setattr(store, "_archive_heads", lambda *a, **k: pytest.fail("the game's whole history was selected"))
    decoded, real = [], store.records_by_rid
    monkeypatch.setattr(store, "records_by_rid", lambda c, rids: (decoded.extend(rids), real(c, rids))[1])
    assert _read(con, B, 15)["removed"] == 0 and decoded == []
    assert _read(con, B[:3], 20)["removed"] == 1 and len(decoded) == 1


def test_one_transaction_per_read_and_none_for_nothing(con):
    _read(con, A, 0)
    seen = []
    con.set_trace_callback(lambda s: seen.append(s.split()[0]) if s.split()[0] in ("BEGIN", "COMMIT") else None)
    _read(con, B, 5)
    assert seen == ["BEGIN", "COMMIT"]
    seen.clear()
    _read(con, [], 10, complete=False)
    assert seen == []


@pytest.mark.parametrize("damage", ["missing", "garbage", "bad body", "old", "another store"])
def test_the_carried_list_is_only_a_cache(con, monkeypatch, damage):
    _read(con, A, 0)
    _read(con, A, 5)
    path = config.DATA_DIR / heads.FILE
    if damage == "missing":
        path.unlink()
    elif damage == "garbage":
        path.write_bytes(b"not a database" * 400)
    else:
        side = sqlite3.connect(path)
        if damage == "bad body":
            side.execute("UPDATE heads SET body = x'00'")
        elif damage == "old":
            side.execute("UPDATE heads SET built = built - ?", (heads.MAX_AGE_S + 60,))
        side.commit()
        side.close()
    if damage == "another store":                       # a restored backup: the same rids now hold other offers
        con.execute("DELETE FROM records")
        con.execute("DELETE FROM sqlite_sequence")
        con.commit()
        _read(con, [(n, line + 20) for n, line in A + [(4, 1.5), (5, 2.5)]], 6, complete=False)
        assert _read(con, A, 10)["removed"] == 6
    assert _read(con, B, 12)["removed"] == 2
    assert [_read(con, B, m)["removed"] for m in (15, 20)] == [0, 0]


def test_a_store_rolled_back_to_after_the_games_last_row_is_noticed(con):
    """The game's own rows survive the restore; the rows after them were lost and their rids given out again."""
    _read(con, A, 0)
    _read(con, A, 1, game=2)
    _read(con, A, 5)                                    # the list is read up to game 2's last row
    last = con.execute("SELECT max(rid) FROM records WHERE event_id = 'nba:espn:1'").fetchone()[0]
    con.execute("DELETE FROM records WHERE rid > ?", (last,))
    con.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'records'", (last,))
    con.commit()
    _read(con, [(n, 30.5) for n in range(4)], 6, complete=False)        # game 1 again, on game 2's old rids
    _read(con, A, 7, game=3)
    assert _read(con, A, 10)["removed"] == 4


def test_a_failed_selection_still_stores_the_quotes_then_raises(con, monkeypatch):
    monkeypatch.setattr(bridge, "withdrawals", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    with pytest.raises(sqlite3.OperationalError):
        _read(con, A, 0)
    assert con.execute("SELECT count(*) FROM records").fetchone()[0] == len(A)


def test_the_light_record_is_the_same_dict_and_hash(monkeypatch):
    rows = _offers("betrivers", "g1", A, upd=_iso(NOW))
    _switch(monkeypatch, True)
    new = bridge.to_offers(rows, {"key": "nba"}, "espn:1", _iso(NOW), Resolver()).records
    _switch(monkeypatch, False)
    old = bridge.to_offers(rows, {"key": "nba"}, "espn:1", _iso(NOW), Resolver()).records
    assert type(new[0]) is bridge.BookOffer and type(old[0]) is not bridge.BookOffer
    for n, o in zip(new, old, strict=True):
        assert n.to_dict() == o.to_dict() == {**asdict(o), "kind": "offer"}
        assert list(n.to_dict()) == list(o.to_dict()) and n.content_hash() == o.content_hash()


def test_grouped_writes_commit_once_and_roll_back_together(monkeypatch):
    _switch(monkeypatch, True)
    db, other = bstore.connect(), bstore.connect()
    try:
        with db.grouped():
            bstore.set_setting(db, "a", "1", now=NOW)
            assert bstore.setting(other, "a") is None
        assert bstore.setting(other, "a") == "1"
        with pytest.raises(ValueError), db.grouped():
            bstore.set_setting(db, "a", "2", now=NOW)
            raise ValueError
        bstore.set_setting(db, "b", "1", now=NOW)
        assert (bstore.setting(other, "a"), bstore.setting(other, "b")) == ("1", "1")
    finally:
        db.close()
        other.close()
