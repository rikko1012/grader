"""No lookup by name alone, no extra rereads, no missing stat converted to zero."""
from copy import deepcopy

import pytest

from sports import expansion_soccer_detail as detail, soccer_club_links as links
from sports.tests.test_expansion_soccer_detail import NOW, fixture


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("SOCCER_FM_LINK_1203", "1")


def docs(key="795179"):
    comp, club, tid, name, number, alias, pid, canonical = links.LINKS[key]
    team = "soccer:team:espn:" + tid
    m, d = fixture()
    m.update(competition=comp, event_id=f"soccer:espn:{comp}:42:44", scores={team: 2, "b": 1})
    m["participants"][0].update(name=name, id=team)
    m["players"][0].update(id="soccer:player:espn:" + pid, name=canonical, team_id=team)
    home, away = d["header"]["teams"]
    home.update(id=club, name=name)
    lg = 47 if comp == "eng.1" else 48
    d["general"].update(leagueId=lg, parentLeagueId=lg, homeTeam=home.copy(), awayTeam=away.copy(), matchTimeUTCDate=m["start"])
    players = d["content"]["playerStats"]
    row = players[key] = players.pop("1")
    row.update(id=int(key), teamId=club, name=alias, shirtNumber=number)
    stats = row["stats"][0]["stats"]
    for stat in ("accurate_passes","dribbles_succeeded","accurate_crosses"):
        stats[stat]["stat"]["type"] = "fractionWithPercentage"
    return m, d, row, stats


def read(m, d):
    return detail.parse_detail(d, m["competition"], [m], NOW).records


@pytest.mark.parametrize("key", sorted(links.LINKS))
def test_official_club_and_shirt_guard_and_rollback(key, monkeypatch):
    m, d, row, stats = docs(key)
    pid = m["players"][0]["id"]
    rows = read(m, d)
    got = {r.stat: r.value for r in rows}
    assert pid in detail.GATED_PLAYERS and got["passes_attempted"] == 46 and got["attempted_dribbles"] == 3
    assert got["tackles"] == 0 and "clearances" not in got
    assert all(r.participant_id == pid and r.scope == "regulation" and r.source == "fotmob"
               and not r.validate() for r in rows)
    assert not detail.repair_match(m) and not detail.alias_match(m)
    monkeypatch.setenv("SOCCER_FM_LINK_1203", "0")
    assert not read(m, d)
    assert detail.drop_gated_fotmob([{"source": "espn"}, {"source": "fotmob"}], pid) == [{"source": "espn"}]


@pytest.mark.parametrize("key,value", [("shirtNumber","7"), ("name","GABRIEL"), ("teamId", 112), ("id", 7)])
def test_provider_mismatch(key, value):
    m, d, row, _ = docs()
    row[key] = value
    assert not read(m, d)


@pytest.mark.parametrize("fault", ["id","team","club","name","dup_source","dup_roster","dup_shirt","row_id",
                                    "event","kickoff","general","score","final","other_club","wrong_league"])
def test_no_new_link_for_changed_or_ambiguous_evidence(fault):
    m, d, row, _ = docs()
    espn = m["players"][0]
    source = d["content"]["playerStats"]
    if fault == "id":
        espn["id"] += "1"
    if fault == "team":
        espn["team_id"] = "b"
    if fault == "club":
        m["participants"][0]["name"] = "Wrong"
    if fault == "name":
        espn["name"] += " Jr"
    if fault == "dup_source":
        source["4"] = deepcopy(row)
    if fault == "dup_roster":
        m["players"].append(dict(espn))
    if fault == "dup_shirt":
        source["4"] = dict(row, id=4, name="Other")
    if fault == "row_id":
        source["4"] = source.pop("795179")
    if fault == "event":
        m["event_id"] = "soccer:espn:eng.2:42:44"
    if fault == "kickoff":
        d["header"]["status"]["utcTime"] = "2026-11-02T23:01:00Z"
    if fault == "general":
        d["general"]["homeTeam"]["id"] = 7
    if fault == "score":
        d["header"]["teams"][1]["score"] = 0
    if fault == "final":
        d["general"]["finished"] = False
    if fault == "other_club":
        d["header"]["teams"][1]["id"] = row["teamId"]
    if fault == "wrong_league":
        d["general"]["parentLeagueId"] = 48
    assert not read(m, d)


@pytest.mark.parametrize("fault", ["duplicate","wrong_type","fraction","missing","low","bool","negative","minutes"])
def test_only_explicit_valid_totals(fault):
    m, d, row, stats = docs()
    v = stats["accurate_passes"]["stat"]
    if fault == "duplicate":
        stats["another"] = deepcopy(stats["accurate_passes"])
    elif fault == "missing":
        del v["total"]
    elif fault == "wrong_type":
        v["type"] = "integer"
    elif fault == "minutes":
        stats["minutes_played"]["stat"]["value"] = 0
    else:
        v["value"] = dict(fraction=0.5, low=47, bool=True, negative=-1)[fault]
    rows = read(m, d)
    assert all(r.stat != "passes_attempted" for r in rows)
    assert bool(rows) == (fault != "minutes")
