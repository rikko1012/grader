"""nowait-1231, when the comparison itself fails (review of Dec 31): one card without an "offer" gave every NBA / NFL reader an error, for as
long as it was in the app's list, and no new board was made. No case here may show a line that left."""
import contextlib
import copy
import math
import threading
import time

import pytest

import board_first as first
import board_handoff as handoff
import board_nowait as nowait
import workspace_api as api
import workspace_listings as lists
import workspace_ready as ready
import workspace_sports as sports
from tests.test_board_nowait_1231 import _carry, _crowd, _row, dump, key, pack, picks, shown
from tests.test_board_nowait_1231 import w as w                # noqa: F401 - the fixture

BAD = {("underdog", "i-bad"): (b'{"sport":"x"}', b"[]", "bad")}


def boom(*a, **kw):
    raise ValueError("nobody thought of it")


def read(w, k, n=3):
    """What the next n readers get: every one a board without `k`, or the honest "ask again"."""
    out = []
    for _ in range(n):
        try:
            got = shown(w.answer())
            assert k not in got
            out.append(got)
        except handoff.NotYet:
            out.append(None)
    return out


def test_one_card_that_cannot_be_read_changes_nothing_for_the_others(w):
    w.answer()
    k = key(w.rows[4])
    w.withdraw(k)
    lists.LIVE[w.sport]["cards"] = dict(BAD)
    got = _crowd(w.answer)
    assert len(got) == 700 and len({id(x) for x, _ in got}) == 1 and k not in shown(got[0][0]) and picks(shown(got[0][0]))
    assert len(w.made) == 1 and nowait.on(w.sport) and nowait.STATS["unreadable"] == 1       # read once, not by every reader


@pytest.mark.parametrize("what", ["card", "group"])
@pytest.mark.parametrize("when", ["before the board", "after it"])
def test_the_line_of_a_card_that_cannot_be_read_is_gone(w, monkeypatch, what, when):
    r = copy.deepcopy(w.rows[4])
    r["offer"].update(line=30.5, offer_id="i-77")
    k, own = key(r), nowait._listed
    good = {"cards": {k: (dump(r), b"[]", "77")}} if what == "card" else {
        "ladder_cards": [k], "ladders": {k[1]: dump([0, 0, 0, 0, r["event"], 0, 0, None, [[k[1], 0, 0, 30.5, 3]]])}}
    bad = {"cards": {k: (b'{"sport":"x"}', b"[]", "77")}} if what == "card" else {"ladder_cards": [k], "ladders": {k[1]: b"[1]"}}

    def publish(more):
        w.listing()
        v = lists.LIVE[w.sport]
        v.update(more, body=dump({"sport": w.sport, "records": [*w.rows, r], "feeds": {}}))
    publish(good if when == "after it" else bad)
    if when == "after it":
        assert k in shown(w.answer())
        publish(bad)
    got = shown(w.answer())
    assert k not in got and len(got) == len(w.rows) and picks(got) and len(w.made) == 1 and nowait.on(w.sport) and nowait._listed is own


@pytest.mark.parametrize("bad", [5, {"start": "x", "o": 7}])
@pytest.mark.parametrize("when", ["before the board", "after it"])
def test_a_primary_row_that_cannot_be_read_is_gone(w, bad, when):
    k, other = key(w.rows[4]), key(w.rows[20])
    if when == "after it":
        w.answer()
        w.primary(2)
    sports._SNAP[w.sport]["index"][k] = bad
    got = shown(w.answer())
    assert k not in got and other in picks(got) and len(w.made) == 1 and nowait.on(w.sport)
    w.withdraw(other)
    assert not {k, other} & set(shown(w.answer())) and len(w.made) == 1


@pytest.mark.parametrize("odd", [{"offer": None}, {"offer": 5}, {"scout": {"std": 7}}, {"market": {"stat": ["x"]}}])
def test_a_printed_row_that_cannot_be_read_is_taken_out(odd):
    at = time.time()
    rows = [_row(i, "sacks", f"P {chr(65 + i)}") for i in range(9)]
    body = dump({"sport": "nfl", "records": [*rows, {**_row(20, "sacks", "Bad One"), **odd}], "feeds": {}})
    b = nowait.Carried("nfl", at, body)
    doc, _, removed, closed = nowait._cut(b, body, at, 45.)
    assert set(shown({"body": doc})) == {key(r) for r in rows} and (removed, closed) == (1, 0) and b.first < at


