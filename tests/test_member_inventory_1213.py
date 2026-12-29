"""Quarter/half and unsupported lines are discoverable without acquiring a grade."""

import json
import time
from types import SimpleNamespace

import pytest

import workspace_api as api
import workspace_listings as lists
import workspace_sports as ws


FIXTURE = 1809000000


def rows():
    return [
        [
            "a",
            FIXTURE + 300,
            "g",
            "p",
            "Test Guard",
            "SAS",
            "GSW",
            "G",
            "points",
            "Points",
            "q1",
            7.5,
            True,
            True,
            0,
        ],
        [
            "b",
            FIXTURE + 300,
            "g",
            "p",
            "Test Guard",
            "SAS",
            "GSW",
            "G",
            "points",
            "Points",
            "first_half",
            11,
            1.05,
            None,
            0,
        ],
    ]


def document(rr=None, book="prizepicks", at=FIXTURE):
    return {"books": [dict(v=1, league="nba", at=at, rows=rows() if rr is None else rr, book=book)]}


def locked_inventory(*, early_single=0, other_game=False):
    # PP shortens every later quote for this game after a verified tip change.
    # An NBA Q1 single can also start ten minutes before the updated tip.
    first, other = rows()
    first[2] = "207497"
    first.append(FIXTURE + 60)
    other[2:7] = ["207498", "p2", "Other Guard", "BOS", "NYK"]
    src = document([first, other] if other_game else [first])
    src["books"][0]["prior_locks"] = {first[2]: [first[-1], first[1] + early_single]}
    return src


def ready(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: FIXTURE + 1)
    monkeypatch.setattr(lists, "LIVE", {})
    monkeypatch.setenv("SCOUT_LISTED_KEEP", "0")          # the 225 s of before, second by second; the longer life: test_listed_keep_1223.py
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    monkeypatch.setattr(api, "_sport_q", lambda *args: "nba")
    monkeypatch.setattr(api, "_adapter", lambda *args: ws)


class Response:
    def send(self, status, body):
        return status, body

    def send_shared(self, key, status, body, **kw):
        return status, json.loads(body)


def fake():
    def shared(key, fn, ttl):
        return fn()

    return SimpleNamespace(shared=shared)


def test_cold_primary_and_no_forecasts_still_have_card_and_hint(monkeypatch):
    ready(monkeypatch)
    monkeypatch.setattr(ws, "snapshot", lambda *a: None)
    monkeypatch.setattr(ws, "call", lambda *a, **kw: (document(book="underdog"), "v1"))
    srv = fake()
    assert api.get_sport_lines(Response(), srv, {}, None, None, None) == (
        200,
        dict(sport="nba", books=["underdog"]),
    )
    status, board = api.get_board(Response(), srv, {}, None, None, None)
    assert status == 200 and len(board["records"]) == 2
    for i, r in enumerate(board["records"]):
        assert r["inventory_only"] and r["research_only"] and not r["slip_ok"]
        assert all(r["scout"][k] is None for k in ("side", "grade", "p_side", "units", "projection"))
        assert r["market"]["period"] == rows()[i][10]
        assert r["offer"]["under"]["offered"] is (i == 0)
        st, card = api._line_for(srv, "nba", "underdog", r["offer"]["offer_id"])
        assert st == 200 and json.loads(card)["record"] == r
    assert not api._line_for(srv, "nba", "prizepicks", r["offer"]["offer_id"])
    assert r["market"]["line_type"] == "over only"
    assert r["offer"]["over"]["payout"] == 1.05


def test_period_binding_line_pushes_zero_h2h_and_expiry(monkeypatch):
    ready(monkeypatch)
    src = document()
    k = lists._binding("nba", rows()[0])
    series = [["2027-03-01", "GS", 8], ["2027-02-28", "NY", 0], ["2027-02-27", "NY", 15]]
    point = dict(model="history-p1", n=3, projection=7.5, through=series[0][0])
    src["research"] = dict(v=1, at=FIXTURE, league="nba", series={k: ["778", series, point]})
    src["books"][0]["rows"][0][11] = 8
    view = lists.build("nba", None, src, FIXTURE)
    first, second = json.loads(view["body"])["records"]
    assert first["history"]["l10"] == dict(n=3, over=1, under=1, push=1)
    assert first["point_estimate"] == point and first["scout"]["grade"] is None
    assert second["history"]["l10"] is None and "point_estimate" not in second
    key = ("prizepicks", first["offer"]["offer_id"])
    card = json.loads(lists.line(view, *key)[1])
    assert card["h2h"] and [x["value"] for x in card["history"]["series"]] == [8, 0, 15]
    monkeypatch.setattr(time, "time", lambda: FIXTURE + lists.FRESH)
    assert lists.line(view, *key) is None
    assert lists.build("nba", None, src, FIXTURE + lists.FRESH) is None


def test_corrupt_duplicate_late_and_other_sport_are_isolated(monkeypatch):
    monkeypatch.setenv("SCOUT_LISTED_KEEP", "0")
    q = rows()
    doc = document([None, [], *q, q[0], q[0][:11] + [None, True, True, 0]])
    doc["books"] += document(book="underdog", at=FIXTURE - 300)["books"]
    assert len(lists.build("nba", None, doc, FIXTURE)["cards"]) == 2
    assert lists.build("nfl", None, doc, FIXTURE) is None
    assert lists.build("nba", None, doc, FIXTURE + 301) is None


