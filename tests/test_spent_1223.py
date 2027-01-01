"""spent-1223: a copy made from a board that has been replaced leaves memory by itself; the current ones stay, and no answer changes.
(Dec 23: three parsed NBA boards of 90 MB each lay beside each other on the live site, which ran out of memory four times that day.)"""
import gc
import json
import sys
import threading
import types
import weakref

import pytest

import card_books
import distinct_api
import grade_every
import spent
import supplemental_quotes as sq
import workspace_api
import workspace_books as wb
import workspace_ev
import workspace_sports

T = 1_800_000_000.0


class Rows(list):                                # a list a test can watch leaving memory
    __slots__ = ("__weakref__",)


def row(i, app="prizepicks", line=20.5):
    return {"sport": "nba", "key": f"k{i}", "event": {"id": "e1", "label": "A @ B", "start_utc": "2030-01-01T00:00:00Z", "status": "scheduled"},
            "player": {"key": f"p{i % 5}", "name": f"Player {i % 5}", "team": "AAA", "opponent": "BBB"},
            "market": {"stat": "pts", "stat_label": "Points", "period": "game", "line_type": "standard"},
            "offer": {"platform": app, "platform_label": "PrizePicks", "offer_id": str(i), "revision": f"r{i}", "line": line,
                      "over": {"offered": True, "payout": None}, "under": {"offered": True, "payout": None}},
            "scout": {"side": "over", "grade": "B", "p_over": .56, "p_under": .44, "validation": {"kind": "ok", "detail": "Model and books"}},
            "history": {"l5": "3/5", "l10": "6/10", "avg": 21.4, "recent": [20, 25, 18, 30, 14]}, "state": {"kind": "ok", "reason": None}}


@pytest.fixture
def kept(monkeypatch):
    """Empty stores and a board of now; the server's shared answers under srv._RESULTS."""
    for mod, name in ((wb, "_PARSED"), (wb, "_LINES"), (wb, "_BY_ID"), (wb, "_BY_PROP"), (card_books, "_BOARD"), (card_books, "_IDX"),
                      (card_books, "_EXTRA"), (card_books, "_TAIL"), (distinct_api, "_BOARDS"), (workspace_api, "_LINE_TYPE_CACHE"),
                      (workspace_api, "_SLIP_POOL"), (workspace_api, "_SLIP_RESERVE"), (workspace_ev, "_LEGS"), (workspace_ev, "_FAIR"),
                      (sq, "CACHE"), (spent, "_SEEN")):
        monkeypatch.setattr(mod, name, {})
    monkeypatch.setattr(spent, "STATS", {"dropped": 0, "by": {}, "last": None, "errors": 0, "waiting": 0})
    monkeypatch.delenv("SCOUT_SPENT", raising=False)

    def board(body, index=None):
        monkeypatch.setitem(workspace_sports._SNAP, "nba", {"body": body, "index": index if index is not None else {}, "feeds": {}, "gen": 1, "at": T})
    return types.SimpleNamespace(srv=types.SimpleNamespace(_RESULTS={}), board=board)


def fill(body, index):
    """Every copy one board leaves behind, exactly as its own module stores it."""
    recs = Rows([row(i) for i in range(3)])
    legs = [{"book": "prizepicks", "row_id": "1"}]
    wb._PARSED["nba"] = (body, recs, None)
    card_books._BOARD["nba"] = (recs, {"feeds": {}}, [("k", {"book": "prizepicks"})], 7)
    distinct_api._BOARDS["nba"] = (recs, object(), 1)
    workspace_api._LINE_TYPE_CACHE["nba"] = (recs, {("prizepicks", "1"): "standard"})
    # Live pools also carry the exact displayed grade generation, feed states and source hold switch.
    stamp = grade_every.mark("nba") if workspace_api.gen_sports.board_on() else "off"
    workspace_api._SLIP_POOL["nba"] = (body, None, legs, {}, {}, index, stamp,
                                       workspace_api._gen_feeds({}), workspace_api.sq.source_holds_on())
    workspace_api._SLIP_RESERVE["nba"] = (legs, [])
    return weakref.ref(recs)


STORES = (("parsed", lambda: wb._PARSED), ("card lines", lambda: card_books._BOARD), ("tools board", lambda: distinct_api._BOARDS),
          ("line types", lambda: workspace_api._LINE_TYPE_CACHE), ("slip pool", lambda: workspace_api._SLIP_POOL))


