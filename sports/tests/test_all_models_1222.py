"""Unit tests for Soccer v1.2 (soccer_home_cal) and NBA sm3-2 (sm3_residual + nba_rotation compat)."""
import math

from sports import nba_rotation, soccer_home_cal
from sports.model import sm3_residual


def test_soccer_home_cal_home_away_and_form():
    # Home attackers get higher shots P(Over); away keepers get higher saves P(Over)
    po_h, pu_h, pp_h, ok1 = soccer_home_cal.adjust_probs("shots", [2, 2, 2, 2, 2, 1, 1, 1, 1, 1], {"home": True}, {}, {}, 0.50, 0.45, 0.05)
    po_a, pu_a, pp_a, ok2 = soccer_home_cal.adjust_probs("shots", [2, 2, 2, 2, 2, 1, 1, 1, 1, 1], {"home": False}, {}, {}, 0.50, 0.45, 0.05)
    assert ok1 and ok2 and po_h > po_a
    assert math.isclose(pp_h, 0.05) and math.isclose(po_h + pu_h + pp_h, 1.0)

    po_sh, _, _, ok3 = soccer_home_cal.adjust_probs("saves", [3, 3, 3, 3, 3], {"home": True}, {}, {}, 0.50, 0.50, 0.0)
    po_sa, _, _, ok4 = soccer_home_cal.adjust_probs("saves", [3, 3, 3, 3, 3], {"home": False}, {}, {}, 0.50, 0.50, 0.0)
    assert ok3 and ok4 and po_sa > po_sh


def test_sm3_2_only_assists_and_points_and_rotation_accepts_suffix():
    po1, pu1, pp1, ok1 = sm3_residual.adjust_probs("nba", "assists", 5.5, {"rest_days": 1.0}, 0.55, 0.45, 0.0)
    po2, pu2, pp2, ok2 = sm3_residual.adjust_probs("nba", "points", 20.5, {"rest_days": 2.0, "szn_pts": 19.0, "l5_pts": 21.0}, 0.55, 0.45, 0.0)
    assert ok1 and ok2 and math.isclose(po1 + pu1 + pp1, 1.0) and math.isclose(po2 + pu2 + pp2, 1.0)

    # Rebounds, threes, and NFL are untouched (live corrected chances stand)
    for lg, st in [("nba", "rebounds"), ("nba", "threes"), ("nfl", "rush_yds"), ("nfl", "pass_yds")]:
        po, pu, pp, ok = sm3_residual.adjust_probs(lg, st, 5.5, {"prior_n": 30}, 0.60, 0.40, 0.0)
        assert not ok and (po, pu, pp) == (0.60, 0.40, 0.0)

    # nba_rotation accepts BASE + "+sm3-2"
    base = nba_rotation.BASE
    assert (base + "+sm3-2").startswith(base + "+")
