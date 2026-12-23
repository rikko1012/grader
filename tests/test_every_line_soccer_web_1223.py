"""every-line-1223, web side of soccer: goblins and demons are board rows with a side, a grade and a stake; the other rows do not change."""
import json
import threading
import time
from datetime import datetime, timezone

import pytest

import grade_every
import workspace_alternates as wa
import workspace_expansion as we
from tests.test_soccer_collapse_watch_1201 import Srv, doc, feed, offer, research  # noqa: F401


@pytest.fixture
def board(feed, monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    grade_every.reset()

    def run(d):
        feed["doc"] = d
        assert we._build(Srv(), "soccer")[0] == 200
        return {r["offer"]["offer_id"]: r for r in json.loads(grade_every.board_body("soccer", we._SNAP["soccer"]["body"]))["records"]}
    yield run
    grade_every.reset()


def alts(d, *props):
    """props: (offer, [(id, line, variant)])"""
    d["alternates"] = {"at": d["offers"][0]["observed_at"], "lines": sum(len(x) for _, x in props), "props": [
        {"o": {k: v for k, v in o.items() if k not in ("sport", "platform", "offer_id", "line", "variant", "sides", "revision", "observed_at")},
         "l": [[i, line, kind, 3 if kind == "standard" else 1, "r" * 16] for i, line, kind in lines]} for o, lines in props]}
    return d


def test_every_line_is_a_row_with_a_side_a_grade_and_a_stake_and_no_other_row_moves(board):
    d = doc(3); before = board(d)
    same = d["offers"][0]
    other = dict(same, stat="tackles", label="Tackles")                                       # his other lines are linked: the same card
    new = dict(same, player_id="p9", player="New Man", stat="pp_12", label="Throw Ins")       # nobody we know: the app's words
    got = board(alts(d, (same, [("g", .5, "goblin"), ("d", 6.5, "demon")]), (other, [("t", 2.5, "demon")]), (new, [("n", 1.5, "standard")])))
    assert len(got) == len(before) + 4 and all(got[k] == r for k, r in before.items())
    g, dm, t, n = (got[wa.soccer_id(x)] for x in "gdtn")
    base = got[wa.soccer_id("o0")]
    for r in (g, dm, t):
        assert (r["event"]["id"], r["player"]["key"]) == (base["event"]["id"], base["player"]["key"])
        assert r["scout"]["side"] == "over" and not r["offer"]["under"]["offered"]
    for r in (g, dm, t, n):
        assert r["scout"]["grade"] and r["scout"]["units"] and r["slip_ok"] is False
    assert dm["scout"]["grade"] == "D" and dm["scout"]["units"] == .1 and g["scout"]["p_side"] > dm["scout"]["p_side"]
    assert g["history"]["l10"]["n"] == 10 and g["history"]["l10"]["over"] > dm["history"]["l10"]["over"] == 0
    assert t["history"]["l10"] is None and n["market"]["stat_label"] == "Throw Ins"           # nothing saved: never a false zero
    cover = json.loads(we._SNAP["soccer"]["body"])["coverage"]
    assert cover["alternates"] == 4 and cover["with_history"] == 3 and cover["pending_history"] == 0


def test_the_card_of_each_line_opens_with_all_of_the_props_lines(board):
    d = doc(2)
    board(alts(d, (d["offers"][0], [("g", .5, "goblin"), ("d", 6.5, "demon")])))
    for i, line in (("o0", 1.5), ("g", .5), ("d", 6.5)):
        st, card = we.line_doc(Srv(), "soccer", "prizepicks", wa.soccer_id(i))
        assert st == 200 and card["record"]["offer"]["line"] == line and len(card["history"]["series"]) == 10
        assert {b["line"]: b["line_type"] for b in card["books"]} == {.5: "goblin", 1.5: "standard", 6.5: "demon"}


def test_a_goblin_is_never_a_slip_leg(board):
    d = doc(2)
    rows = board(alts(d, (d["offers"][0], [("g", .5, "goblin")])))
    r = rows[wa.soccer_id("g")]
    leg = {"book": "prizepicks", "row_id": r["offer"]["offer_id"], "rev": r["offer"]["revision"], "line": .5, "side": "over"}
    out = we.check_leg(Srv(), leg, "soccer", datetime.now(timezone.utc))
    assert not out["ok"] and out["problems"]


def test_old_started_and_malformed_lists_add_nothing(board, monkeypatch):
    d = doc(2); lines = (d["offers"][0], [("g", .5, "goblin")])
    assert len(board(alts(d, lines))) == 3
    d["alternates"]["at"] = "2026-01-01T00:00:00+00:00"
    assert len(board(d)) == 2
    assert len(board(alts(d, (dict(d["offers"][0], start="2026-01-01T00:00:00+00:00"), [("g", .5, "goblin")])))) == 2
    d["alternates"]["props"] = [None, {"o": {}}, {"o": d["offers"][0], "l": [None, ["x", "y", "demon", 1, "r"], ["x", 1.5, "boost", 1, "r"]]}]
    assert len(board(d)) == 2
    monkeypatch.setenv("SCOUT_PP_ALL_LINES_SOCCER", "0")
    assert len(board(alts(d, lines))) == 2


def test_an_unchanged_answer_keeps_the_built_board_and_a_changed_one_does_not(board):
    d = alts(doc(2), (offer(0, datetime.now(timezone.utc)), [("g", .5, "goblin")]))
    d["stamp"] = "a" * 24
    board(d); first = we._SNAP["soccer"]
    we._build(Srv(), "soccer")
    assert we._SNAP["soccer"] is first
    d["stamp"] = "b" * 24; we._build(Srv(), "soccer")
    second = we._SNAP["soccer"]
    assert second is not first
    second["next_end"] = time.time() - 1; we._build(Srv(), "soccer")
    third = we._SNAP["soccer"]
    assert third is not second
    third["made"] -= we.REUSE_S; we._build(Srv(), "soccer")
    assert we._SNAP["soccer"] is not third


def test_seven_hundred_cards_at_once_read_the_right_line(board):
    d = doc(20)
    board(alts(d, *[(o, [(f"g{i}", .5, "goblin"), (f"d{i}", 6.5 + i, "demon")]) for i, o in enumerate(d["offers"])]))
    wrong = []

    def read(n):
        for k in range(12):
            i = (n + k) % 20
            st, card = we.line_doc(Srv(), "soccer", "prizepicks", wa.soccer_id(f"d{i}"))
            if st != 200 or card["record"]["offer"]["line"] != 6.5 + i or card["record"]["player"]["name"] != f"Player {i}":
                wrong.append((n, k))
    ts = [threading.Thread(target=read, args=(n,)) for n in range(60)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert not wrong


def test_goblins_never_reach_the_slip_pool_the_pick_of_the_day_the_bell_or_the_stored_alerts(board, monkeypatch):
    import bell_feed
    import potd
    import self_audit
    import workspace_alerts
    import workspace_api as api
    d = doc(3); d["stamp"] = "s" * 24
    board(d)
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setattr(we, "snapshot", lambda srv, sport: we._SNAP.get(sport) if sport == "soccer" else None)
    monkeypatch.setattr(api, "SPORTS", ("soccer",))

    def readers():
        snap = we._SNAP["soccer"]
        api._SLIP_POOL.clear()
        pool = {}
        api._slip_pool_of(snap, "soccer", None, pool)
        return (pool, [k for k, _ in potd.board(Srv(), "soccer")[1]], sorted(bell_feed.Rows(snap["index"], "prizepicks", None).keys()),
                [r["offer"]["offer_id"] for r in self_audit.records_of("soccer", snap)], workspace_alerts.live_rows(Srv()))
    before = readers()
    assert len(before[4]) == 3
    d = doc(3)
    board(alts(d, *[(o, [(f"g{i}", .5, "goblin"), (f"d{i}", 6.5, "demon")]) for i, o in enumerate(d["offers"])]))
    assert len(we._SNAP["soccer"]["index"]) == 9
    after = readers()
    assert after[:4] == before[:4]
    assert [r["offer"]["offer_id"] for r in after[4]] == [r["offer"]["offer_id"] for r in before[4]]
