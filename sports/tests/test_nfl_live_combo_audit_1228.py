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
@pytest.mark.parametrize("kind", ["standard", "goblin"])
def test_confirmed_live_combo_inactive_without_publishing(tmp_path, state, kind):
    doc, fields = live_combo()
    fields['quote']['odds_type'] = kind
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
@pytest.mark.parametrize("kind", ["standard", "goblin"])
def test_conflicting_evidence_keeps_missing_alert(tmp_path, group, key, value, kind):
    doc, fields = live_combo()
    fields['quote']['odds_type'] = kind
    fields[group][key] = value
    result, _ = publish(tmp_path, doc, "nfl")
    assert result["expected"] == result["missing"] == 1
    assert not result["started_fixture"] and audit.alerts([result])


@pytest.mark.parametrize('side,kind', [('over','demon'),('under','goblin')])
def test_unconfirmed_combo_terms_require_investigation(tmp_path, side, kind):
    doc, fields = live_combo()
    fields["quote"].update(odds_type=kind, allowed_wager_types=side)
    result, _ = publish(tmp_path, doc, "nfl")
    assert not result["started_fixture"] and audit.alerts([result])


@pytest.mark.parametrize("mismatch", [None, "name", "team", "fixture", "start", "description"])
def test_home_first_kicker_group_still_requires_the_opposite_order_on_the_quote(tmp_path, mismatch):
    doc, f = live_combo()
    f["new_player"]["team"] = "DAL/JAC"
    f["quote"].update(description="JAC/DAL 2nd Half", odds_type="goblin")
    if mismatch == "name":
        f["new_player"]["name"] = "One Player + One Player"
    elif mismatch == "team":
        f["new_player"]["team"] = "JAC/DAL"
    elif mismatch == "fixture":
        f["meta"]["game_id"] = "NFL_game_other"
    elif mismatch == "start":
        f["clock"]["started_at"] = None
    elif mismatch == "description":
        f["quote"]["description"] = "DEN/DAL 2nd Half"
    result, table = publish(tmp_path, doc, "nfl")
    assert result["started_fixture"] == int(mismatch is None)
    assert result["missing"] == int(mismatch is not None)
    assert not table.get("rows") and not table.get("ladders")


@pytest.mark.parametrize("kind", ["standard", "goblin"])
def test_other_offer_and_leaked_price_remain_alerts(tmp_path, monkeypatch, kind):
    doc, _ = live_combo()
    doc["data"][-1]["attributes"]["odds_type"] = kind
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