def test_primary_id_survives_exact_quote_once_no_grade_carried_to_a_move():
    app = "underdog"
    r = rows()[0]
    rid = lists._base_id(app, r[0])
    old = {"offer": {"seen_at": lists._iso(FIXTURE - 20), "line": 7.5}, "scout": {"grade": "B"}}
    x = {
        "l": 7.5,
        "st": "points",
        "scope": "q1",
        "o": [1, 1],
        "start": lists._iso(r[1]),
        "rec": lists._dump(old),
    }
    snapshot = {"body": lists._dump(dict(sport="nba", records=[old])), "index": {(app, rid): x}}
    same = lists.build("nba", snapshot, document(book=app), FIXTURE)
    seen = {**old, "offer": {**old["offer"], "seen_at": lists._iso(FIXTURE)}}      # fresh-1223: listed again just now, all else as it was
    assert len(same["cards"]) == 1 and json.loads(same["body"])["records"].count(seen) == 1
    r[11] = 8.5
    new = lists.build("nba", snapshot, document([r], book=app), FIXTURE)
    recs = json.loads(new["body"])["records"]
    assert len(recs) == 1 and recs[0]["offer"]["line"] == 8.5 and recs[0]["scout"]["grade"] is None
    assert json.loads(snapshot["body"])["records"] == [old] and x["l"] == 7.5


def test_optional_reader_failure_does_not_poison_core(monkeypatch):
    ready(monkeypatch)
    snap = {"gen": 2, "index": {}, "body": lists._dump(dict(sport="nba", records=[{"control": 1}]))}
    monkeypatch.setattr(ws, "snapshot", lambda *a: snap)

    def fail(*args, **kw):
        raise ws.Down("temporary")

    monkeypatch.setattr(ws, "call", fail)
    assert api.get_board(Response(), fake(), {}, None, None, None) == (200, json.loads(snap["body"]))
    assert ws._hold("/api/sports/board", dict(league="nba", part="inventory")) is not ws._BREAK
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "0")
    assert lists.view(fake(), "nba", snap) is None


def test_other_fresh_app_survives_the_first_books_cutoff(monkeypatch):
    ready(monkeypatch)
    src = document(at=FIXTURE - 222)
    src["books"] += document(book="underdog")["books"]
    monkeypatch.setattr(ws, "call", lambda *a, **k: (src, None))
    cached = {}
    srv = SimpleNamespace()

    def shared(k, fn, ttl):
        if k not in cached:
            cached[k] = fn()
        return cached[k]

    srv.shared = shared
    v = lists.view(srv, "nba", None)
    assert len(v["cards"]) == 4
    monkeypatch.setattr(time, "time", lambda: FIXTURE + 4)
    v = lists.view(srv, "nba", None)
    assert len(v["cards"]) == 2 and v["counts"] == {"underdog": 2}


@pytest.mark.parametrize("early_single", [0, 600])
def test_early_lock_does_not_create_a_different_event_or_match_after_closing(monkeypatch, early_single):
    ready(monkeypatch)
    src = locked_inventory(early_single=early_single)
    row, = src["books"][0]["rows"]
    original = lists.build("nba", None, document([row[:-1]]), FIXTURE)
    assert lists.build("nba", None, document([row]), FIXTURE) is None  # no matching proof
    assert lists.build("nba", None, locked_inventory(early_single=300), FIXTURE) is None  # unsupported offset
    v = lists.build("nba", None, src, FIXTURE)
    key = next(iter(v["cards"]))
    rec = json.loads(lists.line(v, *key)[1])["record"]
    assert rec["event"]["id"] == json.loads(original["body"])["records"][0]["event"]["id"]
    assert rec["event"]["start_utc"] == lists._iso(FIXTURE + 300)
    assert rec["event"]["lock_utc"] == lists._iso(FIXTURE + 60)
    monkeypatch.setattr(time, "time", lambda: FIXTURE + 60)
    assert lists.line(v, *key) is None
    assert lists.build("nba", None, src, FIXTURE + 61) is None


