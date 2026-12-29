"""boards-1223 (league_ready, SCOUT_LEAGUES_READY): every league beside NBA / NFL opens from a kept, compressed answer. One build however
many ask, never past a deadline or a withdrawal, a bounded number of bytes, gone after 30 quiet minutes, one league made at a time."""
import gzip
import json
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import grade_every
import league_ready as lr
import self_audit
import server
import supplemental_quotes as sq
import workspace_api
import workspace_newsports as wn
import workspace_ready as wr
from tests.test_workspace_newsports_1211 import board as read_board, env, ns, offer, publish  # noqa: F401


class Req:
    """What send() needs of a request, and what it sent."""
    cookie = server.Handler.cookie

    def __init__(self, accept="gzip, br", etag=None):
        self.headers = {k: v for k, v in (("Accept-Encoding", accept), ("If-None-Match", etag)) if v}

    def _br_body(self):
        return True

    def send(self, code, body, ctype, headers):
        self.code, self.body, self.sent = code, body, headers


@pytest.fixture
def site(monkeypatch):
    lr.reset()
    wn.reset()
    now = [1_800_000_000.0]
    st = {"n": 0, "now": now, "gate": None, "running": 0, "most": 0, "inputs": ((), (), None, None, ()), "body": {}}
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_inputs", lambda sport, t: st["inputs"])
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    monkeypatch.setattr(lr.time, "time", lambda: now[0])
    monkeypatch.setattr(lr, "_open", lambda sport: sport in ("cfb", "cbb", "nhl"))

    def put(sport, n=1, size=3000):
        body = json.dumps({"sport": sport, "records": [n], "pad": "x" * size}).encode()
        wn._SNAP[sport] = {"body": body, "at": now[0], "built_at": now[0]}
        return body

    def snapshot(srv, sport):
        s = wn._SNAP.get(sport)
        if s and now[0] - s["at"] >= wn.SNAP_TTL:                    # the board layer: read again, the same board
            s.update(at=now[0], built_at=now[0])
        return s

    def make(srv, sport):
        st["n"] += 1
        st["running"] += 1
        st["most"] = max(st["most"], st["running"])
        if st["gate"]:
            assert st["gate"].wait(20)
        st["running"] -= 1
        s = wn._SNAP.get(sport)
        return (s["body"], s) if s else (None, None)
    st.update(put=put, snapshot=snapshot, make=make, get=lambda sport="cfb": lr.answer(server, sport, make),
              warm=lambda **kw: lr.warm_once(server, make, snapshot, **kw))
    for s in ("cfb", "cbb", "nhl"):
        put(s)
    yield st
    lr.reset()
    wn.reset()


def text(e):
    r = Req()
    lr.send(r, server, e)
    return server.brotli.decompress(r.body)


def test_700_first_readers_make_one_build_and_all_get_the_whole_answer(site):
    site["gate"] = threading.Event()
    with ThreadPoolExecutor(max_workers=700) as pool:
        futures = [pool.submit(site["get"]) for _ in range(700)]
        time.sleep(.5)
        site["gate"].set()
        got = [f.result(30) for f in futures]
    assert site["n"] == 1 and all(e is got[0] for e in got)
    assert text(got[0]) == wn._SNAP["cfb"]["body"]


def test_readers_never_wait_for_the_next_answer(site):
    first = site["get"]()
    site["now"][0] += lr.FRESH_S
    new = site["put"]("cfb", 2)
    assert site["get"]() is first and "cfb" in lr._DUE and lr._WAKE.is_set() and site["n"] == 1
    site["warm"]()
    assert text(site["get"]()) == new


def test_what_is_kept_is_the_compressed_answer_and_numbers(site):
    site["put"]("cfb", size=400_000)
    prices = tuple({"book": "x", "n": i} for i in range(500))
    site["inputs"] = ((), (("dabble", 5.0, prices),), (7.0, prices), None, ())
    e = site["get"]()
    assert e["size"] > 400_000 and lr._weight(e) < 4000

    def walk(x):
        if isinstance(x, (tuple, list, set, frozenset)):
            return sum(walk(y) for y in x)
        return sum(walk(y) for y in x.values()) if isinstance(x, dict) else len(x) if isinstance(x, (bytes, str)) else 1
    assert walk({k: v for k, v in e.items() if k != "lock"}) < 5000                  # no text, no price rows, no snapshot
    assert e["prices"][0] == (("dabble", 5.0, 500),) and e["prices"][1] == (7.0, 500)


