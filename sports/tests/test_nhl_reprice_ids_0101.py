"""A fresh player lookup can preserve an identity, never an earlier recommendation."""
from copy import deepcopy
from contextlib import closing
import hashlib
import json
import sqlite3
import time

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import current_quotes, forecast, member as m, member_research, nhl_reprice as ids, nhl_refresh, store
from sports.tests.test_nhl_pending_observed_1229 import _reprice, _stage, _queue, at, ASOF, NOW, UD


def _origin(data):
    raw, receipt, events, players, _ = data
    old = receipt["shadow"]["offer"]
    o = dict({k:raw.get(k) for k in m.OFFER_KEYS}, revision=old["revision"], sides=old["sides"], observed_at=at(-120))
    ident = receipt["identity"]
    return dict(row_id=wire.rid(o), offer=o,
                identity=dict(event_id=ident["event_id"], player_id=ident["player_id"], source="nhl", proof_sha256="a"*64),
                forecast=dict(id="confirmed"), history=dict(games=[dict(event_id="nhl:nhl:147", start=at(-86400), value=2)]),
                join=dict(forecast_receipt_id="confirmed", quote_observed_at=o["observed_at"], evaluated_at=at(-50),
                          quote_fresh=True, offer_revision=o["revision"], expires_at=at(180), forecast_confirmed_at=at(-115)))


def _publication(directory, data):
    directory.mkdir(exist_ok=True)
    proofs=nhl_refresh.Proofs()
    proofs.repricing=ids.Bindings()
    rows=[]
    for item in data:
        before=_origin(item)
        _,receipt,_,_,_=item
        proofs.observe(before,receipt["identity"],at(-50),receipt=dict(receipt,inputs=[]))
        rows.append(before)
    doc=dict(built_at=at(-50), rows=rows, source=dict(last_success=at(-360)),
             feeds={UD:dict(at=at(-120),state="ok")}, counts={})
    m.write(directory/m.SNAPSHOT_NAME,doc)
    assert proofs.publish(directory,doc)==len(rows)
    assert len(ids._read(directory,ASOF)[-1])==len(rows)


def _approve(directory, data, *, end=None):
    task=_queue([])
    proofs=task.game_proofs=nhl_refresh.Proofs()
    tracker=proofs.repricing=ids.Bindings()
    players=[]
    events={}
    for raw,receipt,e,p,_ in data:
        _stage(task,raw,receipt)
        players.extend(p)
        events[e[0]["id"]]=e[0]
    check_start=time.perf_counter()
    tracker.verify(directory,list(events.values()),players,ASOF,{},time.monotonic()+1 if end is None else end)
    if len(data)>100:
        print("roster resolution alone",round((time.perf_counter()-check_start)*1000,2),"ms")
    return proofs


def _doc(data, timestamp=ASOF):
    return dict(sport="nhl",built_at=timestamp, source=dict(last_success=at(-30)),
                feeds={UD:dict(at=at(-2),state="ok")}, counts={},rows=[])


def _answer(directory, data, proofs):
    base=_doc(data)
    m.write(directory/m.SNAPSHOT_NAME,base)
    assert proofs.publish(directory,base)==0
    doc=dict(base,analysis_at=ASOF,rows=[m._bare_row("nhl",wire.rid(i[0]),i[0],NOW,pending=True) for i in data])
    snapshot=deepcopy(doc)
    ids.attach(directory,doc,base,NOW,None)
    assert {k:v for k,v in doc.items() if k!=ids.FIELD}==snapshot
    return doc,base


def test_only_the_official_ids_cross_an_uninterrupted_payout_change(tmp_path):
    data=[_reprice(1)]
    _publication(tmp_path,data)
    result=_approve(tmp_path,data)
    assert len(result.repricing.approved)==1
    doc,base=_answer(tmp_path,data,result)
    row,=doc["rows"]
    rid=row["row_id"]
    stamp,tick,stop,eid,pid=doc[ids.FIELD][rid]
    assert [eid,pid]==[data[0][2][0]["id"],data[0][3][0]["id"]]
    assert tick==ASOF and stop==wire.ts(at(-50))+1200
    assert stamp==wire.digest(["nhl-reprice-1",rid,row["offer"],tick,stop,eid,pid])
    assert row["offer"]["sides"]==data[0][0]["sides"]
    assert row["quote"]["missing_reason"]=="refresh_pending"
    assert not set(row).intersection(("join","identity","forecast","link","history","policy","research_log"))


@pytest.mark.parametrize("fault", ["role","player","opponent_name","line","event","start","stat","side","option",
                                    "ambiguous","different","stale","expired","later","unpublished","damaged","elapsed"])
