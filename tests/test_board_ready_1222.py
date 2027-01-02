"""speed-1222: the NBA / NFL board answer kept ready (workspace_ready, SCOUT_BOARD_READY) and the picture list rebuilt behind its
reader (img_index, SCOUT_IMG_INDEX_BEHIND). Same bytes as the old path, one build at a time, never past a deadline."""
import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import img_cache
import img_index
import self_audit
import server
import supplemental_quotes as sq
import workspace_api
import workspace_ready as wr
import workspace_sports as ws
from tests.test_workspace_api import API, env, call  # noqa: F401

SRV = SimpleNamespace(compress_br=server.compress_br, _board_stale=lambda key: 60)


@pytest.fixture
def board(monkeypatch):
    ws.reset()
    wr.reset()
    st = {"n": 0, "body": b'{"records":[1]}' + b" " * 3000, "gate": None, "stop": time.time() + 600, "inputs": ((), (), None, None, ())}
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_inputs", lambda sport, now: st["inputs"])
    monkeypatch.setattr(self_audit, "enabled", lambda: False)
    ws._SNAP["nba"] = dict(ws._SNAP["nba"], body=b"{}", gen=1, at=time.time())
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: ws._SNAP[lg])

    def make(srv, sport):
        st["n"] += 1
        if st["gate"]:
            assert st["gate"].wait(10)
        return st["body"], ws._SNAP["nba"], {"stop": st["stop"]}
    st["make"] = make
    yield st
    ws.reset()
    wr.reset()


def _age(s):
    wr._READY["nba"]["at"] -= s


def _settle():
    t0 = time.time()
    while wr._RUNNING and time.time() - t0 < 10:
        time.sleep(.01)
    assert not wr._RUNNING


def test_a_read_never_waits_for_the_next_answer_and_one_pass_makes_it(board):
    first = wr.answer(SRV, "nba", board["make"])
    assert first["body"] == board["body"] and board["n"] == 1
    assert first["etag"] == '"' + hashlib.blake2b(board["body"], digest_size=12).hexdigest() + '"'
    board["body"], board["gate"] = b'{"records":[2]}' + b" " * 3000, threading.Event()
    _age(wr.FRESH_S)
    with ThreadPoolExecutor(max_workers=50) as pool:
        t0 = time.time()
        got = list(pool.map(lambda _: wr.answer(SRV, "nba", board["make"]), range(700)))
        assert time.time() - t0 < 5
    assert all(g is first for g in got)
    board["gate"].set()
    _settle()
    assert board["n"] == 2                                   # 700 readers, one build
    assert wr.answer(SRV, "nba", board["make"])["body"] == board["body"]


def test_the_same_bytes_keep_their_object_and_compressed_copy(board):
    first = wr.answer(SRV, "nba", board["make"])
    board["body"] = bytes(bytearray(board["body"]))
    _age(wr.FRESH_S)
    wr.answer(SRV, "nba", board["make"])
    _settle()
    again = wr.answer(SRV, "nba", board["make"])
    assert again is not first and again["body"] is first["body"] and again["br"] is first["br"]


@pytest.mark.parametrize("change", ["listing stop", "board age", "hold", "switch", "source gone", "prices superseded", "older board"])
def test_a_deadline_or_a_withdrawal_is_never_served_through(board, monkeypatch, change):
    """Without the 45 s in which the next board is made (SCOUT_BOARD_GRACE, tests/test_board_wait_1223.py)."""
    monkeypatch.setenv("SCOUT_BOARD_GRACE", "0")
    board["inputs"] = ((), (("dabble", 1, ()),), ("stamp",), None, ())
    wr.answer(SRV, "nba", board["make"])
    board["body"] = b'{"records":[3]}' + b" " * 3000
    if change == "listing stop":
        wr._READY["nba"]["until"] = time.time() - .01
    elif change == "board age":
        wr._READY["nba"]["snap_at"] -= ws.BOARD_TTL + 60
    elif change == "hold":
        monkeypatch.setitem(self_audit._STATE, "gen", self_audit._STATE["gen"] + 1)
    elif change == "switch":
        monkeypatch.setenv("SCOUT_PRICE_COMPARISON", "0")
    elif change == "source gone":
        board["inputs"] = ((), (), ("stamp",), None, ())
    elif change == "prices superseded":
        board["inputs"] = ((), (("dabble", 2, ()),), ("stamp",), None, ())
        assert wr.answer(SRV, "nba", board["make"])["body"] != board["body"]         # an ordinary refresh, for a while
        wr._READY["nba"]["at"] -= wr.PRICES_S
        _settle()
    else:
        wr._READY["nba"]["gen"] += 1
    assert wr.answer(SRV, "nba", board["make"])["body"] == board["body"]
    assert board["n"] == 2


