"""First-quarter single-side alternates can lock before the game's own tip."""
from copy import deepcopy

import pytest

from history_point import ladders
from sports import listed
from sports.tests.test_nba_quarter_tips_1228 import board
from sports.tests.test_pp_period_evidence_1226 import NOW, publish, switches  # noqa: F401


def offer(lead=3600):
    doc, parts = board(lead)
    parts["game"].update(status="created", start_time=listed.iso(NOW + lead + 600))
    parts["meta"]["status"] = "created"
    parts["points0"].update(allowed_wager_types="under_or_over")
    anchor = doc["data"][-1]
    for n, (stat, line) in enumerate([("Rebounds", 2.5), ("Rebounds", 1.5), ("Assists", 1.5), ("Assists", 0.5)]):
        r = deepcopy(anchor)
        r["id"] = str(9300+n)
        r["attributes"].update(stat_type=stat, stat_display_name=stat, line_score=line, start_time=listed.iso(NOW+lead))
        parts["child"+str(n)] = r["attributes"]
        doc["data"].append(r)
    doc["meta"]["total_count"] = len(doc["data"])
    return doc, parts


def earlier(table, at=NOW):
    return {q[0]: q for _, group in ladders.unpack(table, at) for _, q in group if q[0].startswith("93")}


@pytest.mark.parametrize("reverse", [True, False])
def test_period_only_ladder_keeps_its_own_prices_clock_and_sides(tmp_path, reverse):
    doc, _ = offer()
    if reverse:
        doc["data"].reverse()
    report, table = publish(tmp_path, doc, "nba")
    assert report["same"] == report["expected"] == 9 and report["missing"] == report["changed"] == 0
    rows = earlier(table)
    assert sorted(rows) == ["9300","9301","9302","9303"]
    assert [rows[str(k)][11] for k in range(9300,9304)] == [2.5,1.5,1.5,.5]
    for key, row in rows.items():
        assert row[1:4] == [NOW+3600,"999","301"]
        assert row[8:11] == (["rebounds","Rebounds","q1"] if int(key)<9302 else ["assists","Assists","q1"])
        assert row[12] is True and row[13] is None
    assert not earlier(table, NOW+3600)


@pytest.mark.parametrize("item,field,value", [
    ("player0","ppid","NBA_player_abc1231"), ("player0","name","Different"),
    ("quarter_new_player","name","Other"), ("quarter_new_player","position","C"),
    ("quarter_new_player","team","SAS"), ("quarter_new_player","combo",True),
    ("quarter_new_player","ppid",None), ("points0","allowed_wager_types","over"),
    ("points0","description","CLE"), ("points0","game_id","NBA_game_invalid"),
    ("alt","stat_type","Assists"), ("alt","description","SAS"), ("alt","is_live",None),
    ("alt","is_promo",True), ("alt","game_id","NBA_game_invalid"), ("alt","line_score",0),
    ("alt","allowed_wager_types",None), ("points0","allowed_wager_types",None),
    ("alt","start_time",listed.iso(NOW+3600)), ("game","status","scheduled"),
])
def test_two_independent_witnesses_required(tmp_path, item, field, value):
    doc, parts = offer()
    parts[item][field] = value
    _, table = publish(tmp_path, doc, "nba")
    assert not earlier(table)


@pytest.mark.parametrize("field,value", [
    ("description","GSW 1Q"), ("game_id","wrong"), ("stat_type","Assists"),
    ("is_live",True), ("start_time",listed.iso(NOW+3601)), ("line_score",0),
    ("allowed_wager_types",None), ("is_promo", True), ("event_type", "team"),
    ("start_time",listed.iso(NOW+3600).replace("Z",".001Z")),
])
def test_one_bad_child_cannot_ride_the_other_three(tmp_path, field, value):
    doc, parts = offer()
    parts["child0"][field] = value
    _, table = publish(tmp_path, doc, "nba")
    assert sorted(earlier(table)) == ["9301","9302","9303"]


@pytest.mark.parametrize("mode",["ended","no_full","no_period","disabled","duplicate"])
def test_never_resurrect_or_use_an_ambiguous_anchor(tmp_path, monkeypatch, mode):
    doc, parts = offer(0 if mode == "ended" else 3600)
    if mode == "disabled":
        monkeypatch.setenv("SPORTS_PP_PERIOD_PAIR_1229","0")
    if mode in ("no_full","no_period"):
        rid = "1001" if mode == "no_full" else "420011"
        doc["data"] = [q for q in doc["data"] if q["id"] != rid]
    if mode == "duplicate":
        doc["data"].append(deepcopy(next(q for q in doc["data"] if q["id"]=="420011")))
    doc["meta"]["total_count"] = len(doc["data"])
    _, table = publish(tmp_path, doc, "nba")
    assert not earlier(table)
