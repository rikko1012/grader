"""one-0102: a caller that waited with an older board never has it graded over the newer one: rows, lists and grades are of one publication.
Also the admin page's count of why boards are graded. Made-up players only."""
import json
import threading
import time

import pytest

import grade_every as ge
import workspace_api as api
import workspace_listings as listings
import workspace_newsports as wn
import workspace_sports as sports
from tests.test_generate_waiter_1231 import listing, snap

ON = "SCOUT_ONE_PUBLICATION_0102"


class Turn:
    """A lock that lets something happen while the caller waits for it."""

    def __init__(self, *meanwhile):
        self.lock, self.meanwhile = threading.Lock(), list(meanwhile)

    def __enter__(self):
        if self.meanwhile:
            self.meanwhile.pop(0)()
        return self.lock.__enter__()

    def __exit__(self, *a):
        return self.lock.__exit__(*a)

    def locked(self):
        return self.lock.locked()


@pytest.fixture
def clean(monkeypatch, tmp_path):
    for k in ("SCOUT_GRADE_EVERY", "SCOUT_EVERY_TRACK", "SCOUT_GEN_ALL_SPORTS", "SCOUT_GEN_BOARD_LETTERS", "SCOUT_PERIOD_LISTINGS"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    for module, name in ((api, "_SLIP_POOL"), (api, "_SLIP_RESERVE"), (api, "_LAG"), (ge, "_OUT"), (ge, "_LOCKS"), (ge, "WORK"), (sports, "_SNAP"),
                         (listings, "LIVE"), (wn, "_SNAP")):
        monkeypatch.setattr(module, name, {})
    monkeypatch.setattr(api, "LAG_STATS", dict(api.LAG_STATS, made=0, renewed=0))
    monkeypatch.setattr("self_audit.holds_of", lambda s: {})
    monkeypatch.setattr("gen_sports.laid_over", lambda srv, s, board: listings.LIVE.get(s))
    graded, real = [], ge._make_now

    def make(key, body, *a):
        if key[1] is None:
            graded.append(body)
        return real(key, body, *a)
    monkeypatch.setattr(ge, "_make_now", make)
    return graded


def publish(board, lists=None):
    def go():
        sports._SNAP["nba"], listings.LIVE["nba"] = board, lists or listing(board)
    return go


def pool():
    cut = {}
    legs, _ = api._slip_pool(None, "nba", None, {}, {}, cut)
    return legs, cut["nba"]


@pytest.mark.parametrize("where", ["pool", "grader"])
def test_a_pool_that_waited_is_made_from_the_newest_board(clean, monkeypatch, where):
    old, new = snap("nba", 1), snap("nba", 2)
    publish(old)()
    turn = Turn(publish(new))
    monkeypatch.setitem(*((api._SLIP_LOCKS, "nba") if where == "pool" else (ge._LOCKS, ("nba", None))), turn)
    legs, cut = pool()
    assert legs and all(l["row_id"].startswith("k2-") for l in legs) and cut["gen"] == 2
    kept, grades = api._SLIP_POOL["nba"], ge._OUT["nba", None]
    assert clean == [new["body"]] and grades["src"] is new["body"] and kept[0] is new["body"] and kept[5] is new["index"] and kept[6] == grades["id"]
    assert api._pool_matches(kept, new, "nba") and api.LAG_STATS["renewed"] == 1
    pool()
    assert len(clean) == 1, "the next reader finds all of it made"


def test_newer_lists_under_the_same_board_count_too(clean, monkeypatch):
    board = snap("nba", 1)
    publish(board)()
    newer = dict(listing(board), body=board["body"][:-1] + b',"listed":1}')
    monkeypatch.setitem(api._SLIP_LOCKS, "nba", Turn(publish(board, newer)))
    pool()
    assert clean == [newer["body"]] and api._SLIP_POOL["nba"][6] == ge.mark("nba")


def test_lists_that_ended_while_waiting_are_not_graded(clean, monkeypatch):
    board = snap("nba", 1)
    publish(board)()
    monkeypatch.setitem(api._SLIP_LOCKS, "nba", Turn(lambda: listings.LIVE.update(nba=None)))
    monkeypatch.setitem(listings.LIVE, "nba", dict(listing(board), body=board["body"][:-1] + b',"listed":1}'))
    pool()
    assert clean == [board["body"]]                                                 # the last listed line left: the board's own bytes again


def test_switched_off_the_older_board_is_graded_as_before(clean, monkeypatch):
    monkeypatch.setenv(ON, "0")
    old, new = snap("nba", 1), snap("nba", 2)
    publish(old)()
    monkeypatch.setitem(api._SLIP_LOCKS, "nba", Turn(lambda: (publish(new)(), ge.board_body("nba", new["body"], wait=True))))
    legs, cut = pool()
    assert all(l["row_id"].startswith("k1-") for l in legs) and cut["gen"] == 1
    ge.board_body("nba", new["body"], wait=True)
    assert clean == [new["body"], old["body"], new["body"]]                         # 3 grades for 2 boards: the fault
    assert {w: n for w, (n, _) in ge.WORK["nba"].items()} == {"first": 1, "older board": 1, "new bytes": 1}


def test_a_board_that_never_stands_still_is_answered_all_the_same(clean, monkeypatch):
    boards = [snap("nba", i) for i in range(1, 9)]
    publish(boards[0])()
    monkeypatch.setitem(api._SLIP_LOCKS, "nba", Turn(*[publish(b) for b in boards[1:]]))
    legs, cut = pool()
    assert legs and len(clean) == 1 and cut["gen"] == api.ONE_TRIES and all(l["row_id"].startswith(f"k{cut['gen']}-") for l in legs)


def test_a_pinned_view_keeps_the_board_it_was_asked_for(clean):
    old, new = snap("nba", 1), snap("nba", 2)
    publish(new)()
    cut = {}
    legs, _ = api._slip_pool(None, "nba", None, {}, {}, cut, view_cuts={"nba": old})
    assert cut["nba"]["gen"] == 1 and all(l["row_id"].startswith("k1-") for l in legs)


@pytest.mark.parametrize("on, want", [("1", 2), ("0", 1)])
def test_a_board_handed_to_the_background_thread_is_dropped_for_a_newer_one(clean, monkeypatch, on, want):
    monkeypatch.setenv(ON, on)
    old, new = snap("nba", 1), snap("nba", 2)
    made = []
    monkeypatch.setattr(api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(api, "_sport_snap", lambda srv, s: sports._SNAP[s])
    monkeypatch.setattr(api, "_slip_pool_of", lambda board, *a, **k: made.append(board["gen"]))
    publish(new)()
    with api._LAG_LOCK:
        api._LAG_FLIGHT["nba"], api._LAG_HAND["nba"] = threading.Event(), old
        api._LAG_DUE.append("nba")
    api._lag_run(None)
    assert made == [want] and not api._LAG_FLIGHT and api.LAG_STATS["renewed"] == (on == "1")


def college(n):
    return {"body": json.dumps({"sport": "cfb", "records": [], "n": n}).encode(), "index": {}, "at": time.time(), "feeds": {}}


@pytest.mark.parametrize("on, want", [("1", ["new"]), ("0", ["new", "old", "new"])])
def test_a_leagues_ready_board_is_the_newest_one(clean, monkeypatch, on, want):
    monkeypatch.setenv(ON, on)
    old, new = college(1), college(2)
    wn._SNAP["cfb"] = old
    monkeypatch.setattr(api, "_league_snapshot", lambda srv, s: wn._SNAP[s])
    monkeypatch.setattr(api, "_with_comparison", lambda s, board, body, ahead=0.: body)

    def meanwhile():                                                                # another reader has the next board graded first
        wn._SNAP["cfb"] = new
        ge._LOCKS.pop(("cfb", None))
        ge.board_body("cfb", new["body"], wait=True)
    monkeypatch.setitem(ge._LOCKS, ("cfb", None), Turn(meanwhile))
    body, board = api._ready_board(None, "cfb")
    assert board is (new if on == "1" else old) and json.loads(body)["n"] == (2 if on == "1" else 1)
    ge.board_body("cfb", new["body"], wait=True)
    assert [{old["body"]: "old", new["body"]: "new"}[b] for b in clean] == want
    assert ge.WORK["cfb"].get("replaced while waiting, not made", [0])[0] == (on == "1") == ("older board" not in ge.WORK["cfb"])


def test_no_published_board_says_nothing(clean):
    board = snap("nba", 1)
    assert not api._replaced("nba", board, rows=True, laid=None)
    sports._SNAP["nba"] = {"body": None}
    assert not api._replaced("nba", board, rows=True, laid=listing(board))
    sports._SNAP["nba"] = board
    assert not api._replaced("nba", dict(board), rows=True, laid=None) and not api._replaced("nba", board, laid=listing(board))
    listings.LIVE["nba"] = dict(listing(board), body=b"{}", stop=time.time() - 1)
    assert not api._replaced("nba", board, laid=None) and api._replaced("nba", board, laid=listing(board))


def test_causes_are_named(clean, monkeypatch):
    body = college(1)["body"]
    ge.board_body("cfb", body, wait=True)
    hit = ge._OUT["cfb", None]
    assert ge._cause(("cfb", None), body) == "source or switch"
    hit["funding"] = {"donor_until": time.time() - 1}
    assert ge._cause(("cfb", None), body) == "clock ended"
    hit["listing_panel"] = "another"
    assert ge._cause(("cfb", None), body) == "price panel"
    hit.update(failures=1, retry_at=time.monotonic())
    assert ge._cause(("cfb", None), body) == "after an error"
    assert ge._cause(("cfb", "+"), body) == "price rows only" and ge._cause(("cfb", "sleeper"), body) == "app tab"
    assert ge.state()["work"]["cfb"]["first"]["n"] == 1
    monkeypatch.setattr(ge, "_cause", lambda *a: 1 / 0)
    assert ge.board_body("cfb", college(2)["body"], wait=True) and ge.WORK["cfb"]["not known"][0] == 1


def test_the_background_thread_makes_the_newest_board_and_leaves_the_published_one_alone(clean, monkeypatch):
    old, new = snap("nba", 1), snap("nba", 2)
    publish(old)()
    whole = dict(old), dict(new)
    monkeypatch.setattr(api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(api, "_sport_snap", lambda srv, s: sports._SNAP[s])
    monkeypatch.setitem(api._SLIP_LOCKS, "nba", Turn(publish(new)))
    with api._LAG_LOCK:
        api._LAG_FLIGHT["nba"] = threading.Event()
        api._LAG_DUE.append("nba")
    api._lag_run(None)
    assert clean == [new["body"]] and api._SLIP_POOL["nba"][5] is new["index"] and api.LAG_STATS["made"] == api.LAG_STATS["renewed"] == 1
    assert (old, new) == whole, "the published boards themselves are never written into"
    pool()
    assert len(clean) == 1 and api.LAG_STATS["renewed"] == 1, "nothing was replaced: nothing is taken up again"
