"""Archived rosters never become pregame approvals for live map props."""
from copy import deepcopy
from contextlib import closing
import sqlite3

import pytest

from sports.new_sports import facts, store, vlr_later as vl

OLD = "2026-12-11T10:00:00+00:00"
FIRST = "2026-12-13T10:00:00+00:00"
START = "2026-12-14T01:00:00+00:00"
NOW = "2026-12-14T01:35:00+00:00"
LOCK = "2026-12-14T04:00:00+00:00"
EID = "valorant:vlr:123"
ATHLETE = "valorant:vlr:100"


def setup(d, problem=None):
    e=dict(id=EID,sport="valorant",source="vlr",start=START,status="scheduled",context={"best_of":5},
           teams=[dict(id="A",aliases=["Red"]),dict(id="B",aliases=["Blue"])])
    roster, rows = [], []
    for i in range(10):
        t = i>=5
        nm = f"Nick{i}"
        roster.append(dict(id=f"valorant:vlr:{100+i}",event_id=EID,team_id="B" if t else "A",
                           sport="valorant",name=nm))
        o=dict(event_id="valorant:prizepicks:55",sport="valorant",platform="prizepicks",player=nm.lower(),
               team="Blue" if t else "Red",opponent="Red" if t else "Blue",offer_id=str(i),
               player_id=f"valorant:prizepicks:{i+1}",stat="kills",scope="map4",line=18.5,
               start=LOCK,observed_at=NOW)
        rows.append(dict(offer=o,quote=dict(fresh=True,evaluated_at=NOW),no_forecast="no_forecast"))
    if problem=="different":
        e["teams"][0]["aliases"][0]="Red New"
    if problem=="bo3":
        e["context"]["best_of"]=3
    if problem=="duplicate":
        roster[-1]["id"]=roster[0]["id"]
    if problem=="incomplete":
        roster.pop()
    if problem=="rematch":
        facts.append(d,"valorant","event","valorant:vlr:55",dict(e,id="valorant:vlr:55",start=LOCK),FIRST)
    facts.append(d,"valorant","event",EID,e,FIRST)
    facts.append(d,"valorant","roster",EID,roster,START if problem=="late" else FIRST)
    def result(idx,position,k,known=FIRST):
        return dict(sport="valorant",source="vlr",event_id=f"valorant:vlr:{idx}",player_id=ATHLETE,
                    start=OLD,name="Nick0",team="Red",opponent="Blue",observed_at=known,known_at=known,
                    stats=dict(kills=k,rounds=20),scope="map"+str(position),
                    context=dict(map_position=position,opponent_id="B",completed=True))
    store.append(d/"history.db",[result(12,4,11),result(12,2,13),result(13,4,35,NOW),
                                 result(123,4,99),result(14,4,55,START)])
    return rows


def test_exact_only_and_separate_context(tmp_path):
    r=setup(tmp_path)
    before=deepcopy(r)
    assert vl.attach(tmp_path,r,NOW,50000,5)==1
    x=r[0]
    log=x["research_log"]
    assert log["games"]==[["valorant:vlr:12", OLD, "Blue", 11]]
    assert log["games"]==x["meetings"]
    assert log["active_series"] and log["pregame_at"]==START and "point" not in log
    assert x["vlr_prior"]["avg"]==12 and x["vlr_prior"]["per_round"]==.6
    assert all(set(row)-{"meetings","research_log","vlr_prior"}==set(b) and
               all(row[k]==v for k,v in b.items()) for row,b in zip(r,before))
    assert vl.attach(tmp_path,r,NOW,50000,5)==0
    assert "forecast" not in x and "identity" not in x and "link" not in x


def test_other_positions_only(tmp_path):
    r=setup(tmp_path)
    for x in r:
        x["offer"]["scope"]="map5"
    assert vl.attach(tmp_path,r,NOW,50000,5)==0
    assert "research_log" not in r[0] and r[0]["vlr_prior"]["count"]==2


@pytest.mark.parametrize("problem",["different","bo3","duplicate","incomplete","rematch","late",
                                   "no_athlete","wrong_athlete","alias","late_book","other_clock","identity",
                                   "tamper","expired","mixed","book_id","not_later","wrong_side","lock"])
def test_no_guesses(tmp_path,problem):
    rows=setup(tmp_path,problem)
    y=rows[-1]
    if problem=="no_athlete":rows.pop()
    if problem=="wrong_athlete":y["offer"]["player"]="typo"
    if problem=="alias":y["offer"]["team"]="blue junior"
    if problem=="late_book":y["offer"]["observed_at"]=LOCK
    if problem=="other_clock":y["offer"]["start"]=NOW
    if problem=="identity":y["link"]={"player_id":ATHLETE}
    if problem=="tamper":
        with closing(sqlite3.connect(tmp_path/"pregame.db")) as c,c:
            c.execute("UPDATE facts SET digest='incorrect'")
    if problem=="expired":rows[0]["quote"]["fresh"]=False
    if problem=="mixed":y["offer"]["scope"]="map3"
    if problem=="book_id":y["offer"]["player_id"]=rows[-2]["offer"]["player_id"]
    if problem=="not_later":
        for x in rows:x["offer"]["scope"]="map1"
    if problem=="wrong_side":y["offer"].update(team="Red",opponent="Blue")
    if problem=="lock":y["source_lock"]=START
    before=deepcopy(rows)
    assert vl.attach(tmp_path,rows,NOW,50000,5)==0
    assert rows==before


def test_disabled_or_out_of_budget(tmp_path,monkeypatch):
    rows=setup(tmp_path)
    assert vl.attach(tmp_path,rows,NOW,20,5)==0
    assert vl.attach(tmp_path,rows,NOW,50000,0)==0
    assert vl.attach(tmp_path,rows,FIRST,50000,5)==0
    monkeypatch.setenv("SPORTS_VLR_LATER","0")
    assert vl.attach(tmp_path,rows,NOW,50000,5)==0
    assert not any("vlr_prior"in x for x in rows)
