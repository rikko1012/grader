"""Shared slates, original source times and cross-sport isolation."""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from sports import pp_slate as pp,ud_slate as ud,expansion_board as eb,net
from sports.new_sports import quotes,underdog,offers,capture_health,cod_slots,settle,splits,split_collect
from sports.tests.test_cod_paired_1213 import slate, AT
from sports.tests.test_verified_splits_1213 import _nhl

FIX = Path(__file__).parent/'fixtures/new_sports_1210'
NOW = datetime.fromisoformat('2026-12-11T04:00:00+00:00').timestamp()


def prize():
    data=json.loads((FIX/'pp_nhl.json').read_text())
    data['meta']=dict(current_page=1,total_pages=1)
    return data


def dog():
    data=json.loads((FIX/'ud_cbb.json').read_text())
    return {k:data[k] for k in ('appearances','games','over_under_lines','players')}


def chunks(body):
    data=json.dumps(body).encode()
    return (data[i:i+73] for i in range(0,len(data),73))


def test_one_send_isolated_leagues_revisions_and_retry(tmp_path,monkeypatch):
    calls=[]
    def send(path):
        calls.append(1)
        return pp.save_stream(path,chunks(prize()),NOW)
    monkeypatch.setattr(quotes,"record_quote_history",lambda *a,**k:{"state":"ok"})
    r=quotes.combined(tmp_path,clock=lambda:NOW+9,reader=send)
    assert r['status']=='captured' and set(r['sports'])==set(offers.PP_LEAGUES)
    assert quotes.combined(tmp_path,clock=lambda:NOW+98,reader=send)['status']=='paced'
    assert calls==[1]
    for sport,item in r['sports'].items():
        assert item['checked_at']==NOW
        assert bool(item['received'])==(sport=='nhl')
        board=json.loads((tmp_path/sport/'offers.json').read_text())
        assert bool(board['offers'])==(sport=='nhl')
        assert all(o['sport']==sport and datetime.fromisoformat(o['observed_at']).timestamp()==NOW for o in board['offers'])
    with pp.Current(tmp_path/pp.FILE,NOW+3) as snap:
        assert snap.league(145)['included']==[]
        assert snap.league(8)['data']==prize()['data']
    with pytest.raises(ValueError),pp.Current(tmp_path/pp.FILE,NOW+pp.MAX_AGE+1):
        pass
    rows=capture_health.status(tmp_path,env={'SCOUT_NEW_SPORTS_PRIZEPICKS':'1'},now=NOW+301)
    assert rows and all(r['state']=='stale' for r in rows)


@pytest.mark.parametrize('mutate',[
    lambda d:d['meta'].update(total_pages=2),lambda d:d.update(links={'next':'page 2'}),
    lambda d:d['data'].append(d['data'][0]),lambda d:d['included'].clear(),
    lambda d:d['data'].clear(),lambda d:d['meta'].update(total_count=5000),
])
def test_partial_response_never_replaces_valid_slate(tmp_path,mutate):
    f=tmp_path/pp.FILE
    pp.save_stream(f,chunks(prize()),NOW)
    raw=f.read_bytes()
    data=prize()
    mutate(data)
    with pytest.raises(ValueError):
        pp.save_stream(f,chunks(data),NOW+200)
    assert raw==f.read_bytes()


def test_shared_feed_hold_respected_without_retiming(tmp_path):
    def send(path):
        raise net.HttpError(429,'https://example.org',not_before=NOW+230,held=True)
    board=tmp_path/'nhl'/'offers.json'
    board.parent.mkdir()
    board.write_text('old')
    resp=quotes.combined(tmp_path,clock=lambda:NOW,reader=send)
    assert resp["retry_at"]==NOW+231 and resp["status"]=="retry_scheduled"
    assert quotes.combined(tmp_path,clock=lambda:NOW+200,reader=lambda p:pytest.fail())['status']=='paced'
    with sqlite3.connect(tmp_path/'quote-jobs.db') as db:
        assert not db.execute("select * from sends").fetchall()
    assert board.read_text()=='old'


