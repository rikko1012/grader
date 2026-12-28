"""Only the warm full NBA replay may borrow spare scheduler time."""
import time

import pytest

from sports import auto_build_results as ab, results_public as rp
from sports.tests.test_auto_build_results_1215 import NOW


@pytest.mark.parametrize("league,rows,slack,enabled,expected", [
    ("nba", 3946, None, "1", 6),
    ("nba", 3946, 500, "0", 6),
    ("nba", 3946, -10, "1", 6),
    ("nba", 3946, 40, "1", 40),
    ("nba", 3946, 95, "1", 95),
    ("nba", 3946, 500, "1", 120),
    ("nba", 2048, 500, "1", 60),
    ("nfl", 3946, 500, "1", 60),
])
def test_worker_budget(monkeypatch, league, rows, slack, enabled, expected):
    monkeypatch.setenv("SPORTS_AB_RESUME_1215", enabled)
    sample = ab.Reliability(league, NOW, rp.BANDS)
    sample.scanned = rows
    seen = []
    monkeypatch.setattr(sample, "_units", lambda con, deadline: seen.append(deadline) or iter(()))
    start = time.monotonic()
    sample.result(None, until=None if slack is None else start + slack)
    assert len(seen) == 1
    assert start + expected <= seen[0] <= time.monotonic() + expected
