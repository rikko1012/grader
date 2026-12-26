"""A per-stat scheduled tip needs a distinct same-response clock for the same NBA player."""
from copy import deepcopy

import pytest

from sports import listed
from sports.tests.test_created_slate_1213 import NOW, publish
from sports.tests.test_nba_combo_tip_1226 import enable, slate  # noqa: F401


@pytest.fixture(autouse=True)
def single_tip(monkeypatch):
    monkeypatch.setenv("SPORTS_PP_NBA_SINGLE_TIP", "1")


def shooting():
    doc, refs = slate()
    refs["single"].update(event_type="team", projection_type="Single Stat", league_ppid="NBA",
                          description="GSW", game_id=refs["game"]["external_game_id"],
                          allowed_wager_types=["over", "under"])
    tip = deepcopy(doc["data"][-1])
    tip["id"] = "1900"
    tip["attributes"].update(start_time=listed.iso(NOW + 4200), stat_type="FG Attempted",
                             stat_display_name="FG Attempted", line_score=16.0)
    refs["shot"] = tip["attributes"]
    doc["data"].append(tip)
    doc["meta"]["total_count"] = len(doc["data"])
    return doc, refs


@pytest.mark.parametrize("reverse", [True, False])
def test_independent_market_locks_at_fixture_time(tmp_path, reverse):
    doc, _ = shooting()
    if reverse:
        doc["data"].reverse()
    shot, = [r for r in publish(doc, tmp_path) if r[0] == "1900"]
    assert shot[:8] == ["1900", NOW + 3600, "999", "102", "Two Player", "SAS", "GSW", "G"]
    assert shot[9:] == ["FG Attempted", "full_game", 16, True, True, 0]


@pytest.mark.parametrize("where,key,bad", [
    ("shot", "event_type", "combo"), ("shot", "game_id", "unrelated"), ("shot", "description", "SAS"),
    ("shot", "is_live", True), ("shot", "in_game", None), ("shot", "is_promo", True),
    ("shot", "league_ppid", "NBA1Q"), ("shot", "projection_type", "Combo"),
    ("shot", "allowed_wager_types", ["over", "unknown"]),
    ("shot", "start_time", listed.iso(NOW + 4199)), ("shot", "start_time", listed.iso(NOW + 4201)),
    ("shot", "start_time", listed.iso(NOW + 4200).replace("Z", ".100Z")),
    ("single", "game_id", None), ("single", "description", "PHX"), ("single", "is_live", None),
    ("single", "start_time", listed.iso(NOW + 4200)), ("single", "league_ppid", "NFL"),
    ("player", "combo", None), ("player", "league", "NBA1Q"), ("player", "team", "PHX"),
    ("player", "combo", True), ("game", "is_live", True), ("game", "status", "live"),
    ("meta", "game_id", "mismatch"), ("meta", "league_name", "NFL"), ("duration", "name", "2H"),
])
def test_unproven_market_never_published(tmp_path, where, key, bad):
    doc, values = shooting()
    values[where][key] = bad
    assert all(r[0] != "1900" for r in publish(doc, tmp_path))


@pytest.mark.parametrize("case", ["disabled", "absent", "same_stat", "same_name", "other_game",
                                  "duplicate_anchor", "duplicate_shot", "expired"])
def test_no_cross_market_clock_guess(tmp_path, monkeypatch, case):
    doc, values = shooting()
    if case == "disabled":
        monkeypatch.setenv("SPORTS_PP_NBA_SINGLE_TIP", "0")
    elif case == "absent":
        doc["data"].pop(-2)
    elif case == "same_stat":
        values["single"].update(stat_type="FG Attempted", stat_display_name="FG Attempted")
    elif case in ("same_name", "other_game"):
        entity = deepcopy(doc["included"][-1 if case == "same_name" else -3])
        entity["id"] = "941"
        doc["included"].append(entity)
        doc["data"][-2]["relationships"][entity["type"]]["data"]["id"] = entity["id"]
    elif case.startswith("duplicate"):
        dup = deepcopy(doc["data"][-2 if case == "duplicate_anchor" else -1])
        dup["relationships"]["game"]["data"]["id"] = "777"
        doc["data"].append(dup)
    else:
        values["game"]["start_time"] = values["single"]["start_time"] = listed.iso(NOW - 1)
        values["shot"]["start_time"] = listed.iso(NOW + 599)
    doc["meta"]["total_count"] = len(doc["data"])
    assert all(r[0] != "1900" for r in publish(doc, tmp_path))
