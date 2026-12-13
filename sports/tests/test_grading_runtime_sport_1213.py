"""Sports admin status uses the same gates as live models without writing to stores."""

import json
from types import SimpleNamespace

from sports import api_model, web


def test_owner_route_only(monkeypatch):
    k = "/api/sports/admin/model/*"
    assert web.ROUTES[k][1] == web.ADMIN
    req = SimpleNamespace(role="member", rest="grading-runtime")
    assert api_model.admin_model(req)[0] == 403
    req.role = "admin"
    monkeypatch.setenv("SCOUT_NEWSPORTS_EVAL_ARTIFACT", "secret-for-test")
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "1")
    monkeypatch.setenv("SPORTS_NFL_PMF_CAP", "0")
    status, baseline = api_model.admin_model(req)
    assert status == 200 and "secret-for-test" not in json.dumps(baseline)
    assert baseline["flags"]["member.nhl"] and not baseline["flags"]["nfl.pmf_cap"]
    assert baseline["versions"]["new"] == "ns-base-3"
    monkeypatch.setenv("SPORTS_NFL_PMF_CAP", "1")
    doc = api_model.admin_model(req)[1]
    assert doc["flags"]["nfl.pmf_cap"] and doc["policy_hash"] != baseline["policy_hash"]