def test_every_copy_of_a_replaced_board_leaves_after_the_hold(kept):
    old, new, index = b'{"records":[1]}', b'{"records":[2]}', {}
    kept.board(old, index)
    held = fill(old, index)
    assert spent.sweep(kept.srv, T) == 0 and spent.sweep(kept.srv, T + 3600) == 0      # the board of now: kept for as long as it is
    kept.board(new)
    spent.sweep(kept.srv, T)
    assert spent.sweep(kept.srv, T + spent.HOLD_S - 1) == 0                             # a request may still be using them
    gc.collect()
    assert held() is not None
    assert spent.sweep(kept.srv, T + spent.HOLD_S) == len(STORES)
    assert not [n for n, s in STORES if s()] and not workspace_api._SLIP_RESERVE
    gc.collect()
    assert held() is None                                                               # nothing else holds the old rows, the sweeper neither
    assert spent.STATS["by"] == {n: 1 for n, _ in STORES}


def test_a_copy_its_reader_replaced_meanwhile_is_not_touched(kept):
    old, new, index = b"old", b"new", {}
    kept.board(old)
    fill(old, index)
    kept.board(new, index)
    spent.sweep(kept.srv, T)
    fill(new, index)                             # somebody asked: every copy is of the new board
    assert spent.sweep(kept.srv, T + spent.HOLD_S + 1) == 0 and all(s() for _n, s in STORES)
    assert spent.STATS["waiting"] == 0


def test_nothing_is_judged_before_a_board_exists_and_never_with_the_switch_off(kept, monkeypatch):
    monkeypatch.setitem(workspace_sports._SNAP, "nba", {"body": None})
    recs = [row(1)]
    wb._PARSED["nba"] = (b"x", recs, None)
    card_books._BOARD["nba"] = (recs, None, [], 1)
    spent.sweep(kept.srv, T)
    assert spent.sweep(kept.srv, T + 99) == 0 and wb._PARSED and card_books._BOARD
    monkeypatch.setenv("SCOUT_SPENT", "0")
    kept.board(b"y")
    spent.sweep(kept.srv, T)
    assert spent.sweep(kept.srv, T + 99) == 0 and wb._PARSED and card_books._BOARD


def test_time_limited_copies_leave_when_their_time_is_up(kept, monkeypatch):
    monkeypatch.setattr(grade_every, "mark", lambda sport: 5)
    workspace_ev._LEGS["v"] = (("t",), T, [1])
    workspace_ev._FAIR["k"] = (T, {})
    sq.CACHE["nba"] = (b"b", None, (), T, T + 10, b"r", T + 50, b"tail")
    card_books._IDX["nba"] = ({}, T)
    card_books._EXTRA[("nba", "a")] = (b"", [], 5)       # made with the grades of now
    card_books._EXTRA[("nba", "b")] = (b"", [], 4)       # with older ones
    card_books._TAIL["nba"] = (b"tail", [], T)
    spent.sweep(kept.srv, T + 29)
    spent.sweep(kept.srv, T + 29 + spent.HOLD_S)
    assert list(card_books._EXTRA) == [("nba", "a")]
    assert workspace_ev._LEGS and workspace_ev._FAIR and sq.CACHE and card_books._IDX and card_books._TAIL
    for at in (51, 51 + spent.HOLD_S):
        spent.sweep(kept.srv, T + at)
    assert not workspace_ev._LEGS and not workspace_ev._FAIR
    assert sq.CACHE                                      # its first row ended a second ago: the others still go onto the next board
    assert card_books._IDX and card_books._TAIL          # the card's index is served for 5 minutes, its price rows for one
    for at in (80, 80 + spent.HOLD_S):
        spent.sweep(kept.srv, T + at)
    assert not card_books._TAIL and card_books._IDX
    for at in (card_books.READY_S + 1, card_books.READY_S + 1 + spent.HOLD_S):
        spent.sweep(kept.srv, T + at)
    assert not card_books._IDX and not sq.CACHE


def test_a_tab_whose_answer_left_the_store_keeps_its_feed_state_only(kept):
    body, gone = b"tab", b"old tab"
    kept.srv._RESULTS["k"] = (T, 200, body, T + 60)
    for pid, b in (("sleeper", body), ("hotstreak", gone)):
        wb._LINES[("nba", pid)] = (b, "ok", [None], "2026-12-23T18:00:00Z")
        wb._BY_ID[("nba", pid)] = (b, {})
        wb._BY_PROP[("nba", pid)] = (b, {})
    spent.sweep(kept.srv, T)
    spent.sweep(kept.srv, T + spent.HOLD_S)
    assert wb._LINES[("nba", "sleeper")][0] is body and wb._LINES[("nba", "hotstreak")][0] is None
    assert wb.feed_note("nba", "hotstreak") == ("ok", "2026-12-23T18:00:00Z")            # still said on the Sportsbooks page
    assert list(wb._BY_ID) == list(wb._BY_PROP) == [("nba", "sleeper")]
    assert spent.sweep(kept.srv, T + 999) == 0


