"""A retained full board must not reopen a price the app has explicitly removed."""
import json

import pytest

import card_ready as ready
import grade_every as grades
import workspace_api as api
import workspace_listings as lists
import workspace_sports as sports
from history_point import ladders
from tests.test_current_player_grades_1229 import _expired, _get
from tests.test_current_sports_card_1228 import publish
from tests.test_member_inventory_1213 import Response


def _refresh(monkeypatch, p):
    monkeypatch.setattr(sports, "snapshot", lambda *a: p.snap)
    monkeypatch.setattr(lists, "view", lambda *a: lists.LIVE[p.lg])


def _deny_wait(*a, **kw):
    pytest.fail("tried to grade a withdrawn offer")


def _quote(p, app, name):
    rec = json.loads(p.x["rec"])
    rid = lists._base_id(app, name)
    rec["offer"].update(platform=app, offer_id=rid, seen_at=lists._iso(p.now - 535))
    key = app, rid
    p.snap["index"][key] = dict(p.x, rid=rid, p=app, rec=lists._dump(rec))
    return key


def _row(p, name):
    return [name, p.now + 3600, "g", "p", "Test Player", "POR", "DEN", "G", p.x["st"], "Points",
            p.x["scope"], p.x["l"], True, True, 0]


def _merge(p, at, rows):
    src = {"books": [dict(v=1, league=p.lg, at=at, rows=rows, book=p.book)]}
    lists.LIVE[p.lg] = lists.build(p.lg, p.snap, src, p.now)
    return lists.LIVE[p.lg]


@pytest.mark.parametrize("sport,app", [("nba", "prizepicks"), ("nfl", "underdog")])
def test_two_full_reads_remove_the_exact_primary_without_waiting(monkeypatch, sport, app):
    p = _expired(monkeypatch, sport, app)
    _refresh(monkeypatch, p)
    monkeypatch.setenv("SCOUT_LISTED_PULLED", "1")
    for name in ("offer1", "offer2", "offer3"):
        _quote(p, app, name)
    p.snap["body"] = b'{"records":[' + b",".join(x["rec"] for x in p.snap["index"].values()) + b"]}"
    kept = [_row(p, name) for name in ("offer2", "offer3")]
    first = _merge(p, p.now - 190, kept)
    assert p.key in first["missing"] and not first["omit"]
    assert not _merge(p, p.now - 101, kept)["omit"]         # 89 seconds
    assert not _merge(p, p.now - 70, kept[:1])["omit"]      # too little coverage
    assert _get(p)[0] == 200
    latest = _merge(p, p.now - 58, kept)
    assert latest["omit"] == {p.key} and p.key in p.snap["index"]
    grades._OUT[p.lg, None] = p.old
    monkeypatch.setattr(grades, "board_body", _deny_wait)
    monkeypatch.setattr(api, "std_ready", _deny_wait)
    assert _get(p) == (404, {"error": "not found"})
    assert api._line_answer(p.srv, p.lg, *p.key) is None
    assert api._line_for(p.srv, p.lg, *p.key) is None
    q = dict(sport=p.lg, book=app, id=p.key[1])
    assert api.get_player_research(Response(), p.srv, q, None, None, None)[0] == 404
    assert _merge(p, p.now - 1, [_row(p, "offer1"), *kept])["omit"] == set()
    assert _get(p)[0] == 200


@pytest.mark.parametrize("changed", ["number", "sides"])
def test_replacement_does_not_reopen_or_redirect_the_old_id(monkeypatch, changed):
    p = publish(monkeypatch)
    _refresh(monkeypatch, p)
    assert _get(p)[0] == 200
    raw = _row(p, "offer1")
    if changed == "number":
        raw[11] += 1
    else:
        raw[12] = None
    view = _merge(p, p.now - 3, [raw])
    newer = view["moved"][p.key]
    assert newer != p.key[1]
    assert _get(p)[0] == 404
    status, body = api._line_answer(p.srv, p.lg, p.book, newer, foreground=True)
    offer = json.loads(body)["record"]["offer"]
    assert status == 200 and offer["offer_id"] == newer and offer["line"] == raw[11]


@pytest.mark.parametrize("during", ["history", "queue", "grade"])
def test_removal_while_unpinned_discards_the_old_card(monkeypatch, during):
    p = publish(monkeypatch)
    p.view["hold"] = p.now
    _refresh(monkeypatch, p)

    def remove():
        lists.LIVE[p.lg] = dict(p.view, omit={p.key})

    if during == "history":
        monkeypatch.setattr(sports, "_player_files", lambda *a: (remove(), None))
        monkeypatch.setattr(api, "std_ready", _deny_wait)
    elif during == "queue":
        monkeypatch.setattr(api, "std_ready", lambda *a: remove())
    else:
        monkeypatch.setattr(grades, "card_body", lambda *a: remove() or a[-1])
    assert _get(p)[0] == 404


