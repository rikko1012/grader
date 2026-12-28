"""An unmodified positive grade cannot fund a closed or expired member quote."""
from copy import deepcopy
import json

import pytest
import grade_every as ge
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