def test_no_shortcuts(tmp_path, fault):
    data=[_reprice(1)]
    _publication(tmp_path,data)
    raw,receipt,events,players,_=data[0]
    if fault=="role":raw.update(role="D")
    if fault=="player":raw.update(player="Another Skater")
    if fault=="line":raw.update(line=3.5)
    if fault=="event":raw.update(event_id="nhl:underdog:123")
    if fault=="start":raw.update(start=at(4500))
    if fault=="stat":raw.update(stat="goals")
    if fault=="opponent_name":raw.update(opponent_name="Other Club")
    if fault=="side":raw["sides"].pop("under")
    if fault=="option":raw["sides"]["over"]["option_id"]="replacement"
    if fault=="ambiguous":players.append(dict(players[0],id="nhl:nhl:712"))
    if fault=="different":players[0].update(id="nhl:nhl:712")
    if fault=="stale":players[0].update(observed_at=at(-21601))
    if fault=="expired":events[0].update(status="finished")
    if fault=="later":raw.update(observed_at=at(20))
    if fault=="unpublished":m.write(tmp_path/m.SNAPSHOT_NAME, {"built_at":at(-10)})
    if fault=="damaged":(tmp_path/ids.NAME).write_bytes(b"bad")
    p=_approve(tmp_path,data,end=0 if fault=="elapsed" else None)
    assert not p.repricing.approved
    doc,_=_answer(tmp_path,data,p)
    assert ids.FIELD not in doc


@pytest.mark.parametrize("fault", ["expired","replaced","very_late","bigger_line","source_lock","stale_feed","no_space",
                                    "changed_clock","price","another_model","bad_generation","another_offer","forecast"])
def test_capture_must_still_match_without_rewriting_any_row(tmp_path, fault):
    data=[_reprice(1)]
    _publication(tmp_path,data)
    doc,base=_answer(tmp_path,data,_approve(tmp_path,data))
    assert doc.pop(ids.FIELD)
    row=doc["rows"][0]
    raw,q=row["offer"],row["quote"]
    if fault=="expired":q["expires_at"]=ASOF
    if fault=="very_late":q["expires_at"]=at(1190)
    if fault=="replaced":raw["player"]="Another Skater"
    if fault=="another_offer":raw["offer_id"]="other"
    if fault=="bigger_line":raw["line"]=3.5
    if fault=="source_lock":row["source_lock"]=at(5)
    if fault=="stale_feed":doc["feeds"][UD]["state"]="stale"
    if fault=="changed_clock":q["observed_at"]=at(-5)
    if fault=="price":raw["sides"]["over"]["multiplier"]=1.
    if fault=="another_model":q["missing_reason"]="other_model"
    if fault=="bad_generation":doc["analysis_at"]=at(-11)
    if fault=="forecast":row["forecast"]={}
    before=deepcopy(doc)
    ids.attach(tmp_path,doc,base,NOW,m.MAX_BYTES if fault=="no_space" else None)
    assert doc==before


def test_real_build_rechecks_current_official_roster_without_loading_a_box_for_the_identity(tmp_path,monkeypatch):
    raw,receipt,events,players,boxes=sample=_reprice(1)
    _publication(tmp_path/"nhl",[sample])
    sibling=dict(raw,stat="assists",label="Assists",line=.5,offer_id="b",revision="b"*64)
    def read(*args):
        args[4][UD]={"state":"ok","at":at(-2)}
        return [(UD,raw),(UD,sibling)]
    monkeypatch.setattr(m,"read_offers",read)
    monkeypatch.setattr(m,"source_success",lambda *a:NOW.timestamp()-12)
    monkeypatch.setattr(member_research.discover,"load",lambda *a:(events,players))
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE","0")
    store.append(tmp_path/"nhl/history.db",boxes)
    with closing(sqlite3.connect(tmp_path/forecast.DB_NAME)) as con,con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                    ("confirmed",json.dumps(receipt),"nhl",UD,raw["offer_id"],forecast.VERSION,"ok",at(-115)))
    reads=[]
    fetch=store.history
    def counted(*a,**kw):
        reads.append(a[2])
        return fetch(*a,**kw)
    monkeypatch.setattr(store,"history",counted)
    proofs=nhl_refresh.Proofs()
    def build(flag):
        reads.clear()
        result=m.build(tmp_path,"nhl",now=NOW,nhl_proofs=proofs,env={ids.SWITCH:flag,"SCOUT_MEMBER_WORKLOAD":"0"})
        assert reads==[players[0]["id"]]
        return result
    before=build("0")
    assert proofs.repricing is None
    base=build("1")
    assert base["rows"]==before["rows"]
    assert len(proofs.repricing.approved)==1
    folder=tmp_path/"nhl"
    m.write(folder/m.SNAPSHOT_NAME,base)
    proofs.publish(folder,base)
    (folder/"underdog-offers.json").write_text("{}")
    monkeypatch.setattr(current_quotes,"_capture",lambda *a,**kw:
                        (m._instant(at(-2)),{wire.rid(o):o for o in [raw,sibling]}))
    monkeypatch.setattr(m,"_load_snapshot",lambda *a:base)
    monkeypatch.setattr(current_quotes,"_CACHE",{})
    def active(flag):
        return current_quotes.current(tmp_path,"nhl",{m.SNAPSHOT_ENV:"1",ids.SWITCH:flag},now=ASOF)
    delivered=active("1")
    assert list(delivered[ids.FIELD])==[wire.rid(raw)]
    assert ids.FIELD not in base
    assert active("0")["rows"]==delivered["rows"] and ids.FIELD not in active("0")


