"""The second-half clock never extends a lock or borrows a full-game result."""
from copy import deepcopy

import pytest

from history_point import paired
from sports import listed
from sports.tests.test_created_slate_1213 import NOW, observed, publish


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setenv("SPORTS_PP_NFL_2H_COMBO", "1")
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    monkeypatch.setenv("SCOUT_PP_COMBINED", "1")


def slate():
    doc, rel, game, quote = observed()
    game.update(status="scheduled", external_game_id="NFL_game_fixture")
    meta = game["metadata"]
    meta.update(status="scheduled", league_name="NFL", game_id=game["external_game_id"])
    meta["game_info"]["teams"] = {"away": {"abbreviation": "LAC"}, "home": {"abbreviation": "MIA"}}
    rel["league"]["name"], rel["duration"]["name"] = "NFL2H", "2nd Half"
    doc["included"][-1]["id"] = "999"
    doc["included"][-3]["id"] = "100"
    team = rel["new_player"]
    team.update(name="One Player + Two Player", team="LAC/MIA", combo=True, position="K", league="NFL2H")
    half = doc["data"][-1]
    half["id"] = "1000"
    half["relationships"]["new_player"]["data"]["id"] = "100"
    half["relationships"]["game"]["data"]["id"] = "999"
    quote.update(stat_type="FG Made (Combo)", stat_display_name="FG Made (Combo)", line_score=1.5,
                 start_time=listed.iso(NOW + 10200), game_id=game["external_game_id"], league_ppid="NFL",
                 projection_type="Single Stat", event_type="combo")
    doc["included"].extend([dict(type="league", id="9092", attributes=dict(name="NFL")),
                            dict(type="duration", id="full", attributes=dict(name="Full"))])
    values = dict(game=game, meta=meta, quote=quote, pair=team, duration=rel["duration"], league=rel["league"])
    for i, (name, club) in enumerate(((team["name"], team["team"]), ("One Player", "LAC"), ("Two Player", "MIA")), 1):
        actor = dict(team, name=name, team=club, league="NFL", combo=i == 1)
        doc["included"].append(dict(type="new_player", id=str(100 + i), attributes=actor))
        item = deepcopy(half)
        item["id"] = str(1000 + i)
        for kind, rid in [("league", "9092"), ("duration", "full"), ("new_player", str(100 + i))]:
            item["relationships"][kind]["data"]["id"] = rid
        attrs = item["attributes"]
        attrs.update(start_time=game["start_time"], line_score=3.5)
        if i > 1:
            attrs.update(stat_type="Kicking Points", stat_display_name="Kicking Points", event_type="team")
        values["actor" + str(i)] = actor
        values["source" + str(i)] = attrs
        doc["data"].append(item)
    doc["meta"]["total_count"] = len(doc["data"])
    return doc, values


def test_second_half_keeps_scope_and_locks_at_kickoff(tmp_path):
    import workspace_listings

    rows = publish(slate()[0], tmp_path, "nfl")
    assert len(rows) == 4
    r, = [r for r in rows if r[0] == "1000"]
    assert r[:8] == ["1000", NOW + 3600, "999", "100", "One Player + Two Player", "LAC/MIA", "LAC @ MIA", "K"]
    assert r[9:] == ["FG Made (Combo)", "second_half", 1.5, True, True, 1]
    assert not paired.parse("nfl", r, NOW)
    _, card, history = workspace_listings._record("nfl", "prizepicks", NOW, r, {}, {}, NOW)
    assert card["market"]["period"] == "second_half"
    assert card["event"]["lock_utc"] == listed.iso(NOW + 3600)
    assert card["inventory_only"] and card["research_only"] and card["view_only"]
    assert not card["slip_ok"] and not history
    assert workspace_listings._record("nfl", "prizepicks", NOW, r, {}, {}, NOW + 3600) is None


@pytest.mark.parametrize("node,field,bad", [
    ("meta", "league_name", "NBA"), ("meta", "status", "live"), ("meta", "game_id", "NFL_game_other"),
    ("game", "is_live", True), ("game", "status", "created"), ("game", "end_time", listed.iso(NOW)),
    ("game", "external_game_id", "NFL_game_other"), ("duration", "name", "2nd Quarter"), ("league", "name", "NFL"),
    ("pair", "team", "MIA/LAC"), ("pair", "combo", False), ("pair", "combo", "true"),
    ("pair", "team", None), ("pair", "league", "NFL"), ("pair", "position", "QB"),
    ("quote", "game_id", "NFL_game_other"), ("quote", "event_type", "team"), ("quote", "league_ppid", None),
    ("quote", "stat_type", "FG Made"), ("quote", "stat_display_name", "PAT Made (Combo)"),
    ("quote", "is_live", True), ("quote", "is_promo", True), ("quote", "in_game", None),
    ("quote", "start_time", listed.iso(NOW + 10199)), ("quote", "start_time", listed.iso(NOW + 10200.1)),
    ("quote", "start_time", listed.iso(NOW + 10201)), ("quote", "line_score", -1),
    ("quote", "status", "suspended"), ("quote", "odds_type", "demon"), ("quote", "odds_type", "goblin"),
    ("actor1", "team", None), ("actor1", "combo", False), ("actor1", "name", "One Player + Other Player"),
    ("source1", "game_id", "NFL_game_other"), ("source1", "is_live", None), ("source1", "is_promo", True),
    ("actor2", "league", "NFL1Q"), ("actor3", "team", "LAC"), ("actor3", "name", "Two Other"),
    ("source2", "in_game", True), ("source2", "event_type", "combo"), ("source3", "odds_type", "demon"),
    ("source3", "game_id", "NFL_game_other"), ("source3", "stat_type", "Rush Yards"),
])
def test_wrong_game_or_missing_or_unsafe_evidence_held(tmp_path, node, field, bad):
    doc, values = slate()
    values[node][field] = bad
    assert all(r[0] != "1000" for r in publish(doc, tmp_path, "nfl"))


@pytest.mark.parametrize("case", ["disabled", "ambiguous", "duplicate", "expired", "wrong_fixture", "bad_id"])
def test_recheck_same_read(tmp_path, monkeypatch, case):
    doc, values = slate()
    if case == "disabled":
        monkeypatch.setenv("SPORTS_PP_NFL_2H_COMBO", "0")
    elif case == "expired":
        for entry in ("game", "source1", "source2", "source3"):
            values[entry]["start_time"] = listed.iso(NOW)
        values["quote"]["start_time"] = listed.iso(NOW + 6600)
    elif case == "wrong_fixture":
        doc["included"].append(dict(type="game", id="998", attributes=deepcopy(values["game"])))
        doc["data"][-1]["relationships"]["game"]["data"]["id"] = "998"
    elif case == "bad_id":
        doc["data"][-1]["relationships"]["new_player"]["data"]["id"] = doc["included"][-1]["id"] = "3.5"
    else:
        idx = -1 if case == "ambiguous" else -3
        other = deepcopy(doc["data"][idx])
        other["id"] = "1004"
        if case == "ambiguous":
            doc["included"].append(dict(doc["included"][-1], id="104"))
            other["relationships"]["new_player"]["data"]["id"] = "104"
        doc["data"].append(other)
        doc["meta"]["total_count"] = len(doc["data"])
    assert all(r[0] != "1000" for r in publish(doc, tmp_path, "nfl"))
