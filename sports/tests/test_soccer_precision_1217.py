"""Functional private soccer capture tests. These fixtures are never prediction evidence."""
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
import time

import pytest

from forecast_feedback import opportunity as op, single_offer
from sports import expansion_offers, opportunity_expansion as exp, store
from sports.contracts import StatObservation
from sports.projection_candidates import soccer_precision_capture_1217 as capture
from sports.tests import test_soccer_tennis_capture_1217 as fx
from sports.tests import test_soccer_tennis_single_1217 as sing

model = capture.model


def _setup(tmp_path, monkeypatch, stat="assists", single=False):
    if single:
        o,f,facts,game,root,doc = sing._setup(tmp_path,monkeypatch,"soccer",price=.81)
    else:
        o,f,facts,game,root,doc = fx._install(tmp_path,monkeypatch,"soccer")
    monkeypatch.setenv(capture.SWITCH,"1")
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK","0")
    monkeypatch.setenv("SCOUT_OPPORTUNITY_TRIALS","1")
    monkeypatch.setenv("SCOUT_SETTLED_FEEDBACK","1")
    monkeypatch.setenv("SCOUT_OPPORTUNITY_SOCCER","1")
    monkeypatch.setenv(capture.PASS_SWITCH,"1")
    monkeypatch.setenv(capture.DIRECT_SWITCH,"1")
    o["stat"]=stat
    o.pop("revision")
    expansion_offers.finish(o)
    f.update(stat=stat,offer_revision=o["revision"],made_at=fx.NOW)
    doc["forecasts"]={exp.forecasts.offer_key(o):f}
    monkeypatch.setattr(exp.research,"saved",lambda _:{"players":{exp.research.key(o):facts}})
    facts_to_put=[]
    for v in fx._records():
        if not isinstance(v,StatObservation) or v.stat!="shots":
            continue
        pass_market=stat=="passes_attempted"
        facts_to_put.append(replace(v,stat=stat,source="fotmob" if pass_market else "espn",
                                    value=40 if pass_market else 0))
        if stat in ("goals","assists"):
            facts_to_put.append(replace(v,stat=model.FEATURE[stat],source="fotmob",value=.22))
    with closing(store.connect(root/"eng.1"/"canonical.db")) as con:
        assert not store.put_many(con,facts_to_put).get("quarantined")
    return o,f,game,root,doc


def _rows(folder):
    with closing(op.reader(folder)) as con:
        return [op.verified(*p)["forecasts"][0] for p in con.execute("SELECT body,receipt FROM pairs")]


@pytest.mark.parametrize("stat,single",[("goals",True),("assists",True),("assists",False),
                                         ("shots_on_target",False),("passes_attempted",False)])
def test_real_observer_reuses_raw_pages_and_sealed_outcomes(tmp_path,monkeypatch,stat,single):
    o,f,game,root,doc=_setup(tmp_path,monkeypatch,stat,single)
    original=deepcopy((o,f,game,doc))
    read=capture.pair._page
    calls=[]
    def track(con,kind,*args):
        calls.append(kind)
        return read(con,kind,*args)
    monkeypatch.setattr(capture.pair,"_page",track)
    def run():
        return capture.observe(root,"soccer",doc,clock=lambda:fx.AT,single=single,budget=2.)
    result=run()
    assert result["forecast"]==1 and result["queued"]==0, result
    folder=single_offer.journal(root) if single else root
    saved=_rows(folder)
    assert len(saved)==2, result
    extra,=[r for r in saved if r["candidate_version"]==capture.version(single)]
    base,=[r for r in saved if r is not extra]
    assert extra["ref"]==base["ref"]==op.digest(["soccer",f["id"]])
    assert extra["revision"]==f["offer_revision"] and extra["offer"]==o["offer_id"]
    assert extra["evidence"]["scope_protocol"]==capture.PROTOCOL
    assert {"grade","stake","units","side"}.isdisjoint(extra)
    if stat=="passes_attempted":
        assert extra["missing"]=="previous_week_required" and extra["candidate"] is None
    else:
        assert extra["candidate"]>0 and extra["evidence"]["measured"]==3
        if single:
            assert single_offer.valid(extra) and extra["side_multiplier"]==.81
            assert "alpha" not in extra["evidence"]
            assert {"raw_candidate_over","tail_protocol","raw_baseline_over"}.isdisjoint(extra)
        else:
            assert 0<extra["raw_candidate_over"]<1 and extra["raw_candidate_push"]>0
    assert run()["repeat"]==1 and calls==["stat","context"]
    assert (o,f,game,doc)==original
    after=op.ts(f["start"])+7200
    for i,(y,status) in enumerate([(1.,"settled"),(2.,"corrected"),(None,"corrected")]):
        now=after+i
        outcome=op.resolution("soccer", f["id"], y,op.iso(now),void=y is None)
        assert op.write(folder,outcomes=[outcome],clock=lambda:now+1)[status]==1
    assert _rows(folder)==saved
    with closing(op.reader(folder)) as con:
        assert con.execute("SELECT COUNT(*) FROM results").fetchone()==(3,)
        assert con.execute("SELECT COUNT(*) FROM pending").fetchone()==(1,)


