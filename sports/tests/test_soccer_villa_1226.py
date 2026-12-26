"""PP 207004 had two labels for the same match at lineup time."""
import pytest

from sports import expansion_history as h

START = "2026-12-26T12:30:00Z"
VILLA = dict(id="soccer:team:espn:362", name="Aston Villa", short_name="Aston Villa", abbreviation="AVL")
LEEDS = dict(id="soccer:team:espn:357", name="Leeds United", short_name="Leeds", abbreviation="LEE")
PLAYER = dict(name="Boubacar Kamara", id="soccer:player:espn:250936", team_id=VILLA["id"], role="M")
GAME = dict(competition="eng.1", event_id="soccer:espn:eng.1:401878737:401878737", start=START,
            participants=[VILLA, LEEDS], status="scheduled", players=[PLAYER])
OFFER = dict(sport="soccer", platform="prizepicks", competition_code="eng.1", start=START,
             event_id="soccer:prizepicks:207004", team="Villa", teams=["Leeds", "Villa"],
             player=PLAYER["name"], role="Midfielder", stat="passes_attempted", team_aliases=[[], []])


def test_exact_game_label_and_rollback(monkeypatch):
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "1")
    assert h.resolve(OFFER, [GAME])["player_id"] == PLAYER["id"]
    assert not h.resolve(OFFER, [GAME, dict(GAME, event_id="soccer:espn:eng.1:7:7")])
    assert not h.resolve(OFFER, [dict(GAME, players=[dict(PLAYER, team_id=LEEDS["id"])])])
    assert not h.resolve(OFFER, [dict(GAME, participants=[LEEDS, dict(VILLA, id="soccer:team:espn:3")])])
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "0")
    assert not h.resolve(OFFER, [GAME])


@pytest.mark.parametrize("change", [dict(teams=["Leeds", "Vill"]), dict(teams=["Other", "Villa"]),
    dict(start="2026-12-26T12:31:00Z"), dict(platform="underdog"), dict(competition_code="eng.2"),
    dict(stat="goalie_saves_combo"), dict(player="Another"), dict(team_aliases=[[], ["Other"]])])
def test_unverified_names_do_not_join(change, monkeypatch):
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "1")
    assert not h.resolve(dict(OFFER, **change), [GAME])
