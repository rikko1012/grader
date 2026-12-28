"""Quarter and half cards can refresh before the next board has finished grading."""
import copy
import json

import pytest

import gen_sports
import grade_every as g
import workspace_api as api
import workspace_listings as listings
from tests.test_display_stake_history_1226 import on  # noqa: F401
from tests.test_period_forecast_1227 import FLAG, FIXTURE, board, listed, prop, source


def quote(r):
    return dict(r["offer"], row_id=r["offer"]["offer_id"], grade=None, scout_side=None, p_side=None)


def card(r, *others):
    doc = dict(record=r, books=[quote(r), *(quote(other) for other in others)])
    o = r["offer"]
    return json.loads(g.card_body(r["sport"], o["platform"], o["offer_id"], json.dumps(doc).encode()))


def same(doc, s):
    assert doc["record"]["scout"] == s
    own = doc["books"][0]
    assert (own["grade"], own["scout_side"], own["p_side"]) == (s["grade"], s["side"], s["p_side"])
    assert s["units"] == 0 and not gen_sports.letter_ok(doc["record"])


@pytest.mark.parametrize("price_guard", ["0", "1"])
@pytest.mark.parametrize("update", [dict(pj=45.), dict(pj=0), dict(sums=None)])
def test_current_listing_beats_the_previous_board_even_on_the_same_revision(monkeypatch, update, price_guard):
    monkeypatch.setenv("SCOUT_PRICE_GUARD", price_guard)
    monkeypatch.setattr(g.time, "time", lambda: FIXTURE)
    monkeypatch.setattr(listings, "LIVE", {})
    build = listings.build

    def capture(*args):
        listings.LIVE["nba"] = build(*args)
        return listings.LIVE["nba"]

    monkeypatch.setattr(listings, "build", capture)
    old = listed(monkeypatch)[0]
    first = json.loads(g.board_body("nba", listings.LIVE["nba"]["body"]))["records"][0]["scout"]
    assert first["side"] == "under" and first["projection"] == 5.21
    new = listed(monkeypatch, **update)[0]
    assert new["offer"] == old["offer"]
    rid = new["offer"]["offer_id"]
    current = listings.LIVE["nba"]
    monkeypatch.setattr(api, "_adapter", lambda sport: listings.core)
    monkeypatch.setattr(listings.core, "snapshot", lambda *a: {})
    monkeypatch.setattr(listings, "view", lambda *a: current)
    status, body = api._line_answer(None, "nba", "prizepicks", rid)
    assert status == 200
    member = g.member_row("nba", new)
    expected = json.loads(g.board_body("nba", current["body"], wait=True))["records"][0]["scout"]
    if update.get("pj") == 45.:
        assert expected["side"] == "over" and expected["projection"] == 10.9
    else:
        assert "period_forecast" not in expected and expected["ap"] != "model"
    same(json.loads(body), expected)
    assert member["scout"] == expected


@pytest.mark.parametrize("league,stat", [("nba", "points"), ("nfl", "rec")])
def test_exact_siblings_only_and_independent_switch(monkeypatch, league, stat):
    monkeypatch.setenv(FLAG, league)
    a = source(league, stat, "q1", 1., 1.5)
    b = source(league, stat, "q1", 1., 1.5, app="underdog")
    b["player"]["key"] = "other-app"
    del b["scout"]["period_forecast"]
    a["offer"]["revision"] = b["offer"]["revision"] = "same"
    raw = board([a, b])
    before = json.loads(g.board_body(league, raw))["records"]
    assert before[1]["scout"]["period_forecast"] == a["scout"]["period_forecast"]
    same(card(b, a), before[1]["scout"])
    assert card(a, b)["books"][1]["scout_side"] == before[1]["scout"]["side"]
    for changed in (dict(revision="changed"), dict(line=4.5)):
        other = dict(b, offer=dict(b["offer"], **changed))
        q = card(a, other)["books"][1]
        assert q["grade"] is q["scout_side"] is q["p_side"] is None
    monkeypatch.setenv(FLAG, "nba" if league == "nfl" else "nfl")
    other = g.view(a)["scout"]
    assert other["ap"] != "model"
    same(card(a), other)
    assert json.loads(g.board_body(league, raw))["records"][0]["scout"] == other
    monkeypatch.setenv(FLAG, "1")
    assert json.loads(g.board_body(league, raw))["records"] == before


def test_withdrawal_survives_matching_card_but_does_not_block_a_new_read(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    half = prop("first_half", 11., 7.)
    full = prop("full_game", avg=7., line=8.5)
    held = json.loads(g.board_body("nba", board([half, full])))["records"][0]["scout"]
    assert "period_forecast" not in held
    same(card(half), held)
    fresh = copy.deepcopy(half)
    fresh["scout"]["period_forecast"]["mean"] = 4.
    expected = g.view(fresh)["scout"]
    assert expected["period_forecast"]["mean"] == 4.
    same(card(fresh), expected)


def test_an_unchanged_alias_cannot_keep_a_number_after_its_source_left(monkeypatch):
    monkeypatch.setenv(FLAG, "nba")
    source_row = prop("q1", 5., 8., app="prizepicks")
    other = prop("q1", avg=8.)
    other["player"]["key"] = "other-app"
    raw = board([source_row, other])
    monkeypatch.setattr(listings, "LIVE", {"nba": dict(body=raw, gen=1, full_at=1)})
    first = json.loads(g.board_body("nba", raw))["records"][1]["scout"]
    assert first["period_forecast"]
    o = other["offer"]
    body = json.dumps(dict(record=other, books=[quote(other)])).encode()

    def read():
        return json.loads(g.card_body("nba", o["platform"], o["offer_id"], body))

    same(read(), first)
    listings.LIVE["nba"] = dict(body=board([other]), gen=1, full_at=2)
    expected = g.view(other)["scout"]
    assert "period_forecast" not in expected
    same(read(), expected)
    assert g.member_row("nba", other)["scout"] == expected
