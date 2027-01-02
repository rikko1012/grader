"""cards-1222 (SCOUT_CARDS_READY): the early copies of member cards and the batch read. Real handler over HTTP, fixture boards, no network."""
import gzip
import http.client
import inspect
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pytest

import card_ready as cr
import league_ready
import membudget
import server
import whop_auth
import workspace_api
import workspace_sports
from tests.test_workspace_all_sports import env, get  # noqa: F401

API = "/preview/workspace/api/"


@pytest.fixture(autouse=True)
def still(monkeypatch):
    """No thread unless a test starts one: the tests make copies themselves."""
    # reset() clears the queue but leaves any earlier /lines daemon alive.
    # Disable its loop only. Requests and each test's own worker keep the real switch and step.
    on = cr.on
    monkeypatch.setattr(cr, "on", lambda: threading.current_thread() is not cr._THREAD[0] and on())
    monkeypatch.setattr(cr, "start", lambda srv: None)
    cr.reset()
    import card_books
    for d in (card_books._IDX, card_books._EXTRA, card_books._BOARD, card_books._TAIL, card_books._LISTED):      # the index kept from another file's board
        d.clear()
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    yield
    cr.reset()


def raw(fx, path, user="u1", gz=True):
    c = http.client.HTTPConnection("127.0.0.1", fx.port, timeout=90)
    h = {"Cookie": f"{whop_auth.COOKIE}=good-{user}"} if user else {}
    if gz:
        h["Accept-Encoding"] = "gzip"
    try:
        c.request("GET", API + path, headers=h)
        r = c.getresponse()
        b = r.read()
        return r.status, gzip.decompress(b) if r.getheader("Content-Encoding") == "gzip" else b, dict(r.getheaders())
    finally:
        c.close()


def cards(fx, sport, n=8):
    st, doc = get(fx, f"board?sport={sport}")
    assert st == 200, doc
    return [(sport, r["offer"]["platform"], str(r["offer"]["offer_id"])) for r in doc["records"]
            if r["offer"]["platform"] in ("underdog", "prizepicks")][:n]


def batch(fx, keys, **kw):
    st, b, h = raw(fx, "lines?items=" + quote(",".join(cr.name_of(k) for k in keys)), **kw)
    return st, b, h


def make(keys):
    return [cr.prepare(server, k, settle=True) for k in keys]       # some fixture players have no saved file


# ---- the bytes
def test_pieces_join_into_one_plain_gzip_file():
    parts = [b"", b"a", b'{"x":1}' * 9000, "\u00e9\u4e2d".encode() * 77, b"," * 3]
    out = cr.join([cr.Piece(p) for p in parts])
    assert gzip.decompress(out) == b"".join(parts)
    assert cr.Piece(parts[2]).raw() == parts[2]


def every_prop_graded(monkeypatch, on=True):
    """ap-1 (grade_every): on the site every line carries a grade, put on after the snapshot"""
    import grade_every
    grade_every.reset()
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1" if on else "0")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    return grade_every


@pytest.mark.parametrize("graded", [True, False], ids=["graded", "plain"])
@pytest.mark.parametrize("sport", ["cs2", "lol", "nba", "nfl"])
def test_an_early_copy_is_the_single_read_byte_for_byte(env, monkeypatch, sport, graded):  # noqa: F811
    every_prop_graded(monkeypatch, graded)
    keys = cards(env, sport)
    assert keys
    single = {k: raw(env, f"line?sport={k[0]}&book={k[1]}&id={k[2]}")[1] for k in keys}
    studies = {k: raw(env, f"player-research?sport={k[0]}&book={k[1]}&id={k[2]}")[1] for k in keys}
    done = make(keys)
    assert set(done) <= {"ok", "settled"}, done
    st, body, head = batch(env, keys)
    assert st == 200 and head["Content-Encoding"] == "gzip" and head["Cache-Control"] == "no-store" and head["X-Served-At"]
    doc = json.loads(body)
    assert not doc["not_ready"] and not doc["none"] and doc["busy"] is False
    for k in keys:
        assert json.dumps(cr.name_of(k)).encode() + b":" + single[k] in body, k
        if cr.name_of(k) in doc["research"]:
            assert json.dumps(cr.name_of(k)).encode() + b":" + studies[k] in body, k
    assert doc["research"], done
    plain = batch(env, keys, gz=False)
    assert set(json.loads(plain[1])["cards"]) == set(doc["cards"])


