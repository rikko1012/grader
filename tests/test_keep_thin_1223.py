"""mem-1223: the kept boards hold each text and each equal part once, and are not worked out again when nothing changed.
Every test here fails on the code before it. Synthetic data, no network."""
import copy
import json
import time as _time
from concurrent.futures import Future

import pytest

import grade_every as g
import spent
import supplemental_quotes as sq
import workspace_listings as wl
import workspace_newsports as wn
from tests.test_grade_every_1223 import NOW, body, hist, on, row      # noqa: F401 - "on" is the fixture
from tests.test_workspace_all_sports import env                        # noqa: F401 - a fixture
from tests.test_workspace_newsports_1211 import SW, ns, offer, publish      # noqa: F401 - "ns" is a fixture

REAL_TIME = _time.time


# ------------------------------------------------------------------------------------------------ the graded answers
def _priced(*rows):
    base = body(row(1, market={"p_over": .62, "p_under": .38, "sources": 2}, app="prizepicks"))
    a = g.board_body("nba", base)
    tail = b',"novig_rows":' + json.dumps(list(rows)).encode() + b',"comparison_rows":[]'
    return a, tail, a[:-1] + tail + b"}"


def _nv():
    nv = row(9, app="novig", over=None, under=None, exchange_only=True, comparison_only=True, scout={"hold": {"short": "View only"}})
    nv["offer"].update(over={"offered": True, "ask": .7}, under={"offered": True, "ask": .8})
    return nv


def test_the_answer_keeps_three_fields_of_a_graded_row():
    g.board_body("nba", body(row(1), row(2, player="p2", history=hist(15, 5, 14.0))))
    rows = g._OUT["nba", None]["rows"]
    assert rows and all(type(v) is tuple and len(v) == 3 for v in rows.values())


def test_market_edge_reads_the_side_of_a_graded_row_from_those_fields():
    """Live, December 23 22:56Z: market edge answered 503 for NBA and NFL, because its reader still expected the whole block."""
    shown = json.loads(g.board_body("nba", body(row(1), row(2, player="p2", history=hist(15, 5, 14.0)))))["records"]
    sides = {(r["offer"]["platform"], r["offer"]["offer_id"]): r["scout"]["side"] for r in shown if g.graded(r)}
    assert sides and set(sides.values()) <= {"over", "under"}
    assert {k: g.shown_side("nba", *k) for k in sides} == sides
    assert g.shown_side("nba", "underdog", "not on the board") is None and g.shown_side("nfl", *next(iter(sides))) is None


def test_the_comparison_step_lets_the_ungraded_copy_go(monkeypatch):
    a, tail, attached = _priced(_nv())
    monkeypatch.setattr(sq, "CACHE", {})
    sq._keep("nba", a, None, (), NOW, NOW + 40, attached, NOW + 90, tail)
    out = g.tail_body("nba", a, attached)
    assert json.loads(out)["novig_rows"][0]["scout"]["grade"]
    c = sq.CACHE["nba"]
    assert c[5] is out and g._OUT["nba", "+"]["src"] is out and c[0] is a and c[7] is tail     # one finished answer, no other 20 MB
    assert c[1:5] == (None, (), NOW, NOW + 40) and c[6] == NOW + 90                            # its times are untouched
    made = g.STATS["built"]
    assert g.tail_body("nba", a, out) is out and g.STATS["built"] == made                      # asked with it: nothing is made again
    assert g.origin("nba", out) is c[5]                                                        # and its deadline is still found


def test_grading_a_finished_answer_again_changes_nothing():
    held = _nv()
    held["scout"].update(hold={"label": "Check roster", "short": "Check roster", "reason": "r"}, chance_withheld=True)
    book = row(10, app="fanduel", over=1.5, under=2.7, comparison_only=True, scout={"hold": {"short": "View only"}})
    a, _, attached = _priced(_nv(), held)
    attached = attached.replace(b'"comparison_rows":[]', b'"comparison_rows":' + json.dumps([book, held]).encode())
    out = g.tail_body("nba", a, attached)
    assert out != attached and json.loads(out)["comparison_rows"][0]["scout"]["grade"]
    g._OUT.pop(("nba", "+"))
    assert g.tail_body("nba", a, out) == out


def test_the_switch_keeps_both_copies_and_the_same_answer(monkeypatch):
    a, tail, attached = _priced(_nv())
    got = []
    for v in ("1", "0"):
        monkeypatch.setenv("SCOUT_ONE_ANSWER", v)
        monkeypatch.setattr(sq, "CACHE", {})
        g._OUT.pop(("nba", "+"), None)
        sq._keep("nba", a, None, (), NOW, NOW + 40, attached, NOW + 90, tail)
        got.append(g.tail_body("nba", a, attached))
        assert (sq.CACHE["nba"][5] is attached) is (v == "0")
    assert got[0] == got[1]


