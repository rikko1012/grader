"""Replays of 14 Dec books versus the Fixture and Roster APIs. IDs are provider IDs."""
import pytest
from sports import expansion_history as history


@pytest.fixture(params=[
    ("underdog", "esp.1", "401882772", "2026-12-14T20:00:00Z", "88", "Espanyol",
     "Reial Club Deportiu Espanyol", "85", "Celta Vigo", "RC Celta de Vigo",
     "7e5d9d43-c039-4492-b446-416d9aff7482", "Marcos Fernandez Sanchez", "354621", "Marcos Fern\u00e1ndez"),
    ("underdog", "ger.1", "401884699", "2026-12-19T17:30:00Z", "11420", "RB Leipzig",
     "RB Leipzig", "124", "Borussia Dortmund", "Borussia Dortmund",
     "88885f11-468f-4827-8127-1d3cfd022f22", "Romulo Cardoso", "324766", "R\u00f4mulo"),
    ("underdog", "ger.1", "401884699", "2026-12-19T17:30:00Z", "124", "Borussia Dortmund",
     "Borussia Dortmund", "11420", "RB Leipzig", "RB Leipzig",
     "6a9fac12-81dc-4322-8ea6-c7b7a9a4de14", "Jobe Samuel Bellingham", "324820", "Jobe Bellingham"),
    ("prizepicks", "ksa.1", "401900854", "2026-12-15T17:30:00Z", "8363", "Al Ettifaq",
     "Ettifaq", "8346", "Al Ahli", "Ahli", "213523", "Marek Rodak", "194970", "Marek Rod\u00e1k"),
    ("prizepicks", "eng.league_cup", "401932163", "2026-12-16T19:30:00Z", "384", "Crystal Palace",
     "Palace", "366", "Sunderland", "Sunderland", "344223", "Dean Henderson", "234172", "Dean Henderson"),
])
def books(request, monkeypatch):
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "1")
    provider, comp, event, start, team, club, own, opp, rival, away, uid, label, pid, player = request.param
    sides = [dict(id="soccer:team:espn:" + tid, name=name) for tid, name in [(team, club), (opp, rival)]]
    members = [dict(id="soccer:player:espn:" + pid, name=player, team_id=sides[0]["id"])]
    match = dict(competition=comp, start=start, event_id=event, players=members, participants=sides)
    offer = dict(sport="soccer", start=start, team=own, teams=[own, away], player=label, platform=provider,
                 player_id="soccer:" + provider + ":" + uid, stat="shots" if provider == "underdog" else "saves")
    return offer, match


def test_official_pair_and_roster_required(books, monkeypatch):
    o, m = books
    p, = m["players"]
    expected = dict(competition=m["competition"], event_id=m["event_id"], player_id=p["id"])
    assert history.resolve(o, [m]) == expected
    assert history.resolve(dict(o, teams=o["teams"][::-1]), [m]) == expected
    assert history.resolve(o, [dict(m, players=[])]) is None
    assert history.resolve(o, [dict(m, players=[dict(p, team_id=m["participants"][1]["id"])])]) is None
    assert history.resolve(o, [dict(m, players=[dict(p, name="Other name")])]) is None
    assert history.resolve(o, [m, dict(m, event_id="duplicate")]) is None
    for change in (dict(teams=[o["team"], "other"]), dict(platform="another"), dict(competition_code="eng.1"),
                   dict(start=o["start"][:17]+"01Z"), dict(stat="goalie_saves_combo")):
        assert history.resolve(dict(o, **change), [m]) is None
    if o["platform"] == "underdog":
        assert history.resolve(dict(o, player_id=o["player_id"]+"X"), [m]) is None
        assert history.resolve(o, [dict(m, players=[dict(p, id="unverified")])]) is None
        assert history.resolve(o, [dict(m, players=[p, p])]) is None
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "0")
    assert history.resolve(o, [m]) is None
