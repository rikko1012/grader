"""An independently funded gen-1 reserve never supersedes a source veto."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

import gen_sports as gen_model
import grade_every as ge
import slip_quality as sq
import workspace_newsports as wn
from tests.test_gen_sports_1223 import gen, up, make, picks, env, every, ns  # noqa: F401


@pytest.mark.parametrize("switch",["0","1"])
def test_reserve_needs_real_terms_and_current_source_on_each_publication(gen,monkeypatch,switch):
    monkeypatch.setenv("SCOUT_UNITS_ALL",switch)
    up(gen, monkeypatch, "cbb", p_over=.64)
    status, doc=make(gen,"cbb",slips=3)
    assert status == 200 and len(doc["slips"]) == 3
    leg=next(iter(picks(doc)))
    snap=wn._SNAP["cbb"]
    key=(leg["book"],leg["row_id"])
    x=snap["index"][key]
    raw=x["rec"]
    baseline=ge.view(raw)
    assert baseline["scout"]["grade"] == "Lean"
    assert baseline["scout"]["stake_basis"] == "board"
    assert baseline["scout"]["stake_until"] <= wn._tab_deadline(x["row"])
    now=datetime.now(timezone.utc)
    candidate=gen_model.row_of("cbb",x)
    assert sq.exclusion(candidate,now,None,True) == "grade"
    assert sq.exclusion(candidate,now,None,True,relaxed=True) is None
    for flag,value in (("no_stake","model_zero"),("no_stake","no_edge"),("no_stake","push_basis"),
                       ("no_stake","missing_history"),("pe",False),("pb",True),("elig",True)):
        blocked=deepcopy(x)
        blocked["rec"]["scout"][flag]=value
        monkeypatch.setitem(wn._SNAP,"cbb",dict(snap,index={**snap["index"], key:blocked},gen="recheck"+flag))
        ge.reset()
        shown=ge.view(blocked["rec"])["scout"]
        assert shown["units"] == 0 and not shown.get("stake_basis"), flag
        row=gen_model.row_of("cbb",blocked)
        reserve=[]
        assert not sq.pool([row],now=now,research_ok=True,reserve=reserve)[0] and not reserve, flag
    monkeypatch.setitem(wn._SNAP,"cbb",snap)
    ge.reset()
