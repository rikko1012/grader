"""Pinned member cards can finish while a refresh grades unrelated offers."""
import json
import time

import pytest

import grade_every as grades
import self_audit
import workspace_api as api
import workspace_listings as listings
import workspace_sports as ws
from tests import test_current_sports_card_1228 as fixtures
from tests.test_member_inventory_1213 import Response


def _expired(monkeypatch, sport="nba", book="underdog"):
    if sport == "nfl":
        doc = json.loads(json.dumps(fixtures.board()).replace("nba", "nfl").replace("points", "pass_yds"))
        monkeypatch.setattr(fixtures, "board", lambda: doc)
    mark, card, audit = grades.mark, grades.card_body, self_audit.card_body
    p = fixtures.publish(monkeypatch, sport, book)
    monkeypatch.setattr(grades, "mark", mark)
    monkeypatch.setattr(grades, "card_body", card)
    monkeypatch.setattr(self_audit, "card_body", audit)
    monkeypatch.setattr(self_audit, "holds_of", lambda sport: {})
    monkeypatch.setattr(grades, "enabled", lambda: True)
    monkeypatch.setattr(grades.standard_line, "on", lambda: True)
    monkeypatch.setattr(grades, "_CARDS", grades._CARDS.copy())
    p.old = {"id": 3, "funding": {"donor_until": p.now - 1}, "rows": {p.key: ("A", .98, "over")}}
    monkeypatch.setattr(grades, "_OUT", {(sport, None): p.old})
    assert grades.mark(sport) is None
    return p


def _get(p):
    query = {"sport": p.lg, "book": p.book, "id": p.key[1]}
    return api.get_line(Response(), p.srv, query, None, None, None)


def _never_wait(*a, **kw):
    pytest.fail("member waited on the whole league")


def _replace_rows(p, records, **changes):
    body = listings._dump({"records": records})
    rows = [listings._dump(r) for r in records]
    groups = listings._card_groups(p.lg, body, rows, [], {}, set(), {})
    p.view = dict(p.view, body=body, card_groups=groups, **changes)
    listings.LIVE[p.lg] = p.view


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_member_does_not_join_a_full_regrade_and_gets_the_same_card(monkeypatch, sport, book):
    p = _expired(monkeypatch, sport, book)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    import card_ready
    timing = []
    monkeypatch.setattr(card_ready, "note", lambda lg, key, ms: timing.append(key))
    stats = dict(grades.STATS)
    cache = grades._CARDS.copy()
    status, answer = _get(p)
    assert status == 200
    assert "player_grade" in timing and timing[-1] == "whole_line"
    assert grades.STATS == stats and grades._CARDS == cache and grades._OUT[p.lg, None] is p.old
    raw = api._line_for(p.srv, p.lg, *p.key, (p.snap, p.view))[1]
    grades.board_body(sport, p.view["body"], wait=True)
    assert answer == grades.card_body(sport, *p.key, raw)
    scout = json.loads(answer)["record"]["scout"]
    if sport == "nba":
        assert scout["hold"]["code"] == "point_split" and scout["units"] == 0
    else:
        assert scout["grade"] != "A" and scout["side"] == "under"


def test_refresh_includes_namesakes_periods_and_aliases_in_board_order_but_no_expired_pair(monkeypatch):
    p = _expired(monkeypatch)
    rows = json.loads(p.view["body"])["records"]
    rec = rows[-1]
    who = rec["player"]["name"]
    period = rows[0]
    period["player"]["name"] = who + " Jr."
    other = dict(rec, player=dict(rec["player"], id="nba:player:espn:493", key="espn493"),
                 offer=dict(rec["offer"], offer_id="s-peer"))
    pair = dict(rec, player=dict(rec["player"], key="pair", name=who + " + A"),
                offer=dict(rec["offer"], offer_id="i-pair"))
    _replace_rows(p, [period, pair, other, rec])
    old_body = listings._dump({"records": [period, dict(pair, pair_form={"valid_until": p.now - 1}), other, rec]})
    p.old.update(src=old_body, body=old_body)
    scopes = []
    build = grades.build

    def grade(sport, body, *args, **kwargs):
        scopes.append(json.loads(body)["records"])
        return build(sport, body, *args, **kwargs)

    monkeypatch.setattr(grades, "build", grade)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    status, answer = _get(p)
    assert status == 200 and scopes == [[period, other, rec]]
    raw = api._line_for(p.srv, p.lg, *p.key, (p.snap, p.view))[1]
    grades.board_body(p.lg, p.view["body"], wait=True)
    assert scopes[-1] == [period, pair, other, rec]
    assert b'"pair_form"' not in grades._OUT[p.lg, None]["body"]
    assert answer == grades.card_body(p.lg, *p.key, raw)


def test_stale_initial_listing_requires_refresh_and_pins_replacement(monkeypatch):
    p = _expired(monkeypatch)
    listings.LIVE[p.lg] = dict(p.view, hold=p.now)
    assert ws.current_line(p.lg, *p.key) is None
    calls = []
    monkeypatch.setattr(ws, "snapshot", lambda *a: calls.append("board") or p.snap)

    def refresh(*args):
        calls.append("listing")
        listings.LIVE[p.lg] = p.view
        return p.view

    monkeypatch.setattr(listings, "view", refresh)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    assert _get(p)[0] == 200 and calls == ["board", "listing"]