def test_burst_checks_only_current_exact_prices_and_binds_no_terms(tmp_path,monkeypatch):
    sample=[_reprice(i) for i in range(107)]
    # These fixtures reuse team aliases, so separate their distinct fixtures in time.
    for i,(raw,receipt,events,players,_) in enumerate(sample):
        game_time=at(86400+3600*(i//8))
        raw["start"]=events[0]["start"]=receipt["start_at"]=game_time
        receipt["identity"]["source_start"]=receipt["quote"]["start"]=game_time
        old=receipt["shadow"]["offer"]
        old["start"]=game_time
        fields={k:v for k,v in raw.items() if k not in ("observed_at","source_updated_at","opponent_name","revision")}
        for o in (raw,old):
            o["revision"]=hashlib.sha256(json.dumps(dict(fields,sides=o["sides"]),sort_keys=True).encode()).hexdigest()
        receipt["quote"]["revision"]=old["revision"]
        assert m.join_problem(old,receipt,NOW) is None
    _publication(tmp_path,sample)
    # Deterministically exercise all 107, independent of a busy CI runner.
    start=time.perf_counter()
    monkeypatch.setattr("sports.new_sports.nhl_pending.perf_counter",lambda:0)
    p=_approve(tmp_path,sample)
    assert len(p.repricing.approved)==107
    cost=time.perf_counter()-start
    doc,_=_answer(tmp_path,sample,p)
    print("107 staged and resolved in",round(cost*1000,2),"ms, public ID bytes",m._size(doc[ids.FIELD]))
    assert len(doc[ids.FIELD])==107 and m._size(doc[ids.FIELD])<32000
    assert all("forecast" not in row and "link" not in row for row in doc["rows"])


@pytest.mark.parametrize("field", ["event_id","player_id"])
@pytest.mark.parametrize("inside", [True,False])
def test_ambiguous_evidence_invalidates_both_claims_but_not_other_players(field, inside):
    b=ids.Bindings()
    first={"event_id":"a", "player_id":"1"}
    other={"event_id":"b", "player_id":"2"}
    keys=["event_id","player_id"]
    official=["match-a","skater-a"]
    conflict=official.copy()
    conflict[keys.index(field)]="conflict"
    b._accept("first",first,["p",1,30,*official,"r"])
    b._accept("other",other,["p",1,30,"match-b","skater-b","r"])
    if inside:
        b._accept("conflict",first,["p",1,30,*conflict,"r"])
        b._remove_conflicts({})
    else:
        b._remove_conflicts({(field,first[field]):"conflict"})
    assert list(b.approved)==["other"]


def test_reader_respects_research_and_price_switches():
    assert ids.enabled({})
    for flag in (ids.SWITCH,nhl_refresh.SWITCH,"SCOUT_RESEARCH_1220","SCOUT_QUOTE_HISTORY"):
        assert not ids.enabled({flag:"0"})



@pytest.mark.parametrize("options,run", [
    ({},True), ({"enabled":False},False), ({"lag":17.},False),
    ({"cpu":10.95},False), ({"stop":12.},False), ({"balance":.003},False),
    ({"after":4.995},False), ({"after":4.985},True)])
def test_forecast_tail_preserves_only_existing_spare_history_time(tmp_path, monkeypatch, options, run):
    from sports.tests.test_nhl_pending_late_1227 import _observe
    original=member_research._attach
    calls=[]
    def traced(directory, sport, rows, *args, **kwargs):
        # Forecasts sort last and must never get the history-only wait.
        rows.append(dict(offer=rows[-1]["offer"],forecast={"id":"held"}))
        pending=kwargs["pending_hockey"]
        pending.game_proofs=nhl_refresh.Proofs()
        tracker=pending.game_proofs.repricing=ids.Bindings()
        tracker.requests["only-a-timing-probe"]=True
        def record(*args):
            now=member_research.time.monotonic()
            calls.append((now,args[-1]))
        tracker.verify=record
        return original(directory,sport,rows,*args,**kwargs)
    monkeypatch.setattr(member_research,"_attach",traced)
    _,_,reads,counts=_observe(tmp_path,monkeypatch,**options)
    assert bool(calls)==run
    assert len(reads)<=2
    if run:
        [(now,end)]=calls
        assert 111 < now < end <= min(now+.035,117.)
        assert counts["nhl_price_id_checks"]==1 and counts["nhl_price_id_verified"]==0