def test_a_failed_pass_keeps_the_last_answer_and_does_not_hammer(board):
    first = wr.answer(SRV, "nba", board["make"])

    def broken(srv, sport):
        board["n"] += 1
        raise RuntimeError("feed")
    _age(wr.FRESH_S)
    for _ in range(20):
        assert wr.answer(SRV, "nba", broken) is first
        _settle()
    assert board["n"] == 2


def test_a_pass_over_an_unchanged_board_does_not_wait_out_its_limit(board, monkeypatch):
    """A 304 upstream gives the kept board its new time in place (same dict): the pass must see that and go on."""
    ws._SNAP["nba"]["at"] = time.time() - ws.BOARD_TTL - 5

    def stale(srv, lg):
        def later():
            time.sleep(.1)
            ws._SNAP[lg]["at"] = time.time()
        threading.Thread(target=later, daemon=True).start()
        return ws._SNAP[lg]
    monkeypatch.setattr(ws, "snapshot", stale)
    t0 = time.time()
    assert wr.refresh(SRV, "nba", board["make"]) and time.time() - t0 < 1.5


def test_graded_price_rows_keep_their_deadline(board, monkeypatch):
    """ap-1 grades the price-only rows in a new body: the kept answer still ends when those rows do."""
    import grade_every
    plain, graded = b'{"records":[],"novig_rows":[1]}' + b" " * 3000, b'{"records":[],"novig_rows":[2]}' + b" " * 3000
    grade_every.reset()
    monkeypatch.setitem(grade_every._OUT, ("nba", "+"), {"src": plain, "body": graded})
    until = time.time() + 30
    sq.CACHE["nba"] = (b"", None, None, 0, until, plain, until, None)
    board["body"] = graded
    assert wr.answer(SRV, "nba", board["make"])["body"] is graded and wr._READY["nba"]["until"] == until
    grade_every.reset()


def test_a_start_makes_both_boards_before_anyone_asks(board, monkeypatch):
    monkeypatch.setattr(img_index, "index", lambda *a, **k: b"{}")
    ws._SNAP["nfl"] = dict(ws._SNAP["nba"])
    naps = []

    class Stop(BaseException):
        pass

    def sleep(s):
        naps.append(s)
        if len(naps) > 1:
            raise Stop
    with pytest.raises(Stop):
        wr.warm_forever(SRV, board["make"], sleep=sleep)
    assert set(wr._READY) == {"nba", "nfl"} and naps == [1.0, wr.WARM_EVERY_S]


def test_no_board_is_no_answer(board):
    assert wr.answer(SRV, "nba", lambda srv, sport: (None, None, None)) is None


def test_rows_with_an_unknown_deadline_are_sent_but_not_kept(board):
    board["body"] = b'{"records":[],"novig_rows":[1]}'
    assert wr.answer(SRV, "nba", board["make"]) == {"body": board["body"], "etag": None, "br": None}
    assert "nba" not in wr._READY


def test_the_warm_pass_is_only_for_a_sport_somebody_opened(board, monkeypatch):
    monkeypatch.setattr(img_index, "index", lambda *a, **k: b"{}")
    assert wr.warm_once(SRV, board["make"]) == []
    wr.answer(SRV, "nba", board["make"])
    assert wr.warm_once(SRV, board["make"]) == []            # made a moment ago
    _age(wr.WARM_AGE_S)
    assert wr.warm_once(SRV, board["make"]) == ["nba"]
    wr._ASKED["nba"] -= wr.ASKED_S
    _age(wr.WARM_AGE_S)
    assert wr.warm_once(SRV, board["make"]) == []


