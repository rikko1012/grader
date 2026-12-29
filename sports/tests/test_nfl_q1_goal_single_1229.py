"""A pregame NFL1Q pair may have one standard FG single instead of two Kicking Points singles."""
from copy import deepcopy
import json

import pytest

from history_point import ladders, paired
from sports import listed
from sports.tests.test_nfl_q1_home_first_1228 import home_first
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, switches  # noqa: F401


def mixed(state="created"):
    doc, fields = home_first(state)
    # The separate live Kicking Points line is not evidence for the quarter.
    extra = deepcopy(doc["data"][-2])
    extra["id"] = "1004"
    fields["source2"].update(in_game=True, is_live=True)
    fields["goal"] = extra["attributes"]
    fields["goal"].update(stat_type="FG Made", stat_display_name="FG Made", description="MIA",
                          line_score=1.5, allowed_wager_types="under_or_over")
    fields["source3"].update(description="LAC", allowed_wager_types="under_or_over")
    doc["data"].append(extra)
    doc["meta"]["total_count"] = len(doc["data"])
    return doc, fields


@pytest.mark.parametrize("state", ["created", "scheduled"])
@pytest.mark.parametrize("with_live", [False, True])
def test_independent_full_game_single_only_proves_identity(tmp_path, state, with_live, monkeypatch):
    import workspace_listings as web

    doc, fields = mixed(state)
    if not with_live:
        doc["data"].pop(-3)
        doc["meta"]["total_count"] -= 1
    report, table = publish(tmp_path, doc, "nfl")
    assert report["state"] == "ok" and report["expected"] == report["same"] == 4
    assert {r[0] for r in table["rows"]} == {"1001", "1003", "1004"}
    (_, choices), = ladders.unpack(table, NOW+1)
    (variant, row), = choices
    assert variant == "goblin"
    assert row[:4] == ["1000", NOW+3600, "999", "100"]
    assert row[4:8] == ["One Player + Two Player", "LAC/MIA", "MIA @ LAC", "K"]
    assert row[9:] == ["FG Made (Combo)", "q1", .5, True, None, 1]
    assert paired.parse("nfl", row, NOW) is None
    assert not list(ladders.unpack(table, NOW+3600))
    view = web.build("nfl", None, {"books":[table]}, NOW+1)
    rec, = [r for r in json.loads(view["body"])["records"] if r.get("price_ladder_only")]
    assert rec["research_only"] and rec["view_only"] and not rec["slip_ok"]
    assert rec["scout"]["grade"] is None and rec["scout"]["units"] == 0
    monkeypatch.setattr(web.time, "time", lambda: NOW + 1)
    status, body = web.line(view, "prizepicks", rec["offer"]["offer_id"])
    card = json.loads(body)
    assert status == 200 and card["forecast"] is None and not card["history"]["series"]
    choice, = card["price_ladder"]
    assert choice["over"] and not choice["under"] and choice["line"] == .5


@pytest.mark.parametrize("where,key,bad", [
    ("goal", "game_id", "NFL_game_other"), ("goal", "start_time", listed.iso(NOW+3601)),
    ("goal", "stat_type", "XP Made"), ("goal", "stat_display_name", "FG Made (Combo)"),
    ("goal", "description", "LAC"), ("goal", "description", "MIA 1Q"),
    ("goal", "allowed_wager_types", None), ("goal", "allowed_wager_types", "over"),
    ("goal", "status", "suspended"), ("goal", "is_live", True), ("goal", "in_game", True),
    ("goal", "is_live", None), ("goal", "in_game", None), ("goal", "is_promo", True),
    ("goal", "end_time", listed.iso(NOW+1)), ("goal", "odds_type", "demon"),
    ("goal", "projection_type", "Other"), ("goal", "line_score", 0),
    ("actor2", "position", "QB"), ("actor2", "name", "Other Player"),
    ("actor2", "team", "MIA"), ("actor2", "ppid", "NFL_player_player2"),
    ("actor2", "combo", True), ("actor2", "league", "NFL1Q"),
    ("actor1", "ppid", "CMBO_group_another"), ("actor1", "combo", False),
    ("source1", "in_game", True), ("source3", "is_live", True),
    ("source3", "allowed_wager_types", None), ("source3", "description", "SEA"),
    ("source3", "stat_type", "FG Made"), ("quote", "game_id", "NFL_game_other"),
    ("quote", "start_time", listed.iso(NOW+3601)), ("quote", "in_game", True),
    ("quote", "allowed_wager_types", "under"), ("quote", "is_promo", True),
    ("game", "is_live", True), ("game", "status", "in-progress"),
    ("meta", "status", "in-progress"), ("meta", "timing", {"started_at":listed.iso(NOW-1)}),
])
def test_mixed_kicker_proof_requires_exact_nonlive_evidence(tmp_path, where, key, bad):
    doc, fields = mixed()
    fields[where][key] = bad
    _, table = publish(tmp_path, doc, "nfl")
    assert not any(r[0] == "1000" for _, choices in ladders.unpack(table, NOW+1) for _, r in choices)


@pytest.mark.parametrize("case", ["duplicate", "second_player", "conflicting_opponent", "duplicate_primary",
                                  "no_opposing_kicker", "wrong_fixture",
                                  "duplicate_fixture", "different_duration", "rollback", "two_goals"])
def test_ambiguous_or_insufficient_evidence_cannot_rescue_a_quarter(tmp_path, case, monkeypatch):
    doc, f = mixed()
    if case == "rollback":
        monkeypatch.setenv("SPORTS_PP_NFL_Q1_GOAL_SINGLE_1229", "0")
    elif case == "duplicate":
        doc["data"].append(deepcopy(doc["data"][-1]))
    elif case == "duplicate_primary":
        f["source2"].update(is_live=False, in_game=False, description="MIA", allowed_wager_types="under_or_over")
        doc["data"].append(deepcopy(doc["data"][-3]))
    elif case in ("second_player", "conflicting_opponent"):
        second = deepcopy(doc["data"][-1])
        second["id"] = "1005"
        second["relationships"]["new_player"]["data"]["id"] = "104"
        actor = f["actor2"]
        if case == "conflicting_opponent":
            actor = f["actor3"]
            second["attributes"]["description"] = "LAC"
        doc["included"].append(dict(type="new_player", id="104",
                                    attributes=dict(actor, ppid="NFL_player_player3")))
        doc["data"].append(second)
    elif case == "no_opposing_kicker":
        doc["data"].pop(-2)
    elif case == "two_goals":
        f["source3"].update(stat_type="FG Made",stat_display_name="FG Made")
    elif case == "different_duration":
        doc["data"][-1]["relationships"]["duration"]["data"]["id"] = doc["data"][-5]["relationships"]["duration"]["data"]["id"]
    else:
        other = "999" if case == "duplicate_fixture" else "998"
        doc["included"].append(dict(type="game", id=other, attributes=deepcopy(f["game"])))
        doc["data"][-1]["relationships"]["game"]["data"]["id"] = other
    doc["meta"]["total_count"] = len(doc["data"])
    report, table = publish(tmp_path, doc, "nfl")
    assert report["state"] == "partial" and report["missing"] >= 1
    assert not table.get("ladders")
