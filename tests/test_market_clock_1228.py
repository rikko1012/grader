"""A displayed market-based grade expires with its evidence, even when the app line stays open."""
from datetime import datetime, timezone, timedelta
import json

import pytest

import card_ready as cr
import grade_every as ge
import workspace_api as api
import workspace_sports as ws
from tests.test_explicit_allocation_1227 import quote
from tests.test_grade_every_1223 import NOW, body, row
from tests.test_grade_donor_clock_1228 import clock  # noqa: F401
from tests.test_prepared_donor_1228 import batch, copies  # noqa: F401


@pytest.fixture
def sample(copies, clock, monkeypatch):
    clock.at = datetime.fromtimestamp(NOW, timezone.utc)
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    return clock


def _target(app, *, native=False, **market_clock):
    target = quote(sport="nba", app=app, p=.68) if native else row(sport="nba", app=app)
    target["market_chance"] = dict(p_over=.7, p_under=.3, sources=3, **market_clock)
    target["offer"].update(revision="own", seen_at=NOW-5, expires_at=NOW+120)
    return target


def _card(target):
    o = target["offer"]
    sc = target["scout"]
    books = [dict(platform=o["platform"], row_id=o["offer_id"], line=o["line"], over=o["over"],
                  under=o["under"], grade=sc["grade"], p_side=sc["p_side"])]
    return json.dumps(dict(record=target, forecast=sc, books=books)).encode()


def _cache_reader(target, surface):
    raw = body(target, sport=target["sport"])
    card = _card(target)
    o = target["offer"]
    if surface == "board":
        return lambda: json.loads(ge.board_body(target["sport"], raw, wait=True))["records"][0]["scout"]
    return lambda: json.loads(ge.card_body(target["sport"], o["platform"], o["offer_id"], card))["record"]["scout"]


@pytest.mark.parametrize("app", ["prizepicks", "underdog"])
@pytest.mark.parametrize("surface", ["board", "card"])
@pytest.mark.parametrize("market_clock", [
    dict(seen_at=NOW-1799),
    dict(seen_at=NOW-10, expires_at=NOW+1),
])
def test_market_evidence_expires_before_own_line(sample, app, surface, market_clock):
    target = _target(app, **market_clock)
    read = _cache_reader(target, surface)
    fresh = read()
    assert fresh["ap"] == "books" and fresh["grade"] and not fresh["units"]
    sample.at += timedelta(seconds=1)
    assert not ge.view(target)["scout"].get("grade")
    after = read()
    assert not after.get("grade") and not after.get("p_side") and not after.get("units")
    # The next receipt can establish a new grade for this same line.
    renewed = _target(app, seen_at=NOW+1, expires_at=NOW+20)
    assert _cache_reader(renewed, surface)()["grade"] == fresh["grade"]


@pytest.mark.parametrize("surface", ["board", "card"])
def test_explicit_market_age_caps_original_window(sample, surface):
    target = _target("prizepicks", seen_at=NOW-10, age_s=1789)
    read = _cache_reader(target, surface)
    fresh = read()
    assert fresh["ap"] == "books" and fresh["grade"]
    assert fresh.get("donor_until") == NOW+1
    sample.at += timedelta(seconds=1)
    # An already graded copy carries the original absolute stop. It cannot
    # restart a relative one-second lifetime each time the card is opened.
    assert not ge.view(dict(target, scout=fresh))["scout"].get("grade")
    assert not read().get("grade")
    assert not ge.view(target)["scout"].get("grade")


