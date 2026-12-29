"""One NBA rebound Demon shares the verified regular's delayed tip, never its terms."""
from copy import deepcopy

import pytest

from history_point import ladders
from sports import listed
from sports.tests.test_pp_fixture_locks_1229 import TIP, publish, slate
from sports.tests.test_pp_period_evidence_1226 import switches  # noqa: F401


def rebounds():
    doc, game = slate()
    game["status"] = game["metadata"]["status"] = "scheduled"
    player, duration = doc["included"][-3:-1]
    player["id"], duration["id"] = "362152", "101101"
    player["attributes"]["ppid"] = "NBA_player_ABC1234"
    anchor, regular, demon = doc["data"][-3:]
    anchor["attributes"]["line_score"] = 9.5
    regular["attributes"].update(odds_type="standard", stat_type="Rebounds", stat_display_name="Rebounds",
                                 line_score=5, start_time=listed.iso(TIP + 600))
    regular["attributes"].pop("allowed_wager_types")
    demon["attributes"].update(line_score=6.5, start_time=listed.iso(TIP + 600))
    for q, sid in ((anchor, "19"), (regular, "22"), (demon, "22")):
        rel = q["relationships"]
        rel["new_player"]["data"]["id"] = player["id"]
        rel["duration"]["data"]["id"] = duration["id"]
        rel["stat_type"] = {"data": {"type": "stat_type", "id": sid}}
        q["attributes"]["group_key"] = f"362152-{sid}-{game['external_game_id']}-101101-false"
    return doc, game, anchor, regular, demon


def test_verified_same_market_uses_earlier_lock_but_own_price_and_side(tmp_path):
    doc, _, anchor, regular, demon = rebounds()
    doc["data"][-3:] = [demon, anchor, regular]
    report, table = publish(tmp_path, doc, TIP - 20)
    assert report["expected"] == report["same"] == report["published"] == 3 and not report["missing"]
    rows = {r[0]: r for r in table["rows"]}
    root = rows[regular["id"]]
    assert root[1] == TIP and root[11:] == [5, True, True, 0]
    assert rows[anchor["id"]][11] == 9.5
    (_, [(kind, alt)]), = list(ladders.unpack(table, TIP - 1))
    assert kind == "demon" and alt == [demon["id"], *root[1:11], 6.5, True, None, 0]
    assert not list(ladders.unpack(table, TIP))
    for at in (TIP, TIP + 599):
        _, closed = publish(tmp_path, doc, at)
        assert not closed["rows"] and not closed.get("ladders")


