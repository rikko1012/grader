"""A verified withdrawal is newer evidence even though it has no executable price."""
from copy import deepcopy

import pytest

import workspace_desk_live as live
import workspace_desk_poly as poly
from tests.test_desk_live_0101 import Immediate, KEY, MS, T, books, clock, event, run  # noqa: F401


@pytest.mark.parametrize("field,value", [("closed", True), ("suspended", True), ("asks", []), ("bids", [])])
@pytest.mark.parametrize("token", [0, 1])
@pytest.mark.parametrize("stamp", [11000, 15000, 15001])
def test_fresh_replay_after_negative_receipt(clock, field, value, token, stamp):
    calls = []

    def fetch(sport, *, offset, page, now):
        delta = round(now()-T)
        pair = books(MS+(stamp if delta == 30 else delta*1000))
        if delta == 15:
            pair[token][field] = value
            pair.reverse()
        return run(now, [event()], pair, calls)

    source = live._Source("polymarket", fetch, clock=clock, spawn=Immediate)
    assert source.read(KEY)["games"][0]["markets"]
    clock.t = T+15
    assert not source.read(KEY)["games"][0]["markets"]
    clock.t = T+30
    game, = source.read(KEY)["games"]
    assert bool(game["markets"]) == (stamp > 15000)
    clock.t = T+45
    assert source.read(KEY)["games"][0]["markets"]
    # A withdrawal never starts an extra order-book request.
    assert len([call for call in calls if call[0] == poly._BOOKS]) == 4


def attach(order, packet, now):
    groups = poly.select([event()], "nba", MS)
    ctx = poly._LISTING_ACCEPT.set(order)
    try:
        return poly.attach(groups, packet, now)[0]["markets"]
    finally:
        poly._LISTING_ACCEPT.reset(ctx)


@pytest.mark.parametrize("bad", ["unknown_token", "condition", "duplicate", "missing", "future", "timestamp",
                                   "stale", "missing_side", "malformed_side", "non_boolean", "peer_mismatch", "peer_absent", "skewed"])
def test_ambiguous_or_unverified_book_cannot_retire_a_token(bad):
    order = poly.ReceiptOrder(None)
    assert attach(order, books(), MS)
    packet = books(MS+15000)
    row = packet[0]
    row["closed"] = True
    if bad == "unknown_token": row["asset_id"] = "1234"
    elif bad == "condition": row["market"] = "0x"+"b"*64
    elif bad == "duplicate": packet.append(deepcopy(row))
    elif bad == "missing": packet.pop(0)
    elif bad == "future": row["timestamp"] = str(MS+18001)
    elif bad == "timestamp": row["timestamp"] = "15"
    elif bad == "stale": row["timestamp"] = str(MS+15000-poly.PRICE_MS)
    elif bad == "missing_side":
        del row["closed"], row["asks"]
    elif bad == "malformed_side":
        del row["closed"]
        row["asks"] = ["error"]
    elif bad == "non_boolean": row["closed"] = "false"
    elif bad == "peer_mismatch": packet[1]["market"] = "0x"+"b"*64
    elif bad == "peer_absent": packet.pop(1)
    elif bad == "skewed": packet[1]["timestamp"] = str(MS+8000)
    assert not attach(order, packet, MS+15000)
    assert attach(order, books(MS+11000), MS+30000)


def test_one_side_close_keeps_the_other_token_independent_and_replay_cannot_reverse():
    order = poly.ReceiptOrder(None)
    packet = books(MS+15000)
    hit = dict(packet[0], suspended=True)
    assert not attach(order, [hit,packet[1]], MS+15000)
    saved = list(order.books.items())
    assert len(saved) == 1
    assert not attach(order, [hit,packet[1]], MS+16000)
    assert not attach(order, [dict(hit, timestamp=str(MS+4000)),books(MS+4800)[1]], MS+17000)
    assert list(order.books.items()) == saved
    assert not attach(order, packet, MS+20000)
    packet[0]["timestamp"] = str(int(hit["timestamp"])+1)
    assert attach(order, packet, MS+20000)
    assert len(order.books) == 1


def test_future_skew_and_conflicting_equal_timestamp_cannot_reopen_a_book():
    order = poly.ReceiptOrder(None)
    packet = books(MS+3000)
    assert attach(order, packet, MS)
    assert not attach(order, [dict(packet[1], asks=[]),packet[0]], MS)
    # Both raw exchange timestamps are still fresh, even though the usual
    # receipt lifetime has elapsed. The negative proof belongs to token 11.
    assert not attach(order, packet, MS+poly.PRICE_MS+1)
    packet[1]["timestamp"] = str(int(packet[1]["timestamp"])+1)
    assert attach(order, packet, MS+poly.PRICE_MS+2)


def test_withdrawal_never_blocks_a_different_condition_or_keeps_levels():
    order = poly.ReceiptOrder(None)
    groups = poly.select([event()], "nba", MS)
    game, (m,) = groups[0]
    packet = books(MS+15000)
    packet[0]["bids"] = []
    assert not attach(order, packet, MS+15000)
    other = dict(m, id="878", tokens=("77","78"), condition="0x"+"c"*64)
    assert order.current_book(game, other, MS+8000, MS+8200, MS+16000)
    assert len(order.books) == 2
    assert all(len(v) == 3 and all(type(t) is int for t in v) for v in order.books.values())


@pytest.mark.parametrize("first,second", [
    (-1000, 1500), (1500, -1000), (500, 3000), (3000, 500),
    (-1000, 1501), (1501, -1000), (499, 3000), (3000, 499),
])
@pytest.mark.parametrize("withdrawn", [False, True])
def test_raw_pair_skew_precedes_display_clamp(first, second, withdrawn):
    order = poly.ReceiptOrder(None)
    packet = books()
    for side, delta in zip(packet, (first, second)):
        side["timestamp"] = str(MS+delta)
    if withdrawn:
        packet[0]["closed"] = True
    quoted = attach(order, packet, MS)
    aligned = abs(first-second) <= 2500
    assert bool(quoted) == (aligned and not withdrawn)
    assert bool(order.books) == aligned
    if quoted:
        price, = quoted
        assert price["seen"] == MS+min(0, first, second)
        assert price["until"] == price["seen"]+poly.PRICE_MS
    if withdrawn:
        # Only an aligned negative may block a tied, otherwise valid pair.
        replay = [dict(side, timestamp=str(MS+first)) for side in books()]
        assert bool(attach(order, replay, MS+4000)) == (not aligned)
        replay[0]["timestamp"] = str(MS+first+1)
        assert attach(order, replay, MS+4001)
