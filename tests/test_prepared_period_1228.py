"""Check compressed cards against an unchanged primary whose period source moved."""
import gzip
import json

import pytest

import card_ready as cr
import grade_every as g
import workspace_api as api
import workspace_listings as listings
import workspace_sports as ws
from tests.test_display_stake_history_1226 import on  # noqa: F401
from tests.test_grade_every_1223 import NOW
from tests.test_period_cards_1228 import quote
from tests.test_period_forecast_1227 import FLAG, board, prop


@pytest.fixture
def cards(monkeypatch):
    cr.reset()
    monkeypatch.setenv(FLAG, "nba")
    monkeypatch.setattr(api, "_research_on", lambda: False)
    monkeypatch.setattr(api, "std_ready", lambda *a: None)
    monkeypatch.setattr(api, "_shared_age", lambda *a: None)
    monkeypatch.setattr(cr, "_odds_here", lambda *a: False)
    monkeypatch.setattr(cr, "_books", lambda *a: None)
    monkeypatch.setattr(ws, "line_state", lambda *a: ())
    monkeypatch.setattr(listings, "LIVE", {})
    yield
    cr.reset()


def stage(monkeypatch, source, target):
    key = ("nba", target["offer"]["platform"], target["offer"]["offer_id"])
    scope = g.prop_key(target)
    idx = {key[1:]: dict(rec=json.dumps(target).encode(), e=scope[0], pkey=scope[1], st=scope[2], scope=scope[3])}
    base = dict(at=NOW, gen=1, body=board([target]), index=idx, props={scope: [key[1:]]})
    monkeypatch.setitem(ws._SNAP, "nba", base)
    listing = board([source, target])
    listings.LIVE["nba"] = dict(body=listing, gen=1, full_at=NOW, at=NOW, stop=NOW+90, omit=set())
    g.board_body("nba", listing)
    raw = json.dumps(dict(record=target, books=[quote(target)])).encode()
    monkeypatch.setattr(api, "_line_for", lambda *a: (200, raw))
    return key


def batch(key):
    out = cr.answer(None, [(cr.name_of(key), key)], {"nba"})
    return json.loads(gzip.decompress(cr.join(out)))["cards"].get(cr.name_of(key))


@pytest.mark.parametrize("action", ["withdrawal", "switch"])
def test_same_primary_card_cannot_keep_an_old_period_read(cards, monkeypatch, action):
    source = prop("q1", 5., 8., app="prizepicks")
    other = prop("q1", avg=8.)
    other["player"]["key"] = "other-app"
    key = stage(monkeypatch, source, other)
    assert cr.prepare(None, key) == "ok"
    before = batch(key)
    assert before["record"]["scout"]["period_forecast"]
    assert before["record"]["scout"]["units"] == 0
    if action == "withdrawal":
        listings.LIVE["nba"] = dict(body=board([other]), gen=1, full_at=NOW+1, at=NOW+1, stop=NOW+90, omit=set())
        monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    else:
        monkeypatch.setenv(FLAG, "nfl")
    current = json.loads(api._line_answer(None, *key)[1])
    assert "period_forecast" not in current["record"]["scout"]
    assert batch(key) is None
    assert cr.prepare(None, key) == "ok"
    assert batch(key) == current



def test_steady_poll_keeps_cache_and_only_rechecks_quarter_after_real_publication(cards, monkeypatch):
    source = prop("q1", 5., 8., app="prizepicks")
    other = prop("q1", avg=8.)
    other["player"]["key"] = "other-app"
    key = stage(monkeypatch, source, other)
    assert cr.prepare(None, key) == "ok"
    before = batch(key)
    previous = cr._read_row
    calls = []
    monkeypatch.setattr(cr, "_read_row", lambda *a: calls.append(a[:3]) or previous(*a))
    listings.LIVE["nba"] = dict(listings.LIVE["nba"], at=NOW+1, stop=NOW+90)
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    assert batch(key) == before and not calls
    listings.LIVE["nba"] = dict(listings.LIVE["nba"], full_at=NOW+1, body=board([other]))
    assert batch(key) is None and calls == [key]
    assert cr._due(None, key, cr._WANT[key], NOW+1) == 0
    assert batch(key) is None and calls == [key]
    assert len(cr._SIGS["nba"][1]) == 1


def test_secondary_period_update_never_invalidates_full_game(cards, monkeypatch):
    source = prop("q1", 5., 8., app="prizepicks")
    other = prop("full_game", avg=8.)
    other["player"]["key"] = "other-app"
    key = stage(monkeypatch, source, other)
    assert cr.prepare(None, key) == "ok"
    before = batch(key)
    monkeypatch.setattr(cr, "_read_row", lambda *a: pytest.fail("unchanged full-game row was re-read"))
    listings.LIVE["nba"] = dict(listings.LIVE["nba"], at=NOW+1, full_at=NOW+1, body=board([other]))
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    assert batch(key) == before and cr.STATS["builds"] == 1