@pytest.mark.parametrize("case", [
    "missing_anchor", "missing_regular", "late_anchor", "anchor_player", "wrong_opponent",
    "wrong_game", "wrong_fixture", "wrong_player", "wrong_duration", "wrong_stat", "wrong_label",
    "different_group", "different_market", "missing_market", "malformed_market", "changed_team",
    "bad_name", "no_player_id", "live", "started", "promo", "discount", "goblin", "under", "two_sided",
    "equal_price", "lower_price", "wrong_tip", "subsecond", "truncated", "bad_clock", "ambiguous",
    "duplicate_id", "reused_id", "anchor_side", "root_side", "disabled", "root_disabled",
    "broken_zone", "changed_zone", "wrong_external", "anchor_fraction", "malformed_timing",
])
def test_no_borrowed_proof(tmp_path, monkeypatch, case):
    doc, game, anchor, regular, demon = rebounds()
    a = demon["attributes"]
    rel = demon["relationships"]
    player = doc["included"][-3]
    if case in ("missing_anchor", "missing_regular"):
        doc["data"].remove(anchor if case == "missing_anchor" else regular)
    elif case == "late_anchor":
        anchor["attributes"]["start_time"] = a["start_time"]
    elif case in ("anchor_player", "wrong_player"):
        twin = deepcopy(player)
        twin["id"] = "362153"
        doc["included"].append(twin)
        target = anchor if case == "anchor_player" else demon
        target["relationships"]["new_player"]["data"]["id"] = twin["id"]
        target["attributes"]["group_key"] = target["attributes"]["group_key"].replace("362152", twin["id"])
    elif case == "wrong_opponent":
        a["description"] = "GSW"
    elif case == "wrong_game":
        a["game_id"] += "a"
        a["group_key"] = a["group_key"].replace(game["external_game_id"], a["game_id"])
    elif case in ("wrong_fixture", "wrong_duration"):
        other = deepcopy(doc["included"][-1 if case == "wrong_fixture" else -2])
        other["id"] = "12345"
        doc["included"].append(other)
        rel[other["type"]]["data"]["id"] = other["id"]
        if case == "wrong_duration":
            a["group_key"] = a["group_key"].replace("-101101-", "-12345-")
    elif case == "wrong_stat":
        a["stat_type"] = "Defensive Rebounds"
    elif case == "wrong_label":
        a["stat_display_name"] = "Points"
    elif case == "different_group":
        a["group_key"] += "1"
    elif case == "different_market":
        rel["stat_type"]["data"]["id"] = "23"
        a["group_key"] = a["group_key"].replace("-22-", "-23-")
    elif case == "missing_market":
        regular["relationships"].pop("stat_type")
    elif case == "malformed_market":
        rel["stat_type"] = {"data": []}
    elif case == "changed_team":
        player["attributes"]["team"] = "SAS"
    elif case == "bad_name":
        player["attributes"]["display_name"] = "Another Player"
    elif case == "no_player_id":
        player["attributes"].pop("ppid")
    elif case == "live":
        a["in_game"] = True
    elif case == "started":
        game["metadata"]["timing"] = {"started_at": listed.iso(TIP - 30)}
    elif case == "malformed_timing":
        game["metadata"]["timing"] = []
    elif case == "wrong_external":
        game["metadata"]["game_id"] += "a"
    elif case == "anchor_fraction":
        anchor["attributes"]["start_time"] = "2026-12-29T01:00:00.001Z"
    elif case in ("broken_zone", "changed_zone"):
        # fromisoformat normalizes +00:60 to +01:00, both denote the right instant.
        zone = "+00:60" if case == "broken_zone" else "+01:00"
        regular["attributes"]["start_time"] = a["start_time"] = "2026-12-29T02:10:00" + zone
    elif case == "promo":
        a["is_promo"] = True
    elif case == "discount":
        a["discount"] = 1
    elif case == "goblin":
        a["odds_type"] = "goblin"
    elif case in ("under", "two_sided"):
        a["allowed_wager_types"] = "under" if case == "under" else "under_or_over"
    elif case in ("equal_price", "lower_price"):
        a["line_score"] = 5 if case == "equal_price" else 4.5
    elif case in ("wrong_tip", "subsecond", "truncated", "bad_clock"):
        a["start_time"] = {"wrong_tip": listed.iso(TIP + 601), "subsecond": "2026-12-29T01:10:00.001Z",
                           "truncated": "2026-12-29T01:10Z", "bad_clock": "invalid"}[case]
        if case == "truncated":
            regular["attributes"]["start_time"] = a["start_time"]
    elif case in ("ambiguous", "duplicate_id"):
        dupe = deepcopy(regular if case == "ambiguous" else demon)
        if case == "ambiguous":
            dupe["id"] = "9999999"
        doc["data"].append(dupe)
    elif case == "reused_id":
        demon["id"] = regular["id"]
    elif case in ("anchor_side", "root_side"):
        (anchor if case == "anchor_side" else regular)["attributes"]["allowed_wager_types"] = "under"
    elif case in ("disabled", "root_disabled"):
        monkeypatch.setenv("SPORTS_PP_NBA_ALT_TIP_1228" if case == "disabled" else "SPORTS_PP_NBA_SINGLE_TIP", "0")
    else:
        raise AssertionError(case)
    doc["meta"]["total_count"] = len(doc["data"])
    _, table = publish(tmp_path, doc, TIP - 20)
    assert not table.get("ladders")
    standard_ids = {r[0] for r in table["rows"]}
    if case in ("missing_anchor", "late_anchor", "anchor_player", "root_disabled"):
        assert regular["id"] not in standard_ids
    if case in ("disabled", "malformed_market", "wrong_game", "wrong_tip", "wrong_player", "wrong_label"):
        assert regular["id"] in standard_ids