@pytest.mark.parametrize("sport", ["cs2", "lol", "nba", "nfl"])
def test_a_copy_carries_the_grade_of_its_board_row_and_ends_when_that_changes(env, monkeypatch, sport):  # noqa: F811
    every = every_prop_graded(monkeypatch)
    real = every.view

    def stakes(u):                                                             # the layer gives every open row this stake
        def adjusted(rec, read=None, now=None, **kwargs):
            if every.closed(rec, time.time()):
                return rec
            # Preserve the NBA/NFL board's exact observation and donor clock.
            r = real(rec, read, now, **kwargs)
            return dict(r, scout=dict(r["scout"], units=u))

        monkeypatch.setattr(every, "view", adjusted)
    stakes(2.25)
    keys = cards(env, sport)
    shown = {(sport, r["offer"]["platform"], str(r["offer"]["offer_id"])): r["scout"] for r in get(env, f"board?sport={sport}")[1]["records"]}
    keys = [k for k in keys if shown[k]["units"] == 2.25]
    assert keys and set(make(keys)) <= {"ok", "settled"}
    doc = json.loads(batch(env, keys)[1])["cards"]
    assert all(doc[cr.name_of(k)]["record"]["scout"] == shown[k] for k in keys)
    hit = every._OUT[(sport, None)]
    every._OUT[(sport, None)] = dict(hit, at=hit["at"] + 1)                     # the next answer, the same grades: the copies stand
    assert all(cr.ready(k) for k in keys)
    stakes(9.0)
    every._OUT[(sport, None)] = dict(hit, at=hit["at"] + 2)                     # the same rows, another stake
    assert not any(cr.ready(k) for k in keys)


@pytest.mark.parametrize("graded", [True, False], ids=["graded", "plain"])
@pytest.mark.parametrize("sport", ["cs2", "nba", "nfl"])
def test_every_books_lines_travel_with_the_card_as_their_own_read_gives_them(env, monkeypatch, sport, graded):  # noqa: F811
    import card_books
    from workspace_market_edge import prop_key
    every_prop_graded(monkeypatch, graded)
    keys = cards(env, sport, 4)
    make(keys)
    with monkeypatch.context() as m:
        m.setattr(card_books, "index", lambda *a: pytest.fail("the batch put a block together"))
        doc = json.loads(batch(env, keys)[1])
    assert keys and set(doc["books"]) == set(doc["cards"]) == {cr.name_of(k) for k in keys}
    for k in keys:
        early, prop = doc["books"][cr.name_of(k)], prop_key(doc["cards"][cr.name_of(k)]["record"])
        st, own = get(env, f"card-lines?sport={sport}&prop=" + quote(prop, safe=""))
        assert st == 200 and early["prop"] == prop and early["lines"]
        assert {**early, "as_of": 0} == {**own, "as_of": 0}


def test_a_lines_block_is_renewed_with_the_index_and_never_sent_old_or_under_a_changed_hold(env, monkeypatch):  # noqa: F811
    import card_books
    import self_audit
    key = cards(env, "nba", 1)[0]
    make([key])
    name, now, one = cr.name_of(key), time.time(), lambda: json.loads(batch(env, [key])[1])
    assert name in one()["books"]
    e = cr._STORE.get(key)
    first = e["books"]
    cr._keep_books(server, now)
    assert e["books"] is first                                       # the same index: nothing is made again
    card_books._IDX["nba"] = (card_books._IDX["nba"][0], now + 1)     # all members' next index
    # Advance the reader too. A future publication is not a usable price snapshot.
    with monkeypatch.context() as m:
        m.setattr(time, "time", lambda: now + 1)
        cr._keep_books(server, now + 1)
        assert e["books"] is not first and name in one()["books"]
    cr._keep_books(server, now + cr.BOOKS_ASKED_S + 5)                # nobody asks for the card any more: left alone
    e["books"]["at"] -= cr.BOOKS_S + 1
    doc = one()
    assert not doc["books"] and name in doc["cards"]                  # too old: the card is sent, its block is read when it is open
    e["books"]["at"] = time.time()
    assert name in one()["books"]
    with monkeypatch.context() as m:
        m.setattr(self_audit, "gen", lambda: "another hold")
        assert not cr._part(e, "books", time.time())
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0")
    assert not json.loads(batch(env, [key])[1])["books"]


def test_an_id_with_a_colon_travels_and_answers_under_the_name_it_was_sent():
    got = cr.parse({"items": "nba:prizepicks:a%3Ab,nba:prizepicks:a%3Ab,bad,cs2:underdog:x y,cs2:under%64og:7"})
    assert got[0] == ("nba:prizepicks:a%3Ab", ("nba", "prizepicks", "a:b")) and len(got) == 4
    assert [k for _, k in got[1:]] == [None, None, ("cs2", "underdog", "7")]
    assert len(cr.parse({"items": ",".join(f"cs2:underdog:{i}" for i in range(50))})) == cr.ITEMS_MAX


