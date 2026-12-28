"""Changing a listed log must never manufacture a research stake."""
from copy import deepcopy
import pytest
import every_track
import grade_every as g
from tests.test_display_stake_history_1226 import EMPTY, on, shown  # noqa: F401
from tests.test_grade_every_1223 import hist, row
from tests.test_held_empty_stake_1226 import findings


def source(lg, app, sample):
    return row(sport=lg, app=app, stat="fantasy_points", history=sample,
               inventory_only=True, research_only=True, slip_ok=False, view_only=False,
               scout={"read_rev":"line-only","hold":{"short":"Research","reason":"No forecast"}})


@pytest.mark.parametrize("sport", ["nba","nfl"])
@pytest.mark.parametrize("app", ["underdog", "prizepicks"])
@pytest.mark.parametrize("count", [0, 3, 10])
def test_history_restoration_is_not_a_stake(sport, app, count):
    r = source(sport, app, hist(count, 2, 9.) if count else EMPTY)
    before = deepcopy(r)
    b = shown(r)
    for rec in (b, g.view(r), g.view(b)):
        s=rec["scout"]
        assert s["units"] == s["units_model"] == 0
        if count:
            assert s.get("p_side") and s["grade"]
            assert s["validation"]["label"] == "Research grade"
        else:
            assert s["side"] is s["grade"] is s["p_side"] is None
            assert s["hold"]["code"] == "no_side"
            assert s["validation"]["label"] == "Research only"
        assert s["no_stake"] == ("unmatched_forecast" if count else "missing_history")
        assert rec["slip_ok"] is False and rec["research_only"] is True
        assert "unsupported_stakes" not in findings(rec)
        assert every_track._personal_only(rec) is bool(count)  # no suggested side to track with no data
        assert "0U" in s["stake_reason"] and "0.5U" not in s["stake_reason"]
    assert r == before
    assert b["history"] == r["history"] and b["offer"] == r["offer"]
    assert "unsupported_stakes" in findings(dict(b, scout=dict(b["scout"], units=.5)))


def test_pair_and_genuine_allocations_take_priority():
    r=source("nba","prizepicks",hist(15,5,13.))
    r["market"]["stat"]="pp_combo_109"
    assert shown(r)["scout"]["no_stake"]=="pair_research"
    for key,value in (("units_model",1.),("forecast_at","2026-12-24T12:00:00Z"),("read_rev","full-model-1")):
        s = source("nfl","underdog",hist(15,5,13.))
        s["scout"].update(units=1.)
        rec = dict(s, scout=dict(s["scout"],units_model=0.,ap="form"))
        s["scout"].update(units=None)
        s["scout"][key]=value
        assert g._supported_stake(rec,s)["scout"]["units"] == 1.
