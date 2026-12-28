"""A stale quote cannot supply a new probability, even when no stake was assigned."""
import json

import pytest

import grade_every as ge
from tests.test_explicit_allocation_1227 import quote
from tests.test_grade_every_1223 import NOW, body, on, row  # noqa: F401


@pytest.fixture(autouse=True)
def enable_price(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "1")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")


def _source(sport, app, *, native=False, **clocks):
    r = quote(sport=sport, app=app, p=.68) if native else row(sport=sport, app=app)
    r["market_chance"] = {"p_over": .7, "p_under": .3, "sources": 3}
    r["offer"].update(revision="q", **clocks)
    return r


def _built(r):
    proof = {}
    sport = r["sport"]
    payload, _, _ = ge.build(sport, body(r, sport=sport), funding=proof, now=NOW)
    return json.loads(payload)["records"][0]["scout"], proof


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("app", ["prizepicks", "underdog"])
@pytest.mark.parametrize("age, seen", [
    (300, 5), (5, 300), (299, 5), (5, 299), (False, 5), ("299", 5), (-1, 5), (10**400, 5)
])
def test_short_quote_never_creates_a_grade_from_expired_prices(sport, app, age, seen):
    r = _source(sport, app, age_s=age, seen_at=NOW-seen)
    for s in (ge.view(r, now=NOW)["scout"], _built(r)[0]):
        assert not s.get("grade") and not s.get("p_side") and not s.get("units")
    native = _source(sport, app, native=True, age_s=age, seen_at=NOW-seen)
    for s in (ge.view(native, now=NOW)["scout"], _built(native)[0]):
        assert (s["grade"], s["p_side"], s["projection"]) == ("B", .68, 11.9)
        assert s["units"] == 0


@pytest.mark.parametrize("sport, limit", [("soccer", 300), ("tennis", 300), ("nba", 1800)])
@pytest.mark.parametrize("app", ["prizepicks", "underdog"])
@pytest.mark.parametrize("older", ["seen", "explicit"])
def test_short_quote_on_unfunded_singleton_expires_cached_letter(sport, limit, app, older, monkeypatch):
    # Use exactly one second of lifetime, including any delay at receipt.
    clocks = dict(seen_at=NOW-(limit-1 if older == "seen" else 0),
                  age_s=limit-1 if older == "explicit" else 0)
    r = _source(sport, app, **clocks)
    s, proof = _built(r)
    live = ge.view(r, now=NOW)["scout"]
    assert s["grade"] and s["ap"] == "books" and not s["units"]
    assert (s["grade"], s["p_side"]) == (live["grade"], live["p_side"])
    assert ge._proof_fresh({"funding": proof})
    monkeypatch.setattr(ge.time, "time", lambda: NOW + 1)
    assert not ge._proof_fresh({"funding": proof})

    assert not ge.view(r)["scout"].get("grade")
    assert not _built_at(r, NOW + 1)["scout"].get("p_side")


def _built_at(r, now):
    payload, _, _ = ge.build(r["sport"], body(r, sport=r["sport"]), now=now)
    return json.loads(payload)["records"][0]


@pytest.mark.parametrize("sport", ["soccer", "tennis", "nba"])
def test_price_without_age_anchor_cannot_refresh(sport):
    target = _source(sport, "prizepicks", age_s=1)
    target["offer"].pop("revision")
    assert not ge.view(target)["scout"].get("grade")
    assert not _built_at(target, NOW + 999)["scout"].get("grade")


@pytest.mark.parametrize("sport", ["soccer","tennis"])
def test_newer_stale_price_suppresses_old_quote_in_both_orders(sport):
    old = row(sport=sport, app="fanduel", over=1.40, under=3.25)
    new = row(2, sport=sport, app="oddsapi:fanduel", over=1.80, under=2.20)
    old["offer"].update(revision="old", seen_at=NOW-60)
    new["offer"].update(revision="new", seen_at=NOW-1, age_s=300)
    assert ge._own_price(old, NOW)
    assert ge._own_price(new, NOW) is None
    for records in [(old, new), (new, old)]:
        read = ge.Read(sport, "points")
        for r in records:
            read.add(r, NOW, shared=True)
        assert read.price(10.5) is None