# ---- who gets it, and what is in it
def test_sign_in_sport_access_and_switch(env, monkeypatch):  # noqa: F811
    keys = cards(env, "cs2", 2) + cards(env, "nba", 1)
    make(keys)
    monkeypatch.setenv("SCOUT_UPGRADE", "1")
    k, items = keys[0], quote(",".join(cr.name_of(x) for x in keys))
    for prefix in (API, "/api/upgrade/"):                            # signed out: exactly the single read's refusal, under both addresses
        c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=30)
        seen = []
        for path in (f"line?book={k[1]}&id={k[2]}", "lines?items=" + items):
            c.request("GET", prefix + path)
            r = c.getresponse()
            seen.append((r.status, r.read()))
        c.close()
        assert seen[0] == seen[1] and seen[1][0] in (401, 403, 404) and b"record" not in seen[1][1], seen
    r = type("H", (), {"send": lambda s, st, b, **kw: (st, b), "headers": {}})()
    monkeypatch.setattr(workspace_api, "identity", lambda h, q, real=workspace_api.identity: (None, False, None) if h is r else real(h, q))
    assert workspace_api.handle(r, server, "GET", API + "lines", {"items": cr.name_of(k)}, 0, API) == (401, {"error": "members_only"})
    st, body, _ = batch(env, keys)
    assert st == 200 and len(json.loads(body)["cards"]) == 3
    monkeypatch.delenv("SPORTS_API")                                # this member's account no longer has NBA: its copy is not sent
    doc = json.loads(batch(env, keys)[1])
    assert set(doc["cards"]) == {cr.name_of(k) for k in keys[:2]} and doc["none"] == [cr.name_of(keys[2])]
    assert "cards_ready" not in get(env, "me")[1]["features"]
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    assert batch(env, keys)[0] == 404 and get(env, "me")[1]["features"]["cards_ready"] is False
    assert raw(env, "lines?items=")[0] == 404


def test_a_shared_copy_holds_nothing_about_a_member(env):  # noqa: F811
    assert not {"h", "member", "q"} & set(inspect.signature(cr.prepare).parameters)
    keys = cards(env, "cs2", 4) + cards(env, "nba", 2)
    for u in ("alice", "bob"):                                       # both open the card themselves first
        for k in keys:
            raw(env, f"line?sport={k[0]}&book={k[1]}&id={k[2]}", user=u)
    make(keys)
    text = b"".join(p.raw() for _, e in cr._STORE.items() for p in [*e["parts"].values(), e["books"]["piece"]])
    st, me, _ = raw(env, "me", user="alice")
    for private in (b"alice", b"bob", b"Tester", json.loads(me)["member"].encode(), b"wm-"):
        assert private not in text
    a, b = (json.loads(batch(env, keys, user=u)[1]) for u in ("alice", "bob"))
    a.pop("age"), b.pop("age")
    assert a == b


def test_the_batch_reads_nothing_and_records_nothing(env, monkeypatch):  # noqa: F811
    keys = cards(env, "nba", 3) + cards(env, "cs2", 2)
    make(keys[1:])
    env.sports.calls.clear()
    before = workspace_api.test_counts() if hasattr(workspace_api, "test_counts") else None
    real = server.shared
    monkeypatch.setattr(server, "shared", lambda *a, **k: pytest.fail(f"the batch started a read: {a[0]}"))
    st, body, _ = batch(env, keys)
    monkeypatch.setattr(server, "shared", real)
    doc = json.loads(body)
    assert st == 200 and doc["not_ready"] == [cr.name_of(keys[0])] and len(doc["cards"]) == 4
    assert not env.sports.calls
    assert before is None or workspace_api.test_counts() == before
    assert get(env, "mine")[1]["receipts"] == []
    assert cr._next(server, time.time())[0] == keys[0]               # the missing one is what the thread makes next
    assert cr.step(server, sleep=lambda s: None) and len(json.loads(batch(env, keys)[1])["cards"]) == 5


def test_the_thread_works_out_what_is_due_once_a_second_and_leaves_cards_nobody_looks_at(env, monkeypatch):  # noqa: F811
    keys = cards(env, "nba", 6)
    now, looks, real = time.time(), [], cr._due
    monkeypatch.setattr(cr, "_due", lambda srv, key, w, at: (looks.append(key), real(srv, key, w, at))[1])
    for n, k in enumerate(keys):
        cr.want(k, now - 10 + n)
    got = [cr._next(server, now + .01 * n) for n in range(6)]
    assert [g[0] for g in got] == keys and {g[2] for g in got} == {0}                    # asked for first, made first
    assert len(looks) == 12                                                                # six looks for the plan, one more per card (six a card before)
    cr.want(keys[0], now)
    assert [cr._next(server, now + .1)[0] for _ in keys] == keys[1:] + keys[:1]            # an empty plan is made again at once; asked again = last in line
    make(keys[:2])
    e = cr._STORE.get(keys[0])
    e["at"] = cr._STORE.get(keys[1])["at"] = now - 60                                      # both are getting old
    cr.want(keys[0], now + cr.WANT_S)
    cr._PLAN[:] = [0.0, []]
    monkeypatch.setattr(cr, "signature", lambda *k, now=None: (e["sig"], e["full"], None))
    assert cr._next(server, now + cr.WANT_S + 1)[0] == keys[0] and set(cr._WANT) == {keys[0]}   # nobody asked for the others again


