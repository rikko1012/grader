"""CFB1H may list only one side. A single PPID in the same full tab can prove the missing opponent name."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import identity, offers, pp_period_prices as periods
from sports.tests.test_pp_period_prices_1226 import AT, NOW, source, switches


def link(kind, ident):
    return {"data": {"type": kind, "id": ident}}


def pair():
    half = source("cfb")
    game, player = [next(v for v in half["included"] if v["type"] == kind)
                    for kind in ("game", "new_player")]
    game["relationships"] = dict(away_team_data=link("team", "314"), home_team_data=link("team", "42727"))
    info = game["attributes"]["metadata"]["game_info"]["teams"]
    info["away"]["abbreviation"], info["home"]["abbreviation"] = "BAY", "MIZZ"
    player["attributes"].update(market="Baylor", team_name="Bears", team="BAY", name="Test Player 99000",
                                ppid="NCAAFB_player_abc123")
    player["relationships"] = {"team_data": link("team", "42364")}
    half["data"][0]["attributes"]["description"] = "MIZZ 1st Half"
    standard = deepcopy(half)
    player = next(r for r in standard["included"] if r["type"] == "new_player")
    player["attributes"].update(league_id=15, league="CFB")
    player["relationships"] = {"team_data": link("team", "314")}
    prop = standard["data"][0]
    prop["id"] = "700000"
    prop["attributes"].update(odds_type="standard", allowed_wager_types="under_or_over", description="MIZZ",
                              event_type="team", line_score=25.5)
    for kind, ref, name in (("league", "15", "CFB"), ("new_player", "993", None), ("duration", "11", "Full")):
        entry = next(r for r in standard["included"] if r["type"] == kind)
        entry["id"] = ref
        prop["relationships"][kind] = link(kind, ref)
        if name:
            entry["attributes"]["name"] = name
    for ref, tag, club, title in (("314", "BAY", "Baylor", "Bears"), ("42727", "MIZZ", "Missouri", "Tigers")):
        standard["included"].append(dict(type="team", id=ref, attributes=dict(
            abbreviation=tag, market=club, name=title, ppid="NCAAFB_team_"+ref)))
    return standard, half


def combine(standard, half, prepare=None):
    snap = SimpleNamespace(header={"listed": {"184": ["CFB1H", 1]}, "counts": {"184": 1}},
                           observed=AT, league=lambda lid: half)
    parsed = offers.prizepicks(standard, "cfb", AT)
    if prepare:
        prepare(parsed)
    original = deepcopy(parsed)
    counts = periods.merge(parsed, "cfb", snap, standard, offers.prizepicks)
    assert counts["prices"] == 1
    assert parsed["offers"] == original["offers"]
    item, = parsed["research_prices"]["other"]
    output, choices = wire.extra("cfb", AT, item, NOW+1)
    assert output["price_ladder_only"] and not output.get("forecast")
    assert not wire.extra("cfb", AT, item, NOW+wire.LIFE)
    return output["offer"], choices[1]


def test_only_a_team_name_crosses_tabs_and_half_still_proves_its_own_target():
    standard, half = pair()
    entry, = offers.prizepicks(half, "cfb", AT, league="184", period_tab=True)["research_prices"]["other"]
    original, prices = wire.extra("cfb", AT, entry, NOW+1)
    current, options = combine(standard, half)
    assert options == prices[1]
    assert original["offer"]["opponent_name"] is None
    assert current == dict(original["offer"], opponent_name="Missouri Tigers")
    assert current["player_id"] == "cfb:prizepicks:99000" and current["scope"] == "first_half"
    fixture = dict(id="cfb:espn:123", sport="cfb", source="espn", status="scheduled", start=current["start"],
                   observed_at=AT, teams=[dict(id="1", aliases=["BAY", "Bears"]),
                                         dict(id="2", aliases=["MIZ", "Missouri Tigers"])])
    athlete = dict(id="cfb:espn:109", team_id="1", sport="cfb", name=current["player"], role="WR", observed_at=AT)
    def target(o, players, events=(fixture,)):
        return identity.resolve(o, events, players, now=AT, memo={})["resolved"]
    assert not target(original["offer"], [athlete])
    assert target(current, [athlete])
    assert not target(current, [])
    assert not target(current, [athlete, dict(athlete, id="cfb:espn:222")])
    assert not target(current, [athlete], [fixture, dict(fixture, id="cfb:espn:124",
                      teams=[dict(id="7", aliases=["MIZZ"]), dict(id="9", aliases=["XYZ"])])])


@pytest.mark.parametrize("fault", ("off", "missing_id", "wrong_league", "blank_id", "other", "alias", "nickname",
                                   "wrong_team", "same_game_id", "full_double", "partial_double", "contradiction",
                                   "other_clock", "other_stat", "no_primary", "wrong_game"))
def test_ambiguous_full_tab_does_not_supply_a_name_or_remove_a_quote(fault, monkeypatch):
    full, half = pair()
    player = next(r for r in half["included"] if r["type"] == "new_player")
    first = next(r for r in full["included"] if r["type"] == "new_player")
    game = next(r for r in full["included"] if r["type"] == "game")
    setup = None
    if fault == "off":
        monkeypatch.setenv("SPORTS_PP_COLLEGE_GAME_TEAMS", "0")
    if fault == "missing_id":
        del player["attributes"]["ppid"]
    if fault == "wrong_league":
        first["attributes"]["league"] = "CBB"
    if fault == "blank_id":
        first["attributes"]["ppid"] = player["attributes"]["ppid"] = "NCAAFB_player_"
    if fault == "other":
        player["attributes"]["ppid"] += "4"
    if fault == "alias":
        first["attributes"]["name"] += " III"
    if fault == "nickname":
        first["attributes"]["team_name"] = "Other"
    if fault == "wrong_team":
        first["relationships"]["team_data"] = link("team", "42727")
    if fault == "same_game_id":
        game["attributes"]["metadata"]["stale"] = True
    if fault == "full_double":
        full["included"].append(dict(first, id="912"))
    if fault == "partial_double":
        half["included"].append(dict(player, id="914"))
    if fault == "contradiction":
        setup = lambda p: p["offers"][0].update(opponent_name="Other Tigers")
    if fault == "other_clock":
        setup = lambda p: p["offers"][0].update(observed_at=wire.iso(NOW-1))
    if fault == "other_stat":
        setup = lambda p: p["offers"][0].update(stat="rec")
    if fault == "wrong_game":
        setup = lambda p: p["offers"][0].update(event_id="cfb:prizepicks:90011")
    if fault == "no_primary":
        setup = lambda p: p["offers"].clear()
    current, _ = combine(full, half, setup)
    assert not current["opponent_name"]