def test_a_newer_attached_answer_is_never_replaced_by_an_older_one(monkeypatch):
    a, tail, attached = _priced(_nv())
    newer = a[:-1] + b',"novig_rows":[],"comparison_rows":[]}'
    monkeypatch.setattr(sq, "CACHE", {})
    sq._keep("nba", a, None, (), NOW, NOW + 40, newer, NOW + 90, b"")
    assert not sq.graded("nba", attached, b"old")
    assert sq.CACHE["nba"][5] is newer


def test_a_body_with_other_letters_than_ascii_is_cut_at_the_right_places():
    r = row(1, history=hist(15, 5, 14.0))
    r["player"]["name"] = "Jokić"
    other = row(2, player="p2", scout={"side": "over", "grade": "A", "units": 1.0, "p_side": .64, "p_over": .64, "p_under": .36, "hold": None})
    other["player"]["name"] = "Dončić"
    raw = json.dumps({"sport": "nba", "records": [r, other], "feeds": {"é": 1}}, ensure_ascii=False, separators=(",", ":")).encode()
    out = json.loads(g.board_body("nba", raw))
    assert [x["player"]["name"] for x in out["records"]] == ["Jokić", "Dončić"] and out["feeds"] == {"é": 1}


# ------------------------------------------------------------------------------------------------ equal parts once
def test_equal_parts_become_one_and_read_the_same():
    rows = [{"a": {"x": [1, 2]}, "scout": {"hold": {"r": "t"}, "p": .5}, "n": 1}, {"a": {"x": [1, 2]}, "scout": {"hold": {"r": "t"}, "p": .5}, "n": 1.0},
            {"a": {"x": [1.0, 2]}, "scout": {"hold": {"r": "t"}, "p": .6}, "n": True}]
    was = json.dumps(rows)
    spent.equal(rows)
    assert json.dumps(rows) == was
    assert rows[0]["a"] is rows[1]["a"] and rows[0]["scout"] is rows[1]["scout"]
    assert rows[2]["a"] is not rows[0]["a"] and rows[2]["scout"]["hold"] is rows[0]["scout"]["hold"]


def test_equal_parts_stay_apart_with_the_switch_off(monkeypatch):
    monkeypatch.setenv("SCOUT_SPENT", "0")
    rows = [{"a": [1]}, {"a": [1]}]
    assert spent.equal(rows)[0]["a"] is not rows[1]["a"]


def test_line_baselines_share_their_games(monkeypatch):
    import cs2_line_usual as lu
    rec = {"bkey": "a", "mids": ["m1", "m2"], "dates": ["2026-12-01"], "events": ["m1"], "confirmed_at": "x"}
    monkeypatch.setitem(lu._BASE, "rows", {"a": copy.deepcopy(rec), "b": dict(copy.deepcopy(rec), bkey="b")})
    lu._base_share()
    a, b = lu._BASE["rows"]["a"], lu._BASE["rows"]["b"]
    assert a["mids"] is b["mids"] and a["dates"] is b["dates"] and b["bkey"] == "b"


# ------------------------------------------------------------------------------------------------ a slow read holds no board
def test_a_read_that_outlived_its_member_holds_no_board(monkeypatch):
    class Pool:
        def submit(self, fn, *a):
            f = Future()
            f.set_result(fn(*a))
            return f
    big = {"rows": 0, "body": b"x" * 1000}
    monkeypatch.setattr(wn, "_INVENTORY", {})
    monkeypatch.setattr(wn, "_INVENTORY_POOL", Pool())
    monkeypatch.setattr(wn, "enabled", lambda: {"wnba"})
    monkeypatch.setattr(wn, "visible", lambda s: True)
    monkeypatch.setattr(wn, "snapshot", lambda srv, sport: big)
    held = []
    real = Pool.submit
    monkeypatch.setattr(Pool, "submit", lambda self, fn, *a: held.append(real(self, fn, *a)) or held[-1])
    wn.inventory(None, ["wnba"], 1)
    assert held and all(f.result() is True for f in held)


# ------------------------------------------------------------------------------------------------ nothing new, nothing built
class Srv:
    def shared(self, key, make, ttl=0):
        return make()


