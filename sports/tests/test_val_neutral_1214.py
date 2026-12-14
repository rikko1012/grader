"""Reproduce neutral Valorant fixtures hidden by the @-only team parser."""

import json
from pathlib import Path
import pytest
from sports.new_sports import underdog

AT = "2026-12-11T04:00:00+00:00"


def sample():
    data = json.loads((Path(__file__).parent / "fixtures/new_sports_1210/ud_val.json").read_bytes())
    event = data["games"][0]
    event.update(abbreviated_title="LEON vs 9Z", full_team_names_title="Leones vs 9z Globant")
    stat = data["over_under_lines"][0]["over_under"]["appearance_stat"]
    stat["stat"] = "kills_on_maps_1_2_3"
    return data


@pytest.mark.parametrize(
    "slot,team,other,tag",
    [
        ("away", "Leones", "9z Globant", "LEON"),
        ("home", "9z Globant", "Leones", "9Z"),
    ],
)
def test_neutral_preserves_correct_player_team_period_and_sides(slot, team, other, tag):
    d = sample()
    d["appearances"][0]["team_id"] = d["players"][0]["team_id"] = d["games"][0][slot + "_team_id"]
    (o,) = underdog.parse(d, "valorant", AT)["offers"]
    assert (o["team"], o["team_name"], o["opponent_name"]) == (tag, team, other)
    assert o["match"] == "LEON vs 9Z"
    assert o["scope"] == "maps1_3" and o["stat"] == "kills"
    assert set(o["sides"]) == {"over"}
    assert o["offer_id"] == d["over_under_lines"][0]["id"]
    assert o["line"] == float(d["over_under_lines"][0]["stat_value"])


@pytest.mark.parametrize(
    "bad",
    [
        {"abbreviated_title": "LEON vs 9Z vs EXTRA"},
        {"abbreviated_title": "LEON @ 9Z vs EXTRA"},
        {"full_team_names_title": "9z @ Leones"},
        {"full_team_names_title": "Leones vs leones"},
        {"full_team_names_title": ""},
        {"abbreviated_title": "9Z vs 9z"},
        {"abbreviated_title": " vs G"},
        {"home_team_id": None},
    ],
)
def test_ambiguous_match_never_creates_a_quote(bad):
    d = sample()
    d["games"][0].update(bad)
    assert not underdog.parse(d, "valorant", AT)["offers"]


def test_neutral_requires_distinct_teams_and_matching_player_appearance():
    d = sample()
    g = d["games"][0]
    d["players"][0]["team_id"] = g["home_team_id"]
    assert not underdog.parse(d, "valorant", AT)["offers"]
    d["players"][0]["team_id"] = g["home_team_id"] = g["away_team_id"]
    assert not underdog.parse(d, "valorant", AT)["offers"]


CASES = [
    ("780c7b98-f085-4d84-9943-ff7201d4ac3c", "23777", "Leones", "31476", "Mephisto", "Mephisto05"),
    ("6426c679-e398-4a46-8589-1dc2e34f806c", "23777", "Leones", "17690", "Jow", "Jowzera"),
    ("990fdd3e-85f0-4382-be37-349e29bf7da0", "23777", "Leones", "48802", "Dragon", "Dragon2"),
    ("5515b260-cea7-4a2e-b73e-4e42fedcc95d", "367", "9z Globant", "41135", "Dantedeu5", "Dante"),
]


@pytest.mark.parametrize("uid,club,full,pid,nickname,handle", CASES)
def test_known_alias_needs_all_evidence(uid, club, full, pid, nickname, handle):
    from sports.new_sports import identity

    data = sample()
    if full == "9z Globant":
        data["players"][0]["team_id"] = data["appearances"][0]["team_id"] = data["games"][0]["home_team_id"]
    (o,) = underdog.parse(data, "valorant", AT)["offers"]
    o.update(player=handle, player_id="valorant:underdog:" + uid)
    game = dict(
        id="valorant:vlr:798650",
        source="vlr",
        sport="valorant",
        status="scheduled",
        start=o["start"],
        observed_at=AT,
        teams=[dict(id="367", aliases=["9z Globant", "9ZG"]), dict(id="23777", aliases=["LEONES", "LEO"])],
    )
    p = dict(
        id="valorant:vlr:" + pid,
        team_id=club,
        event_id=game["id"],
        sport="valorant",
        observed_at=AT,
        name=nickname,
    )

    def ok(offer=o, players=None, event=game):
        return identity.resolve(offer, [event], players or [p], now=AT)["resolved"]

    assert ok()
    assert not ok(dict(o, player_id="valorant:underdog:different"))
    assert not ok(dict(o, player=handle + "x"))
    assert not ok(dict(o, platform="prizepicks"))
    assert not ok(dict(o, team_name="Other"))
    assert not ok(players=[dict(p, id="valorant:vlr:987")])
    assert not ok(players=[dict(p, event_id="valorant:vlr:4567")])
    assert not ok(players=[dict(p, name="Other")])
    assert not ok(players=[p, dict(p, id="valorant:vlr:1234", name=handle)])
    assert not ok(event=dict(game, source="different"))
