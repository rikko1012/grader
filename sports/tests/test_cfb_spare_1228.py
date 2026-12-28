"""A verified group-81 index + both rosters may fit in three unused sends, never a new job."""
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import cfb_spare as spare, discover, member, member_research as mr, splits
from sports.tests import test_cfb_scorer_discovery_1228 as fixture
from sports.tests.test_cfb_scorer_discovery_1228 import NOW, captured, fixed, game
from sports.tests.test_verified_splits_1213 import _base, ASOF

START = "2027-01-12T00:30:00+00:00"
BASE = "https://site.api.espn.com/apis/site/v2/sports/football/college-football"
DATE = f"{BASE}/scoreboard?dates=20270111&limit=500&groups=81"
BOOK = "cfb:prizepicks:212266"
EVENT = "cfb:espn:401934117"


@pytest.fixture(autouse=True)
def activate(monkeypatch):
    monkeypatch.setenv("SPORTS_CFB_SPARE_FCS_1228", "1")


def pp(monkeypatch, now=NOW):
    monkeypatch.setattr(fixture, "NOW", now)
    board = captured()
    items = board["research_prices"]["other"]
    for i, (club, opp) in enumerate([("SDST", "MTST"), ("MTST", "SDST")]):
        o = wire.unpack("cfb", board["built_at"], items[i][0])
        o.update(event_id=BOOK, team=club, opponent=opp, teams=["SDST", "MTST"], match="SDST @ MTST",
                 team_name=spare.CLUBS[club][1], opponent_name=spare.CLUBS[opp][2], start=START)
        options = items[i][1][1]
        items[i] = [wire.pack(o), [wire.seal(o, options), options], None]
    return board


def scoreboard():
    teams = []
    for tag, side in [("MTST","home"),("SDST","away")]:
        i, name, full = spare.CLUBS[tag]
        teams.append(dict(id=i, homeAway=side, team=dict(id=i, abbreviation=tag, displayName=full, name=name)))
    status = {"type": {"state":"pre", "name":"STATUS_SCHEDULED", "completed":False}}
    row = dict(id="401934117", date="2027-01-12T00:30Z", status=status)
    return dict(groups=["81"], events=[dict(row, season={"year":2026,"type":3}, competitions=[dict(row, competitors=teams)])])


def execute(root, board, *, cap=4, active=False, callback=None, state=None, retry=False):
    folder = root/"cfb"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder/"offers.json"
    discover.save(path, board)
    discover.save(folder/"entities-progress.json", state or {"date_index": 1})
    calls = []

    class Client:
        retry_slot = True

        def get(self, url):
            if "groups=80" in url:
                assert self.retry_slot
                if retry:
                    self.retry_slot = False
                calls.append("primary")
                return json.dumps({"events":[game(43,"DDD","CCC")] if active else []})
            if url == DATE:
                assert not self.retry_slot
                calls.append("FCS")
                data = scoreboard()
            else:
                assert url.startswith(BASE+"/teams/") and url.endswith("/roster?limit=500")
                team = url.split("/")[-2]
                assert self.retry_slot is (team in ("430","431"))
                calls.append(team)
                i = int(team == "147")
                data = dict(team={"id":team},athletes=[dict(id=str(501+i),displayName=f"Fixture {i}",
                                                               position={"abbreviation":"WR"})])
                if team in spare.CLUB_IDS:
                    tag = next(k for k, v in spare.CLUBS.items() if v[0] == team)
                    data.update(status="success", timestamp=fixture.NOW.isoformat(), season={"year":2026,"type":3})
                    data["team"].update(abbreviation=tag, name=spare.CLUBS[tag][1], displayName=spare.CLUBS[tag][2])
            if callback:
                callback(calls[-1], data)
            return json.dumps(data)

    client = Client()
    result = discover.batch("cfb", NOW.date(), root, max_details=cap, client=client)
    assert len(calls) <= min(5, cap+1)
    assert client.retry_slot is (not retry)
    return result, calls


def rows(board, at=NOW):
    result = []
    for item in board["research_prices"]["other"]:
        o = wire.unpack("cfb", board["built_at"], item[0])
        result.append(member._bare_row("cfb", wire.rid(o), o, at))
    return result


