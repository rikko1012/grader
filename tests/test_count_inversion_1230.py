"""The inverse uses the same 24 count probabilities as independent forward calls."""
import pytest

import grade_every as ge


@pytest.mark.parametrize("sport,stat", [("nba", "assists"), ("nfl", "rec"), ("nfl", "q5_rush")])
@pytest.mark.parametrize("spread", ["1", "0"])
def test_prepared_count_inverse_preserves_each_step(monkeypatch, sport, stat, spread):
    monkeypatch.setenv("SCOUT_NFL_REC_SPREAD", spread)
    for line in (0., .5, 1., 1.5, 3., 4.5, 6.5, 7., 8.5, 11.):
        if not ge._counts(line, sport, stat, ""):
            continue
        for target in (.005, .27, .499, .5, .64, .995):
            lo, hi = (0., ge._SEGMENTS[stat]) if stat in ge._SEGMENTS else (.01, max(4., line * 4 + 4))
            for _ in range(24):
                mid = (lo + hi) / 2
                if ge._over(mid, line, sport, stat, "") < target:
                    lo = mid
                else:
                    hi = mid
            assert ge._centre(target, line, sport, stat, "") == (lo + hi) / 2