@pytest.mark.parametrize("mode",["disabled","before_registration","prior_issue","bad_revision","supplement_failed"])
def test_control_stays_unchanged_if_supplement_not_eligible(tmp_path,monkeypatch,mode):
    o,f,game,root,doc=_setup(tmp_path,monkeypatch)
    if mode=="disabled":
        monkeypatch.setenv(capture.SWITCH,"0")
    if mode=="before_registration":
        monkeypatch.setattr(capture,"REGISTERED",op.iso(fx.AT+1))
    if mode=="prior_issue":
        f["made_at"]=op.iso(fx.AT-1)
    if mode=="bad_revision":
        o["sides"]["over"]["multiplier"]=1.2
    if mode=="supplement_failed":
        def fail(*args):
            raise OSError("unavailable auxiliary")
        monkeypatch.setattr(capture,"_trial",fail)
    result=capture.observe(root,"soccer",doc,clock=lambda:fx.AT,budget=2.)
    assert result["forecast"]==1
    control,=_rows(root)
    assert control["candidate_version"]==capture.pair._version("soccer","regulation")


def test_opportunity_inputs_do_not_double_count_or_accept_future_revisions():
    _,f,_,_=fx._soccer()
    hist,lineup,proof=fx._sample(list(fx._records()))
    f["stat"]="assists"
    hist=[r._replace(count=0) for r in hist]
    aux=[replace(r,source="fotmob",stat="xa",value=.34) for r in fx._records()
         if isinstance(r,StatObservation) and r.stat=="shots"]
    args=(f,hist,lineup,proof)
    result,prob=model.project(*args,aux)
    k,mu=model._prior("assists",[r for r in hist if r.role=="start"])
    assert result["candidate"]==round((3*.34+k*mu)/(3+k),6)
    assert sum(prob)==pytest.approx(1.)
    assert model.project(*args,aux+[replace(aux[0],value=99.,known_at=fx.START)])==(result,prob)
    assert model.project(*args,aux+[replace(aux[0],value=99.,source_updated_at=fx.START)])==(result,prob)
    assert model.project(*args,aux+[replace(aux[0],value=99.,participant_id="foreign")])==(result,prob)
    assert model.project(*args,aux+aux)[0]["missing"]=="conflicting_source_observation"
    assert model.project(dict(f,line=f["line"]+1),hist,lineup,proof,aux)[0]==result
    assert model.project(dict(f,scope="first_half"),hist,lineup,proof,aux)[0]["candidate"] is None
    assert model.project(dict(f,model_version="other"),hist,lineup,proof,aux)[0]["candidate"] is None
    assert model.project(f,hist,lineup,None,aux)[0]["candidate"] is None


