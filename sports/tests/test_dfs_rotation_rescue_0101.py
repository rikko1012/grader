"""Bounded CBB rotation proof. All inputs are synthetic, no network."""
from contextlib import nullcontext
from copy import deepcopy
import json
import sys
import time

import pytest

from sports.new_sports import cbb_rotation, member, dfs_history, store, member_research as mr
from sports.tests.test_dfs_history_0101 import _boxes, _worker, NOW, AT, PLAYER, EVENT, FLAG, needs_reader
import workspace_newsports as web


def fixture(tmp_path, monkeypatch):
    build = _worker(tmp_path, monkeypatch)
    fid, raw = member._receipt_cursor()[0]
    f = json.loads(raw)
    f.update(inputs_hash="f"*64, inputs_known_through="2026-12-14T06:00:00Z",
             prior=[dict(shrunk_rate=.4, exposure_field="min")])
    history = []
    for i, value in enumerate((0,1,0,2)):
        g = _boxes(i,value)[0]
        g["context"]["starter"] = True
        g["_revision"] = str(i+1)*64
        next(r for r in f["inputs"] if r["event_id"]==g["event_id"])["revision"]=g["_revision"]
        history.append(g)
    reads = []
    def lookup(path,sport,pid,limit,*,as_of,**kw):
        reads.append((pid,limit,as_of))
        return history
    monkeypatch.setattr(store,"history_batch",lambda: nullcontext(lookup))
    monkeypatch.setattr(member,"_receipt_cursor",lambda *a: [(fid,json.dumps(f))])
    original = mr.attach
    def busy(*args,**kw):
        # Existing quota entirely consumed by earlier offers before the
        # canonical joined points anchor is reached. Never replace those.
        rows = args[2]
        other = _boxes(0,7)[1]
        for i in range(96):
            key=[str(i),other["player_id"],EVENT,"rebounds","full_game"]
            game=dict(other,value=other["stats"]["pts"],box_stats=other["stats"])
            kw["box_logs"][f"earlier-{i}"]=(key,[game])
        result=original(*args,**kw)
        sibling=deepcopy(rows[0])
        sibling["row_id"]="peer"
        sibling["offer"]["stat"]="rebounds"
        rows.append(sibling)
        for i in range(96):
            prior=deepcopy(sibling)
            prior["row_id"]=f"earlier-{i}"
            prior["offer"]["revision"]=str(i)
            prior["identity"]["player_id"]=other["player_id"]
            rows.append(prior)
        return result
    monkeypatch.setattr(mr,"attach",busy)
    return lambda **env:build(SPORTS_CBB_ROTATION="1", **env), history, reads


def received(doc,now=NOW.timestamp()):
    row=doc["rows"][0]
    rec=web._record(row,"cbb")
    index={("prizepicks",row["row_id"]):{"row":row,"rec":rec}}
    due=web._cbb_dfs_blocks(doc,index,now)
    return rec.get("dfs_blocks"),due


@needs_reader
def test_joined_rotation_can_use_its_own_exact_games_after_quota(tmp_path,monkeypatch):
    build,_,reads=fixture(tmp_path,monkeypatch)
    base=build(**{FLAG:"0"})
    assert len(base["research_boxes"])==96 and "dfs_blocks" not in base
    assert reads == [(PLAYER,40,AT)]
    doc=build()
    assert reads == [(PLAYER,40,AT)]*2
    assert "rotation" in doc["rows"][0], doc["counts"]
    assert "dfs_blocks" in doc, doc["counts"]
    rid=doc["rows"][0]["row_id"]
    assert rid not in doc["research_boxes"] and doc["research_boxes"]==base["research_boxes"]
    wire=json.loads(member._canon(doc))
    result,due=received(wire)
    assert result==doc["dfs_blocks"]["rows"][rid]
    assert result["point"]["projection"]==.81 and due==web._ts(result["expires_at"])
    assert received(wire,due)[0] is None
    assert member._size(doc)-member._size(base)<=8192
    doc.pop("dfs_blocks")
    for version in [doc,base]:
        version["counts"].pop("rotation_ms",None)
    assert member._canon(doc)==member._canon(base)


