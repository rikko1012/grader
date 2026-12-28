"""An unmodified positive grade cannot fund a closed or expired member quote."""
from copy import deepcopy
import json

import pytest
import grade_every as ge
import slip_quality as sq
from tests.test_grade_every_1223 import NOW, body, on  # noqa: F401
from tests.test_explicit_allocation_1227 import quote
from tests.test_grade_value_1228 import surfaces, value_mode  # noqa: F401


def priced():
    r = quote(sport="cs2", app="prizepicks", p=.65)
    r["offer"]["seen_at"] = NOW - 20
    return r


@pytest.mark.parametrize("where,key,value", [
    ("offer","cancelled",True), ("event","closed",True), ("event","suspended",True),
    ("event","stale",True), ("event","canceled",True), ("offer","status","withdrawn"),
    ("offer","withdrawn",True), ("offer","disabled",True), ("event","disabled",True),
    ("event","status","started"), ("offer","available",False), ("offer","seen_at",NOW-1800),
    ("offer","seen_at",NOW+1), ("event","lock_utc",NOW), ("event","start_utc",NOW),
    (None,"expires_at",NOW), (None,"history_until",NOW), (None,"inventory_until",NOW),
    (None,"expires_at","broken"), ("offer","expires_at",NOW),
])
def test_own_positive_quote_cannot_outlive_its_facts(where, key, value):
    r = priced()
    (r[where] if where else r)[key] = value
    original = deepcopy(r)
    for obj in surfaces(r):
        sc = obj["scout"]
        assert not sc.get("units") and not sc.get("featured") and not sc.get("stake_until")
        assert sc["grade"] == r["scout"]["grade"] and sc["p_side"] == .65
        assert obj["slip_ok"] is False
    receipt = ge.receipt(r["sport"], dict(on_side=True, scout_side="over", units=.5, grade="A"), r)
    assert not receipt["units"]
    assert r == original


@pytest.mark.parametrize("where,field", [(None,"expires_at"),("offer","expires_at"),("event","lock_utc"),
                                           ("event","start_utc"),(None,"history_until"),("offer","seen_at")])
def test_own_quote_deadline_in_cached_cards_and_board(monkeypatch, where, field):
    r = priced()
    o = r["offer"]
    (r[where] if where else r)[field] = NOW + 5 - (1800 if field == "seen_at" else 0)
    b = body(r, sport="cs2")
    c = json.dumps(dict(record=r,forecast=dict(r["scout"]))).encode()
    def scope():
        board = json.loads(ge.board_body("cs2", b, wait=True))["records"][0]["scout"]
        doc = json.loads(ge.card_body("cs2", o["platform"], o["offer_id"], c))
        return board, doc["record"]["scout"], doc["forecast"]
    for s in scope()[:2]:
        assert s["units"] == .5 and s.get("stake_until") == NOW + 5
        assert s.get("stake_basis") != "board"
    monkeypatch.setattr(ge.time, "time", lambda: NOW + 5)
    for s in scope():
        assert s["units"] == 0 and s["p_side"] == .65 and not s.get("featured")
    monkeypatch.setattr(ge.time, "time", lambda: NOW + 6)
    fresh = priced()
    fresh["offer"]["seen_at"] = NOW + 6
    assert ge.view(fresh)["scout"]["units"] == .5


@pytest.mark.parametrize("sport,limit", [("cs2", 1800), ("nba", 1800), ("soccer", 300), ("tennis", 300)])
@pytest.mark.parametrize("with_seen", [False, True])
def test_explicit_price_age_can_veto_a_newer_or_missing_clock(sport, limit, with_seen):
    r = quote(sport=sport, app="prizepicks", p=.65)
    if with_seen:
        r["offer"]["seen_at"] = NOW - 10
    r["offer"]["age_s"] = limit
    original = deepcopy(r)
    assert sq._quote_until(r, NOW) == 0
    for obj in surfaces(r):
        sc = obj["scout"]
        assert not sc["units"] and not sc.get("stake_until") and not sc.get("featured")
        assert sc["grade"] == r["scout"]["grade"] and sc["p_side"] == .65
        assert obj["slip_ok"] is False
    assert r == original
    r["offer"]["age_s"] = limit - .25
    # With no clock a cached age could be renewed indefinitely. A clock
    # ten seconds ago plus that provider delay is also over the limit.
    assert ge.view(r, now=NOW)["scout"]["units"] == 0
    r["offer"]["seen_at"] = NOW
    assert ge.view(r, now=NOW)["scout"]["units"] == .5
    assert ge.view(r, now=NOW)["scout"]["stake_until"] == sq._quote_until(r, NOW) == NOW + .25
    for t in (NOW + .25, NOW + 100):
        assert ge.view(r, now=t)["scout"]["units"] == 0
        assert sq._quote_until(r, t) == 0
    r["offer"]["seen_at"] = NOW - limit
    r["offer"]["age_s"] = 0
    assert ge.view(r, now=NOW)["scout"]["units"] == 0


@pytest.mark.parametrize("age", [False, -1, "5", None, float("inf"), float("nan"), 10**400])
def test_invalid_age_without_seen_at_cannot_authorize_an_allocation(age):
    r = quote(sport="cs2", app="prizepicks", p=.65)
    r["offer"]["age_s"] = age
    assert ge._donor_until(r, NOW) == 0
    assert not ge.view(r, now=NOW)["scout"]["units"]
