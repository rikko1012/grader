"""keep-0101: a busy sports service never takes the letters off a soccer or tennis board; prices, kickoffs and withdrawals stay hard stops."""
from copy import deepcopy
import json

import pytest
import workspace_expansion as web
from tests.test_expansion_recovery_1228 import NOW, _offer, _Srv, at, recovery  # noqa: F401


@pytest.fixture
def board(recovery, monkeypatch):  # noqa: F811
    _, doc, offer, facts = recovery
    monkeypatch.delenv("SCOUT_EXP_KEEP_0101", raising=False)
    clock, calls, busy = [NOW], [], [False]
    monkeypatch.setattr(web.time, "time", lambda: clock[0])
    monkeypatch.setattr(web.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))

    def read(srv, path, query, **kw):
        calls.append("full" if "research" in query else "prices")
        if "research" in query and (busy[0] is True or (busy[0] and busy.append(0) is None and busy.__setitem__(0, False) is None)):
            raise web.remote.Down(path + " 503")
        return deepcopy(doc), None
    monkeypatch.setattr(web.remote, "call", read)

    def run(seconds, down=False, reread=True):
        clock[0], busy[0] = NOW + seconds, down
        if reread:
            offer["observed_at"] = doc["sources"]["prizepicks"]["checked_at"] = at(seconds)
        calls.clear()
        return web._build(_Srv(), "soccer") and web._SNAP["soccer"]
    return run, doc, offer, calls


def rows(snap):
    return json.loads(snap["body"])["records"]


def test_busy_service_keeps_the_same_rows(board):
    run, *_ = board
    full = run(0)
    assert len(full["index"]) == 1 and not rows(full)[0].get("inventory_only")
    for s in (30, 60, 140):
        snap = run(s, down=True)
        assert rows(snap) == rows(full) and snap["index"].keys() == full["index"].keys() and snap["props"] == full["props"]
        assert snap["quote_only"] and snap["price_due"] <= full["price_due"]
        assert not snap["pending"]


def test_it_ends_after_the_limit_and_a_second_busy_answer_does_not_renew_it(board):
    run, *_ = board
    run(0)
    run(140, down=True)
    snap = run(web.KEEP_S + 1, down=True)
    assert not snap["index"] and rows(snap)[0]["inventory_only"]


def test_it_never_outlives_the_price_the_row_was_graded_on(board):
    run, doc, offer, _ = board
    offer["observed_at"] = at(-250)
    full = run(0, reread=False)
    assert full["price_due"] == NOW + 50
    assert run(40, down=True)["index"]
    assert not run(51, down=True)["index"]


@pytest.mark.parametrize("change", [dict(line=3.5), dict(revision="new"), dict(sides={"over": {"multiplier": 1.2}, "under": None}),
                                    dict(start=at(2400))])
def test_a_changed_line_is_not_kept(board, change):
    run, doc, offer, _ = board
    run(0)
    offer.update(change)
    assert not run(30, down=True)["index"]


def test_a_withdrawn_line_leaves_at_once_and_a_new_one_shows_its_price(board):
    run, doc, offer, _ = board
    run(0)
    new = dict(offer, offer_id="999", revision="r9")
    doc["offers"] = [new]
    snap = run(30, down=True)
    assert not snap["index"] and [r["offer"]["revision"] for r in rows(snap)] == ["r9"]


def test_a_started_match_is_not_kept(board):
    run, doc, offer, _ = board
    facts = next(iter(doc["research"].values()))
    facts["event"]["start"] = at(20)
    run(0)
    assert not run(25, down=True)["index"]


def test_the_first_board_asks_once_more_for_the_full_document(board):
    run, _, _, calls = board
    snap = run(0, down="once")
    assert calls == ["full", "full"] and snap["index"] and not snap.get("quote_only")
    web._SNAP.clear()
    snap = run(5, down=True)
    assert calls == ["full", "full", "prices"] and snap["quote_only"] and not snap["index"]


def test_switch_off_is_as_before(board, monkeypatch):
    run, _, _, calls = board
    monkeypatch.setenv("SCOUT_EXP_KEEP_0101", "0")
    run(0)
    assert not run(30, down=True)["index"] and calls == ["full", "prices"]
