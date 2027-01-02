"""The ready-slip scan makes only what it uses: whole rows of the legs that beat an entry, Auto-build legs of the offers that do, and
after a first change only what changed (2027-01-02)."""
import json
import time

import pytest

import gen_sports as gs
import grade_every as ge
import workspace_api as wapi
import workspace_auto as auto
import workspace_ev as we
from tests.test_auto_one_read_0102 import KEY, NBA, board, moved  # noqa: F401
from tests.test_auto_slips_cost import _nba_board, clean  # noqa: F401


def switch(monkeypatch, on):
    for name in ("FEW_ROWS", "OWN_POOL", "KEEP_READING"):
        monkeypatch.setenv(f"SCOUT_EV_{name}_0102", "1" if on else "0")


def frozen(monkeypatch):
    at = [time.time()]
    monkeypatch.setattr(we.time, "time", lambda: at[0])
    return at


def text(x):
    return json.dumps(x, sort_keys=True, default=str)


def sheet(server, e):
    return we.build(server, we.params({"app": e["app"], "entry": e["entry"], "n": str(e["n"])}, ()), NBA)


def read_by_the_scan(d):
    return text({"rows": [r for r in d["rows"] if (r.get("ev") or 0) > 0], **{k: d[k] for k in ("rows_total", "eligibility", "options", "as_of", "plays")}})


@pytest.mark.parametrize("stale", [0, 4])
def test_the_whole_answer_is_the_same_and_few_rows_are_made(board, monkeypatch, stale):
    server, _ = board
    _nba_board(monkeypatch, stale_share=stale)
    frozen(monkeypatch)
    made, real = [], we._source
    monkeypatch.setattr(we, "_source", lambda *a: made.append(1) or real(*a))
    parts, rows = {}, {}
    for on in (False, True):
        switch(monkeypatch, on)
        wapi._SLIP_POOL.clear()
        made.clear()
        parts[on] = auto.ev_part(server, NBA)
        rows[on] = len(made)
    assert text(parts[True]) == text(parts[False]) and any(e["slips"] for e in parts[True]["entries"])
    assert 0 < rows[True] < rows[False]


def test_every_entry_reads_the_same_sheet_at_every_moment_a_leg_ends(board, monkeypatch):
    server, _ = board
    at = frozen(monkeypatch)
    began = at[0]
    with we.pinned():
        sheet(server, auto._ev_entries()[0])
        limit = max(we.price_limits().values())
        monkeypatch.setattr(we, "price_limits", lambda: {"sportsbook": 90, "exchange": 90})      # the prices are 60 s old: they end after 30
        seen = set()
        for step in [x / 4 for x in range(100, 126)]:
            at[0] = began + step
            for e in auto._ev_entries()[::3]:
                switch(monkeypatch, False)
                old = sheet(server, e)
                switch(monkeypatch, True)
                for k, v in we._PINNED.by.items():
                    if k[0] == "rows":
                        v.pop("cheap", None)                     # worked out under the shorter limit of this test
                assert read_by_the_scan(sheet(server, e)) == read_by_the_scan(old)
                seen.add(old["rows_total"])
    assert limit > 90 and 0 in seen and len(seen) > 1


def test_a_line_listed_twice_keeps_both_rows(board, monkeypatch):
    """The slip builder refuses a line whose two rows disagree, also when only one of them beats the entry."""
    legs = [{"key": "nba|prizepicks|1", "side": "over", "sport": "nba", "event": "e", "multiplier": m} for m in (1, None)]
    f = {"p": .6, "sources": []}
    priced = {(l["key"], l["side"]): (f, None) for l in legs}
    keep, n = we._beating({"legs": legs}, priced, 0, {}, 1, 0, lambda m: .5 if m else .9)
    assert [i for i, _ in keep] == [1, 2] and n["nba"] == {"legs": 2, "games": 1}


def test_the_scan_takes_the_whole_pool_unless_told_otherwise(monkeypatch):
    monkeypatch.delenv("SCOUT_EV_OWN_POOL_0102", raising=False)
    with we.pinned():
        assert not we.own_pool()
        monkeypatch.setenv("SCOUT_EV_OWN_POOL_0102", "1")
        assert we.own_pool()
    assert not we.own_pool()


