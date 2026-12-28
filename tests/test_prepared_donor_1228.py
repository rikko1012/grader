"""Compressed batch replies cannot outlive evidence used by a single line."""
import gzip
import json
from datetime import timedelta

import pytest

import card_ready as cr
import grade_every as ge
import workspace_api as api
import workspace_listings as wl
import workspace_sports as ws
from tests.test_grade_donor_clock_1228 import clock, offer
from tests.test_grade_every_1223 import body


@pytest.fixture
def copies(clock, monkeypatch):
    cr.reset()
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "1")
    monkeypatch.setattr(api, "_research_on", lambda: False)
    monkeypatch.setattr(api, "std_ready", lambda *a: None)
    monkeypatch.setattr(cr, "_odds_here", lambda *a: False)
    monkeypatch.setattr(cr, "_books", lambda *a: None)
    monkeypatch.setattr(wl, "LIVE", {})
    monkeypatch.setattr(ws, "line_state", lambda *a: ())
    yield
    cr.reset()


def stage(clock, monkeypatch, donor, target):
    raw = body(donor, target)
    key = ("nba", target["offer"]["platform"], target["offer"]["offer_id"])
    keys = [(r["offer"]["platform"], r["offer"]["offer_id"]) for r in (target, donor)]
    prop = ge.prop_key(target)
    idx = {k: dict(rec=json.dumps(r).encode(), e=prop[0], pkey=prop[1], st=prop[2], scope=prop[3])
           for k, r in zip(keys, (target, donor))}
    board = dict(at=clock.at.timestamp(), gen=1, body=raw, index=idx, props={prop: keys})
    monkeypatch.setitem(ws._SNAP, "nba", board)
    ge.board_body("nba", raw)
    books = [dict(platform=o["platform"], row_id=o["offer_id"], line=o["line"], over=o["over"],
                  under=o["under"], grade=r["scout"]["grade"], p_side=r["scout"]["p_side"])
             for r in (target, donor) for o in (r["offer"],)]
    card = json.dumps(dict(record=target, forecast=target["scout"], books=books)).encode()
    monkeypatch.setattr(api, "_line_for", lambda *a: (200, card))
    assert cr.prepare(None, key) == "ok"
    return key


def batch(key):
    out = cr.answer(None, [(cr.name_of(key), key)], {"nba"})
    return json.loads(gzip.decompress(cr.join(out)))


def test_prepared_card_releases_borrowed_chance_on_donor_boundary(copies, clock, monkeypatch):
    donor = offer(clock, "prizepicks", p=.74, seconds=7)
    target = offer(clock, p=.65)
    key = stage(clock, monkeypatch, donor, target)
    name = cr.name_of(key)
    clock.at += timedelta(seconds=6)
    shown = batch(key)["cards"][name]
    assert shown["record"]["scout"]["p_side"] == .74
    assert shown["record"]["scout"]["donor_until"] == clock.at.timestamp()+1
    clock.at += timedelta(seconds=1)
    assert json.loads(api._line_answer(None, *key)[1])["record"]["scout"]["p_side"] == .65
    expired = batch(key)
    assert name not in expired["cards"] and expired["not_ready"] == [name]
    assert cr.prepare(None, key) == "ok"
    assert batch(key)["cards"][name]["record"]["scout"]["p_side"] == .65



def test_primary_price_reference_expires_without_abandoning_native_forecast(copies, clock, monkeypatch):
    donor = offer(clock, "prizepicks", p=.65)
    target = offer(clock, p=.65, seconds=7)
    key = stage(clock, monkeypatch, donor, target)
    name = cr.name_of(key)
    before = batch(key)["cards"][name]
    assert "donor_until" not in before["record"]["scout"]
    assert before["grade_reference"]["until"] == clock.at.timestamp()+7
    clock.at += timedelta(seconds=7)
    assert name not in batch(key)["cards"]
    assert cr.prepare(None, key) == "ok"
    after = batch(key)["cards"][name]
    assert "grade_reference" not in after
    assert after["record"]["scout"]["p_side"] == .65


def test_unrelated_expiry_does_not_rebuild_healthy_card(copies, clock, monkeypatch):
    donor = offer(clock, "prizepicks", p=.71, seconds=80)
    target = offer(clock, p=.65)
    key = stage(clock, monkeypatch, donor, target)
    name = cr.name_of(key)
    before = batch(key)["cards"][name]
    other = [offer(clock, book, p=p, seconds=7, name="another")
             for book, p in (("prizepicks", .61), ("underdog", .70))]
    ge.board_body("nba", body(donor, target, *other))
    clock.at += timedelta(seconds=7)
    assert ge.mark("nba") is None
    assert batch(key)["cards"][name] == before
    assert cr.STATS["builds"] == 1
