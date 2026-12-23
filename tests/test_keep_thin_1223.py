"""mem-1223: the kept boards hold each text and each equal part once, and are not worked out again when nothing changed.
Every test here fails on the code before it. Synthetic data, no network."""
import copy
import json
from concurrent.futures import Future

import pytest

import grade_every as g
import spent
import supplemental_quotes as sq
import workspace_listings as wl
import workspace_newsports as wn
from tests.test_grade_every_1223 import NOW, body, hist, on, row      # noqa: F401 - "on" is the fixture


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
    a, _, attached = _priced(_nv(), _nv())
    out = g.tail_body("nba", a, attached)
    g._OUT.pop(("nba", "+"))
    assert g.tail_body("nba", a, out) == out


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
        r[0], {"event": {"id": "e", "start_utc": wl._iso(int(r[1]))}, "player": {"id": r[3]}, "offer": {"platform": app, "offer_id": r[0]},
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
    for _ in range(40):
        got = {}
        for on_ in ("1", "0"):
            monkeypatch.setenv("SCOUT_LISTED_SKIP", on_)
            held = wl.LIVE.get("nba")
            n = listed["built"]
            v = wl.view(Srv(), "nba", BOARD)
            got[on_] = v and {k: v[k] for k in v if k not in ("full_at", "hold", "tag")}
            if on_ == "1":
                kept, mine = kept + (listed["built"] == n), wl.LIVE.get("nba")
            wl.LIVE["nba"] = mine if on_ == "0" else held
        assert got["1"] == got["0"], listed["now"]
        seen.append(bool(got["1"] and got["1"]["cards"]))
        listed["now"] += 10
    assert kept > 10 and seen[0] and not seen[-1]


# ------------------------------------------------------------------------------------------------ the label registry
def test_the_label_registry_keeps_sixteen_bytes_a_label(tmp_path):
    import thunderpick as tp
    db = str(tmp_path / "tp.db")
    entry = json.dumps({"label": "Map 1", "last_seen": None}, sort_keys=True)
    with tp._DB_LOCK:
        con = tp._gw(db)
        try:
            con.execute("INSERT INTO market_evidence (at, level, label, entry_sha, entry) VALUES (?,?,?,?,?)",
                        ("2026-12-23T00:00:00Z", tp.MARKET_LEVEL, "Map 1", "x", entry))
            con.commit()
        finally:
            con.close()
    written, _ = tp._registry_written(db, 1_798_020_000.0)
    sha, at = written[tp.MARKET_LEVEL, "Map 1"]
    assert type(sha) is bytes and len(sha) == 16 and at > 0
    assert sha == bytes.fromhex("".join(tp._entry_shas(json.loads(entry))))