@pytest.fixture
def listed(monkeypatch):
    """One Underdog and one PrizePicks list; core.call answers "not modified" while the tag stays."""
    t = {"now": 1_798_020_000.0, "tag": "t1", "built": 0}
    start = t["now"] + 7200

    def rows(app, n):
        return [[f"{app}{i}", start, "Alpha Guard", f"p{i}", "PHI", "BOS", "Points", "points", "standard", None, "full_game", 10.5 + i,
                 True, True, 0] for i in range(n)]
    src = {"books": [{"book": a, "league": "nba", "v": 1, "at": t["now"] - 30, "rows": rows(a, 4)} for a in ("underdog", "prizepicks")]}

    def call(srv, path, query=None, etag=None, timeout=0):
        return (wl.core._NOT_MODIFIED, etag) if etag == t["tag"] else (copy.deepcopy(src), t["tag"])
    real = wl.build

    def build(lg, snap, doc, now):
        t["built"] += 1
        return real(lg, snap, doc, now)
    monkeypatch.setattr(wl.core, "call", call)
    monkeypatch.setattr(wl, "build", build)
    monkeypatch.setattr(wl, "LIVE", {})
    monkeypatch.setattr(wl, "_SOURCES", {})
    monkeypatch.setattr(wl, "enabled", lambda: True)
    monkeypatch.setattr(wl.time, "time", lambda: t["now"])
    monkeypatch.setattr(wl, "_record", lambda lg, app, at, r, events, proof, now, names=None: None if now >= r[1] else (
        r[0], {"event": {"id": "e", "start_utc": wl._iso(int(r[1]))}, "player": {"id": r[3], "name": r[2], "key": r[3]},
               "offer": {"platform": app, "offer_id": r[0]},
               "scout": {"hold": {}, "validation": {}}}, []))
    t["src"] = src
    return t


BOARD = {"gen": 5, "index": {}, "body": b'{"sport":"nba","records":[],"feeds":{}}', "feeds": {}}


def test_an_unchanged_list_on_an_unchanged_board_is_not_built_again(listed):
    first = wl.view(Srv(), "nba", BOARD)
    assert first and first["counts"] == {"underdog": 4, "prizepicks": 4} and listed["built"] == 1
    listed["now"] += 20
    again = wl.view(Srv(), "nba", BOARD)
    assert listed["built"] == 1 and again["body"] is first["body"] and again["at"] == listed["now"]
    listed["tag"] = "t2"                                              # the lists changed
    listed["now"] += 20
    wl.view(Srv(), "nba", BOARD)
    assert listed["built"] == 2
    wl.view(Srv(), "nba", dict(BOARD, gen=6))                         # a new board
    assert listed["built"] == 3


def test_every_answer_is_the_one_a_full_build_gives(listed, monkeypatch):
    """Every 10 s until the lists are too old: the kept view equals the built one in everything a reader sees."""
    seen, kept = [], 0
    for _ in range(100):
        got = {}
        for on_ in ("1", "0"):
            monkeypatch.setenv("SCOUT_LISTED_SKIP", on_)
            held = wl.LIVE.get("nba")
            n = listed["built"]
            v = wl.view(Srv(), "nba", BOARD)
            # Full and skipped builds have different private cache metadata.
            # Keep comparing the entire delivered body and all app decisions.
            if v:
                assert b'"_poll_chain"' not in v["body"]
                if v.get("_poll_chain"):
                    assert on_ == "1" and v["_poll_chain"][1:] == (v["at"], v["gen"], v["stop"])
            got[on_] = v and {k: v[k] for k in v if k not in ("full_at", "hold", "tag", "_poll_chain")}
            if on_ == "1":
                kept, mine = kept + (listed["built"] == n), wl.LIVE.get("nba")
            wl.LIVE["nba"] = mine if on_ == "0" else held
        assert got["1"] == got["0"], listed["now"]
        seen.append(bool(got["1"] and got["1"]["cards"]))
        listed["now"] += 10
    assert kept > 10 and seen[0] and not seen[-1]


# ------------------------------------------------------------------------------------------------ card and tab lines, fair prices
def test_card_lines_share_their_equal_sides():
    import card_books as cb
    line = lambda: {"player": "Alpha Guard", "over": {"offered": True, "price": 1.9}, "under": None, "main": True}      # noqa: E731
    pairs = [("k", line()), ("k", line())]
    pairs[1][1]["player"] = "".join(["Alpha", " Guard"])
    cb._thin(pairs)
    a, b = pairs[0][1], pairs[1][1]
    assert a["over"] is b["over"] and a["player"] is b["player"] and a is not b and a == line()


