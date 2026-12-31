"""A repeated timestamp is never permission to reuse a quote, a hold, or its price."""
from datetime import datetime, timezone

import pytest

import grade_every as ge
from tests.test_grade_every_1223 import NOW, body, row


def stamp(when):
    return datetime.fromtimestamp(when, timezone.utc).isoformat().replace("+00:00", "Z")


def sample(sport, book="fanduel", i=1):
    r = row(i, sport=sport, app=book, over=1.8, under=2.1)
    r["offer"]["seen_at"] = stamp(NOW - 20)
    r["event"].update(start_utc=stamp(NOW + 2000), lock_utc=stamp(NOW + 1900))
    return r


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("section,change,shared", [
    ("offer", {"seen_at": stamp(NOW + .001)}, False),
    ("offer", {"seen_at": stamp(NOW - 1800)}, False),
    ("offer", {"seen_at": "badZ"}, False),
    ("offer", {"seen_at": "2026-12-21T15:03:00"}, False),
    ("offer", {"age_s": 10}, False),
    ("offer", {"expires_at": stamp(NOW + 30)}, False),
    ("offer", {"available": False}, True),
    ("offer", {"withdrawn": True}, True),
    ("event", {"lock_utc": stamp(NOW)}, False),
    ("event", {"lock_utc": None}, False),
    ("event", {"start_utc": stamp(NOW - 2)}, False),
    ("event", {"status": "closed"}, True),
    ("scout", {"donor_until": NOW - 1}, True),
    ("scout", {"stake_until": NOW + 8}, True),
    ("scout", {"hold": {"code": "price_old"}}, True),
    ("scout", {"forecast_at": stamp(NOW + 3)}, True),
    ("market_chance", {"seen_at": stamp(NOW - 2), "expires_at": stamp(NOW + 7)}, True),
])
def test_publication_clock_leaves_every_independent_guard_in_place(monkeypatch, sport, section, change, shared):
    first, second = sample(sport), sample(sport, i=2)
    second[section] = dict(second[section] or {}, **change)
    second["offer"]["over"]["price"] = 2.2
    cache = {}
    saved = ge._observation(first, sport, NOW, cache)
    clock = ge._observation(second, sport, NOW, cache)
    assert saved and (clock is saved) == shared
    assert ge._price_input(second, NOW, clock) == ge._price_input(second, NOW)
    assert ge._poll_horizon(second, NOW, float("inf"), clock) == ge._poll_horizon(second, NOW, float("inf"))
    assert ge._donor_until(second, NOW, clock) == ge._donor_until(second, NOW)
    wire = body(first, second, sport=sport)
    def run():
        proof = {}
        output, reads, grades = ge.build(sport, wire, now=NOW, funding=proof)
        return output, grades, proof, {k: (r.donor_until, r.exchange_until, r.own) for k, r in reads.items()}
    actual = run()
    monkeypatch.setattr(ge, "_observation", lambda *args: None)
    assert actual == run()


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_source_game_and_clock_are_never_interchangeable(sport):
    cache = {}
    source = sample(sport)
    exchange = sample(sport, "kalshi")
    locked = sample(sport)
    locked["event"]["lock_utc"] = stamp(NOW + 10)
    normal, short, early = (ge._observation(r, sport, NOW, cache) for r in (source, exchange, locked))
    assert len(cache) == 3
    assert normal.until == NOW + 1780
    assert short.until == NOW + 280
    assert early.until == NOW + 10 and early.price_until == normal.price_until
    expired_lock = ge._observation(locked, sport, NOW + 10, cache)
    expired_quote = ge._observation(exchange, sport, NOW + 280, cache)
    assert expired_lock.until == NOW + 10 and expired_lock.poll_until == NOW + 1780
    assert expired_quote.until == NOW + 280 and expired_quote.poll_until == NOW + 1900
    assert ge._donor_until(exchange, NOW + 280, expired_quote) == 0
    assert ge._price_input(exchange, NOW + 280, expired_quote)[2] is False
