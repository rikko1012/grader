"""A later listing can move a fixture across offsets before either TTL expires."""
from contextlib import nullcontext

import pytest

import workspace_desk_live as live
import workspace_desk_poly as poly
from tests.test_desk_live_0101 import Immediate, Reply, T, book, clock, event, iso  # noqa: F401


class Tape:
    """Six fixtures per first page, one on the next. Only local responses."""

    def __init__(self, clock):
        self.clock = clock
        self.pages = {0: range(1, 7), 6: [7]}
        self.change = {}
        self.receipts = []
        self.quoted = []
        self.source = live._Source("polymarket", self.fetch, clock=clock, spawn=Immediate)

    def fixture(self, n):
        names = ["Away" + str(n), "Home" + str(n)]
        teams = [dict(id=str(10*n+i), name=name) for i, name in enumerate(names)]
        row = event(id=str(1000+n), gameId=5000+n, title=" vs ".join(names), teams=teams,
                    slug="match-"+str(n), startTime=iso(T-600), updatedAt=iso(self.clock()-1))
        market, = row["markets"]
        market.update(id=str(2000+n), gameId=row["gameId"], gameStartTime=row["startTime"],
                      conditionId=f"0x{n:064x}", clobTokenIds=[str(n*2), str(n*2+1)],
                      slug=row["slug"], question=row["title"], outcomes=names)
        mode = self.change.get(n)
        if mode == "terminal":
            row["ended"] = True
        if mode == "closed":
            market["acceptingOrders"] = False
        if mode == "no_markets":
            row["markets"] = []
        if mode == "new_score":
            row["score"] = "16-14"
        return row

    def fetch(self, sport, *, offset, page, now):
        def local(url, **kwargs):
            if url == poly._EVENTS:
                self.receipts.append(kwargs["params"]["offset"])
                data = [self.fixture(n) for n in self.pages[offset]]
            else:
                assert url == poly._BOOKS
                data = []
                for item in kwargs["json"]:
                    token = item["token_id"]
                    n = int(token)//2
                    self.quoted.append(n)
                    quote = book(token, int(now()*1000)-100, .51, .49, 5)
                    quote["market"] = f"0x{n:064x}"
                    data.append(quote)
            return nullcontext(Reply(data, now()))

        return poly.fetch(sport, offset=offset, page=page, now=now, get=local, post=local)

    def read(self, second, offset):
        self.clock.t = T+second
        answer = self.source.read(("nba", offset, 0))
        assert answer["state"] != "failed"
        return {int(g["id"])-1000: g for g in answer["games"]}, answer["after"]


def start(clock):
    tape = Tape(clock)
    rows, after = tape.read(0, 0)
    assert after == 6 and len(rows) == 6 and rows[1]["markets"]
    return tape


def check_withdrawn(rows, target, mode):
    if target not in rows:
        return
    assert mode in ("closed", "no_markets", "new_score")
    if mode == "new_score":
        assert rows[target]["score"] == "16-14"
    else:
        assert not rows[target]["markets"]


@pytest.mark.parametrize("mode", ["empty", "short", "terminal", "closed", "no_markets", "new_score"])
@pytest.mark.parametrize("delay", [.25, 1])
def test_new_first_page_removes_later_stale_receipt_and_repricing(clock, mode, delay):
    tape = start(clock)
    old, _ = tape.read(20, 6)
    assert old[7]["score"] == "13-14" and old[7]["markets"]
    # A full first page can overlap the old second page. A short or empty
    # listing instead proves that no continuation is present at all.
    tape.pages[0] = {"empty": [], "short": [1]}.get(mode, [7, 2, 3, 4, 5, 6])
    tape.pages[6] = []
    tape.change[7] = mode
    fresh, after = tape.read(35, 0)
    assert tape.receipts == [0, 6, 0]
    assert after == (None if mode in ("short", "empty") else 6)
    check_withdrawn(fresh, 7, mode)
    tape.quoted.clear()
    # At +250ms the lane is cooling, so an outdated recent row could leak.
    # At +1s another CLOB read could reprice a stale cached Gamma fixture.
    later, _ = tape.read(35+delay, 6)
    check_withdrawn(later, 7, mode)
    if mode != "new_score":
        assert 7 not in tape.quoted


@pytest.mark.parametrize("mode", ["terminal", "closed", "no_markets", "new_score"])
@pytest.mark.parametrize("second", [22.25, 31])
def test_new_later_receipt_cannot_leave_an_older_first_page_live(clock, mode, second):
    tape = start(clock)
    old, _ = tape.read(15, 0)
    assert old[1]["markets"]
    tape.pages = {0: [8, 2, 3, 4, 5, 6], 6: [1]}
    tape.change[1] = mode
    fresh, _ = tape.read(22, 6)
    assert tape.receipts == [0, 6]
    check_withdrawn(fresh, 1, mode)
    tape.quoted.clear()
    first, _ = tape.read(second, 0)
    check_withdrawn(first, 1, mode)
    if mode != "new_score":
        assert 1 not in tape.quoted


def test_disjoint_pages_with_valid_cursor_keep_independent_live_books(clock):
    tape = start(clock)
    old, _ = tape.read(20, 6)
    assert old[7]["markets"]
    first, after = tape.read(35, 0)
    assert after == 6 and set(first) == set(range(1, 7))
    later, _ = tape.read(35.25, 6)
    assert later[7]["markets"] == old[7]["markets"]
    assert tape.receipts == [0, 6, 0]


@pytest.mark.parametrize("identity", ["event", "fixture", "unidentified"])
def test_invalidate_before_replacement_order_book_arrives(clock, identity):
    tape = start(clock)
    old, _ = tape.read(20, 6)
    assert old[7]["markets"]
    tape.pages[0] = [7, 2, 3, 4, 5, 6]
    tape.change[7] = "terminal"
    previous = tape.fixture
    def revised(n):
        row = previous(n)
        if n == 7:
            # A new receipt can be a companion event for the same game.
            if identity == "fixture":
                row["id"] = "702"
            elif identity == "event":
                row["gameId"] = 702
            else:
                row.pop("id")
                row.pop("gameId")
        return row
    tape.fixture = revised
    during = []
    class Probe(list):
        def append(self, value):
            if not self:
                during.append(tape.source.read(("nba",6,0)))
            super().append(value)
    tape.quoted = Probe()
    result, _ = tape.read(35, 0)
    assert result[2]["markets"] and len(during) == 1
    assert not during[0]["games"] and ("nba",6) not in poly._GAMES
