"""Unit tests for sports.model.sm3_residual (NBA & NFL sm3-1 anchored residual layer)."""
import math

import pytest

from sports.model import sm3_residual


def test_sm3_flag_default_off_in_tests_and_toggles(monkeypatch):
    monkeypatch.delenv("SPORTS_SM3_RESIDUAL", raising=False)
    assert sm3_residual.enabled() is False
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", "1")
    assert sm3_residual.enabled() is True
    monkeypatch.setenv("SPORTS_SM3_RESIDUAL", "0")
    assert sm3_residual.enabled() is False


def test_sm3_nba_assists_and_points_shift_and_preserve_push():
    # NBA assists: higher line and more rest lower P(Over)
    po_lo, pu_lo, pp_lo, ok1 = sm3_residual.adjust_probs("nba", "assists", 4.5, {"rest_days": 1.0}, 0.50, 0.45, 0.05)
    po_hi, pu_hi, pp_hi, ok2 = sm3_residual.adjust_probs("nba", "assists", 9.5, {"rest_days": 4.0}, 0.50, 0.45, 0.05)
    assert ok1 and ok2
    assert math.isclose(pp_lo, 0.05) and math.isclose(pp_hi, 0.05)
    assert math.isclose(po_lo + pu_lo + pp_lo, 1.0)
    assert po_lo > po_hi

    # NBA points: season avg well above line -> mean-reversion lowers P(Over)
    po_a, _, _, ok_a = sm3_residual.adjust_probs("nba", "points", 20.5, {"rest_days": 2.0, "szn_pts": 18.0, "l5_pts": 18.0}, 0.52, 0.48, 0.0)
    po_b, _, _, ok_b = sm3_residual.adjust_probs("nba", "points", 20.5, {"rest_days": 2.0, "szn_pts": 26.0, "l5_pts": 28.0}, 0.52, 0.48, 0.0)
    assert ok_a and ok_b
    assert po_a > po_b


def test_sm3_nba_rebounds_and_threes_preserve_side():
    for st in ("rebounds", "threes"):
        po, pu, pp, ok = sm3_residual.adjust_probs("nba", st, 6.5, {}, 0.70, 0.30, 0.0)
        assert ok
        assert po > 0.5 and po < 0.70
        assert math.isclose(po + pu + pp, 1.0)


@pytest.mark.parametrize("stat", sm3_residual.NFL_STATS)
def test_sm3_nfl_veteran_prior_n_reduces_over_bias(stat):
    po_rookie, pu_r, pp_r, ok_r = sm3_residual.adjust_probs("nfl", stat, 50.5, {"prior_n": 3}, 0.50, 0.50, 0.0)
    po_vet, pu_v, pp_v, ok_v = sm3_residual.adjust_probs("nfl", stat, 50.5, {"prior_n": 50}, 0.50, 0.50, 0.0)
    assert ok_r and ok_v
    assert po_rookie > po_vet
    assert math.isclose(po_rookie + pu_r + pp_r, 1.0)
    assert math.isclose(po_vet + pu_v + pp_v, 1.0)


def test_sm3_unmapped_league_or_stat_is_noop():
    po, pu, pp, ok = sm3_residual.adjust_probs("soccer", "shots", 1.5, {}, 0.60, 0.40, 0.0)
    assert not ok and (po, pu, pp) == (0.60, 0.40, 0.0)
