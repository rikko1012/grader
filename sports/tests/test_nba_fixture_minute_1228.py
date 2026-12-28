"""A one-minute delay on an individual PP price cannot extend its fixture."""
from copy import deepcopy

import pytest

from sports import listed
from sports.tests.test_nba_early_lock_1227 import rows, slate
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, switches  # noqa: F401


def delayed(kind="standard", tab="", fantasy=False, lead=60):
    doc, r = slate(kind)
    # No equal-clock quotes for this game. There are two independent
    # references on the fixture itself, plus the quote's external ID.
    doc["data"].pop(-2)
    doc["meta"]["total_count"] = len(doc["data"])
    league = next(x for x in doc["included"] if x["type"] == "league" and x["id"] == "9091")
    r["player"].update(ppid="NBA_player_1b234567", league="NBA"+tab)
    league["attributes"]["name"] = "NBA"+tab
    suffix = {"": "", "1Q": " 1Q", "1H": " 1st Half"}[tab]
    r["duration"]["name"] = suffix.strip() or "Full"
    r["game"]["start_time"] = listed.iso(NOW + lead)
    r["shot"].update(start_time=listed.iso(NOW+lead+60), description="GSW"+suffix,
                     event_type="team_with_duration" if tab else "team")
    if fantasy:
        r["shot"].update(projection_type="Fantasy Score", stat_type="Fantasy Score",
                         stat_display_name="Fantasy Score")
    return doc, r


@pytest.mark.parametrize("kind", ["standard", "goblin", "demon"])
@pytest.mark.parametrize("tab", ["", "1Q", "1H"])
@pytest.mark.parametrize("fantasy", [True, False])
def test_verified_minute_uses_fixture_clock(tmp_path, kind, tab, fantasy):
    doc, r = delayed(kind, tab, fantasy)
    report, table = publish(tmp_path, doc, "nba")
    assert report["expected"] == report["published"] == report["same"] == 1
    record, = rows(table, NOW+59)
    assert record[:2] == ["1900", NOW+60]
    assert record[10:14] == [listed.PARTS.get(tab, "full_game"), 16, True,
                              True if kind == "standard" else None]
    assert not report["changed"] and report["state"] == "ok"
    assert bool(table["rows"]) == (kind == "standard")


@pytest.mark.parametrize("lead", [0, -1, -59, -60])
@pytest.mark.parametrize("kind,tab", [("standard", ""), ("demon", "1Q"), ("goblin", "1H")])
def test_closed_does_not_leak_or_count_as_missing(tmp_path, lead, kind, tab):
    doc, _ = delayed(kind, tab, lead=lead)
    report, table = publish(tmp_path, doc, "nba")
    assert not rows(table)
    assert report["state"] == "ok" and report["expected"] == 0
    assert report["locked_fixture"] == int(lead > -60)
    assert not report["started_fixture"]


@pytest.mark.parametrize("where,field,value", [
    ("game", "is_live", True), ("game", "status", "scheduled"),
    ("meta", "game_id", "NBA_game_unknown"), ("meta", "league_name", "NFL"),
    ("player", "combo", True), ("player", "league", "NBA1H"),
    ("player", "ppid", "CMBO_group_12"), ("player", "team", "PHX"),
    ("shot", "game_id", "NBA_game_other"), ("shot", "description", "SAS"),
    ("shot", "event_type", "combo"), ("shot", "is_live", None),
    ("shot", "projection_type", "Unknown"), ("shot", "allowed_wager_types", []),
    ("shot", "start_time", listed.iso(NOW+119)), ("shot", "start_time", listed.iso(NOW+121)),
    ("shot", "start_time", listed.iso(NOW+120.125)), ("shot", "is_promo", True),
    ("shot", "league_ppid", "NFL"), ("duration", "name", "1st Half"),
])
def test_unverified_discrepancy_cannot_supply_a_price(tmp_path, where, field, value):
    doc, r = delayed("demon")
    r[where][field] = value
    assert not rows(publish(tmp_path, doc, "nba")[1])


@pytest.mark.parametrize("case", ["switch", "duplicated", "wrong-period", "duplicate-game"])
def test_clock_exception_is_narrow(tmp_path, monkeypatch, case):
    doc, r = delayed("standard", "1H")
    if case == "switch":
        monkeypatch.setenv("SPORTS_PP_NBA_MINUTE_1228", "0")
    elif case == "duplicated":
        copy = deepcopy(doc["data"][-1])
        copy["attributes"].update(description="GSW 1Q", odds_type="demon", allowed_wager_types="over")
        doc["data"].append(copy)
        doc["meta"]["total_count"] += 1
    elif case == "wrong-period":
        r["shot"]["description"] = "GSW 1Q"
    else:
        doc["included"].append(deepcopy(next(x for x in doc["included"] if x["type"] == "game" and x["id"] == "999")))
    assert not rows(publish(tmp_path, doc, "nba")[1])
