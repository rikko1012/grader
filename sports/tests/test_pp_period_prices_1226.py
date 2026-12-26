"""Optional PP period tabs stay isolated from primary captures and scoring."""
import json
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from offer_contracts import new_sports_prices as wire
from sports import pp_slate as pp
from sports.new_sports import capture_health, current_quotes, member, offers, price_options, quotes
from sports.new_sports import pp_period_prices as periods
from sports.tests.test_combined_slate_1213 import NOW, chunks, prize

AT = wire.iso(NOW)
BEFORE = datetime.fromtimestamp(NOW+1,timezone.utc)


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for key in ("SCOUT_RESEARCH_1220", "SCOUT_PP_COMBINED", "SCOUT_PP_LADDERS", "SCOUT_PP_PERIOD_PRICES"):
        monkeypatch.setenv(key, "1")


def source(sport="nhl", status="scheduled", n=1):
    nhl = sport == "nhl"
    tab, name, d, duration, sid, stat, display, role, prefix = (
        ("227","NHL1P","502","1P","30","Shots On Goal","SOG","F","NHL") if nhl else
        ("184","CFB1H","714","1st Half","17","Receiving Yards","Rec Yards","WR","NCAAFB"))
    ext = prefix + "_game_fixture"
    t = wire.iso(NOW+7200)
    meta = dict(league_name=sport.upper(),game_id=ext,status=status,
                game_info={"teams":{"away":{"abbreviation":"A"},"home":{"abbreviation":"B"}}})
    resources = {
        "game":("90010",dict(start_time=t,external_game_id=ext,status=status,is_live=False,metadata=meta)),
        "league":(tab,dict(name=name)), "duration":(d,dict(name=duration)),
        "projection_type":("2",dict(name="Single Stat")), "stat_type":(sid,dict(name=stat))}
    attrs = dict(start_time=t,game_id=ext,league_ppid=prefix,stat_type=stat,stat_display_name=display,
                 event_type="team_with_duration",description="B "+duration,projection_type="Single Stat",
                 is_live=False,in_game=False,is_promo=False,status="pre_game",allowed_wager_types="over",
                 line_score=1.5,odds_type="demon" if nhl else "goblin")
    inc = [dict(type=k,id=i,attributes=v) for k,(i,v) in resources.items()]
    data = []
    for idx in range(n):
        pid = str(99000+idx)
        inc.append(dict(type="new_player",id=pid,attributes=dict(league_id=tab,league=name,combo=False,
                        team="A",position=role,display_name="Test Player "+pid)))
        rel = {k:dict(data=dict(type=k,id=i)) for k,(i,_) in resources.items()}
        rel["new_player"] = dict(data=dict(type="new_player",id=pid))
        data.append(dict(id=str(800000+idx),type="projection",relationships=rel,attributes=dict(attrs)))
    return dict(data=data,included=inc)


def combined(body):
    main = prize()
    seen = {(x["type"],x["id"]) for x in main["included"]}
    main["included"].extend(x for x in body["included"] if (x["type"],x["id"]) not in seen)
    main["data"].extend(body["data"])
    return main


def parse(body, sport="nhl"):
    return offers.prizepicks(body, sport, AT, league=periods.TABS[sport][0], period_tab=True)


@pytest.mark.parametrize("sport,status,scope", [
    ("nhl","scheduled","first_period"), ("cfb","created","first_half"), ("cfb","scheduled","first_half")])
def test_period_only_single_side_never_primary(sport,status,scope):
    body = source(sport,status)
    result = parse(body,sport)
    assert not result["offers"] and result["excluded"] == {"alternate_line":1}
    block = result["research_prices"]
    assert not block["main"]
    row, opts = wire.extra(sport, AT, block["other"][0], NOW+1)
    assert row["offer"]["scope"] == scope and row["offer"]["opponent"] == "B"
    assert row["price_ladder_only"] and not row.get("forecast")
    assert opts[1] == [["demon" if sport == "nhl" else "goblin",1.5,1]]
    assert not wire.extra(sport, AT, block["other"][0], NOW+wire.LIFE)
    normal = offers.prizepicks(body,sport,AT,league=periods.TABS[sport][0])
    assert not normal["offers"] and "research_prices" not in normal