# ---- the row moved
def test_a_changed_row_drops_its_copy_and_gets_a_new_one(env):  # noqa: F811
    key = next(k for k in cards(env, "cs2", 30) if k[1] == "underdog")
    make([key])
    first = json.loads(batch(env, [key])[1])["cards"][cr.name_of(key)]
    row = next(r for r in env.rows if r["id"] == key[2])
    row["line"] += 1
    server._GB.clear(), server._RESULTS.clear(), league_ready.reset()
    board = {r["offer"]["offer_id"]: r for r in get(env, "board")[1]["records"]}
    assert board[key[2]]["offer"]["line"] == first["record"]["offer"]["line"] + 1
    doc = json.loads(batch(env, [key])[1])
    assert not doc["cards"] and doc["not_ready"] == [cr.name_of(key)]                    # never the old line
    assert cr.step(server, sleep=lambda s: None)
    new = json.loads(batch(env, [key])[1])["cards"][cr.name_of(key)]["record"]
    now = board[key[2]]
    assert new["offer"]["line"] == now["offer"]["line"] and new["offer"]["revision"] == now["offer"]["revision"]
    for f in ("side", "p_side", "grade", "units", "read_rev", "projection"):
        assert new["scout"][f] == now["scout"][f], f


def test_a_new_grade_or_a_moved_sibling_drops_the_copy_and_a_new_clock_does_not(env):  # noqa: F811
    key = next(k for k in cards(env, "cs2", 30) if k[1] == "underdog")
    row = next(r for r in env.rows if r["id"] == key[2])
    make([key])
    old = cr.signature(*key)

    def publish():
        server._GB.clear(), server._RESULTS.clear(), league_ready.reset()
        get(env, "board")
        return cr.signature(*key)
    row["graded_at"] = "2026-12-22T23:59:59+00:00"
    assert publish()[0] == old[0] and cr.ready(key)
    row["p"] = round((row.get("p") or .6) + .01, 3)
    assert publish()[0] != old[0] and not cr.ready(key)


def test_a_row_that_moves_while_its_copy_is_made_is_not_kept(env, monkeypatch):  # noqa: F811
    key = cards(env, "nba", 1)[0]
    real, seen = cr.signature, []

    def moving(*a, **k):
        seen.append(1)
        s = real(*a, **k)
        return s if len(seen) == 1 else (b"other",) + s[1:]
    monkeypatch.setattr(cr, "signature", moving)
    assert cr.prepare(server, key) == "later" and cr._STORE.get(key) is None


def test_an_old_copy_or_an_old_board_is_not_served(env, monkeypatch):  # noqa: F811
    key = cards(env, "nba", 1)[0]
    make([key])
    now = time.time()
    assert cr.ready(key, now) and not cr.ready(key, now + cr.LIFE_S + 1)
    monkeypatch.setitem(workspace_sports._SNAP["nba"], "at", now - cr.PUBLISHED_S - 1)
    cr._SIGS.clear()
    assert not cr.ready(key, now)


def test_a_card_made_while_a_file_was_missing_is_not_kept(env, monkeypatch):  # noqa: F811
    key = cards(env, "nba", 1)[0]
    server._RESULTS.clear()
    real = workspace_sports._player
    monkeypatch.setattr(workspace_sports, "_player", lambda *a: (real(*a), None)[1])
    monkeypatch.setattr(workspace_api, "_peek_shared", lambda srv, k: None)
    assert cr.prepare(server, key) == "later" and cr._STORE.get(key) is None


