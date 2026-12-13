"""A later-map offer must not borrow the live match, even if the score is available."""
from copy import deepcopy
import json
import pytest

from sports.new_sports import cod_pregame as pg, member, identity, period_model
from sports.tests.test_cod_clock_1213 import group

PRE  = "2026-12-13T18:50:00Z"
SEEN = "2026-12-13T19:14:00Z"
AT   = "2026-12-13T19:15:00Z"
LOCK = "2026-12-13T19:40:00Z"


def fixture():
    offers, events, players=group()
    for item in [*events,*players,*offers]:
        item["observed_at"]=PRE
    rows=[]
    for o in offers[:8]:
        proof=identity.resolve(o,events,players,now=PRE)
        assert proof["resolved"]
        rows.append({"offer":dict(o,line=12.5), "forecast":{"id":"saved_1"},
                     "join":{"expires_at":"2026-12-13T18:55:00Z"},
                     "identity":{"player_id":proof["player_id"],"event_id":proof["event_id"]}})
    return {"rows":rows,"built_at":PRE,"sport":"cod"}, (events,players)


def later(pos=4, stat="kills"):
    doc, _=fixture()
    o=dict(doc["rows"][0]["offer"], start=LOCK, observed_at=SEEN, stat=stat, scope=f"map{pos}",
           offer_id="cod:prizepicks:q1",sides={"over":{},"under":{}},revision=1)
    return member._bare_row("cod",member.row_id("cod","prizepicks",o["offer_id"]),o,identity.instant(AT))


def prior(_, sport, pid, n, as_of):
    assert n==120 and sport=="cod" and as_of==PRE
    team=1 if int(pid.split(":")[-1])<4 else 2
    games=[]
    for j in range(1,5):
        for i in range(1,6):
            games.append(dict(event_id=f"cod:breakingpoint:{500+j}",player_id=pid,source="breakingpoint",
                 sport="cod", start=f"2026-12-{13-j:02}T12:00:00Z", known_at=PRE, scope=f"map{i}",
                 team=team,opponent=3-team, context=dict(title_id=15, map_name="Sky", mode="hardpoint",
                 completed=True,map_position=i,best_of=5,map_id=i+20), stats=dict(kills=i*4, deaths=2)))
    # The current game even on a backdated row, a later correction, and a stale season.
    g=games[3]
    games.extend([dict(g,event_id="cod:breakingpoint:100",stats={"kills":200}),
                  dict(g,event_id="cod:breakingpoint:999",known_at=SEEN,stats={"kills":400}),
                  dict(g,event_id="cod:breakingpoint:998",context=dict(g["context"],title_id=14)),
                  dict(g,event_id="cod:breakingpoint:997",start=AT)])
    return games


def save(root):
    d,known=fixture()
    pg.remember(root,d,known=known)
    assert len(pg.load(root))==1


def apply(root, rows, room=10**6, seconds=2):
    return pg.attach(root,rows,AT,room,seconds,history=prior)


@pytest.mark.parametrize("pos,stat,expected",[(2,"kills",8),(3,"kd_ratio",6),(4,"kills",16),(5,"kills",20)])
def test_locked_series_is_only_research(tmp_path, pos, stat, expected):
    row=later(pos,stat)
    before=deepcopy(row)
    save(tmp_path)
    assert apply(tmp_path,[row])==1
    assert {k:row[k]for k in before}==before
    assert not {"forecast","identity","join","policy"}&set(row)
    log=row["research_log"]
    assert log["pregame_at"]==PRE and log["scope"]==f"map{pos}"
    assert len(log["games"])==len(row["meetings"])==4
    assert {g[3]for g in log["games"]}=={expected}
    assert log["point"]["projection"]==expected
    assert [m["position"]for m in row["map_mix"]]==[pos]
    out=member._validate_bare(row,{"rev":1,"line":12.5},"over",identity.instant(AT))
    assert not out["ok"] and "withheld" in out["problems"]
    with pytest.raises(period_model.Skip):
        period_model.eligible("cod",row,AT,identity.instant(AT))


@pytest.mark.parametrize("key,value",[
    ("event_id","cod:prizepicks:1000"),("player_id","cod:prizepicks:1000"),("start",AT),
    ("player","other"), ("team","outsider"), ("opponent","outsider"),
    ("scope","series"),("scope","map1"),("scope","map6"),("variant","demon"),("sport","valorant"),
    ("platform","underdog"), ("observed_at",PRE),("observed_at",LOCK), ("start","2026-12-14T19:40:00Z")])
def test_no_cross_match_or_unoffered_scope(tmp_path,key,value):
    save(tmp_path)
    r=later()
    r["offer"][key]=value
    assert not apply(tmp_path,[r]) and "research_log" not in r


def test_limits_bad_locks_and_no_name_fallback(tmp_path,monkeypatch):
    r=later()
    assert not apply(tmp_path,[r])
    save(tmp_path)
    assert not apply(tmp_path,[r],room=20)
    assert not apply(tmp_path,[r],seconds=0)
    assert not apply(tmp_path,[dict(r,quote=dict(r["quote"],expires_at=AT))])
    assert not apply(tmp_path,[dict(r,source_lock=AT)])
    assert not apply(tmp_path,[r,dict(r,link={"event_id":"cod:breakingpoint:777"})])
    monkeypatch.setenv("SPORTS_COD_LATER_MAPS","0")
    assert not apply(tmp_path,[r])
    monkeypatch.setenv("SPORTS_COD_LATER_MAPS","1")
    packet=json.loads((tmp_path/pg.NAME).read_bytes())
    packet["anchors"][next(iter(packet["anchors"]))]["event"]["id"]="cod:breakingpoint:999"
    (tmp_path/pg.NAME).write_text(json.dumps(packet))
    assert not apply(tmp_path,[r])


def test_partial_or_inferred_roster_remains_unproven(tmp_path):
    d, known=fixture()
    d["rows"][0]["inferred_roster"]=True
    pg.remember(tmp_path,d,known=known)
    assert not pg.load(tmp_path)
    save(tmp_path)
    d["rows"][1]["identity"]["player_id"]="cod:breakingpoint:11"
    pg.remember(tmp_path,d,known=known)
    assert not pg.load(tmp_path)