def test_more_than_a_few_unreadable_rows_is_another_format():
    rows = [_row(i, "sacks", f"P{i}") for i in range(60)]
    for r in rows[:30]:
        r["offer"] = None
    with pytest.raises(ValueError):
        nowait.Carried("nfl", time.time(), dump({"sport": "nfl", "records": rows, "feeds": {}}))


@pytest.mark.parametrize("where", ["_listed", "_took_down", "_down", "_facts", "_compare"])
def test_a_comparison_that_fails_gives_the_board_up_once(w, monkeypatch, where):
    monkeypatch.setattr(handoff, "FIRST_WAIT_S", 3.0)
    w.answer()
    pack(w)
    k, calls = key(w.rows[4]), []

    def fail(*a, **kw):
        calls.append(1)
        boom()
    if where == "_facts":
        w.primary(2)
    monkeypatch.setattr(nowait.Major if where == "_compare" else nowait, where, fail)
    w.withdraw(k)
    old = ready._READY[w.sport]
    got = read(w, k)
    assert got[-1] and picks(got[-1]) and len(w.made) <= 2
    if where != "_down":                                     # that one judges single rows: they are gone, the board stands
        assert old["nowait"].dead and not nowait.on(w.sport)
    n = len(calls)
    for _ in range(5):
        assert ready._why_not(w.srv, w.sport, old, time.time())
    assert len(calls) == n                                   # nobody repeats what failed
    first.get(w.srv, w.sport)
    ready.state(w.srv)
    handoff._answers(w.srv, time.time())
    ready.preview(w.srv, w.sport)


@pytest.mark.parametrize("where", ["_listed", "_took_down", "_down", "_facts"])
def test_old_rules_and_no_board_kept(w, monkeypatch, where):
    """Every read raised at _inline < keep < returning."""
    monkeypatch.setattr(handoff, "FIRST_WAIT_S", 2.0)
    w.answer()
    k = key(w.rows[4])
    w.withdraw(k)
    ready._READY.clear()
    nowait.failed(w.sport)
    monkeypatch.setattr(nowait, where, boom)
    assert read(w, k, 2)[-1]                                 # the list was laid over this very board: the line is not in it
    ready._READY.clear()
    behind = lists.LIVE[w.sport]
    w.primary(2, listing=False)                              # still carries the line, and the app's list is not laid over it yet
    monkeypatch.setattr(lists, "view", lambda *a: None)
    lists.LIVE[w.sport] = behind
    assert read(w, k, 2) == [None, None]


def test_dead_or_too_old_is_told_without_a_comparison(w, monkeypatch):
    w.answer()
    e, looks = ready._READY[w.sport], []
    monkeypatch.setattr(e["nowait"], "look", lambda *a: looks.append(1) or True)
    assert ready._why_not(w.srv, w.sport, dict(e, snap_at=e["snap_at"] - 200), time.time()) == "board too old"
    e["nowait"].dead = "changed during build"
    assert ready._why_not(w.srv, w.sport, e, time.time()) == "changed during build" and not looks
    assert not ready.pack_ok(w.srv, w.sport, {"nowait": (e["nowait"], None)}, time.time())


def test_one_leagues_error_does_not_take_the_other_ones_turn(w, monkeypatch):
    w.answer()
    other, ran, own = "nfl" if w.sport == "nba" else "nba", [], ready._why_not
    monkeypatch.setattr(ready, "_ASKED", {s: time.time() for s in ready.SPORTS})
    ready._READY[w.sport].update(proof_until=time.time() + 1)            # its turn comes first
    monkeypatch.setattr(ready, "_why_not", lambda srv, s, e, now: boom() if s == w.sport else own(srv, s, e, now))
    monkeypatch.setattr(ready, "_run", lambda srv, s, make, token: ran.append(s) or ready._finish(s, token) or True)
    monkeypatch.setattr(ready.membudget, "optional_turn", lambda: contextlib.nullcontext(False))
    assert ready.warm_once(w.srv, w.make) == [other] == ran
    assert ready.state(w.srv)["kept"][w.sport]["servable"].startswith("error")
    assert handoff._answers(w.srv, time.time()) == []


