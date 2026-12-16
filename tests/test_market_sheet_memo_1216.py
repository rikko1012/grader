"""Repeated two-way odds can share arithmetic, never a line's eligibility or evidence."""
import json

import pytest

import workspace_markets as wm
from gradecore import devig


NOW = 1_800_000_000
BOOKS = [("fanduel", 1.91, 1.91), ("betrivers", 1.88, 1.96), ("hardrockbet", 2.10, 1.78)]


def _group(line, books, age):
    rec = {"event": {"id": "nba:espn:1", "start_utc": NOW + 1800}, "player": {"key": "p1"},
           "market": {"stat": "points", "period": "full_game"}, "offer": {"line": 24.5, "platform": "prizepicks"}}
    variant = "main" if line == 24.5 else "alternate"
    quotes = [wm._quote(book, over, under, NOW - age, "fixture", variant=variant) for book, over, under in books]
    return {"line": line, "recs": [rec], "quotes": quotes}


@pytest.mark.parametrize("count", [2, 3])
def test_only_exact_solver_inputs_are_shared_within_one_sheet(monkeypatch, count):
    books = BOOKS[:count]
    groups = {line: _group(line, books, age) for line, age in [(24.5, 60), (25.5, 90), (26.5, 120)]}
    # A tiny movement rounds to the same display price. It still gets its own solve.
    groups[26.5]["quotes"][0]["over"] += 0.00001
    monkeypatch.setattr(wm, "groups", lambda *_: groups)
    real, calls = devig.worst_case, []

    def counted(prices, side):
        calls.append((*prices, side))
        return real(prices, side)

    monkeypatch.setattr(devig, "worst_case", counted)
    expected = {(q["over"], q["under"], side) for g in groups.values() for q in g["quotes"] for side in (0, 1)}
    for _ in range(2):
        calls.clear()
        doc = wm.sheet(None, "nba", NOW)
        assert set(calls) == expected and len(calls) == len(expected)
    if count == 2:
        assert doc["excluded"][wm.NO_CONSENSUS] == 12
        assert not doc["ev"] and not doc["closest"]
    else:
        priced = doc["ev"] + doc["closest"]
        assert {(r["line"], r["line_type"], r["age_s"]) for r in priced} == {
            (24.5, "standard", 60), (25.5, "alternate", 90), (26.5, "alternate", 120)}
        assert all(r["independent_books"] == 2 for r in priced)

    # Compare all values, ordering, exclusions and ages to the uncached computation.
    monkeypatch.setattr(wm, "lru_cache", lambda **kwargs: lambda fn: fn)
    assert json.dumps(doc) == json.dumps(wm.sheet(None, "nba", NOW))


def test_same_odds_do_not_restore_a_stale_rival_or_duplicate_family(monkeypatch):
    groups = {line: _group(line, BOOKS, 60) for line in (24.5, 25.5, 26.5)}
    groups[25.5]["quotes"][-1]["seen"] = NOW - wm.CONSENSUS_MAX_AGE_S - 1
    groups[26.5]["quotes"][-1]["book"] = "oddsapi:fanduel"
    monkeypatch.setattr(wm, "groups", lambda *_: groups)
    doc = wm.sheet(None, "nba", NOW)
    priced = doc["ev"] + doc["closest"]
    assert {r["line"] for r in priced} == {24.5, 25.5}
    assert {r["book"] for r in priced if r["line"] == 25.5} == {"hardrockbet"}
    assert doc["excluded"][wm.NO_CONSENSUS] == 10
