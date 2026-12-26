"""A scheduled NBA tip quote needs the exact game and both same-slate component players."""
from copy import deepcopy

import pytest

from sports import listed
from sports.tests.test_created_slate_1213 import NOW, observed, publish


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setenv("SPORTS_PP_NBA_COMBO_TIP", "1")
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    monkeypatch.setenv("SCOUT_PP_COMBINED", "1")


def slate():
    data, rel, game, quote = observed()
    game["status"] = game["metadata"]["status"] = "scheduled"
    rel["league"]["name"] = "NBA"
    rel["duration"]["name"] = "Full"
    team = rel["new_player"]
    team.update(name="One Player + Two Player", combo=True, league="NBA", team="GSW/SAS")
    data["included"][-3]["id"] = "100"
    data["included"][-1]["id"] = "999"
    combo = data["data"][-1]
    combo["id"] = "1000"
    combo["relationships"]["new_player"]["data"]["id"] = "100"
    combo["relationships"]["game"]["data"]["id"] = "999"
    quote.update(stat_type="Points (Combo)", stat_display_name="Points", start_time=listed.iso(NOW + 4200))
    for n, (name, club) in enumerate((("One Player", "GSW"), ("Two Player", "SAS")), 1):
        p = dict(data["included"][-3 if n == 1 else -4], id=str(100 + n),
                 attributes=dict(team, name=name, combo=False, team=club))
        data["included"].append(p)
        single = deepcopy(combo)
        single["id"] = str(1000 + n)
        single["relationships"]["new_player"]["data"]["id"] = p["id"]
        single["attributes"].update(stat_type="Points", start_time=game["start_time"])
        data["data"].append(single)
    data["meta"]["total_count"] = len(data["data"])
    return data, dict(game=game, meta=game["metadata"], quote=quote, pair=team,
                      player=p["attributes"], single=single["attributes"], duration=rel["duration"])


def test_exact_two_players_and_earlier_lock(tmp_path):
    data, _ = slate()
    rows = publish(data, tmp_path)
    assert len(rows) == 3
    r, = [r for r in rows if r[14] == 1]
    assert r[:7] == ["1000", NOW + 3600, "999", "100", "One Player + Two Player", "GSW/SAS", "GSW @ SAS"]
    assert r[9:] == ["Points", "full_game", 6.5, True, True, 1]


@pytest.mark.parametrize("where,field,value", [
    ("meta", "league_name", "NFL"), ("meta", "game_id", "NBA_game_other"), ("meta", "status", "created"),
    ("game", "is_live", True), ("game", "end_time", listed.iso(NOW)), ("game", "status", "live"),
    ("quote", "start_time", listed.iso(NOW + 4199)), ("quote", "start_time", listed.iso(NOW + 4200.1)),
    ("quote", "start_time", listed.iso(NOW + 10200)), ("quote", "end_time", listed.iso(NOW)),
    ("quote", "is_promo", True), ("quote", "odds_type", "demon"), ("quote", "stat_type", "Points"),
    ("pair", "team", "SAS/GSW"), ("pair", "league", "NBA1Q"), ("pair", "name", "One Player + Player"),
    ("player", "league", "NFL"), ("player", "name", "Other Player"), ("player", "team", "GSW"),
    ("single", "is_live", None), ("single", "odds_type", "goblin"), ("duration", "name", "1Q"),
])
def test_incomplete_or_ambiguous_proof_rejected(tmp_path, where, field, value):
    doc, values = slate()
    values[where][field] = value
    assert all(r[0] != "1000" for r in publish(doc, tmp_path))


@pytest.mark.parametrize("case", ["duplicate", "fixture", "expired", "off"])
def test_recheck_on_each_read(tmp_path, monkeypatch, case):
    doc, values = slate()
    if case == "off":
        monkeypatch.setenv("SPORTS_PP_NBA_COMBO_TIP", "0")
    elif case == "expired":
        values["game"]["start_time"] = listed.iso(NOW - 1)
        values["quote"]["start_time"] = listed.iso(NOW + 599)
    elif case == "fixture":
        game = deepcopy(doc["included"][-3])
        game["id"] = "998"
        doc["included"].append(game)
        doc["data"][-1]["relationships"]["game"]["data"]["id"] = game["id"]
    else:
        p = dict(doc["included"][-1], id="103")
        doc["included"].append(p)
        other = deepcopy(doc["data"][-1])
        other["id"] = "1003"
        other["relationships"]["new_player"]["data"]["id"] = p["id"]
        doc["data"].append(other)
        doc["meta"]["total_count"] = len(doc["data"])
    assert all(r[0] != "1000" for r in publish(doc, tmp_path))