def test_league_error_is_local_and_archive_busy_does_not_drop_live(tmp_path,monkeypatch):
    real=quotes.prizepicks
    def bad(body,sport,at):
        if sport=='mlb':raise ValueError()
        return real(body,sport,at)
    monkeypatch.setattr(quotes,'prizepicks',bad)
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{"state":"busy"})
    r=quotes.combined(tmp_path,clock=lambda:NOW,reader=lambda path:pp.save_stream(path,chunks(prize()),NOW))
    assert r["status"]=="partial" and r["sports"]["mlb"]["status"]=="retry_scheduled"
    assert r["sports"]["nhl"]["offers"] and r["sports"]["nhl"]["history_error"]
    assert json.loads((tmp_path/'nhl'/'offers.json').read_text())["offers"]


def test_underdog_uses_one_real_index_and_only_coherent_games(tmp_path):
    b=dog()
    r=quotes.combined(tmp_path,platform='underdog',clock=lambda:NOW+10,
                      reader=lambda path:ud.save_stream(path,chunks(b),NOW))
    assert r['status']=='captured' and r['sports']['cbb']['offers']==2
    assert not r['sports']['cod']['offers']
    path=tmp_path/ud.FILE
    old=path.read_bytes()
    b['players'].clear()
    with pytest.raises(ValueError):
        ud.save_stream(path,chunks(b),NOW+20)
    assert old==path.read_bytes()


def test_cod_multigame_group_requires_provider_game_title_and_exact_map():
    b=dog()
    p=b["players"][0]
    g=b["games"][0]
    g["sport_id"]=p["sport_id"]="ESPORTS"
    p.update(first_name="CoD:",last_name="Exact",team_id=b["appearances"][0]["team_id"])
    for n,l in enumerate(b["over_under_lines"]):
        l["over_under"]["appearance_stat"]["stat"]=f"kills_on_game_{n+1}"
    def read():
        return underdog.parse(b,'cod','2026-12-11T04:00:00+00:00')['offers']
    parsed=read()
    assert [(x['player'],x['scope']) for x in parsed]==[("Exact","map1"),("Exact","map2")]
    assert all(x['team']==x["team_name"] and x["opponent"]==x["opponent_name"] for x in parsed)
    b["appearances"][0]["sport_id"] = "VAL"
    assert not read()
    b["appearances"][0].pop("sport_id")
    p["first_name"]="OTHER:"
    assert not read()
    p.update(first_name="CoD:",team_id="conflict")
    assert not read()


def test_no_cross_platform_reciprocal_pairing():
    books,events,players=slate()
    other=[dict(v,platform="underdog",event_id=v["event_id"].replace("prizepicks","underdog"),
                player_id=v["player_id"].replace("prizepicks","underdog")) for v in books]
    assert not cod_slots.paired(books[:8]+other[8:],events,players,AT)
    pairs=cod_slots.paired(books+other,events,players,AT)
    assert len(pairs)==32
    for o in other:
        r=pairs[cod_slots.person(o)]
        assert settle.identity_problem(o,r,at=AT) is None
        r["proof"]["paired_slot"][0]="cod:prizepicks:43"
        assert settle.identity_problem(o,r,at=AT)


def test_verified_ice_time_and_faceoffs_are_distinct():
    assert offers.period("nhl","Time On Ice","Full")==("minutes","full_game")
    assert offers.period("nhl","Faceoffs Won","Full")==("faceoffs_won","full_game")
    game,_=_nhl()
    def row(i,t,opp,w,l):
        return dict(playerId=i,gameId=game["id"],gameDate=game["gameDate"],gamesPlayed=1,
                    teamAbbrev=t,opponentTeamAbbrev=opp,totalFaceoffWins=w,totalFaceoffLosses=l,totalFaceoffs=w+l)
    raw=[row(4,"AAA","BBB",6,9),row(3,"BBB","AAA",9,6),row(6,"AAA","BBB",0,0)]
    assert splits.faceoffs(game,raw)=={(1,'4'):6,(2,'3'):9,(1,'6'):0}
    assert not splits.faceoffs(game,raw[:-2])
    assert not splits.faceoffs(game,raw+raw)
    for changes in ({"gameId":9},{"gameDate":"2026-01-01"},{"totalFaceoffWins":None},{"totalFaceoffs":6},
                    {"teamAbbrev":"CCC"},{"gamesPlayed":0}):
        assert not splits.faceoffs(game,[dict(raw[0],**changes),*raw[1:]])


