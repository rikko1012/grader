"""Fixture dates with new offers cannot wait behind price updates or renew expired evidence."""
import json
from datetime import datetime,timezone
import pytest
from sports.new_sports import automatic, discover, identity

NOW = datetime(2026,12,13,23,15,tzinfo=timezone.utc)
START = "2026-12-15T03:00:00Z"


def offer(start=START, team="ASU", opponent="ORST"):
    return dict(sport="cbb", start=start, team=team, opponent=opponent, player="Player 9", platform="underdog", event_id="evt", player_id="pid")


def advance(offers, state, fresh=True):
    dates,ix,extra,follow=discover._calendar_queue(offers,NOW,state)
    return discover._calendar_state(dates,ix,extra,{"42"},NOW.isoformat(),fresh),follow


def test_new_game_outranks_cursor_but_a_price_update_does_not():
    rows=[offer(),offer("2026-12-17T03:30:00Z","ORE","SOU")]
    state,again=advance(rows,dict(date_index=1))
    assert state["date"]=="2026-12-14" and again
    assert state["date_index"]==1
    state,again=advance([dict(r,line=2,price=3)for r in rows]*6,state)
    assert state["date"]=="2026-12-15" and again
    state,again=advance(rows,state)
    assert state["date"]=="2026-12-16" and not again
    state,again=advance(rows,state)
    assert state["date"]=="2026-12-17" and not again
    state,again=advance(rows+[offer(START,"Other","New")],state)
    assert state["date"]=="2026-12-14"


def test_resume_uses_the_day_even_when_the_numeric_index_changed():
    state,again=advance([offer()],{},False)
    assert state["done_teams"]==["42"] and not state["calendars"]
    rows=[offer(),offer("2026-12-14T01:00:00Z","UCLA","WASH")]
    state,again=advance(rows,state)
    assert state["date"]=="2026-12-14" and again and state["calendars"]


def test_partial_queues_and_clock_moves_do_not_starve_the_other_dates():
    state={}
    seen=set()
    for i in range(16):
        state,_=advance([offer("2026-12-15T03:%02d:00Z"%i),offer("2026-12-17T20:30:00Z","A","B")],state)
        seen.add(state["date"])
    assert seen=={"2026-12-14","2026-12-15","2026-12-16","2026-12-17"}


@pytest.mark.parametrize("time,date",[("03:00","2026-12-14"),("20:30","2026-12-15")])
def test_both_dates_available_around_midnight(time,date):
    dates,i,_,_=discover._calendar_queue([offer("2026-12-15T"+time+":00Z")],NOW,{})
    assert str(dates[i])==date and len(dates)==2
    assert not discover._calendar_queue([offer(NOW.isoformat())],NOW,{})[0]


def test_live_style_roster_pass_has_single_schedule_request_and_no_provider_time_override(tmp_path,monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return NOW
    monkeypatch.setattr(discover,"datetime",Clock)
    directory=tmp_path/"cbb"
    directory.mkdir()
    (directory/"underdog-offers.json").write_text(json.dumps(dict(offers=[offer()])))
    (directory/"entities-progress.json").write_text(json.dumps(dict(date_index=1)))
    calls=[]
    class Client:
        def get(self,url):
            calls.append(url)
            if "scoreboard?" in url:
                assert "dates=20261214" in url
                teams=[{"team":{"id":k,"abbreviation":v}}for k,v in (("9","ASU"),("204","ORST"))]
                e=dict(id=401921737,competitors=teams,date=START,status={"type":{"state":"pre"}})
                return json.dumps(dict(events=[dict(competitions=[e])]))
            tid=url.split("/")[-2]
            return json.dumps(dict(team={"id":tid},athletes=[dict(id=tid,displayName="Player "+tid)]))
    a=discover.batch("cbb",NOW.date(),tmp_path,client=Client())
    assert a["cycle_complete"] and a["events"]==1 and a["rosters_fetched"]==2 and len(calls)==3
    events,people=discover.load(directory,NOW.isoformat())
    assert identity.resolve(offer(),events,people,now=NOW.isoformat())["resolved"]
    assert not identity.resolve(dict(offer(),opponent="wrong"),events,people,now=NOW.isoformat())["resolved"]
    assert not identity.resolve(offer("2026-12-15T05:30:00Z"),events,people,now=NOW.isoformat())["resolved"]


def test_followup_keeps_the_incomplete_cadence(tmp_path):
    stamp=NOW.timestamp()
    def fetch(*a,**k):
        return dict(cycle_complete=True,needs_calendar_followup=True)
    automatic.tick(tmp_path,now=stamp,sport="cbb",kind="entities",entity_collector=fetch)
    with automatic.connect(tmp_path)as con:
        assert con.execute("SELECT due FROM jobs WHERE sport='cbb' AND kind='entities'").fetchone()[0]==stamp+300