def _seal_warmup(root, i, *, edge=1, version=None):
    o,f,_,game=fx._soccer()
    day=op.ts(capture.FIRST_DAY)+i*86400
    issue,start=op.iso(day+60), op.iso(day+3600)
    eid=f"soccer:espn:eng.1:{i+101}:{i+101}"
    game.update(start=start,event_id=eid)
    f["identity"]["event_id"]=eid
    o.update(offer_id=str(i),stat="passes_attempted",line=40.+i,start=start,observed_at=issue)
    o.pop("revision")
    expansion_offers.finish(o)
    f.update(offer_id=str(i), id=f"warmup-{i}",stat=o["stat"],line=o["line"],start=start, made_at=issue,
             projection=38.+i,offer_revision=o["revision"])
    missing=op.skip("previous_week_required", scope_protocol=capture.PROTOCOL)
    row=capture._receipt(o,f,game,day+60,False,version or capture.version(),missing,None,"soccer_precision")
    with closing(op.reader(root)) if (root/op.FILE).exists() else closing(op.sqlite3.connect(root/op.FILE)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='pairs'").fetchone():
            op._schema(db)
    capture._index_passes(root,[row])
    capture._index_passes(root,[row])  # an idempotent queue retry
    assert op.write(root,[row],clock=lambda:day+61)["missing:previous_week_required"]==1
    result=op.resolution("soccer",f["id"],f["projection"]+edge,op.iso(day+18000))
    assert op.write(root,outcomes=[result],clock=lambda:day+18001)["settled"]==1
    return f


def test_weekly_pass_fit_accepts_only_previous_verified_weeks(tmp_path,monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK","0")
    number=capture.version()
    first=op.ts(capture.FIRST_DAY)
    block=first+capture.WEEK
    for i in (0,1,2,3):
        _seal_warmup(tmp_path,i)
    _seal_warmup(tmp_path,4,edge=20,version="other-version")
    _seal_warmup(tmp_path,8,edge=16)
    def read():
        return capture._training(tmp_path,block,number,time.monotonic()+5.)
    before=read()
    assert len(before)==4
    prior=op.resolution("soccer","warmup-0",90.,op.iso(block-1))
    assert op.write(tmp_path,outcomes=[prior],clock=lambda:block+5)["corrected"]==1
    assert read()==before  # observed after freeze even though officially known earlier
    _,f,_,_=fx._soccer()
    f.update(stat="passes_attempted",projection=35.,line=41.,made_at=op.iso(block+100),
             start=op.iso(block+3000))
    assert model.slope(f,before,op.iso(block))[:3]==(.5,4,4)
    assert model.slope(f,before+before,op.iso(block)) is None
    for source in [dict(f,platform="underdog"),dict(f,scope="first_half"),dict(f,model_version="other")]:
        assert model.slope(source,before,op.iso(block)) is None
    hist,lineup,proof=fx._sample(list(fx._records()))
    data=([r._replace(count=33) for r in hist],lineup,proof)
    result,tri=capture._trial(tmp_path,f,data,[],False,number,{},time.monotonic()+10.)
    assert result["candidate"]==38 and result["evidence"]["beta"]==.5
    assert result["evidence"]["training_events"]==4 and result["evidence"]["phase"]=="evaluation"
    assert sum(tri)==pytest.approx(1.) and tri[2]>0
    assert capture._trial(tmp_path,f,data,[],True,number,{},time.monotonic()+10.) is None
    with pytest.raises(TimeoutError):
        capture._training(tmp_path,block,number,time.monotonic()-1.)


def test_copying_the_line_is_never_an_independent_estimate(tmp_path,monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK","0")
    number=capture.version()
    for i in (0,1,2):
        _seal_warmup(tmp_path,i,edge=3)
    block=op.ts(capture.FIRST_DAY)+capture.WEEK
    _,f,_,_=fx._soccer()
    f.update(stat="passes_attempted",projection=35.,line=41.,made_at=op.iso(block+100),
             start=op.iso(block+3000))
    hist,lineup,proof=fx._sample(list(fx._records()))
    result,tri=capture._trial(tmp_path,f,(hist,lineup,proof),[],False,number,{},time.monotonic()+5.)
    assert result["missing"]=="matches_line_baseline" and result["candidate"] is None and tri is None


@pytest.mark.parametrize("single",[False,True])
def test_schedule_dispatches_supplement_for_soccer_only(tmp_path,monkeypatch,single):
    from sports import expansion_feedback
    o,f,game,root,doc=_setup(tmp_path,monkeypatch,single=single)
    dispatch=expansion_feedback._single_roles if single else expansion_feedback._paired_roles
    first=dispatch(root,"soccer",doc,clock=lambda:fx.AT,budget=1.5)
    assert first["forecast"]==first["precision_saved_forecast"]==1
    assert dispatch(root,"soccer",doc,clock=lambda:fx.AT,budget=1.5)["repeat"]==1
    old=capture.one if single else capture.pair
    monkeypatch.setattr(old,"observe",lambda *a,**k:{"legacy":True})
    monkeypatch.setattr(capture,"observe",lambda *a,**k:pytest.fail("unexpected dispatch"))
    assert dispatch(root,"tennis",doc)=={"legacy":True}
    monkeypatch.setenv(capture.SWITCH,"0")
    assert dispatch(root,"soccer",doc)=={"legacy":True}


def test_thousands_of_unrelated_receipts_cannot_exhaust_the_pass_budget(tmp_path,monkeypatch):
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK","0")
    for i in (0,1,2):
        _seal_warmup(tmp_path,i)
    # Corrupt unrelated BLOBs would fail if a full journal sweep tried to decode them.
    import sqlite3
    with closing(sqlite3.connect(tmp_path/op.FILE)) as db,db:
        first=op.ts(capture.FIRST_DAY)
        db.executemany("INSERT INTO pairs VALUES(?,?,?,?,?,?,?)",
                       ((i.to_bytes(20,"big"),"soccer","other",first+1000,first+10,b"not read","unread")
                        for i in range(5000)))
    assert len(capture._training(tmp_path, first+capture.WEEK, capture.version(), time.monotonic()+3))==3
