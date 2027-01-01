"""Offset demand under the production listing, quote and expiry guards."""
from collections import Counter, defaultdict
from contextlib import nullcontext

import pytest

import workspace_desk_poly as poly
from tests.test_desk_live_0101 import Reply, T, book
from tests.test_desk_live_budget_0101 import clock, peak  # noqa: F401
from tests.test_desk_offset_freshness_0101 import Tape


class Listings(Tape):
    """Five leagues, disjoint fixture IDs, two real CBB continuations."""
    def __init__(self, clock):
        self.discovery = defaultdict(list)
        self.books = []
        super().__init__(clock)

    def fetch(self, sport, *, offset, page, now):
        def local(url, **kwargs):
            if url == poly._EVENTS:
                self.discovery[sport, offset].append(now())
                n = (poly.SUPPORTED.index(sport)+1)*100+offset
                game = self.fixture(n)
                game["tags"] = [{"id": 100639}, {"id": poly.TAGS[sport]}]
                data = [game]
                if sport == "cbb":
                    game["seriesSlug"] = "ncaa-cbb"
                    if offset < 20:
                        # Full pages, with nine other games lacking priced markets.
                        data.extend(dict(game, id=str(1000+i), gameId=5000+i, markets=[])
                                    for i in range(n+1, n+10))
            else:
                assert url == poly._BOOKS
                self.books.append(now())
                data = []
                for item in kwargs["json"]:
                    token = item["token_id"]
                    quote = book(token, int(now()*1000)-100, .51, .49, 5)
                    quote["market"] = f"0x{int(token)//2:064x}"
                    data.append(quote)
            return nullcontext(Reply(data, now()))
        return poly.fetch(sport, offset=offset, page=page, now=now, get=local, post=local)


def test_equal_shares_under_light_load_and_departed_tabs_release_capacity(clock):
    schedule = poly.Schedule()

    def delay(offset, batch=0):
        due, _ = schedule.due(("cbb", offset, batch), clock(), {"revision": clock()})
        return due-clock()

    assert delay(0) == 32
    assert delay(10) == pytest.approx(3600*2 / 210)
    assert delay(20) == pytest.approx(3600*3 / 210)
    # Token batches share their parent listing. Visiting another batch
    # never consumes another share of discovery capacity.
    assert delay(20, 1) == pytest.approx(delay(10))
    assert len(schedule.seen) == 3
    clock.t += 30
    delay(10)
    clock.t += 17
    assert delay(10) == 32
    assert list(schedule.seen) == [("cbb", 10)]


def test_paginated_league_keeps_primary_visibility_under_two_hours_of_demand(clock):
    tape = Listings(clock)
    primary = [(s, 0) for s in ("nba", "nfl", "cbb", "cfb", "nhl")]
    extra = [("cbb", 10), ("cbb", 20)]
    retry, until, visible = Counter(), Counter(), Counter()
    views = primary+extra
    for second in range(7200):
        clock.t = T+second
        for key in views:
            if second >= retry[key]:
                row = tape.source.read((*key, 0))
                assert row["state"] != "failed"
                retry[key] = max(second+1, (row["retry"]+999)//1000-T)
                until[key] = 0
                for game in row["games"]:
                    assert clock()*1000 < game["until"] <= game["stamp"]+90_000
                    for quote in game["markets"]:
                        assert clock()*1000 < quote["until"] <= min(quote["seen"]+25_000, game["until"])
                        until[key] = max(until[key], quote["until"])
            visible[key] += int(clock()*1000 < until[key])
    gamma = [t for times in tape.discovery.values() for t in times]
    count = {k: len(tape.discovery[k]) for k in views}
    gap = {k: max(b-a for a, b in zip(times, times[1:])) for k, times in tape.discovery.items()}
    print("listing counts", count, "visible %", {k: round(v/72, 1) for k, v in visible.items()},
          "largest interval", gap, "peak hour/minute", peak(gamma, 3600), peak(gamma+tape.books, 60))
    assert peak(gamma, 3600) <= 210 and peak(gamma+tape.books, 60) <= 40
    assert min(visible[k] for k in primary) >= 7200*.88
    assert max(count[k] for k in primary)-min(count[k] for k in primary) <= 2
    # At most one and a half score windows even through rolling-hour turn.
    assert max(gap[k] for k in primary) <= 135
    assert min(visible[k] for k in extra) >= 7200*.25
    assert max(gap[k] for k in extra) <= 330