def test_prepared_market_card_expires_before_own_line(sample, monkeypatch):
    target = _target("prizepicks", seen_at=NOW-10, expires_at=NOW+1)
    raw = body(target)
    o = target["offer"]
    key = ("nba", o["platform"], o["offer_id"])
    prop = ge.prop_key(target)
    idx = {key[1:]: dict(rec=json.dumps(target).encode(), e=prop[0], pkey=prop[1], st=prop[2], scope=prop[3])}
    board = dict(at=NOW, gen=1, body=raw, index=idx, props={prop: [key[1:]]})
    monkeypatch.setitem(ws._SNAP, "nba", board)
    ge.board_body("nba", raw)
    card = _card(target)
    monkeypatch.setattr(api, "_line_for", lambda *a: (200, card))
    assert cr.prepare(None, key) == "ok"
    name = cr.name_of(key)
    assert batch(key)["cards"][name]["record"]["scout"]["ap"] == "books"
    sample.at += timedelta(seconds=1)
    assert name not in batch(key)["cards"]


@pytest.mark.parametrize("surface", ["board", "card"])
def test_native_grade_outlives_unused_market_evidence(sample, surface):
    target = _target("prizepicks", native=True, seen_at=NOW-10, expires_at=NOW+1)
    read = _cache_reader(target, surface)
    before = read()
    assert before["p_side"] == .68 and before["grade"] == "B"
    sample.at += timedelta(seconds=1)
    after = read()
    assert (after["grade"], after["p_side"], after["projection"]) == ("B", .68, before["projection"])


@pytest.mark.parametrize("market_clock", [
    dict(seen_at=NOW-1799),
    dict(seen_at=NOW-10, expires_at=NOW+1),
])
def test_market_expiry_reaches_warm_board_and_first_card_read(sample, market_clock):
    target = _target("prizepicks", **market_clock)
    before = _cache_reader(target, "board")()
    key = ("nba", "prizepicks", target["offer"]["offer_id"])
    assert ge.shown_row(*key) == (before["grade"], before["p_side"], before["side"])
    sample.at += timedelta(seconds=1)
    # A card first requested after expiry can consult the old board's Read
    # even when there was no cached card to retire.
    first_card = _cache_reader(target, "card")()
    first_member = ge.member_row("nba", target)["scout"]
    assert (ge.shown_row(*key), first_card.get("grade"), first_member.get("grade")) == (None, None, None)


@pytest.mark.parametrize("surface", ["board", "card"])
def test_held_model_using_one_way_payout_expires(sample, surface):
    r = row(sport="nba", app="underdog", under=None, over=1.65,
            scout={"p_over": .72, "p_under": .28, "hold": {"short": "Stat not graded"}})
    r["offer"].update(seen_at=NOW-4, expires_at=NOW+1, revision="own")
    read = _cache_reader(r, surface)
    first = read()
    assert first["ap"] == "model" and first["grade"] == "D" and not first["units"]
    sample.at += timedelta(seconds=1)
    second, fresh = read(), ge.view(r)["scout"]
    assert (second["grade"], second["p_side"]) == (fresh["grade"], fresh["p_side"])
    assert second["p_side"] != first["p_side"] and not second["units"]


@pytest.mark.parametrize("surface", ["board", "card"])
@pytest.mark.parametrize("native", [False, True])
def test_cbb_after_payout_expires_old_odds_cannot_change_the_probability(sample, surface, native):
    def target(payout):
        r = quote(sport="cbb", app="underdog", p=.72) if native else row(
            sport="cbb", app="underdog", scout={"p_over": .72, "p_under": .28,
                                              "hold": {"short": ge.ESTIMATE}})
        r["offer"]["under"] = {"offered": False, "payout": None, "price": None}
        r["offer"]["over"]["payout"] = payout
        r["offer"].update(seen_at=NOW-4, expires_at=NOW+1, revision="own")
        return r
    raw = target(1.65)
    fetch = _cache_reader(raw, surface)
    old = fetch()
    assert 0 < old["p_side"] < .5
    sample.at += timedelta(seconds=1)
    current = fetch()
    assert current["p_side"] == pytest.approx(.530656, abs=1e-6)
    assert not current.get("units")
    for pay in (.65, 1.65):
        control = ge.view(target(pay))["scout"]
        assert current["p_side"] == control["p_side"]
    if native:
        assert current["projection"] == raw["scout"]["projection"] == 11.9
