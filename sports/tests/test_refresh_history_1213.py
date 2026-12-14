"""Price moves invalidate the prediction, not the completed game values."""
from copy import deepcopy
from datetime import timedelta

import pytest

from sports.new_sports import current_quotes as cq, member
from sports.tests.test_current_quotes_1213 import clean, fx, graded, read, put  # noqa: F401


@pytest.mark.parametrize("change", [
    dict(line=15.5), dict(sides={"under":{"multiplier":1.0}}),
    dict(sides={"over":{"multiplier":.88}, "under":{"multiplier":1.2}}),
])
def test_pending_separates_settled_games_from_current_decision(tmp_path,change):
    env,o,q,old=graded(tmp_path)
    untouched=deepcopy(old)
    put(tmp_path, [dict(o,revision="a"*64,**change)])
    doc=read(tmp_path,env=env)
    row=doc["rows"][0]
    assert set(row)=={"offer","quote","no_forecast","research_log","row_id"}
    witness=row["research_log"]
    assert set(witness)=={"event_id","player_id","history_at","stat","scope","games"}
    assert witness["history_at"]==old["join"]["evaluated_at"]
    assert [g[3]for g in witness["games"]]==[g["value"]for g in old["history"]["games"][:20]]
    assert doc["counts"]["pending_history"]==1 and row["quote"]["missing_reason"]=="refresh_pending"
    assert row["offer"]["line"]==change.get("line",o["line"])
    assert row["offer"]["revision"]=="a"*64
    for req in (q,dict(q,rev="a"*64,line=row["offer"]["line"])):
        assert not member.validate(tmp_path,"wnba",req,env=env,now=fx.NOW+timedelta(seconds=6))[1]["ok"]
    assert fx.snap(tmp_path,"wnba")["rows"][0]==untouched
    assert "research_log" not in read(tmp_path,env=dict(env,SCOUT_QUOTE_HISTORY="0"))["rows"][0]
    put(tmp_path,[],8)
    assert not read(tmp_path,10,env)["rows"]


@pytest.mark.parametrize("change",[
    dict(player_id="wnba:prizepicks:other"),dict(player="Else"),dict(role="C"),dict(team="ALT"),
    dict(variant="goblin"),dict(label="Different"),dict(stat="assists"),dict(scope="first_half"),
    dict(opponent="New"),dict(match="New"),dict(event_id="wnba:prizepicks:new"),
])
def test_no_history_crosses_identity_period_or_market(tmp_path,change):
    env,o,_,_=graded(tmp_path)
    put(tmp_path,[dict(o,line=16,revision="5"*64,**change)])
    assert all("research_log" not in r for r in read(tmp_path,env=env)["rows"])


def test_bad_data_does_not_sink_a_fresh_line(tmp_path,monkeypatch):
    env,o,_,old=graded(tmp_path)
    fresh=dict(o,line=16,revision="5"*64,observed_at=fx.iso(fx.NOW+timedelta(seconds=2)))
    now=fx.NOW+timedelta(seconds=4)
    key=old["row_id"]
    row=member._bare_row("wnba",key,fresh,now,pending=True)
    for damaged in ("expired","duplicate","started","inferred","bad_value","missing_id","source_lock","price_revision"):
        before=deepcopy(old)
        if damaged=="expired":
            before["join"]["expires_at"]=fx.iso(now)
        elif damaged=="duplicate":
            before["history"]["games"][1]=before["history"]["games"][0]
        elif damaged=="started":
            before["history"]["games"][0]["start"]=fx.iso(now)
        elif damaged=="inferred":
            before["inferred_roster"]=True
        elif damaged=="bad_value":
            before["history"]["games"][0]["value"]=float("nan")
        elif damaged=="missing_id":
            del before["identity"]
        elif damaged=="source_lock":
            before["source_lock"]=fx.iso(now)
        else:
            before["join"]["offer_revision"]="bad"
        doc=dict(rows=[row],counts={})
        cq._restore("wnba",doc,{key:before},now)
        assert not row.get("research_log")
    monkeypatch.setattr(member,"MAX_BYTES",len(member._canon(doc).encode())+16)
    cq._restore("wnba",doc,{key:old},now)
    assert doc["rows"]==[row] and "research_log" not in row


def test_ungraded_log_drops_all_summaries_and_never_copies_provisional_rosters(tmp_path):
    env,o,_,old=graded(tmp_path)
    now=fx.NOW+timedelta(seconds=6)
    key=old["row_id"]
    row=member._bare_row("wnba",key,dict(o,line=16,observed_at=fx.iso(now)),now,pending=True)
    prior=member._bare_row("wnba",key,o,fx.NOW)
    prior["research_log"]=dict(cq._past("wnba",row,old,now),point={"projection":44},verified_splits=True)
    new=cq._past("wnba",row,prior,now)
    assert new["verified_splits"] and "point" not in new and len(new["games"])>1
    prior["research_log"]["late_roster_at"]=fx.iso(now)
    assert cq._past("wnba",row,prior,now) is None
