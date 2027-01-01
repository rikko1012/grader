"""Replayed live listings after a complete, verified departure."""
import pytest

import workspace_desk_poly as poly
from tests.test_desk_live_0101 import T, clock  # noqa: F401
from tests.test_desk_listing_order_0101 import initial, read_contested


@pytest.mark.parametrize("first", [[], [1]])
@pytest.mark.parametrize("stamp", [19, 30, 35, 36])
def test_complete_departure_needs_strictly_newer_status(clock, first, stamp):
    tape = initial(clock)
    tape.pages[0] = first
    assert set(read_contested(tape, 35, 0)) == set(first)
    assert not read_contested(tape, 35.25, 6)
    tape.quoted.clear()
    tape.second_stamp = stamp
    games = read_contested(tape, 55, 6)
    assert tape.receipts == [0, 6, 0, 6]
    if stamp <= 35:
        assert not games and not tape.quoted
    else:
        assert games[7]["markets"] and tape.quoted == [7, 7]


@pytest.mark.parametrize("mode", ["continuation", "other_offset", "malformed", "failure"])
def test_partial_or_failed_receipt_cannot_retire_an_unobserved_game(clock, mode):
    tape = initial(clock)
    original = tape.fixture
    if mode == "other_offset":
        tape.pages[12] = []
        read_contested(tape, 35, 12)
    else:
        tape.pages[0] = range(1, 7)
        if mode == "malformed":
            tape.pages[0] = [2]
            tape.fixture = lambda n: None
        elif mode == "failure":
            tape.pages.pop(0)
        read_contested(tape, 35, 0)
    # A full first page, an unparseable listing or a failed request is
    # not evidence of departure. A later page has no say about earlier ones.
    tape.fixture = original
    tape.second_stamp = 19
    assert read_contested(tape, 57, 6)[7]["markets"]


def test_departure_is_bounded_and_does_not_touch_other_leagues(clock):
    tape = initial(clock)
    order = tape.source.receipts
    other = ("nfl", "id", "1007")
    order.status[other] = order.status[("nba", "id", "1007")]
    prior = order.status[other]
    tape.pages[0] = []
    assert not read_contested(tape, 35, 0)
    assert order.status[other] == prior
    order.check([], "nba", (T+35)*1000+poly.STATUS_MS, [])
    assert not order.status and not order.owners


def test_same_fixture_still_in_a_complete_listing_keeps_its_original_deadline(clock):
    tape = initial(clock)
    tape.pages[0] = [7]
    tape.second_stamp = 19
    original = (T+19)*1000+poly.STATUS_MS
    assert read_contested(tape, 35, 0)[7]["until"] == original
    assert read_contested(tape, 55, 6)[7]["until"] == original
