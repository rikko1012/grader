"""Isolated public roster and calendar corrections."""
from datetime import datetime
import json
import pytest
from sports.new_sports import discover,identity
from sports.tests.test_new_sports_shadow_1211 import offer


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
