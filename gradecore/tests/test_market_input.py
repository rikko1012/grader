import pytest
from gradecore.market_input import reference, instant

T = instant("2026-12-13T04:00:00Z")
offer = dict(
    league="nba",
    player_id="A",
    event_id="AB",
    stat="points",
    scope="full_game",
    line=21.5,
    rule_version="pp-2",
    platform="prizepicks",
    variant="standard",
    observed_at=T - 60,
    known_at=T - 50,
    promotional=False,
    availability="open",
)


def quote(book="oddsapi:fanduel", **extra):
    q = {
        **offer,
        "variant": "main",
        "platform": book,
        "rule_version": "dated",
        "sides": [
            dict(side=side, offered=True, price_format="decimal", price=price)
            for side, price in zip(("over", "under"), (1.84, 2.02))
        ],
        **extra,
    }
    return {"source": book, "quote": q}


def test_replayed_consensus_and_exact_rule_gate():
    result = reference(offer, [quote(), quote("betrivers"), quote("fanduel")], T, T + 1200)
    assert result.p == pytest.approx(2.02 / 3.86)
    assert len(result.prices) == 2 and dict(result.drops)["duplicate_relay"] == 1
    result = reference(dict(offer, line=21), [quote(line=21), quote("betrivers", line=21)], T, T + 1200)
    assert result.reason == "one_independent_price" and dict(result.drops)["unverified_rules"] == 1


@pytest.mark.parametrize(
    "diff",
    [
        dict(stat="reb"),
        dict(league="nfl"),
        dict(line=20.5),
        dict(availability="closed"),
        dict(variant="alternate"),
        dict(scope="1"),
        dict(rule_version=None),
        dict(known_at=T + 1),
        dict(known_at=None),
        dict(source_updated_at=T + 100),
        dict(observed_at=T + 1),
        dict(source_updated_at=T - 1800),
        dict(promotional=True),
    ],
)
def test_ineligible_book_is_not_independent_evidence(diff):
    assert reference(offer, [quote(**diff), quote("betrivers")], T, T + 1200).p is None


def test_provider_timestamp_order_and_missing_evidence():
    r = reference(
        offer,
        [
            quote(),
            quote("betrivers"),
            quote("fanduel", availability="suspended", observed_at=T - 5, known_at=T - 4),
        ],
        T,
        T + 10,
    )
    assert r.p is None and dict(r.drops)["suspended"] == 1
    for updates in [
        dict(platform="missing"),
        dict(known_at=None),
        dict(observed_at=T + 1),
        dict(known_at=T + 20),
        dict(source_updated_at=T),
        dict(availability="closed"),
    ]:
        with pytest.raises(ValueError):
            reference(dict(offer, **updates), [], T, T + 1200)
    assert instant("2026-12-13T04:00:00") is None
    assert reference(offer, [], T, T + 1200).p is None
    with pytest.raises(ValueError):
        reference(offer, [], T, T)