def test_the_scan_makes_its_own_legs_and_keeps_no_pool_for_nobody(board, monkeypatch):
    monkeypatch.setenv("SCOUT_EV_OWN_POOL_0102", "1")
    server, _ = board
    made, real = [], ge.for_slips
    monkeypatch.setattr(ge, "for_slips", lambda sport, recs: made.append(len(recs)) or real(sport, recs))
    monkeypatch.setattr(wapi, "_LAG_WANT", {})
    auto.ev_part(server, NBA)
    assert "nba" not in wapi._SLIP_POOL and not wapi._LAG_WANT
    made.clear()
    snap = wapi._sport_snap(server, "nba")
    whole = wapi._slip_pool(server, "nba", wapi._slip_table(server))[0]
    want = {(l["book"], l["row_id"]) for l in whole[::3]}
    few, stamp = wapi._scan_pool(server, "nba", {"nba": want})
    assert stamp is None and few == whole                            # a current pool is read, not made again
    wapi._SLIP_POOL.clear()
    few, stamp = wapi._scan_pool(server, "nba", {"nba": want})
    drop = lambda l: {k: v for k, v in l.items() if k != "rank"}     # noqa: E731
    assert stamp and [drop(l) for l in few] == [drop(l) for l in whole if (l["book"], l["row_id"]) in want] and len(few) < len(whole)
    assert snap is wapi._sport_snap(server, "nba")


def test_a_change_during_the_first_entry_reads_only_what_changed(board, monkeypatch):
    monkeypatch.setenv("SCOUT_EV_OWN_POOL_0102", "1")
    server, n = board
    pools, real = [], wapi._scan_pool
    monkeypatch.setattr(wapi, "_scan_pool", lambda *a: pools.append(1) or real(*a))
    monkeypatch.setattr(wapi, "scan_pool_same", lambda sport, stamp: True)
    auto.ev_part(server, NBA, first_changed=lambda: "grades")
    assert n["price"] == 1 and len(pools) == 1                       # the scan's own first grading moved the number: nothing to read again
    monkeypatch.setattr(wapi, "scan_pool_same", lambda sport, stamp: False)
    auto.ev_part(server, NBA, first_changed=lambda: "grades")
    assert n["price"] == 2 and len(pools) == 3                       # graded again since: its legs are made again, the prices stay
    monkeypatch.setattr(wapi, "scan_pool_same", lambda sport, stamp: True)
    auto.ev_part(server, NBA, first_changed=lambda: True)
    assert n["price"] == 4 and len(pools) == 5                       # anything else: all of it
    monkeypatch.setenv("SCOUT_EV_KEEP_READING_0102", "0")
    auto.ev_part(server, NBA, first_changed=lambda: "grades")
    assert n["price"] == 6


def test_only_the_number_of_the_grades_keeps_a_reading():
    was = (None, (), (("nba", None),), (), (True, (("nba", 11, False, 1), ("nfl", 12, False, 1))))
    by = lambda *b: was[:-1] + ((True, b),)                           # noqa: E731
    assert auto._only_grades(was, by(("nba", 11, False, 2), ("nfl", 12, False, None)))
    for other in (by(("nba", 13, False, 1), ("nfl", 12, False, 1)),                   # another index of the same board: a starter withdrawn
                  by(("nba", 11, True, 2), ("nfl", 12, False, 1)), by(("nba", 11, False, 2)),
                  was[:-1] + ((False, was[-1][1]),), (1,) + was[1:], was[:2] + ((("nba", 5),),) + was[3:], was[:3] + (("x",),) + was[4:], 7):
        assert not auto._only_grades(was, other)


@pytest.mark.parametrize("how", ["closed", "revision", "price", "withdrawn"])
def test_a_board_that_changes_during_the_first_entry_is_read_again(board, monkeypatch, how):
    server, _ = board
    whole = auto.ev_part(server, NBA)
    gone = sorted((l["book"], l["row_id"]) for e in whole["entries"] for s in e["slips"] for l in s["legs"])[0]

    def changed():
        moved(monkeypatch, gone, how)
        return True
    got = auto.ev_part(server, NBA, first_changed=changed)
    frozen(monkeypatch)
    want = auto.ev_part(server, NBA)
    plain = lambda p: [[[(l["row_id"], l["side"], l["line"], l["ev"]) for l in s["legs"]] for s in e["slips"]] for e in p["entries"]]      # noqa: E731
    assert plain(got) == plain(want)
    if how != "revision":
        assert gone not in {(l["book"], l["row_id"]) for e in got["entries"] for s in e["slips"] for l in s["legs"]}