# ---- many members, bounded memory
def test_700_members_asking_for_the_same_8_cards_cost_8_builds(env, monkeypatch):  # noqa: F811
    from http.server import ThreadingHTTPServer
    monkeypatch.setattr(cr, "_whole_research", lambda rec, doc: True)       # the fixture has no HLTV database: no team form to wait for
    whole = [k for s in ("cs2", "nba") for k in cards(env, s, 12) if cr.prepare(server, k) == "ok"]      # fixture players with every file
    keys = [k for k in whole if k[0] == "cs2"][:5] + [k for k in whole if k[0] == "nba"][:3]
    keys += [k for k in whole if k not in keys][:8 - len(keys)]
    assert len(keys) == 8
    cr.reset()
    made = []
    real = workspace_api._line_answer
    monkeypatch.setattr(workspace_api, "_line_answer", lambda srv, *k: made.append(k) or real(srv, *k))
    httpd = type("H", (ThreadingHTTPServer,), {"request_queue_size": 2048, "daemon_threads": True})(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(env, "port", httpd.server_address[1])
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            if not cr.step(server, sleep=lambda s: None):
                time.sleep(.01)
    t = threading.Thread(target=worker, daemon=True)
    t.start()
    try:
        def member(i):
            c = http.client.HTTPConnection("127.0.0.1", env.port, timeout=90)       # one connection a member, as a phone keeps it
            try:
                for _ in range(100):
                    c.request("GET", API + "lines?items=" + quote(",".join(cr.name_of(k) for k in keys)),
                              headers={"Cookie": f"{whop_auth.COOKIE}=good-m{i}", "Accept-Encoding": "gzip"})
                    r = c.getresponse()
                    b = r.read()
                    assert r.status == 200
                    doc = json.loads(gzip.decompress(b))
                    if len(doc["cards"]) == 8:
                        return doc["cards"]
                    time.sleep(.5)
            finally:
                c.close()
        monkeypatch.setattr(cr, "ASKS_PER_MIN", 1000)
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=700) as ex:
            got = list(ex.map(member, range(700)))
        took = time.time() - t0
    finally:
        stop.set(), t.join(20), httpd.shutdown(), httpd.server_close()
    assert all(g is not None for g in got)
    one = json.dumps(got[0], sort_keys=True)
    assert all(json.dumps(g, sort_keys=True) == one for g in got)
    print(f"700 members: {took:.1f} s, {len(made)} card builds, {cr.STATS}")
    assert sorted(set(made)) == sorted(keys) and len(made) == 8, len(made)
    assert took < 90


def test_700_members_asking_for_different_cards_build_nothing_and_the_list_stays_bounded(monkeypatch):
    """5,600 cards nobody has ready, asked for at once: each answer names them, none is made in a request, and phones are told to wait."""
    now = time.time()
    monkeypatch.setattr(cr, "_current", lambda sport, rid, t: ({"at": now}, sport))
    monkeypatch.setattr(cr, "signature", lambda *k, now=None: (b"s", b"f", None))
    for word in ("prepare", "_books", "_refresh_board"):
        monkeypatch.setattr(cr, word, lambda *a, **k: pytest.fail("a request made a copy"))

    def member(i):
        items = cr.parse({"items": ",".join(f"nba:underdog:s-{i}-{n}" for n in range(8))})
        return json.loads(gzip.decompress(cr.join(cr.answer(server, items, {"nba"}))))
    with ThreadPoolExecutor(max_workers=700) as ex:
        got = list(ex.map(member, range(700)))
    assert all(len(d["not_ready"]) == 8 and not d["cards"] and not d["none"] for d in got)
    assert len(cr._WANT) == cr.WANT_MAX and got[-1]["busy"] is True and len(cr._POP["nba"]) <= 200


def test_the_store_and_the_list_of_cards_stay_inside_their_limits(monkeypatch):
    store = membudget.BudgetLRU("cards_ready_test", 1, max_items=1000, cost=lambda e: e["bytes"])
    for i in range(500):
        store.put(("nba", "x", str(i)), {"bytes": 14000})
    assert store.stats()["mb"] <= 1.0 and len(store) == 71 and ("nba", "x", "499") in store
    assert cr._STORE.max_bytes == 16_000_000
    for i in range(1000):
        cr.want(("cs2", "underdog", str(i)))
        cr._count(("cs2", "underdog", str(i)))
    assert len(cr._WANT) == cr.WANT_MAX and len(cr._POP["cs2"]) <= 200
    cr.want(("cs2", "underdog", "seeded"), seed=True)                  # a row nobody asked for never pushes out one that was
    assert ("cs2", "underdog", "seeded") not in cr._WANT and len(cr._WANT) == cr.WANT_MAX


def test_the_thread_gives_way_to_members(env, monkeypatch):  # noqa: F811
    key = cards(env, "cs2", 1)[0]
    cr.want(key)
    taken = [workspace_api._HIST_SLOTS.acquire(blocking=False) for _ in range(2)]
    try:
        assert cr.step(server, sleep=lambda s: None) and cr.STATS["gave_way"] == 1 and cr.STATS["builds"] == 0
    finally:
        [workspace_api._HIST_SLOTS.release() for t in taken if t]
    time.sleep(.35)
    assert cr.step(server, sleep=lambda s: None) and cr.STATS["builds"] == 1


