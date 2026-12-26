"""Archived map inputs preserve source and period boundaries before any forecast."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from sports.new_sports import history

FIX = Path(__file__).parent / "fixtures" / "new_sports_1210"
AT = "2026-12-13T01:02:03+00:00"


def cod():
    return json.loads((FIX / "cod.json").read_text(encoding="utf-8"))["initialMatchState"]


def rows(match):
    page = {"props": {"pageProps": {"initialMatchState": match}}}
    return history.cod_match('<script id="__NEXT_DATA__">' + json.dumps(page) + '</script>', AT)


def test_valorant_series_path_and_map_query_are_not_interchangeable():
    page = (FIX / "valorant.html").read_text(encoding="utf-8")
    real = history.vlr_match(page, "798094", AT)
    assert len(real) == 30
    assert {(r["context"]["map_id"], r["scope"]) for r in real} == {
        ("300467", "map1"), ("300468", "map2"), ("300469", "map3")}
    with pytest.raises(ValueError, match="another series"):
        history.vlr_match(page, "798095", AT)
    with pytest.raises(ValueError, match="game ID"):
        history.vlr_match(page.replace("?game=300468", "?game=300469"), "798094", AT)
    # Rematches have new series/map ids even when the same sides play the same maps.
    again = page.replace("/798094/", "/798095/").replace("300468", "400468")
    assert len(history.vlr_match(again, "798095", AT)) == len(real)


def test_disabled_vlr_map_does_not_replace_a_missing_result_or_shift_later_maps():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup((FIX / "valorant.html").read_text(encoding="utf-8"), "html.parser")
    item = soup.select_one('.vm-stats-gamesnav-item[data-game-id="300468"]')
    item["data-disabled"] = "1"
    item["href"] = "#"
    item.string = "Veto"
    result = history.vlr_match(str(soup), "798094", AT)
    assert {r["scope"] for r in result} == {"map1", "map3"}
    assert not history.selected_series(result, result[0]["player_id"], [1, 2], "kills")


@pytest.mark.parametrize("key", ["game_id", "match_id", "team_id", "event_id", "season_id", "mode_id", "map_id", "kills"])
def test_conflicting_cod_player_row_stays_out_of_history(key):
    match = cod()
    bad = match["games"][1]["player_stats"][0]
    bad[key] = -1
    result = rows(match)
    assert len(result) == 23
    pid = f"cod:breakingpoint:{bad['player_id']}"
    assert not any(r["player_id"] == pid and r["scope"] == "map2" for r in result)
    assert not history.selected_series(result, pid, [1, 2], "kills")


def test_cod_prevents_duplicate_slot_or_game_id_but_keeps_other_positions():
    match = cod()
    match["games"][0]["game_num"] = 9
    assert {r["scope"] for r in rows(match)} == {"map2", "map3"}
    match["games"][0]["game_num"] = 2
    assert {r["scope"] for r in rows(match)} == {"map3"}
    match = cod()
    match["games"][2]["id"] = match["games"][0]["id"]
    assert {r["scope"] for r in rows(match)} == {"map2"}


def test_cod_reversed_sides_are_valid_but_cross_match_teams_are_not():
    match = cod()
    second = match["games"][1]
    second["team_1_id"], second["team_2_id"] = second["team_2_id"], second["team_1_id"]
    assert len(rows(match)) == 24
    second["team_1_id"] = -1
    assert {r["scope"] for r in rows(match)} == {"map1", "map3"}


def test_cod_veto_restart_repeated_arena_and_optional_metadata():
    match = cod()
    first, second = match["games"][:2]
    # Arena is not a game ID. A different mode on the same arena has its own result.
    second["map_id"] = first["map_id"]
    for player in second["player_stats"]:
        player["map_id"] = first["map_id"]
        player.pop("season_id")
    match["games"].extend([dict(deepcopy(first), winner_id=None), dict(deepcopy(first), deleted_at=AT)])
    result = rows(match)
    assert len(result) == 24
    assert {r["context"]["mode"] for r in result if r["scope"] == "map2"} == {"Search & Destroy"}
    assert all(r["stats"]["rounds"] == 11 for r in result if r["scope"] == "map2")
    match["events"]["id"] = -1
    assert not rows(match)


@pytest.mark.parametrize("before", [False, True])
def test_active_cod_duplicate_does_not_become_a_later_revision(before):
    match = cod()
    roster = match["games"][0]["player_stats"]
    duplicate = deepcopy(roster[0])
    pid = f"cod:breakingpoint:{duplicate['player_id']}"
    roster.insert(0 if before else len(roster), duplicate)
    assert len(rows(match)) == 24
    duplicate["kills"] = 77
    result = rows(match)
    assert len(result) == 23
    assert not history.selected_series(result, pid, [1, 2], "kills")
    assert history.selected_series(result, pid, [2, 3], "kills")
    duplicate["deleted_at"] = AT
    assert len(rows(match)) == 24


def test_conflicting_vlr_player_scores_in_either_order_withhold_only_that_map():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup((FIX / "valorant.html").read_text(encoding="utf-8"), "html.parser")
    node = soup.select_one('.vm-stats-game[data-game-id="300467"] .ovw-row a[href^="/player/"]')
    pid = "valorant:vlr:" + node["href"].split("/")[2]
    row = node.find_parent(class_="ovw-row")
    duplicate = deepcopy(row)
    row.insert_after(duplicate)
    assert len(history.vlr_match(str(soup), "798094", AT)) == 30
    duplicate.select_one('[data-col="kills"] .mod-both').string = "77"
    for _ in range(2):
        result = history.vlr_match(str(soup), "798094", AT)
        assert len(result) == 29
        assert not history.selected_series(result, pid, [1, 2], "kills")
        assert history.selected_series(result, pid, [2, 3], "kills")
        row.insert_before(duplicate.extract())


@pytest.mark.parametrize(("index", "bad", "denominator"), [
    (1, {"snd_rounds": 8}, "rounds"),
    (1, {"snd_rounds": "invalid"}, "rounds"),
    (0, {"gametime_min": 2}, "minutes"),
    (0, {"gametime_sec": 15}, "minutes"),
    (0, {"gametime_min": None}, "minutes"),
])
def test_cod_partial_exposure_cannot_contribute_a_full_map_rate(index, bad, denominator):
    from sports.new_sports.forecast import _usable
    match = cod()
    p = match["games"][index]["player_stats"][0]
    pid = f"cod:breakingpoint:{p['player_id']}"
    def observation():
        return next(r for r in rows(match) if r["scope"] == f"map{index+1}" and r["player_id"] == pid)
    assert _usable("cod", "kills", denominator, observation())
    p.update(bad)
    result = observation()
    assert _usable("cod", "kills", denominator, result) is None
    assert result["stats"]["kills"] == p["kills"]
    assert history.selected_series(rows(match), pid, [1, 2], "kills")