def test_faceoff_feed_reads_complete_stable_pages():
    day="2026-12-11"
    rows=[dict(gameId=123,playerId=n,gameDate=day) for n in range(1,106)]
    class Client:
        def get(self,url):
            n=100 if "start=100" in url else 0
            return json.dumps(dict(total=105,data=rows[n:n+100]))
    assert split_collect._faceoffs(day,Client())=={"nhl:nhl:123":rows}
    rows[100]=rows[99]
    with pytest.raises(ValueError):
        split_collect._faceoffs(day,Client())


def test_toi_does_not_redefine_frozen_count_forecast():
    from sports.new_sports import research,forecast
    game,boxes=_nhl()
    assert not {"minutes","faceoffs_won"} & forecast.MARKETS["nhl"].keys()
    b=boxes[0]
    b["stats"]["minutes"]=19.75
    card=research.card([b],"nhl",b["player_id"],"minutes",19.5,before="2026-12-31T15:00:00+00:00")
    assert card["games"][0]["value"]==19.75

@pytest.mark.parametrize("lid,sport,name",[(14,"soccer","EPL"),(5,"tennis","TENNIS")])
def test_expansion_reuses_exact_clock_without_resetting_age(tmp_path,monkeypatch,lid,sport,name):
    body=prize()
    path=tmp_path/pp.FILE
    for row in body["data"]:
        row["relationships"]["league"]["data"]["id"]=str(lid)
        row["attributes"]["odds_type"]="standard"
    league=next(r for r in body["included"] if r["type"]=="league")
    league["id"]=str(lid)
    league["attributes"]["name"]=name
    pp.save_stream(path,chunks(body),NOW)
    monkeypatch.setattr(pp,"location",lambda:path)
    monkeypatch.setattr(pp.time,"time",lambda:NOW+10)
    monkeypatch.setattr(eb,"root",lambda s:tmp_path/s)
    monkeypatch.setattr(eb,"pp_leagues_on",lambda:True)
    def parse(data,sp,at,tab):
        if not data["data"]:return []
        assert sp==sport and tab==(None if lid==5 else 14)
        return [dict(offer_id=r["id"],observed_at=at,variant="standard") for r in data["data"]]
    monkeypatch.setattr(eb.adapters,"prizepicks",parse)
    rows,status=eb._shared_pp(sport)
    assert status["combined"] and len(rows)==len(body["data"])
    assert all(datetime.fromisoformat(x["observed_at"]).timestamp()==NOW for x in rows)
    assert datetime.fromisoformat(status["checked_at"]).timestamp()==NOW
    monkeypatch.setattr(pp.time,"time",lambda:NOW+pp.MAX_AGE+1)
    assert eb._shared_pp(sport) is None


def test_bad_global_shape_automatically_returns_to_paced_fallback(tmp_path,monkeypatch):
    def bad(path):
        raise ValueError("invalid feed")
    a=quotes.combined(tmp_path,clock=lambda:NOW,reader=bad)
    assert a["status"]=="retry_scheduled"
    monkeypatch.setattr(quotes,"tick",lambda root,platform:{"fallback":platform})
    assert quotes.combined(tmp_path,clock=lambda:NOW+60)["fallback"]=="prizepicks"
    assert quotes.combined(tmp_path,clock=lambda:NOW+915,reader=lambda p:pp.save_stream(
        p,chunks(prize()),NOW+912))["status"]=="captured"