def test_two_offers_of_one_market_are_priced_once(monkeypatch):
    import workspace_ev as ev
    from gradecore import ev_board
    rows = [{"platform": "fanduel", "line": 5.5, "over": 1.9, "under": 1.9, "seen_at": wl._iso(int(NOW)), "kind": "odds"}]
    leg = {"sport": "nba", "side": "over", "line": 5.5, "book_rows": rows}
    legs = [dict(leg, key="a"), dict(leg, key="b"), dict(leg, key="c", line=6.5), dict(leg, key="d", book_rows=list(rows))]
    monkeypatch.setattr(ev, "_legs", lambda srv: (("t",), legs))
    monkeypatch.setattr(ev, "_FAIR", {})
    calls, real = [], ev_board.price_leg
    monkeypatch.setattr(ev_board, "price_leg", lambda *a, **k: calls.append(a[2]) or real(*a, **k))
    _, out = ev._priced(None, ev.params({}, []), NOW)
    assert out["a", "over"] is out["b", "over"] and len(calls) == 3
    assert out["d", "over"] == out["a", "over"] and out["c", "over"] is not out["a", "over"]


def test_the_book_list_does_not_hold_the_old_board(monkeypatch):
    import workspace_ev as ev
    legs = [{"sport": "nba", "book_rows": [{"platform": "fanduel"}]}]
    monkeypatch.setattr(ev, "_LEGS", {"v": (("t",), NOW, legs)})
    monkeypatch.setattr(ev, "_KNOWN", {})
    monkeypatch.setattr(ev, "_legs", lambda srv: (("t",), legs))
    got = ev.known_books(None)
    assert ev.known_books(None) is got and legs not in ev._KNOWN["v"] and ev._KNOWN["v"][0] == (("t",), NOW)
    ev._LEGS["v"] = (("t",), NOW + 30, legs)
    assert ev.known_books(None) is not got


