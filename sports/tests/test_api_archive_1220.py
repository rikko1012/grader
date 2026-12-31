"""arch-1 sports/api_archive.py: one NBA / NFL prop's stored line history (apps + sportsbooks, prices) and saved forecasts, from
the canonical store's offer / forecast revisions. Read-only, bounded, alternate lines left out, late revisions never shown."""
import json
import random
import sqlite3
import types
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from sports import api_archive as AR, store, web
from sports.contracts.schema import SideQuote
from sports.tests import helpers as h

T = datetime(2026, 10, 23, 12, tzinfo=timezone.utc)


def _t(m):
    return (T + timedelta(minutes=m)).isoformat().replace("+00:00", "Z")


def _book(oid, line, m, over, under, variant="main", availability="open"):
    return h.offer(platform="fanduel", oid=oid, line=line, variant=variant, availability=availability, observed_at=_t(m),
                   sides=(SideQuote("over", True, "decimal", price=over), SideQuote("under", True, "decimal", price=under)))


@pytest.fixture
def con():
    c = store.connect()
    yield c
    c.close()


def _seed(c):
    rid = {}
    for m, line in ((0, 20.5), (30, 21.5), (90, 22.5)):                      # PrizePicks: one id, two moves
        rid[line] = store.put(c, h.offer(oid="pp:1", line=line, observed_at=_t(m)))["record_id"]
    store.put(c, _book("fd:20.5", 20.5, 5, 1.91, 1.91))                     # FanDuel: open, price move, line move (new id)
    store.put(c, _book("fd:20.5", 20.5, 20, 1.80, 2.02))
    store.put(c, _book("fd:20.5", 20.5, 25, 1.80, 2.02, availability="removed"))
    store.put(c, _book("fd:21.5", 21.5, 25, 1.95, 1.87))
    store.put(c, _book("fd:alt25", 25.5, 6, 3.1, 1.3, variant="alternate"))  # an alternate line is not FanDuel's own line
    store.put(c, h.offer(oid="pp:other", line=9.5, stat="rebounds", observed_at=_t(1)))   # another stat
    for m, line, po in ((2, 20.5, 0.56), (32, 21.5, 0.51), (33, 21.5, 0.51), (92, 22.5, 0.47)):
        store.put(c, h.forecast(forecast_at=_t(m), line=line, offer_snapshot_ids=(rid[line],), p_over=po, p_under=round(1 - po, 4), p_push=0.0,
                                p_over_given_no_push=po, p_under_given_no_push=round(1 - po, 4),
                                chosen_side="over" if po > 0.5 else "under", model_version="m-1"))
    c.commit()


def test_series_per_platform_with_prices_and_forecasts(con):
    _seed(con)
    doc = AR.read(con, "nba", "nba:espn:1", "nba:player:espn:3134907", "points", "full_game")
    by = {(s["platform"], s["variant"]): s for s in doc["series"]}
    assert set(by) == {("prizepicks", "standard"), ("fanduel", "standard")}
    pp = by[("prizepicks", "standard")]
    assert [(p["line"], p["kind"]) for p in pp["points"]] == [(20.5, "open"), (21.5, "move"), (22.5, "move")]
    assert pp["opened"] == {"at": _t(0), "line": 20.5} and pp["moves"] == 2 and pp["kind"] == "app"
    fd = by[("fanduel", "standard")]
    assert [(p["line"], p["kind"]) for p in fd["points"]] == [(20.5, "open"), (20.5, "price"), (21.5, "move")]
    assert fd["points"][1]["over"] == {"price": 1.8, "format": "decimal"} and fd["kind"] == "book"
    assert all(p["line"] != 25.5 for p in fd["points"])
    fc = doc["forecasts"]
    assert [(f["line"], f["side"], f["p_over"]) for f in fc] == [(20.5, "over", 0.56), (21.5, "over", 0.51), (22.5, "under", 0.47)]
    assert doc["complete"] is True


def test_pulled_then_listed_again():
    o = lambda line, m, av="open": (_t(m), "x", types.SimpleNamespace(line=line, availability=av, sides=()))  # noqa: E731
    pts = AR.series_of([o(20.5, 0), o(20.5, 5, "removed"), o(20.5, 9), o(21.5, 12)])
    assert [(p["line"], p["kind"]) for p in pts] == [(20.5, "open"), (None, "pulled"), (20.5, "open"), (21.5, "move")]


