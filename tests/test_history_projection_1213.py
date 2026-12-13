from copy import deepcopy

import workspace_h2h
import workspace_points
import workspace_newsports as ns


def test_point_never_supplies_a_grade_chance_pick_or_unoffered_side():
    point = {"model":"history-p1","projection":18,"n":8,"through":"2026-12-10"}
    r = {"scout":{"grade":None,"projection":None}, "event":{"status":"scheduled"},
         "offer":{"line":15,"over":{"offered":True},"under":{"offered":False}},
         "player":{"opponent":"SJS"}}
    before = deepcopy(r)
    for flag in [{"side":"over"},{"projection":12},{"chance_withheld":True},{"grade":"A"},{"p_side":.7}]:
        copy = dict(r,scout=flag)
        workspace_points.attach(copy,point)
        assert "point_estimate" not in copy
    workspace_points.attach(r,point)
    assert r == dict(before,point_estimate=point)
    doc = workspace_h2h.enrich({"record":r,"h2h":{"opponent":"SJS","n":2,"avg":24}})
    assert doc["matchup_estimate"]==19
    assert r == dict(before,point_estimate=point)


def test_newsports_display_checks_binding_and_dates():
    p = {"model":"history-p1","projection":18,"n":3,"through":"2026-12-10"}
    row = {"row_id":"rid","no_forecast":"stat_not_graded",
           "offer":{"platform":"underdog","event_id":"cfb:ud:e","player_id":"cfb:ud:p",
                    "stat":"rec_yds","scope":"full_game","line":17.5,"start":"2026-12-14T03:00:00Z",
                    "observed_at":"2026-12-12T01:50:00Z","revision":"abc","sides":{"over":{}}},
           "quote":{"evaluated_at":"2026-12-12T02:00:00Z"},
           "research_log":{"player_id":"cfb:espn:p","event_id":"cfb:espn:e","stat":"rec_yds","scope":"full_game",
                           "point":p,"games":[["cfb:espn:"+str(i),f"2026-12-{i:02d}T01:00:00Z","UT",18] for i in (10,8,1)]}}
    rec = ns._record(row,"cfb")
    assert rec["point_estimate"] == p and rec["scout"]["side"] is None and not rec["slip_ok"]
    assert rec["offer"]["over"]["offered"] and not rec["offer"]["under"]["offered"]
    for change in ({"scope":"first_half"},{"stat":"rec"},{"point":dict(p,n=10)},{"point":dict(p,through="2026-12-11")}):
        assert "point_estimate" not in ns._record(dict(row,research_log=dict(row["research_log"],**change)),"cfb")