@pytest.mark.parametrize("accept", ["br", "gzip", None])
def test_on_and_off_send_the_same_bytes_and_headers(env, monkeypatch, accept):  # noqa: F811
    ws.reset()
    monkeypatch.setattr(ws, "on", lambda h, q, owner: True)
    snap = dict(ws._SNAP["nba"], body=b'{"sport":"nba","records":[],"pad":"' + b"x" * 5000 + b'"}', gen=1, at=time.time(), as_of=None)
    ws._SNAP["nba"] = snap
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: snap)
    monkeypatch.setattr(workspace_api, "_v3_request", lambda h: True)
    import workspace_listings
    monkeypatch.setattr(workspace_listings, "view", lambda *a: None)
    import http.client
    import whop_auth

    def read(etag=None):
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=30)
        h = {"Cookie": whop_auth.COOKIE + "=good-m1"}
        if accept:
            h["Accept-Encoding"] = accept
        if etag:
            h["If-None-Match"] = etag
        c.request("GET", API + "board?sport=nba", headers=h)
        r = c.getresponse()
        out = r.status, r.read(), {k: r.getheader(k) for k in ("ETag", "Content-Encoding", "Cache-Control", "Vary", "Content-Type")}
        c.close()
        return out
    monkeypatch.setenv("SCOUT_BOARD_READY", "0")
    old = read()
    served = wr.STATS["served"] + wr.STATS["inline"]
    monkeypatch.setenv("SCOUT_BOARD_READY", "1")
    assert read() == old and read() == old and old[0] == 200
    assert wr.STATS["served"] + wr.STATS["inline"] == served + 2
    assert read(old[2]["ETag"])[0] == 304
    ws.reset()


def test_the_ready_answer_is_graded_like_the_direct_one(env, monkeypatch):  # noqa: F811
    """ap-1: the board kept ready carries the same grades and stakes, on the board's rows and on the price-only rows beside them."""
    import http.client
    import json

    import grade_every
    import whop_auth
    import workspace_listings
    from tests.test_grade_every_1223 import row
    ws.reset()
    grade_every.reset()
    # A payout alone cannot fund a play. Exercise both a real model
    # decision and an unsupported row on the identical two serving paths.
    from tests.test_explicit_allocation_1227 import quote
    rows = [quote(n=0, p=.59)] + [row(i, player=f"p{i+1}", line=20.5 + i) for i in range(1,4)]
    for item in rows:
        item["event"].update(lock_utc="2099-01-01T00:00:00Z", start_utc="2099-01-01T00:00:00Z")
        item["offer"]["seen_at"] = time.time() - 5
    monkeypatch.setattr(ws, "on", lambda h, q, owner: True)
    snap = dict(ws._SNAP["nba"], body=json.dumps({"sport": "nba", "records": rows}).encode(), gen=1, at=time.time(), as_of=None)
    ws._SNAP["nba"] = snap
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: snap)
    monkeypatch.setattr(workspace_api, "_v3_request", lambda h: True)
    monkeypatch.setattr(workspace_listings, "view", lambda *a: None)
    made = {}

    def attach(sport, s, body, ahead=0.0):
        if body not in made:
            made[body] = body[:-1] + b',"novig_rows":' + json.dumps([row(9, player="p0", line=21.5, app="novig", over=1.9, under=1.9)]).encode() + b"}"
            sq.CACHE[sport] = (body, None, None, 0, time.time() + 40, made[body], time.time() + 40, None)
        return made[body]
    monkeypatch.setattr(workspace_api, "_with_comparison", attach)
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_inputs", lambda sport, now: ((), (), None, None, ()))
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")

    def read():
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=30)
        c.request("GET", API + "board?sport=nba", headers={"Cookie": whop_auth.COOKIE + "=good-m1"})
        r = c.getresponse()
        out = r.status, r.read()
        c.close()
        return out
    monkeypatch.setenv("SCOUT_BOARD_READY", "0")
    old = read()
    monkeypatch.setenv("SCOUT_BOARD_READY", "1")
    new = read()
    assert old == new and old[0] == 200 and "nba" in wr._READY and wr._READY["nba"]["until"] <= time.time() + 40
    doc = json.loads(new[1])
    assert len(doc["records"]) == 4 and len(doc["novig_rows"]) == 1
    funded = doc["records"][0]["scout"]
    assert (funded["side"], funded["grade"], funded["units"], funded["p_side"]) == ("over", "B", .5, .59)
    # The supplemental exchange row has no seen_at. Price freshness is
    # checked before history for this offer. The two paths must both fail closed.
    extra = doc["novig_rows"][0]["scout"]
    assert extra["no_stake"] == "price_old"
    assert extra["units"] == extra["units_model"] == 0
    assert not extra.get("side") and not extra.get("grade")
    for r in doc["records"][1:]:
        sc = r["scout"]
        assert sc["units"] == sc["units_model"] == 0 and sc["no_stake"] == "missing_history"
        assert not sc.get("side") and not sc.get("grade") and sc["hold"]["code"] == "no_side"
    ws.reset()
    grade_every.reset()


