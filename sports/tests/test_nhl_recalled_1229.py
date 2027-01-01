"""Late return proof is only evidence for previous games, not a roster update."""
from copy import deepcopy
import json
import time

import pytest
from offer_contracts import new_sports_prices as wire
from sports.new_sports import discover, history, identity, member_research, nhl_recalled as rec, store
from sports.tests.test_nhl_price_rosters_1229 import PRICE, fixed, game, line, roster
from sports.tests.test_pp_nhl_period_research_1226 import NOW

AT = NOW.isoformat()
PID = 8477123
PERSON = f"nhl:nhl:{PID}"
GAME = "nhl:nhl:2025020421"


class Catalog:
    def __init__(self):
        self.remaining = 6
        self.retry_slot = True
        self.calls = []
        person = dict(playerId=PID, firstName={"default": "New"}, lastName={"default": "Skater"},
                      headshot=f"https://assets.nhle.com/mugs/nhl/20252026/NJD/{PID}.png")
        self.stats = dict(season="20252026", skaters=[dict(person, positionCode="C", gamesPlayed=1)])
        self.profile = dict(person, position="C", currentTeamId=1, currentTeamAbbrev="NJD", isActive=True,
                            last5Games=[dict(teamAbbrev="NJD", gameTypeId=2, gameId=2025020400, toi="09:28",
                                             shots=3, goals=1, assists=1, points=2, plusMinus=-1)])

    def get(self, url):
        assert self.remaining > 0
        self.remaining -= 1
        self.calls.append(url.split("/v1/")[1])
        if "/score/" in url:
            return json.dumps(dict(games=[game()]))
        if "/roster/" in url:
            return json.dumps(roster(url.split("/")[-2]))
        assert not self.retry_slot
        if url.endswith("/club-stats/NJD/20252026/2"):
            return json.dumps(self.stats)
        assert url.endswith(f"/player/{PID}/landing")
        return json.dumps(self.profile)


