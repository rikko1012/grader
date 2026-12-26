"""Adversarial NHL rereads through the real shot, shift and storage parsers."""
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest
from requests import HTTPError
from sports.new_sports import nhl_first_period as period, split_collect, store
from sports.tests.test_collector_recovery_1226 import EID, HockeyClient, NOW, hockey, migrated


def shift(side, pid, seconds, first, shifts=14):
    def row(*cells):
        return "<tr>"+"".join("<td>"+str(x)+"</td>" for x in cells)+"</tr>"
    def line(p,s,n):
        return row(p,n,"",f"{s//60}:{s%60:02d}","","","")
    title=side.title()
    team="AAA" if side=="home" else "BBB"
    head="".join(row(x) for x in ("TOI Shift Report","Final","Game 0412","December 10, 2025",
                                  team+" "+title, team+" "+title+" Game 14"))
    return ((head if pid in (4,11) else "")+row(str(pid)+" Name")+row(*period.HEAD)+line("1",first,2 if first else 0)
            +line("2",seconds-first,shifts-2 if first else shifts)+line("TOT",seconds,shifts))


def run(tmp_path, monkeypatch, issue):
    game,boxes,_=hockey()
    game["homeTeam"]["sog"]=6
    game["awayTeam"]["sog"]=0
    who=boxes[2]["player_id"]
    cursor=migrated(tmp_path,"nhl",boxes,checked_faces=True)
    monkeypatch.setattr(split_collect.splits,"faceoffs",lambda *a:{(1,"4"):2})
    revised=False
    def desc(n):
        return dict(number=n,periodType="REG")
    def event(n,kind,code,t,**kw):
        return dict(periodDescriptor=desc(n),typeDescKey=kind,typeCode=code,timeInPeriod=t,**kw)
    def shots(n,players):
        return [event(n,"shot-on-goal",506,"04:10",eventId=10*n+i,
                      details=dict(shootingPlayerId=pid,eventOwnerTeamId=1)) for i,pid in enumerate(players)]
    class Reports(HockeyClient):
        def get(self,url):
            correction = revised and issue.endswith("correction")
            if "play-by-play" in url:
                if revised and issue=="offline":
                    raise HTTPError(response=SimpleNamespace(status_code=404))
                roster=[dict(playerId=p,teamId=1,sweaterNumber=p,positionCode="C") for p in (4,3,6)]
                first=[3] if correction else [3,6]
                second=[3,4,6,6] if correction else [3,4,6]
                plays=([event(1,"period-start",502,"00:00"),event(1,"goal",505,"04:10",eventId=1,
                         details=dict(scoringPlayerId=4,eventOwnerTeamId=1))]
                       +shots(1,first)+[event(1,"period-end",509,"20:00")]+shots(2,second))
                return json.dumps(dict(game,plays=plays,rosterSpots=roster))
            if "right-rail" in url:
                url="https://www.nhl.com/scores/htmlreports/20252026/T{}020412.HTM"
                return json.dumps(dict(shotsByPeriod=[dict(periodDescriptor=desc(n),home=s,away=0)
                             for n,s in enumerate([2,4,0] if correction else [3,3,0],1)],
                             gameReports=dict(toiHome=url.format("H"),toiAway=url.format("V"))))
            if "/TH" in url:
                if revised and issue=="home_missing_correction":
                    raise HTTPError(response=SimpleNamespace(status_code=404))
                if revised and issue=="bad_home_correction":
                    return "<table></table>"
                rows=[]
                for i,pid in enumerate((4,3,6)):
                    if revised and issue=="partial" and pid==6:
                        continue
                    conflict = revised and (issue=="all_conflict" or issue=="one_conflict" and pid==6)
                    changed = revised and pid==6
                    seconds = (12+i)*60 + int(changed and issue=="away_missing_total")
                    shifts = 14 + int(changed and issue=="away_missing_shifts")
                    played = 100 + int(changed and issue=="away_missing_played")
                    rows.append(shift("home",pid,seconds,0 if conflict else played,shifts))
                return "".join(rows)
            if "/TV" in url:
                if revised and issue.startswith("away_missing"):
                    raise HTTPError(response=SimpleNamespace(status_code=404))
                return shift("away",11,700,180)
            return super().get(url)
    def tick(at):
        status=split_collect.batch("nhl",None,tmp_path,client=Reports([game]),clock=lambda:at)
        row=store.history(cursor.parent/"history.db","nhl",who)[0]
        return status,row
    first,old=tick(NOW)
    assert first["period_expected"]==first["period_verified"]==3, first
    assert old["stats"][period.FIELD]==1
    mate=boxes[0]["player_id"]
    target=cursor.parent/"history.db"
    before=store.history(target,"nhl",mate)[0]
    revised=True
    status,new=tick(NOW+timedelta(hours=12))
    if issue!="all_conflict":
        assert before==store.history(target,"nhl",mate)[0]
    return old,status,new


@pytest.mark.parametrize("issue",["partial","offline","one_conflict","all_conflict","away_missing_correction",
                            "home_missing_correction","bad_home_correction","away_missing_unchanged",
                            "away_missing_played","away_missing_shifts","away_missing_total"])
def test_earlier_fact_survives_only_a_weaker_report(tmp_path,monkeypatch,issue):
    old,status,new=run(tmp_path,monkeypatch,issue)
    assert status["period_verified"]<3
    if issue in ("partial","offline","away_missing_unchanged"):
        assert old==new
    else:
        assert period.FIELD not in new["stats"] and "first_period" not in new["context"]


@pytest.mark.parametrize("missing", ["away","home"])
@pytest.mark.parametrize("code", [404,403,429])
def test_one_report_never_authorizes_a_new_result_or_ignores_a_hold(missing,code):
    from sports.tests.nhl_period_case import fixture
    game, _, feed, rail, reports = fixture()
    calls=[]
    def get(url):
        side="home" if url==rail["gameReports"]["toiHome"] else "away"
        calls.append(side)
        if side==missing:
            raise HTTPError(response=SimpleNamespace(status_code=code))
        return "".join("<tr><td>"+"</td><td>".join(r)+"</td></tr>" for r in reports[side])
    hints={}
    if code in (403,429):
        with pytest.raises(HTTPError):
            period.collect(game,SimpleNamespace(get=get),(feed,rail),hints)
        assert calls[-1]==missing and not hints
    else:
        assert not period.collect(game,SimpleNamespace(get=get),(feed,rail),hints)
        assert calls==["home","away"]
        assert len(hints["nhl:nhl:4"])==(4 if missing=="home" else 7)
        assert len(hints["nhl:nhl:6"])==(4 if missing=="away" else 7)


def test_zero_ice_and_zero_shots_are_distinct_during_a_partial_reread():
    from sports.tests.nhl_period_case import details
    boxes,facts=details()
    for box,row in zip(boxes,facts):
        played,total,shifts,pos=row["context"]["first_period"]
        count=row["stats"].get(period.FIELD,0)
        short=(box["team"],pos,total,count)
        assert period.unchanged(box,row,short)
        full=short[:3]+(box["stats"]["minutes"]*60,shifts,played,count)
        assert period.unchanged(box,row,full)
        assert not period.unchanged(box,row,full[:5]+(0 if played else 1,count))
