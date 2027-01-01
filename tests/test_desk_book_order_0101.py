"""A new HTTP response may contain an older pair of order books."""
import pytest

import workspace_desk_live as live
import workspace_desk_poly as poly
from tests.test_desk_live_0101 import Immediate, KEY, MS, T, books, clock, event, run  # noqa: F401


@pytest.mark.parametrize("mode", ["older", "one_side", "unpriced", "same", "newer"])
def test_each_book_clock_is_monotone_without_falling_back_to_a_prior_quote(clock, mode):
    calls = []

    def fetch(sport, *, offset, page, now):
        delta = int(now()-T)
        pair = books(MS+delta*1000)
        if delta == 15:
            if mode == "older":
                pair = books(MS-4000)
            elif mode == "one_side":
                pair = books(MS)
                # Older second token even though the pair's minimum rose.
                pair[0]["timestamp"] = str(MS-950)
                pair[1]["timestamp"] = str(MS-800)
            elif mode == "unpriced":
                pair = []
            elif mode == "same":
                pair = books(MS)
            pair.reverse()
        return run(now, [event()], pair, calls)

    source = live._Source("polymarket", fetch, clock=clock, spawn=Immediate)
    original, = source.read(KEY)["games"][0]["markets"]
    clock.t = T+15
    game, = source.read(KEY)["games"]
    assert game["score"]
    if mode == "same":
        assert game["markets"] == [original]
    elif mode == "newer":
        assert game["markets"][0]["seen"] == MS+15000-1200
    else:
        assert not game["markets"]
    assert len(calls) == 3
    clock.t = T+30
    newer, = source.read(KEY)["games"][0]["markets"]
    assert newer["seen"] == MS+30000-1200
    assert len(calls) == 4


def test_book_clocks_are_per_contract_with_no_price_retention_or_clock_extension():
    order = poly.ReceiptOrder(None)
    game, markets = poly.select([event()], "nba", MS)[0]
    market, = markets
    assert order.current_book(game, market, MS-500, MS-400, MS)
    # A distinct contract for this same fixture owns its own clocks.
    other = dict(market, id="102", condition="0x"+"b"*64, tokens=("33", "44"))
    assert order.current_book(game, other, MS-800, MS-700, MS)
    assert len(order.books) == 2
    assert order.current_book(game, market, MS-500, MS-400, MS+9000)
    assert not order.current_book(game, market, MS-501, MS, MS+10000)
    assert order.current_book(game, other, MS+24999, MS+24999, MS+poly.PRICE_MS)
    assert list(order.books.values()) == [(MS+2*poly.PRICE_MS, MS+24999, MS+24999)]