def test_the_next_reader_gets_the_same_answer_as_without_the_sweeper(kept, monkeypatch):
    """The real functions: board lines and line types before and after their copies were dropped, with readers in between."""
    body = json.dumps({"records": [row(i, line=20.5 + i) for i in range(40)]}).encode()
    kept.board(body)
    monkeypatch.setattr(wb, "snap", lambda srv, sport: workspace_sports._SNAP["nba"])
    monkeypatch.setattr(grade_every, "mark", lambda sport: None)
    monkeypatch.setattr(grade_every, "member_row", lambda sport, r: r)

    def read():
        recs, s = wb.records(kept.srv, "nba")
        return json.dumps([recs, card_books._board_lines("nba", recs, s), sorted(map(str, workspace_api._line_types(kept.srv, "nba").items()))])
    first, wrong, stop = read(), [], threading.Event()

    def reader():
        while not stop.is_set():
            if read() != first:
                wrong.append(1)
    threads = [threading.Thread(target=reader) for _ in range(4)]
    [t.start() for t in threads]
    for n in range(60):
        kept.board(bytes(bytearray(body)))       # the same words in a new board: every copy is refused
        spent.sweep(kept.srv, T + n * spent.HOLD_S)
    stop.set()
    [t.join() for t in threads]
    assert not wrong and read() == first


def deep(o, seen):
    """Bytes held by o, every object once."""
    n, todo = 0, [o]
    while todo:
        x = todo.pop()
        if id(x) not in seen:
            seen.add(id(x))
            n += sys.getsizeof(x)
            todo.extend([*x, *x.values()] if isinstance(x, dict) else x if isinstance(x, (list, tuple)) else ())
    return n


def test_equal_parts_are_kept_once_and_the_rows_read_the_same():
    rows = [row(i, line=20.5 + i % 7) for i in range(3000)]
    rows[1]["scout"].update(units=1, p_push=True, note=1.0)
    rows[2]["scout"].update(units=1.0, p_push=1, note=True)      # equal in Python, not the same on the page
    text = json.dumps(rows)
    plain, small = json.loads(text), spent.share(json.loads(text))
    assert json.dumps(small) == text
    assert small[0]["event"] is small[2999]["event"] and small[0]["history"] is small[7]["history"]
    assert small[0]["player"] is small[5]["player"] and small[0]["player"] is not small[1]["player"]
    a, b = deep(plain, set()), deep(small, set())
    assert b < a * .5, (a, b)


def test_a_part_that_cannot_be_compared_leaves_the_rows_as_they_are(monkeypatch):
    odd = [dict(row(1), event={"id": object()}), row(2)]
    assert spent.share(odd) is odd and odd[1]["event"]["id"] == "e1"
    assert spent.share(None) is None and spent.share([1, None, "x"]) == [1, None, "x"]
    monkeypatch.setenv("SCOUT_SPENT", "0")
    rows = [row(1), row(2)]
    spent.share(rows)
    assert rows[0]["event"] is not rows[1]["event"]


def test_the_server_runs_the_sweeper():
    from pathlib import Path
    assert 'name="spent-copies"' in Path(__file__).resolve().parents[1].joinpath("server.py").read_text(encoding="utf-8")


def test_the_board_behind_an_earlier_pool_leaves_with_that_pool(kept, monkeypatch):
    """mem-0101: a soccer board of 146 MB stayed up to 15 minutes after its pool had left, and nothing could read it."""
    hit, board = (b"pool",), {"body": b"old", "index": {}}
    monkeypatch.setattr(workspace_api, "_LAG", {"soccer": {"snap": board, "hit": hit, "mark": None, "new_at": None}})
    monkeypatch.setitem(workspace_api._SLIP_POOL, "soccer", hit)
    srv = types.SimpleNamespace(_RESULTS={})
    spent.sweep(srv, 1000.0)
    spent.sweep(srv, 1000.0 + spent.HOLD_S + 1)
    assert "soccer" in workspace_api._LAG                          # its pool is in memory: members still read from it
    workspace_api._SLIP_POOL.pop("soccer")
    spent.sweep(srv, 2000.0)
    assert "soccer" in workspace_api._LAG                          # never at once: a pool may be changing hands
    spent.sweep(srv, 2000.0 + spent.HOLD_S + 1)
    assert "soccer" not in workspace_api._LAG