def test_the_all_sports_page_loses_only_the_league_that_fails(w, monkeypatch):
    w.answer()
    pack(w)
    own = first._usable
    now = time.time()
    first._KEPT["nhl"] = {"raw": b'{"sport":"nhl"}', "until": now + 60, "same": 1, "have": 1, "at": now, "snap_at": now}
    monkeypatch.setattr(first, "_usable", lambda srv, s, e, t: s == "nhl" or own(srv, s, e, t))
    monkeypatch.setattr(nowait.Major, "_compare", boom)
    w.withdraw(key(w.rows[4]))
    got, missing = first.get_all(w.srv, ("nhl", w.sport))
    assert got and missing == [w.sport] and w.sport.encode() not in got["raw"] and w.sport not in first._KEPT
    monkeypatch.setattr(first, "_usable", lambda srv, s, e, t: s == "nhl" or boom())
    first._KEPT[w.sport] = dict(first._KEPT["nhl"])
    assert first.get_all(w.srv, ("nhl", w.sport))[1] == [w.sport] and w.sport not in first._KEPT


@pytest.mark.parametrize("where", ["_cut", "_listed", "_took_down", "compress", "Table", "old rules"])
def test_a_carried_board_that_cannot_be_corrected_is_dropped_for_everybody(w, tmp_path, monkeypatch, where):
    w.answer()
    live, snap = _carry(w, tmp_path, monkeypatch)
    sports._SNAP[w.sport], lists.LIVE[w.sport] = snap, live
    w.withdraw(key(w.rows[4]))
    if where == "compress":
        monkeypatch.setattr(w.srv, "compress_br", boom)
    elif where == "old rules":
        nowait.failed(w.sport)
    else:
        monkeypatch.setattr(nowait, where, boom)
    assert [handoff.first(w.sport, None, w.srv) for _ in range(3)] == [None] * 3 and w.sport not in handoff._KEPT


def test_saving_for_the_next_process_never_raises(w, tmp_path, monkeypatch):
    w.answer()
    nowait._GONE[w.sport] = {("prizepicks", "x"): (time.time(), (object(), (True, True)))}
    monkeypatch.setattr(nowait, "odd", boom)
    assert handoff.save(w.srv, tmp_path) == []
    assert nowait.ledger()[0][-1] is None                    # no row read before that time stands


def test_all_waits_of_one_reader_end_together(w, monkeypatch):
    """A copy that takes longer than WAIT_S beside a build that takes longer than the reader has: 6 + 9 s before."""
    monkeypatch.setattr(handoff, "FIRST_WAIT_S", 1.5)
    monkeypatch.setattr(nowait, "WAIT_S", 1.0)
    w.answer()
    k, own, free = key(w.rows[4]), nowait._copy, threading.Event()

    def slow(*a):
        time.sleep(2.2)
        return own(*a)
    monkeypatch.setattr(nowait, "_copy", slow)
    monkeypatch.setattr(ready, "_repair", lambda srv, s, make, why, token: (free.wait(6), ready._finish(s, token)))
    w.withdraw(k)

    def one():
        t = time.monotonic()
        try:
            got = w.answer()
            assert k not in shown(got)
        except handoff.NotYet:
            got = None
        out.append((got is not None, time.monotonic() - t))
    out = []
    threads = [threading.Thread(target=one) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    free.set()
    waited = [s for ok, s in out if not ok]
    assert len(out) == 12 and len(waited) == 11 and max(waited) < 2.1    # the twelfth made the copy himself


def test_a_copy_that_is_ready_when_the_time_is_over_is_sent(w, monkeypatch):
    monkeypatch.setattr(handoff, "FIRST_WAIT_S", 2.0)
    monkeypatch.setattr(nowait, "WAIT_S", .4)
    w.answer()
    k, own, free = key(w.rows[4]), nowait._copy, threading.Event()

    def slow(*a):
        time.sleep(1.0)
        return own(*a)
    monkeypatch.setattr(nowait, "_copy", slow)
    monkeypatch.setattr(ready, "_repair", lambda srv, s, make, why, token: (free.wait(6), ready._finish(s, token)))
    w.withdraw(k)
    threading.Thread(target=w.answer, daemon=True).start()
    time.sleep(.1)
    assert k not in shown(w.answer())
    free.set()


def test_the_time_of_an_inner_wait_never_outlasts_the_outer_one():
    with nowait.within(.05):
        with nowait.within(9):
            assert nowait.time_left(6) < .1
        with nowait.afresh():
            assert nowait.time_left(6) > 5.99
        time.sleep(.2)
        assert nowait.time_left(6) == 0
    assert nowait.time_left(6) > 5.99 and nowait.time_left(math.inf) == math.inf
