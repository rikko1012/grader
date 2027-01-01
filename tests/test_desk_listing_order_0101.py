"""Later HTTP responses can contain *older* live-event receipts."""

import pytest

from tests.test_desk_live_0101 import T, clock, iso  # noqa: F401
from tests.test_desk_offset_freshness_0101 import Tape, check_withdrawn


class OrderedTape(Tape):
    second_stamp = None
    alias = False

    def fixture(self, n):
        row = super().fixture(n)
        if n == 7 and self.second_stamp is not None:
            row["updatedAt"] = iso(T + self.second_stamp)
        if n == 8 and self.alias:
            # The parent ID, teams, gameId, and slug all say fixture 8.
            # The actual traded contract was already seen on fixture 7.
            source, = super().fixture(7)["markets"]
            for field in ("id", "conditionId", "clobTokenIds"):
                row["markets"][0][field] = source[field]
        return row


def initial(clock):
    tape = OrderedTape(clock)
    first, cursor = tape.read(0, 0)
    assert len(first) == 6 and cursor == 6
    later, _ = tape.read(20, 6)
    assert later[7]["score"] == "13-14" and later[7]["markets"]
    tape.pages[0] = [7, 2, 3, 4, 5, 6]
    return tape


def move_to_first_page(clock, mode):
    tape = initial(clock)
    tape.change[7] = mode
    # updatedAt T+34. The offset-6 row is superseded by this receipt.
    first, cursor = tape.read(35, 0)
    assert cursor == 6 and tape.receipts == [0, 6, 0]
    check_withdrawn(first, 7, mode)
    if mode != "terminal":
        assert first[7]["stamp"] == (T + 34)*1000
    tape.change.clear()
    tape.quoted.clear()
    return tape


def read_contested(tape, second, offset):
    # Discarding the bad page or just the conflicting game are both safe.
    tape.clock.t = T + second
    answer = tape.source.read(("nba", offset, 0))
    return {int(g["id"])-1000: g for g in answer["games"]}


@pytest.mark.parametrize("mode", ["terminal", "closed", "no_markets", "new_score"])
@pytest.mark.parametrize("stamp", [29, 34], ids=["older", "tied-conflict"])
def test_newer_http_response_cannot_revive_contradicted_status(clock, mode, stamp):
    tape = move_to_first_page(clock, mode)
    # Both requests fall in the same 30s discovery window, but the second
    # offset returns a stale active 13-14, still well within the score TTL.
    tape.second_stamp = stamp
    later = read_contested(tape, 55, 6)
    assert tape.receipts == [0, 6, 0, 6]
    check_withdrawn(later, 7, mode)
    if mode != "new_score":
        assert 7 not in tape.quoted
    # A different viewer still on the original tab must also be protected.
    check_withdrawn(read_contested(tape, 55.25, 0), 7, mode)


def test_strictly_newer_reopened_contract_receives_an_actual_new_book(clock):
    tape = move_to_first_page(clock, "closed")
    tape.second_stamp = 54
    tape.change[7] = "new_score"
    later, _ = tape.read(55, 6)
    assert tape.receipts == [0, 6, 0, 6]
    assert later[7]["score"] == "16-14" and later[7]["stamp"] == (T+54)*1000
    market, = later[7]["markets"]
    assert tape.quoted == [7, 7] and market["seen"] == (T+55)*1000 - 100


def test_one_contract_cannot_change_to_an_unrelated_game_across_offsets(clock):
    tape = initial(clock)
    tape.pages[0] = [8, 2, 3, 4, 5, 6]
    tape.alias = True
    tape.quoted.clear()
    fresh = read_contested(tape, 35, 0)
    previous = read_contested(tape, 35.25, 6)
    assert tape.receipts == [0, 6, 0]
    assert not fresh.get(8, {}).get("markets")
    assert not any(m["id"] == "2007" for page in (fresh, previous)
                   for n, game in page.items() if n != 7 for m in game["markets"])


def test_same_time_withdrawal_remains_closed_on_repeat_and_newer_price_restores(clock):
    tape = move_to_first_page(clock, "closed")
    tape.second_stamp = 34
    assert not read_contested(tape, 55, 6).get(7, {}).get("markets")
    assert not read_contested(tape, 72, 0).get(7, {}).get("markets")
    assert 7 not in tape.quoted
    tape.second_stamp = 90
    assert read_contested(tape, 91, 6)[7]["markets"]


def test_no_clock_extension_and_no_marketing_or_price_inputs_in_order_check():
    import workspace_desk_poly as poly
    from tests.test_desk_live_0101 import event
    receipt = poly.ReceiptOrder(None)
    sample = event()
    stamp = T*1000
    def observe(now):
        groups = poly.select([sample],"nba",now)
        return receipt.check([sample],"nba",now,groups)
    first = observe(stamp)
    game, markets = first[0]
    assert markets
    sample["markets"][0].update(bestAsk=.92, bestBid=.11, liquidityClob=1293)
    again = observe(stamp+40000)
    assert again[0][0]["until"] == game["until"]
    assert not observe(game["until"])
    receipt.check([],"nba",stamp+poly.STATUS_MS*2,[])
    assert not receipt.status and not receipt.owners
