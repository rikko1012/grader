"""A verified empty board is not a disabled collector or a recovery of player data."""
import json

import pytest

import site_watch as sw

T = 1_798_280_000
RID = "coverage_cbb"
STEP = sw.LOOK_S


@pytest.fixture
def session(monkeypatch):
    st = sw.fresh_state()
    monkeypatch.setitem(sw._MEM, "state",st)
    monkeypatch.setitem(sw._MEM, "public",None)
    monkeypatch.setattr(sw,"enabled",lambda env=None:True)
    return st


def look(st, i, kind, *, rid=RID, age=0):
    t = T + i * STEP
    if isinstance(kind,sw.Seen):
        s = kind
    else:
        d = {"state":"read", "at":t, "index_checked":True, "counts":{"listed":0},
             "source_times":{k:t-age for k in sw.member_coverage.PRIMARY}}
        if kind=="wrong":
            d["counts"].update(listed=1,missing=1)
        if kind=="unknown":
            d["state"]="unread"
        if kind=="parity":
            d["primary_parity"]={"state":"partial"}
        if kind=="publication":
            d["publication"]={"active":3,"since":t-600}
        s=sw._coverage({"coverage":{"cbb":d}},st["mem"],6000,t)[RID]
    events=sw.update(st,{rid:s},t)
    st.update(looked_at=t,seen={rid:[s.level,s.age_s,s.note]})
    sw._publish()
    return s,events,sw.public(now=t)


def confirmed(st):
    assert look(st,0,"wrong")[0].level=="wrong"
    s,events,doc=look(st,1,"wrong")
    assert events==[("wrong",RID)] and doc["wrong"]
    s,events,doc=look(st,2,"empty")
    assert s.level=="unknown" and doc["wrong"] and not events
    s,events,doc=look(st,3,"empty")
    assert s.level=="off" and not doc["wrong"] and RID in doc["watching"] and not events


def test_verified_empty_uses_regular_clear_window_without_claiming_restored_player_data(session):
    confirmed(session)
    assert not look(session,4,"empty")[1]
    _,events,doc=look(session,5,"empty")
    assert events==[("over",RID)] and RID not in session["open"]
    assert not doc["wrong"] and RID not in doc["watching"] and "recovered" not in doc
    assert not look(session,6,"empty")[1]


@pytest.mark.parametrize("gap",["unknown","parity","stale"])
def test_blind_check_preserves_existing_issue_and_resets_confirmation(session,gap):
    confirmed(session)
    session=sw._MEM["state"]=sw._loaded(json.loads(json.dumps(session)),now=T+4*STEP)
    s,events,doc=look(session,4,gap,age=STEP if gap=="stale" else 0)
    assert s.level=="unknown" and not events and not session["open"][RID]["good"]
    assert RID in doc["watching"] and not doc["wrong"] and "empty_read" not in json.dumps(doc)
    assert not look(session,5,"empty")[1] and not look(session,6,"empty")[1]
    assert look(session,7,"empty")[1]==[("over",RID)]


@pytest.mark.parametrize("kind",["wrong","publication"])
def test_genuine_loss_is_immediately_visible_even_after_a_gap(session,kind):
    confirmed(session)
    look(session,4,"unknown")
    s,_,doc=look(session,5,kind)
    assert s.level=="wrong" and doc["wrong"] and RID not in doc["watching"]
    assert "empty_read" not in session["open"][RID]
    assert look(session,6,"unknown")[2]["wrong"]


def test_no_indefinite_suppression_or_future_clock(session):
    confirmed(session)
    assert not look(session,4,"unknown")[2]["wrong"]
    assert look(session,3+sw.member_coverage.SHIFT_S//STEP,"unknown")[2]["wrong"]
    session["open"][RID]["empty_read"]=T+50000
    loaded=sw._loaded(session,now=T+2100)
    assert "empty_read" not in loaded["open"][RID]


@pytest.mark.parametrize("rid,note",[(RID,"Unrelated offline reason"),("web_errors","No listed lines on current source reads")])
def test_generic_off_still_requires_one_day(session,rid,note):
    s=sw.Seen("off",None,note)
    session["open"][rid]={"first":T-600,"since":T-600,"told":T-300,"read":T-300}
    look(session,0,s,rid=rid)
    assert not look(session,3,s,rid=rid)[1]
    assert look(session,sw.DAY//STEP,s,rid=rid)[1]==[("off",rid)]