def test_no_primary_date_or_roster_changes_and_no_repeat(tmp_path, monkeypatch):
    board = pp(monkeypatch)
    report, calls = execute(tmp_path, board)
    assert calls == ["primary", "FCS", "147", "2571"]
    assert report["cfb_fcs_scorers"] == "verified"
    assert report["events"] == report["rosters_fetched"] == 0
    folder = tmp_path/"cfb"
    assert discover.load(folder, NOW.isoformat()) == ([], [])
    assert list((folder/"rosters").glob("*")) == []
    assert [p.name for p in (folder/"calendar").glob("*")] == ["2027-01-02.json"]
    packet = json.loads((folder/spare.FILE).read_bytes())
    assert len(packet["players"]) == 2
    assert all(k not in packet for k in ("prices","log","projection","forecast"))
    current = rows(board)
    proofs = spare.prices(folder, current, [], NOW.isoformat())
    for i, row in enumerate(current):
        assert proofs[id(row)]["event_id"] == EVENT
        assert proofs[id(row)]["player_id"] == f"cfb:espn:{501+i}"
    for delta in [10, spare.INTERVAL-1, spare.INTERVAL]:
        _, calls = execute(tmp_path, pp(monkeypatch, NOW+timedelta(seconds=delta)))
        assert calls == ["primary"] + (["FCS","147","2571"] if delta == spare.INTERVAL else [])


@pytest.mark.parametrize("case", ["busy","short","expiry","future","off","roster_off","ladder_off","warm",
                                  "near","same_day","promotion","ongoing","unsealed","changed","one_side",
                                  "wrong_label","retry","deadline","reused"])
def test_no_capacity_or_weak_hint_never_triggers_extra_schedule(tmp_path, monkeypatch, case):
    board = pp(monkeypatch)
    first = board["research_prices"]["other"][0]
    state = None
    if case == "expiry":
        monkeypatch.setattr(fixture, "NOW", NOW+timedelta(seconds=299))
    if case == "future":
        monkeypatch.setattr(fixture, "NOW", NOW-timedelta(seconds=2))
    if case in ("off","roster_off","ladder_off"):
        monkeypatch.setenv({"off":"SPORTS_CFB_SPARE_FCS_1228","roster_off":"SPORTS_CFB_SCORER_ROSTERS_1228",
                            "ladder_off":"SCOUT_PP_LADDERS"}[case], "0")
    if case == "near":
        board["offers"][0]["start"] = (NOW + timedelta(minutes=9)).isoformat()
    if case == "same_day":
        board["offers"][0]["start"] = START
    if case == "reused":
        board["offers"][0]["event_id"] = BOOK
    if case == "warm":
        board["offers"].append(dict(board["offers"][0],start="2027-01-04T01:00:00+00:00"))
        board.update(received=4, inventory_rows=2)
    if case == "promotion":
        state = {"date_index":0}
    if case == "ongoing":
        state = {"date":"2027-01-02","in_progress":True}
    if case == "unsealed":
        first[1][0] = "a"*32
    if case == "changed":
        first[1][1][0][1] = 3.5
    if case == "one_side":
        board["research_prices"]["other"].pop()
    if case == "wrong_label":
        o = wire.unpack("cfb",board["built_at"],first[0])
        o["opponent_name"] = "Unrelated Bobcats"
        first[0] = wire.pack(o)
        first[1][0] = wire.seal(o,first[1][1])
    if case == "deadline":
        monkeypatch.setattr(discover, "time", SimpleNamespace(monotonic=lambda:0))
        monkeypatch.setattr(spare, "time", SimpleNamespace(monotonic=lambda:14))
    report, calls = execute(tmp_path, board, cap=2 if case == "short" else 4, active=case == "busy", state=state,
                            retry=case == "retry")
    assert calls == ["primary"] + (["430","431"] if case == "busy" else [])
    assert "cfb_fcs_scorers" not in report
    assert not (tmp_path/"cfb"/spare.FILE).exists()


@pytest.mark.parametrize("case", ["empty","group","id","kickoff","team","tag","active","orientation","duplicate",
                                  "withdrawal","name","wrong_roster","collision","wrong_role","timeout","withdraw_last",
                                  "prior_season","wrong_full","stale_roster","future_roster"])
