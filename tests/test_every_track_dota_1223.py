"""et-1 on Dota: a line only the every-line layer graded goes on a slip and into My picks with that grade, chance and stake; one whose
app rule Grader does not know says at once that it has no result."""
import json

import pytest

import every_track as et
import grade_every
import server
import workspace_api
from tests import test_dota_grades_on as dota
from tests.test_dota_forecast_show import journal, show  # noqa: F401  (fixtures)
from tests.test_every_track_1223 import mine
from tests.test_every_track_sports_1223 import every  # noqa: F401
from tests.test_workspace_all_sports import env  # noqa: F401
from tests.test_workspace_dota_ud import isolated, join_ud_threads, ud_loaded  # noqa: F401  (autouse there)


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("legacy", [True, False])
def test_a_dota_line_the_layer_graded_is_tracked_and_scored_only_by_a_known_rule(show, env, every, monkeypatch, known, legacy):  # noqa: F811
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0" if legacy else "1")
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
    records, snap = dota._http_snap(monkeypatch, show)
    for r in records:                                                        # the sport's own board left them without a pick
        r["scout"].update(side=None, grade=None, model_grade=None, p_side=None, p_over=None, p_under=None, units=None)
        r.update(slip_ok=False, research_only=True)
    if not known:
        for e in snap["estimates"].values():
            e["settle"] = dict(e["settle"], graded_by=None)
    snap["body"] = json.dumps(dict(json.loads(snap["body"]), records=records)).encode()
    workspace_api.reset()
    grade_every.reset()
    seen = [et.member_record(server, "dota", r, snap, personal=True) for r in records]
    assert all(r and r["scout"]["ap"] for r in seen)
    if legacy:
        assert all(r["scout"]["units"] > 0 for r in seen)
    else:
        assert all(et._personal_only(r) and r["scout"]["units"] == 0 for r in seen)
        assert not any(et.member_record(server, "dota", r, snap) for r in records)
    legs = [dict(dota.wire(r, r["scout"]["side"]), shown_p=r["scout"]["p_side"], shown_grade=r["scout"]["grade"], shown_units=r["scout"]["units"]) for r in seen]
    st, doc = dota.call(env, "POST", dota.API + "track", {"idem": "idem-dota-ap-1", "legs": legs, "entry_key": "underdog", "entry_type": "standard"}, user="u1")
    assert st == 200 and doc["ok"], doc
    got = [x for x in mine(env)["receipts"] if x["sport"] == "dota"]
    assert len(got) == 2
    for v in got:
        s = next(r for r in seen if r["player"]["name"] == v["player"])["scout"]
        assert (v["grade"], v["units"], v["model_version"]) == (s["grade"], s["units"], grade_every.VERSION)
        assert v.get("no_result") == (None if known else et.NO_RULE)
