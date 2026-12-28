"""An NFL Q1 pair can list the home kicker first. Both team orders must agree."""
from copy import deepcopy

import pytest

from history_point import ladders, paired
from sports import listed
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, quarter, switches  # noqa: F401


def home_first(state="created"):
    doc, refs = quarter()
    refs["game"]["status"] = refs["meta"]["status"] = state
    refs["meta"]["game_info"]["teams"] = {"away": {"abbreviation": "MIA"}, "home": {"abbreviation": "LAC"}}
    return doc, refs


@pytest.mark.parametrize("state", ["created", "scheduled"])
def test_opposing_team_order_preserves_only_the_q1_over(tmp_path, state, monkeypatch):
    monkeypatch.delenv("SPORTS_PP_NFL_Q1_HOME_FIRST_1228", raising=False)
    doc, _ = home_first(state)
    report, table = publish(tmp_path, doc, "nfl")
    assert report["state"] == "ok" and report["expected"] == report["same"] == 4
    assert len(table["rows"]) == 3 and all(r[0] != "1000" for r in table["rows"])
    (_, choices), = ladders.unpack(table, NOW+1)
    (kind, row), = choices
    assert kind == "goblin" and row[:4] == ["1000", NOW+3600, "999", "100"]
    assert row[4:8] == ["One Player + Two Player", "LAC/MIA", "MIA @ LAC", "K"]
    assert row[9:] == ["FG Made (Combo)", "q1", .5, True, None, 1]
    assert paired.parse("nfl", row, NOW) is None
    assert not list(ladders.unpack(table, NOW+3600))


@pytest.mark.parametrize("part,field,bad", [
    ("quote", "description", "LAC/MIA 1Q"), ("quote", "description", "MIA/SEA 1Q"),
    ("quote", "description", "MIA/LAC 1H"), ("quote", "game_id", "NFL_game_other"),
    ("quote", "start_time", listed.iso(NOW+3601)), ("quote", "allowed_wager_types", "under"),
    ("quote", "allowed_wager_types", "under_or_over"), ("quote", "allowed_wager_types", None),
    ("quote", "odds_type", "demon"), ("pair", "ppid", "CMBO_group_other123"),
    ("actor1", "team", "MIA/LAC"), ("actor2", "team", "MIA"), ("actor3", "name", "Other Player"),
    ("source1", "in_game", True), ("source2", "game_id", "NFL_game_other"),
    ("source3", "is_promo", True), ("game", "is_live", True), ("meta", "status", "scheduled"),
])
def test_home_first_needs_both_native_kickers_and_exact_quarter_price(tmp_path, part, field, bad):
    doc, refs = home_first()
    refs[part][field] = bad
    report, table = publish(tmp_path, doc, "nfl")
    assert not table.get("ladders")
    if not (part == "quote" and bad is None):
        assert report["state"] == "partial" and report["missing"] > 0


@pytest.mark.parametrize("case", ["disabled", "parent_disabled", "ambiguous", "missing_proof"])
def test_home_first_never_substitutes_missing_proof(tmp_path, monkeypatch, case):
    doc, _ = home_first()
    if case == "disabled":
        monkeypatch.setenv("SPORTS_PP_NFL_Q1_HOME_FIRST_1228", "0")
    elif case == "parent_disabled":
        monkeypatch.setenv("SPORTS_PP_NFL_Q1_PAIR_1226", "0")
    elif case == "ambiguous":
        doc["data"].append(deepcopy(doc["data"][-4]))
    else:
        doc["data"].pop()
    doc["meta"]["total_count"] = len(doc["data"])
    report, table = publish(tmp_path, doc, "nfl")
    assert not table.get("ladders")
    assert report["state"] == "partial" and report["missing"] >= 1
