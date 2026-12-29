"""A fresh offer comparison must keep every existing revision byte and clock."""
from dataclasses import asdict, dataclass, fields, replace
import json

from sports import adapters, config, store
from sports.contracts import OfferSnapshot, SideQuote, schema
from sports.tests import helpers as h
from sports.tests.conftest import fixture
from sports.tests.test_line_correctness import at, t


def original(offer):
    # Original public projection, independent of the fast field lists.
    data = asdict(offer)
    data["kind"] = offer.KIND
    for key in ("observed_at", "known_at", "schema_version", "liquidity", "extras", "source_updated_at"):
        data.pop(key, None)
    data["sides"] = [{k: v for k, v in side.items() if k not in ("bid_size", "ask_size")}
                     for side in data["sides"]]
    return data


def captured():
    nba = config.league("nba")
    yield from adapters.pp_offers(fixture("pp_nba.json"), nba, h.T0, h.resolver()).records
    yield from adapters.ud_offers(fixture("ud_nba.json"), nba, h.T0, h.resolver()).records
    yield from adapters.ud_offers(fixture("ud_nba_period_20261105.json"), nba, h.T0).records
    yield from adapters.kalshi_offers(fixture("kalshi_nbapts.json")["events"], nba, h.T0, "points", h.resolver()).records
    yield from adapters.oddsapi_offers(fixture("books/theoddsapi_nba_event.json"), nba, h.T0, h.resolver()).records


def assert_same(offer):
    expected, actual = original(offer), offer.hash_payload()
    assert json.dumps(actual) == json.dumps(expected)
    assert schema._canon(actual).encode() == schema._canon(expected).encode()


def test_exact_projection_including_periods_books_and_price_sizes(monkeypatch):
    offers = list(captured())
    assert {o.platform for o in offers} >= {"prizepicks", "underdog", "kalshi", "oddsapi:draftkings"}
    original_bytes = [schema._canon(original(o)) for o in offers]
    with monkeypatch.context() as ref:
        ref.setattr(OfferSnapshot, "hash_payload", original)
        ids = [o.content_hash() for o in offers]
    with monkeypatch.context() as hot:
        def unnecessary(*args):
            raise AssertionError("flat quote used recursive conversion")
        hot.setattr(schema, "asdict", unnecessary)
        for offer, key, canonical in zip(offers, ids, original_bytes):
            assert offer.content_hash() == key and schema._canon(offer.hash_payload()) == canonical
            changed = replace(offer, liquidity=(("volume", 1234),), extras=(("details", {"side": "yes"}),),
                              sides=tuple(replace(q, bid_size=700, ask_size=64) for q in offer.sides))
            assert changed.content_hash() == key
            for item in (offer, at(changed, 24), replace(offer, line=-1.5), store.withdrawn(offer, t(25))):
                assert_same(item)


def test_different_callers_get_independent_payloads_and_side_dicts():
    offer = h.offer(player_name="Jos\u00e9", line=-0.0)
    before = original(offer)
    payload = offer.hash_payload()
    payload["sides"][0]["offered"] = False
    payload["sides"].pop()
    payload["scope"] = "first_half"
    assert offer.hash_payload() == before
    assert_same(offer)


def test_nfl_book_subclass_matches_the_canonical_projection(monkeypatch):
    from sports.books import betrivers, bridge, fanduel
    from sports.books.base import Event

    nfl = config.league("nfl")
    monkeypatch.setattr(bridge, "fast_write", lambda: True)
    for provider, name in ((fanduel, "fanduel_nfl_receiving"), (betrivers, "betrivers_nfl_event")):
        body = fixture("books/" + name + ".json")
        game_id = "35605985" if provider is fanduel else str(body["betOffers"][0]["eventId"])
        game = Event(game_id, "nfl", "PIT Steelers vs NO Saints", "NO Saints", "PIT Steelers", "2026-10-25T13:30:00Z")
        batch = bridge.to_offers(provider.parse_props(body, nfl, game), nfl, "espn:2", h.T0)
        assert batch.records
        for offer in batch.records:
            assert type(offer) is bridge.BookOffer
            canonical = OfferSnapshot.from_dict(offer.to_dict())
            assert_same(canonical)
            assert_same(offer)
            assert offer.content_hash() == canonical.content_hash()


def test_evolving_field_lists_structured_values_and_subclasses():
    assert schema._OFFER_HASH_FIELDS == tuple(f.name for f in fields(OfferSnapshot)
                                               if f.name not in OfferSnapshot.HASH_EXCLUDE)
    assert schema._SIDE_HASH_FIELDS == tuple(f.name for f in fields(SideQuote)
                                              if f.name not in ("bid_size", "ask_size"))

    @dataclass(frozen=True)
    class ExtendedSide(SideQuote):
        period: str = "quarter"

    @dataclass(frozen=True)
    class ExtendedOffer(OfferSnapshot):
        segment: str = "second"

    offer = h.offer()
    for row in (replace(offer, sides=(ExtendedSide("over", True),)), ExtendedOffer(**vars(offer)),
                replace(offer, market_id=ExtendedSide("over", True)),
                replace(offer, sides=(SideQuote("under", False, multiplier=ExtendedSide("over", True)),)),
                replace(offer, sides=list(offer.sides))):
        assert_same(row)
