"""Expiry is checked exactly where a shared listing enters the candidate set."""
import pytest

import grade_every as g
import nfl_listing_prices as exact
from tests.test_comparison_prices_1221 import seed, T


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("field, flag", [
    ("offer", {"expires_at": T}),
    ("offer", {"available": False}),
    ("offer", {"withdrawn": True}),
    ("event", {"lock_utc": T}),
    ("event", {"status": "cancelled"}),
    ("scout", {"donor_until": T}),
    ("row", {"history_until": T}),
])
def test_expired_anchor_cannot_enter_direct_or_shared_paths(sport, field, flag):
    _, _, rec = seed(sport)
    rec["market"]["stat"] = "assists" if sport == "nba" else "rec"
    read = g.Read(sport, rec["market"]["stat"], "")
    direct = exact.Matches(None, sport)
    direct.collect(rec, read, T)
    assert len(direct.anchors) == 1
    (rec if field == "row" else rec[field]).update(flag)
    direct = exact.Matches(None, sport)
    direct.collect(rec, read, T)
    assert not direct.anchors
    assert read.add(rec, T, shared=True) is False


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_only_same_shared_read_skips_second_deadline_parse(monkeypatch, sport):
    _, _, rec = seed(sport)
    rec["market"]["stat"] = "assists" if sport == "nba" else "rec"
    read = g.Read(sport, rec["market"]["stat"], "")
    calls = []
    deadline = g._donor_until
    def count(row, now):
        calls.append(now)
        return deadline(row, now)
    monkeypatch.setattr(g, "_donor_until", count)
    matches = exact.Matches(None, sport)
    assert read.add(rec, T, shared=True)
    matches.collect(rec, read, T, _from_shared_add=True)
    assert matches.anchors and calls == [T]
    matches.collect(rec, read, T + 1)
    assert calls == [T, T + 1]