def test_cached_board_removes_disabled_rotation_evidence(tmp_path, monkeypatch):
    from sports.new_sports import current_quotes
    build, _, _ = fixture(tmp_path, monkeypatch)
    doc = json.loads(member._canon(build()))
    monkeypatch.setattr(current_quotes, "current", lambda *a: doc)
    monkeypatch.setattr(member, "_BOARD", {})
    def read(**flags):
        status, data = member.board(tmp_path, "cbb", env={member.switch_name("cbb"): "1", **flags}, now=NOW)
        assert status == 200
        return json.loads(data)
    packet = deepcopy(doc["dfs_blocks"])
    assert read()["dfs_blocks"] == packet
    assert read(SCOUT_NEW_SPORTS_UNDERDOG="0")["dfs_blocks"] == packet
    assert "dfs_blocks" not in read(SCOUT_NEW_SPORTS_PRIZEPICKS="0")
    assert "dfs_blocks" not in read(SPORTS_CBB_ROTATION="0")
    assert "dfs_blocks" not in read(SCOUT_RESEARCH_1220="0")
    assert "dfs_blocks" not in read(**{FLAG:"0"})
    assert read()["dfs_blocks"] == packet == doc["dfs_blocks"]
    doc["dfs_blocks"]["rotation"] = None
    assert "dfs_blocks" not in read(SPORTS_CBB_ROTATION="0")


def test_no_other_source_receipt_or_fabricated_box(tmp_path,monkeypatch):
    build,source,reads=fixture(tmp_path,monkeypatch)
    assert "dfs_blocks" not in build(SCOUT_NEW_SPORTS_PRIZEPICKS="0")
    assert "dfs_blocks" not in build(SCOUT_NEW_SPORTS_SHADOW="0")
    original=deepcopy(source[0])
    for section,target in [
        ("stats",dict(blk=None)),("stats",dict(blk=False)),("stats",dict(blk=-1)),
        ("stats",dict(blk=0.5)),("stats",dict(blk=float("nan"))),("stats",dict(min=0)),
        ("stats",dict(pts=13)),("context",dict(completed=False)),("context",dict(did_not_play=True)),
        (None,dict(_revision="different")),(None,dict(known_at=AT)),(None,dict(imported_at=AT)),
        (None,dict(observed_at=AT)),(None,dict(scope="first_half")),(None,dict(player_id="cbb:espn:62")),
        (None,dict(source="unknown")),(None,dict(event_id=EVENT)),(None,dict(prior_only=True))
    ]:
        source[0]=deepcopy(original)
        (source[0][section] if section else source[0]).update(target)
        assert "dfs_blocks" not in build(),target
    source[0]=original
    assert "dfs_blocks" in build()


@needs_reader
def test_member_only_accepts_the_same_dynamic_proof(tmp_path,monkeypatch):
    build,_,_=fixture(tmp_path,monkeypatch)
    doc=json.loads(member._canon(build()))
    rid=doc["rows"][0]["row_id"]
    assert received(doc)[0]
    for path,change in [
        (("rotation",rid,0),"other"),(("rotation",rid,1,0,0),EVENT),
        (("rotation",rid,1,0,1),AT),(("rotation",rid,1,0,2),99),
        (("rotation",rid,1,0,3),True),(("rotation",rid,1,0,3),90),
        (("rotation",rid,1,0,4),0),(("rotation",rid,1,0,4),29),(("rotation",rid,1,0,5),AT),
        (("rotation",rid,1,0,6),False),(("rotation",rid,1),[]),
        (("rows",rid,"revision"),"x"),(("rows",rid,"offer_id"),"x"),
        (("rows",rid,"player_id"),"x"),(("rows",rid,"event_id"),"x"),
        (("rows",rid,"observed_at"),AT),(("rows",rid,"expires_at"),AT),
    ]:
        other=deepcopy(doc)
        obj=other["dfs_blocks"]
        for key in path[:-1]:
            obj=obj[key]
        obj[path[-1]]=change
        assert received(other)[0] is None,(path,change)
    for section,change in [("identity",dict(source="other")),("join",dict(quote_fresh=False)),
                           ("join",dict(offer_revision="x")),("join",dict(forecast_receipt_id="x")),
                           ("forecast",dict(prior_only=True)),("offer",dict(variant="goblin"))]:
        other=deepcopy(doc)
        other["rows"][0][section].update(change)
        assert received(other)[0] is None,(section,change)


def _captured(tmp_path,monkeypatch):
    # Capture the actual handoff between build and the optional *last*
    # supplement. The normal publisher has already consumed its full turn.
    build,_,_=fixture(tmp_path,monkeypatch)
    state=[]
    def collect(self,doc,logs,now,*_):
        state.append((self,doc,logs,now))
    with monkeypatch.context() as patch:
        patch.setattr(dfs_history.RotationBoxes,"supplement",collect)
        doc=build()
    assert "dfs_blocks" not in doc  # Pre-fix negative control with the prior publisher enabled.
    return state[0]


def add(state, room=8192, seconds=.035):
    capture,doc,logs,now=state
    capture.supplement(doc,logs,now,member._size(doc)+room+128,member._size,time.perf_counter()+seconds)
    return doc.get("dfs_blocks")