def test_few_rows_read_like_the_whole_slate(monkeypatch):
    """Rows of the same prop by key, id or name come along; a player of the same name elsewhere still blocks the name."""
    recs = [{"id": i, "market": {"stat": st, "period": "full_game"}, "player": {"id": pid, "key": None, "name": name}, "offer": {}}
            for i, (st, pid, name) in enumerate([("pts", "1", "Ann Lee"), ("pts", None, "Ann Lee"), ("reb", "1", "Ann Lee"), ("pts", "2", "Bo Ray")])]
    monkeypatch.setattr(ge, "enabled", lambda: True)
    monkeypatch.setattr(ge, "one_on", lambda: True)
    monkeypatch.setattr(ge, "_slip_bindings", lambda rows: len(rows))
    monkeypatch.setattr(ge, "_joined_views", lambda sport, rows, bound, targets: (rows, bound, targets))
    made = []
    rows, bound, got = ge.for_few("nba", recs, [0], lambda i: made.append(i) or dict(recs[i]))
    assert [r["id"] for r in rows] == [0, 1] and bound == 4 and got[0] is rows[0] and made == [0, 1]


def test_the_proof_is_asked_once_a_pass_and_again_when_it_moved(monkeypatch):
    marks = iter([5, 5, 5, 6])
    monkeypatch.setattr(ge, "mark", lambda sport: next(marks))
    asked = []
    work = lambda proven: asked.append(proven) or proven              # noqa: E731
    assert gs.one_proof("nfl", work) == 5 and asked == [5]
    assert gs.one_proof("nfl", work) is None and asked == [5, 5, None]                   # the grades moved meanwhile: row by row
    monkeypatch.setenv("SCOUT_POOL_ONE_PROOF_0102", "0")
    assert gs.one_proof("nfl", work) is None and asked[-1] is None


def test_a_line_whose_own_clock_ended_is_not_read_under_a_known_proof(monkeypatch):
    now = time.time()
    hit = {"id": 7, "listing_panel": "x", "rows": {("prizepicks", "1"): ("A", .6, "over"), ("prizepicks", "2"): ("B", .6, "over")},
           "funding": {"donor_until": now + 60, "pair_clocks": {("prizepicks", "2"): now - 1}}}
    monkeypatch.setattr(ge, "enabled", lambda: True)
    monkeypatch.setitem(ge._OUT, ("nfl", None), hit)
    monkeypatch.setattr(ge, "_proof_fresh", lambda h: False)
    assert ge.shown_row("nfl", "prizepicks", "1", 7)[0] == "A" and ge.shown_row("nfl", "prizepicks", "2", 7) is None
    assert ge.shown_row("nfl", "prizepicks", "1", 6) is None and ge.shown_row("nfl", "prizepicks", "1") is None


def test_a_reading_is_kept_only_while_its_prices_are_young(monkeypatch):
    """A cold board can take a minute to grade. Prices read before that are too old for a slip, so they are read again."""
    at = frozen(monkeypatch)
    for age, kept in ((0, True), (14, True), (16, False), (-5, False)):
        pin = {("nba", "x"): ([1], {}, at[0] - age), ("offers", "nba"): 1}
        monkeypatch.setattr(we._PINNED, "by", pin, raising=False)
        we._forget(only_grades=True)
        assert (("nba", "x") in pin) == kept, age
        we._forget()
        assert not pin


def test_the_scan_takes_the_newer_board_when_one_came_while_it_waited(board, monkeypatch):
    server, _ = board
    calls, real = [], wapi._board_mark

    def mark(srv, sport, snap, laid, still=None):
        calls.append(still is not None)
        if len(calls) == 1:
            raise wapi.Replaced
        return real(srv, sport, snap, laid, still)
    monkeypatch.setattr(wapi, "_board_mark", mark)
    monkeypatch.setattr(wapi.gen_sports, "board_on", lambda: True)
    want = {(l["book"], l["row_id"]) for l in wapi._slip_pool(server, "nba", wapi._slip_table(server))[0][::3]}
    wapi._SLIP_POOL.clear()
    calls.clear()
    few, stamp = wapi._scan_pool(server, "nba", {"nba": want})
    assert few and stamp and calls[:2] == [True, True]