def test_opening_a_board_makes_its_most_asked_cards_ready(env):  # noqa: F811
    keys = cards(env, "nba", 3)
    batch(env, keys)
    cr._WANT.clear(), cr._OPENED.clear()
    get(env, "board?sport=nba")
    assert set(cr._WANT) == set(keys)


def test_both_player_files_leave_together_when_neither_is_kept(monkeypatch):
    gate = threading.Barrier(2, timeout=5)

    def player(srv, lg, pid, path):
        gate.wait()                                                    # passes only when both reads are out at once
        return path
    monkeypatch.setattr(workspace_sports, "_player", player)
    srv = type("S", (), {"_RESULTS": {}})()
    assert workspace_sports._player_files(srv, "nba", "p") == ("/api/sports/history", "/api/sports/player")
    order = []
    monkeypatch.setattr(workspace_sports, "_player", lambda srv, lg, pid, path: order.append((path, threading.current_thread().name)) or path)
    monkeypatch.setenv("SCOUT_CARD_FILES_TOGETHER", "0")
    workspace_sports._player_files(srv, "nba", "p")
    assert [p for p, _ in order] == ["/api/sports/history", "/api/sports/player"] and len({n for _, n in order}) == 1


def test_a_shared_answer_from_an_earlier_board_never_becomes_a_copy(env, monkeypatch):  # noqa: F811
    """The NBA / NFL answer is shared for 15 s under a key without the stake: a copy made in that window would keep the old stake 90 s."""
    key = cards(env, "nba", 1)[0]
    raw(env, f"line?sport=nba&book={key[1]}&id={key[2]}")                  # a member's open: the shared answer
    x = workspace_sports._SNAP["nba"]["index"][(key[1], key[2])]
    rec = json.loads(x["rec"])
    rec["scout"]["units"] = (rec["scout"].get("units") or 0) + 1.5
    x["rec"] = json.dumps(rec).encode()
    cr._SIGS.clear()
    assert cr.prepare(server, key, settle=True) == "later" and cr._STORE.get(key) is None
    with server._RG:
        for k in [k for k in server._RESULTS if k[0] == "ws_line"]:
            server._RESULTS.pop(k)
    assert cr.prepare(server, key, settle=True) in ("ok", "settled")
    assert json.loads(cr._STORE.get(key)["parts"]["cards"].raw())["record"]["scout"]["units"] == rec["scout"]["units"]


def test_a_word_a_member_sends_as_sport_is_not_kept(env):  # noqa: F811
    for i in range(5):
        get(env, f"board?sport=junk{i}")
        raw(env, f"line?sport=junk{i}&book=underdog&id=1")
    assert not cr._OPENED
    assert not any(r["sport"].startswith("junk") for steps in (cr.SPORT_STEPS, cr.MEMBER_STEPS) for r in steps)


def test_an_ask_ends_the_rest_after_a_renewal():
    threading.Timer(.1, cr._WAKE.set).start()
    t = time.perf_counter()
    cr._pause(5)
    assert time.perf_counter() - t < 2
    cr._WAKE.clear()


def test_a_new_hold_drops_the_copy_and_the_next_one_prints_no_chance(env, monkeypatch):  # noqa: F811
    import self_audit
    key = next(k for k in cards(env, "nba", 20) if json.loads(workspace_sports._SNAP["nba"]["index"][k[1:]]["rec"])["scout"]["p_side"] is not None)
    make([key])
    assert cr.ready(key)
    row = json.loads(workspace_sports._SNAP["nba"]["index"][key[1:]]["rec"])
    held = {key[1:]: {"line": row["offer"]["line"], "prop": None, "player": row["player"]["name"], "hide_as": "ratio_low", "why": ["test"]}}
    monkeypatch.setitem(self_audit._STATE, "loaded", True)
    monkeypatch.setitem(self_audit._STATE, "holds", {"nba": held})
    monkeypatch.setitem(self_audit._STATE, "gen", (self_audit._STATE["gen"] or 0) + 1)
    assert self_audit.holds_of("nba") and not cr.ready(key)                 # the same board, one hold later
    with server._RG:
        for k in [k for k in server._RESULTS if k[0] == "ws_line"]:
            server._RESULTS.pop(k)
    single = raw(env, f"line?sport=nba&book={key[1]}&id={key[2]}")[1]
    assert make([key])[0] in ("ok", "settled")
    st, body, _ = batch(env, [key])
    assert single in body and json.loads(single)["record"]["scout"]["p_side"] is None