def test_downsample_bound():
    pts = [{"at": _t(i), "line": 20.5 + (i // 50)} for i in range(1000)]
    out = AR.downsample(pts)
    assert len(out) <= AR.MAX_POINTS and out[0] is pts[0] and out[-1] is pts[-1]
    assert {p["line"] for p in out} == {p["line"] for p in pts}


def test_view_flag_and_bad_request(con, monkeypatch):
    _seed(con)

    @contextmanager
    def ro():
        c = store.connect(read_only=True)
        try:
            yield c
        finally:
            c.close()
    monkeypatch.setattr(web, "store_ro", lambda budget_s=None: ro())
    req = types.SimpleNamespace(query={"league": "nba", "event": "nba:espn:1", "player": "nba:player:espn:3134907", "stat": "points"})
    st, doc = AR.view(req)
    assert st == 200 and doc["series"] and doc["forecasts"] and doc["scope"] == "full_game"
    assert AR.view(types.SimpleNamespace(query={"league": "mlb", "event": "e", "player": "p", "stat": "s"}))[0] == 400
    assert AR.view(types.SimpleNamespace(query={"league": "nba", "event": "e; drop", "player": "p", "stat": "s"}))[0] == 400
    monkeypatch.setenv("SCOUT_ARCHIVE_1220", "0")
    assert AR.view(req)[0] == 404
    # review #12: the flag first - off is not found whatever the input (never a 400 that says the route exists)
    assert AR.view(types.SimpleNamespace(query={"league": "mlb", "event": "e; drop"}))[0] == 404
    monkeypatch.delenv("SCOUT_ARCHIVE_1220")
    monkeypatch.setenv("SCOUT_WB_MOVEMENT", "0")
    assert AR.view(req)[0] == 404


def test_route_registered_member_only():
    assert web.ROUTES["/api/sports/archive"] == ("sports.api_archive:view", web.MEMBER, ("GET",))


def test_over_the_cap_keeps_the_newest_and_says_so(con, monkeypatch):
    _seed(con)
    monkeypatch.setattr(AR, "OFFER_ROWS", 3)
    doc = AR.read(con, "nba", "nba:espn:1", "nba:player:espn:3134907", "points", "full_game")
    assert doc["complete"] is False
    pp = next(s for s in doc["series"] if s["platform"] == "prizepicks")
    assert pp["points"][-1]["line"] == 22.5 and pp["opened"] is None      # the newest move is kept; no open time claimed
    assert pp["points"][0]["kind"] == "seen"


# ---------------------------------------------------------------------- speed-02: the rows are chosen from index entries alone
@pytest.fixture
def mem():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    store.migrate(c)
    yield c
    c.close()


KEY = ("nba", "nba:espn:1", "nba:player:made:1", "points", "full_game")


def _raw(c, n, seed):
    """n made-up rows written straight into the table: other games, players, stats, scopes, late rows and many equal times."""
    r, rows = random.Random(seed), []
    for i in range(n):
        ev = r.choices(["nba:espn:1", "nba:espn:2", "nba:espn:3", None], [5, 3, 2, 1])[0]
        pid, st = r.choices(["nba:player:made:1", "nba:player:made:2"], [4, 1])[0], r.choices(["points", "rebounds"], [4, 1])[0]
        sc, m, late = r.choices(["full_game", "first_half"], [5, 1])[0], r.randrange(40), int(r.random() < .15)
        if r.random() < .6:
            src, key, price = r.choice(["prizepicks", "fanduel", "kalshi"]), f"k{r.randrange(5)}", round(r.uniform(1.5, 2.5), 2)
            rec = h.offer(platform=src, oid=key, line=20.5 + r.randrange(3), stat=st, scope=sc, event_id=ev, player_id=pid,
                          variant=r.choice(["standard", "goblin", "main", "alternate", "ladder_rung"]), observed_at=_t(m),
                          availability=r.choice(["open", "open", "removed"]), sides=(SideQuote("over", True, "decimal", price=price),))
        else:
            src, key, p = "m-1", str(i), r.choice([.4, .55, .61])
            rec = h.forecast(forecast_at=_t(m), event_id=ev, player_id=pid, stat=st, scope=sc, line=20.5 + r.randrange(3), p_over=p,
                             p_under=round(1 - p, 4), p_push=0.0, p_over_given_no_push=p, p_under_given_no_push=round(1 - p, 4))
        rows.append((rec.KIND, f"made:{i}", src, key, i, str(i), "1", "nba", ev, pid, st, _t(m), _t(m), store._pack(rec.to_dict()), late))
    c.executemany("INSERT INTO records (kind, record_id, source, source_key, revision, content_hash, schema_version, league, event_id, "
                  f"player_id, stat, known_at, stored_at, payload, late) VALUES ({','.join('?' * 15)})", rows)
    c.commit()


def test_the_rows_are_chosen_without_opening_another_game(mem):
    _raw(mem, 400, 1)
    for kind in ("offer", "forecast"):
        plan = [r[3] for r in mem.execute("EXPLAIN QUERY PLAN " + AR._PICK, dict(kind=kind, pid=KEY[2], stat=KEY[3], ev=KEY[1]))]
        reads = [x for x in plan if x.startswith(("SEARCH", "SCAN"))]
        assert len(reads) == 4 and all("COVERING INDEX" in x and x.startswith("SEARCH") for x in reads), plan
        assert not any("TEMP B-TREE" in x for x in plan)
    # read() really goes that way: both kinds choose with _PICK, every payload is fetched by row id, all in one transaction
    assert AR._indexed(mem) is True
    ran = []
    mem.set_trace_callback(lambda sql: ran.append((sql, mem.in_transaction)))
    AR.read(mem, *KEY)
    mem.set_trace_callback(None)
    reads = [(sql, inside) for sql, inside in ran if " FROM records" in sql]
    picks = [sql for sql, _ in reads if sql.startswith(AR._PICK.split(" WHERE ")[0])]
    assert len(picks) == 2 and "'offer'" in picks[0] and "'forecast'" in picks[1]
    rest = [sql for sql, _ in reads if sql not in picks]
    assert rest and all("payload FROM records WHERE rid IN (" in sql for sql in rest)
    assert all(inside for _, inside in reads) and not mem.in_transaction
    # every payload that is read belongs to this game, player and stat
    seen, get = [], store._unpack
    store_unpack = lambda blob: seen.append(get(blob)) or seen[-1]          # noqa: E731
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(store, "_unpack", store_unpack)
        AR.read(mem, *KEY)
    assert seen and {(d["event_id"], d["player_id"], d["stat"]) for d in seen} == {KEY[1:4]}


@pytest.mark.parametrize("cap", [6000, 7, 1])
def test_same_answer_as_the_plain_query(mem, monkeypatch, cap):
    monkeypatch.setattr(AR, "OFFER_ROWS", cap)
    monkeypatch.setattr(AR, "FC_ROWS", cap)
    monkeypatch.setattr(AR, "BATCH", 3)
    full = 0
    for seed in range(12):
        mem.execute("DELETE FROM records")
        _raw(mem, 120, seed)
        for ev in ("nba:espn:1", "nba:espn:2", "nba:espn:none"):
            for sc in ("full_game", "first_half"):
                a = ("nba", ev, KEY[2], "points", sc)
                new = AR.read(mem, *a)
                with monkeypatch.context() as mp:
                    mp.setattr(AR, "_indexed", lambda c: False)             # one plain SELECT ... ORDER BY known_at DESC, rid DESC
                    assert json.dumps(new) == json.dumps(AR.read(mem, *a)), (seed, a)
                full += bool(new["series"] and new["forecasts"])
    assert full and not mem.in_transaction


def test_an_old_store_without_the_index_still_answers(con):
    _seed(con)
    a = ("nba", "nba:espn:1", "nba:player:espn:3134907", "points", "full_game")
    want = AR.read(con, *a)
    con.execute("DROP INDEX records_event")
    assert not AR._indexed(con) and AR.read(con, *a) == want


def test_out_of_time_answers_with_the_newest_rows_and_says_part(con, monkeypatch):
    """The disk is slow: the newest rows are shown as a part, never an error and never an empty history."""
    _seed(con)
    a = ("nba", "nba:espn:1", "nba:player:espn:3134907", "points", "full_game")
    monkeypatch.setattr(AR, "BATCH", 3)
    clock = iter(range(0, 10_000, 10))
    monkeypatch.setattr(AR, "time", types.SimpleNamespace(monotonic=lambda: next(clock)))
    doc = AR.read(con, *a)
    assert doc["complete"] is False and doc["series"] and doc["forecasts"][-1]["line"] == 22.5
    assert all(s["opened"] is None for s in doc["series"])                  # part of the history: no open time is claimed
    pp = next(s for s in doc["series"] if s["platform"] == "prizepicks")
    assert pp["points"][-1]["line"] == 22.5
    # nor by the first point: the oldest reading that was reached is "seen", never "open"
    assert all(s["points"][0]["kind"] == "seen" for s in doc["series"])
    assert not any(p["kind"] == "open" for s in doc["series"] for p in s["points"])


@pytest.mark.parametrize("batch", [1, 3, 400])
def test_a_history_read_to_its_end_is_whole_however_slow(mem, monkeypatch, batch):
    """The clock is past the limit after the first batch: a read with no row left is not a part (and an alternate-only prop is
    not an error)."""
    store.put(mem, h.offer(oid="pp:1", line=20.5, observed_at=_t(0)))
    if batch != 1:
        for m, line in ((30, 21.5), (90, 22.5)):
            store.put(mem, h.offer(oid="pp:1", line=line, observed_at=_t(m)))
    mem.commit()
    a = ("nba", "nba:espn:1", "nba:player:espn:3134907", "points", "full_game")
    monkeypatch.setattr(AR, "BATCH", batch)
    clock = iter(range(0, 10_000, 10))
    monkeypatch.setattr(AR, "time", types.SimpleNamespace(monotonic=lambda: next(clock)))
    doc = AR.read(mem, *a)
    assert doc["complete"] is True and doc["series"][0]["opened"] == {"at": _t(0), "line": 20.5}
    assert doc["series"][0]["points"][0]["kind"] == "open"
    mem.execute("DELETE FROM records")
    store.put(mem, _book("fd:alt", 30.5, 5, 3.1, 1.3, variant="alternate"))
    mem.commit()
    assert AR.read(mem, *a) == {"series": [], "forecasts": [], "complete": True}


def test_out_of_time_with_nothing_to_show_is_an_error(con, monkeypatch):
    """Only alternate lines were reached in time: 503 and a Retry (web.dispatch), never "no history" - and nothing is cached."""
    _seed(con)
    for i in range(4):
        store.put(con, _book(f"fd:alt{i}", 30.5 + i, 200 + i, 3.1, 1.3, variant="alternate"))
    con.commit()
    a = ("nba", "nba:espn:1", "nba:player:espn:3134907", "points", "full_game")
    monkeypatch.setattr(AR, "BATCH", 3)
    assert AR.read(con, *a)["complete"] is True
    clock = iter(range(0, 10_000, 10))
    monkeypatch.setattr(AR, "time", types.SimpleNamespace(monotonic=lambda: next(clock)))
    with pytest.raises(web.Busy):
        AR.read(con, *a)
    assert not con.in_transaction
    # the newest row of all is a main line's removal: still nothing to show, still an error
    store.put(con, _book("fd:gone", 21.5, 300, 1.9, 1.9, availability="removed"))
    con.commit()
    with pytest.raises(web.Busy):
        AR.read(con, *a)
    assert not con.in_transaction


def test_a_failed_read_is_an_error_never_an_empty_history(con, monkeypatch):
    _seed(con)

    def broken(blob):
        raise sqlite3.OperationalError("interrupted")
    monkeypatch.setattr(store, "_unpack", broken)
    with pytest.raises(sqlite3.OperationalError):
        AR.read(con, "nba", "nba:espn:1", "nba:player:espn:3134907", "points", "full_game")
    assert not con.in_transaction                                           # the connection goes back clean
