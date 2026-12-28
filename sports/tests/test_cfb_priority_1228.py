"""The isolated runner may use an idle priority turn for verified FCS finals only."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from requests import HTTPError, Response

from sports.new_sports import automatic, cfb_priority as fcs, priority, store

NOW = datetime(2026, 12, 28, 7, tzinfo=timezone.utc)
START = "2027-01-12T00:30:00+00:00"
GAME = {"event":"7001", "kickoff":START, "group":"81", "season":2026,
        "home":["10","AAA","College A"], "away":["11","BBB","College B"]}
OTHER = ["12","CCC","College C"]


def club(team):
    return dict(zip(("id","abbreviation","displayName"), team))


def event(eid, start, home, away, phase=3, final=False):
    status = dict(state="post" if final else "pre", completed=final,
                  name="STATUS_FINAL" if final else "STATUS_SCHEDULED")
    teams = [dict(id=t[0], team=club(t), homeAway=side, score={"value":score})
             for side, t, score in (("home",home,7.), ("away",away,3.))]
    common = dict(id=eid, date=start, status={"type":status})
    return dict(common, season=dict(year=2026), seasonType=dict(type=phase),
                competitions=[dict(common,competitors=teams)])


def scoreboard():
    return dict(groups=["81"],events=[event(GAME["event"],START,GAME["home"],GAME["away"])])


def schedule(team,phase,n=4):
    games = [event(str(9001+i),(NOW-timedelta(days=10+i)).isoformat(),team,OTHER,phase,True) for i in range(n)]
    return dict(status="success",timestamp=NOW.isoformat(),season={"year":2026,"type":3},
                requestedSeason={"year":2026,"type":phase},
                team=dict(club(team),groups={"parent":{"id":"81"}}),events=games)


def summary(row):
    game = row["competitions"][0]
    boxes = []
    for item in game["competitors"]:
        item["score"] = str(int(item["score"]["value"]))
        athlete = dict(id=item["id"]+"7", displayName="Player "+item["id"])
        stat = dict(name="rushing",keys=["rushingAttempts","rushingYards","rushingTouchdowns"],
                    athletes=[dict(athlete=athlete, stats=["2","17","0"])])
        boxes.append({"team":item["team"],"statistics":[stat]})
    return dict(header=dict(id=row["id"],season={"year":2026,"type":row["seasonType"]["type"]},
                            competitions=[game]),boxscore={"players":boxes})


class Clock(datetime):
    at = NOW

    @classmethod
    def now(cls,tz=None):
        return cls.at


@pytest.fixture
def runner(tmp_path,monkeypatch):
    folder = tmp_path/"runner"/"cfb-archive"
    root = folder/"new_sports"
    monkeypatch.setenv("GITHUB_ACTIONS","true")
    monkeypatch.setenv("RUNNER_TEMP",str(folder.parent))
    monkeypatch.setenv("SPORTS_DATA_DIR",str(folder))
    monkeypatch.setenv("SPORTS_CFB_FCS_HISTORY_1228","1")
    monkeypatch.delenv("SPORTS_DB_DSN",raising=False)
    monkeypatch.delenv("CS2_DATA_DIR",raising=False)
    monkeypatch.setattr(priority,"datetime",Clock)
    monkeypatch.setattr(Clock,"at",NOW)
    allow = tmp_path/"fixture.json"
    allow.write_text(json.dumps([GAME]))
    monkeypatch.setattr(fcs,"LIST",allow)
    return root


class Client:
    retry_slot = True

    def __init__(self, mutate=None, count=4):
        self.calls = []
        self.mutate = mutate
        self.count = count

    def get(self,url):
        assert not self.retry_slot and url.startswith(fcs.ORIGIN + "/")
        if "scoreboard?" in url:
            assert url.endswith("dates=20270111&limit=500&groups=81")
            tag, raw = "schedule", scoreboard()
        elif "/teams/" in url:
            tid = url.split("/")[-2]
            assert tid in ("10","11") and f"/teams/{tid}/schedule?season=2026&seasontype=" in url
            self.team = GAME["home" if tid=="10" else "away"]
            self.phase = int(url[-1])
            tag, raw = "team", schedule(self.team,self.phase,self.count)
        else:
            assert "/summary?event=" in url
            tag = url.split("=")[-1]
            row = next(e for e in schedule(self.team,self.phase,self.count)["events"] if e["id"]==tag)
            raw = summary(row)
        self.calls.append(tag)
        if self.mutate:
            self.mutate(tag,raw)
        return json.dumps(raw)


def run(root, client, cap=4):
    report = priority.batch("cfb",NOW.date(),root,max_details=cap,client=client)
    assert report["cycle_complete"] and client.retry_slot
    assert len(client.calls) <= min(cap+1,5)
    return report


@pytest.mark.parametrize("case", ["off","not_runner","outside","db","shared_dir","wrong_root",
                                  "quote","ud","expired","distant","small","big"])
def test_never_runs_outside_an_idle_runner_before_kickoff(runner,monkeypatch,case):
    for tag, (env,val) in {"off":("SPORTS_CFB_FCS_HISTORY_1228","0"),"not_runner":("GITHUB_ACTIONS","false"),
                          "db":("SPORTS_DB_DSN","present"),"shared_dir":("CS2_DATA_DIR","present"),
                          "outside":("RUNNER_TEMP",str(runner/"other"))}.items():
        if case==tag:
            monkeypatch.setenv(env,val)
    if case=="wrong_root":
        runner = runner/"alternate"
    if case in ("quote","ud"):
        p = runner/"cfb"/("offers.json" if case=="quote" else "underdog-offers.json")
        p.parent.mkdir(parents=True)
        p.write_text("{}")
    if case=="expired":
        Clock.at = datetime.fromisoformat(START)
    if case=="distant":
        Clock.at = NOW - timedelta(days=8)
    client = Client()
    result = run(runner,client,{"small":1,"big":5}.get(case,4))
    assert not client.calls and result["reason"] == "awaiting_verified_teams"
    assert not (runner/"cfb"/fcs.STATE).exists()


def test_primary_team_keeps_original_priority_budget_and_cursor(runner,monkeypatch):
    event = dict(teams=[dict(id="12",aliases=["CCC"])],context={"season":{"year":2026}})
    monkeypatch.setattr(priority.discover,"load",lambda *a:([event],[]))
    monkeypatch.setattr(fcs,"idle",lambda *a:pytest.fail("non-idle"))
    called = []
    def get(url):
        called.append(url)
        return json.dumps(dict(team={"id":"12"},events=[]))
    client = SimpleNamespace(get=get,retry_slot=True,calls=called)
    result = run(runner,client)
    assert called == [f"{fcs.ORIGIN}/teams/12/schedule?season=2026"]
    assert result["team_id"] == "12" and (runner/"cfb/priority-history.json").exists()
    assert not (runner/"cfb"/fcs.STATE).exists()


@pytest.mark.parametrize("limit", [2,3,4])
def test_verified_prior_boxes_use_only_unused_sends_and_never_make_split_results(runner,limit):
    client = Client()
    report = run(runner,client,limit)
    assert client.calls == ["schedule","team","9001","9002","9003"][:limit+1]
    assert report["fetched"] == limit-1 and report["new_rows"] == (limit-1)*2
    assert report["pending_finals"] == 5-limit
    rows = store.history(runner/"cfb/history.db","cfb","cfb:espn:107")
    assert len(rows) == limit-1
    assert all(r["known_at"]==r["observed_at"]==NOW.isoformat() and r["context"]["completed"] for r in rows)
    assert all(r["stats"]["rush_td"]==0 and "full_game:pp_anytime_td" not in r["stats"] for r in rows)
    assert not (runner/"cfb/splits").exists() and not (runner/"cfb/priority-history.json").exists()


def test_team_phase_rotation_finishes_then_checks_for_corrections_without_reloading(runner):
    for n in range(8):
        Clock.at = NOW + timedelta(minutes=30*n)
        client = Client()
        report = run(runner,client)
        assert report["team_id"] == ("10" if n%2==0 else "11")
        assert report["period"] == (3 if n%4<2 else 2)
        assert client.calls[2:] == (["9001","9002","9003"] if n < 4 else ["9004"])
    none = Client()
    assert run(runner,none)["reason"] == "awaiting_verified_teams" and not none.calls
    Clock.at = NOW+timedelta(days=2)
    later = Client()
    assert run(runner,later)["pending_finals"] == 0
    assert later.calls == ["schedule","team"]


@pytest.mark.parametrize("issue", ["wrong_id","group","missing","duplicate","started","wrong_team","moved","reversed"])
def test_wrong_or_rescheduled_gate_never_reads_a_team(runner,issue):
    def mutate(tag,raw):
        assert tag=="schedule"
        ev = raw["events"][0]
        game = ev["competitions"][0]
        if issue=="missing":raw["events"]=[]
        if issue=="duplicate":raw["events"]*=2
        if issue=="group":raw["groups"]=["80"]
        if issue=="wrong_id":ev["id"]="123"
        if issue=="started":game["status"]["type"]["state"]="in"
        if issue=="wrong_team":
            game["competitors"][0]["id"]="18"
            game["competitors"][0]["team"]["id"]="18"
        if issue=="moved":game["date"]="2027-01-12T00:31Z"
        if issue=="reversed":
            for t in game["competitors"]:
                t["homeAway"]="home" if t["homeAway"]=="away" else "away"
    client=Client(mutate)
    if issue=="group":
        with pytest.raises(ValueError):
            run(runner,client)
    else:
        assert run(runner,client)["reason"] == "unconfirmed_priority_fixture"
        assert not run(runner,Client()).get("priority_fixture")
    assert client.calls == ["schedule"] and not (runner/"cfb/history.db").exists()


@pytest.mark.parametrize("issue",["season","league","team","future","duplicate","wrong_owner","clock","bad_id","name"])
def test_wrong_team_schedule_or_duplicate_id_cannot_trigger_summaries(runner,issue):
    def mutate(tag,raw):
        if tag=="team":
            e=raw["events"][0]
            if issue=="season":raw["requestedSeason"]["type"]=2
            if issue=="league":raw["team"]["groups"]["parent"]["id"]="80"
            if issue=="team":raw["team"]["id"]="11"
            if issue=="future":raw["timestamp"]=(NOW+timedelta(days=1)).isoformat()
            if issue=="duplicate":raw["events"].append(e)
            if issue=="wrong_owner":e["competitions"][0]["competitors"][0]["team"]["id"]="11"
            if issue=="clock":e["date"]=(NOW-timedelta(days=30)).isoformat()
            if issue=="bad_id":e["id"]="123&second=1"
            if issue=="name":raw["team"]["displayName"]="Another team"
    client=Client(mutate)
    with pytest.raises(ValueError):
        run(runner,client)
    assert client.calls == ["schedule","team"] and client.retry_slot


@pytest.mark.parametrize("issue",["id","clock","participants","final","team","score","season","empty","name","dnp"])
def test_wrong_or_partial_summary_cannot_write_any_stats(runner,issue):
    def mutate(tag,raw):
        if tag=="9001":
            head=raw["header"]
            game=head["competitions"][0]
            table=raw["boxscore"]["players"][0]
            athlete=table["statistics"][0]["athletes"][0]
            if issue=="id":head["id"]="123"
            if issue=="clock":game["date"]=(NOW-timedelta(days=11)).isoformat()
            if issue=="participants":game["competitors"][1]["id"]="10"
            if issue=="final":game["status"]["type"]["completed"]=False
            if issue=="team":table["team"]["id"]="999"
            if issue=="score":game["competitors"][1]["score"]="0"
            if issue=="season":head["season"]["year"]=2025
            if issue=="empty":table["statistics"]=[]
            if issue=="name":athlete["athlete"]["displayName"]=""
            if issue=="dnp":athlete["didNotPlay"]=True
    client=Client(mutate)
    with pytest.raises(ValueError):
        run(runner,client)
    assert client.calls == ["schedule","team","9001"] and client.retry_slot
    assert not (runner/"cfb/history.db").exists()


def test_bad_summary_is_not_a_permanent_head_of_line(runner):
    def fail(tag,raw):
        if tag=="9001":raise TimeoutError
    with pytest.raises(TimeoutError):
        run(runner,Client(fail))
    for n in range(1,4):
        Clock.at = NOW+timedelta(minutes=30*n)
        run(runner,Client())
    Clock.at = NOW+timedelta(hours=2)
    client=Client()
    run(runner,client)
    assert client.calls[2:] == ["9002","9003","9004"]


def test_clock_during_summary_withholds_it_and_does_not_overspend(runner):
    def lock(tag,raw):
        if tag=="9001":Clock.at=datetime.fromisoformat(START)
    client=Client(lock)
    assert run(runner,client)["fetched"]==0
    assert client.calls==["schedule","team","9001"] and not (runner/"cfb/history.db").exists()


@pytest.mark.parametrize("blocked", [False,True])
def test_normal_cadence_and_source_hold_are_unchanged(runner,monkeypatch,blocked):
    def handler(tag,raw):
        if blocked and tag=="team":
            response=Response()
            response.status_code=429
            response.headers["Retry-After"]="4200"
            raise HTTPError(response=response)
    client=Client(handler)
    monkeypatch.setattr(fcs.collect,"Client",lambda n:client)
    now=NOW.timestamp()
    report=automatic.tick(runner,now=now,sport="cfb",kind="priority",catch_up=True,include_splits=True)
    assert report["status"] == ("retry_scheduled" if blocked else "collected")
    with automatic.connect(runner) as db:
        due=db.execute("SELECT due FROM jobs WHERE sport='cfb' AND kind='priority'").fetchone()[0]
        assert due == now + (4200 if blocked else 1800)
        if blocked:
            assert db.execute("SELECT until FROM source_holds WHERE source='espn'").fetchone()[0]==due
    assert client.retry_slot


def team_rushing():
    return dict(athlete=dict(id="-7361", uid="s:20~l:23~a:-7361", firstName="",
                             lastName="Team", displayName=" Team", links=[]),
                stats=["2","-2","-1.0","0","0"])


def test_espn_team_rush_is_not_a_player_or_a_reason_to_drop_an_fcs_final(runner):
    # 401935634 has a team aggregate beside the individual rushers.
    def add(tag, raw):
        if tag == "9001":
            raw["boxscore"]["players"][0]["statistics"][0]["athletes"].append(team_rushing())
    result = run(runner, Client(add, count=1))
    assert result["new_rows"] == 2 and result["pending_finals"] == 0
    path = runner/"cfb"/"history.db"
    assert not store.history(path,"cfb","cfb:espn:-7361")
    for pid in ("107", "127"):
        assert store.history(path, "cfb", "cfb:espn:"+pid)[0]["stats"]["rush_yds"] == 17


@pytest.mark.parametrize("case", ["uid","name","first","last","person","zero","dnp","starter",
                                  "not_rushing","no_individuals"])
def test_aggregate_exception_never_admits_ambiguous_fcs_players(runner,case):
    def bad(tag,raw):
        if tag != "9001":
            return
        group = raw["boxscore"]["players"][0]["statistics"][0]
        row = team_rushing()
        a = row["athlete"]
        if case == "uid": a["uid"] += "9"
        if case == "name": a["displayName"] = "R Team"
        if case == "first": a["firstName"] = "Real"
        if case == "last": a["lastName"] = "Jones"
        if case == "person": a["jersey"] = "34"
        if case == "zero": a.update(id="-0", uid="s:20~l:23~a:-0")
        if case == "dnp": row["didNotPlay"] = True
        if case == "starter": row["starter"] = True
        if case == "not_rushing": group["name"] = "passing"
        if case == "no_individuals": group["athletes"].clear()
        group["athletes"].append(row)
    with pytest.raises(ValueError):
        run(runner,Client(bad,count=1))
    assert not (runner/"cfb"/"history.db").exists()