@pytest.mark.parametrize("accept,coding", [("gzip, deflate, br", "br"), ("gzip", "gzip"), (None, None)])
def test_each_client_gets_what_the_old_path_sends(site, accept, coding):
    e, body = site["get"](), wn._SNAP["cfb"]["body"]
    new, old = Req(accept), Req(accept)
    lr.send(new, server, e)
    server.Handler.send_shared(old, ("t", accept), 200, body)
    assert (new.code, new.body, new.sent) == (old.code, old.body, old.sent) and new.sent.get("Content-Encoding") == coding
    raw = server.brotli.decompress(new.body) if coding == "br" else gzip.decompress(new.body) if coding else new.body
    assert raw == body
    again = Req(accept, new.sent["ETag"])
    lr.send(again, server, e)
    assert again.code == 304 and again.body == b"" and again.sent["ETag"] == new.sent["ETag"]


@pytest.mark.parametrize("change,late", [("price ended", True), ("board age", True), ("source gone", True), ("hold", False), ("switch", False),
                                         ("price ended, then a hold", False), ("board taken away", False), ("document age", False)])
@pytest.mark.parametrize("grace", ["1", "0"])
def test_a_deadline_or_a_withdrawal_follows_the_nba_boards_rule(site, monkeypatch, change, late, grace):
    """workspace_ready's rule: what ended moments ago is served while the next answer is made, a hold or a switch counts at once."""
    monkeypatch.setenv("SCOUT_BOARD_GRACE", grace)
    site["inputs"] = ((), (("dabble", 1, ()),), None, None, ())
    b = wn._SNAP["cfb"]["body"]
    sq.CACHE["cfb"] = (b, None, None, site["now"][0], site["now"][0] + 45, b, site["now"][0] + 60, b"")
    if change == "document age":
        sq.CACHE.clear()
        wn._SNAP["cfb"]["built_at"] -= wn.SNAPSHOT_MAX_AGE_S - 30
    first = site["get"]()
    site["now"][0] += 10
    assert site["get"]() is first and site["n"] == 1
    if change.startswith("price ended"):
        site["now"][0] += 50
        if "hold" in change:
            monkeypatch.setitem(self_audit._STATE, "gen", self_audit._STATE["gen"] + 1)
    elif change == "document age":
        site["now"][0] += 20
    elif change == "board age":
        lr._READY["cfb"]["until"] = float("inf")
        site["now"][0] += 70
    elif change == "hold":
        monkeypatch.setitem(self_audit._STATE, "gen", self_audit._STATE["gen"] + 1)
    elif change == "switch":
        monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "0")
    elif change == "source gone":
        site["inputs"] = ((), (), None, None, ())
    else:
        wn.reset()
        assert site["get"]() is None
        return
    new = site["put"]("cfb", 2)
    sq.CACHE.clear()
    if late and grace == "1":
        assert site["get"]() is first and "cfb" in lr._DUE and site["n"] == 1
        site["now"][0] += wr.BOARD_S                                                   # ... and never for long
        new = site["put"]("cfb", 3)
    assert text(site["get"]()) == new and site["n"] == 2


def test_cs2_is_never_served_past_its_own_short_limit(site, monkeypatch):
    monkeypatch.setattr(workspace_api, "_SNAP", {"body": b"{}", "at": site["now"][0]})
    monkeypatch.setattr(lr, "_make", lambda *a: pytest.fail("made"))
    e = {"at": site["now"][0], "snap_at": site["now"][0], "until": float("inf"), "hard": float("inf"), "have": set(), "prices": None}
    e["same"], e["have"], e["prices"] = lr._sources("cs2", site["now"][0])
    site["now"][0] += lr.LIVE_S - 1
    assert lr._why_not("cs2", e, site["now"][0]) is None
    site["now"][0] += 1
    assert not lr._late_ok("cs2", e, lr._why_not("cs2", e, site["now"][0]), site["now"][0])