@pytest.fixture
def case(fixed, tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_RECENT_SKATER_1229", "1")
    root = tmp_path / "nhl"
    root.mkdir()
    p = dict(line(PRICE[0]), player="New Skater", role="F", player_id="nhl:prizepicks:251", variant="standard",
             stat="shots_on_goal", label="Shots On Goal", line=1.5)
    u = dict(p, platform="underdog", role="C", team_name="New Jersey Devils", label="Shots on Goal",
             event_id="nhl:underdog:218", player_id="nhl:underdog:12345678-1234-1234-1234-123456789012")
    rows = [dict(link=dict(event_id=GAME), offer=o, row_id=str(i), no_forecast="no_forecast",
                 quote=dict(evaluated_at=AT, fresh=True, observed_at=o["observed_at"],
                            expires_at=wire.iso(NOW.timestamp()+299))) for i,o in enumerate([p,u,dict(u,stat="points",label="Points")])]
    for path, offers in (("offers.json",[p]), ("underdog-offers.json",[u])):
        (root/path).write_text(json.dumps(dict(offers=offers)))
    one = dict(playerId=PID, name={"default":"N. Skater"}, toi="09:28", position="C", sog=3, goals=1, assists=1,
               points=2, plusMinus=-1)
    body = dict(id=2025020400, season=20252026, startTimeUTC="2025-12-10T18:00:00+00:00", gameState="OFF",
                homeTeam=dict(id=1), awayTeam=dict(id=2), playerByGameStats=dict(homeTeam=dict(forwards=[one])))
    store.append(root/"history.db", history.nhl_box(body, AT))
    client = Catalog()
    report = discover.batch("nhl", NOW.date(), tmp_path, max_details=4, client=client)
    assert report["rosters_fetched"] == report["nhl_skater_reads"] == 2
    return root, rows, client


def attach(root, rows):
    return member_research.attach(root,"nhl",rows,AT,100000,3)


def test_discovery_research_only(case):
    root, rows, client = case
    assert client.retry_slot and client.remaining == 1
    assert client.calls[-2:] == ["club-stats/NJD/20252026/2", f"player/{PID}/landing"]
    events, players = discover.load(root,AT)
    assert not identity.resolve(rows[0]["offer"],events,players,now=AT)["resolved"]
    before = deepcopy(rows)
    assert attach(root,rows) == 3
    logs = [row.pop("research_log") for row in rows]
    assert rows == before
    assert [p["games"][0][-1] for p in logs] == [3,3,2]
    assert all(p["prior_only"] and p["player_id"] == PERSON for p in logs)
    assert discover.load(root, AT) == (events, players)
    assert collect(root, rows, client) == 0


def collect(root, rows, client, room=2, duration=80):
    return rec.collect(root,[r["offer"] for r in rows],discover.load(root,AT)[0],client,room,
                       time.monotonic()+duration,lambda:NOW)


@pytest.mark.parametrize("bad", ["old","future","wrong-score","corrupt","last","goalie","empty","missing","relinked",
                                 "other-id","old-quote","stale","locked","dup","event","name","no-room","off"])
def test_requires_two_fresh_sources_and_actual_game(case, monkeypatch, bad):
    root, rows, client = case
    path = root/rec.FILENAME
    page = rec._read(root)[0]
    if bad == "old":
        page["at"] = wire.iso(NOW.timestamp()-21300)
    if bad == "future":
        page["at"] = wire.iso(NOW.timestamp()+4)
    if bad == "wrong-score":
        page["box"]["shots_on_goal"] = 1
    if bad == "last":
        page["last"] = "nhl:nhl:2025020399"
    if bad == "goalie":
        rows[1]["offer"]["role"] = "G"
    if bad == "empty":
        page["box"] = {}
    if bad == "missing":
        rows.pop(1)
    if bad == "relinked":
        rows[1]["link"]["player_id"] = PERSON
    if bad == "other-id":
        rows[1]["offer"]["event_id"] = "nhl:underdog:999"
    if bad == "old-quote":
        rows[0]["quote"]["expires_at"] = AT
    if bad == "stale":
        rows[0]["quote"]["fresh"] = False
    if bad == "locked":
        rows[0]["source_lock"] = AT
    if bad == "dup":
        rows.append(deepcopy(rows[0]))
    if bad == "event":
        rows[0]["link"]["event_id"] = "nhl:nhl:2025020400"
    if bad == "name":
        rows[0]["offer"]["player"] = "Next Skater"
    if bad == "off":
        monkeypatch.setenv("SPORTS_NHL_RECENT_SKATER_1229","0")
    data = {"people":[page]}
    data["seal"] = wire.digest(data)
    path.write_text(json.dumps(data) if bad!="corrupt" else "{")
    assert member_research.attach(root,"nhl",rows,AT,1 if bad=="no-room" else 100000,3)==0
    assert not any("research_log" in r for r in rows)


@pytest.mark.parametrize("bad", ["club","player","old","team","dup","budget","deadline","spare","absent","rate"])
def test_no_guess_or_extra_send(case,bad):
    root, rows, _ = case
    (root/rec.FILENAME).unlink()
    client = Catalog()
    if bad=="club":
        client.stats["season"] = "20242025"
    if bad=="player":
        client.profile["isActive"] = False
    if bad=="old":
        client.profile["last5Games"][0]["teamAbbrev"] = "NYI"
    if bad=="team":
        client.profile["currentTeamId"] = 2
    if bad=="dup":
        client.stats["skaters"] *= 2
    if bad=="budget":
        client.remaining = 1
    if bad=="absent":
        rows.pop(0)
    if bad=="rate":
        from types import SimpleNamespace
        err=OSError("limited")
        err.response=SimpleNamespace(status_code=429)
        def stop(url):
            raise err
        client.get=stop
        with pytest.raises(OSError):
            collect(root, rows, client)
    else:
        sent=collect(root, rows, client,1 if bad=="spare" else 2,10 if bad=="deadline" else 80)
        assert sent==len(client.calls)<=2
        if bad in ("budget","absent","deadline","spare"):
            assert sent==0
    assert client.retry_slot and not rec._read(root)