@pytest.mark.parametrize("field,value", [
    ("is_live",True),("in_game",True),("is_promo",True),("flash_sale_line_score",1),("status","suspended"),
    ("odds_type","standard"),("allowed_wager_types","both"),("allowed_wager_types","under"),
    ("line_score",False),("line_score",0),("line_score",-1),("game_id","NHL_game_other"),
    ("stat_type","Points"),("stat_display_name","Goals"),("event_type","team"),("discount",True),
    ("league_ppid","CFB"),("description","B"),("description","A 1P"),("start_time",AT)])
def test_hostile_quote_cannot_become_a_price_or_primary(field,value):
    body = source()
    body["data"][0]["attributes"][field] = value
    result = parse(body)
    assert not result["offers"] and "research_prices" not in result


@pytest.mark.parametrize("target,field,value",[
    ("league","name","NHL"), ("duration","name","Full"), ("projection_type","name","Combo"),
    ("new_player","team","C"), ("new_player","league_id","8"), ("new_player","league","NHL"),
    ("new_player","combo",True), ("new_player","position","G"), ("stat_type","name","Assists"),
    ("game","is_live",True), ("game","status","final"), ("game","start_time",AT),
    ("game","external_game_id","NHL_game_another")])
def test_mismatched_resource(target,field,value):
    body = source()
    next(r for r in body["included"] if r["type"] == target)["attributes"][field] = value
    assert "research_prices" not in parse(body)


@pytest.mark.parametrize("field",periods.REFS)
def test_exact_link_and_unique_resource(field):
    body = source()
    link = body["data"][0]["relationships"][field]["data"]
    link["type"] = "other"
    assert "research_prices" not in parse(body)
    link["type"] = field
    r = next(r for r in body["included"] if r["type"] == field)
    body["included"].append(dict(r,attributes={}))
    assert "research_prices" not in parse(body)
    body["included"].pop()
    r["id"] = link["id"] = "10:42"
    assert "research_prices" not in parse(body)


def captured(tmp_path, body):
    path = tmp_path / pp.FILE
    pp.save_stream(path,chunks(combined(body)),NOW)
    with pp.Current(path,NOW+1) as snap:
        main = snap.league(8)
        p = offers.prizepicks(main, "nhl", AT)
        old = deepcopy(p)
        counts = periods.merge(p, "nhl", snap, main, offers.prizepicks)
        assert {k:v for k,v in p.items() if k!="research_prices"} == {
            k:v for k,v in old.items() if k!="research_prices"}
        return p,counts


@pytest.mark.parametrize("flag",["SCOUT_RESEARCH_1220","SCOUT_PP_LADDERS","SCOUT_PP_PERIOD_PRICES"])
def test_rollback_does_not_keep_a_cached_price(tmp_path,monkeypatch,flag):
    block = captured(tmp_path,source())[0]["research_prices"]
    assert len(list(wire.groups("nhl",block["other"]))) == 2
    monkeypatch.setenv(flag,"0")
    remaining, = wire.groups("nhl",block["other"])
    assert wire.unpack("nhl",AT,remaining[0])["scope"] == "full_game"
    assert not captured(tmp_path,source())[1]
    with pp.Current(tmp_path/pp.FILE,NOW+2) as snap:
        assert "227" not in snap.header["counts"] and snap.header["listed"]["227"][1] == 1