def test_an_answer_whose_price_rows_have_no_known_end_is_made_again_soon(site):
    sq.CACHE["cfb"] = (b"other", None, None, 0, 0, b"another board", site["now"][0] + 600, b"")
    e = site["get"]()
    assert e["until"] - site["now"][0] == lr.UNKNOWN_S


def test_no_board_is_said_once_not_built_by_everybody_who_waited(site):
    wn._SNAP.clear()
    with ThreadPoolExecutor(max_workers=100) as pool:
        assert set(pool.map(lambda _: site["get"](), range(300))) == {None}
    assert site["n"] == 1


def test_a_failed_pass_keeps_the_answer_and_never_turns_a_reader_away(site):
    first = site["get"]()
    site["now"][0] += lr.WARM_S

    def broken(srv, sport):
        raise RuntimeError("down")
    site["put"]("cfb", 2)
    lr.warm_once(server, broken, site["snapshot"])
    assert lr.STATS["errors"] and site["get"]() is first
    site["now"][0] += lr.BOARD_S
    new = site["put"]("cfb", 3)
    assert text(site["get"]()) == new


def test_opening_the_app_makes_the_leagues_ready_one_at_a_time(site):
    assert site["warm"]() == []                                                       # nobody here: nothing is made
    lr.used()
    assert lr._WAKE.is_set()
    assert site["warm"](ready=lambda: False) == []                                    # not while the site is starting
    assert site["warm"]() == ["cfb", "cbb", "nhl"] and site["most"] == 1 and site["n"] == 3
    for s in ("nhl", "cbb", "cfb"):
        site["get"](s)
    assert site["n"] == 3 and lr.STATS["inline"] >= 0


def test_a_pass_waits_for_an_nba_remake(site):
    lr.used()
    with wr.ONE:
        t = threading.Thread(target=site["warm"], daemon=True)
        t.start()
        t.join(.4)
        assert t.is_alive() and site["n"] == 0
        assert text(site["get"]("nhl"))                                              # a reader does not wait for it
    t.join(10)
    assert not t.is_alive() and set(lr._READY) == {"cfb", "cbb", "nhl"}


def test_an_unchanged_board_costs_nothing_and_its_time_moves_on(site):
    e = site["get"]()
    site["now"][0] += lr.WARM_S
    wn._SNAP["cfb"]["at"] = site["now"][0]
    lr.STATS["unchanged"] = 0
    site["warm"]()
    assert lr._READY["cfb"] is e and e["snap_at"] == site["now"][0] and lr.STATS["unchanged"] == 1


def test_a_league_leaves_after_thirty_minutes_without_a_reader(site):
    site["get"]()
    site["now"][0] += lr.ASKED_S - 1
    lr._trim()
    assert "cfb" in lr._READY
    site["now"][0] += 2
    assert site["warm"]() == [] and lr._READY == {}


def test_all_leagues_together_stay_under_the_limit(site, monkeypatch):
    for s in ("cfb", "cbb", "nhl"):
        site["now"][0] += 1
        site["get"](s)
    one = lr._weight(lr._READY["nhl"])
    monkeypatch.setattr(lr, "MAX_BYTES", int(one * 2.5))
    lr._trim()
    assert set(lr._READY) == {"cbb", "nhl"} and lr.MAX_BYTES <= 60 * 2**20             # the longest unread one left


def test_cs2_is_left_to_the_board_loop_while_a_feed_is_due():
    now = time.time()
    feed = lambda at: SimpleNamespace(_BOARD={"at": at, "tried": 0}, _S={"at": at, "tried": 0}, next_wait=lambda t: 60)
    srv = lambda a, b: SimpleNamespace(underdog=feed(a), prizepicks=feed(b))
    assert lr._feeds_due(srv(now - 61, now)) and lr._feeds_due(srv(now, now - 61)) and not lr._feeds_due(srv(now - 5, now - 5))
    lr._DUE.add("cs2")
    assert lr.refresh(srv(now - 61, now), "cs2", None, lambda *a: pytest.fail("read")) is False and "cs2" not in lr._DUE


