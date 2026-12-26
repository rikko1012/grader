"""One bad roster, source or lookup never authorizes an old or guessed result."""
from datetime import datetime, timedelta
import json
import sqlite3

import pytest

from sports import results_values as values
from sports.new_sports import discover, identity, member_research, splits, store
from sports.tests.test_new_sports_shadow_1211 import game, offer
from sports.tests.test_verified_splits_1213 import _cfb, START, AT, ASOF, NEXT


NOW = "2026-12-31T23:52:00+00:00"
OLD = "2026-12-31T23:00:00+00:00"
FRESH = "2026-12-31T23:49:00+00:00"
KICK = "2027-01-01T01:00:00+00:00"


def write(path, **data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf8")


def fixture(stamp=FRESH, start=KICK):
    return dict(id="cbb:espn:12",sport="cbb",source="espn",start=start,status="scheduled",observed_at=stamp,
                teams=[dict(id="1",aliases=["AAA"]),dict(id="2",aliases=["BBB"])])


def player(pid, name, team="1"):
    return dict(id="cbb:espn:"+pid,sport="cbb",team_id=team,name=name,observed_at=FRESH,role="G")


def providers():
    return [dict(offer(str(i), sport="cbb", start=datetime.fromisoformat(KICK)), player=name,
                 player_id="cbb:prizepicks:"+pid, observed_at=FRESH, stat=stat)
            for i,(name, pid, stat) in enumerate([("Pat One","1","points"),("Pat One","1","rebounds"),
                                                  ("Pat Two","2","points")])]


def test_calendar_uses_observation_clock_not_filename_or_year(tmp_path):
    directory = tmp_path/"cbb"
    future = directory/"calendar"/"2027-01-01.json"
    past = directory/"calendar"/"2026-12-31.json"
    write(future, observed_at=OLD, events=[fixture(OLD,"2027-01-01T03:00:00+00:00")])
    write(past, observed_at=FRESH, events=[fixture()])
    write(directory/"rosters"/"1.json",observed_at=FRESH,players=[player("1","Pat One")])
    events, players = discover.load(directory,NOW)
    assert events == [fixture()]
    assert identity.resolve(providers()[0],events,players,now=NOW)["resolved"]
    # A later date on disk cannot override a newer correction. Equal source
    # times with different kickoffs leave the event unresolved.
    write(future,observed_at=FRESH,events=[fixture(start="2027-01-01T03:00:00+00:00")])
    assert discover.load(directory,NOW) == ([],[])
    write(future,observed_at=NOW,events=[dict(fixture(NOW),status="canceled")])
    assert discover.load(directory,NOW) == ([],[])
    write(future,observed_at=NOW,events=[fixture(NOW)])
    assert discover.load(directory,NOW)[0] == [fixture(NOW)]
    assert discover.load(directory,"2027-01-01T06:00:01+00:00") == ([],[])


@pytest.mark.parametrize("bad", ["{", "null", "[]", '{"observed_at":"not-a-date"}'])
def test_corrupt_file_isolated_and_new_roster_read_on_next_build(tmp_path,bad):
    directory = tmp_path/"cbb"
    write(directory/"calendar"/"2026-12-31.json",observed_at=FRESH,events=[fixture()])
    (directory/"calendar"/"2027-01-01.json").write_text(bad)
    opponents = directory/"rosters"/"2.json"
    write(directory/"rosters"/"1.json",observed_at=FRESH,players=[player("1","Pat One")])
    opponents.write_text(bad)
    events, players = discover.load(directory,NOW)
    assert events == [fixture()] and players == [player("1","Pat One")]
    write(opponents,observed_at=FRESH,players=[player("2","Ray New","2")])
    assert [p["id"] for p in discover.load(directory,NOW)[1]] == ["cbb:espn:1","cbb:espn:2"]
    write(opponents,observed_at=FRESH,players=[player("2","Ray New","1")])
    assert discover.load(directory,NOW)[1] == players


def test_duplicate_athlete_name_revision_never_silently_reassigns(tmp_path):
    directory = tmp_path/"cbb"
    write(directory/"calendar"/"2026-12-31.json",observed_at=FRESH,events=[fixture()])
    team = directory/"rosters"/"1.json"
    one, two = player("1","Pat One"), player("2","Pat Two")
    write(team,observed_at=FRESH,players=[one,dict(one,name="Pat Two"),two])
    events, roster = discover.load(directory,NOW)
    assert roster == [two]
    assert not identity.resolve(providers()[0],events,roster,now=NOW)["resolved"]
    write(team,observed_at=NOW,players=[dict(one,name="Pat One Jr.",observed_at=NOW)])
    assert discover.load(directory,NOW)[1][0]["name"] == "Pat One Jr."
    write(team,observed_at=NOW,players=[dict(one,observed_at=NOW)])
    assert identity.resolve(providers()[0],*discover.load(directory,NOW),now=NOW)["resolved"]


@pytest.mark.parametrize("failure",[sqlite3.OperationalError, TimeoutError, OSError])
def test_player_failure_holds_its_siblings_and_next_pass_recovers(tmp_path, monkeypatch, failure):
    directory = tmp_path/"cbb"
    write(directory/"calendar"/"2026-12-31.json",observed_at=FRESH,events=[fixture()])
    write(directory/"rosters"/"1.json",observed_at=FRESH,players=[player("1","Pat One"), player("2","Pat Two")])
    store.append(directory/"history.db",[game("1",1,pts=18,sport="cbb"), game("2",1,pts=14,sport="cbb")])
    original, calls = store.history, []
    def reader(path,sport,pid,*args,**kwargs):
        calls.append(pid)
        if len(calls) == 1:
            raise failure("unavailable")
        return original(path,sport,pid,*args,**kwargs)
    monkeypatch.setattr(store,"history",reader)
    rows = [dict(offer=o) for o in providers()]
    metrics = {}
    assert member_research.attach(directory,"cbb",rows,NOW,50000,3,metrics=metrics) == 1
    assert calls == ["cbb:espn:1","cbb:espn:2"] and metrics["history_read_errors"] == 1
    assert ["research_log" in r for r in rows] == [False,False,True]
    assert rows[-1]["research_log"]["games"][0][3] == 14
    rows = [dict(offer=o) for o in providers()]
    assert member_research.attach(directory,"cbb",rows,NOW,50000,3) == 3
    assert [r["research_log"]["games"][0][3] for r in rows] == [18,4,14]
    assert all("forecast" not in r and "policy" not in r for r in rows)


def test_exact_longest_completion_uses_verified_split_and_later_availability_only(tmp_path):
    a,b,boxes = _cfb()
    path = tmp_path/"cfb"
    store.append(path/"history.db",boxes)
    store.append(path/"splits"/"history.db",splits.football(a,b,boxes,ASOF))
    q = ["underdog","cfb:espn:123","cfb:espn:4","longest_completion","full_game",START]
    def read(at, items):
        return values.answers("cfb",items,root=tmp_path,now=datetime.fromisoformat(at).timestamp())
    values.reset()
    assert read(AT,[q]) == [values.OPEN]
    assert read(ASOF,[q]) == [dict(status="final",value=13,at=ASOF)]
    bad = []
    for pos,v in ((0,"another"),(1,"cfb:espn:321"),(2,"cfb:espn:3"),(4,"first_half"),(5,NEXT)):
        other = q[:]
        other[pos] = v
        bad.append(other)
    assert read(ASOF,bad) == [values.OPEN]*len(bad)
    # A later correction to the passing box invalidates the supplemental
    # ledger until it is reacquired. A direct source value takes precedence.
    correction = dict(boxes[0], stats=dict(boxes[0]["stats"],pass_yds=14), observed_at=NEXT, known_at=NEXT)
    store.append(path/"history.db",[correction])
    assert read(NEXT,[q]) == [values.OPEN]
    later = (datetime.fromisoformat(NEXT)+timedelta(minutes=10)).isoformat()
    explicit = dict(correction, stats=dict(correction["stats"],longest_completion=14),observed_at=later,known_at=later)
    store.append(path/"history.db",[explicit])
    assert read(later,[q]) == [dict(status="final",value=14,at=later)]
    assert read(AT,[q]) == [values.OPEN]
    values.reset()


def test_live_settlement_reopens_on_committed_correction_and_does_not_mix_stores(tmp_path, monkeypatch):
    from contextlib import closing
    from sports.new_sports import settle
    a,b,boxes = _cfb()
    base, detail = tmp_path/"cfb"/"history.db", tmp_path/"cfb"/"splits"/"history.db"
    q = ["underdog","cfb:espn:123","cfb:espn:4","longest_completion","full_game",START]
    original, calls = settle.event_rows, []
    def counted(path, *args):
        calls.append(path)
        return original(path, *args)
    monkeypatch.setattr(settle,"event_rows",counted)
    def check(outcome):
        calls.clear()
        assert values.answers("cfb",[q]*8,root=tmp_path) == [outcome]*8
        assert calls.count(base) <= 1 and calls.count(detail) <= 1
    values.reset()
    with closing(store.open_store(base)), closing(store.open_store(detail)):
        check(values.OPEN)
        store.append(base,boxes)
        check(values.OPEN)
        store.append(detail,splits.football(a,b,boxes,ASOF))
        check(dict(status="final",value=13,at=ASOF))
        assert detail in calls
        check(dict(status="final",value=13,at=ASOF))
        assert not calls
        other = tmp_path/"other"
        store.append(other/"cfb"/"history.db",boxes)
        assert values.answers("cfb",[q],root=other) == [values.OPEN]
        correction = dict(boxes[0],stats=dict(boxes[0]["stats"],pass_yds=14),observed_at=NEXT,known_at=NEXT)
        store.append(base,[correction])
        check(values.OPEN)
        later = (datetime.fromisoformat(NEXT)+timedelta(minutes=10)).isoformat()
        direct = dict(correction,stats=dict(correction["stats"],longest_completion=14),observed_at=later,known_at=later)
        store.append(base,[direct])
        check(dict(status="final",value=14,at=later))
    values.reset()


def test_old_receipt_uses_exact_split_event_outside_the_player_window(tmp_path):
    a,b,boxes = _cfb()
    base, detail = tmp_path/"cfb"/"history.db", tmp_path/"cfb"/"splits"/"history.db"
    facts = splits.football(a,b,boxes,ASOF)
    q = ["underdog","cfb:espn:123","cfb:espn:4","longest_completion","full_game",START]
    mine = next(row for row in facts if row["player_id"] == q[2])
    later = [dict(mine,event_id="cfb:espn:"+str(500+i),start=(datetime.fromisoformat(START)+timedelta(hours=i)).isoformat(),
                  observed_at=NEXT,known_at=NEXT) for i in range(1,43)]
    store.append(base,boxes)
    store.append(detail,facts+later)
    assert values.answers("cfb",[q],root=tmp_path,now=datetime.fromisoformat(NEXT).timestamp()) == [
        dict(status="final",value=13,at=ASOF)]
