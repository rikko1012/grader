"""A 2H kicker combo can outlive its NFL pregame window on PrizePicks."""
from copy import deepcopy

import pytest

from sports import listed, listed_coverage as audit
from sports.tests.test_nfl_live_2h_audit_1226 import live_half
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, switches  # noqa: F401


def live_combo():
    doc, fields = live_half()
    fields["quote"].update(event_type="combo", description="DAL/JAC 2nd Half",
                           stat_type="FG Made (Combo)", stat_display_name="FG Made (Combo)",
                           line_score=1.5, allowed_wager_types="over")
    fields["new_player"].update(combo=True, name="One Player + Two Player", team="JAC/DAL", position="K")
    fields["meta"]["game_info"]["teams"] = {"away": {"abbreviation": "JAC"}, "home": {"abbreviation": "DAL"}}
    return doc, fields


@pytest.mark.parametrize("state", ["in-progress", "halftime"])
def test_confirmed_live_combo_inactive_without_publishing(tmp_path, state):
    doc, fields = live_combo()
    fields["game"]["status"] = fields["meta"]["status"] = state
    result, table = publish(tmp_path, doc, "nfl")
    assert result["received"] == result["started_fixture"] == result["inactive"] == 1
    assert result["published"] == result["expected"] == result["missing"] == 0
    assert not table.get("rows") and not table.get("ladders") and not audit.alerts([result])


@pytest.mark.parametrize("group,key,value", [
    ("quote", "game_id", "NFL_game_another"), ("quote", "description", "DAL/BUF 2nd Half"),
    ("quote", "stat_type", "FG Made"), ("quote", "stat_display_name", "Kicking Points"),
    ("quote", "projection_type", "Fantasy Score"), ("quote", "is_live", None),
    ("game", "status", "scheduled"), ("game", "is_live", False),
    ("game", "start_time", listed.iso(NOW + 1)), ("game", "end_time", listed.iso(NOW - 1)),
    ("meta", "game_id", "NFL_game_another"), ("clock", "started_at", listed.iso(NOW + 1)),
    ("clock", "started_at", None), ("duration", "name", "1Q"), ("league", "name", "NFL"),
    ("new_player", "league", "NFL"), ("new_player", "position", "QB"),
    ("new_player", "team", "JAC/BUF"), ("new_player", "combo", False),
    ("new_player", "name", "One Player"), ("new_player", "name", "One Player + One Player"),
])
def test_conflicting_evidence_keeps_missing_alert(tmp_path, group, key, value):
    doc, fields = live_combo()
    fields[group][key] = value
    result, _ = publish(tmp_path, doc, "nfl")
    assert result["expected"] == result["missing"] == 1
    assert not result["started_fixture"] and audit.alerts([result])


def test_other_offer_and_leaked_price_remain_alerts(tmp_path, monkeypatch):
    doc, _ = live_combo()
    other = deepcopy(doc["data"][-1])
    other["id"] = "unlinked"
    other["relationships"]["game"]["data"]["id"] = "unknown"
    doc["data"].append(other)
    doc["meta"]["total_count"] += 1
    write = listed.write

    def leak(root, sport, app, body):
        if sport == "nfl":
            body = dict(body, rows=[[doc["data"][-2]["id"], NOW + 2400, "game-a", "new-1",
                                     "One Player + Two Player", "JAC/DAL", "JAC @ DAL", "K",
                                     "combo", "FG Made (Combo)", "second_half", 1.5, True, True, 1]])
        return write(root, sport, app, body)

    monkeypatch.setattr(listed, "write", leak)
    result, _ = publish(tmp_path, doc, "nfl")
    assert result["started_fixture"] == result["missing"] == result["unexpected"] == 1
    assert audit.alerts([result])