def test_dota_and_the_two_big_leagues_are_not_in_here():
    assert not {"dota", "nba", "nfl"} & set(lr.SPORTS)


# ------------------------------------------------------------------------------------------------ through the real route

def _wnba(fx, monkeypatch, n=3):
    monkeypatch.setattr(server.Handler, "_v3_on", lambda self: True, raising=False)
    monkeypatch.setenv(wn.switch_name("wnba"), "1")
    lr.reset()
    publish(fx, monkeypatch, "wnba", [offer("wnba", f"w{i}") for i in range(n)])


def test_the_route_sends_the_same_board_with_the_switch_on_and_off(ns, monkeypatch):
    _wnba(ns, monkeypatch)
    st, kept = read_board(ns, "wnba")
    assert st == 200 and len(kept["records"]) == 3 and "wnba" in lr._READY
    monkeypatch.setenv("SCOUT_LEAGUES_READY", "0")
    lr.reset()
    st, old = read_board(ns, "wnba")
    assert st == 200 and old == kept and lr._READY == {}


def test_a_switched_off_league_is_gone_at_once(ns, monkeypatch):
    _wnba(ns, monkeypatch)
    assert read_board(ns, "wnba")[0] == 200
    monkeypatch.delenv(wn.switch_name("wnba"))
    assert read_board(ns, "wnba")[0] == 404


def test_a_pass_opens_no_connection(ns, monkeypatch):
    _wnba(ns, monkeypatch)
    lr.used()
    monkeypatch.setattr(lr, "_open", lambda s: s == "wnba")
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("a pass reached out"))
    n = lr.STATS["refreshed"]
    assert lr.warm_once(server, workspace_api._ready_board, workspace_api._league_snapshot) == ["wnba"]
    assert lr.STATS["refreshed"] == n + 1 and lr._READY["wnba"]["size"] > 100
    assert ("wnba", "+") not in grade_every._OUT


def test_the_small_first_page_comes_with_the_kept_answer_and_lives_as_long(ns, monkeypatch):  # noqa: F811
    """board-instant 1222 (board_first): cut from the bytes this answer is made of; an unchanged board gives it new time, nothing else."""
    import board_first as bf
    monkeypatch.setenv("SCOUT_LEAGUES_READY", "1")
    _wnba(ns, monkeypatch)
    lr.used()                                                       # the app was opened
    bf.reset()

    def page(after=0):
        t0 = time.time()
        while time.time() - t0 < 10:
            e = bf.get(server, "wnba")
            if e and e["snap_at"] > after:
                return e
            time.sleep(.02)
        raise AssertionError((bf.STATS, lr.STATS))
    try:
        assert workspace_api._first_board(server, "wnba") is True
        first = page()
        doc = json.loads(first["raw"])
        with lr._GUARD:
            full = json.loads(lr._text(server, lr._READY["wnba"]))
        assert doc["records"] and all(r in full["records"] for r in doc["records"]) and doc["first"]["until"] > time.time()
        n, seen = lr.STATS["unchanged"], bf._SEEN["wnba"]
        assert not bf.wants("wnba")
        assert workspace_api._first_board(server, "wnba") is True and bf._SEEN["wnba"] == seen          # its time is long: nothing unpacked
        assert lr.STATS["unchanged"] == n + 1
        first["until"] = time.time() + 10
        wn._SNAP["wnba"]["at"] = time.time()
        made = lr.STATS["refreshed"]
        assert workspace_api._first_board(server, "wnba") is True and lr.STATS["refreshed"] == made
        again = page(first["snap_at"])
        assert again is not first and again["until"] > time.time() + 50 and bf.STATS["same"] == 1
        assert json.loads(again["raw"])["records"] == doc["records"]
        monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
        assert not bf.wants("wnba")
    finally:
        lr.reset()
        bf.reset()
