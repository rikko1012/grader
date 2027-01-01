"""A slate too large for the ordinary pass gets the job's spare seconds, at most once per 15 minutes, and rests in between."""
import json
from types import SimpleNamespace

import pytest

from sports import listed_research as lr
from sports.tests.test_listing_continuity_1213 import base, line, NOW  # noqa: F401
from sports.tests.test_history_recovery_1226 import both, note


@pytest.fixture()
def big(base, monkeypatch):  # noqa: F811
    root, _ = base
    monkeypatch.setenv("SPORTS_RESEARCH_SHARE_1213", "1")
    monkeypatch.delenv("SPORTS_RESEARCH_LONG_0101", raising=False)
    costs, clock = {"nba": 7., "nfl": 20.}, [0.]
    monkeypatch.setattr(lr, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def compute(db, sport, rows, now, deadline, **kw):
        if clock[0] + costs[sport] > deadline:
            clock[0] = max(clock[0], deadline)
            raise TimeoutError
        clock[0] += costs[sport]
        return {lr.binding(sport, rows[0]): ["77", [], None]}

    monkeypatch.setattr(lr, "compute", compute)

    def go(t, spare=45.):
        clock[0] = 0.
        both(root, NOW + t)
        got = lr.run(root, NOW + t, spare=spare)
        return got, clock[0]
    return root, costs, go


def runs(go, start, n, **kw):
    return [go(start + 60 * i, **kw) for i in range(n)]


def test_the_large_slate_publishes_then_rests_then_returns(big):
    root, _, go = big
    first = runs(go, 0, 4)
    assert any(got.get("nfl") == 1 for got, _ in first)                       # it never did before
    assert max(spent for _, spent in first) <= lr.LONG_S
    assert note(root)["nfl"].get("slow") is True
    at = json.loads((root / "listed-nfl-stats.json").read_text())["at"] - NOW
    for got, spent in runs(go, at + 60, 13):
        assert got["nfl"] in ("resting", "current") and spent <= 11           # the other league keeps its ordinary pass
    later = runs(go, at + lr.LONG_AFTER_S, 2)
    assert later[0][0]["nfl"] == 1 and later[0][1] <= lr.LONG_S
    assert json.loads((root / "listed-nfl-stats.json").read_text())["at"] - NOW == at + lr.LONG_AFTER_S


def test_never_more_than_the_caller_has(big):
    root, _, go = big
    for got, spent in runs(go, 0, 5, spare=15.):
        assert got["nfl"] == "TimeoutError" and spent <= 15


def test_switched_off_or_no_spare_is_the_old_pass(big, monkeypatch):
    root, _, go = big
    for got, spent in runs(go, 0, 4, spare=None):
        assert got["nfl"] == "TimeoutError" and spent <= 11
    monkeypatch.setenv("SPORTS_RESEARCH_LONG_0101", "0")
    for got, spent in runs(go, 300, 4):
        assert got["nfl"] == "TimeoutError" and spent <= 11


def test_a_slate_that_fits_again_takes_ordinary_turns(big):
    root, costs, go = big
    runs(go, 0, 4)
    costs["nfl"] = 4.
    runs(go, 1200, 1)
    assert "slow" not in note(root)["nfl"]


def test_an_unexpected_error_names_its_place_and_nothing_else(big, monkeypatch):
    root, _, go = big

    def broken(*a, **k):
        raise TypeError("Some Player 12.5")

    monkeypatch.setattr(lr, "compute", broken)
    got, _ = go(0)
    seen = note(root)["nfl"]
    assert got["nfl"] == "TypeError" and seen["where"][-1].startswith("test_research_long_0101.py:")
    assert "Some Player" not in json.dumps(note(root))
