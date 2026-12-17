"""The roster is five. More than four supplied teammate slots are ambiguous."""
import copy
import math

import pytest

import grader


def _grade(mates, rating=1.06, **overrides):
    inputs = dict(prop="kills", line=28.5, line_type="standard", scope="12", maps_played=35, sample_maps=42,
                  kpr=.68, hs_pct=51., rating=rating, teammate_ratings=mates, sniping=0, roster_confirmed=True,
                  p_team_market=.52, market_quality="HARD", bo=3, recent_avg=29., recent_median=29.,
                  recent={"n": 10, "overs": 5},
                  perf={"version": "perf-2", "lambda": 29.1, "sd": 6.6, "rate": .68, "opp_factor": 1.,
                        "rounds_per_map": 21.5, "data_quality": "ok"})
    inputs.update(overrides)
    before = copy.deepcopy(inputs)
    grade = grader.grade_leg(inputs)
    assert inputs == before
    return grade


@pytest.mark.parametrize("mates", [
    [1.1, 1.2, 1.3, 1.4, 1.5], [1.1, 1.2, 1.3], [1.1, 1.2, 1.3, 1.4, None],
    *[[1.1, 1.2, 1.3, v] for v in (None, False, 0., -1., "1.0", math.nan, math.inf)],
])
def test_ambiguous_or_invalid_teammates_do_not_create_a_rank(mates):
    g = _grade(mates)
    assert g["detail"]["rank"] is None
    assert g["detail"]["role_mult"] == 1.
    assert g["detail"]["role"].startswith("unconfirmed")
    assert "Role unconfirmed - 0% role adjustment" in g["flags"]


@pytest.mark.parametrize("rating", [None, True, 0., -1., "1.0", math.nan, math.inf])
def test_invalid_player_cannot_be_ordered(rating):
    assert _grade([.9, 1., 1.1, 1.2], rating)["detail"]["rank"] is None


def test_valid_and_igl_paths_are_unchanged():
    assert _grade([.9, 1., 1.1, 1.2])["detail"]["rank"] == 3
    assert _grade([1.1, 1.2, 1.3, 1.4])["detail"]["rank"] == 5
    assert _grade([.9, 1., 1.06, 1.06])["detail"]["rank"] == 1
    igl = _grade([1.1] * 5, is_igl=True)["detail"]
    assert igl["rank"] is None and igl["role_mult"] == grader.CONFIG["role_igl"]


def test_unknown_rank_does_not_change_perf_forecast_or_stakes():
    unconfirmed = _grade([])
    oversized = _grade([1.1, 1.2, 1.3, 1.4, 1.5])
    for k in ("p_more", "p_less", "lambda_final", "grade", "grade_less", "units", "units_less", "probs_raw"):
        assert oversized.get(k) == unconfirmed.get(k)