def test_a_line_without_a_grade_and_another_apps_line_have_early_copies_too(env, monkeypatch):  # noqa: F811
    import workspace_books
    import workspace_listings
    first = cards(env, "nba", 1)[0]
    rec = json.loads(workspace_sports._SNAP["nba"]["index"][first[1:]]["rec"])
    rec["offer"]["offer_id"] = "i-0000000000000000000000aa"
    k = ("prizepicks", rec["offer"]["offer_id"])
    now = time.time()
    view = {"cards": {k: (json.dumps(rec), json.dumps([["2026-12-01", "BOS", 21]]))}, "supporting": {}, "stop": now + 300, "gen": workspace_sports._SNAP["nba"]["gen"],
            "at": now - 1, "body": b"{}"}
    monkeypatch.setitem(workspace_listings.LIVE, "nba", view)
    monkeypatch.setattr(workspace_listings, "view", lambda srv, lg, snap: view)
    only = ("nba",) + k
    assert cr.prepare(server, only, settle=True) in ("ok", "settled")
    single = raw(env, f"line?sport=nba&book={k[0]}&id={k[1]}")[1]
    assert cr._STORE.get(only)["parts"]["cards"].raw() == single
    rec["offer"]["line"] += 1
    monkeypatch.setitem(workspace_listings.LIVE, "nba", dict(view, cards={k: (json.dumps(rec), "[]")}, at=now - .5))
    assert not cr.ready(only)
    extra = ("nba", "sleeper", "x-abc")                                      # its row is not in memory: kept as long as the single read's copy
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    monkeypatch.setattr(workspace_api, "_line_answer", lambda srv, *a: (200, json.dumps({"record": rec, "history": {}, "books": []}).encode()))
    assert cr.prepare(server, extra) in ("ok", "settled")
    e = cr._STORE.get(extra)
    assert e["life"] == workspace_api.LINE_TTL and cr.ready(extra) and not cr.ready(extra, time.time() + workspace_api.LINE_TTL + 1)


def test_a_cs2_research_read_cut_short_is_made_again(env, monkeypatch):  # noqa: F811
    import player_research_cs2 as rcs
    key = next(k for k in cards(env, "cs2", 30) if k[1] == "underdog")
    import player_research
    real, cut = player_research.for_line, [True]

    def for_line(srv, source):
        doc = real(srv, source)
        rcs._EARLY.short = cut[0]                                       # what _load says when the pool or its slots are taken
        return doc
    monkeypatch.setattr(player_research, "for_line", for_line)
    assert cr.prepare(server, key, settle=True) == "partly"
    assert "cards" in cr._STORE.get(key)["parts"] and "research" not in cr._STORE.get(key)["parts"]
    cut[0] = False
    assert cr.prepare(server, key, settle=True) == "partly"             # the short answer is still the shared one for 15 s
    server._RESULTS.clear()
    assert cr.prepare(server, key, settle=True) in ("ok", "settled") and "research" in cr._STORE.get(key)["parts"]
    good = cr._STORE.get(key)["parts"]["research"].raw()
    cr._STORE.get(key)["research_at"], cut[0] = time.time() - cr.RESEARCH_S - 1, True
    server._RESULTS.clear()
    assert cr.prepare(server, key) == "partly" and cr._STORE.get(key)["parts"]["research"].raw() == good      # the same row keeps what it had


def test_the_cs2_reader_says_when_it_leaves_a_stage_out(monkeypatch):
    import player_research_cs2 as rcs
    rcs._EARLY.short = False
    pool = {"max": 8, "open": 2, "idle": 1}
    monkeypatch.setattr(rcs.hltv, "_CONNS", type("P", (), {"stats": lambda self: pool})())
    assert rcs._available(time.monotonic() + 5) and not rcs._EARLY.short
    pool.update(open=8, idle=0)
    assert not rcs._available(time.monotonic() + 5) and rcs._EARLY.short


def test_a_members_research_cut_short_is_not_kept_as_a_copy(env, monkeypatch):  # noqa: F811
    """The research answer is shared for 15 s: the one the thread finds may have been made short by a member's own read."""
    import player_research
    import player_research_cs2 as rcs
    key = next(k for k in cards(env, "cs2", 30) if k[1] == "underdog")
    real, cut = player_research.for_line, [True]

    def for_line(srv, source):
        doc = real(srv, source)
        rcs._EARLY.short = cut[0]
        return doc
    monkeypatch.setattr(player_research, "for_line", for_line)
    assert raw(env, f"player-research?sport=cs2&book={key[1]}&id={key[2]}")[0] == 200       # the member's own, on its own thread
    cut[0] = False
    assert cr.prepare(server, key, settle=True) == "partly" and "research" not in cr._STORE.get(key)["parts"]


