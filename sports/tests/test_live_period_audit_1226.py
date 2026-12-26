"""Pregame inventory never includes plays from an already live parent game."""
from copy import deepcopy

import pytest

from sports import listed, listed_coverage as audit
from sports.tests.test_nfl_live_2h_audit_1226 import live_half
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, switches  # noqa: F401


def live_period(sport, period, state):
    doc, ref = live_half()
    external = sport + "_game_latePeriod"
    ref["game"].update(external_game_id=external, status=state)
    ref["meta"].update(game_id=external, league_name=sport, status=state)
    ref["quote"].update(league_ppid=sport, game_id=external, stat_type="Fantasy Score",
                        stat_display_name="Fantasy Score", projection_type="Fantasy Score")
    ref["duration"]["name"] = "2nd Half" if period == "2H" else period
    ref["league"]["name"] = ref["new_player"]["league"] = sport + period
    return doc, ref


@pytest.mark.parametrize("sport,period,state", [
    ("NBA", "2H", "halftime"), ("NFL", "4Q", "in-progress"),
    ("NFL", "4Q", "halftime"), ("NBA", "4Q", "in-progress"),
])
@pytest.mark.parametrize("price", ["standard", "goblin", "demon"])
def test_confirmed_live_fixture_not_lost_pregame_offer(tmp_path, sport, period, state, price):
    doc, ref = live_period(sport, period, state)
    if price != "standard":
        ref["quote"].update(odds_type=price, allowed_wager_types="over")
    report, table = publish(tmp_path, doc, sport.lower())
    assert report["received"] == report["started_fixture"] == report["inactive"] == 1
    assert report["expected"] == report["missing"] == report["published"] == 0
    assert not table.get("rows") and not table.get("ladders")
    assert not audit.alerts([report])


@pytest.mark.parametrize("sport,period,state", [("NBA", "2H", "halftime"), ("NFL", "4Q", "in-progress")])
@pytest.mark.parametrize("section,field,value", [
    ("game", "is_live", False), ("game", "status", "paused"), ("meta", "status", "scheduled"),
    ("meta", "game_id", "conflict"), ("quote", "game_id", "unrelated"),
    ("game", "end_time", listed.iso(NOW - 2)), ("game", "start_time", listed.iso(NOW + 1)),
    ("clock", "started_at", None), ("clock", "started_at", listed.iso(NOW + 1)),
    ("new_player", "league", "NBA1Q"), ("league", "name", "NFL3Q"),
    ("duration", "name", "Full"), ("duration", "name", "1Q"),
])
def test_unproven_duration_stays_a_real_gap(tmp_path, sport, period, state, section, field, value):
    doc, ref = live_period(sport, period, state)
    ref[section][field] = value
    report, _ = publish(tmp_path, doc, sport.lower())
    assert report["expected"] == report["missing"] == 1
    assert not report["started_fixture"] and audit.alerts([report])


def test_halftime_confirmation_cannot_cover_an_unrelated_row(tmp_path):
    doc, _ = live_period("NBA", "2H", "halftime")
    other = deepcopy(doc["data"][-1])
    other["id"] = "other"
    other["relationships"]["game"]["data"]["id"] = "unmatched"
    doc["data"].append(other)
    doc["meta"]["total_count"] += 1
    report, _ = publish(tmp_path, doc, "nba")
    assert report["missing"] == report["started_fixture"] == 1
    assert report["state"] == "partial" and audit.alerts([report])