def test_official_source_and_both_rosters_required(tmp_path, monkeypatch, case):
    board = pp(monkeypatch)

    def callback(key, doc):
        if key == "FCS":
            game = doc["events"][0]["competitions"][0]
            team = game["competitors"][0]["team"]
            if case == "empty":
                doc["events"].clear()
            elif case == "group":
                doc["groups"] = ["80"]
            elif case == "id":
                doc["events"][0]["id"] = "777"
            elif case == "kickoff":
                game["date"] = "2027-01-12T00:31Z"
            elif case == "team":
                team["id"] = "100"
            elif case == "tag":
                team["abbreviation"] = "MST"
            elif case == "active":
                game["status"]["type"]["state"] = "in"
            elif case == "orientation":
                game["competitors"][0]["homeAway"] = "away"
            elif case == "duplicate":
                doc["events"] *= 2
            elif case == "withdrawal":
                discover.save(tmp_path/"cfb/offers.json", {})
        if key == "2571":
            athlete = doc["athletes"][0]
            if case == "name":
                athlete["displayName"] = "Unlisted"
            elif case == "wrong_roster":
                doc["team"]["id"] = "147"
            elif case == "collision":
                doc["athletes"].append(dict(athlete,id="705"))
            elif case == "wrong_role":
                athlete["position"]["abbreviation"] = "RB"
            elif case == "timeout":
                raise TimeoutError
            elif case == "withdraw_last":
                discover.save(tmp_path/"cfb/offers.json", {})
            elif case == "prior_season":
                doc["season"]["year"] = 2025
            elif case == "wrong_full":
                doc["team"]["displayName"] = "Other Jackrabbits"
            elif case in ("stale_roster","future_roster"):
                doc["timestamp"] = (NOW+timedelta(seconds=1 if case == "future_roster" else -3600)).isoformat()

    report, calls = execute(tmp_path,board,callback=callback)
    assert report.get("cfb_fcs_scorers") != "verified"
    assert not spare.prices(tmp_path/"cfb", rows(board), [], NOW.isoformat())
    assert calls[:2] == ["primary","FCS"]
    _, next_calls = execute(tmp_path,pp(monkeypatch, NOW+timedelta(minutes=16)))
    assert next_calls == ["primary"]


@pytest.mark.parametrize("case", ["revision","player","role","team","locked","expired","off","clock","overlap","corrupt"])
def test_proof_cannot_be_transferred(tmp_path, monkeypatch, case):
    board = pp(monkeypatch)
    execute(tmp_path, board)
    folder = tmp_path/"cfb"
    at = NOW+timedelta(seconds={"expired":spare.MAX_AGE,"clock":-1}.get(case,1))
    regular = []
    current = rows(pp(monkeypatch,at),at)
    if case in ("revision","player","role","team"):
        current[0]["offer"][case] = {"revision":"e"*64,"player":"New name","role":"TE","team":"MTST"}[case]
    if case == "locked":
        current[0]["source_lock"] = at.isoformat()
    if case == "off":
        monkeypatch.setenv("SPORTS_CFB_SPARE_FCS_1228","0")
    if case == "corrupt":
        (folder/spare.FILE).write_bytes(b"x"*45000)
    if case == "overlap":
        regular = [dict(id="cfb:espn:900",teams=[dict(id="147")])]
    assert id(current[0]) not in spare.prices(folder,current,regular,at.isoformat())


@pytest.mark.parametrize("status", [403,429])
def test_source_wide_block_is_still_visible_to_scheduler(tmp_path, monkeypatch, status):
    from requests import Response, HTTPError
    def block(team,doc):
        if team == "147":
            response = Response()
            response.status_code = status
            raise HTTPError(response=response)
    with pytest.raises(HTTPError):
        execute(tmp_path,pp(monkeypatch),callback=block)


def test_one_due_regular_roster_preserves_five_send_cap(tmp_path, monkeypatch):
    board = pp(monkeypatch)
    discover.save(tmp_path/"cfb/rosters/431.json", {"requested_limit":500,"players":[]})
    report, calls = execute(tmp_path,board,active=True)
    assert calls == ["primary","430","FCS","147","2571"]
    assert report["events"] == report["rosters_fetched"] == 1


