"""A mislabelled single in a combo must still have two independent clocks."""
from copy import deepcopy

import pytest

from sports.tests.test_nba_combo_tip_1226 import enable, slate  # noqa: F401
from sports.tests.test_created_slate_1213 import NOW, publish


def flagged():
    data, refs = slate()
    refs["player"].update(combo=True, ppid="NBA_player_VfyZ166XC9", display_name="Two Player")
    refs["single"].update(league_ppid="NBA", description="GSW", event_type="combo", projection_type="Single Stat",
                          game_id=refs["game"]["external_game_id"], stat_type="Points", stat_display_name="Points")
    extra = deepcopy(data["data"][-1])
    extra["id"] = "1103"
    extra["attributes"].update(stat_type="Rebounds", stat_display_name="Rebounds")
    data["data"].append(extra)
    data["meta"]["total_count"] = len(data["data"])
    refs["extra"] = extra["attributes"]
    return data, refs


def test_game_uses_earlier_clock_and_retains_original_terms(tmp_path):
    d, _ = flagged()
    rows = publish(d, tmp_path)
    r, = [x for x in rows if x[0]=="1000"]
    assert r[:7] == ["1000", NOW + 3600, "999", "100", "One Player + Two Player", "GSW/SAS", "GSW @ SAS"]
    assert r[9:] == ["Points", "full_game", 6.5, True, True, 1]
    assert len([x for x in rows if x[3]=="102" and not x[14]]) == 2


@pytest.mark.parametrize(("where","key","value"), [
    ("extra","event_type","team"), ("extra","game_id","NBA_game_other"),
    ("extra","stat_type","Points"), ("extra","description","MEM"),
    ("extra","is_live",True), ("extra","is_promo",True), ("extra","league_ppid","NBA1Q"),
    ("player","name","Two Player + Other"), ("player","team","SAS/GSW"),
    ("player","ppid","CMBO_group_VfyZ166XC9"), ("player","ppid",None),
    ("player","league","NBA1Q"), ("player","combo",None)
])
def test_missing_ambiguous_or_nonindividual_evidence_fails_closed(tmp_path,where,key,value):
    d, refs = flagged()
    refs[where][key] = value
    assert not any(x[0]=="1000" for x in publish(d, tmp_path))


@pytest.mark.parametrize("option", ["SPORTS_PP_ONE_PERSON","SPORTS_PP_FLAGGED_ANCHOR_1226"])
def test_switches_respected(monkeypatch, tmp_path, option):
    monkeypatch.setenv(option,"0")
    d, _ = flagged()
    assert not any(x[0]=="1000" for x in publish(d, tmp_path))
