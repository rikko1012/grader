"""Q1 specials may quote tip time. Keep only the exact witnessed side through the earlier lock."""
from copy import deepcopy

import pytest

from history_point import ladders
from sports import listed
from sports.tests.test_nba_opening_tip_1228 import opening, single_tips  # noqa: F401
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, switches  # noqa: F401


def board(lead=3600):
    doc, parts = opening(lead)
    alt = deepcopy(next(q for q in doc["data"] if q["id"] == "1001"))
    alt["id"] = "420011"
    for name, key, fields in [
        ("league", "192", {"name": "NBA1Q"}),
        ("duration", "519", {"name": "1Q"}),
        ("new_player", "301", dict(parts["player0"], league="NBA1Q")),
    ]:
        alt["relationships"][name]["data"]["id"] = key
        doc["included"].append(dict(type=name, id=key, attributes=fields))
        parts["quarter_" + name] = fields
    attrs = alt["attributes"]
    attrs.update(odds_type="demon", event_type="team_with_duration", description="SAS 1Q",
                 line_score=8.5, allowed_wager_types="over")
    parts["alt"] = attrs
    doc["data"].append(alt)
    doc["meta"]["total_count"] = len(doc["data"])
    return doc, parts


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("kind,side", [("goblin", "over"), ("demon", "over"), ("demon", "under")])
def test_exact_quarter_keeps_terms_and_earlier_lock(tmp_path, kind, side, reverse):
    doc, parts = board()
    parts["alt"].update(odds_type=kind, allowed_wager_types=side)
    if reverse:
        doc["data"].reverse()
    report, table = publish(tmp_path, doc, "nba")
    assert report["same"] == report["expected"] == 5 and not report["changed"]
    assert len(table["rows"]) == 4
    [(_, [(variant, row)])] = list(ladders.unpack(table, NOW))
    assert variant == kind
    assert row == ["420011", NOW + 3600, "999", "301", "One Player", "GSW", "SAS", "G",
                   "points", "Points", "q1", 8.5, True if side == "over" else None,
                   True if side == "under" else None, 0]
    assert not list(ladders.unpack(table, NOW + 3600))


@pytest.mark.parametrize("offset", [0, -2, -599, -600])
def test_no_price_after_fixture_clock(tmp_path, offset):
    report, table = publish(tmp_path, board(offset)[0], "nba")
    assert report["state"] == "ok" and report["locked_fixture"] == (5 if offset > -600 else 0)
    assert not table["rows"] and not table.get("ladders")


@pytest.mark.parametrize("part,field,value", [
    ("alt", "description", "GSW 1Q"), ("alt", "game_id", "NBA_game_wrong"),
    ("alt", "event_type", "team"), ("alt", "stat_type", "Rebounds"),
    ("alt", "stat_display_name", "Rebounds"), ("alt", "projection_type", "Fantasy Score"),
    ("alt", "line_score", 0), ("alt", "start_time", listed.iso(NOW + 4201)),
    ("alt", "start_time", listed.iso(NOW + 4200.001)), ("alt", "is_live", None),
    ("quarter_league", "name", "NBA1H"), ("quarter_duration", "name", "1H"),
    ("quarter_new_player", "name", "Somebody Else"), ("quarter_new_player", "position", "F"),
    ("quarter_new_player", "display_name", "Somebody Else"), ("quarter_new_player", "team", "SAS"),
    ("quarter_new_player", "combo", True), ("quarter_new_player", "league", "NBA"),
    ("quarter_new_player", "ppid", "NBA_player_abc1231"), ("quarter_new_player", "ppid", None),
    ("pra1", "game_id", "NBA_game_wrong"), ("meta", "game_id", "NBA_game_wrong"),
])
def test_unverified_special_cannot_use_the_scheduled_exception(tmp_path, part, field, value):
    doc, parts = board()
    parts[part][field] = value
    report, table = publish(tmp_path, doc, "nba")
    assert not table.get("ladders")
    assert report["missing"]


@pytest.mark.parametrize("failure", ["duplicate", "disabled", "empty_side", "wrong_id"])
def test_ladder_never_replaces_main_or_supplies_a_side(tmp_path, monkeypatch, failure):
    doc, parts = board()
    if failure == "disabled":
        monkeypatch.setenv("SPORTS_PP_NBA_ALT_TIP_1228", "0")
    if failure == "empty_side":
        parts["alt"].pop("allowed_wager_types")
    if failure == "wrong_id":
        doc["data"][-1]["id"] = "invalid"
    if failure == "duplicate":
        doc["data"].append(deepcopy(doc["data"][-1]))
        doc["meta"]["total_count"] += 1
    _, table = publish(tmp_path, doc, "nba")
    assert not table.get("ladders") and len(table["rows"]) == 4


@pytest.mark.parametrize("lead", [3600, 0, -599])
@pytest.mark.parametrize("kind", ["goblin", "demon"])
def test_matched_full_game_and_quarter_alternates_share_only_the_earlier_clock(tmp_path, kind, lead):
    doc, parts = board(lead)
    for i, source_id in enumerate(("1002", "2002")):
        alt = deepcopy(next(q for q in doc["data"] if q["id"] == source_id))
        alt["id"] = str(9901 + i)
        alt["attributes"].update(odds_type=kind, allowed_wager_types="over", line_score=32.5 + 10*i)
        doc["data"].append(alt)
    doc["meta"]["total_count"] = len(doc["data"])
    report, table = publish(tmp_path, doc, "nba")
    assert report["state"] == "ok" and report["missing"] == report["changed"] == 0
    seen = {r[0]: (v, r[3], r[8], r[10], r[11]) for _, group in ladders.unpack(table, NOW) for v, r in group}
    if lead <= 0:
        assert report["locked_fixture"] == 7 and not seen
    else:
        assert seen == {"420011": ("demon", "301", "points", "q1", 8.5),
                        "9901": (kind, "102", "points", "full_game", 32.5),
                        "9902": (kind, "102", "pra", "full_game", 42.5)}
