"""Demand pacing and shared CLOB transport. All calls use local tapes."""
from collections import Counter
from functools import partial
from types import SimpleNamespace

import pytest

import polymarket_ml
import workspace_desk_live as live
import workspace_desk_poly as poly
from workspace_desk_budget import Busy
from tests import test_desk_live_0101 as p
from tests.test_desk_live_budget_0101 import KEY, T, Traffic, clock, peak  # noqa: F401


def reader(tape, clock):
    return live._Source("polymarket", tape.poly, clock=clock, spawn=p.Immediate)


@pytest.mark.parametrize("n", [5, 14])
def test_two_hours_of_visible_leagues_share_capacity(clock, n):
    """Honor returned check times. Count a visible quote only until the earlier
    actual deadline. One check per distinct view, not one send per viewer.
    """
    tape = Traffic(clock)
    source = reader(tape, clock)
    selected = poly.SUPPORTED[:n]
    seen = Counter()
    original = tape.listing
    def listing(sport, offset):
        seen[sport] += 1
        return original(sport, offset)
    tape.listing = listing
    retry, until = Counter(), Counter()
    live_seconds = {s: [0]*12 for s in selected}
    for second in range(7200):
        clock.t = T+second
        for sport in selected:
            if second >= retry[sport]:
                row = source.read((sport, 0, 0))
                assert row["state"] != "failed"
                retry[sport] = max(second+1, (row["retry"]+999)//1000-T)
                until[sport] = 0
                for game in row["games"]:
                    assert clock()*1000 < game["until"] <= game["stamp"]+poly.STATUS_MS
                    for quote in game["markets"]:
                        assert clock()*1000 < quote["until"] <= min(quote["seen"]+poly.PRICE_MS, game["until"])
                        until[sport] = max(until[sport], quote["until"])
            live_seconds[sport][second//600] += int(clock()*1000 < until[sport])
    gamma, books = tape.sends["gamma"], tape.sends["books"]
    blocks = [sum(bucket)/(n*600) for bucket in zip(*live_seconds.values())]
    print(n, "leagues", dict(seen), "visible % by 10 min", [round(v*100, 2) for v in blocks],
          "max / hour", peak(gamma, 3600), "combined / minute", peak(gamma+books, 60))
    assert peak(gamma, 3600) <= 210 and peak(gamma+books, 60) <= 40
    assert set(seen) == set(selected) and max(seen.values())-min(seen.values()) <= 2
    assert min(seen.values()) >= (80 if n==5 else 27)
    assert min(blocks) >= (.94 if n==5 else .24)
    assert all(min(buckets)>0 for buckets in live_seconds.values())
    assert len(poly._GAMES) <= 12 and len(source.recent) <= 16


def test_hourly_window_stops_only_gamma_and_preserves_exact_expiry(clock):
    tape = Traffic(clock)
    source = reader(tape, clock)
    first = source.read(KEY)["games"][0]
    poly._SENDS.extend([T]*209)
    assert poly._BUDGET.next_attempt(clock(), hourly=poly._SENDS) == T+3600
    assert poly._BUDGET.next_attempt(clock()) <= T
    clock.t += 47
    fresh = source.read(KEY)["games"][0]
    assert first["stamp"] == fresh["stamp"] and first["until"] == fresh["until"]
    assert fresh["markets"][0]["seen"] > first["markets"][0]["seen"]
    clock.t = first["until"]/1000
    waiting = source.read(KEY)
    assert waiting["state"] == "waiting" and waiting["retry"] == (T+3600)*1000
    assert not waiting["games"] and tape.sends["gamma"] == [T]
    clock.t = T + 3600
    assert source.read(KEY)["games"][0]["markets"]


def test_local_busy_preserves_a_checked_pair_without_changing_its_timestamp(clock):
    tape = Traffic(clock)
    source = reader(tape, clock)
    old = source.read(KEY)
    def lost_race(sport, **kw):
        def deny(*args, **kwargs):
            raise Busy("Local capacity used between admission and sending")
        return poly.fetch(sport, get=deny, post=deny, **kw)
    source.fetch = lost_race
    clock.t += 15
    reused = source.read(KEY)
    assert reused["checked"] == old["checked"] and reused["games"] == old["games"]
    assert reused["state"] == "waiting"
    clock.t = old["games"][0]["markets"][0]["until"]/1000
    assert not source.read(KEY)["games"][0]["markets"]
    clock.t = old["games"][0]["until"]/1000
    assert not source.read(KEY)["games"]


def test_new_listing_replaces_a_valid_pair_even_if_books_cannot_dispatch(clock):
    tape = Traffic(clock)
    source = reader(tape, clock)
    assert source.read(KEY)["games"][0]["markets"]
    clock.t += 15
    old = source.read(KEY)["games"][0]["markets"][0]
    clock.t = T+poly.DISCOVERY_S
    assert old["until"] > clock()*1000
    def denied(sport, **kw):
        def busy(*args, **kwargs):
            raise Busy("Local capacity used")
        return poly.fetch(sport, get=p.responder(p.Reply(tape.listing(sport, 0), clock())), post=busy, **kw)
    source.fetch = denied
    fresh = source.read(KEY)
    assert fresh["checked"] == clock()*1000 and fresh["delayed"]
    assert not fresh["games"][0]["markets"]


@pytest.mark.parametrize("first", ["legacy", "desk"])
@pytest.mark.parametrize("status", [403, 429, 503])
def test_clob_cooldown_runs_in_both_directions(clock, monkeypatch, first, status):
    monkeypatch.setattr(poly, "moneyline_books", partial(poly.moneyline_books, now=clock))
    tape, calls = Traffic(clock), []
    def post(url, **kwargs):
        assert url == poly._BOOKS and kwargs["allow_redirects"] is False
        calls.append(clock())
        return p.Reply(None, clock(), status, **{"Retry-After":"601"})
    def legacy():
        return polymarket_ml.fetch_books(["104"], SimpleNamespace(post=post))
    if first == "legacy":
        with pytest.raises(RuntimeError):
            legacy()
        with pytest.raises(Busy):
            tape.poly("nba", offset=0, page=0, now=clock)
        assert calls == [T] and not tape.sends["gamma"] and not tape.sends["books"]
    else:
        tape.fail, tape.retry, tape.code = "books", "601", status
        assert tape.poly("nba", offset=0, page=0, now=clock)["delayed"]
        with pytest.raises(Busy):
            legacy()
        assert not calls
    assert poly._BUDGET.until == T+601