def test_multiplier_change_during_scoped_grade_discards_the_entire_first_read(monkeypatch):
    p = _expired(monkeypatch)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    old = grades.current_player_card
    pays = 1.15, 1.02
    observed = []

    def reprice(*args):
        result = old(*args)
        observed.append(json.loads(result)["record"]["offer"]["over"]["payout"])
        if len(observed) == 1:
            records = json.loads(p.view["body"])["records"]
            records[-1] = listings._with_payout(records[-1], pays)
            _replace_rows(p, records, payouts={p.key: pays})
        return result

    monkeypatch.setattr(grades, "current_player_card", reprice)
    status, answer = _get(p)
    assert status == 200 and observed == [None, 1.15]
    assert json.loads(answer)["record"]["offer"]["over"]["payout"] == 1.15


@pytest.mark.parametrize("change", ["withdrawn", "expired", "held_clock"])
def test_publication_loss_after_scoped_read_never_returns_the_previous_offer(monkeypatch, change):
    p = _expired(monkeypatch)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    old = grades.current_player_card

    def withdraw(*args):
        answer = old(*args)
        assert answer is not None
        if change == "withdrawn":
            p.view["omit"].add(p.key)
        elif change == "expired":
            p.view["stop"] = p.now
        else:
            p.view["hold"] = p.now
        return answer

    monkeypatch.setattr(grades, "current_player_card", withdraw)
    monkeypatch.setattr(ws, "snapshot", lambda *a: p.snap)
    monkeypatch.setattr(listings, "view", lambda *a: p.view)
    assert _get(p)[0] == 404


@pytest.mark.parametrize("case", ["startup", "background", "groups", "source", "crossed_names", "policy",
                                  "hold_board", "hold_card", "hold_revision", "sibling", "revision"])
def test_an_unverified_subset_still_uses_the_full_board(monkeypatch, case):
    p = _expired(monkeypatch)
    if case == "startup":
        grades._OUT.clear()
    if case == "groups":
        p.view.pop("card_groups")
    if case == "source":
        p.view["body"] = bytes(bytearray(p.view["body"]))
    if case == "crossed_names":
        rows = json.loads(p.view["body"])["records"]
        rows[0]["player"]["key"] = rows[-1]["player"]["key"]
        _replace_rows(p, rows)
    if case == "hold_board":
        monkeypatch.setattr(self_audit, "board_body", lambda sport, body, snap: bytes(bytearray(body)))
    if case == "hold_card":
        monkeypatch.setattr(self_audit, "card_body", lambda sport, book, rid, body: bytes(bytearray(body)))
    if case in ("hold_revision", "policy"):
        revision = [2]
        monkeypatch.setattr(self_audit, "gen", lambda: revision[0])
        old = grades.build

        def hold(*a, **kw):
            if case == "hold_revision":
                revision[0] += 1
            else:
                monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0" if grades._zero_unsupported() else "1")
            return old(*a, **kw)

        monkeypatch.setattr(grades, "build", hold)
    if case in ("revision", "sibling"):
        raw = json.loads(api._line_for(p.srv, p.lg, *p.key, (p.snap, p.view))[1])
        if case == "revision":
            raw["record"]["offer"]["revision"] = "different"
        else:
            raw["books"].append(dict(raw["books"][0], row_id="not-on-this-board"))
        monkeypatch.setattr(api, "_line_for", lambda *a: (200, listings._dump(raw)))
    waits = []
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: waits.append(kw) or False)
    if case == "background":
        assert api._line_answer(p.srv, p.lg, *p.key) is None
    else:
        assert _get(p)[0] == 404
    assert waits == [dict(card=p.key, published=(p.snap, p.view))]


def test_expiring_input_during_private_pass_cannot_outlast_its_deadline(monkeypatch):
    p = _expired(monkeypatch)
    rows = json.loads(p.view["body"])["records"]
    peer = dict(rows[-1], offer=dict(rows[-1]["offer"], offer_id="s-other",
                                      expires_at=listings._iso(p.now + 1)))
    _replace_rows(p, [peer, *rows])
    old = grades.build

    def tick(*args, **kwargs):
        result = old(*args, **kwargs)
        monkeypatch.setattr(time, "time", lambda: p.now + 1)
        return result

    monkeypatch.setattr(grades, "build", tick)
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: False)
    assert _get(p)[0] == 404


def test_audit_scrub_still_precedes_the_full_research_grade(monkeypatch):
    p = _expired(monkeypatch, "nfl")
    monkeypatch.setattr(self_audit, "holds_of", lambda sport: {p.key: {"player": p.x["name"]}})
    monkeypatch.setattr(grades, "current_player_card", lambda *a: pytest.fail("used unaudited source"))
    original = api._line_for(p.srv, p.lg, *p.key, (p.snap, p.view))[1]
    doc = json.loads(self_audit.card_body(p.lg, *p.key, original))
    scout = doc["record"]["scout"]
    assert scout["chance_withheld"] is True
    assert all(scout.get(k) is None for k in ("p_side", "grade", "side", "units"))
    assert all(b.get("grade") is None and b.get("p_side") is None for b in doc["books"])
    status, raw = _get(p)
    assert status == 200
    assert (status, raw) == api._line_answer(p.srv, p.lg, *p.key)
    shown = json.loads(raw)["record"]["scout"]
    assert shown["source_hold"] == "chance_withheld" and shown["units"] == 0
    assert shown["validation"]["label"] == "Research grade"


def test_mixed_index_or_incomplete_bytes_cannot_authorize_a_subset(monkeypatch):
    p = _expired(monkeypatch)
    body = p.view["body"]
    rows = [listings._dump(r) for r in json.loads(body)["records"]]
    for changed in (rows[::-1], rows[:1], rows + rows):
        assert listings._card_groups(p.lg, body, changed, [], {}, set(), {}) is None
