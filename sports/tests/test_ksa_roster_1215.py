"""Player aliases require the same documented person, game, team and metric."""

import json

import pytest

from sports import expansion_soccer_detail as d
from sports.contracts import now_utc
from sports.tests.test_expansion_soccer_detail import fixture

TARGET = "soccer:player:espn:359165"
TEAM = "soccer:team:espn:8346"
NAME = "Valentin Atangana Edoa"


def _ksa():
    match, data = fixture()
    event = "soccer:espn:ksa.1:401900860:401900860"
    other = "soccer:team:espn:2276"
    match.update(event_id=event, competition="ksa.1", start="2026-12-11T17:30:00Z",
                 participants=[dict(name="Al Ittihad", id=other), dict(name="Al Ahli", id=TEAM)],
                 scores={other: 1., TEAM: 1.},
                 players=[dict(name="Valentin Atangana", id=TARGET, team_id=TEAM)])
    data["header"]["status"]["utcTime"] = match["start"]
    teams = data["header"]["teams"]
    teams[0].update(id=8577, name="Al Ittihad", score=1)
    teams[1].update(id=2530, name="Al Ahli", score=1)
    data["general"].update(leagueId=536, parentLeagueId=536, matchId=1000021488, matchTimeUTCDate=match["start"],
                           homeTeam=dict(teams[0]), awayTeam=dict(teams[1]))
    stats = data["content"]["playerStats"]
    p = stats["1439625"] = stats.pop("1")
    p.update(id=1439625, teamId=2530, name=NAME, shirtNumber="6")
    p["stats"][0]["stats"]["accurate_passes"]["stat"].update(value=30, total=34, type="fractionWithPercentage")
    return match, data, p


def test_ksa_alias_attempts_and_recheck(monkeypatch):
    m, data, p = _ksa()
    observed = now_utc()
    rows = d.parse_detail(data, "ksa.1", [m], observed).records
    assert [(r.value, r.participant_id, r.known_at) for r in rows if r.stat == "passes_attempted"] == [
        (34, TARGET, observed)
    ]
    assert d.repair_match(m)
    monkeypatch.setenv("SOCCER_FM_ROSTER_1215", "0")
    assert not d.repair_match(m)
    assert not d.parse_detail(data, "ksa.1", [m], observed).records


@pytest.mark.parametrize("bad", (
    "shirt", "team", "name", "provider", "key", "roster", "id", "time", "duplicate", "contest",
    "completion", "total", "foreign", "fraction", "provider_team", "duplicate_name", "duplicate_id",
))
def test_cannot_invent_a_ksa_pass_count(bad):
    m, data, p = _ksa()
    source = data["content"]["playerStats"]
    extra = dict(p, id=1439626)
    frac = p["stats"][0]["stats"]["accurate_passes"]["stat"]
    player = m["players"][0]
    if bad == "shirt":
        p.update(shirtNumber="16")
    elif bad == "team":
        p.update(teamId=8577)
    elif bad == "name":
        p.update(name="Another Atangana Edoa")
    elif bad == "provider":
        p.update(id=1449999)
    elif bad == "key":
        source["other"] = source.pop("1439625")
    elif bad == "roster":
        player.update(name="Different player")
    elif bad == "id":
        player.update(id="soccer:player:espn:359166")
    elif bad == "time":
        data["header"]["status"]["utcTime"] = "2026-12-11T18:00:00Z"
    elif bad == "duplicate":
        m["players"].append(dict(player))
    elif bad == "contest":
        data["general"]["awayTeam"]["id"] = 2531
    elif bad == "completion":
        frac.update(value=36)
    elif bad == "total":
        frac.pop("total")
    elif bad == "foreign":
        player.update(team_id=m["participants"][0]["id"])
    elif bad == "fraction":
        frac.update(type="integer")
    elif bad == "provider_team":
        data["header"]["teams"][1]["id"] = 2531
        data["general"]["awayTeam"]["id"] = 2531
        p.update(teamId=2531)
    elif bad == "duplicate_name":
        source["1439626"] = extra
    elif bad == "duplicate_id":
        source["1439626"] = dict(extra, id=1439625, name="Another player")
    assert not any(r.stat == "passes_attempted" for r in d.parse_detail(data, "ksa.1", [m], now_utc()).records)


def test_recheck_once_after_a_confirmed_write_only(tmp_path):
    m, data, p = _ksa()
    seen = []
    path = tmp_path / "detail-history-state.json"
    path.write_text(json.dumps({m["event_id"]: now_utc()}))
    header = data["header"]
    listing = {"leagues": [{"primaryId": 536, "matches": [{
        "id": 1000021488, "home": header["teams"][0], "away": header["teams"][1], "status": header["status"]
    }]}]}

    def get(url, params, page=None):
        seen.append(url)
        return data if "/match/" in url else listing

    def store(feed, comp):
        assert comp == "ksa.1"
        assert any(r.stat == "passes_attempted" and r.participant_id == TARGET for r in feed.records)
        return True

    for _ in range(2):
        d.collect_details({"ksa.1": {"m": m}}, get, store, tmp_path, recent={"ksa.1"})
    assert len(seen) == 2
