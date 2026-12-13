from copy import deepcopy
import math
import pytest

from workspace_h2h import enrich, h2h


def card():
    rows = [dict(date="2026-12-09", event_id=e, opponent="X", value=v)
            for e,v in ((1,21),(1,21),(2,19))]
    return dict(record=dict(sport="cod", player=dict(opponent="X"), offer=dict(line=34),
                            market=dict(stat="kills",period="maps1_2"), scout=dict(projection=32)),
                h2h=h2h(rows,"X",34), map_mix=[dict(position=i,choices=[dict(weight=1.,mean=18.)]) for i in (1,2)])


def test_opponent_and_map_weighting_are_independent_and_do_not_change_model():
    d = card()
    control = deepcopy(d)
    a = enrich(d)
    assert d == control and a["h2h"]["n"] == 2
    assert a["map_estimate"] == 36 and a["matchup_estimate"] == 30
    assert enrich(dict(d,map_mix=[]))["matchup_estimate"] == 30
    assert "map_estimate" not in enrich(dict(a,map_mix=[]))
    assert "matchup_estimate" not in enrich(dict(a,h2h=None))
    a["record"]["market"]["stat"]="kd"
    assert "map_estimate" not in enrich(a)


def test_rounded_average_is_never_used_if_underlying_result_is_available():
    d = card()
    d["record"]["scout"]["projection"] = 1.01
    d["h2h"] = h2h([dict(opponent="X",value=1.147) for _ in range(8)], "X", 1.05)
    assert d["h2h"]["avg"] == 1.1 and enrich(d)["matchup_estimate"] == 1.07


@pytest.mark.parametrize("weight",[None,-.2,.8,1.2,True,math.nan,math.inf])
def test_no_unbalanced_map_averages(weight):
    d = card()
    d["map_mix"][0]["choices"][0]["weight"]=weight
    a = enrich(d)
    assert "map_estimate" not in a and a["matchup_estimate"] == 30


def test_stale_or_unavailable_forecasts_cannot_leave_old_comparisons():
    d = enrich(card())
    other = deepcopy(d)
    for bad in ("other","TBD",""):
        other["record"]["player"]["opponent"]=bad
        assert not enrich(other).get("h2h") and "matchup_estimate" not in enrich(other)
    d["record"]["scout"]["chance_withheld"]=True
    assert all(k not in enrich(d) for k in ("map_estimate","matchup_estimate"))
    d["record"]["scout"]={"projection":23}
    d["h2h"]["series"][0]["value"]=False
    assert "matchup_estimate" not in enrich(d)
