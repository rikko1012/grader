"""NFL1Q pair listings on a corroborated pregame fixture marked created."""
from copy import deepcopy
import json

import pytest

from history_point import ladders, paired
from sports import listed
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, quarter, switches  # noqa: F401


@pytest.fixture
def created(monkeypatch):
    monkeypatch.setenv("SPORTS_PP_CREATED_1213", "1")
    doc, parts = quarter()
    parts["game"]["status"] = parts["meta"]["status"] = "created"
    return doc, parts


def test_created_q1_goblin_is_one_research_only_price(created, tmp_path, monkeypatch):
    import workspace_listings as web

    doc, parts = created
    report, table = publish(tmp_path, doc, "nfl")
    assert report["expected"] == report["same"] == 4 and report["state"] == "ok"
    assert len(table["rows"]) == 3 and all(row[0] != "1000" for row in table["rows"])
    (_, choices), = ladders.unpack(table, NOW + 1)
    (kind, row), = choices
    assert kind == "goblin" and row[:4] == ["1000", NOW + 3600, "999", "100"]
    assert row[4:8] == ["One Player + Two Player", "LAC/MIA", "LAC @ MIA", "K"]
    assert row[9:] == ["FG Made (Combo)", "q1", .5, True, None, 1]
    assert paired.parse("nfl", row, NOW) is None
    assert not list(ladders.unpack(table, NOW + 3600))
    view = web.build("nfl", None, {"books": [table]}, NOW + 1)
    price, = [r for r in json.loads(view["body"])["records"] if r.get("price_ladder_only")]
    assert price["research_only"] and price["view_only"] and not price["slip_ok"]
    assert price["scout"]["units"] == 0 and price["scout"]["grade"] is None
    assert price["event"]["lock_utc"] == listed.iso(NOW + 3600)
    assert price["market"]["period"] == "q1" and price["market"]["line_type"] == "goblin"
    monkeypatch.setattr(web.time, "time", lambda: NOW + 1)
    rid = price["offer"]["offer_id"]
    status, raw = web.line(view, "prizepicks", rid)
    card = json.loads(raw)
    assert status == 200 and card["record"]["offer"] == price["offer"]
    assert card["forecast"] is None and not card["history"]["series"]
    quote, = card["price_ladder"]
    assert quote["over"] and not quote["under"] and quote["line"] == .5
    monkeypatch.setattr(web.time, "time", lambda: NOW + web.FRESH)
    assert web.line(view, "prizepicks", rid) is None


@pytest.mark.parametrize("part,field,bad", [
    ("meta", "status", "scheduled"), ("meta", "league_name", "NBA"), ("meta", "game_id", "NFL_game_other"),
    ("game", "is_live", True), ("game", "end_time", listed.iso(NOW)), ("game", "status", "in-progress"),
    ("quote", "game_id", "NFL_game_other"), ("quote", "start_time", listed.iso(NOW + 3601)),
    ("quote", "description", "LAC/MIA 1Q"), ("quote", "allowed_wager_types", "under"),
    ("duration", "name", "Full"), ("pair", "ppid", "CMBO_group_other123"),
    ("actor1", "combo", False), ("actor2", "ppid", "NFL_player_player2"),
    ("source2", "game_id", "NFL_game_other"), ("source3", "in_game", True),
])
def test_created_still_requires_the_same_fixture_and_both_kickers(created, tmp_path, part, field, bad):
    doc, parts = created
    parts[part][field] = bad
    _, table = publish(tmp_path, doc, "nfl")
    assert not table.get("ladders")


@pytest.mark.parametrize("case", ["rollback", "bad_id", "duplicate", "wrong_game"])
def test_created_fails_closed_on_ambiguous_proof(created, tmp_path, monkeypatch, case):
    doc, parts = created
    if case == "rollback":
        monkeypatch.setenv("SPORTS_PP_CREATED_1213", "0")
    elif case == "bad_id":
        doc["data"][-1]["relationships"]["new_player"]["data"]["id"] = doc["included"][-1]["id"] = "3.5"
    elif case == "duplicate":
        doc["included"].append(deepcopy(doc["included"][-1]))
    else:
        doc["included"].append(dict(type="game", id="998", attributes=deepcopy(parts["game"])))
        doc["data"][-1]["relationships"]["game"]["data"]["id"] = "998"
    _, table = publish(tmp_path, doc, "nfl")
    assert not table.get("ladders")
