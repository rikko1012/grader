"""Two independent books are not two URLs, and a line is not a probability."""

from dataclasses import replace

import pytest

from gradecore.market_snapshot import Market, Quote, consensus

M = Market("nba", "e", "p", "points", "game", 21.5, "main", "reg+ot-push-void")
NOW = 5000
A = Quote(M, "fanduel", 4900, 4910, 3000, 1.9, 1.9, True, True)
B = replace(A, platform="betrivers", over=1.82, under=2)


def ref(*qs):
    return consensus(M, "underdog", NOW, qs)


def test_renormalize_and_deduplicate_relays_and_source_families():
    r = ref(A, replace(A, platform="oddsapi:fanduel"), B, replace(B, platform="unibet_au"))
    assert r.p == pytest.approx((0.5 + 2 / 3.82) / 2)
    assert len(r.prices) == 2
    assert dict(r.drops) == {"duplicate_relay": 1, "same_family": 1}
    assert ref(B, replace(B, platform="unibet_au")).reason == "one_independent_price"
    assert consensus(M, "espn:fanduel", NOW, [A, B]).p is None


@pytest.mark.parametrize(
    "kw",
    [
        dict(known=NOW + 1),
        dict(checked=NOW + 1),
        dict(known=4899),
        dict(rules_known=NOW + 1),
        dict(rules_verified=False),
        dict(over=True),
        dict(under=None),
        dict(over=float("nan")),
        dict(under=float("inf")),
        dict(over=1),
        dict(under=3),
        dict(under=1.58),
        dict(checked=3200),
        dict(expires=NOW),
        dict(platform="unconfirmed"),
        dict(platform="prizepicks"),
        dict(platform="espn:draftkings"),
        dict(platform="kalshi"),
        dict(platform="thunderpick"),
        dict(platform="polymarket", exchange_verified=True, checked=4600),
    ],
)
def test_price_guards(kw):
    assert ref(A, replace(B, **kw)).p is None


@pytest.mark.parametrize("key", ["sport", "event", "player", "stat", "scope", "line", "basis", "settlement"])
def test_other_markets_cannot_cross(key):
    changed = replace(M, **{key: 22.5 if key == "line" else "other"})
    assert ref(A, replace(B, key=changed)).p is None


def test_at_the_cut_and_quote_expiry():
    assert ref(A, B, replace(B, checked=4950, known=5001, active=False)).p is not None
    assert ref(A, B, replace(B, checked=4950, known=5000, active=False)).p is None
    assert ref(A, B, replace(B, checked=4950, known=5000, under=None)).p is None
    assert ref(A, B, replace(B, checked=4900, known=5000, over=1.9)).p is None
    assert ref(A, replace(B, platform="polymarket", exchange_verified=True)).p is not None
    assert ref(A, replace(B, over=1.6, under=2.5)).reason == "prices_disagree"
    with pytest.raises(ValueError):
        replace(M, settlement="unknown")