# ---------------------------------------------------------------------------------------------------------- the picture list

@pytest.fixture
def pictures(monkeypatch):
    img_index.reset()
    st = {"n": 0, "gate": None}

    def build(srv, sport):
        st["n"] += 1
        if st["gate"]:
            assert st["gate"].wait(10)
        body = b"b%d" % st["n"]
        st["keep"] = body
        return body, b'{"n":{"%d":1},"p":{},"tn":{}}' % st["n"]
    monkeypatch.setattr(img_index, "build", build)
    monkeypatch.setattr(img_index, "_body_id", lambda srv, sport: -1)
    monkeypatch.setattr(img_cache, "version", lambda: 1)
    yield st
    img_index.reset()


def _old(sport, s):
    m = img_index._MEMO[sport]
    img_index._MEMO[sport] = (m[0], m[1], m[2] - s, m[3])


def test_a_due_picture_list_is_rebuilt_behind_its_reader(pictures):
    first = img_index.index(None, "nba")
    assert pictures["n"] == 1
    pictures["gate"] = threading.Event()
    _old("nba", img_index.MIN_REBUILD_S)
    t0 = time.time()
    for _ in range(50):
        assert img_index.index(None, "nba") is first
    assert time.time() - t0 < 1
    pictures["gate"].set()
    while img_index._SPORT_LOCKS["nba"].locked() and time.time() - t0 < 10:
        time.sleep(.01)
    assert pictures["n"] == 2 and img_index.index(None, "nba") != first


@pytest.mark.parametrize("case", ["SCOUT_IMG_INDEX_BEHIND", "SCOUT_IMG_INDEX_BG", "wait"])
def test_either_switch_off_or_a_background_pass_builds_in_the_call(pictures, monkeypatch, case):
    first = img_index.index(None, "nba")
    _old("nba", img_index.MIN_REBUILD_S)
    if case != "wait":
        monkeypatch.setenv(case, "0")
    assert img_index.index(None, "nba", wait=case == "wait") != first and pictures["n"] == 2


def test_a_rebuild_that_cannot_start_never_blocks_the_next_one(pictures, monkeypatch):
    """No thread to be had (a server under load): the reader still gets the last list, and the list is built again as soon as one is."""
    first = img_index.index(None, "nba")
    _old("nba", img_index.MIN_REBUILD_S)
    real = threading.Thread.start
    monkeypatch.setattr(threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("can't start new thread")))
    assert img_index.index(None, "nba") is first and pictures["n"] == 1
    monkeypatch.setattr(threading.Thread, "start", real)
    assert not img_index._SPORT_LOCKS["nba"].locked()
    assert img_index.index(None, "nba") is first
    t0 = time.time()
    while img_index._SPORT_LOCKS["nba"].locked() and time.time() - t0 < 10:
        time.sleep(.01)
    assert pictures["n"] == 2


def test_a_cs2_portrait_taken_back_is_never_in_the_list_served(pictures, monkeypatch):
    import img_restart
    first = img_index.index(None, "cs2")
    n = img_restart.removals()
    monkeypatch.setattr(img_restart, "removals", lambda: n + 1)
    _old("cs2", img_index.MIN_REBUILD_S)
    assert img_index.index(None, "cs2") != first and pictures["n"] == 2