@pytest.mark.parametrize("case", ["tight","missing","verified","wrong_event","no_proof","disabled"])
def test_only_exact_scorer_ledger_can_supply_a_log_after_the_main_queue(tmp_path, monkeypatch, case):
    board = pp(monkeypatch)
    execute(tmp_path,board)
    folder = tmp_path/"cfb"
    (folder/"history.db").touch()
    (folder/"splits").mkdir()
    (folder/"splits/history.db").touch()
    regular = rows(captured())
    tail = rows(board)
    events = discover.entities.schedule(dict(events=[game()]),"cfb",NOW.isoformat())
    players = [dict(sport="cfb",id=f"cfb:espn:{421-i}",name=o["offer"]["player"],role="WR",
                    team_id=str(421-i),observed_at=NOW.isoformat()) for i,o in enumerate(regular)]
    monkeypatch.setattr(discover,"load",lambda *args,**kwargs:(events,players))
    if case == "disabled":
        monkeypatch.setenv("SPORTS_CFB_SPARE_FCS_1228","0")
    calls = []
    monkeypatch.setattr(mr,"time",SimpleNamespace(monotonic=lambda:len(calls)*.1))
    def read(path,sport,pid,limit,*,as_of):
        n = int(pid.split(":")[-1])
        calls.append(n)
        if n > 500 and case == "missing":
            return []
        fact = _base("cfb",str(n),{"rec_td":1})
        if path.parent.name == "splits":
            fact = splits._detail(fact,{splits.ANYTIME:1},ASOF)
            if n < 500 or case != "no_proof":
                fact["context"]["pp_td_proof"] = "espn.scorer.1"
            if n > 500 and case == "wrong_event":
                fact["event_id"] = "cfb:espn:222"
        return [fact]
    mr._attach(folder,"cfb",tail+regular,NOW.isoformat(),100000,.35 if case=="tight" else 3.,read,cfb_prices=True)
    assert calls[:4] == [421,421,420,420]
    assert all(r.get("research_log") for r in regular)
    assert all(("research_log" in r) is (case == "verified") for r in tail)
    if case in ("tight","disabled"):
        assert len(calls) == 4
    if case == "verified":
        assert calls[4:] == [501,501,502,502]
        for i, r in enumerate(tail):
            log = r["research_log"]
            assert log["event_id"] == EVENT and log["player_id"] == f"cfb:espn:{501+i}"
            assert log["verified_splits"] is True and len(log["games"]) == 1
            assert "point" not in log and "forecast" not in r


def test_provider_roster_deadline_precedes_local_receipt(tmp_path,monkeypatch):
    board = pp(monkeypatch)
    def old(team,doc):
        if team == "2571":
            doc["timestamp"] = (NOW-timedelta(seconds=130)).isoformat()
    execute(tmp_path,board,callback=old)
    for i in (-1,0):
        at = NOW+timedelta(seconds=spare.MAX_AGE-130+i)
        batch = rows(pp(monkeypatch,at),at)
        assert bool(spare.prices(tmp_path/"cfb",batch,[],at.isoformat())) == (i < 0)


@pytest.mark.parametrize("case", ["empty", "no_roster", "expired_offer", "expired_proof", "no_splits", "primary"])
def test_fcs_proof_does_not_require_an_unrelated_regular_catalog(tmp_path, monkeypatch, case):
    board = pp(monkeypatch)
    execute(tmp_path, board)
    folder = tmp_path/"cfb"
    (folder/"history.db").touch()
    if case != "no_splits":
        (folder/"splits").mkdir()
        (folder/"splits/history.db").touch()
    if case == "no_roster":
        events = discover.entities.schedule(dict(events=[game()]),"cfb",NOW.isoformat())
        discover.save(folder/"calendar"/"2027-01-02.json",dict(observed_at=NOW.isoformat(),events=events))
    at = NOW + timedelta(seconds={"expired_offer":wire.LIFE, "expired_proof":spare.MAX_AGE}.get(case,0))
    if case == "expired_proof":
        board = pp(monkeypatch,at)
    main, tail, calls = rows(captured()), rows(board,at), []

    def read(path,sport,pid,limit,*,as_of):
        calls.append(pid)
        fact = _base("cfb",pid.split(":")[-1],{"rec_td":1})
        if path.parent.name == "splits":
            fact = splits._detail(fact,{splits.ANYTIME:1},ASOF)
            fact["context"]["pp_td_proof"] = "espn.scorer.1"
        return [fact]

    count = mr._attach(folder,"cfb",main+tail,at.isoformat(),100000,3.,read,cfb_prices=case!="primary")
    assert not any("research_log" in r for r in main)
    if case in ("empty","no_roster"):
        assert count == 2 and len(calls) == 4
        for i, row in enumerate(tail):
            log = row["research_log"]
            assert log["event_id"] == EVENT and log["player_id"] == f"cfb:espn:{501+i}"
            assert log["verified_splits"] and not log.get("point") and "forecast" not in row
    else:
        assert not count and not calls and not any("research_log" in r for r in tail)