def test_independent_limits_and_current_renewal(tmp_path,monkeypatch):
    monkeypatch.setattr(wire,"MAX_GROUPS",1)
    monkeypatch.setattr(wire,"MAX_PERIOD_GROUPS",2)
    p,r = captured(tmp_path,source(n=3))
    assert r == dict(received=3,prices=2,groups=2,rejected=0,unavailable=0,capacity=1)
    block = p["research_prices"]
    assert len(block["other"]) == 3 and wire.unpack("nhl", AT,block["other"][0][0])["scope"] == "full_game"
    inventory = quotes._inventory("nhl",wire.PP,AT,p)
    path = tmp_path / "offers.json"
    member.write(path,inventory)
    sources = {}
    receipt = current_quotes._capture(path,"nhl",wire.PP,BEFORE,None,price_sources=sources)
    doc = current_quotes._combine("nhl",None,None,{wire.PP:receipt},BEFORE)
    primary = deepcopy(doc["rows"])
    price_options.attach(doc,sources,BEFORE,member.MAX_BYTES)
    assert doc["rows"] == primary and doc["pp_period_prices"]["sent"] == 2
    assert len(doc["research_prices"][wire.PP]["other"]) == 3
    renewal = dict(sport="nhl",feeds=doc["feeds"],rows=primary)
    price_options.attach(renewal,{},BEFORE,member.MAX_BYTES,previous=doc)
    assert renewal["research_prices"] == doc["research_prices"]
    for max_rows,max_bytes in ((len(primary)+1,member.MAX_BYTES),(7000,len(price_options._encode(primary))+850)):
        short = dict(sport="nhl",feeds=doc["feeds"],rows=primary)
        price_options.attach(short,sources,BEFORE,max_bytes,max_rows=max_rows)
        assert short["pp_period_prices"]["sent"] == 0 and short["pp_period_prices"]["prices"] == 2
        assert len(price_options._encode(short)) <= max_bytes
    late = dict(sport="nhl",feeds=doc["feeds"],rows=primary)
    price_options.attach(late,sources,datetime.fromtimestamp(NOW+wire.LIFE,timezone.utc),member.MAX_BYTES)
    assert "pp_period_prices" not in late and "research_prices" not in late


def test_optional_failures_counted_and_isolated(tmp_path,monkeypatch):
    good = source(n=2)
    bad = deepcopy(good)
    bad["data"][1]["attributes"]["is_promo"] = True
    assert captured(tmp_path,bad)[1] == dict(received=2,prices=1,groups=1,rejected=1,capacity=0,unavailable=0)
    for collision in (good["data"][1]["id"],prize()["data"][0]["id"]):
        conflict = deepcopy(good)
        conflict["data"][0]["id"] = collision
        assert captured(tmp_path,conflict)[1]["unavailable"] == 2
    with monkeypatch.context() as patch:
        patch.setattr(periods,"MAX_ROWS",1)
        assert captured(tmp_path,good)[1]["unavailable"] == 2
    with monkeypatch.context() as patch:
        patch.setattr(wire,"MAX_WIRE",100)
        assert captured(tmp_path,good)[1]["capacity"] == 2


def test_only_fresh_capacity_triggers_count_warning(tmp_path,monkeypatch):
    monkeypatch.setattr(wire,"MAX_PERIOD_GROUPS",1)
    monkeypatch.setattr(quotes,"record_quote_history",lambda *a,**k:{"state":"ok"})
    monkeypatch.setattr(quotes,"ensure_quote_history",lambda *a,**k:None)
    calls = []
    def read(path):
        calls.append(path)
        pp.save_stream(path,chunks(combined(source(n=2))),NOW)
    result = quotes.combined(tmp_path,clock=lambda:NOW+1,reader=read)
    assert len(calls)==1 and result["sports"]["nhl"]["period_prices"]["capacity"]==1
    path = tmp_path / "nhl" / "quote-status.json"
    original = json.loads(path.read_text())
    original["period_prices"]["raw"] = "not allowed"
    path.write_text(json.dumps(original))
    env = {"SCOUT_NEW_SPORTS_PRIZEPICKS":"1"}
    def check(delta):
        row = next(x for x in capture_health.status(tmp_path,env=env,now=NOW+delta) if x["sport"]=="nhl")
        assert "not allowed" not in json.dumps(row)
        return [a for a in capture_health.alerts([row]) if a["code"] == "new_sports_price_coverage"]
    assert len(check(2)) == 1 and not check(301)
    original["period_prices"].update(capacity=0,rejected=1)
    path.write_text(json.dumps(original))
    assert not check(2)
    original["period_prices"].update(capacity=1,rejected=1)
    path.write_text(json.dumps(original))
    assert not check(2)