def test_batch_reports_unavailable_and_cannot_queue_a_withdrawn_offer(monkeypatch):
    p = publish(monkeypatch)
    _refresh(monkeypatch, p)
    monkeypatch.setattr(ready, "_SIGS", {})
    monkeypatch.setattr(ready, "_STORE", {})
    monkeypatch.setattr(ready, "want", _deny_wait)
    key = p.lg, *p.key
    signature = ready.signature(*key)
    entry = dict(sig=signature[0], life=60, at=p.now, until=None)
    ready._STORE[key] = entry
    assert ready.ready(key) is entry
    lists.LIVE[p.lg] = dict(p.view, omit={p.key})
    assert ready.ready(key) is None
    item = ready.name_of(key)
    batch = json.loads(b"".join(x.raw() for x in ready.answer(p.srv, [(item, key)], [p.lg])))
    assert batch["none"] == [item] and not batch["not_ready"] and not batch["cards"]
    assert ready.prepare(p.srv, key) == "gone"


def test_companion_disappears_from_shared_and_prepared_cards_only_while_pulled(monkeypatch):
    p = publish(monkeypatch, book="underdog")
    other = _quote(p, "prizepicks", "offer1")
    next(iter(p.snap["props"].values())).append(other)
    _refresh(monkeypatch, p)
    monkeypatch.setattr(ready, "_SIGS", {})
    monkeypatch.setattr(ready, "_STORE", {})
    key = p.lg, *p.key

    def lines():
        st, data = _get(p)
        assert st == 200
        return [(q["platform"], q["row_id"]) for q in json.loads(data)["books"]]

    assert lines() == [p.key, other]
    ready._STORE[key] = dict(sig=ready.signature(*key)[0], life=60, at=p.now, until=None)
    lists.LIVE[p.lg] = dict(p.view, omit={("prizepicks", "s-another-game")})
    assert not lists.card_omissions(*key, p.snap)
    assert lines() == [p.key, other] and ready.ready(key)
    lists.LIVE[p.lg] = dict(p.view, omit={other})
    assert lines() == [p.key] and ready.ready(key) is None
    doc = json.loads(_get(p)[1])
    assert ready._is_now(p.srv, api, *key, doc)
    lists.LIVE[p.lg] = p.view
    assert lines() == [p.key, other]


def test_equal_number_demon_and_withdrawn_standard_are_independent(monkeypatch):
    p = publish(monkeypatch)
    _refresh(monkeypatch, p)
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    original = json.loads(_get(p)[1])["record"]
    row = _row(p, "different-offer")
    row[4] = p.x["name"]
    series = {lists._binding(p.lg, row): [p.x["pid"].split(":")[-1], [], None]}
    proof = dict(v=1, league=p.lg, at=p.now - 4, series=series)
    latest = dict(v=1, league=p.lg, at=p.now - 3, book=p.book, rows=[],
                  ladders=ladders.pack([("demon", row)], []))
    view = lists.build(p.lg, p.snap, {"books": [latest], "research": proof}, p.now)
    lists.LIVE[p.lg] = view
    alternate, = view["ladder_cards"]
    assert p.key in view["missing"] and _get(p)[0] == 200
    lists.LIVE[p.lg] = dict(view, omit={p.key})
    assert _get(p)[0] == 404
    status, body = api._line_answer(p.srv, p.lg, *alternate, foreground=True)
    rec = json.loads(body)["record"]
    assert status == 200 and rec["offer"]["offer_id"] == alternate[1] != p.key[1]
    assert rec["offer"]["line"] == original["offer"]["line"]
    assert rec["player"]["id"] == original["player"]["id"] and rec["event"]["id"] == original["event"]["id"]
    assert rec["market"]["line_type"] == "demon" and rec["view_only"] and rec["slip_ok"] is False
    assert _get(p)[0] == 404


def test_expired_or_replaced_listing_cannot_suppress_a_new_full_board(monkeypatch):
    p = publish(monkeypatch)
    _refresh(monkeypatch, p)
    lists.LIVE[p.lg] = dict(p.view, omit={p.key}, at=p.now - lists.NOW_S)
    assert _get(p)[0] == 200
    lists.LIVE[p.lg] = None
    assert _get(p)[0] == 200