# ------------------------------------------------------------------------------------------------ one large pass at a time
def test_background_passes_take_turns_and_never_wait_for_ever(monkeypatch):
    import threading
    import time
    import background_turn as bt
    monkeypatch.delenv("SCOUT_ONE_HEAVY", raising=False)
    monkeypatch.setattr(g.time, "time", time.time)
    inside, most, lock = [], [0], threading.Lock()

    def work():
        with bt.turn(5):
            with lock:
                inside.append(1)
                most[0] = max(most[0], len(inside))
            time.sleep(.05)
            with lock:
                inside.pop()
    ts = [threading.Thread(target=work) for _ in range(5)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert most[0] == 1 and not any(t.is_alive() for t in ts)
    with bt.turn(1) as first, bt.turn(.05) as second:          # the other one hangs: this one goes on beside it
        assert first is True and second is False
    assert bt._ONE.acquire(blocking=False)
    bt._ONE.release()
    with pytest.raises(RuntimeError):
        with bt.turn(1):
            raise RuntimeError
    assert not bt._ONE.locked()


def test_a_member_never_waits_for_a_background_turn(monkeypatch):
    """The board's own answer is given while another sport's pass holds the turn, and a pass takes no lock with it."""
    import threading
    import background_turn as bt
    import card_books as cb
    import workspace_ready as wr
    monkeypatch.delenv("SCOUT_ONE_HEAVY", raising=False)
    monkeypatch.setattr(wr, "_cards", lambda *a: None)
    monkeypatch.setattr(wr, "_READY", {"nba": {"body": b"x", "at": NOW - 60}})
    monkeypatch.setattr(wr, "_why_not", lambda *a: None)
    monkeypatch.setattr(wr, "_due", lambda *a: True)
    free, done = [], threading.Event()
    real = bt.turn

    def seen(most):
        free.append((not wr._GUARD.locked(), not cb._LOCK.locked(), not cb._ONE.locked(), not wr._KEEP["nba"].locked()))
        return real(most)
    monkeypatch.setattr(bt, "turn", seen)
    monkeypatch.setattr(wr, "refresh", lambda *a: done.set())
    monkeypatch.setattr(wr, "_patience", lambda *a: .2)
    assert bt._ONE.acquire(timeout=1)
    try:
        assert wr.answer(None, "nba", None)["body"] == b"x"               # at once; the pass behind it waits its .2 s and goes on
        assert done.wait(5)
    finally:
        bt._ONE.release()
    assert free and all(all(f) for f in free)


# ------------------------------------------------------------------------------------------------ the board build
@pytest.mark.parametrize("cap", [None, 500])
def test_the_board_is_put_together_from_its_records_own_bytes(monkeypatch, cap):
    """The same text json.dumps() writes for the whole board, without writing every record a second time."""
    import time
    import types
    import workspace_sports as ws
    from tests.test_boardfix_cap_1130 import _build, _docs
    monkeypatch.setattr(g.time, "time", time.time)
    whole = []

    def dumps(o, **k):
        whole.append(isinstance(o, dict) and "records" in o)
        return json.dumps(o, **k)
    monkeypatch.setattr(ws, "json", types.SimpleNamespace(dumps=dumps, loads=json.loads, JSONDecodeError=json.JSONDecodeError))
    try:
        doc, snap = _build(monkeypatch, *_docs(n_props=60), **({"cap": cap} if cap else {}))
        if cap:
            assert doc["omitted"]
        assert snap["body"] == json.dumps(doc, separators=(",", ":")).encode()
        assert list(doc)[:6] == ["sport", "version", "board_at", "feeds", "platforms", "records"]
        rows = list(snap["index"].values())
        assert len(rows) == len(doc["records"]) and [json.loads(x["rec"]) for x in rows] == doc["records"]
        assert whole and not any(whole)
        for k in ("e", "pid", "start"):
            texts = [x[k] for x in rows if x.get(k)]
            assert texts and len({id(t) for t in texts}) == len(set(texts))
    finally:
        ws.reset()


def test_a_pass_waits_only_while_its_kept_answer_is_good(monkeypatch):
    import workspace_ready as wr
    monkeypatch.setattr(wr, "_READY", {"nba": {"at": NOW}})
    monkeypatch.setattr(wr, "_end", lambda srv, e: NOW + 20)
    monkeypatch.setattr(wr, "_why_not", lambda *a: None)
    assert wr._patience(None, "nba") == 20 - wr.LEAD_S
    monkeypatch.setattr(wr, "_end", lambda srv, e: NOW + 5)
    assert wr._patience(None, "nba") == 0
    monkeypatch.setattr(wr, "_end", lambda srv, e: NOW + 500)
    assert wr._patience(None, "nba") == wr.TURN_MAX_S
    monkeypatch.setattr(wr, "_why_not", lambda *a: "none yet")
    assert wr._patience(None, "nba") == 0


# ------------------------------------------------------------------------------------------------ soccer, tennis and the newer leagues
def _cards(card, snap):
    """Every card twice: a write into a shared part by the first round would show in the second."""
    keys = sorted(snap["index"])
    first = [json.dumps(card(*k), default=str) for k in keys]
    assert [json.dumps(card(*k), default=str) for k in keys] == first
    return keys, first


def _shared(snap, part):
    texts = [json.dumps(v) for x in snap["index"].values() for v in x[part].values() if type(v) is dict and v]
    return len({id(v) for x in snap["index"].values() for v in x[part].values() if type(v) is dict and v}), len(set(texts)), len(texts)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_soccer_and_tennis_answers_are_the_same_with_shared_parts(monkeypatch, sport):
    import workspace_expansion as we
    import workspace_sports
    from tests.test_board_coverage_1212 import _doc
    monkeypatch.undo()
    monkeypatch.setenv("SCOUT_%s_ENABLED" % sport.upper(), "1")
    doc, got = _doc(sport), {}
    monkeypatch.setattr(workspace_sports, "call", lambda *a, **k: (copy.deepcopy(doc), None))
    try:
        for v in ("0", "1"):
            monkeypatch.setenv("SCOUT_SPENT", v)
            we.reset()
            we._build(None, sport)
            snap = we._SNAP[sport]
            got[v] = snap["body"], json.dumps([snap["index"][k] for k in sorted(snap["index"])], default=str), _cards(
                lambda b, r: we.line_doc(None, sport, b, r), snap)
            objects, texts, _ = _shared(snap, "rec")
            assert (objects == texts) is (v == "1")
        assert got["0"] == got["1"] and len(got["1"][2][0]) >= 3
    finally:
        we.reset()


def test_newer_league_answers_are_the_same_with_shared_parts(ns, monkeypatch):      # noqa: F811
    got = {}
    monkeypatch.setattr(g.time, "time", REAL_TIME)
    monkeypatch.setenv(SW["wnba"], "1")
    publish(ns, monkeypatch, "wnba", [offer("wnba", "w%d" % i) for i in range(4)])
    for v in ("0", "1"):
        monkeypatch.setenv("SCOUT_SPENT", v)
        wn.reset()
        wn._build(None, "wnba")
        snap = wn._SNAP["wnba"]
        got[v] = snap["body"], json.dumps([snap["index"][k] for k in sorted(snap["index"])], default=str), _cards(
            lambda b, r: wn.line_doc(None, "wnba", b, r), snap)
        assert all(x["offer"] is x["row"]["offer"] for x in snap["index"].values())
        objects, texts, _ = _shared(snap, "rec")
        assert (objects == texts) is (v == "1")
    assert got["0"] == got["1"] and len(got["1"][2][0]) == 4
