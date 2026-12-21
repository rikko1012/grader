import json
import time
from copy import deepcopy
from datetime import datetime, timezone

import pytest

import workspace_expansion as w
from tests.test_board_coverage_1212 import boards, _Srv  # noqa: F401


@pytest.fixture
def keepers(boards):  # noqa: F811
    doc = boards["soccer"]
    one = doc["offers"][0]
    facts = doc["research"][w._key(one)]
    one.update(player="Alfa", stat="saves", label="Goalie Saves", role="Goalkeeper",
               team="Example", team_aliases=[["Example"], []], opponent=None)
    two = dict(one, offer_id="second", player_id="second", player="Beta", team="Test FC")
    other = dict(two, offer_id="extra", player_id="other", event_id="other")
    duo = dict(
        one,
        offer_id="combo",
        player_id="group",
        player="Alfa + Beta",
        stat="goalie_saves_combo",
        label="Goalie Saves (Combo)",
        sides={"over": {"multiplier": None}},
    )
    doc["offers"] = [one, two, other, duo]
    eid = "soccer:espn:eng.1:123:123"
    doc["research"] = {
        w._key(o): dict(
            facts,
            identity=dict(facts["identity"], event_id=eid, player_id=f"soccer:player:espn:{i}"),
            scope="regulation", checked_at=doc["research_at"], stats_complete=True,
            event=dict(event_id=eid, start=one["start"], status="scheduled"),
            games=[dict(g, value=i, event_id=f"soccer:espn:eng.1:{k}:{k}") for k, g in enumerate(facts["games"])],
        )
        for i, o in enumerate(doc["offers"], 3)
    }
    srv = _Srv()
    board = w.snapshot(srv, "soccer")
    return board, duo


def test_keeper_pair_uses_only_its_two_goalkeepers_and_exact_fixture(keepers):
    board, _ = keepers
    rows = json.loads(board["body"])["records"]
    combo = next(r for r in rows if r["market"]["stat"] == "goalie_saves_combo")
    assert combo["view_only"] and not combo["slip_ok"]
    assert combo["offer"]["over"]["offered"] and not combo["offer"]["under"]["offered"]
    assert combo["history"]["l10"] is None and combo["scout"]["p_side"] is None
    status, d = w.line_doc(_Srv(), "soccer", "prizepicks", combo["offer"]["offer_id"])
    assert status == 200
    assert "3.00 saves per match" in json.dumps(d) and "4.00 saves per match" in json.dumps(d)
    assert "5.00 saves per match" not in json.dumps(d)
    assert d.get("forecast") is None and not d["history"]["series"]
    assert all(combo["scout"][k] is None for k in ("units", "projection", "grade", "p_over", "p_under"))
    details = {x["label"]: x["value"] for x in d["context"]["rows"] if x["group"] == "Goalkeeper saves"}
    assert "both keepers start" in details["Before comparing"]
    assert "Individual results only" in details["Before comparing"]
    assert details["Alfa vs Test FC"] == "3.00 saves per match · last 10 of 12 regulation matches"
    assert details["Beta vs Example FC"] == "4.00 saves per match · last 10 of 12 regulation matches"
    assert details["Beta · saves, latest first"] == "4, 4, 4, 4, 4"


def test_history_only_even_when_a_single_has_a_forecast(keepers):
    snap, combo = keepers
    one = next(i for i in snap["index"].values() if i["offer"]["player"] == "Alfa")
    one["forecast"] = dict(projection=42.0, p_side=.98, side="under", grade="A")
    one["research"]["games"][0]["value"] = 0
    before = deepcopy(snap["index"])
    rows = w._keeper_context(snap, combo, time.time())
    assert [r["value"] for r in rows if "Alfa" in r["label"]] == [
        "2.70 saves per match · last 10 of 12 regulation matches", "0, 3, 3, 3, 3"]
    assert snap["index"] == before


@pytest.mark.parametrize("issue", [
    "offer", "publication", "future", "unchecked", "future_result", "wrong_team", "same_side",
    "not_keeper", "player", "duplicate_player", "event", "alias_conflict", "stat", "period",
    "offer_period", "game_scope", "conflicting_repeat", "missing", "inactive", "other_site",
])
def test_keeper_stats_require_a_fresh_unambiguous_pair(keepers, issue):
    snap, combo = keepers
    item = next(i for i in snap["index"].values() if i["offer"]["player"] == "Alfa")
    o, q, p = item["offer"], item["research"], item["rec"]["player"]
    now = time.time()
    if issue == "offer":
        o["observed_at"] = datetime.fromtimestamp(now - 300, timezone.utc).isoformat()
    elif issue == "publication":
        snap["research_at"] = datetime.fromtimestamp(now - w.PUBLICATION_FRESH_S - 1, timezone.utc).isoformat()
    elif issue == "future":
        snap["research_at"] = combo["start"]
    elif issue == "unchecked":
        q["checked_at"] = combo["start"]
    elif issue == "future_result":
        q["games"][0]["known_at"] = combo["start"]
    elif issue == "wrong_team":
        p["team"] = o["team"] = "Outside FC"
    elif issue == "same_side":
        p["team"] = o["team"] = "Test FC"
        p["opponent"] = "Example FC"
    elif issue == "not_keeper":
        p["role"] = "Defender"
    elif issue == "player":
        p["id"] = "soccer:player:espn:404"
    elif issue == "duplicate_player":
        q["identity"]["player_id"] = p["id"] = "soccer:player:espn:4"
    elif issue == "event":
        q["identity"]["event_id"] = q["event"]["event_id"] = item["rec"]["event"]["id"] = "soccer:espn:eng.1:88:88"
    elif issue == "alias_conflict":
        o["team_aliases"] = [["Example"], ["Example"]]
    elif issue == "stat":
        q["games"][0]["stat"] = "fantasy_goalie"
    elif issue == "period":
        q["scope"] = "full_game"
    elif issue == "offer_period":
        o["scope"] = "first_half"
    elif issue == "game_scope":
        q["games"][0]["scope"] = "first_half"
    elif issue == "conflicting_repeat":
        duplicate = deepcopy(item)
        duplicate["research"]["games"][0]["value"] += 1
        snap["index"][("prizepicks", "another")] = duplicate
    elif issue == "missing":
        q["games"] = []
    elif issue == "inactive":
        q["event"]["status"] = "postponed"
    elif issue == "other_site":
        o["platform"] = "underdog"
    assert [r["label"] for r in w._keeper_context(snap, combo, now)] == ["Before comparing"]