def test_a_dota_board_is_never_built_here(monkeypatch):
    """Underdog's Dota lines are read when a Dota board is built, so an early copy would add requests to that app once members left."""
    import workspace_dota
    built = []
    monkeypatch.setattr(workspace_dota, "_build", lambda: built.append(1) or (200, b"{}"))
    monkeypatch.setattr(workspace_dota, "_SNAP", {"at": time.time() - 70, "body": b"{}", "index": {}, "feeds": {}})
    server._RESULTS.pop(("ws_dota",), None)
    key = ("dota", "underdog", "1")
    cr.want(key)
    cr._keep_boards(server, time.time())
    assert cr._next(server, time.time()) is None and cr.prepare(server, key) == "later" and not built
    workspace_dota.snapshot(server, "dota")                                 # a member's read
    assert built == [1] and cr._may_build(server, "dota")
    cr._keep_boards(server, time.time())
    assert built == [1]
    server._RESULTS.pop(("ws_dota",), None)


def test_eight_cards_at_most_in_one_read():
    items = cr.parse({"items": ",".join(f"nba:underdog:{i}" for i in range(20))})
    assert len(items) == cr.ITEMS_MAX == 8


def test_making_and_sending_copies_writes_no_row_in_any_database(env):  # noqa: F811
    """No view, no open, no tracked pick, no forecast: every table of every database under the data folders, before and after."""
    import sqlite3
    from pathlib import Path

    import picklog

    def rows():
        out = {}
        for root in {Path(env.tmp), Path(picklog.DB).parent, Path(workspace_api.data_dir())}:
            for f in root.rglob("*"):
                if not f.is_file() or f.read_bytes()[:15] != b"SQLite format 3":
                    continue
                con = sqlite3.connect(f"file:{f.as_posix()}?mode=ro", uri=True)
                try:
                    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                        out[f.name, t] = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                finally:
                    con.close()
        return out
    keys = cards(env, "cs2", 4) + cards(env, "nba", 4)
    before = rows()
    assert before.get((Path(picklog.DB).name, "picks"))                     # the pick log is among them, and has rows
    make(keys[1:])
    cr.want(keys[0])
    assert cr.step(server, sleep=lambda s: None)
    assert batch(env, keys)[0] == 200
    assert rows() == before


# ---- beside main's kept lines and pulled app lines (ready-1223, fresh-1223)
def test_the_early_block_is_cut_from_the_one_kept_index_and_never_waits_for_the_next(env, monkeypatch):  # noqa: F811
    import card_books
    key = cards(env, "nba", 1)[0]
    make([key])
    assert "again" not in json.loads(cr._STORE.get(key)["books"]["piece"].raw())
    idx, at = card_books._IDX["nba"]
    monkeypatch.setattr(card_books, "prepare", lambda *a, **k: True)                    # the next index is still being made
    monkeypatch.setattr(card_books, "index", lambda *a: pytest.fail("the early copy waited for an index of its own"))
    card_books._IDX["nba"] = (idx, at - 120)
    cr._books(server, "nba", cr._STORE.get(key))
    assert json.loads(cr._STORE.get(key)["books"]["piece"].raw())["again"] == card_books.AGAIN_S          # the page reads it once more


def test_a_changed_payout_a_pulled_line_and_a_new_listing_time_reach_the_early_copy(env, monkeypatch):  # noqa: F811
    import workspace_listings as wl
    key = next(k for k in cards(env, "nba", 40) if k[1] == "underdog")
    assert make([key])[0] in ("ok", "settled")
    same, clocked = cr.signature(*key)[:2]
    row, now, base = key[1:], time.time(), dict(wl.LIVE.get("nba") or {}, at=time.time(), omit=set(), payouts={}, again={})
    monkeypatch.setitem(wl.LIVE, "nba", dict(base, again={row: now + 5}))
    got = cr.signature(*key)
    assert got[0] == same and got[1] != clocked and cr.ready(key)                       # listed again: the copy stands and is renewed soon
    monkeypatch.setitem(wl.LIVE, "nba", dict(base, omit={row}))
    assert cr.signature(*key)[0] != same and not cr.ready(key)
    monkeypatch.setitem(wl.LIVE, "nba", dict(base, again={row: now + 5}, payouts={row: (0.91, 1.07)}))
    assert cr.signature(*key)[0] != same and not cr.ready(key)
    with server._RG:
        server._RESULTS.clear()                                                         # the line's own shared answer ran out
    assert make([key])[0] in ("ok", "settled")                                          # and is not held back as "from an older board"
    offer = json.loads(batch(env, [key])[1])["cards"][cr.name_of(key)]["record"]["offer"]
    assert (offer["over"]["payout"], offer["under"]["payout"]) == (0.91, 1.07)
