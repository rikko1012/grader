"""The audit freezes one forecast per player and uses outcome availability, not row order."""
from collections import Counter, defaultdict

import pytest

from research import member_calibration as ca


def row(**kw):
    return dict(dict(
        sport="nba", model_version="n1", event_id="101", player_id="p1", stat="points", period="full_game",
        line_type="standard", line="20", line_key="pp1", model_p_over=".48", model_p_under=".32",
        model_p_push=".2", model_side="over", line_first_seen_at="2026-11-01T09:50:00Z",
        forecast_at="2026-11-01T10:00:00Z", start_utc="2026-11-01T12:00:00Z",
        settled_at="2026-11-01T15:00:00Z", platform="prizepicks", sides_offered='["under","over"]',
        sides_offered_basis="recorded", result_over="win", actual="23", model_projection="22"), **kw)


def test_multiple_books_do_not_increase_event_weight_and_push_cant_be_swapped():
    lines = [row(),row(platform="underdog",forecast_at="2026-11-01T10:01:00Z")]
    for order in [lines,lines[::-1]]:
        g=ca.audit(order)["sports"]["nba"]["all"]
        assert g["n"]==1 and g["original"]["confidence"]==pytest.approx(.6)
        assert g["projection_mae"]==1 and g["line_mae"]==3
    a=ca.audit([row(actual=20,result_over="push"),lines[1]])
    assert not a["sports"]["nba"]["all"] and a["counts"]["nba"]["push"]==1


def test_assumed_sides_separate_from_source_and_unknowns_hold():
    r = row(sides_offered_basis="rule: PrizePicks standard lines")
    assert ca.audit([r])["sports"]["nba"]["all"]["direct"]==0
    for bad in (row(sides_offered_basis="imputed"),row(model_p_push=.3),row(model_side="under"),
                row(sides_offered='["over"]'),row(actual=14),row(model_p_under="NaN"),
                row(source_outcome_disagree="true"),row(forecast_at="2026-11-02T10:00:00Z")):
        assert ca.audit([bad])["sports"]["nba"]["all"] is None


def test_clockless_can_describe_but_not_train():
    rows=[row(event_id=str(i),settled_at="") for i in range(110)]
    g=ca.audit(rows)["sports"]["nba"]
    assert g["all"]["n"]==110 and g["matched"] is None


def test_future_outcomes_cannot_affect_probability_and_versions_do_not_mix():
    rows=[row(event_id=str(i),model_p_over=.6 if i%3 else .55,model_p_under=.4 if i%3 else .45,
              model_p_push=0,result_over="win" if i%2 else "loss", actual=21 if i%2 else 19)
          for i in range(110)]
    future=row(event_id="999",forecast_at="2026-11-03T10:00:00Z",
               start_utc="2026-11-03T12:00:00Z",settled_at="2026-11-03T14:00:00Z")
    def predicted(rr):
        pairs=ca.forward(ca.collect(rr,defaultdict(Counter)))
        return [(s.event,x) for s,x in pairs if x is not None]
    pred=predicted(rows+[future])
    assert len(pred)==1 and pred[0][0]=='999'
    assert predicted(rows+[{**future,"actual":19,"result_over":"loss"}])==pred
    assert predicted([future]+rows[::-1])[0][1] == pytest.approx(pred[0][1])
    for k in ("model_version","sport","period","stat"):
        assert not predicted(rows+[{**future,k:"nfl"}])
    # Outcomes finalized after that day's cutoff must stay unavailable.
    assert not predicted([{**r,'settled_at':'2026-11-03T00:00:00Z'} for r in rows]+[future])
