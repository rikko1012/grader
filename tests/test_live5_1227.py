"""live5-1227: moved lines on open pages (live_lines) beside what the boards gained since: a board stake with its own end, the row holds of
publication_watch, a listing-only first answer, background passes that ask for room first, withdrawn boards. Rows here are made up."""
import json
import random
import threading
import time
from types import SimpleNamespace

import pytest

import live_lines as ll
import workspace_api
from tests.test_live_lines_1223 import HEAD, NODE, dump, kept, lines, newest, node, put, row, settle, stamp, ver  # noqa: F401
from tests.test_workspace_api import env, get  # noqa: F401


def staked(rng, n, until, **more):
    r = row(rng, n, "prizepicks")
    r["event"]["label"] = "A at B"
    r["scout"].update(stake_basis="board", stake_until=until, **more)
    return r


def replay(tmp_path, a, b, key="nba"):
    ans = json.loads(ll.delta(key, ver(a), "")[0])
    assert node(tmp_path, [{"v": ver(a), "base": a.decode(), "answer": json.dumps(ans), "to": ver(b), "want": b.decode()}]) == ["1", "0"]
    return ans["steps"][0]["lists"]["records"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_board_stakes_end_moves_as_a_time_and_a_new_stake_as_a_row(lines, tmp_path):
    rng = random.Random(1)
    recs = [staked(rng, i, 1798013952.25 + (i % 3)) if i % 2 else row(rng, i) for i in range(400)]
    a = dump(dict(HEAD, records=recs))
    put("nba", a)
    for r in recs:                                               # the app was read again: every read time and every stake's end moves
        r["offer"]["seen_at"] = stamp(30)
        if "stake_until" in r["scout"]:
            r["scout"]["stake_until"] += 30
    b = dump(dict(HEAD, records=recs))
    put("nba", b)
    assert "put" not in replay(tmp_path, a, b) and len(ll.delta("nba", ver(a), "")[0]) < 1500
    recs[1]["scout"].update(units=0.0)                           # taken away, given, and another size: rows, never "the same"
    del recs[1]["scout"]["stake_until"], recs[1]["scout"]["stake_basis"]
    recs[2]["scout"].update(stake_basis="board", stake_until=1798013999.0, units=1.0)
    recs[3]["scout"]["units"] = 1.5
    c = dump(dict(HEAD, records=recs))
    put("nba", c)
    assert [i for i, _ in replay(tmp_path, b, c)["put"]] == [1, 2, 3]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_an_end_that_is_not_the_rows_own_stake_moves_the_row(lines, tmp_path):
    rng = random.Random(2)
    recs = [row(rng, i) for i in range(12)]
    for r in recs:
        r["event"]["label"] = "A at B"
    recs[4]["scout"]["other"] = {"x": 1, "stake_until": 1798013952.0}
    recs[5]["offer"]["over"].update(stake_until=1798013952.0)
    recs[6]["history"] = {"a": 1, "stake_until": 1798013952.0}
    recs[7]["event"]["label"] = '{"scout":{"x":1,"stake_until":5}'
    a = dump(dict(HEAD, records=recs))
    put("nba", a)
    recs[4]["scout"]["other"]["stake_until"] += 1
    recs[5]["offer"]["over"]["stake_until"] += 1
    recs[6]["history"]["stake_until"] += 1
    b = dump(dict(HEAD, records=recs))
    put("nba", b)
    assert [i for i, _ in replay(tmp_path, a, b)["put"]] == [4, 5, 6]


def test_a_new_hold_on_rows_ends_the_version_at_once(lines, monkeypatch):
    import league_ready
    hold = {"hold_rev": 0}
    monkeypatch.setattr(league_ready, "_slot", lambda sport: hold)
    a = dump(dict(HEAD, records=[row(random.Random(3), i) for i in range(5)]))
    put("nhl", a)
    assert ll.stamps(["nhl"])["nhl"]["v"] == ver(a)
    hold["hold_rev"] = 4                                         # publication_watch holds a row this version still shows
    assert not ll.stamps(["nhl"]) and json.loads(ll.delta("nhl", ver(a))[0])["wait"] is True
    e = {"etag": '"%s"' % ver(a), "at": time.time(), "same": ((), ()) + ll._rules("nhl")[:-1], "hold_rev": 0}
    ll.ready(SimpleNamespace(_v3_on=lambda: True), "nhl", e, lambda: a)        # an answer from before the hold that goes out only now
    settle()
    assert not ll.stamps(["nhl"])
    ll.ready(SimpleNamespace(_v3_on=lambda: True), "nhl", dict(e, at=time.time(), hold_rev=4), lambda: a)
    settle()
    assert ll.stamps(["nhl"])["nhl"]["v"] == ver(a)


def test_the_listing_alone_is_no_version_of_the_board(env, lines, monkeypatch):
    """workspace_ready._first_listing: readers of the first minute get the listing without an ETag. The next full board is not a step from it."""
    import workspace_ready
    monkeypatch.setattr("server.Handler._v3_on", lambda self: True)
    monkeypatch.setattr(workspace_api, "_sport_q", lambda h, srv, q: q.get("sport"))
    body = dump(dict(HEAD, records=[row(random.Random(4), i) for i in range(4)]))
    got = {"body": body, "etag": None, "br": None}
    monkeypatch.setattr(workspace_ready, "answer", lambda srv, sport, make: got)
    assert get(env, "board?sport=nba")[0] == 200
    settle()
    assert not ll._B and not ll._QUEUE
    got["etag"] = '"%s"' % ver(body)
    assert get(env, "board?sport=nba")[0] == 200
    settle()
    assert ll.stamps(["nba"])["nba"]["v"] == ver(body)


def test_an_open_page_never_builds_an_ended_board_itself(kept, monkeypatch):
    """The pump asks for main's own background pass and takes the answer once it may be served."""
    wr = kept.wr
    kept.keep(kept.body(1.5), kept.snap(1), kept.src())
    started = []
    monkeypatch.setattr(wr, "_start", lambda srv, sport, make, first=False: started.append(sport))
    make = lambda *a: pytest.fail("built on the pump's own thread")                      # noqa: E731
    srv = SimpleNamespace(_board_stale=lambda key: 60)
    assert wr.look(srv, "nba", make) is True and started == []
    wr._READY["nba"]["until"] = time.time() - 1                  # a price on it ended
    wr._ENDED["nba"] = 0
    assert wr.look(srv, "nba", make) is False and started == ["nba"]
    wr._ENDED["nba"] = time.time()                               # one pass every few seconds at most
    assert wr.look(srv, "nba", make) is False and started == ["nba"]


def test_a_league_that_ended_is_left_to_its_worker(lines, monkeypatch):
    import league_ready as lr
    import membudget
    lr.reset()
    monkeypatch.setattr(lr, "_why_not", lambda sport, e, now: e["why"])
    monkeypatch.setattr(lr, "warm_on", lambda: True)
    monkeypatch.setattr(membudget, "optional_room", lambda *a: False)
    assert lr.look("nhl") is False                               # nothing made yet and no room: later
    for sport in ("nhl", "cs2"):
        lr._READY[sport] = {"at": time.time(), "why": None}
    assert lr.look("nhl") and lr.look("cs2") and not lr._DUE
    for e in lr._READY.values():
        e["why"] = "price or list ended"
    assert lr.look("nhl") is False and lr._DUE == {"nhl"} and lr._WAKE.is_set()
    assert lr.look("cs2") is False and lr._DUE == {"nhl"}        # its short-lived answer is made on the readers' path, when there is room
    monkeypatch.setattr(membudget, "optional_room", lambda *a: True)
    assert lr.look("cs2") is True
    lr.reset()


def test_without_room_no_other_board_is_built_for_open_pages(lines, monkeypatch):
    import membudget
    built = []
    for name in ("get_board", "get_book_board"):
        monkeypatch.setattr(workspace_api, name, lambda *a, name=name: built.append(name))
    import league_ready
    monkeypatch.setattr(league_ready, "on", lambda: False)
    monkeypatch.setattr(membudget, "optional_room", lambda *a: False)
    workspace_api._live_board(None, None, "cs2")
    workspace_api._live_board(None, None, "nba:novig")
    assert built == []
    monkeypatch.setattr(membudget, "optional_room", lambda *a: True)
    workspace_api._live_board(None, None, "cs2")
    workspace_api._live_board(None, None, "nba:novig")
    assert built == ["get_board", "get_book_board"]


def test_the_look_of_an_open_page_gives_way_to_a_members_own_read(lines, monkeypatch):
    """nobody waits for it: its builds are optional ones that leave the last slot free, and the mark ends with the look, also after an error"""
    import background_turn
    import league_ready
    import membudget
    marks, mark = [], lambda: getattr(background_turn.LOCAL, "discovery", False)
    monkeypatch.setattr(league_ready, "on", lambda: False)
    monkeypatch.setattr(membudget, "optional_room", lambda *a: True)
    for name in ("get_board", "get_book_board"):
        monkeypatch.setattr(workspace_api, name, lambda *a: marks.append(mark()))
    workspace_api._live_board(None, None, "cs2")
    workspace_api._live_board(None, None, "nba:novig")
    assert marks == [True, True] and not mark()

    def broken(*a):
        raise RuntimeError("no board")
    monkeypatch.setattr(workspace_api, "get_board", broken)
    with pytest.raises(RuntimeError):
        workspace_api._live_board(None, None, "cs2")
    assert not mark()


def test_a_withdrawn_board_is_not_led_on(env, lines, monkeypatch):
    import book_providers
    import workspace_books
    monkeypatch.setattr(workspace_api, "_v3_request", lambda h: True)
    monkeypatch.setattr(workspace_api, "_live_board", lambda h, srv, key: None)
    monkeypatch.setattr(book_providers, "providers", lambda: {"epick": {"sports": ["cs2"], "source": "direct"}})
    monkeypatch.setattr(book_providers, "enabled", lambda pid: True)
    a = dump(dict(HEAD, sport="cs2", records=[row(random.Random(5), 1, "epick")]))
    put("cs2:epick", a)
    assert get(env, "live?on=cs2:epick")[1]["b"]["cs2:epick"]["v"] == ver(a)
    monkeypatch.setattr(workspace_books, "withdrawn", lambda pid: pid == "epick")
    assert get(env, "live?on=cs2:epick")[1]["b"] == {} and get(env, "live?board=cs2:epick&since=" + ver(a))[0] == 404


def test_a_member_without_this_sport_hears_nothing_of_it(env, lines, monkeypatch):
    monkeypatch.setattr(workspace_api, "_v3_request", lambda h: True)
    monkeypatch.setattr(workspace_api, "_live_board", lambda h, srv, key: None)
    monkeypatch.setattr(workspace_api, "access", lambda h, srv, q: {"cs2": True, "nba": False})
    a = dump(dict(HEAD, records=[row(random.Random(6), 1)]))
    put("nba", a)
    assert get(env, "live?on=nba")[1]["b"] == {} and get(env, "live?board=nba&since=" + ver(a))[0] == 404


def test_the_pump_ends_with_the_last_open_page(lines, monkeypatch):
    monkeypatch.setattr(ll, "PUMP_S", .02)
    monkeypatch.setattr(ll, "ASKED_S", .3)
    made, seen = [], threading.Event()
    ll.ask(None, ["cs2"], lambda h, srv, key: (made.append(key), seen.set()))
    assert seen.wait(5)
    t = time.time()
    while ll._PUMP[0] is not None and time.time() - t < 5:
        time.sleep(.02)
    n = len(made)
    time.sleep(.3)
    assert ll._PUMP[0] is None and len(made) == n
