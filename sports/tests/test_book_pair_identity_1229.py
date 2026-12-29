"""One book, one pull and one actual native market per two-way price."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from sports import store
from sports.books import base, bridge, compare, live_prices, store as book_store

AT = "2026-12-18T00:01:00Z"
LOCK = "2026-12-19T00:00:00Z"
EVENT = "nba:espn:1"
PLAYER = "nba:player:espn:2"
RESOLVER = SimpleNamespace(player=lambda *_: (PLAYER, None))


def side(which, market_id="A", **changes):
    row = dict(provider="fanduel", book="fanduel", jurisdiction="oh", league="nba", provider_event_id="g1",
               start=LOCK, player="Test Player", market="rebounds", period="game", line=2.5,
               market_type="standard", side=which, price_decimal=1.92 if which == "over" else 1.89,
               provider_market_id=market_id, provider_selection_id=f"{market_id}-{which}")
    return base.make_offer(**{**row, **changes})


def batch(rows, at=AT):
    result = bridge.to_offers(rows, {"key": "nba"}, "espn:1", at, RESOLVER)
    assert not result.quarantine
    return result


@pytest.mark.parametrize("rows", [
    [side("over"), side("under", "B")],
    [side("over"), side("under", None)],
    [side("over", None), side("under", None)],
    [side("over", " "), side("under", " ")],
    [side("over", "None"), side("under", "None")],
    [side("over"), side("under", provider_player_id="different")],
    [side("over"), side("under", provider_selection_id="A-over")],
    [side("over"), side("under", start="2026-12-19T00:10:00Z")],
    [side("over"), side("under"), side("over", price_decimal=1.95)],
    [side("over"), side("under"), side("under", provider_selection_id="other")],
    [side("over"), side("under"), side("over", status="suspended")],
    [side("over"), side("under"), side("over", "B"), side("under", "B")],
])
def test_conflicts_close_the_same_slot_in_either_order(rows):
    original, = batch([side("over"), side("under")]).records
    for ordered in (rows, rows[::-1]):
        record, = batch(ordered).records
        assert record.offer_id == original.offer_id
        assert record.availability == "suspended"
        assert record.offered_sides() == () and all(s.price is None for s in record.sides)
        assert live_prices._rows("nba", "fanduel", EVENT, AT, ordered, [record]) == []


@pytest.mark.parametrize("fast", [False, True])
def test_conflict_revokes_prior_pair_and_late_clean_read_cannot_revive_it(tmp_path, monkeypatch, fast):
    monkeypatch.setattr(bridge, "fast_write", lambda: fast)
    with store.opened(tmp_path / "canonical.db") as con:
        def put(rows, stamp):
            bridge.store_game(con, "nba", ["fanduel"], EVENT, batch(rows, stamp), stamp, False)
            (_, record), = store.offers(con, platform="fanduel")
            return record

        clear = [side("over"), side("under")]
        old = put(clear, AT)
        assert old.offered_sides() == ("over", "under")
        assert put([side("over"), side("under", "B")], "2026-12-18T00:01:10Z").availability == "suspended"
        assert put(clear, "2026-12-18T00:01:05Z").availability == "suspended"
        new = put([side("over", "B"), side("under", "B")], "2026-12-18T00:01:20Z")
        assert new.offer_id == old.offer_id and new.market_id == "B" and new.availability == "open"


@pytest.fixture
def legacy(tmp_path):
    db = book_store.connect(path=tmp_path / "books.db", dsn="")
    try:
        def pull(rows, fetch, complete=True):
            now = datetime.fromisoformat(AT).replace(second=fetch)
            book_store.save_offers(db, fetch, "fanduel", "nba", "g1", "espn:1", rows, complete, now)
            return compare.current(db, "nba", now)
        yield pull
    finally:
        db.close()


def test_legacy_same_price_cannot_hide_a_market_change_or_newer_partial_read(legacy):
    assert len(compare.two_sided(legacy([side("over"), side("under")], 1))) == 1
    assert not compare.two_sided(legacy([side("over"), side("under", "B")], 2))
    assert not compare.two_sided(legacy([side("over", "B")], 3, False))
    pair, = compare.two_sided(legacy([side("over", "B"), side("under", "B")], 4))
    assert pair["over"]["provider_market_id"] == pair["under"]["provider_market_id"] == "B"


def test_legacy_duplicate_conflicts_are_never_first_or_last_row_wins(legacy):
    rows = [side("over"), side("under"), side("over", price_decimal=1.94)]
    assert not compare.two_sided(legacy(rows, 1))
    assert not compare.two_sided(legacy(rows[::-1], 2))
    assert not compare.two_sided(legacy([side("over", None), side("under", None)], 3))
    assert len(compare.two_sided(legacy([side("over"), side("over"), side("under")], 4))) == 1


def test_legacy_partial_does_not_reprice_old_sibling_and_removal_is_respected(legacy):
    rows = [side("over"), side("under")]
    assert len(compare.two_sided(legacy(rows, 1))) == 1
    assert not compare.two_sided(legacy([side("over", price_decimal=2.01)], 2, False))
    assert not compare.two_sided(legacy([side("over")], 4))
    assert not compare.two_sided(legacy(rows, 3))
    assert len(compare.two_sided(legacy(rows, 5))) == 1


def test_conflicting_main_cannot_promote_an_alternate_or_change_another_line():
    rows = [side("over"), side("under", "B"), side("over", "rung", market_type="alternate"),
            side("over", None, line=3.5)]
    for ordered in (rows, rows[::-1]):
        records = batch(ordered).records
        assert live_prices._rows("nba", "fanduel", EVENT, AT, ordered, records) == [
            [PLAYER, "rebounds", "full_game", 3.5, 1.92, None, "main"]]
        assert next(q for q in records if q.line == 2.5 and q.variant == "main").offered_sides() == ()
