"""boards-1223: what made the leagues beside NBA / NFL slow to open, removed. A college book's team is matched to a school once per read;
a document the sports service calls unchanged keeps its board, never past the end of one of its lines; the first reader after a quiet
hour never gets the board of an hour before."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

import grade_every
import prop_lines_all as pla
import quote_identity as qi
import workspace_expansion as we
import workspace_newsports as wn
import workspace_sports as ws
from tests import test_soccer_collapse_watch_1201 as soccer
from tests.test_workspace_newsports_1211 import env, ns, offer, publish  # noqa: F401


# ------------------------------------------------------------------------------------------------ one match per name

def _college(games=12, players=4):
    now = time.time()
    start = datetime.fromtimestamp(now + 7200, timezone.utc).isoformat()
    rows, quotes = [], []
    for g in range(games):
        a, b = f"North {g} State", f"South {g} Tech"
        for p in range(players):
            rows.append(({"sport": "cfb", "event": {"id": f"cfb:{g}", "teams": [a, b], "start_utc": start, "lock_utc": start, "status": "scheduled"},
                          "player": {"name": f"Player {'abcdefghijkl'[g]} {'abcd'[p]}", "key": f"{g}-{p}", "team": a, "opponent": b}, "state": {"kind": "ok"}}, {}))
            quotes += [{"player": f"Player {'abcdefghijkl'[g]} {'abcd'[p]}", "teams": (a, b), "start": now + 7200}] * 10
    return pla.College("cfb", rows, now), quotes


def test_a_books_team_name_is_matched_to_a_match_once(monkeypatch):
    college, quotes = _college()
    n, real = [0], pla.College._side
    monkeypatch.setattr(pla.College, "_side", lambda self, game, name: (n.__setitem__(0, n[0] + 1), real(self, game, name))[1])
    got = [college.find(q) for q in quotes]
    assert all(len(x) == 1 for x in got)
    assert n[0] == 12 * 12 * 2                               # 12 matches x 24 names, not once more for each of 480 lines
    fresh = _college()[0]
    monkeypatch.setattr(pla.College, "_side", real)
    for q, x in list(zip(quotes, got))[::10]:
        fresh.sides = {}
        assert [(r["event"]["id"], t) for r, _, t in fresh.find(q)] == [(r["event"]["id"], t) for r, _, t in x]


@pytest.mark.parametrize("bad", ["", "a\nb", "x" * 161, None, 7, ["a"]])
def test_a_refused_name_is_refused_every_time(bad):
    for fn in (qi.text, qi._token, lambda s: qi.club("nba", s), lambda s: qi.person("nba", s)):
        for _ in range(2):
            with pytest.raises((ValueError, TypeError)):
                fn(bad)


# ------------------------------------------------------------------------------------------------ the same document

@pytest.fixture
def tagged(ns, monkeypatch):
    """The sports service with its ETag: 304 for the document the web already holds."""
    inner, st = ws.call, {"tag": '"a"', "asked": [], "same": 0}

    def tagged_call(srv, path, query=None, etag=None, **kw):
        if not path.endswith("/newsports/board"):
            return inner(srv, path, query, **kw)
        st["asked"].append(etag)
        if etag and etag == st["tag"]:
            st["same"] += 1
            return ws._NOT_MODIFIED, etag
        return inner(srv, path, query)[0], st["tag"]
    monkeypatch.setattr(ws, "call", tagged_call)
    monkeypatch.setenv(wn.switch_name("wnba"), "1")
    ns.tag = st
    return ns


def _publish(fx, monkeypatch, n=3, **kw):
    publish(fx, monkeypatch, "wnba", [offer("wnba", f"w{i}", **kw) for i in range(n)])
    fx.tag["asked"].clear()
    return wn._build(None, "wnba")[1]


def test_an_unchanged_document_keeps_the_board_and_its_time_moves_on(tagged, monkeypatch):
    body = _publish(tagged, monkeypatch)
    snap = wn._SNAP["wnba"]
    assert snap["rows"] == 3 and snap["good_until"] > time.time()
    snap["at"] -= 50
    monkeypatch.setattr(wn, "_record", lambda *a, **kw: pytest.fail("built again"))
    assert wn._build(None, "wnba")[1] is body
    assert wn._SNAP["wnba"] is snap and time.time() - snap["at"] < 5 and tagged.tag["asked"] == [None, '"a"']


def test_a_changed_document_or_a_line_past_its_end_is_built_in_full(tagged, monkeypatch):
    _publish(tagged, monkeypatch)
    tagged.tag["tag"] = '"b"'
    wn._build(None, "wnba")
    assert tagged.tag["asked"] == [None, '"a"'] and wn._SNAP["wnba"]["etag"] == '"b"'
    wn._SNAP["wnba"]["good_until"] = time.time() - 1
    wn._build(None, "wnba")
    assert tagged.tag["asked"][-1] is None and tagged.tag["same"] == 0


def test_a_line_that_ends_during_the_question_leaves(tagged, monkeypatch):
    _publish(tagged, monkeypatch)
    now, real = [time.time()], ws.call

    class Clock:
        time = staticmethod(lambda: now[0])

        def __getattr__(self, k):
            return getattr(time, k)
    monkeypatch.setattr(wn, "time", Clock())
    wn._SNAP["wnba"]["good_until"] = now[0] + 5

    def slow(srv, path, query=None, **kw):
        got = real(srv, path, query, **kw)
        now[0] += 6 if kw.get("etag") else 0
        return got
    monkeypatch.setattr(ws, "call", slow)
    wn._build(None, "wnba")
    assert tagged.tag["asked"] == [None, '"a"', None]


def test_the_first_end_of_any_line_is_the_end_of_the_held_board(tagged, monkeypatch):
    soon = datetime.now(timezone.utc) + timedelta(seconds=40)
    publish(tagged, monkeypatch, "wnba", [offer("wnba", "w1"), offer("wnba", "w2", start=soon)])
    wn._build(None, "wnba")
    s = wn._SNAP["wnba"]
    assert s["rows"] == 2 and abs(s["good_until"] - soon.timestamp()) < 1.5


def test_a_row_left_off_because_its_clock_is_ahead_is_read_again():
    now = time.time()
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    row = lambda seen: {"offer": {"start": iso(now + 900), "observed_at": iso(seen)}, "quote": {"expires_at": iso(now + 300)}}
    shown = [row(now - 10)]
    assert now < wn._held_until(shown, [(row(now - 400), "expired")], now) < now + 300
    assert wn._held_until(shown, [(row(now + 2), "expired")], now) == 0


def test_the_switch_reads_every_document_in_full(tagged, monkeypatch):
    monkeypatch.setenv("SCOUT_BOARD_SAME", "0")
    _publish(tagged, monkeypatch)
    wn._build(None, "wnba")
    assert tagged.tag["asked"] == [None, None]


@pytest.fixture
def pitch(monkeypatch):
    we.reset()
    we._WATCH.clear()
    st = {"doc": soccer.doc(5), "tag": '"a"', "asked": []}

    def call(srv, path, query=None, etag=None, **kw):
        if path != "/api/sports/expansion/board":
            raise ws.Down("no")
        st["asked"].append(etag)
        return (ws._NOT_MODIFIED, etag) if etag == st["tag"] else (json.loads(json.dumps(st["doc"])), st["tag"])
    monkeypatch.setattr(ws, "call", call)
    yield st
    we._WATCH.clear()
    we.reset()


def test_soccer_keeps_an_unchanged_board_for_a_minute_at_most(pitch, monkeypatch):
    body = we._build(soccer.Srv(), "soccer")[1]
    snap = we._SNAP["soccer"]
    assert len(json.loads(body)["records"]) == 5 and time.time() + 50 < snap["good_until"] <= time.time() + we.SAME_S
    snap["at"] -= 30
    with monkeypatch.context() as m:
        m.setattr(we, "_record", lambda *a, **kw: pytest.fail("built again"))
        assert we._build(soccer.Srv(), "soccer")[1] is body
    assert time.time() - we._SNAP["soccer"]["at"] < 5
    snap["good_until"] = time.time() - 1                     # a minute later: some of its rules look at the clock
    assert we._build(soccer.Srv(), "soccer")[1] is body      # the same bytes are the same object, so nothing is graded again
    assert pitch["asked"] == [None, '"a"', None]


def test_soccer_ends_a_held_board_with_the_first_line_that_starts(pitch):
    soon = datetime.now(timezone.utc) + timedelta(seconds=25)
    pitch["doc"]["offers"][2]["start"] = soon.isoformat()
    we._build(soccer.Srv(), "soccer")
    assert abs(we._SNAP["soccer"]["good_until"] - soon.timestamp()) < 1.5


# ------------------------------------------------------------------------------------------------ after a quiet hour

def test_the_first_reader_after_a_quiet_hour_gets_the_current_board(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.delenv("SCOUT_GRADE_EVERY_WAIT", raising=False)
    grade_every.reset()
    old, new = (json.dumps({"sport": "cfb", "records": [], "n": n}).encode() for n in (1, 2))
    now = [time.time()]
    monkeypatch.setattr(grade_every.time, "time", lambda: now[0])
    assert grade_every.board_body("cfb", old) == old
    now[0] += 5
    grade_every.board_body("cfb", old)                      # still the current board five seconds later
    now[0] += 1
    assert grade_every.board_body("cfb", new) == old        # moments later: the last copy while the next is made
    grade_every.reset()
    grade_every.board_body("cfb", old)
    now[0] += 3600
    assert grade_every.board_body("cfb", new) == new
    grade_every.reset()