def test_complete_identity_scan_and_earlier_deadlines(tmp_path,monkeypatch):
    base=_captured(tmp_path,monkeypatch)
    assert add(deepcopy(base),room=40) is None
    assert add(deepcopy(base),seconds=-.1) is None
    for mode in ("new_event","other_points","withdrawn","no_peer","early_lock","missing_parent","duplicate_id","repeated",
                 "same_player_conflict","bad_clock","unverified_points","same_player_identical"):
        state=deepcopy(base)
        capture,doc,logs,_=state
        row,peer=doc["rows"][:2]
        if mode=="new_event":
            peer["identity"]["event_id"]="cbb:espn:777"
        if mode=="other_points":
            doc["rows"].append(dict(row,row_id="extra"))
        if mode=="withdrawn":
            row["offer"]["withdrawn"]=True
        if mode=="no_peer":
            peer["offer"]["stat"]="pr"
        if mode=="early_lock":
            row["source_lock"]=AT
        if mode=="missing_parent":
            del doc["rows"][0]
        if mode=="duplicate_id":
            doc["rows"][2]["row_id"]=row["row_id"]
        if mode=="repeated":
            doc["rows"].append(row)
        if mode=="bad_clock":
            row["offer"]["observed_at"]=AT
        if mode=="same_player_conflict":
            k,g=logs["earlier-0"]
            k[1]=PLAYER
            g[0]["box_stats"]["blk"]=7
        if mode in ("unverified_points","same_player_identical"):
            past=[[g["event_id"],g["start"],"XYZ",g["value"]] for g in row["history"]["games"]]
            if mode=="unverified_points":
                past[0][3]=11
            doc["rows"].append(dict(row_id="another",quote={"fresh":True},offer=dict(row["offer"],platform="underdog"),
                                    research_log=dict(event_id=EVENT,player_id=PLAYER,stat="points",scope="full_game",games=past)))
        assert bool(add(state))==(mode=="same_player_identical"),mode


def test_sixteen_anchors_twenty_games_bounded_storage_and_time(tmp_path,monkeypatch):
    _,doc,logs,now=_captured(tmp_path,monkeypatch)
    template=doc["rows"][0]
    doc["rows"]=doc["rows"][2:]
    capt=dfs_history.RotationBoxes({})
    rosters=[]
    for i in range(17):
        row=deepcopy(template)
        player=f"cbb:espn:{500+i}"
        row["identity"]["player_id"]=player
        row["offer"]["offer_id"]=str(10000+i)
        row["row_id"]=member.row_id("cbb","prizepicks",str(10000+i))
        row["forecast"]["id"]="nsf-"+f"{i:032d}"
        row["join"]["forecast_receipt_id"]=row["forecast"]["id"]
        row["forecast"]["sample"]=row["rotation"]["games"]=20
        games=[]
        for j in range(20):
            g=_boxes(j,(0,1,0,2)[j%4])[0]
            g.update(player_id=player,_revision=f"{j+1:064d}")
            games.append(g)
        row["history"]["games"]=[dict(event_id=g["event_id"],start=g["start"],value=g["stats"]["pts"]) for g in games]
        row["history"]["windows"]["l20"]["n"]=20
        params=(EVENT,player,"points",AT,.4,tuple(g["_revision"] for g in games),tuple(g["event_id"] for g in games))
        rosters.append((row,params,games))
        peer=deepcopy(row)
        peer["row_id"]=f"peer{i}"
        peer["offer"]["stat"]="rebounds"
        doc["rows"].extend([row,peer])
    for row,params,games in rosters:
        capt.observe(row,params,games)
    assert 1<=len(capt.saved)<=16
    visited=set()
    def size(obj):
        if id(obj) in visited:
            return 0
        visited.add(id(obj))
        n=sys.getsizeof(obj)
        if isinstance(obj,dict):
            n+=sum(size(k)+size(v) for k,v in obj.items())
        elif isinstance(obj,(list,tuple,set)):
            n+=sum(size(x) for x in obj)
        return n
    size(doc)  # the existing board owns these identities, not the extra queue
    held=size(vars(capt))
    assert held<256*1024
    limit=member._size(doc)+8192+128
    start=time.perf_counter()
    capt.supplement(doc,logs,now,limit,member._size,start+.035-capt.cost)
    elapsed=time.perf_counter()-start+capt.cost
    print("record count",len(capt.saved),"capture milliseconds",1000*capt.cost,
          "total milliseconds",1000*elapsed,"new retained bytes",held)
    payload=doc["dfs_blocks"]
    cost=member._size({"dfs_blocks":payload})
    print("anchors",len(capt.saved),"published",len(payload["rows"]),"additional bytes",held,
          "wire bytes",cost,"cooperative milliseconds",round(1000*elapsed,2))
    assert 0<len(payload["rows"])<=16 and cost<=8192 and member._size(doc)<=limit
