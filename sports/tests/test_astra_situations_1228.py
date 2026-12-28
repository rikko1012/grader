"""Controlled, dated situation splits. These examples are not performance measurements."""
from copy import deepcopy

import pytest

from sports.model import universal_projector
from sports.tests.test_astra_phase4_integration_1228 import active, at, player


def project(data):
    t = data["target"]
    return universal_projector.project_prop(t["sport"], t["stat"], t["line"], context=data)


def inputs(data, factor, sign=1):
    nba = factor != "nfl"
    target = data["target"]
    if not nba:
        target.update(sport="nfl", stat="rush_att", player_id="p", team_id="t", event_id="target")
    for i, row in enumerate([target] + data["observations"]):
        match = i % 2 == 0
        if i == 0:
            start = 60
        else:
            start = -1440*i
            if not nba:
                row.update(sport="nfl", event_id="g"+str(i))
                row["players"][0].update(player_id="p", team_id="t")
            row["players"][0]["stats"] = {target["stat"]: 15+sign*5 if match else 15-sign*5}
        facts = {"as_of": at(start-61)}
        q = dict(event_id=row["event_id"], team=target["team_id"], player_id=target["player_id"],
                 observed_at=at(start-70), known_at=at(start-62), source="espn")
        if factor in ("absence", "multi"):
            facts["injuries"] = [dict(q, player_id="friend", status="out" if match else "active",
                                      confirmed=True)]
        if factor == "nfl":
            facts["script"] = dict(q, spread=-12 if match else 1)
        if factor in ("blowout", "multi"):
            facts["script"] = dict(q, spread=12 if match else 2)
        if factor == "back_to_back":
            facts["script"] = dict(q, last_start_utc=at(start-(1440 if match else 4200)))
        if factor == "pace":
            facts["script"] = dict(q, expected_pace=106 if match else 100, league_avg_pace=100)
        (data if i == 0 else row)["pregame"] = facts
    return data


@pytest.mark.parametrize("direction", [1, -1])
@pytest.mark.parametrize("factor", ["absence", "blowout", "back_to_back", "pace", "nfl", "multi"])
def test_evidence_can_move_either_way_without_changing_baseline(player, direction, factor):
    data = inputs(player, factor, direction)
    before = deepcopy(data)
    out = project(data)
    assert data == before
    split = out["situation"]
    assert split["matching"] == split["controls"] == 6
    assert 0 < direction * split["delta"] < 4
    assert split["adjusted_mean"] == pytest.approx(out["projection_mean"] + split["delta"])
    assert len(split["factors"]) == (2 if factor == "multi" else 1)
    data.pop("pregame")
    clean = project(data)
    assert clean["point"] == out["point"] and clean.get("scenario") == out.get("scenario")
    assert not out["autobuild_eligible"] and not out["stake_allowed"] and not out["display_gradable"]
    assert out["p_over"] is out["best_side"] is None


def test_correlated_conditions_are_not_stacked(player):
    assert project(inputs(deepcopy(player), "absence"))["situation"]["delta"] == (
        project(inputs(player, "multi"))["situation"]["delta"])


@pytest.mark.parametrize("problem", ["unknown", "out_of_scope", "unconfirmed", "conflict", "missing",
                                      "late", "late_target", "unsupported", "stale_injury", "off"])
def test_bad_or_unverified_evidence_cannot_drive_an_adjustment(player, problem, monkeypatch):
    data = inputs(player, "multi")
    for game in data["observations"]:
        f = game["pregame"]
        if problem == "unknown":
            f["injuries"][0]["status"] = "questionable"
        if problem == "out_of_scope":
            f["script"]["team"] = "other"
        if problem == "unconfirmed":
            f["injuries"][0]["confirmed"] = False
        if problem == "conflict":
            f["injuries"].append(dict(f["injuries"][0], status="active"))
        if problem == "missing":
            del f["injuries"]
        if problem == "late":
            f["as_of"] = game["final_at"]
        if problem == "unsupported":
            f["script"]["source"] = "unknown_feed"
        if problem == "stale_injury":
            f["injuries"].append(dict(f["injuries"][0], observed_at=f["as_of"],
                                      known_at=f["as_of"], status="active"))
    if problem == "late_target":
        data["pregame"]["as_of"] = at(1)
    if problem == "off":
        monkeypatch.delenv("SPORTS_EDGE_SIGNALS")
    out = project(data)
    assert "situation" not in out and not out["autobuild_eligible"]


@pytest.mark.parametrize("factor", ["pace", "blowout", "nfl"])
def test_opposite_direction_is_not_comparable(player, factor):
    data = inputs(player, factor)
    script = data["pregame"]["script"]
    if factor == "pace":
        script["expected_pace"] = 94
    else:
        script["spread"] = -script["spread"]
    assert "situation" not in project(data)