def test_period_reader_coalesces_different_generations_and_rechecks_expiry(monkeypatch):
    ready(monkeypatch)
    clock=[FIXTURE+1]
    calls=[]
    cached={}
    def shared(key, fn, ttl):
        if key not in cached or cached[key][0] <= clock[0]:
            cached[key]=(clock[0]+ttl,fn())
        return cached[key][1]
    def fetch(*a,**kw):
        calls.append(clock[0])
        return document(at=FIXTURE-222) if len(calls)==1 else document(book="underdog",at=clock[0]),None
    monkeypatch.setattr(ws,"call",fetch)
    monkeypatch.setattr(time,"time",lambda:clock[0])
    srv=SimpleNamespace(shared=shared)
    for i in range(700):
        v=lists.view(srv,"nba",{"gen":1+(i//350)})
        assert v["counts"]=={"prizepicks":2}
    assert calls==[FIXTURE+1]
    clock[0]=FIXTURE+5
    assert lists.view(srv,"nba",{"gen":2}) is None
    assert len(calls)==1
    clock[0]=FIXTURE+22
    assert lists.view(srv,"nba",{"gen":3})["counts"]=={"underdog":2}
    assert calls==[FIXTURE+1,FIXTURE+22]


def test_missing_optional_part_retries_after_one_source_window(monkeypatch):
    ready(monkeypatch)
    calls=[]
    cached={}
    def shared(key, fn, ttl):
        if key not in cached or cached[key][0] <= time.time():
            status,body=fn()
            cached[key]=(time.time()+(ttl if status in (200,404) else 5),(status,body))
        return cached[key][1]
    def fetch(*a,**kw):
        calls.append(time.time())
        return ({"part":"view","rows":{}} if len(calls)==1 else document()),None
    monkeypatch.setattr(ws,"call",fetch)
    srv=SimpleNamespace(shared=shared)
    for t in range(1,21):
        monkeypatch.setattr(time,"time",lambda:FIXTURE+t)
        assert lists.view(srv,"nba",{"gen":t}) is None
    assert calls==[FIXTURE+1]
    monkeypatch.setattr(time,"time",lambda:FIXTURE+21)
    assert len(lists.view(srv,"nba",{"gen":21})["cards"])==2
    assert len(calls)==2


def test_nba_back_to_back_different_opponents_same_utc_day(monkeypatch):
    ready(monkeypatch)
    src = document()
    key = lists._binding("nba", rows()[0])
    games = [["2027-03-01", "GS", 8], ["2027-03-01", "NY", 0], ["2027-02-28", "NY", 15]]
    point = dict(model="history-p1", n=3, projection=7.5, through=games[0][0])
    rec = ["778", games, point]
    src["research"] = dict(v=1, at=FIXTURE, league="nba", series={key: rec})
    view = lists.build("nba", None, src, FIXTURE)
    first = json.loads(view["body"])["records"][0]
    assert first["point_estimate"] == point
    assert first["scout"]["grade"] is None and not first["slip_ok"]
    card = json.loads(lists.line(view, "prizepicks", first["offer"]["offer_id"])[1])
    assert [x["value"] for x in card["history"]["series"]] == [8, 0, 15]
    # Duplicates, misordered rows and three games in one UTC day still fail.
    for invalid in (
        [games[0], games[0], games[2]],
        games[::-1],
        [*games[:2], ["2027-03-01", "SAC", 7]],
    ):
        assert lists._history("nba", rows()[0], {"series": {key: ["778", invalid, point]}}, FIXTURE) == (None, [], None)
    fkey = lists._binding("nfl", rows()[0])
    assert lists._history("nfl", rows()[0], {"series": {fkey: rec}}, FIXTURE) == (None, [], None)


def test_inventory_revalidates_reuses_bytes_and_rebinds(monkeypatch):
    ready(monkeypatch)
    monkeypatch.setattr(lists, "_SOURCES", {})
    requests = []

    def source(*args, etag=None, **kwargs):
        requests.append(etag)
        if len(requests) == 2:
            return ws._NOT_MODIFIED, etag
        doc = document()
        if len(requests) == 3:
            doc["books"][0]["rows"][0][11] = 9.5
            return doc, '"new"'
        return doc, '"old"'

    monkeypatch.setattr(ws, "call", source)
    first = lists.view(fake(), "nba", {"gen": 1})
    monkeypatch.setattr(time, "time", lambda: FIXTURE + 22)
    second = lists.view(fake(), "nba", {"gen": 2})
    assert second["body"] is first["body"]
    assert second["gen"] == 2 and second["at"] == FIXTURE + 22
    assert second["stop"] == first["stop"] == FIXTURE + lists.FRESH
    third = lists.view(fake(), "nba", {"gen": 3})
    assert third["body"] != first["body"]
    assert json.loads(third["body"])["records"][0]["offer"]["line"] == 9.5
    assert requests == [None, '"old"', '"old"']


def test_early_lock_drops_only_expired_row_inside_inventory_window(monkeypatch):
    ready(monkeypatch)
    monkeypatch.setattr(lists, "_SOURCES", {})
    doc = locked_inventory(other_game=True)
    monkeypatch.setattr(time, "time", lambda: FIXTURE + 56)
    calls = []
    cached = {}

    def source(*args, **kw):
        calls.append(time.time())
        return doc, '"unchanged"'

    def shared(key, fn, ttl):
        if key not in cached:
            cached[key] = fn()
        return cached[key]

    monkeypatch.setattr(ws, "call", source)
    srv = SimpleNamespace(shared=shared)
    first = lists.view(srv, "nba", None)
    assert len(first["cards"]) == 2 and first["stop"] == FIXTURE + 60
    monkeypatch.setattr(time, "time", lambda: FIXTURE + 60)
    second = lists.view(srv, "nba", None)
    assert len(second["cards"]) == 1
    assert json.loads(second["body"])["records"][0]["offer"]["line"] == 11
    assert calls == [FIXTURE + 56]
